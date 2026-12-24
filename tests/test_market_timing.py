"""
Time-of-day alert context (`python/market_timing.py`): scheduled data releases, the generic 10:00 ET slot,
and the European cash close derived from the London clock (11:30 ET, or 12:30 ET in US/UK DST-mismatch weeks).
Context only: tags are attached to fired alerts and never block them.
"""

from datetime import datetime
import json
import os
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from alert_monitor import AlertMonitor  # noqa: E402
import macro_calendar  # noqa: E402
import market_timing  # noqa: E402

NY = ZoneInfo("America/New_York")


def _ny(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=NY)


class TestMarketTiming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cal = os.path.join(self.tmp.name, "macro_calendar.json")
        with open(self.cal, "w", encoding="utf-8") as fh:
            json.dump([
                {"name": "FOMC Rate Decision", "date": "2025-12-10", "time_et": "14:00", "tier": "TIER_1"},
                {"name": "ISM Manufacturing", "date": "2025-12-01", "time_et": "10:00", "tier": "TIER_2"},
            ], fh)

    def tearDown(self):
        self.tmp.cleanup()

    def kinds(self, dt):
        return [t["kind"] for t in market_timing.timing_context(dt, self.cal)]

    def test_european_close_follows_the_london_clock(self):
        self.assertEqual(market_timing.european_close_et(_ny(2025, 12, 1, 9, 0)).strftime("%H:%M"), "11:30")
        self.assertEqual(market_timing.european_close_et(_ny(2026, 7, 1, 9, 0)).strftime("%H:%M"), "11:30")
        # US on daylight time from 2026-03-08, UK only from 2026-03-29.
        self.assertEqual(market_timing.european_close_et(_ny(2026, 3, 16, 9, 0)).strftime("%H:%M"), "12:30")

    def test_tags_inside_windows_only(self):
        self.assertEqual(self.kinds(_ny(2025, 12, 2, 11, 25)), ["european_close"])
        self.assertEqual(self.kinds(_ny(2025, 12, 2, 11, 45)), [])
        self.assertEqual(self.kinds(_ny(2026, 3, 16, 11, 30)), [], "mismatch week: close is 12:30 ET")
        self.assertEqual(self.kinds(_ny(2026, 3, 16, 12, 35)), ["european_close"])
        self.assertEqual(self.kinds(_ny(2025, 12, 2, 13, 0)), [])
        self.assertEqual(self.kinds(_ny(2025, 12, 6, 11, 30)), [], "weekends carry no tags")

    def test_named_release_replaces_generic_ten_am_tag(self):
        named = market_timing.timing_context(_ny(2025, 12, 1, 10, 3), self.cal)
        self.assertEqual(len(named), 1)
        self.assertIn("ISM Manufacturing", named[0]["text"])
        generic = market_timing.timing_context(_ny(2025, 12, 2, 10, 3), self.cal)
        self.assertEqual(len(generic), 1)
        self.assertIn("10:00 ET data-release slot", generic[0]["text"])
        self.assertEqual(self.kinds(_ny(2025, 12, 2, 10, 12)), [])

    def test_fomc_window_covers_the_press_conference(self):
        self.assertEqual(self.kinds(_ny(2025, 12, 10, 14, 35)), ["data_release"])
        self.assertEqual(self.kinds(_ny(2025, 12, 10, 14, 50)), [])

    def test_fired_alert_carries_context_without_being_blocked(self):
        monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers.json"), timing_calendar_path=self.cal)
        monitor.upsert_rules([{"ticker": "AKAM", "metric": "price", "op": ">=", "target": 91.0,
                               "label": "Manual 91", "one_shot": True}], source="manual")
        row = {"ticker": "AKAM", "price": 91.2, "price_validity": "VALID", "freshness": "CURRENT"}
        fired = monitor.evaluate_snapshot([row], market_status="OPEN", now_ts=_ny(2025, 12, 2, 11, 31).timestamp())
        self.assertEqual(len(fired), 1)
        self.assertEqual([t["kind"] for t in fired[0]["timing_context"]], ["european_close"])
        self.assertIn(" · ⏱ fired near the European close (11:30 ET)", fired[0]["message"])
        self.assertTrue(fired[0]["message"].startswith("AKAM: Manual 91 (price=91.20 >= 91.00)"))

    def test_alert_outside_windows_is_unchanged(self):
        monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers2.json"), timing_calendar_path=self.cal)
        monitor.upsert_rules([{"ticker": "AKAM", "metric": "price", "op": ">=", "target": 91.0,
                               "label": "Manual 91", "one_shot": True}], source="manual")
        row = {"ticker": "AKAM", "price": 91.2, "price_validity": "VALID", "freshness": "CURRENT"}
        fired = monitor.evaluate_snapshot([row], market_status="OPEN", now_ts=_ny(2025, 12, 2, 13, 15).timestamp())
        self.assertNotIn("timing_context", fired[0])
        self.assertEqual(fired[0]["message"], "AKAM: Manual 91 (price=91.20 >= 91.00)")


