"""Buy-back checklist: shows the Owner's own signals, and never passes a check it has no data for."""

import os
import sys
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import buyback_check as bc
import web_server

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 3, 13, 0, tzinfo=NY)


def bars(closes, day="2026-12-03"):
    idx = pd.date_range(f"{day} 09:30", periods=len(closes), freq="5min", tz=NY)
    return pd.DataFrame({"High": closes, "Close": closes}, index=idx)


RISING = [100 + i * 0.1 for i in range(42)]
FALLING = [100 - i * 0.1 for i in range(42)]
DIP = [100.0] * 10 + [90.0] * 22 + [90 + i * 0.3 for i in range(10)]  # falls 10%, then turns up


class TestBuybackCheck(unittest.TestCase):
    def run_check(self, data, usual=3.6, fee=None):
        with patch.object(bc, "_fetch_bars", side_effect=lambda s, *daily: data.get(f"{s} daily" if daily else s)), \
                patch.object(bc.borrow_fees, "latest", return_value=fee and {"fee_pct": fee, "day": "2026-12-03"}), \
                patch.object(bc, "round_trip_costs", return_value={"us_round_trip_pct": 1.13}), \
                patch.object(bc, "compute_historical_peak_profile", return_value={"morning_drop_p25_pct": usual}):
            out = bc.buyback_checklist("umac", now=NOW)
        return out, [c["ok"] for c in out["checks"]]

    def test_all_signals_met(self):
        out, ok = self.run_check({"UMAC": bars(DIP), "^VIX": bars(FALLING), "SPY": bars(RISING), "QQQ": bars(RISING)})
        self.assertEqual(ok, [True] * 5)
        self.assertEqual(out["as_of_et"], "12:55")
        self.assertIn("7.3% below the $100.00 high", out["checks"][0]["detail"])

    def test_all_signals_against(self):
        _, ok = self.run_check({"UMAC": bars([100 - i * 0.01 for i in range(42)]), "^VIX": bars(RISING),
                                "SPY": bars(FALLING), "QQQ": bars(FALLING)})
        self.assertEqual(ok, [False] * 5)

    def test_dip_smaller_than_fees_does_not_count(self):
        out, ok = self.run_check({"UMAC": bars([100.0] * 20 + [99.0] * 22)}, usual=0.5)
        self.assertIs(ok[0], False)
        self.assertIn("1.1% or more", out["checks"][0]["detail"])

    def test_missing_or_yesterdays_prices_are_unknown(self):
        out, ok = self.run_check({"UMAC": bars(DIP, day="2026-12-02"), "SPY": bars([], day="2026-12-03")})
        self.assertEqual(ok, [None] * 5)
        self.assertIsNone(out["as_of_et"])

    def test_borrow_cost_warnings(self):
        for fee, warn, word in ((None, False, "Unknown"), (0.7, False, "Normal"), (19.7, True, "High"), (45.0, True, "Very high")):
            out, ok = self.run_check({}, fee=fee)
            self.assertEqual(out["borrow"]["warn"], warn)
            self.assertIn(word, out["borrow"]["text"])
            self.assertEqual(len(ok), 6 if fee == 45.0 else 5)

    def test_recent_surge_counts_against_a_costly_stock(self):
        quiet = pd.DataFrame({"High": [101.0] * 40, "Low": [99.0] * 40, "Close": [100.0] * 40, "Volume": [1000] * 40})
        surge = quiet.copy()
        surge.loc[37] = [112.0, 100.0, 110.0, 5000]
        old = quiet.copy()
        old.loc[30] = [112.0, 100.0, 110.0, 5000]
        for daily, expected in ((quiet, True), (surge, False), (old, True), (quiet.head(10), None)):
            _, ok = self.run_check({"UMAC daily": daily}, fee=45.0)
            self.assertIs(ok[-1], expected)

    def test_endpoint(self):
        client = TestClient(web_server.app)
        self.assertEqual(client.get("/api/analytics/buyback/bad$ticker").status_code, 422)
        with patch.object(web_server.buyback_check, "buyback_checklist", return_value={"ticker": "UMAC"}):
            self.assertEqual(client.get("/api/analytics/buyback/UMAC").json(), {"ticker": "UMAC"})


if __name__ == "__main__":
    unittest.main()
