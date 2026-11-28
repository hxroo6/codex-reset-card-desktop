"""Read the latest Codex usage snapshot without persisting any session content."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import sqlite3
from datetime import datetime, timedelta, timezone


UTC = timezone.utc
LOCAL_SOURCE = "本机会话（账号未核实）"
MAX_FILES = 12
TAIL_BYTES = 512 * 1024
MAX_AGE = timedelta(days=8)
TOKEN_COUNT = re.compile(rb'"type"\s*:\s*"token_count"')


def _time(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return datetime.fromtimestamp(value, UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC)
    except (OSError, ValueError, OverflowError):
        pass
    return None


def parse_windows(rate_limits):
    """Normalize reported windows from either the app server or a token event."""
    windows = []
    if not isinstance(rate_limits, dict):
        return windows
    for slot in ("primary", "secondary"):
        raw = rate_limits.get(slot)
        if not isinstance(raw, dict):
            continue
        reset = _time(raw.get("resets_at", raw.get("resetsAt")))
        if reset is None:
            continue
        minutes = raw.get("window_minutes", raw.get("windowDurationMins"))
        if type(minutes) is not int or minutes <= 0:
            minutes = None
        if minutes == 10080:
            label = "周窗口"
        elif minutes and minutes % 60 == 0:
            label = f"{minutes // 60} 小时窗口"
        elif minutes:
            label = f"{minutes} 分钟窗口"
        else:
            label = "主窗口" if slot == "primary" else "次窗口"
        used = raw.get("used_percent", raw.get("usedPercent"))
        if type(used) not in (int, float) or not 0 <= used <= 100 or not math.isfinite(used):
            used = None
        windows.append({"slot": slot, "minutes": minutes, "label": label,
                        "resetsAt": reset.isoformat(), "usedPercent": used})
    return windows


def _session_files(home, now):
    """An old thread can still be active. Use its indexed path, not its creation day."""
    root = (home / "sessions").resolve()
    database = home / "state_5.sqlite"
    if database.is_file():
        try:
            connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.5)
            try:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(threads)")}
                owner = "creator_account_id" if "creator_account_id" in columns else "NULL"
                records = connection.execute(
                    f"SELECT rollout_path, {owner} FROM threads WHERE archived=0 "
                    "AND model_provider='openai' ORDER BY updated_at DESC LIMIT ?", (MAX_FILES,)
                ).fetchall()
            finally:
                connection.close()
            paths = []
            for raw, owner_id in records:
                if not isinstance(raw, str):
                    continue
                path = Path(os.path.normpath(raw.removeprefix("\\\\?\\")))
                if path.suffix != ".jsonl" or not path.is_relative_to(root):
                    continue
                path = path.resolve()
                if path.is_relative_to(root) and path.is_file():
                    paths.append((path, owner_id))
            if paths:
                return paths
        except (sqlite3.Error, OSError, RuntimeError):
            pass
    found = []
    for days in range(MAX_AGE.days + 1):
        date = now.astimezone().date() - timedelta(days=days)
        for path in (root / date.strftime("%Y/%m/%d")).glob("rollout-*.jsonl"):
            try:
                if path.resolve().is_relative_to(root) and path.is_file():
                    found.append((path.stat().st_mtime, path))
            except (OSError, RuntimeError):
                continue
    return [(path, None) for _, path in sorted(found, reverse=True)[:MAX_FILES]]


def _latest_record(path, now):
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        start = max(0, size - TAIL_BYTES)
        stream.seek(start)
        lines = stream.read(TAIL_BYTES).splitlines()
    # Ignore a partial line at the start of a large tail.
    for line in reversed(lines[1:] if start else lines):
        if not TOKEN_COUNT.search(line[:1024]) or b'"rate_limits"' not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if not isinstance(record, dict) or record.get("type") != "event_msg":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        limits = payload.get("rate_limits")
        if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
            continue
        observed = _time(record.get("timestamp"))
        if observed is not None and now - MAX_AGE <= observed <= now:
            return observed, parse_windows(limits)
    return None


def read_natural_snapshot(codex_home=None, now=None):
    """Return one recent observation. Never combine windows from different records."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    home = Path(codex_home or os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    result = {"source": LOCAL_SOURCE, "observedAt": None, "windows": [], "status": "尚无近期额度记录"}
    # After a sign-in change even the newest old observation may be from another
    # account. File metadata suffices, and no credential file is opened.
    try:
        auth_time = datetime.fromtimestamp((home / "auth.json").stat().st_mtime, UTC)
    except FileNotFoundError:
        auth_time = None
    except OSError:
        return dict(result, status="无法核对登录更新时间")
    candidates = []
    try:
        for path, owner in _session_files(home, now):
            try:
                item = _latest_record(path, now)
            except OSError:
                continue
            if item:
                observed, windows = item
                if auth_time and observed < auth_time:
                    result["status"] = "登录信息变更，等待新记录"
                    continue
                candidates.append((observed, windows, owner))
    except OSError:
        return dict(result, status="无法读取本机会话记录")
    if not candidates:
        return result
    if len({owner for _, _, owner in candidates if owner}) > 1:
        return dict(result, status="检测到多个账号，等待在线查询")
    stamp, windows, _ = max(candidates, key=lambda item: item[0])
    return dict(result, observedAt=stamp.isoformat(), windows=windows,
                status="最近一次会话记录" if windows else "此记录未提供重置时间")
