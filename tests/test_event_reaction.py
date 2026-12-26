"""How holdings moved on past macro release days."""

from datetime import date, datetime, timedelta
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from event_reaction import MIN_RELEASES, PAST_RELEASES, compute_event_reactions  # noqa: E402
from macro_calendar import NY_TZ  # noqa: E402

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=NY_TZ)
FED = "FOMC Rate Decision"
JOBS = "Non-Farm Payrolls"
GOOD_FRIDAY = pd.Timestamp("2026-04-03")


def _prices(moves, start="2024-11-26", end="2026-11-24", tz=None):
    """Closes that move 1% up and down on alternate days, except on the dates in ``moves``."""
    days = [d for d in pd.bdate_range(start, end) if d != GOOD_FRIDAY]
    changes = [moves.get(d.date().isoformat(), 0.01 if i % 2 else -0.01) for i, d in enumerate(days)]
    index = pd.DatetimeIndex(days)
    return pd.DataFrame({"Close": 100 * np.cumprod(1 + np.array(changes))}, index=index.tz_localize(tz) if tz else index)


def _row(result, event, ticker):
    return next(r for r in result["events"][event] if r["ticker"] == ticker)


class TestEventReactions(unittest.TestCase):
    def run_for(self, history, **kwargs):
        return compute_event_reactions([t for t in history if t != "SPY"], history, now_ny=NOW, calendar_path=None, **kwargs)

    def test_release_day_moves_are_measured_apart_from_normal_days(self):
        fed_days = PAST_RELEASES[FED]
        moves = {d: (0.04 if i < 10 else -0.04) for i, d in enumerate(fed_days)}
        history = {"SPY": _prices({}), "AAA": _prices(moves, tz="America/New_York")}
        res = self.run_for(history, next_event=FED)
        row = _row(res, FED, "AAA")
        self.assertEqual((row["releases"], row["up"]), (16, 10))
        self.assertEqual((row["typical_move_pct"], row["normal_move_pct"]), (4.0, 1.0))
        closes = history["AAA"]["Close"].to_numpy()
        at = [list(history["AAA"].index.date).index(date.fromisoformat(d)) for d in fed_days]
        self.assertAlmostEqual(row["next_5d_pct"], np.median([closes[i + 5] / closes[i] - 1 for i in at]) * 100, delta=0.06)
        self.assertEqual(res["events"][FED][0]["ticker"], "SPY")
        self.assertEqual(res["next_event"], FED)
        self.assertEqual(res["as_of"], "2026-11-24")
        json.dumps(res, allow_nan=False)

    def test_release_on_a_market_holiday_counts_the_next_session(self):
        res = self.run_for({"SPY": _prices({}), "AAA": _prices({"2026-04-06": 0.5}, start="2026-03-02")})
        with_jump = _row(res, JOBS, "AAA")
        res = self.run_for({"SPY": _prices({}), "AAA": _prices({"2026-04-06": -0.5}, start="2026-03-02")})
        self.assertEqual(with_jump["up"] - _row(res, JOBS, "AAA")["up"], 1)

    def test_too_few_releases_give_no_figures(self):
        res = self.run_for({"SPY": _prices({}), "NEW": _prices({}, start="2026-08-03")})
        row = _row(res, FED, "NEW")
        self.assertLess(row["releases"], MIN_RELEASES)
        self.assertEqual({row[k] for k in ("up", "typical_move_pct", "normal_move_pct", "next_5d_pct")}, {None})

    def test_unfinished_session_is_left_out(self):
        history = {"SPY": _prices({}, end="2026-10-28")}
        during = compute_event_reactions([], history, now_ny=datetime(2026, 10, 28, 15, 0, tzinfo=NY_TZ), calendar_path=None)
        after = compute_event_reactions([], history, now_ny=datetime(2026, 10, 29, 9, 0, tzinfo=NY_TZ), calendar_path=None)
        self.assertEqual((during["as_of"], after["as_of"]), ("2026-10-27", "2026-10-28"))
        self.assertEqual(_row(after, FED, "SPY")["releases"] - _row(during, FED, "SPY")["releases"], 1)

    def test_calendar_releases_join_the_history_once_they_have_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "calendar.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump([
                    {"name": FED, "date": "2026-11-18", "time_et": "14:00", "tier": "TIER_1"},
                    {"name": FED, "date": "2026-12-09", "time_et": "14:00", "tier": "TIER_1"},
                ], f)
            res = compute_event_reactions([], {"SPY": _prices({})}, now_ny=NOW, calendar_path=path)
        self.assertEqual(_row(res, FED, "SPY")["releases"], len(PAST_RELEASES[FED]) + 1)

    def test_no_history_and_unmeasured_next_event(self):
        self.assertFalse(self.run_for({})["available"])
        self.assertIsNone(self.run_for({"SPY": _prices({})}, next_event="ISM Services PMI")["next_event"])

    def test_past_dates_are_ordered_weekdays(self):
        for name, days in PAST_RELEASES.items():
            parsed = [date.fromisoformat(d) for d in days]
            self.assertEqual(parsed, sorted(set(parsed)), name)
            self.assertTrue(all(d.weekday() < 5 for d in parsed), name)
            self.assertTrue(all(b - a > timedelta(days=14) for a, b in zip(parsed, parsed[1:])), name)


class TestEventReactionsInPayloads(unittest.TestCase):
    def test_council_gets_only_the_next_release_and_the_dashboard_gets_all(self):
        import fetch_stocks
        import web_server

        analytics = {"positions": [{"ticker": "AAA"}], "macro_calendar": {"next_event": {"name": "US CPI"}}}
        with patch.object(fetch_stocks.cache, "history", {"SPY": _prices({}), "AAA": _prices({})}):
            full = web_server._with_event_reactions(analytics)["event_reactions"]
            council = web_server._with_event_reactions(analytics, next_event_only=True)
            other = web_server._with_event_reactions(
                {**analytics, "macro_calendar": {"next_event": {"name": "JOLTS"}}}, next_event_only=True
            )
        self.assertEqual(set(full["events"]), set(PAST_RELEASES))
        self.assertEqual(list(council["event_reactions"]["events"]), ["US CPI"])
        self.assertNotIn("event_reactions", other)
        _, compact, _ = web_server._compact_data_packet_for_llm([], council, [])
        self.assertIn("No rule, stop, veto or position size", compact["event_reactions"]["context_note"])
        self.assertEqual(len(compact["event_reactions"]["events"]["US CPI"]), 2)


if __name__ == "__main__":
    unittest.main()
