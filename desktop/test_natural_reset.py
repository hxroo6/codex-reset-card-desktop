"""Regression coverage for personal quota timestamps and source selection."""

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from natural_api import _snapshot
from natural_floating import quota_window_view
from natural_reset import read_natural_snapshot


NOW = datetime(2026, 11, 29, 0, 30, tzinfo=timezone.utc)
RESET_AT = "2026-11-29T01:00:00+00:00"


class NaturalResetTests(unittest.TestCase):
    def test_primary_can_be_the_only_weekly_window(self):
        data = _snapshot({
            "rateLimitsByLimitId": {
                "codex": {"primary": {"windowDurationMins": 10080, "resetsAt": RESET_AT}, "secondary": None},
                "codex_other": {"primary": {"windowDurationMins": 300, "resetsAt": RESET_AT}},
            },
            "rateLimitResetCredits": {"availableCount": 5},
        })
        self.assertEqual(len(data["windows"]), 1)
        self.assertEqual(data["windows"][0]["minutes"], 10080)
        self.assertEqual(data["windows"][0]["label"], "周窗口")
        self.assertNotIn("rateLimitResetCredits", data)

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
