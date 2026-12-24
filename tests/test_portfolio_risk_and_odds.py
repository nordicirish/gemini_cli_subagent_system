"""Portfolio risk, prediction-market odds, and past decisions returned with their results."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import lesson_memory  # noqa: E402
import prediction_markets  # noqa: E402
from portfolio_risk import compute_portfolio_risk  # noqa: E402


def _hist(returns, tz=None):
    closes = 100 * np.cumprod(1 + np.asarray(returns))
    return pd.DataFrame({"Close": closes}, index=pd.bdate_range("2026-06-01", periods=len(closes), tz=tz))


def _pos(ticker, value):
    return {"ticker": ticker, "valuation": {"market_value_usd": value}}


class TestPortfolioRisk(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        base = rng.normal(0, 0.03, 80)
        self.history = {
            "AAA": _hist(base),
            "BBB": _hist(base + rng.normal(0, 0.003, 80), tz="America/New_York"),
            "CCC": _hist(rng.normal(0, 0.005, 80)),
            "NEW": _hist(base[:10]),
        }

    def test_finds_the_pair_that_moves_together_and_who_carries_the_risk(self):
        res = compute_portfolio_risk([_pos("AAA", 100), _pos("BBB", 100), _pos("CCC", 200), _pos("NEW", 50)], self.history)
        self.assertTrue(res["available"])
        self.assertEqual(res["most_correlated"][0]["tickers"], ["AAA", "BBB"])
        self.assertGreater(res["most_correlated"][0]["correlation"], 0.95)
        self.assertAlmostEqual(sum(h["risk_share_pct"] for h in res["holdings"]), 100, delta=0.3)
        calm = next(h for h in res["holdings"] if h["ticker"] == "CCC")
        self.assertEqual(calm["weight_pct"], 50.0)
        self.assertLess(calm["risk_share_pct"], 10)
        self.assertEqual(res["not_measured"], ["NEW"])

    def test_unavailable_with_fewer_than_two_measurable_holdings(self):
        res = compute_portfolio_risk([_pos("AAA", 100), {"ticker": "BBB", "valuation": None}], self.history)
        self.assertFalse(res["available"])
        self.assertEqual(res["not_measured"], ["BBB"])


class TestPredictionOdds(unittest.TestCase):
    def test_keeps_open_well_formed_markets_by_volume(self):
        def market(question, **over):
            return {"question": question, "outcomes": '["Yes", "No"]', "outcomePrices": '["0.76", "0.24"]',
                    "endDate": "2999-01-01T00:00:00Z", "closed": False, "volumeNum": 10, **over}

        events = [{"markets": [
            market("thin"), market("deep", volumeNum=900, oneWeekPriceChange=-0.05), market("closed", closed=True),
            market("ended", endDate="2020-01-01T00:00:00Z"), market("bad", outcomePrices='["x"]'), market("odd", outcomePrices='["1.4", "0"]'),
        ]}]
        with patch.object(prediction_markets, "_http_get", return_value={"events": events}) as get:
            res = prediction_markets.fetch_prediction_odds("  Fed   decision ")
        self.assertEqual(get.call_args.args[0]["q"], "Fed decision")
        self.assertEqual([m["question"] for m in res["markets"]], ["deep", "thin"])
        self.assertEqual(res["markets"][0]["odds_pct"], {"Yes": 76.0, "No": 24.0})
        self.assertEqual(res["markets"][0]["first_outcome_1w_change_pts"], -5.0)

    def test_network_failure_is_reported(self):
        with patch.object(prediction_markets, "_http_get", side_effect=OSError("down")):
            self.assertEqual(prediction_markets.fetch_prediction_odds("recession")["status"], "error")


class TestDecisionOutcomesInMemory(unittest.TestCase):
    LOG = [  # SQLite shape, newest first
        {"session_id": "t2", "ticker": "UMAC", "action_proposed": "TRIM", "votes": {"agreement_score_sa": 0.9},
         "transcript_text": "[TRIM] UMAC — lock in gains near resistance", "timestamp": "2026-11-24T15:00:00+00:00"},
        {"session_id": "t1", "ticker": "UMAC", "action_proposed": "HOLD", "votes": {"agreement_score_sa": 0.9},
         "transcript_text": "[HOLD] UMAC — drone demand intact", "timestamp": "2026-11-02T15:00:00+00:00"},
        {"session_id": "t0", "ticker": "UMAC", "action_proposed": "BUY", "votes": {},
         "transcript_text": "[BUY] UMAC — valid recommendation without S_A", "timestamp": "2026-11-02T14:00:00+00:00"},
        {"session_id": "a0", "ticker": "UMAC", "action_proposed": "TRIM", "decision_outcome": "ALERT_FIRED",
         "votes": {"source": "alert_sentinel", "rule_id": "mandate:test"},
         "transcript_text": "[ALERT] UMAC — alert sentinel noise", "timestamp": "2026-11-02T15:30:00+00:00"},
    ]

    def test_search_returns_logged_decisions_with_their_results(self):
        idx = pd.bdate_range("2026-11-02", periods=6, tz="America/New_York")
        hist = {"UMAC": pd.DataFrame({"Close": [10, 10.1, 10.2, 10.3, 10.4, 11.0]}, index=idx),
                "SPY": pd.DataFrame({"Close": [100.0] * 5 + [102.0]}, index=idx)}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(lesson_memory, "_persistence_loader", return_value=([], self.LOG)), \
                patch.object(lesson_memory, "_outcomes_cache", (0.0, {})), \
                patch("decision_backtester._default_history_provider", side_effect=hist.get):
            memory = lesson_memory.LessonMemory(
                os.path.join(tmp, "index.json"), use_dense=False, outcome_loader=lesson_memory.decision_outcomes)
            res = memory.search("UMAC", ticker="UMAC")
        outcomes = {r["trade_state"]: r["outcome"] for r in res["results"]}
        self.assertEqual(
            outcomes,
            {
                "BUY": "RIGHT: +10.0% in 5 sessions, +8.0 pts vs SPY",
                "HOLD": "RIGHT: +10.0% in 5 sessions, +8.0 pts vs SPY",
                "TRIM": "not known yet",
            },
        )
        self.assertNotIn("alert sentinel noise", json.dumps(res))

    def test_search_still_works_when_outcomes_fail(self):
        def broken():
            raise OSError("no prices")

        with tempfile.TemporaryDirectory() as tmp:
            memory = lesson_memory.LessonMemory(
                os.path.join(tmp, "index.json"), use_dense=False, source_loader=lambda: ([], self.LOG), outcome_loader=broken)
            res = memory.search("UMAC drone")
        self.assertEqual(res["status"], "ok")
        self.assertNotIn("outcome", res["results"][0])


if __name__ == "__main__":
    unittest.main()