class TestTier2Calendar(unittest.TestCase):
    """ISM / JOLTS are Tier-2: they tag alerts but never touch the ENH_47 shield."""

    def test_default_calendar_tags_combined_10am_releases(self):
        tags = market_timing.timing_context(_ny(2026, 12, 1, 10, 4), calendar_path="__nonexistent__.json")
        self.assertEqual(len(tags), 1)
        self.assertIn("ISM Manufacturing PMI + JOLTS releases (10:00 ET)", tags[0]["text"])
        services = market_timing.timing_context(_ny(2026, 12, 3, 10, 1), calendar_path="__nonexistent__.json")
        self.assertIn("ISM Services PMI release", services[0]["text"])

    def test_tier2_events_never_drive_the_shield(self):
        with tempfile.TemporaryDirectory() as td:
            # A Tier-2-only custom file merges with defaults: JOLTS (22h away) never triggers the
            # shield AND never wipes out default Tier-1 events (Non-Farm Payrolls on 4 Dec).
            only_t2 = os.path.join(td, "t2.json")
            with open(only_t2, "w", encoding="utf-8") as fh:
                json.dump([{"name": "JOLTS", "date": "2026-12-01", "time_et": "10:00", "tier": "TIER_2"}], fh)
            status = macro_calendar.get_macro_calendar_status(now_ny=_ny(2026, 11, 30, 12, 0), calendar_path=only_t2)
            self.assertFalse(status["shield_active"])
            self.assertEqual(status["next_event"]["name"], "Non-Farm Payrolls")
            self.assertTrue(all(e.get("tier") == "TIER_1" for e in status["upcoming_events"]))

            # Even when no Tier-1 events follow at all, a Tier-2 release inside 24h stays shield-off.
            future_t2 = os.path.join(td, "future_t2.json")
            with open(future_t2, "w", encoding="utf-8") as fh:
                json.dump([{"name": "JOLTS", "date": "2028-06-02", "time_et": "10:00", "tier": "TIER_2"}], fh)
            future_status = macro_calendar.get_macro_calendar_status(
                now_ny=_ny(2028, 6, 1, 12, 0), calendar_path=future_t2
            )
            self.assertFalse(future_status["shield_active"])
            self.assertIsNone(future_status["next_event"])
            self.assertEqual(future_status["upcoming_events"], [])

        # Default calendar: 1 Dec ISM/JOLTS is closer than NFP (4 Dec), but the shield still keys off NFP.
        default = macro_calendar.get_macro_calendar_status(now_ny=_ny(2026, 11, 30, 12, 0), calendar_path="__nonexistent__.json")
        self.assertEqual(default["next_event"]["name"], "Non-Farm Payrolls")
        self.assertTrue(all(e.get("tier") == "TIER_1" for e in default["upcoming_events"]))


if __name__ == "__main__":
    unittest.main()
