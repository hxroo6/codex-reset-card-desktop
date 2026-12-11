"""Regression coverage for personal quota timestamps and source selection."""

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from unittest.mock import patch, call
from natural_api import _snapshot, _read_limits, _credit_snapshot
from natural_floating import quota_window_view
from natural_reset import read_natural_snapshot


NOW = datetime(2026, 11, 29, 0, 30, tzinfo=timezone.utc)
RESET_AT = "2026-11-29T01:00:00+00:00"


class NaturalResetTests(unittest.TestCase):
    def test_quota_alias_uses_model_name_without_merging_windows(self):
        bucket = {"normalModelSlug": "gpt-example", "primary": {"resetsAt": RESET_AT}}
        windows = _snapshot({"rateLimitsByLimitId": {"a": bucket, "b": bucket}})["windows"]
        self.assertEqual([(w["bucketId"], w["bucketLabel"]) for w in windows],
                         [("a", "gpt-example"), ("b", "gpt-example")])

    def test_lightweight_poll_falls_back_only_for_invalid_params(self):
        with patch("natural_api._send") as send, patch("natural_api._receive") as receive:
            receive.side_effect = [{"error": {"code": -32602}}, {"result": {}}, {"error": {"code": 401}}]
            self.assertEqual(_read_limits(None), {"result": {}})
            self.assertEqual(send.call_args_list, [
                call(None, "account/rateLimits/read", 2, {"excludeResetCreditDetails": True}),
                call(None, "account/rateLimits/read", 3)])
            self.assertEqual(_read_limits(None)["error"]["code"], 401)
            self.assertEqual(send.call_count, 3)

    def test_reset_credit_projection(self):
        card = dict(id="private-credit-id", status="available", resetType="codexRateLimits",
                    expiresAt=int(NOW.timestamp()))
        summary = dict(availableCount=3, credits=[card, dict(card, expiresAt=None),
                                                  dict(card, status="redeemed"), dict(card, resetType="unknown")])
        data = _credit_snapshot({"rateLimitResetCredits": summary})
        self.assertEqual(len(data["credits"]), 1)
        self.assertEqual(data["availableCount"], 3)
        self.assertNotIn(card["id"], str(data))
        self.assertEqual(data["credits"][0]["expiresAt"], NOW.isoformat())
        summary["credits"] = None
        self.assertFalse(_credit_snapshot({"rateLimitResetCredits": summary})["detailsAvailable"])

    def test_primary_can_be_the_only_weekly_window(self):
        data = _snapshot({
            "rateLimitsByLimitId": {
                "codex": {"primary": {"windowDurationMins": 10080, "resetsAt": RESET_AT}, "secondary": None},
            },
            "rateLimitResetCredits": {"availableCount": 5},
        })
        self.assertEqual(len(data["windows"]), 1)
        self.assertEqual(data["windows"][0]["minutes"], 10080)
        self.assertEqual(data["windows"][0]["label"], "周窗口")
        self.assertNotIn("rateLimitResetCredits", data)

    def test_model_quota_remains_separate_from_the_shared_bucket(self):
        model_reset = "2026-11-29T03:00:00+00:00"
        data = _snapshot({
            "rateLimitsByLimitId": {
                "codex_other": {"limitName": "独立模型额度", "primary": {"resetsAt": model_reset}},
                "codex": {"primary": {"resetsAt": RESET_AT}},
            },
            "rateLimits": {"limitId": "codex", "primary": {"resetsAt": model_reset}},
        })
        self.assertEqual([(w["bucketId"], w["slot"], w["resetsAt"]) for w in data["windows"]],
                         [("codex", "primary", RESET_AT), ("codex_other", "primary", model_reset)])
        self.assertEqual(data["windows"][1]["bucketLabel"], "独立模型额度")

    def test_named_legacy_bucket_is_available_without_multi_bucket_map(self):
        data = _snapshot({"rateLimits": {"limitId": "codex_other",
                                         "primary": {"resetsAt": RESET_AT}}})
        self.assertEqual([w["bucketId"] for w in data["windows"]], ["codex_other"])

    def test_missing_timezone_is_ignored_and_elapsed_time_never_rolls_forward(self):
        data = _snapshot({"rateLimits": {"primary": {"resetsAt": RESET_AT},
                                         "secondary": {"resetsAt": "2026-11-29T01:00:00"}}})
        self.assertEqual(len(data["windows"]), 1)
        window = data["windows"][0]
        self.assertEqual(quota_window_view(window, NOW)[1], "00:30:00")
        after = datetime(2026, 11, 29, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(quota_window_view(window, after)[1], "已到点，待更新")
        self.assertIn("2026-11-29 09:00:00", quota_window_view(window, after)[2])

    def test_fallback_uses_one_snapshot_and_labels_unverified_account(self):
        def entry(stamp, slot):
            return {"timestamp": stamp, "type": "event_msg", "payload": {
                "type": "token_count", "rate_limits": {"limit_id": "codex", slot: {"resets_at": RESET_AT}}}}

        with TemporaryDirectory() as folder:
            home = Path(folder)
            day = home / "sessions" / NOW.astimezone().strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            earlier = entry("2026-11-29T00:01:00Z", "primary")
            current = entry("2026-11-29T00:02:00Z", "secondary")
            (day / "rollout-demo.jsonl").write_text(
                json.dumps(earlier) + "\n" + json.dumps(current) + "\n{", encoding="utf-8")
            result = read_natural_snapshot(home, NOW)

        self.assertIn("账号未核实", result["source"])
        self.assertEqual([window["slot"] for window in result["windows"]], ["secondary"])
