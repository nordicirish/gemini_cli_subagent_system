"""Unit & Integration Tests for Phase 2 Python Analytics Offload."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import web_server  # noqa: E402
from alert_monitor import AlertMonitor  # noqa: E402
from analytics_engine import AnalyticsEngine  # noqa: E402
from decision_backtester import backtest_decision_log, extract_chat_recommendations  # noqa: E402
from sec_edgar import fetch_recent_sec_filings  # noqa: E402


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


class TestDeterministicSubEngines(unittest.TestCase):
    def test_deterministic_engines_skip_llm_and_work_in_ask_council(self):
        self.assertTrue(getattr(web_server.regime_engine, "_is_deterministic_python", False))
        self.assertTrue(getattr(web_server.gex_engine, "_is_deterministic_python", False))
        self.assertTrue(getattr(web_server.technical_validator, "_is_deterministic_python", False))
        self.assertTrue(getattr(web_server.regime_engine, "_is_read_only_deliberative", False))
        self.assertTrue(getattr(web_server.gex_engine, "_is_read_only_deliberative", False))
        self.assertTrue(getattr(web_server.technical_validator, "_is_read_only_deliberative", False))

        sample_state = {
            "status": "OPEN",
            "tickers": [
                {"ticker": "^VIX", "price": 23.0, "price_validity": "VALID", "freshness": "CURRENT"},
                {"ticker": "SPY", "price": 718.0, "ma_50": 730.0, "price_validity": "VALID", "freshness": "CURRENT", "dealer_posture": "SHORT_GAMMA", "net_gex_total": -0.02},
                {"ticker": "UMAC", "price": 8.80, "regular_close": 9.30, "vwap": 9.00, "distance_from_vwap": -2.22, "price_validity": "VALID", "freshness": "CURRENT", "dealer_posture": "SHORT_GAMMA", "net_gex_total": -0.005, "gamma_flip_price": 9.20},
            ],
            "local_storage_state": {
                "mutable_state": {
                    "portfolio_snapshot": [{"ticker": "UMAC", "shares": "1860", "wac": "9.12"}],
                    "watched_tickers": [],
                }
            },
        }
        iso_engine = AnalyticsEngine()
        with (
            patch.object(web_server, "ANALYTICS_ENGINE", iso_engine),
            patch("fetch_stocks.get_global_state_snapshot", return_value=sample_state),
            patch.object(web_server.framework, "generate_response_with_fallback", side_effect=AssertionError("LLM must not be called")),
        ):
            raw = web_server.ask_council(json.dumps({
                "regime_engine": "Evaluate regime",
                "gex_engine": "Evaluate GEX",
                "technical_validator": "Validate UMAC",
            }))

        parsed = json.loads(raw)
        reg = json.loads(parsed["regime_engine"])
        gex = json.loads(parsed["gex_engine"])
        tech = json.loads(parsed["technical_validator"])
        self.assertEqual(reg["source"], "python_deterministic")
        self.assertEqual(reg["Volatility_State"], "BEAR_VOLATILE")
        self.assertTrue(gex["spy_short_gamma"])
        self.assertEqual(tech["positions"][0]["tranches"]["25pct"]["sell_shares"], 465)


class TestMandateAutoAlerting(unittest.TestCase):
    def test_mandate_alerts_emit_with_exact_sizing_and_respect_cooldown(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            monitor = AlertMonitor(state_path=os.path.join(tmp.name, "triggers.json"))
            positions = [
                {
                    "ticker": "UMAC",
                    "price": 8.70,
                    "valid_telemetry": True,
                    "tranches": {"25pct": {"sell_shares": 465, "sweep_limit_usd": 8.66, "front_run_limit_usd": 8.68}},
                    "triggered_mandates": [
                        {"rule_id": "MANDATE_52", "action": "MANDATORY_25PCT_SWEEP_TRIM", "trim_pct": 25, "severity": "critical", "detail": "SPY SHORT_GAMMA & -2.5% VWAP"},
                    ],
                },
                {
                    "ticker": "STALE",
                    "price": 5.0,
                    "valid_telemetry": False,
                    "tranches": {},
                    "triggered_mandates": [{"rule_id": "MANDATE_54", "trim_pct": 50, "severity": "critical", "detail": "Should be ignored"}],
                },
            ]
            ev1 = monitor.record_mandate_alerts(positions, market_status="OPEN", cooldown_sec=900, now_ts=1000.0)
            self.assertEqual(len(ev1), 1)
            self.assertEqual(ev1[0]["source"], "analytics")
            self.assertIn("sell 465 sh (25%) limit ~$8.66", ev1[0]["message"])

            # Suppressed during 900s cooldown
            self.assertEqual(monitor.record_mandate_alerts(positions, market_status="OPEN", cooldown_sec=900, now_ts=1200.0), [])
            # Emits again once cooldown expires
            ev2 = monitor.record_mandate_alerts(positions, market_status="OPEN", cooldown_sec=900, now_ts=1950.0)
            self.assertEqual(len(ev2), 1)
        finally:
            tmp.cleanup()


def _scored(rows):
    return [{"agreement_score_sa": 0.8, **row} for row in rows]


def _bars(closes, end="2026-11-30"):
    """Daily bars for consecutive business days ending on `end`."""
    return pd.DataFrame({"Close": closes}, index=pd.bdate_range(end=end, periods=len(closes), tz="America/New_York"))


def _provider(hist, spy_closes=None):
    """Serves `hist` for UMAC, and SPY on the same dates (flat unless closes are given)."""
    spy = pd.DataFrame({"Close": spy_closes or [100.0] * len(hist)}, index=hist.index)
    return {"UMAC": hist, "SPY": spy}.get


class TestBacktesterAndSecEdgar(unittest.TestCase):
    def test_decision_backtester_computes_forward_returns_and_hit_rate(self):
        idx = pd.to_datetime(["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]).tz_localize("America/New_York")
        hist = pd.DataFrame(
            {
                "Open": [10.0, 10.5, 11.0, 10.8, 11.5, 12.0],
                "High": [10.2, 10.7, 11.2, 11.1, 11.8, 12.2],
                "Low": [9.8, 10.1, 10.6, 10.4, 11.0, 11.5],
                "Close": [10.0, 10.5, 11.0, 10.8, 11.5, 12.0],
            },
            index=idx,
        )
        log = [
            {"date": "2026-11-02", "ticker": "UMAC", "action": "BUY", "price": 10.0},
            {"date": "2026-11-02", "ticker": "UMAC", "action": "TRIM", "price": 10.0},
        ]
        res = backtest_decision_log(_scored(log), history_provider=_provider(hist))
        self.assertEqual(res["evaluated_count"], 2)
        self.assertAlmostEqual(res["hit_rate_pct"], 50.0, places=1)
        self.assertAlmostEqual(res["entries"][0]["ret_1d_pct"], 5.0, places=2)
        self.assertAlmostEqual(res["entries"][0]["ret_5d_pct"], 20.0, places=2)
        self.assertAlmostEqual(res["avg_mae_pct"], 1.0, places=2)
        self.assertIn("BUY", res["by_action"])
        self.assertIn("TRIM", res["by_action"])

        nested_log = [
            {"date": "2026-11-02", "ticker": "SESSION", "lesson": "Narrative summary only"},
            {
                "timestamp": "2026-11-02T15:00:00",
                "decisions": [
                    {
                        "ticker": "UMAC",
                        "price_at_eval": 10.0,
                        "trade_state": "BUY",
                        "scrutiny_audit": {"agreement_score_sa": 0.91},
                    }
                ],
            },
        ]
        nested_res = backtest_decision_log(nested_log, history_provider=_provider(hist))
        self.assertEqual(nested_res["total_logged"], 1)
        self.assertEqual(nested_res["evaluated_count"], 1)
        self.assertAlmostEqual(nested_res["entries"][0]["agreement_score_sa"], 0.91, places=2)

    def test_backtest_hits_are_measured_against_spy(self):
        hist = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5])  # +5%
        day = hist.index[0].strftime("%Y-%m-%d")
        log = _scored([
            {"date": day, "ticker": "UMAC", "action": "HOLD", "price": 10.0},
            {"date": day, "ticker": "UMAC", "action": "TRIM", "price": 10.0},
        ])
        for spy_end, hits in ((108.0, {"HOLD": False, "TRIM": True}), (102.0, {"HOLD": True, "TRIM": False})):
            with self.subTest(spy_end=spy_end):
                res = backtest_decision_log(log, history_provider=_provider(hist, [100.0] * 5 + [spy_end]))
                self.assertEqual({e["action"]: e["hit"] for e in res["entries"]}, hits)
                self.assertAlmostEqual(res["avg_vs_spy_5d_pct"], 5.0 - (spy_end - 100.0), places=2)

        no_spy = backtest_decision_log(log, history_provider=lambda s: hist if s == "UMAC" else None)
        self.assertEqual((no_spy["evaluated_count"], no_spy["pending_count"]), (0, 2))
        self.assertIsNone(no_spy["hit_rate_pct"])

        # Logged on a Saturday at Friday's price: SPY and stock both anchor on Friday's close
        # and evaluate the exact 5 subsequent trading sessions (Mon..Fri).
        weekend = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6], end="2026-11-30")  # Fri 20 Nov to Mon 30 Nov
        res = backtest_decision_log(
            _scored([{"date": "2026-11-21", "ticker": "UMAC", "action": "HOLD", "price": 10.0}]),
            history_provider=_provider(weekend, [100.0] + [110.0] * 6),
        )
        entry = res["entries"][0]
        self.assertAlmostEqual(entry["spy_ret_5d_pct"], 10.0, places=2)
        self.assertAlmostEqual(entry["ret_5d_pct"], 5.0, places=2)
        self.assertAlmostEqual(entry["benchmark_stock_ret_5d_pct"], 5.0, places=2)
        self.assertEqual((entry["benchmark_start_date"], entry["benchmark_end_date"]), ("2026-11-20", "2026-11-27"))

    def test_backtest_intraday_logged_price_aligns_benchmark_and_distinguishes_realized_return(self):
        """Intraday logged entry prices must not create phantom alpha vs EOD SPY closes."""
        idx = pd.bdate_range("2026-11-02", periods=7, tz="America/New_York")
        # Tue 2026-11-03: intraday entry logged at 10.00; both stock and SPY rally +5% into Tue close,
        # then both are completely flat over the next 5 sessions (Wed..Tue).
        umac = pd.DataFrame({"Close": [9.8, 10.5, 10.5, 10.5, 10.5, 10.5, 10.5]}, index=idx)
        spy = pd.DataFrame({"Close": [98.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0]}, index=idx)
        log = _scored([{
            "ticker": "UMAC",
            "action": "BUY",
            "timestamp": "2026-11-03T15:30:00Z",  # 10:30 EST intraday
            "price": 10.0,
        }])
        res = backtest_decision_log(log, history_provider={"UMAC": umac, "SPY": spy}.get)
        self.assertEqual(res["evaluated_count"], 1)
        e = res["entries"][0]
        self.assertEqual(e["date"], "2026-11-03")
        self.assertEqual(e["entry_price"], 10.0)
        self.assertEqual(e["entry_price_source"], "logged_price")
        self.assertEqual(e["benchmark_entry_price"], 10.5)
        self.assertEqual((e["benchmark_start_date"], e["benchmark_end_date"]), ("2026-11-03", "2026-11-10"))
        # Realised gross move from logged intraday entry is +5.0% (favorable), while
        # aligned close-to-close benchmark excess return is 0.0% (no phantom alpha).
        self.assertAlmostEqual(e["ret_5d_pct"], 5.0, places=2)
        self.assertTrue(e["realized_favorable"])
        self.assertAlmostEqual(e["benchmark_stock_ret_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(e["spy_ret_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(e["vs_spy_5d_pct"], 0.0, places=2)
        self.assertFalse(e["hit"])
        self.assertEqual(e["benchmark_alignment"], "close_to_close_exact_dates")
        self.assertEqual(res["evaluation_methodology"]["scoring_metric"], "relative_vs_spy_close_to_close_5d")

        # Without a logged entry price, stock and SPY still use identical session-close observations.
        unlogged = backtest_decision_log(
            _scored([{"ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T15:30:00Z"}]),
            history_provider={"UMAC": umac, "SPY": spy}.get,
        )
        u = unlogged["entries"][0]
        self.assertEqual(u["entry_price"], 10.5)
        self.assertEqual(u["entry_price_source"], "session_close")
        self.assertAlmostEqual(u["ret_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(u["benchmark_stock_ret_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(u["vs_spy_5d_pct"], 0.0, places=2)

        # Positive gross return (+10% from intraday entry) can still underperform SPY close-to-close.
        umac2 = pd.DataFrame({"Close": [9.8, 10.5, 10.6, 10.7, 10.8, 10.9, 11.0]}, index=idx)
        spy2 = pd.DataFrame({"Close": [98.0, 105.0, 106.0, 107.0, 108.0, 110.0, 112.0]}, index=idx)
        res2 = backtest_decision_log(log, history_provider={"UMAC": umac2, "SPY": spy2}.get)
        e2 = res2["entries"][0]
        self.assertAlmostEqual(e2["ret_5d_pct"], 10.0, places=2)
        self.assertTrue(e2["realized_favorable"])
        self.assertAlmostEqual(e2["benchmark_stock_ret_5d_pct"], 4.76, places=2)
        self.assertAlmostEqual(e2["spy_ret_5d_pct"], 6.67, places=2)
        self.assertLess(e2["vs_spy_5d_pct"], 0.0)
        self.assertFalse(e2["hit"])

    def test_backtest_after_hours_midnight_utc_and_dst_boundaries(self):
        """After-hours UTC timestamps past 00:00Z map to the prior NY session across EST and EDT."""
        from decision_backtester import backtest_alert_log, decision_key

        # EST (UTC-5): 2026-11-04T00:30:00Z is Tue 2026-11-03 19:30 EST -> session date 2026-11-03.
        est_idx = pd.bdate_range("2026-11-02", periods=8, tz="America/New_York")
        est_stock = pd.DataFrame({"Close": [10.0, 10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 12.0]}, index=est_idx)
        est_spy = pd.DataFrame({"Close": [100.0] * 8}, index=est_idx)
        after_hours = _scored([
            {"session_id": "t1", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T20:00:00Z", "price": 10.0},
            {"session_id": "t2", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-04T00:30:00Z", "price": 10.05},
        ])
        # Both turns occurred on NY trading date 2026-11-03 -> deduplicated to 1 entry.
        self.assertEqual(decision_key(after_hours[1]), ("2026-11-03", "UMAC", "BUY"))
        res_est = backtest_decision_log(after_hours, history_provider={"UMAC": est_stock, "SPY": est_spy}.get)
        self.assertEqual(res_est["duplicates_removed"], 1)
        self.assertEqual(res_est["evaluated_count"], 1)
        self.assertEqual(res_est["entries"][0]["date"], "2026-11-03")
        self.assertEqual(res_est["entries"][0]["benchmark_start_date"], "2026-11-03")
        self.assertEqual(res_est["entries"][0]["benchmark_end_date"], "2026-11-10")
        self.assertAlmostEqual(res_est["entries"][0]["ret_5d_pct"], 10.0, places=2)

        # Spring-forward DST boundary (2026-03-08):
        # 2026-03-07T04:30:00Z = Fri 2026-03-06 23:30 EST -> 2026-03-06
        # 2026-03-10T04:30:00Z = Tue 2026-03-10 00:30 EDT -> 2026-03-10
        spring_idx = pd.bdate_range("2026-03-05", periods=10, tz="America/New_York")
        spring_stock = pd.DataFrame({"Close": [10.0 + i * 0.5 for i in range(10)]}, index=spring_idx)
        spring_spy = pd.DataFrame({"Close": [100.0] * 10}, index=spring_idx)
        spring_log = _scored([
            {"session_id": "s1", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-03-07T04:30:00Z"},
            {"session_id": "s2", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-03-10T04:30:00Z"},
        ])
        res_spring = backtest_decision_log(spring_log, history_provider={"UMAC": spring_stock, "SPY": spring_spy}.get)
        self.assertEqual([e["date"] for e in res_spring["entries"]], ["2026-03-06", "2026-03-10"])
        self.assertEqual(res_spring["entries"][0]["benchmark_start_date"], "2026-03-06")
        self.assertEqual(res_spring["entries"][1]["benchmark_start_date"], "2026-03-10")

        # Fall-back DST boundary (2026-11-01):
        # 2026-11-01T05:30:00Z (01:30 EDT) < 2026-11-01T06:30:00Z (01:30 EST) preserves chronological order,
        # and 2026-11-03T04:30:00Z is Mon 2026-11-02 23:30 EST -> 2026-11-02 (NOT 2026-11-03).
        fallback_log = _scored([
            {"session_id": "f2", "ticker": "UMAC", "action": "HOLD", "timestamp": "2026-11-01T06:30:00Z", "price": 9.9},
            {"session_id": "f1", "ticker": "UMAC", "action": "HOLD", "timestamp": "2026-11-01T05:30:00Z", "price": 9.8},
            {"session_id": "f3", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T04:30:00Z", "price": 10.0},
        ])
        fb_idx = pd.bdate_range("2026-10-30", periods=9, tz="America/New_York")
        fb_stock = pd.DataFrame({"Close": [9.8, 10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7]}, index=fb_idx)
        fb_spy = pd.DataFrame({"Close": [100.0] * 9}, index=fb_idx)
        res_fb = backtest_decision_log(fallback_log, history_provider={"UMAC": fb_stock, "SPY": fb_spy}.get)
        # Earliest turn (f1, 05:30Z = 01:30 EDT, price 9.8) wins dedupe over f2 (06:30Z = 01:30 EST, price 9.9).
        by_act = {e["action"]: e for e in res_fb["entries"]}
        self.assertEqual(by_act["HOLD"]["date"], "2026-11-01")
        self.assertEqual(by_act["HOLD"]["entry_price"], 9.8)
        self.assertEqual(by_act["HOLD"]["benchmark_start_date"], "2026-10-30")
        self.assertEqual(by_act["BUY"]["date"], "2026-11-02")
        self.assertEqual(by_act["BUY"]["benchmark_start_date"], "2026-11-02")

        # RFC 3339 unknown-local offset (-00:00) is rejected rather than silently defaulted.
        bad_ts = _scored([{"ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T15:00:00-00:00"}])
        res_bad = backtest_decision_log(bad_ts, history_provider={"UMAC": est_stock, "SPY": est_spy}.get)
        self.assertEqual(res_bad["evaluated_count"], 0)

        # Alert backtester applies the exact same intraday close-to-close SPY alignment.
        alert_rows = [{
            "session_id": "alert:intraday-1",
            "ticker": "UMAC",
            "action_proposed": "BUY",
            "decision_outcome": "ALERT_FIRED",
            "votes": {"source": "alert_sentinel", "alert_source": "manual", "label": "Breakout", "price": 10.0},
            "timestamp": "2026-11-03T15:30:00Z",
        }]
        umac_flat_after = pd.DataFrame({"Close": [9.8, 10.5, 10.5, 10.5, 10.5, 10.5, 10.5]}, index=est_idx[:7])
        spy_flat_after = pd.DataFrame({"Close": [98.0, 105.0, 105.0, 105.0, 105.0, 105.0, 105.0]}, index=est_idx[:7])
        abt = backtest_alert_log(alert_rows, history_provider={"UMAC": umac_flat_after, "SPY": spy_flat_after}.get)
        self.assertEqual(abt["evaluated_count"], 1)
        self.assertAlmostEqual(abt["entries"][0]["ret_5d_pct"], 5.0, places=2)
        self.assertAlmostEqual(abt["entries"][0]["vs_spy_5d_pct"], 0.0, places=2)
        self.assertFalse(abt["entries"][0]["hit"])

    def test_backtest_missing_benchmark_observations_fail_closed_to_pending(self):
        """Missing SPY observations on exact start or end dates must mark pending, never slip dates."""
        idx = pd.bdate_range("2026-11-02", periods=8, tz="America/New_York")
        umac = pd.DataFrame({"Close": [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7]}, index=idx)
        log = _scored([{"date": "2026-11-03", "ticker": "UMAC", "action": "BUY", "price": 10.1}])

        # SPY covers wider range [Nov 2 .. Nov 11] but is missing the exact start date (Nov 3).
        spy_missing_start = pd.DataFrame({"Close": [100.0] * 7}, index=idx.delete(1))
        res_no_start = backtest_decision_log(log, history_provider={"UMAC": umac, "SPY": spy_missing_start}.get)
        self.assertEqual((res_no_start["evaluated_count"], res_no_start["pending_count"]), (0, 1))

        # SPY covers wider range [Nov 2 .. Nov 11] but is missing the exact end date (Nov 10 = index 6).
        spy_missing_end = pd.DataFrame({"Close": [100.0] * 7}, index=idx.delete(6))
        res_no_end = backtest_decision_log(log, history_provider={"UMAC": umac, "SPY": spy_missing_end}.get)
        self.assertEqual((res_no_end["evaluated_count"], res_no_end["pending_count"]), (0, 1))

        # Weekend decision with logged price when no prior bar exists fails closed to pending.
        sat_log = _scored([{"date": "2026-11-01", "ticker": "UMAC", "action": "HOLD", "price": 10.0}])
        spy_full = pd.DataFrame({"Close": [100.0] * 8}, index=idx)
        res_no_prior = backtest_decision_log(sat_log, history_provider={"UMAC": umac, "SPY": spy_full}.get)
        self.assertEqual((res_no_prior["evaluated_count"], res_no_prior["pending_count"]), (0, 1))

    def test_backtest_contemporaneous_spy_spot_pair_and_net_friction_returns(self):
        """Provenance-verified (stock, SPY) intraday spots capture true intraday alpha, and friction-adjusted
        net directional returns distinguish gross price moves from net profitability."""
        idx = pd.bdate_range("2026-11-02", periods=7, tz="America/New_York")
        # Tue 2026-11-03 10:30 ET: UMAC spot=10.00, SPY spot=100.00.
        # UMAC rallies +8% into close (10.80) while SPY rallies +2% (102.00); both flat over next 5 sessions.
        umac = pd.DataFrame({"Close": [9.9, 10.8, 10.8, 10.8, 10.8, 10.8, 10.8]}, index=idx)
        spy = pd.DataFrame({"Close": [99.0, 102.0, 102.0, 102.0, 102.0, 102.0, 102.0]}, index=idx)

        paired_log = _scored([{
            "ticker": "UMAC",
            "action": "BUY",
            "timestamp": "2026-11-03T15:31:30Z",
            "votes": {
                "price": 10.0,
                "price_validity": "VALID",
                "price_freshness": "CURRENT",
                "price_observed_at_utc": "2026-11-03T15:30:00+00:00",
                "spy_price": 100.0,
                "spy_price_validity": "VALID",
                "spy_freshness": "CURRENT",
                "spy_observed_at_utc": "2026-11-03T15:31:00+00:00",
            },
        }])
        res = backtest_decision_log(paired_log, history_provider={"UMAC": umac, "SPY": spy}.get, friction_pct=1.2)
        e = res["entries"][0]
        self.assertEqual(e["benchmark_alignment"], "logged_spot_pair")
        self.assertEqual(e["spot_pair_status"], "valid_pair")
        self.assertEqual(e["spot_pair_skew_seconds"], 60.0)
        self.assertEqual(e["benchmark_entry_price"], 10.0)
        self.assertEqual(e["benchmark_spy_entry_price"], 100.0)
        self.assertAlmostEqual(e["ret_5d_pct"], 8.0, places=2)
        self.assertAlmostEqual(e["benchmark_stock_ret_5d_pct"], 8.0, places=2)
        self.assertAlmostEqual(e["spy_ret_5d_pct"], 2.0, places=2)
        self.assertAlmostEqual(e["vs_spy_5d_pct"], 6.0, places=2)
        self.assertTrue(e["hit"])
        # BUY incurs full round-trip friction (1.2%): +8.0% - 1.2% = +6.8% net directional.
        self.assertAlmostEqual(e["estimated_friction_pct"], 1.2, places=2)
        self.assertAlmostEqual(e["net_directional_ret_5d_pct"], 6.8, places=2)
        self.assertTrue(e["net_profitable"])

        # Missing SPY end bar STILL fails closed to pending even with provenance-verified spy_price.
        spy_missing_end = spy.iloc[:-1]
        res_pending = backtest_decision_log(paired_log, history_provider={"UMAC": umac, "SPY": spy_missing_end}.get)
        self.assertEqual((res_pending["evaluated_count"], res_pending["pending_count"]), (0, 1))

        # Action-class friction: BUY (+0.5% gross vs 1.2% RT -> net -0.7% unprofitable),
        # TRIM (-0.4% stock move -> +0.4% gross avoided vs 0.6% 1-way -> net -0.2% unprofitable),
        # HOLD (+0.5% gross vs 0.0% friction -> net +0.5% profitable).
        small_up = pd.DataFrame({"Close": [10.0, 10.0, 10.01, 10.02, 10.03, 10.04, 10.05]}, index=idx)
        small_dn = pd.DataFrame({"Close": [10.0, 10.0, 9.99, 9.98, 9.97, 9.96, 9.96]}, index=idx)
        flat_spy = pd.DataFrame({"Close": [100.0] * 7}, index=idx)
        mixed = _scored([
            {"session_id": "m1", "ticker": "AAA", "action": "BUY", "date": "2026-11-03"},
            {"session_id": "m2", "ticker": "BBB", "action": "TRIM", "date": "2026-11-03"},
            {"session_id": "m3", "ticker": "CCC", "action": "HOLD", "date": "2026-11-03"},
        ])
        res_mix = backtest_decision_log(
            mixed,
            history_provider={"AAA": small_up, "BBB": small_dn, "CCC": small_up, "SPY": flat_spy}.get,
            friction_pct=1.2,
        )
        by_tk = {row["ticker"]: row for row in res_mix["entries"]}
        self.assertTrue(by_tk["AAA"]["realized_favorable"])
        self.assertFalse(by_tk["AAA"]["net_profitable"])
        self.assertAlmostEqual(by_tk["AAA"]["net_directional_ret_5d_pct"], -0.7, places=2)
        self.assertTrue(by_tk["BBB"]["realized_favorable"])
        self.assertFalse(by_tk["BBB"]["net_profitable"])
        self.assertAlmostEqual(by_tk["BBB"]["estimated_friction_pct"], 0.6, places=2)
        self.assertAlmostEqual(by_tk["BBB"]["net_directional_ret_5d_pct"], -0.2, places=2)
        self.assertTrue(by_tk["CCC"]["net_profitable"])
        self.assertAlmostEqual(by_tk["CCC"]["estimated_friction_pct"], 0.0, places=2)
        self.assertAlmostEqual(res_mix["net_profitable_rate_pct"], 33.3, places=1)
        self.assertEqual(res_mix["friction_model"]["us_round_trip_pct"], 1.2)

        with self.assertRaises(ValueError):
            backtest_decision_log(mixed, history_provider={"SPY": flat_spy}.get, friction_pct=-0.5)

    def test_backtest_spot_pair_provenance_rejects_stale_missing_and_skewed_observations(self):
        """Stale, unverified, missing-timestamp, or excessively skewed spot pairs must fall back
        to close-to-close exact-date alignment and never substitute wall-clock logging time."""
        from decision_backtester import MAX_SPOT_PAIR_SKEW_SECONDS

        idx = pd.bdate_range("2026-11-02", periods=7, tz="America/New_York")
        umac = pd.DataFrame({"Close": [9.9, 10.8, 10.8, 10.8, 10.8, 10.8, 10.8]}, index=idx)
        spy = pd.DataFrame({"Close": [99.0, 102.0, 102.0, 102.0, 102.0, 102.0, 102.0]}, index=idx)
        provider = {"UMAC": umac, "SPY": spy}.get

        base_votes = {
            "price": 10.0,
            "price_validity": "VALID",
            "price_freshness": "CURRENT",
            "price_observed_at_utc": "2026-11-03T15:30:00+00:00",
            "spy_price": 100.0,
            "spy_price_validity": "VALID",
            "spy_freshness": "CURRENT",
            "spy_observed_at_utc": "2026-11-03T15:30:30+00:00",
        }

        rejected_cases = [
            ("unverified_legacy_pair", {"price": 10.0, "spy_price": 100.0}, "unverified_or_stale_stock_spot"),
            ("stale_stock", {**base_votes, "price_validity": "STALE", "price_freshness": "STALE"}, "unverified_or_stale_stock_spot"),
            ("historical_stock", {**base_votes, "price_freshness": "HISTORICAL"}, "unverified_or_stale_stock_spot"),
            ("stale_spy", {**base_votes, "spy_price_validity": "STALE", "spy_freshness": "STALE"}, "unverified_or_stale_spy_spot"),
            ("historical_spy", {**base_votes, "spy_freshness": "HISTORICAL"}, "unverified_or_stale_spy_spot"),
            ("missing_stock_obs_time", {k: v for k, v in base_votes.items() if k != "price_observed_at_utc"}, "missing_observation_timestamp"),
            ("missing_spy_obs_time", {k: v for k, v in base_votes.items() if k != "spy_observed_at_utc"}, "missing_observation_timestamp"),
            ("naive_obs_time", {**base_votes, "spy_observed_at_utc": "2026-11-03T15:30:00"}, "missing_observation_timestamp"),
            ("rfc3339_unknown_offset", {**base_votes, "spy_observed_at_utc": "2026-11-03T15:30:00-00:00"}, "missing_observation_timestamp"),
            ("excessive_skew", {**base_votes, "spy_observed_at_utc": "2026-11-03T15:35:01+00:00"}, "excessive_timestamp_skew"),
            ("prior_session_obs_date", {**base_votes, "price_observed_at_utc": "2026-11-02T20:00:00+00:00", "spy_observed_at_utc": "2026-11-02T20:00:10+00:00"}, "observation_date_mismatch"),
        ]
        for label, votes, expected_status in rejected_cases:
            with self.subTest(case=label):
                row = _scored([{"ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T15:30:00Z", "votes": votes}])
                res = backtest_decision_log(row, history_provider=provider)
                self.assertEqual(res["evaluated_count"], 1)
                e = res["entries"][0]
                self.assertEqual(e["benchmark_alignment"], "close_to_close_exact_dates")
                self.assertEqual(e["spot_pair_status"], expected_status)
                # Close-to-close fallback uses Tue close (10.80 / 102.00) -> +5d close (10.80 / 102.00) = 0.0%
                self.assertEqual(e["benchmark_entry_price"], 10.8)
                self.assertEqual(e["benchmark_spy_entry_price"], 102.0)
                self.assertAlmostEqual(e["vs_spy_5d_pct"], 0.0, places=2)
                if label == "excessive_skew":
                    self.assertEqual(e["spot_pair_skew_seconds"], float(MAX_SPOT_PAIR_SKEW_SECONDS + 1))

        # Exact skew ceiling (300s) with DELAYED freshness is still valid and pairs contemporaneously.
        boundary_votes = {
            **base_votes,
            "price_freshness": "DELAYED",
            "spy_freshness": "DELAYED",
            "spy_observed_at_utc": "2026-11-03T15:35:00+00:00",
        }
        res_ok = backtest_decision_log(
            _scored([{"ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-03T15:35:05Z", "votes": boundary_votes}]),
            history_provider=provider,
        )
        e_ok = res_ok["entries"][0]
        self.assertEqual(e_ok["benchmark_alignment"], "logged_spot_pair")
        self.assertEqual(e_ok["spot_pair_status"], "valid_pair")
        self.assertEqual(e_ok["spot_pair_skew_seconds"], float(MAX_SPOT_PAIR_SKEW_SECONDS))
        self.assertAlmostEqual(e_ok["vs_spy_5d_pct"], 6.0, places=2)

    def test_decision_and_alert_loggers_capture_provenance_and_reject_stale_snapshot_quotes(self):
        logged = []

        class FakeSvc:
            def append_decision_log(self, entry, prepend=False, caller_role=None):
                logged.append(entry)

        text = "Agreement Score: 0.85\n### 🎯 Actionable Recommendations\n- **[BUY] UMAC** — Add at $8.80."
        fresh_snapshot = {
            "tickers": [
                {
                    "ticker": "UMAC",
                    "price": 8.82,
                    "price_validity": "VALID",
                    "freshness": "CURRENT",
                    "observation_time": "2026-11-03T10:30:00-05:00",
                },
                {
                    "ticker": "SPY",
                    "price": 605.25,
                    "price_validity": "VALID",
                    "freshness": "DELAYED",
                    "observation_time": "2026-11-03T15:30:45+00:00",
                },
            ]
        }
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()), \
                patch("fetch_stocks.get_global_state_snapshot", return_value=fresh_snapshot):
            n = web_server._log_chat_recommendations(text, "turn-spy-1", {"UMAC"})
            ok = web_server._log_alert_event({
                "event_id": "evt-spy-1",
                "ticker": "UMAC",
                "source": "manual",
                "op": ">=",
                "label": "Breakout",
                "price": 8.82,
                "triggered_at_utc": "2026-11-03T15:31:00Z",
            })
        self.assertEqual(n, 1)
        self.assertTrue(ok)
        for row in logged:
            v = row["votes"]
            self.assertAlmostEqual(v["price"], 8.82, places=2)
            self.assertEqual(v["price_validity"], "VALID")
            self.assertEqual(v["price_freshness"], "CURRENT")
            self.assertEqual(v["price_observed_at_utc"], "2026-11-03T15:30:00+00:00")
            self.assertAlmostEqual(v["spy_price"], 605.25, places=2)
            self.assertEqual(v["spy_price_validity"], "VALID")
            self.assertEqual(v["spy_freshness"], "DELAYED")
            self.assertEqual(v["spy_observed_at_utc"], "2026-11-03T15:30:45+00:00")

        # Stale SPY and missing source observation_time: stale SPY is excluded and wall-clock time is never substituted.
        logged.clear()
        degraded_snapshot = {
            "tickers": [
                {
                    "ticker": "UMAC",
                    "price": 8.82,
                    "price_validity": "VALID",
                    "freshness": "CURRENT",
                    "observation_time": None,
                },
                {
                    "ticker": "SPY",
                    "price": 605.25,
                    "price_validity": "STALE",
                    "freshness": "STALE",
                    "observation_time": "2026-11-02T20:00:00+00:00",
                },
            ]
        }
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()), \
                patch("fetch_stocks.get_global_state_snapshot", return_value=degraded_snapshot):
            n2 = web_server._log_chat_recommendations(text, "turn-spy-2", {"UMAC"})
        self.assertEqual(n2, 1)
        v2 = logged[0]["votes"]
        self.assertAlmostEqual(v2["price"], 8.82, places=2)
        self.assertNotIn("price_observed_at_utc", v2)
        self.assertNotIn("spy_price", v2)
        self.assertNotIn("spy_observed_at_utc", v2)

    def test_backtest_nordea_min_fee_floor_and_notional_eur_validation(self):
        """When EUR notional is logged or supplied, Nordea's EUR minimum fee floor is applied exactly."""
        import broker_fees

        idx = pd.bdate_range("2026-11-02", periods=7, tz="America/New_York")
        # +3.0% stock gain over 5 sessions on flat SPY.
        umac = pd.DataFrame({"Close": [10.0, 10.0, 10.05, 10.1, 10.15, 10.2, 10.3]}, index=idx)
        spy = pd.DataFrame({"Close": [100.0] * 7}, index=idx)
        provider = {"UMAC": umac, "SPY": spy}.get

        with patch.object(broker_fees, "get_level", return_value=1):
            # Level 1: 0.20% commission, EUR 8 minimum (breakeven EUR 4,000), 0.30% FX, 0.13% RT spread.
            # On EUR 500 notional: one-way = 8/500 (1.60%) + 0.30% + 0.065% = 1.965%; RT BUY = 3.93%.
            # +3.0% gross BUY is therefore UNPROFITABLE (-0.93%) after the EUR 8 minimum fee floor!
            buy_row = _scored([{"ticker": "UMAC", "action": "BUY", "date": "2026-11-03"}])
            res_small = backtest_decision_log(buy_row, history_provider=provider, notional_eur=500)
            e_small = res_small["entries"][0]
            self.assertTrue(e_small["min_fee_floor_applied"])
            self.assertEqual(e_small["notional_eur_used"], 500.0)
            self.assertAlmostEqual(e_small["estimated_friction_pct"], 3.93, places=2)
            self.assertAlmostEqual(e_small["net_directional_ret_5d_pct"], -0.93, places=2)
            self.assertFalse(e_small["net_profitable"])
            self.assertEqual(res_small["friction_model"]["min_fee_breakeven_notional_eur"], 4000.0)
            self.assertFalse(res_small["friction_model"]["excludes_min_fee_floor"])

            # Per-row votes["notional_eur"] = 5000 (above EUR 4,000 breakeven -> 1.13% RT) overrides default.
            row_with_notional = _scored([{
                "ticker": "UMAC", "action": "BUY", "date": "2026-11-03", "votes": {"notional_eur": 5000},
            }])
            res_big = backtest_decision_log(row_with_notional, history_provider=provider, notional_eur=500)
            e_big = res_big["entries"][0]
            self.assertTrue(e_big["min_fee_floor_applied"])
            self.assertEqual(e_big["notional_eur_used"], 5000.0)
            self.assertAlmostEqual(e_big["estimated_friction_pct"], 1.13, places=2)
            self.assertAlmostEqual(e_big["net_directional_ret_5d_pct"], 1.87, places=2)
            self.assertTrue(e_big["net_profitable"])

            # Without notional_eur, percentage-only friction applies (no fake notional invented).
            res_no_notional = backtest_decision_log(buy_row, history_provider=provider)
            e_pct = res_no_notional["entries"][0]
            self.assertFalse(e_pct["min_fee_floor_applied"])
            self.assertIsNone(e_pct["notional_eur_used"])
            self.assertTrue(res_no_notional["friction_model"]["excludes_min_fee_floor"])
            self.assertAlmostEqual(e_pct["estimated_friction_pct"], 1.13, places=2)

            with self.assertRaises(ValueError):
                backtest_decision_log(buy_row, history_provider=provider, notional_eur=0)

        # HTTP endpoint rejects non-positive notional_eur with 422.
        client = TestClient(web_server.app, headers=_gem_session_headers())
        self.assertEqual(client.get("/api/analytics/backtest", params={"notional_eur": -100}).status_code, 422)

    def test_backtest_waits_for_five_closed_sessions(self):
        hist = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6])
        days = [ts.strftime("%Y-%m-%d") for ts in hist.index]
        log = _scored([{"date": d, "ticker": "UMAC", "action": "HOLD"} for d in days])
        # Decisions still waiting do not use up the limit.
        res = backtest_decision_log(log, history_provider=_provider(hist), max_entries=2)
        self.assertEqual([e["date"] for e in res["entries"]], days[:2])
        self.assertEqual(res["pending_count"], 5)

        # The fifth session is today's, whose price can still move.
        today = pd.Timestamp.now(tz="America/New_York").normalize()
        live = pd.DataFrame({"Close": [10.0] * 5 + [11.0]}, index=[today - pd.Timedelta(days=n) for n in range(5, -1, -1)])
        log = _scored([{"date": live.index[0].strftime("%Y-%m-%d"), "ticker": "UMAC", "action": "HOLD"}])
        res = backtest_decision_log(log, history_provider=_provider(live))
        self.assertEqual((res["evaluated_count"], res["pending_count"]), (0, 1))

    def test_daily_bars_keep_their_exchange_date(self):
        """Yahoo and the history cache stamp daily bars at midnight in the exchange's zone (New York for
        stocks, Chicago for ^VIX); the cache reloads them as UTC. Each bar must keep its own trading date."""
        from decision_backtester import _final_bars
        days = ["2026-11-02", "2026-11-03", "2026-11-04"]
        for tz in ("America/New_York", "America/Chicago"):
            stamped = pd.to_datetime(days).tz_localize(tz)
            for index in (stamped, stamped.tz_convert("UTC")):
                _, dates = _final_bars(pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=index))
                self.assertEqual([d.isoformat() for d in dates], days, f"{tz} {index.tz}")

    def test_amendment_a1_dedupes_and_excludes_simultaneous_conflicts(self):
        idx = pd.to_datetime(["2026-11-27", "2026-11-28", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"]).tz_localize("America/New_York")
        hist = pd.DataFrame({"Close": [9.57, 9.8, 10.0, 9.9, 10.2, 10.4]}, index=idx)
        log = [
            # One reply that both holds and trims UMAC -> excluded (cannot be right and wrong at once).
            {"session_id": "turn-A", "ticker": "UMAC", "action_proposed": "HOLD", "timestamp": "2026-11-27T16:09:30+00:00", "price": 9.57},
            {"session_id": "turn-A", "ticker": "UMAC", "action_proposed": "TRIM", "timestamp": "2026-11-27T16:09:30+00:00", "price": 9.57},
            # Same-day repeats of the same call from later turns -> one kept (the earliest).
            {"session_id": "turn-B", "ticker": "UMAC", "action_proposed": "HOLD", "timestamp": "2026-11-27T14:31:17+00:00", "price": 9.5},
            {"session_id": "turn-C", "ticker": "UMAC", "action_proposed": "HOLD", "timestamp": "2026-11-27T16:55:14+00:00", "price": 9.6},
            {"session_id": "turn-D", "ticker": "UMAC", "action_proposed": "HOLD", "timestamp": "2026-11-27T20:09:39+00:00", "price": 9.6},
            # A different action from a separate turn the same day is a real change of mind -> kept.
            {"session_id": "turn-E", "ticker": "UMAC", "action_proposed": "TRIM", "timestamp": "2026-11-27T20:30:00+00:00", "price": 9.6},
        ]
        res = backtest_decision_log(_scored(log), history_provider=_provider(hist))
        self.assertEqual(res["total_logged"], 6)
        self.assertEqual(res["conflicts_excluded"], 1)
        self.assertEqual(res["conflicting_sessions"][0]["actions"], ["HOLD", "TRIM"])
        self.assertEqual(res["conflicting_sessions"][0]["session_id"], "turn-A")
        self.assertEqual(res["duplicates_removed"], 2)
        self.assertEqual(sorted((e["action"], e["entry_price"]) for e in res["entries"]), [("HOLD", 9.5), ("TRIM", 9.6)])

    def test_chat_extraction_blocks_conflicting_calls_for_one_ticker(self):
        reply = "\n".join([
            "### 🎯 Actionable Recommendations",
            "- [HOLD] UMAC — keep the core position, stop $9.20",
            "- [TRIM] UMAC — sell 25% into strength at $9.90",
            "- [TRIM] AKAM — trim 10% at $98.50",
            "- [HOLD] AKAM — hold the rest",
            "- [HOLD] KOPN — hold",
            "- [BUY] KOPN — add on dip at $3.00",
        ])
        conflicts = []
        recos = extract_chat_recommendations(reply, conflicts_out=conflicts)
        self.assertEqual([(r["ticker"], r["action"]) for r in recos], [("KOPN", "HOLD"), ("KOPN", "BUY")])
        self.assertEqual(conflicts, [{"ticker": "AKAM", "actions": ["HOLD", "TRIM"]},
                                     {"ticker": "UMAC", "actions": ["HOLD", "TRIM"]}])
        # Without the out-param the conflicting tickers are still dropped.
        self.assertEqual(len(extract_chat_recommendations(reply)), 2)

    def test_amendment_a2_agreement_score_extraction(self):
        from decision_backtester import extract_agreement_score
        payload = json.dumps({"EXECUTION_PAYLOAD": {"risk_metrics": {"agreement_score_sa": 0.82}}})
        self.assertEqual(extract_agreement_score(payload), 0.82)
        self.assertEqual(extract_agreement_score(json.dumps({"Agreement_Score_Sa": "0.6"})), 0.6)
        self.assertEqual(extract_agreement_score(None, "Council consensus — Agreement Score (S_A): **0.74**"), 0.74)
        self.assertEqual(extract_agreement_score("", "S_A = 1.0 across all three agents"), 1.0)
        # Payload wins over text; out-of-range / booleans / missing -> None (never clamped or guessed).
        self.assertEqual(extract_agreement_score(json.dumps({"agreement_score_sa": 0.55}), "S_A: 0.99"), 0.55)
        for bad_payload, text in (
            (json.dumps({"agreement_score_sa": 1.7}), ""),
            (json.dumps({"agreement_score_sa": True}), ""),
            (json.dumps({"risk_metrics": {"other": 1}}), "Agreement is broad, 0.9 of agents bullish"),
            ("{not json", ""),
            (None, ""),
        ):
            with self.subTest(payload=bad_payload, text=text):
                self.assertIsNone(extract_agreement_score(bad_payload, text))

    def test_amendment_a4_backtest_scores_recommendations_independently_of_sa(self):
        """Missing or invalid S_A must NOT drop valid recommendations from scoring; S_A only stratifies."""
        hist = _bars([10.0, 10.5, 11.0, 10.8, 11.5, 12.0, 12.2], end="2026-11-10")
        spy = _bars([100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0], end="2026-11-10")
        log = [
            # Valid recommendation with NO S_A -> still scored!
            {"session_id": "s-missing", "date": "2026-11-02", "ticker": "UMAC", "action": "BUY", "price": 10.0, "votes": {}},
            # Valid recommendation with INVALID out-of-range S_A -> still scored, S_A stays None (never 0.0)!
            {"session_id": "s-invalid", "date": "2026-11-03", "ticker": "UMAC", "action": "BUY", "price": 10.5, "votes": {"agreement_score_sa": 1.75}},
            # Valid recommendation with valid S_A -> scored AND included in S_A stratification!
            {"session_id": "s-valid", "date": "2026-11-02", "ticker": "AKAM", "action": "TRIM", "price": 10.0, "votes": {"agreement_score_sa": 0.84}},
            # Alert Sentinel row -> strictly isolated from Council backtest even without S_A!
            {
                "session_id": "alert-1",
                "date": "2026-11-02",
                "ticker": "UMAC",
                "action_proposed": "TRIM",
                "decision_outcome": "ALERT_FIRED",
                "price": 10.0,
                "votes": {"source": "alert_sentinel", "rule_id": "mandate:test", "alert_source": "analytics"},
            },
        ]
        res = backtest_decision_log(log, history_provider={"UMAC": hist, "AKAM": hist, "SPY": spy}.get)
        self.assertEqual(res["total_logged"], 3)
        self.assertEqual(res["evaluated_count"], 3)
        by_key = {(e["date"], e["ticker"]): e for e in res["entries"]}
        self.assertIsNone(by_key[("2026-11-02", "UMAC")]["agreement_score_sa"])
        self.assertEqual(by_key[("2026-11-02", "UMAC")]["agreement_score_status"], "MISSING")
        self.assertIsNone(by_key[("2026-11-03", "UMAC")]["agreement_score_sa"])
        self.assertEqual(by_key[("2026-11-03", "UMAC")]["agreement_score_status"], "INVALID")
        self.assertAlmostEqual(by_key[("2026-11-02", "AKAM")]["agreement_score_sa"], 0.84, places=4)
        self.assertEqual(by_key[("2026-11-02", "AKAM")]["agreement_score_status"], "VALID")

        # Renamed consensus-strength stratification excludes missing/invalid S_A without framing S_A as probability.
        self.assertNotIn("agreement_score_calibration", res)
        strat = res["agreement_score_outcome_stratification"]
        self.assertEqual(strat["metric_meaning"], "consensus_strength_not_probability_of_success")
        self.assertIn("consensus strength", strat["interpretation_note"].lower())
        self.assertIn("not a calibrated probability", strat["interpretation_note"].lower())
        self.assertEqual(strat["stratified_count"], 1)
        self.assertEqual(strat["excluded_missing_sa_count"], 1)
        self.assertEqual(strat["excluded_invalid_sa_count"], 1)
        self.assertEqual(strat["buckets"][">=0.80"]["count"], 1)
        self.assertEqual(strat["buckets"]["<0.60"]["count"], 0)
        self.assertEqual(strat["buckets"]["0.60-0.79"]["count"], 0)

        # Full population reconciliation includes scoreless rows and isolates alerts.
        rec = res["reconciliation"]
        self.assertTrue(rec["reconciled"])
        self.assertEqual(rec["alert_rows_isolated"], 1)
        self.assertEqual(rec["total_parsed_recommendations"], 3)
        self.assertEqual(rec["logged_with_valid_sa"], 1)
        self.assertEqual(rec["logged_missing_sa"], 1)
        self.assertEqual(rec["logged_invalid_sa"], 1)
        self.assertEqual(rec["evaluated_with_valid_sa"], 1)
        self.assertEqual(rec["evaluated_without_valid_sa"], 2)

        # Alert path continues to score the isolated alert row independently.
        from decision_backtester import backtest_alert_log
        alert_res = backtest_alert_log(log, history_provider={"UMAC": hist, "AKAM": hist, "SPY": spy}.get)
        self.assertEqual(alert_res["total_logged"], 1)
        self.assertEqual(alert_res["evaluated_count"], 1)

    def test_amendment_a4_logs_one_row_per_ticker_with_or_without_sa(self):
        reply = "### 🎯 Actionable Recommendations\n- [TRIM] UMAC — sell 25% at $9.90\n- [SELL] UMAC — exit\n- [HOLD] AKAM — hold"
        logged = []
        fake_service = type("S", (), {"append_decision_log": lambda self, row: logged.append(row)})()
        snap = {
            "status": "OPEN",
            "tickers": [{
                "ticker": "UMAC",
                "price": 9.6,
                "price_validity": "VALID",
                "freshness": "CURRENT",
                "observation_time": "2026-11-03T15:30:00+00:00",
            }],
        }
        with patch.object(web_server, "get_persistence_service", return_value=fake_service), \
                patch("fetch_stocks.get_global_state_snapshot", return_value=snap):
            n_scored = web_server._log_chat_recommendations(
                reply,
                "turn-x",
                None,
                raw_payload_json=json.dumps({"risk_metrics": {"agreement_score_sa": 0.71, "agreement_score_basis": "estimate"}}),
            )
            # Missing S_A must still persist both valid per-ticker recommendations with S_A explicitly absent.
            n_scoreless = web_server._log_chat_recommendations(reply, "turn-y", None)
            # Invalid out-of-range S_A must also persist recommendations with S_A absent (never coerced to 0.0).
            n_invalid_sa = web_server._log_chat_recommendations(
                reply,
                "turn-z",
                None,
                raw_payload_json=json.dumps({"risk_metrics": {"agreement_score_sa": 1.9}}),
            )
        self.assertEqual((n_scored, n_scoreless, n_invalid_sa), (2, 2, 2))
        self.assertEqual(
            [(r["session_id"], r["ticker"], r["action_proposed"]) for r in logged],
            [
                ("turn-x", "UMAC", "TRIM"), ("turn-x", "AKAM", "HOLD"),
                ("turn-y", "UMAC", "TRIM"), ("turn-y", "AKAM", "HOLD"),
                ("turn-z", "UMAC", "TRIM"), ("turn-z", "AKAM", "HOLD"),
            ],
        )
        # Turn-x has valid S_A + basis
        self.assertEqual([r["votes"]["agreement_score_sa"] for r in logged[:2]], [0.71, 0.71])
        self.assertEqual([r["votes"]["agreement_score_basis"] for r in logged[:2]], ["estimate", "estimate"])
        self.assertEqual([r["votes"]["agreement_score_status"] for r in logged[:2]], ["VALID", "VALID"])
        # Turn-y (missing S_A) omits agreement_score_sa (never 0.0) and marks MISSING
        for row in logged[2:4]:
            self.assertNotIn("agreement_score_sa", row["votes"])
            self.assertEqual(row["votes"]["agreement_score_status"], "MISSING")
        # Turn-z (invalid S_A) omits raw invalid value (never 0.0) and marks INVALID
        for row in logged[4:]:
            self.assertNotIn("agreement_score_sa", row["votes"])
            self.assertEqual(row["votes"]["agreement_score_status"], "INVALID")

    def test_backtester_reads_votes_price_and_uses_most_recent_entries(self):
        hist = _bars([10.0, 10.5, 11.0, 10.8, 11.5, 12.0, 12.1], end="2026-11-10")
        # SQLite shape, newest-first; price only lives in votes.
        log = [
            {"ticker": "UMAC", "action_proposed": "TRIM", "votes": {"price": 10.5}, "timestamp": "2026-11-03T15:00:00+00:00"},
            {"ticker": "SESSION", "action_proposed": "HOLD", "votes": {}, "timestamp": "2026-11-03T14:00:00+00:00"},
            {"ticker": "UMAC", "action_proposed": "BUY", "votes": {"price": 10.0}, "timestamp": "2026-11-02T15:00:00+00:00"},
        ]
        res = backtest_decision_log(_scored(log), history_provider=_provider(hist), max_entries=1)
        self.assertEqual(res["evaluated_count"], 1)
        self.assertEqual(res["entries"][0]["action"], "TRIM")  # the most recent decision, not the oldest
        self.assertAlmostEqual(res["entries"][0]["entry_price"], 10.5, places=4)

    def test_backtester_ignores_transcript_blobs_without_a_ticker(self):
        hist = _bars([10.0, 10.5, 11.0, 10.8, 11.5, 12.0], end="2026-11-09")
        blob = "### 🏁 Final Council Decision\n\n**HOLD**\n\nRKLB leads; trim tranche armed at $72. " * 3
        log = [
            {"ticker": None, "action_proposed": blob, "timestamp": "2026-11-02T00:00:00Z"},
            {"ticker": None, "action_proposed": "TRIM RCAT", "timestamp": "2026-11-02T00:00:00Z"},
        ]
        seen = []
        res = backtest_decision_log(_scored(log), history_provider=lambda s: seen.append(s) or hist)
        self.assertEqual(seen, ["RCAT", "SPY"])  # the blob never yields a pseudo-ticker like "HOLD"
        self.assertEqual(res["entries"][0]["action"], "TRIM")

    def test_extract_chat_recommendations_parses_actionable_section_only(self):
        text = "\n".join([
            "### 🏁 Final Council Decision",
            "**HOLD**",
            "* **[TRIM] RCAT** — mention outside section is ignored $1.00",
            "### 🎯 Actionable Recommendations",
            "* **[HOLD] UMAC** — Maintain 1,860 shares; stop at $8.71 (465 shares [25%] limit $8.67).",
            "* **[TRIM] RCAT** — Sell 120 shares at limit $12.40.",
            "* **[WATCH] AMZN** — Inactive watchlist holding ($252.52).",
            "* **[LESSON] PORTFOLIO** — Tighten stops before PCE.",
            "* **[BUY] FAKE** — Not a tracked ticker at $5.00.",
            "* **[HOLD] UMAC** — duplicate is dropped.",
            "#### Adversarial Framing",
            "* **[SELL] UMAC** — after the section ends $1.00",
        ])
        recos = extract_chat_recommendations(text, known_tickers={"UMAC", "RCAT", "AMZN"})
        self.assertEqual([(r["ticker"], r["action"]) for r in recos], [("UMAC", "HOLD"), ("RCAT", "TRIM")])
        self.assertAlmostEqual(recos[0]["level"], 8.71, places=2)
        self.assertAlmostEqual(recos[1]["level"], 12.40, places=2)
        self.assertEqual(extract_chat_recommendations("no headings here"), [])

    def test_chat_recommendations_are_logged_as_per_ticker_rows(self):
        appended = []

        class FakeSvc:
            def append_decision_log(self, entry, prepend=False, caller_role=None):
                appended.append(entry)

        text = "Agreement Score: 0.8\n### 🎯 Actionable Recommendations\n- **[TRIM] UMAC** — Sell 465 shares at $8.67."
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()), \
                patch("fetch_stocks.get_global_state_snapshot", return_value={
                    "tickers": [{
                        "ticker": "UMAC",
                        "price": 8.82,
                        "price_validity": "VALID",
                        "freshness": "CURRENT",
                        "observation_time": "2026-11-03T15:30:00+00:00",
                    }]
                }):
            n = web_server._log_chat_recommendations(text, "turn-x", {"UMAC"})
        self.assertEqual(n, 1)
        self.assertEqual(appended[0]["ticker"], "UMAC")
        self.assertEqual(appended[0]["action_proposed"], "TRIM")
        self.assertEqual(appended[0]["session_id"], "turn-x")
        # Entry price is the live spot, not the $8.67 limit the bullet cites.
        self.assertAlmostEqual(appended[0]["votes"]["price"], 8.82, places=2)
        self.assertAlmostEqual(appended[0]["votes"]["level"], 8.67, places=2)

    def test_review_endpoint_runs_read_only_review_engine_with_evidence(self):
        captured = {}

        class FakeSvc:
            def get_decision_log(self):
                return [{"ticker": "SESSION", "action_proposed": "HOLD", "timestamp": "2026-11-03T14:00:00+00:00"}]

            def get_trade_lessons(self):
                return [{"id": 1, "rule": "L-1: Example lesson"}]

        def fake_engine(query):
            captured["query"] = query
            return "### 🎯 Actionable Recommendations\n- [LESSON] PORTFOLIO — Log per-ticker decisions."

        tool_names = {t.__name__ for t in web_server.review_log_engine._agent_tools}
        self.assertNotIn("update_trade_lessons", tool_names)
        self.assertNotIn(web_server.review_log_engine, web_server.terminal_tools)

        client = TestClient(web_server.app, headers=_gem_session_headers())
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()), \
                patch.object(web_server, "review_log_engine", side_effect=fake_engine):
            res = client.post("/api/review", json={"message": "Review Log", "turn_id": "turn-review-1"})
        body = res.json()
        self.assertEqual(body["status"], "success")
        self.assertIn("[LESSON]", body["response"])
        self.assertIn("Evidence base", body["response"])
        self.assertEqual(body["evidence"]["session_level_rows_not_scorable"], 1)
        self.assertIn("REVIEW_EVIDENCE", captured["query"])
        self.assertIn("L-1: Example lesson", captured["query"])

    def test_add_trade_lesson_endpoint_persists_owner_approved_lesson(self):
        saved = {}

        class FakeSvc:
            def get_trade_lessons(self):
                return [{"date": "2026-11-01", "ticker": "UMAC", "lesson": "Existing lesson"}]

            def save_trade_lessons(self, items):
                saved["items"] = items

        client = TestClient(web_server.app, headers=_gem_session_headers())
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()):
            res = client.post("/api/trade_lessons/add", json={"ticker": "UMAC", "lesson": "Tighten stop pre-PCE"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(saved["items"]), 2)
        self.assertEqual(saved["items"][1]["ticker"], "UMAC")
        self.assertEqual(saved["items"][1]["lesson"], "Tighten stop pre-PCE")

    def test_sec_edgar_dilution_warning_caching_and_urls(self):
        tmp = tempfile.TemporaryDirectory()
        calls = []

        def fake_http(url: str):
            calls.append(url)
            if "company_tickers.json" in url:
                return {"0": {"cik_str": 1712762, "ticker": "UMAC", "title": "Unusual Machines"}}
            return {
                "name": "Unusual Machines, Inc.",
                "filings": {
                    "recent": {
                        "form": ["424B5", "8-K", "10-Q"],
                        "filingDate": ["2026-11-23", "2026-11-10", "2026-11-01"],
                        "accessionNumber": ["0001712762-26-000101", "0001712762-26-000090", "0001712762-26-000050"],
                        "primaryDocument": ["prospectus.htm", "form8k.htm", "q3.htm"],
                        "primaryDocDescription": ["Prospectus Supplement", "Current Report", "Quarterly Report"],
                    }
                },
            }

        try:
            cache_path = os.path.join(tmp.name, "sec_cache.json")
            now_ts = 1795500000.0  # 2026-11-24 UTC
            res = fetch_recent_sec_filings("umac", cache_path=cache_path, http_get=fake_http, now_ts=now_ts)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["cik"], "0001712762")
            self.assertTrue(res["dilution_warning_72h"])
            self.assertEqual(
                res["filings"][0]["url"],
                "https://www.sec.gov/Archives/edgar/data/1712762/000171276226000101/prospectus.htm",
            )
            self.assertEqual(len(calls), 2)

            # Second call within 6h must hit local cache (0 extra HTTP calls)
            res_cached = fetch_recent_sec_filings("UMAC", cache_path=cache_path, http_get=fake_http, now_ts=now_ts + 60)
            self.assertTrue(res_cached["cached"])
            self.assertEqual(len(calls), 2)
        finally:
            tmp.cleanup()

    def test_phase2_analytics_http_routes(self):
        client = TestClient(web_server.app, headers=_gem_session_headers())
        with (
            patch.object(web_server, "backtest_decision_log", return_value={"evaluated_count": 3, "hit_rate_pct": 66.7, "entries": []}),
            patch.object(web_server, "fetch_recent_sec_filings", return_value={"status": "ok", "ticker": "UMAC", "dilution_warning_72h": False, "filings": []}),
        ):
            r_bt = client.get("/api/analytics/backtest")
            r_sec = client.get("/api/analytics/sec/UMAC")
        self.assertEqual(r_bt.status_code, 200)
        self.assertEqual(r_bt.json()["evaluated_count"], 3)
        self.assertEqual(r_sec.status_code, 200)
        self.assertEqual(r_sec.json()["ticker"], "UMAC")

    def test_directional_returns_and_defensive_adverse_excursion_do_not_cancel(self):
        """A favourable BUY (+10%) and favourable TRIM (-10%) cancel in raw asset return (0%)
        but reinforce in directional recommendation return (+10%), and defensive upside rally is
        recorded as negative directional_mae_pct while legacy raw fields remain unchanged."""
        idx = pd.bdate_range("2026-11-02", periods=6, tz="America/New_York")
        up_df = pd.DataFrame(
            {
                "High": [10.0, 10.4, 10.8, 11.2, 11.1, 11.0],
                "Low": [10.0, 9.7, 9.8, 10.2, 10.5, 10.8],
                "Close": [10.0, 10.2, 10.4, 10.6, 10.8, 11.0],
            },
            index=idx,
        )
        dn_df = pd.DataFrame(
            {
                "High": [10.0, 10.6, 10.2, 9.8, 9.5, 9.2],  # +6% upside rally is adverse for TRIM
                "Low": [10.0, 9.8, 9.4, 9.1, 8.8, 8.9],     # -12% downside drop is favourable for TRIM
                "Close": [10.0, 9.9, 9.6, 9.4, 9.2, 9.0],
            },
            index=idx,
        )
        flat_spy = pd.DataFrame({"Close": [100.0] * 6}, index=idx)
        log = _scored([
            {"session_id": "d1", "date": "2026-11-02", "ticker": "AAA", "action": "BUY", "price": 10.0},
            {"session_id": "d2", "date": "2026-11-02", "ticker": "BBB", "action": "TRIM", "price": 10.0},
        ])
        res = backtest_decision_log(
            log,
            history_provider={"AAA": up_df, "BBB": dn_df, "SPY": flat_spy}.get,
            friction_pct=1.0,
        )
        self.assertEqual(res["evaluated_count"], 2)
        self.assertAlmostEqual(res["hit_rate_pct"], 100.0, places=1)
        # Raw asset returns cancel to 0.0%, while directional recommendation metrics reinforce at +10.0%.
        self.assertAlmostEqual(res["avg_ret_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(res["avg_vs_spy_5d_pct"], 0.0, places=2)
        self.assertAlmostEqual(res["avg_gross_directional_ret_5d_pct"], 10.0, places=2)
        self.assertAlmostEqual(res["avg_directional_vs_spy_5d_pct"], 10.0, places=2)
        # Net directional: BUY (+10 - 1.0 = +9.0), TRIM (+10 - 0.5 = +9.5) -> avg +9.25%.
        self.assertAlmostEqual(res["avg_net_directional_ret_5d_pct"], 9.25, places=2)

        by_tk = {e["ticker"]: e for e in res["entries"]}
        self.assertEqual(by_tk["AAA"]["direction"], "POSITIVE")
        self.assertAlmostEqual(by_tk["AAA"]["directional_mfe_pct"], 12.0, places=2)
        self.assertAlmostEqual(by_tk["AAA"]["directional_mae_pct"], -3.0, places=2)
        self.assertEqual(by_tk["BBB"]["direction"], "DEFENSIVE")
        self.assertAlmostEqual(by_tk["BBB"]["directional_mfe_pct"], 12.0, places=2)
        self.assertAlmostEqual(by_tk["BBB"]["directional_mae_pct"], -6.0, places=2)
        # Legacy raw excursion fields stay untouched in meaning.
        self.assertAlmostEqual(by_tk["BBB"]["max_favorable_pct"], 6.0, places=2)
        self.assertAlmostEqual(by_tk["BBB"]["max_adverse_pct"], -12.0, places=2)
        self.assertEqual(res["by_action"]["TRIM"]["direction"], "DEFENSIVE")
        self.assertAlmostEqual(res["by_action"]["TRIM"]["avg_directional_mae_pct"], -6.0, places=2)

    def test_reconciliation_tracks_missing_invalid_pending_conflicts_and_limit(self):
        idx = pd.bdate_range("2026-11-02", periods=8, tz="America/New_York")
        umac = pd.DataFrame({"Close": [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7]}, index=idx)
        spy = pd.DataFrame({"Close": [100.0] * 8}, index=idx)
        log = _scored([
            # Evaluated #1 (older, will be unexamined when max_entries=1!)
            {"session_id": "s1", "ticker": "UMAC", "action": "BUY", "date": "2026-11-02", "price": 10.0},
            # Duplicate of s1 on same date/ticker/action
            {"session_id": "s1b", "ticker": "UMAC", "action": "BUY", "date": "2026-11-02", "price": 10.0},
            # Conflicting session (2 rows dropped)
            {"session_id": "conf", "ticker": "UMAC", "action": "HOLD", "timestamp": "2026-11-03T15:00:00Z"},
            {"session_id": "conf", "ticker": "UMAC", "action": "TRIM", "timestamp": "2026-11-03T15:00:00Z"},
            # Excluded: missing ticker
            {"session_id": "notk", "ticker": "", "action": "BUY", "date": "2026-11-03"},
            # Excluded: invalid timestamp (-00:00)
            {"session_id": "badts", "ticker": "UMAC", "action": "BUY", "timestamp": "2026-11-04T15:00:00-00:00"},
            # Excluded: missing price history (e.g. rate-limited/unavailable)
            {"session_id": "nohist", "ticker": "NOHIST", "action": "BUY", "date": "2026-11-04"},
            # Excluded: invalid logged price (negative)
            {"session_id": "badpx", "ticker": "UMAC", "action": "ADD", "date": "2026-11-04", "price": -5.0},
            # Pending (not enough forward sessions)
            {"session_id": "pend", "ticker": "UMAC", "action": "HOLD", "date": "2026-11-10"},
            # Evaluated #2 (newest, hits max_entries=1)
            {"session_id": "s2", "ticker": "UMAC", "action": "BUY", "date": "2026-11-04", "price": 10.2},
        ])
        res = backtest_decision_log(
            log,
            history_provider={"UMAC": umac, "SPY": spy}.get,
            max_entries=1,
        )
        rec = res["reconciliation"]
        self.assertTrue(rec["reconciled"])
        self.assertFalse(rec["fully_examined"])
        self.assertEqual(rec["total_logged"], 10)
        self.assertEqual(rec["duplicates_removed"], 1)
        self.assertEqual(rec["conflicting_sessions_excluded"], 1)
        self.assertEqual(rec["conflicting_rows_excluded"], 2)
        self.assertEqual(rec["eligible_after_dedupe"], 7)
        self.assertEqual(rec["evaluated_count"], 1)
        self.assertEqual(rec["pending_count"], 1)
        self.assertGreaterEqual(rec["unexamined_due_to_limit"], 1)
        self.assertEqual(
            rec["eligible_after_dedupe"],
            rec["evaluated_count"] + rec["pending_count"] + rec["excluded_total"] + rec["unexamined_due_to_limit"],
        )

        # With high limit, every single excluded bucket is examined and reconciled with fully_examined=True.
        res_full = backtest_decision_log(log, history_provider={"UMAC": umac, "SPY": spy}.get, max_entries=25)
        rec_f = res_full["reconciliation"]
        self.assertTrue(rec_f["reconciled"])
        self.assertTrue(rec_f["fully_examined"])
        self.assertEqual(rec_f["unexamined_due_to_limit"], 0)
        self.assertEqual(rec_f["evaluated_count"], 2)
        self.assertEqual(rec_f["pending_count"], 1)
        self.assertEqual(rec_f["excluded_missing_ticker"], 1)
        self.assertEqual(rec_f["excluded_invalid_timestamp"], 1)
        self.assertEqual(rec_f["excluded_missing_history"], 1)
        self.assertEqual(rec_f["excluded_invalid_price"], 1)
        self.assertEqual(rec_f["excluded_total"], 4)

    def test_price_adjustment_splits_dividends_and_basis_mismatch_guard(self):
        """Splits and cash dividends must not create artificial losses when paired with unadjusted
        logged spot prices, and unexplained basis mismatches must be explicitly rejected."""
        idx = pd.bdate_range("2026-11-02", periods=6, tz="America/New_York")
        flat_spy = pd.DataFrame({"Close": [100.0] * 6}, index=idx)

        # 1. DataFrame with Adj Close + 2:1 split on Day 2: unadjusted logged intraday entry=98.0 (vs 100 close)
        #    normalizes to 49.0 on adjusted basis -> +2.04% true intraday return, 0.0% close-to-close vs SPY.
        df_adj_split = pd.DataFrame(
            {
                "High": [101.0, 101.0, 51.0, 51.0, 51.0, 51.0],
                "Low": [97.0, 99.0, 49.0, 49.0, 49.0, 49.0],
                "Close": [100.0, 100.0, 50.0, 50.0, 50.0, 50.0],
                "Adj Close": [50.0, 50.0, 50.0, 50.0, 50.0, 50.0],
            },
            index=idx,
        )
        res_split = backtest_decision_log(
            _scored([{"ticker": "SPLT", "action": "BUY", "date": "2026-11-02", "price": 98.0}]),
            history_provider={"SPLT": df_adj_split, "SPY": flat_spy}.get,
        )
        self.assertEqual(res_split["evaluated_count"], 1)
        es = res_split["entries"][0]
        self.assertTrue(es["price_basis_normalized"])
        self.assertAlmostEqual(es["price_adjustment_factor"], 0.5, places=4)
        self.assertAlmostEqual(es["entry_price"], 49.0, places=2)
        self.assertAlmostEqual(es["ret_5d_pct"], 2.04, places=2)
        self.assertAlmostEqual(es["vs_spy_5d_pct"], 0.0, places=2)

        # 2. auto_adjust=True frame with TWO dividends ($2 pre-split -> $1 split-adj each) and 2:1 split:
        #    economically flat $100 stock -> adjusted close = 48.0 throughout, unadjusted logged_price = 100.0.
        df_auto_adj = pd.DataFrame(
            {
                "High": [48.5] * 6,
                "Low": [47.5] * 6,
                "Close": [48.0] * 6,
                "Dividends": [0.0, 1.0, 0.0, 1.0, 0.0, 0.0],
                "Stock Splits": [0.0, 0.0, 0.0, 0.0, 2.0, 0.0],
            },
            index=idx,
        )
        res_div = backtest_decision_log(
            _scored([{"ticker": "DIVS", "action": "BUY", "date": "2026-11-02", "price": 100.0}]),
            history_provider={"DIVS": df_auto_adj, "SPY": flat_spy}.get,
        )
        self.assertEqual(res_div["evaluated_count"], 1)
        ed = res_div["entries"][0]
        self.assertTrue(ed["price_basis_normalized"])
        self.assertAlmostEqual(ed["entry_price"], 48.0, places=2)
        self.assertAlmostEqual(ed["ret_5d_pct"], 0.0, places=2)

        # 3. Unexplained basis mismatch (adjusted Close=50 without Adj Close/Splits metadata vs unadjusted 100.0):
        #    explicitly rejected as excluded_price_basis_mismatch, never creating a phantom -50% crash.
        df_unexplained = pd.DataFrame(
            {"High": [51.0] * 6, "Low": [49.0] * 6, "Close": [50.0] * 6},
            index=idx,
        )
        res_mismatch = backtest_decision_log(
            _scored([{"ticker": "MISM", "action": "BUY", "date": "2026-11-02", "price": 100.0}]),
            history_provider={"MISM": df_unexplained, "SPY": flat_spy}.get,
        )
        self.assertEqual(res_mismatch["evaluated_count"], 0)
        self.assertEqual(res_mismatch["reconciliation"]["excluded_price_basis_mismatch"], 1)
        self.assertTrue(res_mismatch["reconciliation"]["reconciled"])

    def test_statistical_uncertainty_effective_n_and_prospective_regime_logging(self):
        # Overlapping 5-session windows on same ticker reduce effective_independent_count below evaluated_count.
        idx = pd.bdate_range("2026-11-02", periods=10, tz="America/New_York")
        umac = pd.DataFrame({"Close": [10.0 + i * 0.2 for i in range(10)]}, index=idx)
        spy = pd.DataFrame({"Close": [100.0] * 10}, index=idx)
        log = _scored([
            {"session_id": "o1", "ticker": "UMAC", "action": "BUY", "date": "2026-11-02", "votes": {"regime": "BULL_QUIET"}},
            {"session_id": "o2", "ticker": "UMAC", "action": "BUY", "date": "2026-11-03", "votes": {"regime": "BULL_QUIET"}},
            {"session_id": "o3", "ticker": "UMAC", "action": "BUY", "date": "2026-11-04"},  # legacy row -> UNKNOWN
        ])
        res = backtest_decision_log(log, history_provider={"UMAC": umac, "SPY": spy}.get)
        stats = res["statistical_summary"]
        self.assertEqual(stats["evaluated_count"], 3)
        self.assertEqual(stats["effective_independent_count"], 1)
        self.assertEqual(stats["overlapping_window_clusters"], 1)
        self.assertEqual(stats["overlapping_same_ticker_count"], 2)
        self.assertEqual(stats["distinct_session_dates"], 3)
        self.assertEqual(stats["distinct_decision_dates"], 3)
        # Only 1 non-overlapping market-window cluster exists -> dependence-aware 95% CI is unavailable.
        self.assertIsNone(stats["hit_rate_ci95_pct"])
        self.assertIsNone(stats["hit_rate_ci95_spans_50"])
        self.assertEqual(stats["ci_method"], "unavailable")
        self.assertEqual(
            stats["hit_rate_ci95_unavailable_reason"],
            "fewer_than_2_non_overlapping_market_window_clusters",
        )
        self.assertTrue(stats["small_sample_warning"])
        self.assertIn("BULL_QUIET", res["by_regime"])
        self.assertEqual(res["by_regime"]["BULL_QUIET"]["count"], 2)
        self.assertIn("UNKNOWN", res["by_regime"])
        self.assertEqual(res["by_regime"]["UNKNOWN"]["count"], 1)

        # Prospective contemporaneous regime logging in _log_chat_recommendations
        logged = []

        class FakeSvc:
            def append_decision_log(self, entry, prepend=False, caller_role=None):
                logged.append(entry)

        text = "Agreement Score: 0.84\n### 🎯 Actionable Recommendations\n- **[BUY] UMAC** — Add at $10.00."
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()), \
                patch("fetch_stocks.get_global_state_snapshot", return_value={"tickers": []}):
            # Verifiable BEAR_VOLATILE with VIX is recorded
            web_server._log_chat_recommendations(
                text,
                "turn-reg-1",
                {"UMAC"},
                precomputed_analytics={"regime": {"volatility_state": "BEAR_VOLATILE", "vix": 24.8, "volatility_regime": "ELEVATED"}},
            )
            # Unverified fallback NEUTRAL with no VIX and no SPY telemetry is NOT recorded
            web_server._log_chat_recommendations(
                text,
                "turn-reg-2",
                {"UMAC"},
                precomputed_analytics={"regime": {"volatility_state": "NEUTRAL", "vix": None}},
            )
        self.assertEqual(logged[0]["votes"]["regime"], "BEAR_VOLATILE")
        self.assertEqual(logged[0]["votes"]["vix_at_eval"], 24.8)
        self.assertNotIn("regime", logged[1]["votes"])

    def test_contemporaneous_market_evidence_snapshot_validation_coverage_and_isolation(self):
        from decision_backtester import (
            MAX_MARKET_EVIDENCE_BYTES,
            build_market_evidence_snapshot,
            validate_market_evidence_snapshot,
        )

        decision_snapshot = {
            "status": "OPEN",
            # Protected financial state deliberately injected into live_state to verify it is NEVER copied!
            "local_storage_state": {
                "mutable_state": {
                    "unallocated_cash_eur": 12345.67,
                    "portfolio_snapshot": [{"ticker": "UMAC", "shares": 999, "wac": 4.21}],
                }
            },
            "tickers": [
                {
                    "ticker": "UMAC",
                    "price": 10.25,
                    "price_validity": "VALID",
                    "freshness": "CURRENT",
                    "price_source": "ALPACA",
                    "observation_time": "2026-11-02T15:30:00Z",
                    "rvol": 2.4,
                    "vwap": 10.10,
                    "distance_from_vwap": 1.48,
                    "net_gex_total": -12.5,
                    "dealer_posture": "SHORT_GAMMA",
                    "gamma_flip_price": 9.80,
                    "rsi": 64.2,
                    "atr_percent": 5.1,
                    "session_change_pct": 3.2,
                    "gap_percent": 0.9,
                    "trend": "UPTREND",
                    "signal": "BREAKOUT",
                    "score": 82,
                },
                {
                    "ticker": "SPY",
                    "price": 580.50,
                    "price_validity": "VALID",
                    "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:10Z",
                },
                {
                    "ticker": "^VIX",
                    "price": 19.4,
                    "price_validity": "VALID",
                    "freshness": "DELAYED",
                    "observation_time": "2026-11-02T15:25:00Z",
                },
                {
                    "ticker": "^VVIX",
                    "price": 96.2,
                    "price_validity": "VALID",
                    "freshness": "DELAYED",
                    "observation_time": "2026-11-02T15:25:00Z",
                },
            ],
        }
        analytics_ctx = {
            "regime": {
                "volatility_state": "BULL_VOLATILE",
                "volatility_regime": "ELEVATED",
                "vix": 19.4,
                "vvix": 96.2,
            },
            "positions": [{"ticker": "UMAC", "shares": 999, "wac": 4.21}],
            "cash_reconciliation": {"unallocated_cash_eur": 12345.67},
        }
        # Mutated later snapshot must NOT contaminate evidence when decision_snapshot is supplied!
        later_live_snapshot = {
            "status": "CLOSED",
            "tickers": [{
                "ticker": "UMAC",
                "price": 99.99,
                "price_validity": "VALID",
                "freshness": "CURRENT",
                "observation_time": "2026-12-25T20:00:00Z",
            }],
        }

        logged = []
        fake_svc = type("S", (), {"append_decision_log": lambda self, row: logged.append(row)})()
        reply = "### 🎯 Actionable Recommendations\n- [BUY] UMAC — Add on breakout above $10.20."
        capture_stats = {}
        with patch.object(web_server, "get_persistence_service", return_value=fake_svc), \
                patch("fetch_stocks.get_global_state_snapshot", return_value=later_live_snapshot):
            n = web_server._log_chat_recommendations(
                reply,
                "turn-ev-1",
                {"UMAC"},
                precomputed_analytics=analytics_ctx,
                live_state=decision_snapshot,
                snapshot_fingerprint="abcdef0123456789",
                capture_stats=capture_stats,
            )
        self.assertEqual(n, 1)
        self.assertEqual(capture_stats["parsed_count"], 1)
        self.assertEqual(capture_stats["logged_count"], 1)
        self.assertFalse(capture_stats["agreement_score_available"])

        ev = logged[0]["votes"]["market_evidence"]
        validated_ev = validate_market_evidence_snapshot(ev)
        self.assertEqual(validated_ev["coverage_status"], "COMPLETE")
        self.assertEqual(validated_ev["missing_components"], [])
        self.assertEqual(validated_ev["session_id"], "turn-ev-1")
        self.assertEqual(validated_ev["snapshot_fingerprint"], "abcdef0123456789")
        self.assertIn("bucketed", validated_ev["snapshot_fingerprint_scope"])
        self.assertEqual(validated_ev["market_status"], "OPEN")
        # Contemporaneous price ($10.25) recorded, NOT mutated later price ($99.99).
        self.assertAlmostEqual(validated_ev["ticker_observation"]["spot"], 10.25, places=2)
        self.assertEqual(validated_ev["ticker_observation"]["observation_time_utc"], "2026-11-02T15:30:00+00:00")
        self.assertAlmostEqual(validated_ev["ticker_observation"]["telemetry"]["rvol"], 2.4, places=2)
        self.assertAlmostEqual(validated_ev["ticker_observation"]["telemetry"]["vwap"], 10.10, places=2)
        self.assertAlmostEqual(validated_ev["ticker_observation"]["telemetry"]["net_gex_total"], -12.5, places=2)
        self.assertEqual(validated_ev["ticker_observation"]["telemetry"]["dealer_posture"], "SHORT_GAMMA")
        self.assertAlmostEqual(validated_ev["spy_benchmark"]["spot"], 580.50, places=2)
        self.assertEqual(validated_ev["spy_benchmark"]["observation_time_utc"], "2026-11-02T15:30:10+00:00")
        self.assertEqual(validated_ev["macro_context"]["regime"], "BULL_VOLATILE")
        self.assertAlmostEqual(validated_ev["macro_context"]["vix"]["spot"], 19.4, places=2)
        self.assertEqual(validated_ev["macro_context"]["vix"]["freshness"], "DELAYED")
        self.assertEqual(validated_ev["macro_context"]["vix"]["observation_time_utc"], "2026-11-02T15:25:00+00:00")
        self.assertAlmostEqual(validated_ev["macro_context"]["vvix"]["spot"], 96.2, places=2)

        # Protected financial state must NEVER appear in the evidence blob, and size must stay bounded.
        serialized = json.dumps(validated_ev, separators=(",", ":"))
        self.assertLessEqual(len(serialized.encode("utf-8")), MAX_MARKET_EVIDENCE_BYTES)
        for forbidden in ("12345.67", "999", "4.21", "unallocated_cash_eur", "portfolio_snapshot", "shares", "wac"):
            self.assertNotIn(forbidden, serialized)

        # Validator explicitly rejects forbidden protected financial keys and naive/missing UTC timestamps.
        with self.assertRaises(ValueError):
            validate_market_evidence_snapshot({**validated_ev, "unallocated_cash_eur": 500.0})
        with self.assertRaises(ValueError):
            validate_market_evidence_snapshot({**validated_ev, "decision_timestamp_utc": "2026-11-02T15:30:00"})

        # Missing timestamps / unavailable telemetry remain explicitly unavailable (PARTIAL, never invented).
        partial_ev = build_market_evidence_snapshot(
            decision_timestamp_utc="2026-11-02T15:31:00Z",
            session_id="turn-ev-2",
            ticker="UMAC",
            action="HOLD",
            live_state={
                "status": "OPEN",
                "tickers": [{"ticker": "UMAC", "price": 10.25}],  # missing validity, freshness, obs_time, telemetry
            },
            precomputed_analytics={"regime": {"volatility_state": "BEAR_VOLATILE", "vix": 26.0}},
        )
        self.assertEqual(partial_ev["coverage_status"], "PARTIAL")
        self.assertEqual(partial_ev["ticker_observation"]["price_validity"], "UNAVAILABLE")
        self.assertEqual(partial_ev["ticker_observation"]["freshness"], "UNAVAILABLE")
        self.assertIsNone(partial_ev["ticker_observation"]["observation_time_utc"])
        self.assertIn("observation_time_utc", partial_ev["ticker_observation"]["missing_fields"])
        self.assertIn("telemetry.vwap", partial_ev["ticker_observation"]["missing_fields"])
        self.assertEqual(partial_ev["spy_benchmark"]["status"], "UNAVAILABLE")
        # VIX came only from precomputed_analytics without a ^VIX snapshot row -> provenance stays UNAVAILABLE!
        self.assertAlmostEqual(partial_ev["macro_context"]["vix"]["spot"], 26.0, places=2)
        self.assertEqual(partial_ev["macro_context"]["vix"]["freshness"], "UNAVAILABLE")
        self.assertIsNone(partial_ev["macro_context"]["vix"]["observation_time_utc"])

        # Backtester reports COMPLETE / PARTIAL / UNAVAILABLE (legacy) market evidence coverage cleanly.
        idx = pd.bdate_range("2026-11-02", periods=8, tz="America/New_York")
        umac_df = pd.DataFrame({"Close": [10.0, 10.2, 10.4, 10.5, 10.7, 11.0, 11.1, 11.2]}, index=idx)
        spy_df = pd.DataFrame({"Close": [580.0] * 8}, index=idx)
        mixed_log = [
            {
                "session_id": "t-complete",
                "ticker": "UMAC",
                "action_proposed": "BUY",
                "timestamp": "2026-11-02T15:31:00Z",
                "price": 10.25,
                "votes": {"agreement_score_sa": 0.85, "market_evidence": validated_ev},
            },
            {
                "session_id": "t-partial",
                "ticker": "UMAC",
                "action_proposed": "HOLD",
                "timestamp": "2026-11-03T15:31:00Z",
                "price": 10.20,
                "votes": {"market_evidence": partial_ev},  # scoreless + partial evidence
            },
            {
                "session_id": "t-legacy",
                "ticker": "UMAC",
                "action_proposed": "TRIM",
                "date": "2026-11-04",
                "price": 10.40,  # legacy row: no market_evidence, no S_A, no regime
            },
        ]
        bt = backtest_decision_log(mixed_log, history_provider={"UMAC": umac_df, "SPY": spy_df}.get)
        self.assertEqual(bt["evaluated_count"], 3)
        cov = bt["evidence_coverage"]
        self.assertFalse(cov["is_subset_of_logged"])
        self.assertEqual(cov["logged_missing_sa"], 2)
        self.assertEqual(cov["agreement_stratification_sample_size"], 1)
        self.assertEqual(cov["market_context_snapshots"]["evaluated"], {"complete": 1, "partial": 1, "unavailable": 1})
        by_act = {e["action"]: e for e in bt["entries"]}
        self.assertEqual(by_act["BUY"]["market_evidence_status"], "COMPLETE")
        self.assertEqual(by_act["HOLD"]["market_evidence_status"], "PARTIAL")
        self.assertEqual(by_act["TRIM"]["market_evidence_status"], "UNAVAILABLE")
        self.assertEqual(by_act["TRIM"]["regime"], "UNKNOWN")

        # Review evidence exposes coverage, consensus-strength semantics, and alert isolation cleanly.
        fake_rev_svc = type("RevSvc", (), {
            "get_decision_log": lambda self: mixed_log,
            "get_trade_lessons": lambda self: [],
        })()
        with patch.object(web_server, "get_persistence_service", return_value=fake_rev_svc), \
                patch.object(web_server, "backtest_decision_log", return_value=bt), \
                patch.object(web_server, "backtest_alert_log", return_value={"total_logged": 0, "evaluated_count": 0, "entries": []}):
            rev_ev = web_server._build_review_evidence(limit=25)
        self.assertEqual(rev_ev["data_quality"]["agreement_score_interpretation"], "consensus_strength_not_probability_of_success")
        self.assertEqual(rev_ev["data_quality"]["agreement_stratification_sample_size"], 1)
        self.assertEqual(rev_ev["data_quality"]["logged_missing_sa"], 2)
        self.assertEqual(rev_ev["data_quality"]["market_context_snapshots"]["evaluated"], {"complete": 1, "partial": 1, "unavailable": 1})
        self.assertNotIn("agreement_score_calibration", rev_ev["backtest_summary"])
        self.assertIn("agreement_score_outcome_stratification", rev_ev["backtest_summary"])

    def test_three_state_sa_status_end_to_end_logging_persistence_and_backtest_reconciliation(self):
        """End-to-end: missing, malformed, boolean, non-finite, out-of-range, and valid S_A values
        flow through _log_chat_recommendations -> persisted rows -> backtest_decision_log without
        losing MISSING vs INVALID distinction, while preserving precedence, legacy compatibility,
        alert isolation, and market evidence snapshots."""
        from decision_backtester import (
            backtest_alert_log,
            extract_agreement_score_with_status,
            validate_market_evidence_snapshot,
        )

        # 1. Payload-over-text precedence: invalid higher-precedence payload must NOT be overridden by valid text!
        for bad_payload in (
            json.dumps({"risk_metrics": {"agreement_score_sa": 1.8}}),
            json.dumps({"risk_metrics": {"agreement_score_sa": -0.25}}),
            json.dumps({"risk_metrics": {"agreement_score_sa": True}}),
            json.dumps({"risk_metrics": {"agreement_score_sa": "malformed"}}),
            '{"risk_metrics": {"agreement_score_sa": NaN}}',
            '{"risk_metrics": {"agreement_score_sa": Infinity}}',
        ):
            score, status = extract_agreement_score_with_status(bad_payload, "Agreement Score: 0.85")
            self.assertIsNone(score)
            self.assertEqual(status, "INVALID")

        # Text-only invalid values also classify as INVALID (never MISSING or 0.0)
        for bad_text in (
            "Agreement Score: 1.5",
            "S_A = -0.2",
            "Agreement Score: true",
            "Agreement Score: NaN",
            "S_A: bogus",
        ):
            score, status = extract_agreement_score_with_status(None, bad_text)
            self.assertIsNone(score)
            self.assertEqual(status, "INVALID")

        self.assertEqual(extract_agreement_score_with_status(None, "No score here"), (None, "MISSING"))
        self.assertEqual(
            extract_agreement_score_with_status(json.dumps({"risk_metrics": {"agreement_score_sa": 0.0}}), ""),
            (0.0, "VALID"),
        )

        # 2. End-to-end ingestion via _log_chat_recommendations() -> persisted rows -> backtest_decision_log()
        persisted_rows = []

        class FakePersistence:
            def append_decision_log(self, row, prepend=False, caller_role=None):
                persisted_rows.append(row)

            def get_decision_log(self):
                return list(persisted_rows)

        snap = {
            "status": "OPEN",
            "tickers": [
                {
                    "ticker": "AAA", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 2.0, "vwap": 9.9, "net_gex_total": 1.5,
                },
                {
                    "ticker": "BBB", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 1.8, "vwap": 9.95, "net_gex_total": -2.0,
                },
                {
                    "ticker": "CCC", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 1.5, "vwap": 9.9, "net_gex_total": 0.5,
                },
                {
                    "ticker": "DDD", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 1.6, "vwap": 9.9, "net_gex_total": 0.5,
                },
                {
                    "ticker": "EEE", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 1.7, "vwap": 9.9, "net_gex_total": 0.5,
                },
                {
                    "ticker": "FFF", "price": 10.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z", "rvol": 1.9, "vwap": 9.9, "net_gex_total": 0.5,
                },
                {
                    "ticker": "SPY", "price": 580.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:05Z",
                },
                {
                    "ticker": "^VIX", "price": 18.0, "price_validity": "VALID", "freshness": "CURRENT",
                    "observation_time": "2026-11-02T15:30:00Z",
                },
            ],
        }
        analytics_ctx = {"regime": {"volatility_state": "BULL_QUIET", "volatility_regime": "NORMAL", "vix": 18.0}}

        cases = [
            # (ticker, turn_id, payload_json, text_prefix, expected_status, expected_score)
            ("AAA", "t-valid", json.dumps({"risk_metrics": {"agreement_score_sa": 0.84, "agreement_score_basis": "debate"}}), "", "VALID", 0.84),
            ("BBB", "t-missing", None, "", "MISSING", None),
            ("CCC", "t-malformed", json.dumps({"risk_metrics": {"agreement_score_sa": "high"}}), "Agreement Score: 0.90", "INVALID", None),
            ("DDD", "t-bool", json.dumps({"risk_metrics": {"agreement_score_sa": True}}), "", "INVALID", None),
            ("EEE", "t-nan", '{"risk_metrics": {"agreement_score_sa": NaN}}', "", "INVALID", None),
            ("FFF", "t-oor", json.dumps({"risk_metrics": {"agreement_score_sa": 1.5}}), "", "INVALID", None),
        ]

        fake_svc = FakePersistence()
        with patch.object(web_server, "get_persistence_service", return_value=fake_svc), \
                patch("fetch_stocks.get_global_state_snapshot", return_value=snap):
            for sym, tid, payload_j, prefix, exp_status, exp_score in cases:
                reply = f"{prefix}\n### 🎯 Actionable Recommendations\n- [BUY] {sym} — Entry at $10.00."
                stats = {}
                cnt = web_server._log_chat_recommendations(
                    reply,
                    tid,
                    {sym},
                    raw_payload_json=payload_j,
                    precomputed_analytics=analytics_ctx,
                    live_state=snap,
                    snapshot_fingerprint="1234567890abcdef",
                    capture_stats=stats,
                )
                self.assertEqual(cnt, 1)
                self.assertEqual(stats["agreement_score_status"], exp_status)
                row = persisted_rows[-1]
                self.assertEqual(row["votes"]["agreement_score_status"], exp_status)
                if exp_status == "VALID":
                    self.assertAlmostEqual(row["votes"]["agreement_score_sa"], exp_score, places=4)
                else:
                    # Neither MISSING nor INVALID stores agreement_score_sa or raw invalid values or 0.0
                    self.assertNotIn("agreement_score_sa", row["votes"])
                # Market evidence snapshot remains intact and COMPLETE
                ev = validate_market_evidence_snapshot(row["votes"]["market_evidence"])
                self.assertEqual(ev["coverage_status"], "COMPLETE")

            # Also persist one Alert Sentinel row via _log_alert_event to confirm alert isolation stays intact
            self.assertTrue(web_server._log_alert_event({
                "ticker": "AAA",
                "rule_id": "mandate:e2e_test",
                "source": "analytics",
                "label": "TRIM trigger",
                "price": 10.0,
            }))

        # Stamp persisted rows onto 2026-11-02 (so 5 full closed sessions exist in deterministic fixture)
        for row in persisted_rows:
            row["timestamp"] = "2026-11-02T15:30:10+00:00"

        # Add legacy rows (no agreement_score_status) and inconsistent stored-status rows
        persisted_rows.extend([
            # Legacy valid score without agreement_score_status -> VALID
            {"session_id": "leg-valid", "ticker": "LEG1", "action_proposed": "BUY", "timestamp": "2026-11-02T15:30:10+00:00", "price": 10.0, "votes": {"agreement_score_sa": 0.72}},
            # Legacy scoreless row without agreement_score_status -> MISSING
            {"session_id": "leg-miss", "ticker": "LEG2", "action_proposed": "BUY", "timestamp": "2026-11-02T15:30:10+00:00", "price": 10.0, "votes": {}},
            # Inconsistent: stored VALID status with NO valid score -> rejected as INVALID
            {"session_id": "inc-valid", "ticker": "INC1", "action_proposed": "BUY", "timestamp": "2026-11-02T15:30:10+00:00", "price": 10.0, "votes": {"agreement_score_status": "VALID"}},
            # Inconsistent: stored MISSING status WITH a score -> rejected as INVALID
            {"session_id": "inc-miss", "ticker": "INC2", "action_proposed": "BUY", "timestamp": "2026-11-02T15:30:10+00:00", "price": 10.0, "votes": {"agreement_score_status": "MISSING", "agreement_score_sa": 0.80}},
        ])

        idx = pd.bdate_range("2026-11-02", periods=6, tz="America/New_York")
        up_df = pd.DataFrame({"Close": [10.0, 10.2, 10.4, 10.6, 10.8, 11.0]}, index=idx)
        spy_df = pd.DataFrame({"Close": [580.0] * 6}, index=idx)

        bt = backtest_decision_log(
            fake_svc.get_decision_log(),
            history_provider=lambda s: spy_df if s == "SPY" else up_df,
            max_entries=25,
        )
        by_tk = {e["ticker"]: e for e in bt["entries"]}

        # All 10 Council recommendations (6 ingested + 2 legacy + 2 inconsistent) are scored; alert is isolated!
        self.assertEqual(bt["total_logged"], 10)
        self.assertEqual(bt["evaluated_count"], 10)
        self.assertEqual(bt["reconciliation"]["alert_rows_isolated"], 1)

        # Verify exact classification & zero coercion to 0.0
        self.assertEqual((by_tk["AAA"]["agreement_score_status"], by_tk["AAA"]["agreement_score_sa"]), ("VALID", 0.84))
        self.assertEqual((by_tk["BBB"]["agreement_score_status"], by_tk["BBB"]["agreement_score_sa"]), ("MISSING", None))
        for bad_sym in ("CCC", "DDD", "EEE", "FFF", "INC1", "INC2"):
            self.assertEqual(by_tk[bad_sym]["agreement_score_status"], "INVALID")
            self.assertIsNone(by_tk[bad_sym]["agreement_score_sa"])
        self.assertEqual((by_tk["LEG1"]["agreement_score_status"], by_tk["LEG1"]["agreement_score_sa"]), ("VALID", 0.72))
        self.assertEqual((by_tk["LEG2"]["agreement_score_status"], by_tk["LEG2"]["agreement_score_sa"]), ("MISSING", None))

        # Exact logged and evaluated S_A reconciliation counts: 2 VALID, 2 MISSING, 6 INVALID
        rec = bt["reconciliation"]
        self.assertTrue(rec["reconciled"])
        self.assertEqual(rec["logged_with_valid_sa"], 2)
        self.assertEqual(rec["logged_missing_sa"], 2)
        self.assertEqual(rec["logged_invalid_sa"], 6)
        self.assertEqual(rec["evaluated_with_valid_sa"], 2)
        self.assertEqual(rec["evaluated_missing_sa"], 2)
        self.assertEqual(rec["evaluated_invalid_sa"], 6)

        # Only the 2 VALID scores enter consensus-strength stratification
        strat = bt["agreement_score_outcome_stratification"]
        self.assertEqual(strat["stratified_count"], 2)
        self.assertEqual(strat["excluded_missing_sa_count"], 2)
        self.assertEqual(strat["excluded_invalid_sa_count"], 6)
        self.assertEqual(strat["buckets"][">=0.80"]["count"], 1)
        self.assertEqual(strat["buckets"]["0.60-0.79"]["count"], 1)
        self.assertEqual(strat["buckets"]["<0.60"]["count"], 0)

        # Alert Sentinel row remains scored only in backtest_alert_log
        alert_bt = backtest_alert_log(
            fake_svc.get_decision_log(),
            history_provider=lambda s: spy_df if s == "SPY" else up_df,
        )
        self.assertEqual(alert_bt["total_logged"], 1)
        self.assertEqual(alert_bt["evaluated_count"], 1)

    def test_payload_sa_classification_is_order_independent_and_fails_closed_on_conflicts(self):
        from decision_backtester import extract_agreement_score_with_status

        rescue_text = "Council consensus — Agreement Score: 0.85"

        # 1. Valid agreement_score_sa + malformed agreement_score (both key orders) -> INVALID, never rescued by text
        for items in (
            [("agreement_score_sa", 0.82), ("agreement_score", "high")],
            [("agreement_score", "high"), ("agreement_score_sa", 0.82)],
        ):
            payload = json.dumps(dict(items))
            self.assertEqual(extract_agreement_score_with_status(payload, ""), (None, "INVALID"))
            self.assertEqual(extract_agreement_score_with_status(payload, rescue_text), (None, "INVALID"))

        # 2. Valid nested field + invalid top-level alias (both key orders) -> INVALID
        for items in (
            [("risk_metrics", {"agreement_score_sa": 0.82}), ("s_a", 1.5)],
            [("s_a", 1.5), ("risk_metrics", {"agreement_score_sa": 0.82})],
            [("risk_metrics", {"agreement_score_sa": 0.82}), ("agreement_score", True)],
            [("agreement_score", True), ("risk_metrics", {"agreement_score_sa": 0.82})],
        ):
            payload = json.dumps(dict(items))
            self.assertEqual(extract_agreement_score_with_status(payload, ""), (None, "INVALID"))
            self.assertEqual(extract_agreement_score_with_status(payload, rescue_text), (None, "INVALID"))

        # 3. Invalid nested field + valid top-level alias (both key orders) -> INVALID
        for items in (
            [("agreement_score_sa", 0.82), ("risk_metrics", {"s_a": -0.1})],
            [("risk_metrics", {"s_a": -0.1}), ("agreement_score_sa", 0.82)],
            [("agreement_score", 0.75), ("risk_metrics", {"agreement_score_sa": False})],
            [("risk_metrics", {"agreement_score_sa": False}), ("agreement_score", 0.75)],
        ):
            payload = json.dumps(dict(items))
            self.assertEqual(extract_agreement_score_with_status(payload, ""), (None, "INVALID"))
            self.assertEqual(extract_agreement_score_with_status(payload, rescue_text), (None, "INVALID"))

        # Non-finite nested value alongside valid top-level alias -> INVALID (both orders)
        for raw_json in (
            '{"agreement_score_sa": 0.82, "risk_metrics": {"s_a": NaN}}',
            '{"risk_metrics": {"s_a": NaN}, "agreement_score_sa": 0.82}',
        ):
            self.assertEqual(extract_agreement_score_with_status(raw_json, rescue_text), (None, "INVALID"))

        # 4. Two conflicting valid aliases (top-level and nested, both key orders) -> INVALID
        for items in (
            [("agreement_score_sa", 0.82), ("s_a", 0.65)],
            [("s_a", 0.65), ("agreement_score_sa", 0.82)],
            [("agreement_score_sa", 0.82), ("risk_metrics", {"agreement_score": 0.70})],
            [("risk_metrics", {"agreement_score": 0.70}), ("agreement_score_sa", 0.82)],
        ):
            payload = json.dumps(dict(items))
            self.assertEqual(extract_agreement_score_with_status(payload, ""), (None, "INVALID"))
            self.assertEqual(extract_agreement_score_with_status(payload, rescue_text), (None, "INVALID"))

        # 5. Duplicate valid aliases with identical value (plus absent None/blank aliases, both orders) -> VALID
        for items in (
            [("agreement_score_sa", 0.82), ("risk_metrics", {"s_a": "0.8200"}), ("agreement_score", None)],
            [("agreement_score", "  "), ("risk_metrics", {"s_a": "0.8200"}), ("agreement_score_sa", 0.82)],
        ):
            payload = json.dumps(dict(items))
            self.assertEqual(extract_agreement_score_with_status(payload, ""), (0.82, "VALID"))
            self.assertEqual(extract_agreement_score_with_status(payload, rescue_text), (0.82, "VALID"))

        # 6. Single-field valid, missing, and invalid cases remain unchanged
        self.assertEqual(extract_agreement_score_with_status(json.dumps({"agreement_score_sa": 0.64}), ""), (0.64, "VALID"))
        self.assertEqual(extract_agreement_score_with_status(json.dumps({"risk_metrics": {"other": 1}}), ""), (None, "MISSING"))
        self.assertEqual(extract_agreement_score_with_status(json.dumps({"agreement_score_sa": None}), ""), (None, "MISSING"))
        self.assertEqual(extract_agreement_score_with_status(json.dumps({"agreement_score_sa": 1.4}), rescue_text), (None, "INVALID"))

        # 7. Depth bound (> 6) preserved: nested S_A beyond depth 6 is ignored
        deep = {"a": {"b": {"c": {"d": {"e": {"f": {"g": {"agreement_score_sa": 0.88}}}}}}}}
        self.assertEqual(extract_agreement_score_with_status(json.dumps(deep), ""), (None, "MISSING"))

    def test_dependence_aware_independence_clustering_and_ci_across_tickers_and_orderings(self):
        """Overlapping 5-session windows across different tickers or shared dates must collapse into
        disjoint market-window clusters, produce order-independent stats, refuse to manufacture CIs
        from <2 non-overlapping clusters, and avoid naive full-row-count Wilson overprecision."""
        from decision_backtester import _effective_independent_stats

        # 30 business days of deterministic bars (2026-10-01 .. 2026-11-11)
        idx = pd.bdate_range("2026-10-01", periods=30, tz="America/New_York")
        win_df = pd.DataFrame({"Close": [10.0 + i * 0.25 for i in range(30)]}, index=idx)
        lose_df = pd.DataFrame({"Close": [20.0 - i * 0.25 for i in range(30)]}, index=idx)
        flat_spy = pd.DataFrame({"Close": [100.0] * 30}, index=idx)

        def _provider_map(winners=(), losers=()):
            m = {"SPY": flat_spy}
            for s in winners:
                m[s] = win_df
            for s in losers:
                m[s] = lose_df
            return m.get

        # 1. Multiple tickers on the SAME decision date & identical forward window -> 1 cluster, CI unavailable!
        same_day_syms = [f"TK{i}" for i in range(10)]
        same_day_log = [
            {"session_id": f"sd-{i}", "ticker": sym, "action": "BUY", "date": "2026-10-01"}
            for i, sym in enumerate(same_day_syms)
        ]
        res_same_day = backtest_decision_log(same_day_log, history_provider=_provider_map(winners=same_day_syms))
        st_sd = res_same_day["statistical_summary"]
        self.assertEqual(res_same_day["hit_rate_pct"], 100.0)
        self.assertEqual(st_sd["evaluated_count"], 10)
        self.assertEqual(st_sd["distinct_decision_dates"], 1)
        self.assertEqual(st_sd["overlapping_window_clusters"], 1)
        self.assertEqual(st_sd["max_non_overlapping_windows"], 1)
        self.assertEqual(st_sd["overlapping_same_ticker_count"], 0)
        self.assertEqual(st_sd["overlapping_cross_ticker_count"], 9)
        self.assertEqual(st_sd["effective_independent_count"], 1)
        self.assertEqual(st_sd["ci_method"], "unavailable")
        self.assertIsNone(st_sd["hit_rate_ci95_pct"])
        self.assertIsNone(st_sd["hit_rate_ci95_spans_50"])
        self.assertEqual(st_sd["hit_rate_ci95_unavailable_reason"], "fewer_than_2_non_overlapping_market_window_clusters")
        self.assertTrue(st_sd["small_sample_warning"])
        # Action & regime subgroups must also NOT manufacture a naive full-row Wilson CI from 1 cluster.
        self.assertIsNone(res_same_day["by_action"]["BUY"]["hit_rate_ci95_pct"])
        self.assertEqual(res_same_day["by_action"]["BUY"]["overlapping_window_clusters"], 1)

        # 2. Different tickers with overlapping 5-session windows (Oct 1..8 and Oct 5..12) -> 1 cluster!
        cross_overlap_log = [
            {"session_id": "co-1", "ticker": "AAA", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "co-2", "ticker": "BBB", "action": "BUY", "date": "2026-10-05"},
        ]
        res_co = backtest_decision_log(cross_overlap_log, history_provider=_provider_map(winners=("AAA", "BBB")))
        st_co = res_co["statistical_summary"]
        self.assertEqual(st_co["evaluated_count"], 2)
        self.assertEqual(st_co["distinct_decision_dates"], 2)
        self.assertEqual(st_co["overlapping_window_clusters"], 1)
        self.assertEqual(st_co["overlapping_cross_ticker_count"], 1)
        self.assertEqual(st_co["effective_independent_count"], 1)
        self.assertIsNone(st_co["hit_rate_ci95_pct"])
        self.assertTrue(st_co["small_sample_warning"])

        # 3. Strictly non-overlapping 5-session windows across tickers (Oct 1..8, Oct 9..16, Oct 19..26) -> 3 clusters!
        disjoint_log = [
            {"session_id": "nj-1", "ticker": "AAA", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "nj-2", "ticker": "BBB", "action": "BUY", "date": "2026-10-09"},
            {"session_id": "nj-3", "ticker": "CCC", "action": "BUY", "date": "2026-10-19"},
        ]
        res_nj = backtest_decision_log(disjoint_log, history_provider=_provider_map(winners=("AAA", "BBB"), losers=("CCC",)))
        st_nj = res_nj["statistical_summary"]
        self.assertEqual(st_nj["evaluated_count"], 3)
        self.assertEqual(st_nj["distinct_decision_dates"], 3)
        self.assertEqual(st_nj["overlapping_window_clusters"], 3)
        self.assertEqual(st_nj["max_non_overlapping_windows"], 3)
        self.assertEqual(st_nj["overlapping_window_count"], 0)
        self.assertEqual(st_nj["overlapping_same_ticker_count"], 0)
        self.assertEqual(st_nj["overlapping_cross_ticker_count"], 0)
        self.assertEqual(st_nj["effective_independent_count"], 3)
        self.assertEqual(st_nj["ci_method"], "cluster_weighted_hoeffding_95")
        self.assertEqual(st_nj["ci_assumption"], "conditional_on_independence_between_disjoint_clusters")
        self.assertIn("autocorrelation", st_nj["ci_limitation"])
        self.assertIsNotNone(st_nj["hit_rate_ci95_pct"])
        self.assertIsNone(st_nj["hit_rate_ci95_unavailable_reason"])
        self.assertTrue(st_nj["hit_rate_ci95_spans_50"])
        self.assertTrue(st_nj["small_sample_warning"])

        # 4. Mixed unequal cluster population (4 on Oct 1 + 2 overlapping Oct 9/12 + 1 disjoint Oct 22)
        #    cluster sizes [4, 2, 1] -> Kish Neff = 7^2 / (16 + 4 + 1) = 49 / 21 = 2.33
        mixed_log = [
            {"session_id": "m1", "ticker": "AAA", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "m2", "ticker": "BBB", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "m3", "ticker": "CCC", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "m4", "ticker": "DDD", "action": "BUY", "date": "2026-10-01"},
            {"session_id": "m5", "ticker": "AAA", "action": "BUY", "date": "2026-10-09"},
            {"session_id": "m6", "ticker": "EEE", "action": "BUY", "date": "2026-10-12"},
            {"session_id": "m7", "ticker": "FFF", "action": "BUY", "date": "2026-10-22"},
        ]
        mixed_prov = _provider_map(winners=("AAA", "BBB", "CCC", "DDD", "EEE"), losers=("FFF",))
        res_mixed = backtest_decision_log(mixed_log, history_provider=mixed_prov)
        res_mixed_rev = backtest_decision_log(list(reversed(mixed_log)), history_provider=mixed_prov)
        st_m = res_mixed["statistical_summary"]
        self.assertEqual(st_m["evaluated_count"], 7)
        self.assertEqual(st_m["distinct_decision_dates"], 4)
        self.assertEqual(st_m["overlapping_window_clusters"], 3)
        self.assertAlmostEqual(st_m["effective_independent_count"], 2.33, places=2)
        # Reversed input ordering produces bit-for-bit identical statistical_summary (also tested directly on _effective_independent_stats)
        self.assertEqual(st_m, res_mixed_rev["statistical_summary"])
        self.assertEqual(
            _effective_independent_stats(res_mixed["entries"]),
            _effective_independent_stats(list(reversed(res_mixed["entries"]))),
        )

        # 5. Small samples (empty and single observation) cannot justify a dependence-aware CI
        st_empty = _effective_independent_stats([])
        self.assertIsNone(st_empty["hit_rate_ci95_pct"])
        self.assertEqual(st_empty["hit_rate_ci95_unavailable_reason"], "no_evaluated_observations")
        self.assertTrue(st_empty["small_sample_warning"])
        st_one = _effective_independent_stats(res_nj["entries"][:1])
        self.assertEqual(st_one["overlapping_window_clusters"], 1)
        self.assertIsNone(st_one["hit_rate_ci95_pct"])
        self.assertTrue(st_one["small_sample_warning"])

        # 6. Overstated-precision demonstration: 20 correlated tickers across ONLY 2 disjoint weeks (18/20 = 90% hit).
        #    Naive full-row-count Wilson (n=20, z=1.96) gives [69.9%, 97.2%] (falsely excludes 50%!).
        #    Cluster-adjusted CI recognises G=2, Neff=2 (df=1) and honestly spans 50% with wide uncertainty.
        w1_syms = [f"W1T{i}" for i in range(10)]
        w2_syms = [f"W2T{i}" for i in range(10)]
        two_week_log = [
            {"session_id": f"w1-{i}", "ticker": sym, "action": "BUY", "date": "2026-10-01"}
            for i, sym in enumerate(w1_syms)
        ] + [
            {"session_id": f"w2-{i}", "ticker": sym, "action": "BUY", "date": "2026-10-12"}
            for i, sym in enumerate(w2_syms)
        ]
        # 9 winners + 1 loser in Week 1, 9 winners + 1 loser in Week 2 -> 18/20 = 90.0%
        winners_18 = w1_syms[:9] + w2_syms[:9]
        losers_2 = [w1_syms[9], w2_syms[9]]
        res_2w = backtest_decision_log(
            two_week_log,
            history_provider=_provider_map(winners=winners_18, losers=losers_2),
            max_entries=25,
        )
        st_2w = res_2w["statistical_summary"]
        self.assertEqual(res_2w["hit_rate_pct"], 90.0)
        self.assertEqual(st_2w["evaluated_count"], 20)
        self.assertEqual(st_2w["overlapping_window_clusters"], 2)
        self.assertEqual(st_2w["effective_independent_count"], 2)
        self.assertIsNotNone(st_2w["hit_rate_ci95_pct"])
        # Confirm naive full-row Wilson would have overstated precision (>50% lower bound), whereas cluster CI spans 50%
        z = 1.959963984540054
        p_hat = 18.0 / 20.0
        naive_denom = 1.0 + (z * z) / 20.0
        naive_lo = ((p_hat + (z * z) / 40.0 - z * ((p_hat * (1.0 - p_hat) + (z * z) / 80.0) / 20.0) ** 0.5) / naive_denom) * 100.0
        self.assertGreater(naive_lo, 65.0)
        self.assertLess(st_2w["hit_rate_ci95_pct"][0], 50.0)
        self.assertGreater(st_2w["hit_rate_ci95_pct"][1], 90.0)
        self.assertTrue(st_2w["hit_rate_ci95_spans_50"])
        self.assertTrue(st_2w["small_sample_warning"])

    def test_cluster_weighted_hoeffding_ci_formula_concentration_boundaries_and_subgroups(self):
        """Verify hand-calculated cluster-weighted Hoeffding 95% intervals, concentration widening,
        0%/100% boundary clipping, order invariance, unavailable reasons, subgroup consistency,
        and complete removal of the prior Kish/Student-t Wilson construction."""
        import math
        import decision_backtester as db

        # 1. Confirm previous unsupported Student-t/Wilson construction is completely removed
        self.assertFalse(hasattr(db, "_cluster_wilson_ci95_pct"))
        self.assertFalse(hasattr(db, "_t_crit_975"))
        self.assertFalse(hasattr(db, "_WILSON_Z_95"))
        self.assertIn("hoeffding", db._EVALUATION_METHODOLOGY["uncertainty_methodology"])
        self.assertIn("autocorrelation", db._EVALUATION_METHODOLOGY["uncertainty_limitation"])

        # 2. Hand-calculated equal-cluster Hoeffding examples (alpha = 0.05)
        #    10 equal clusters of size 2 (n=20, sum w_g^2 = 0.10), p_hat = 0.80:
        #    eps = sqrt((ln(40) / 2) * 0.10) = 0.4294694... -> [37.1%, 100.0%]
        eps_10 = math.sqrt((math.log(40.0) / 2.0) * 0.10)
        eq_10_clusters = [(2, 1.0)] * 8 + [(2, 0.0)] * 2
        self.assertEqual(
            db._cluster_weighted_hoeffding_ci95_pct(eq_10_clusters),
            [round((0.80 - eps_10) * 100.0, 1), 100.0],
        )
        self.assertEqual(db._cluster_weighted_hoeffding_ci95_pct(eq_10_clusters), [37.1, 100.0])

        #    25 equal clusters of size 1 (n=25, sum w_g^2 = 0.04), p_hat = 0.80:
        #    eps = sqrt((ln(40) / 2) * 0.04) = 0.2716203... -> [52.8%, 100.0%]
        eq_25_clusters = [(1, 1.0)] * 20 + [(1, 0.0)] * 5
        self.assertEqual(db._cluster_weighted_hoeffding_ci95_pct(eq_25_clusters), [52.8, 100.0])

        # 3. 0% and 100% boundary hit rates (10 equal clusters, sum w_g^2 = 0.10, eps = 0.4294694...)
        self.assertEqual(db._cluster_weighted_hoeffding_ci95_pct([(1, 0.0)] * 10), [0.0, 42.9])
        self.assertEqual(db._cluster_weighted_hoeffding_ci95_pct([(1, 1.0)] * 10), [57.1, 100.0])

        # 4. Unequal clusters & concentration widening (same n=40, same G=20, same p_hat=0.50):
        #    Equal: m = [2]*20 -> sum w_g^2 = 0.05 -> eps = 0.30368 -> [19.6%, 80.4%] (width 60.8pp)
        #    Concentrated: m = [6, 6] + [2]*10 + [1]*8 -> sum w_g^2 = 120/1600 = 0.075 -> eps = 0.37193 -> [12.8%, 87.2%] (width 74.4pp)
        equal_40 = [(2, 0.5)] * 20
        conc_40 = [(6, 0.5), (6, 0.5)] + [(2, 0.5)] * 10 + [(1, 0.5)] * 8
        ci_eq = db._cluster_weighted_hoeffding_ci95_pct(equal_40)
        ci_conc = db._cluster_weighted_hoeffding_ci95_pct(conc_40)
        self.assertEqual(ci_eq, [19.6, 80.4])
        self.assertEqual(ci_conc, [12.8, 87.2])
        self.assertGreater(ci_conc[1] - ci_conc[0], ci_eq[1] - ci_eq[0])
        self.assertLess(ci_conc[0], ci_eq[0])
        self.assertGreater(ci_conc[1], ci_eq[1])

        # 5. Unavailable / invalid inputs fail closed to None
        self.assertIsNone(db._cluster_weighted_hoeffding_ci95_pct([]))
        self.assertIsNone(db._cluster_weighted_hoeffding_ci95_pct([(10, 0.8)]))
        self.assertIsNone(db._cluster_weighted_hoeffding_ci95_pct([(0, 0.5), (5, 0.5)]))
        self.assertIsNone(db._cluster_weighted_hoeffding_ci95_pct([(5, 1.2), (5, 0.5)]))
        self.assertIsNone(db._cluster_weighted_hoeffding_ci95_pct([(5, 0.5), (5, 0.5)], alpha=0.0))

        # 6. End-to-end _effective_independent_stats with 20 disjoint clusters (equal vs concentrated) & reversed order
        def _make_entries(sizes_and_hits):
            # Disjoint 5-day windows spaced cleanly by calendar weeks
            entries = []
            start_day = pd.Timestamp("2025-01-06")
            for c_idx, (m_g, hits_g) in enumerate(sizes_and_hits):
                s = (start_day + pd.Timedelta(days=14 * c_idx)).strftime("%Y-%m-%d")
                e = (start_day + pd.Timedelta(days=14 * c_idx + 6)).strftime("%Y-%m-%d")
                for k in range(m_g):
                    entries.append({
                        "ticker": f"T{c_idx}_{k}",
                        "date": s,
                        "benchmark_start_date": s,
                        "benchmark_end_date": e,
                        "hit": k < hits_g,
                    })
            return entries

        eq_entries = _make_entries([(2, 1)] * 20)
        conc_entries = _make_entries([(6, 3), (6, 3)] + [(2, 1)] * 10 + [(1, 1)] * 4 + [(1, 0)] * 4)
        st_eq = db._effective_independent_stats(eq_entries)
        st_conc = db._effective_independent_stats(conc_entries)
        st_conc_rev = db._effective_independent_stats(list(reversed(conc_entries)))
        self.assertEqual(st_eq["ci_method"], "cluster_weighted_hoeffding_95")
        self.assertEqual(st_eq["hit_rate_ci95_pct"], [19.6, 80.4])
        self.assertEqual(st_conc["hit_rate_ci95_pct"], [12.8, 87.2])
        self.assertEqual(st_conc["effective_independent_count"], round(1600.0 / 120.0, 2))
        self.assertEqual(st_conc, st_conc_rev)

        # 7. Subgroup consistency (by_action, by_regime, agreement_score_outcome_stratification.buckets)
        #    10 disjoint weekly windows across 80 business days: BUY appears in all 10 clusters (8/10 hit -> [37.1, 100.0]),
        #    TRIM appears only in cluster 0 (1 cluster -> CI unavailable).
        idx_long = pd.bdate_range("2025-01-02", periods=90, tz="America/New_York")
        up_long = pd.DataFrame({"Close": [10.0 + i * 0.2 for i in range(90)]}, index=idx_long)
        dn_long = pd.DataFrame({"Close": [50.0 - i * 0.2 for i in range(90)]}, index=idx_long)
        spy_long = pd.DataFrame({"Close": [100.0] * 90}, index=idx_long)
        sub_log = []
        for w in range(10):
            d_str = idx_long[w * 8].strftime("%Y-%m-%d")
            sym = f"WIN{w}" if w < 8 else f"LOS{w}"
            sub_log.append({
                "session_id": f"sg-{w}",
                "ticker": sym,
                "action": "BUY",
                "date": d_str,
                "votes": {"agreement_score_sa": 0.85, "regime": "BULL_QUIET"},
            })
        sub_log.append({
            "session_id": "sg-trim-only-1-cluster",
            "ticker": "LOS8",
            "action": "TRIM",
            "date": idx_long[0].strftime("%Y-%m-%d"),
            "votes": {"agreement_score_sa": 0.65, "regime": "BEAR_QUIET"},
        })

        def _long_prov(sym):
            if sym == "SPY":
                return spy_long
            return up_long if sym.startswith("WIN") else dn_long

        bt_sg = backtest_decision_log(sub_log, history_provider=_long_prov, max_entries=25)
        buy_sub = bt_sg["by_action"]["BUY"]
        self.assertEqual(buy_sub["count"], 10)
        self.assertEqual(buy_sub["hit_rate_pct"], 80.0)
        self.assertEqual(buy_sub["ci_method"], "cluster_weighted_hoeffding_95")
        self.assertEqual(buy_sub["hit_rate_ci95_pct"], [37.1, 100.0])

        trim_sub = bt_sg["by_action"]["TRIM"]
        self.assertEqual(trim_sub["count"], 1)
        self.assertEqual(trim_sub["ci_method"], "unavailable")
        self.assertIsNone(trim_sub["hit_rate_ci95_pct"])
        self.assertEqual(trim_sub["hit_rate_ci95_unavailable_reason"], "fewer_than_2_non_overlapping_market_window_clusters")

        self.assertEqual(bt_sg["by_regime"]["BULL_QUIET"]["hit_rate_ci95_pct"], [37.1, 100.0])
        self.assertIsNone(bt_sg["by_regime"]["BEAR_QUIET"]["hit_rate_ci95_pct"])
        self.assertEqual(bt_sg["agreement_score_outcome_stratification"]["buckets"][">=0.80"]["hit_rate_ci95_pct"], [37.1, 100.0])
        self.assertIsNone(bt_sg["agreement_score_outcome_stratification"]["buckets"]["0.60-0.79"]["hit_rate_ci95_pct"])


if __name__ == "__main__":
    unittest.main()
