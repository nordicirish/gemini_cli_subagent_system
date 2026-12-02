"""
Owner-approved Amendment A-3 (RATES_CREDIT_STRESS_GATE) enforced in the deterministic analytics
bundle and trade plan: new-BUY size cap (stricter of A-3 and the ENH_47 macro shield, never
stacked), WARNING setup blocks, fail-closed handling of unknown state, and payload exposure.
"""

import json
import os
import sys
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from analytics_engine import AnalyticsEngine, compute_new_buy_limits  # noqa: E402

NY_TZ = ZoneInfo("America/New_York")
# Far from any Tier-1 release in macro_calendar.DEFAULT_MACRO_EVENTS -> shield inactive.
QUIET_DAY = datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ)
SHIELD_OFF = {"shield_active": False, "sizing_dampener": 1.0}
SHIELD_24H = {"shield_active": True, "sizing_dampener": 0.5}
SHIELD_48H = {"shield_active": True, "sizing_dampener": 0.75}


def _rcs(state):
    return {"state": state}


def _row(ticker, **extra):
    base = {"ticker": ticker, "price": 50.0, "price_validity": "VALID", "freshness": "CURRENT",
            "vwap": 49.0, "trend": "FLAT", "rsi": 55.0, "rvol": 1.0}
    base.update(extra)
    return base


def _state():
    return {
        "status": "OPEN",
        "tickers": [
            _row("EPX", gap_percent=12.0, rvol=4.0),                       # EPISODIC_PIVOT
            _row("MRV", rsi=30.0, distance_from_vwap=-2.0, trend="DOWN"),  # MEAN_REVERSION
        ],
    }


SSOT = {"portfolio_snapshot": [], "watched_tickers": ["EPX", "MRV"], "unallocated_cash_eur": "1000.00"}


class TestComputeNewBuyLimits(unittest.TestCase):
    def test_a3_caps_by_state(self):
        self.assertEqual(compute_new_buy_limits(_rcs("CALM"), SHIELD_OFF)["size_cap"], "1.00")
        watch = compute_new_buy_limits(_rcs("WATCH"), SHIELD_OFF)
        self.assertEqual((watch["size_cap"], watch["binding_rule"], watch["blocked_setups"]), ("0.75", "A-3", []))
        warn = compute_new_buy_limits(_rcs("WARNING"), SHIELD_OFF)
        self.assertEqual((warn["size_cap"], warn["binding_rule"]), ("0.50", "A-3"))
        self.assertEqual(warn["blocked_setups"], ["MOMENTUM_BREAKOUT", "EPISODIC_PIVOT"])

    def test_stricter_cap_wins_and_caps_never_stack(self):
        both = compute_new_buy_limits(_rcs("WARNING"), SHIELD_24H)
        self.assertEqual(both["size_cap"], "0.50")  # not 0.25
        macro_wins = compute_new_buy_limits(_rcs("WATCH"), SHIELD_24H)
        self.assertEqual((macro_wins["size_cap"], macro_wins["binding_rule"]), ("0.50", "ENH_47"))
        a3_wins = compute_new_buy_limits(_rcs("WARNING"), SHIELD_48H)
        self.assertEqual((a3_wins["size_cap"], a3_wins["binding_rule"]), ("0.50", "A-3"))
        self.assertEqual(a3_wins["macro_shield_cap"], "0.75")

    def test_unknown_state_gives_no_relief_and_is_flagged(self):
        for rcs in (_rcs("UNAVAILABLE"), None, {"state": "bogus"}):
            with self.subTest(rcs=rcs):
                off = compute_new_buy_limits(rcs, SHIELD_OFF)
                self.assertEqual(off["size_cap"], "1.00")
                self.assertEqual(off["unknown_inputs"], ["rates_credit_stress"])
                self.assertIsNone(off["rates_credit_stress_cap"])
                self.assertEqual(compute_new_buy_limits(rcs, SHIELD_48H)["size_cap"], "0.75")

    def test_inactive_or_malformed_macro_dampener_is_ignored(self):
        self.assertEqual(compute_new_buy_limits(_rcs("CALM"), {"shield_active": False, "sizing_dampener": 0.5})["size_cap"], "1.00")
        for bad in (None, "abc", 0, 1.5, True):
            with self.subTest(bad=bad):
                self.assertEqual(compute_new_buy_limits(_rcs("CALM"), {"shield_active": True, "sizing_dampener": bad})["size_cap"], "1.00")


class TestA3InAnalyticsBundle(unittest.TestCase):
    def _evaluate(self, state):
        with patch("bond_stress.safe_council_summary", return_value=_rcs(state)):
            engine = AnalyticsEngine()
            return engine, engine.evaluate(_state(), ssot=SSOT, ny_dt=QUIET_DAY)

    def test_warning_blocks_episodic_pivot_but_not_mean_reversion(self):
        _, bundle = self._evaluate("WARNING")
        by_sym = {w["ticker"]: w for w in bundle["watchlist_signals"]}
        self.assertEqual(by_sym["EPX"]["setup"], "EPISODIC_PIVOT")
        self.assertFalse(by_sym["EPX"]["strategy_permissible"])
        self.assertEqual(by_sym["EPX"]["blocked_by"], "A-3")
        self.assertEqual(by_sym["MRV"]["setup"], "MEAN_REVERSION")
        self.assertNotIn("blocked_by", by_sym["MRV"])
        self.assertEqual(bundle["new_buy_limits"]["size_cap"], "0.50")

    def test_calm_leaves_watchlist_untouched(self):
        _, bundle = self._evaluate("CALM")
        epx = next(w for w in bundle["watchlist_signals"] if w["ticker"] == "EPX")
        self.assertNotIn("blocked_by", epx)
        self.assertEqual(bundle["new_buy_limits"]["size_cap"], "1.00")
        self.assertEqual(bundle["global_vetoes"], [])  # A-3 is a cap, never a global veto

    def test_trade_plan_and_council_payloads_carry_limits(self):
        with patch("bond_stress.safe_council_summary", return_value=_rcs("WATCH")):
            engine = AnalyticsEngine()
            plan = engine.build_execution_plan(_state(), ssot=SSOT, ny_dt=QUIET_DAY)
            router = json.loads(engine.format_state_validation_router_response(_state(), ssot=SSOT, ny_dt=QUIET_DAY))
            regime = json.loads(engine.format_regime_engine_response(_state(), ssot=SSOT, ny_dt=QUIET_DAY))
            enforcer = json.loads(engine.format_rule_enforcer_response(_state(), ssot=SSOT, ny_dt=QUIET_DAY))
        self.assertEqual(plan["new_buy_limits"]["size_cap"], "0.75")
        risk = router["EXECUTION_PAYLOAD"]["risk_metrics"]
        self.assertIn("A-3", risk["active_mandates"])
        self.assertEqual(risk["new_buy_limits"]["binding_rule"], "A-3")
        self.assertEqual(regime["New_Buy_Limits"]["size_cap"], "0.75")
        self.assertEqual(enforcer["new_buy_limits"]["size_cap"], "0.75")
        self.assertEqual(enforcer["verdict"], "CLEAR")  # a WATCH cap must not flip the verdict to VETO

    def test_calm_does_not_list_a3_as_active_mandate(self):
        with patch("bond_stress.safe_council_summary", return_value=_rcs("CALM")):
            router = json.loads(AnalyticsEngine().format_state_validation_router_response(_state(), ssot=SSOT, ny_dt=QUIET_DAY))
        self.assertNotIn("A-3", router["EXECUTION_PAYLOAD"]["risk_metrics"]["active_mandates"])


if __name__ == "__main__":
    unittest.main()
