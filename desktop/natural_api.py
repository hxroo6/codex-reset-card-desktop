"""Fetch personal quota windows through the local Codex app server."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading

from app_config import APP_VERSION
from natural_reset import parse_windows
from panel_logic import child_proxy_env, utcnow


TIMEOUT_SECONDS = 18
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
SOURCE = "Codex 当前登录"


def _find_codex():
    name = "codex.exe" if os.name == "nt" else "codex"
    for directory in os.get_exec_path():
        folder = Path(directory.strip('"'))
        binary = folder / name
        if folder.is_absolute() and binary.is_file() and os.access(binary, os.X_OK):
            return binary
    local = os.environ.get("LOCALAPPDATA")
    if local:
        desktop_bin = Path(local) / "OpenAI" / "Codex" / "bin"
        # The desktop installer uses version-specific directories, and shortcuts
        # may not inherit the same PATH as a Codex terminal.
        candidates = [path for path in desktop_bin.glob("*/codex.exe") if path.is_file()]
        if candidates:
            return max(candidates, key=lambda path: path.stat().st_mtime)
    raise FileNotFoundError("未找到 Codex 命令")


def _send(process, method, request_id=None, params=None):
    message = {"method": method}
    if request_id is not None:
        message["id"] = request_id
    if params is not None:
        message["params"] = params
    process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
    process.stdin.flush()


def _receive(process, request_id):
    while True:
        line = process.stdout.readline(MAX_RESPONSE_BYTES + 1)
        if not line or len(line) > MAX_RESPONSE_BYTES:
            raise OSError("额度查询未返回有效响应")
        try:
            message = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if isinstance(message, dict) and "method" not in message and message.get("id") == request_id:
            return message


def _result(message):
    result = message.get("result")
    if not isinstance(result, dict):
        raise OSError("额度查询未返回有效数据")
    return result


def _snapshot(result, status=None):
    reported = result.get("rateLimitsByLimitId")
    buckets = {}
    if isinstance(reported, dict):
        buckets.update((key, value) for key, value in reported.items()
                       if isinstance(key, str) and key and isinstance(value, dict))
    fallback = result.get("rateLimits")
    if isinstance(fallback, dict):
        key = fallback.get("limitId")
        if isinstance(key, str) and key:
            buckets.setdefault(key, fallback)
        elif not buckets:
            buckets["codex"] = fallback
    windows = []
    for key in sorted(buckets, key=lambda key: (key != "codex", key)):
        limits = buckets[key]
        label = next((" ".join(name.split()) for name in
                      (limits.get("limitName"), limits.get("normalModelSlug"))
                      if isinstance(name, str) and name.strip()), "")
        label = label or ("Codex 主额度" if key == "codex" else " ".join(key.split()))
        windows.extend(dict(window, bucketId=key, bucketLabel=label[:80])
                       for window in parse_windows(limits))
    return {"source": SOURCE, "observedAt": utcnow().isoformat(), "windows": windows,
            "status": status or ("额度时间已更新" if windows else "当前额度暂无重置时间")}


def _kill(process):
    try:
        process.kill()
    except OSError:
        pass


def _read_limits(process):
    # Background polls need quota windows only. Older servers may reject params.
    _send(process, "account/rateLimits/read", 2, {"excludeResetCreditDetails": True})
    response = _receive(process, 2)
    error = response.get("error")
    if isinstance(error, dict) and error.get("code") == -32602:
        _send(process, "account/rateLimits/read", 3)
        return _receive(process, 3)
    return response


def _credit_snapshot(result):
    summary = result.get("rateLimitResetCredits")
    if not isinstance(summary, dict) or type(summary.get("availableCount")) is not int or summary["availableCount"] < 0:
        raise OSError("Codex 未返回有效的重置卡数量")
    rows = summary.get("credits")
    credits = []
    seen = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("status") != "available" or row.get("resetType") != "codexRateLimits":
            continue
        key, stamp = row.get("id"), row.get("expiresAt")
        if not isinstance(key, str) or not key or type(stamp) is not int:
            continue
        try:
            expiry = datetime.fromtimestamp(stamp, timezone.utc)
        except (OverflowError, ValueError, OSError):
            continue
        fingerprint = hashlib.sha256(key.encode()).hexdigest()[:10]
        if fingerprint in seen:
            raise OSError("重置卡指纹重复")
        seen.add(fingerprint)
        credits.append(dict(fingerprint=fingerprint, status="available", expiresAt=expiry.isoformat()))
    count = summary["availableCount"]
    if len(credits) > count:
        raise OSError("重置卡数量与详情不一致")
    return dict(availableCount=count, credits=credits, detailsAvailable=bool(credits) or count == 0,
                fetchedAt=utcnow().isoformat(), codexFallback=True)


def read_credit_snapshot():
    return _read_account(True)


def read_account_snapshot():
    return _read_account(False)


def _read_account(cards):
    """Return only normalized quota fields. The RPC responses stay in memory."""
    binary = _find_codex()
    process = subprocess.Popen([str(binary), "app-server", "--listen", "stdio://"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               cwd=Path.home(), env=child_proxy_env(),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = threading.Timer(TIMEOUT_SECONDS, _kill, args=(process,))
    deadline.daemon = True
    deadline.start()
    try:
        _send(process, "initialize", 0, {"clientInfo": {
            "name": "codex_reset_card_desktop", "version": APP_VERSION}})
        _result(_receive(process, 0))
        _send(process, "initialized")
        _send(process, "account/read", 1, {"refreshToken": False})
        account_info = _result(_receive(process, 1))
        if "account" not in account_info:
            raise OSError("额度查询无法核对登录状态")
        account = account_info["account"]
        if cards and (not isinstance(account, dict) or account.get("type") not in ("chatgpt", "chatgptAuthTokens")):
            raise OSError("无法读取当前 ChatGPT 登录的重置卡")
        if account is None:
            return _snapshot({}, "请先在 Codex 登录 ChatGPT")
        if not isinstance(account, dict):
            raise OSError("无法识别 Codex 登录状态")
        if account.get("type") in {"apiKey", "amazonBedrock"}:
            return _snapshot({}, "当前登录方式无 ChatGPT 额度")
        if cards:
            _send(process, "account/rateLimits/read", 2)
            return _credit_snapshot(_result(_receive(process, 2)))
        response = _read_limits(process)
        error = response.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message", "")).lower()
            if any(word in detail for word in ("401", "unauthorized", "not logged in", "authentication required")):
                return _snapshot({}, "Codex 登录需要重新验证")
        return _snapshot(_result(response))
    finally:
        deadline.cancel()
        try:
            process.stdin.close()
            process.wait(timeout=1)
        except (subprocess.TimeoutExpired, OSError):
            _kill(process)
            process.wait()
        finally:
            process.stdout.close()
