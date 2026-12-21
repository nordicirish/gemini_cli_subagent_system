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

        # Logged on a Saturday at Friday's price: SPY also starts from Friday's close.
        weekend = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6], end="2026-11-30")  # Fri 20 Nov to Mon 30 Nov
        res = backtest_decision_log(
            _scored([{"date": "2026-11-21", "ticker": "UMAC", "action": "HOLD", "price": 10.0}]),
            history_provider=_provider(weekend, [100.0] + [110.0] * 6),
        )
        self.assertAlmostEqual(res["entries"][0]["spy_ret_5d_pct"], 10.0, places=2)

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

    def test_amendment_a4_backtest_skips_rows_without_an_agreement_score(self):
        hist = _bars([10.0, 10.5, 11.0, 10.8, 11.5, 12.0], end="2026-11-09")
        log = [
            {"date": "2026-11-02", "ticker": "UMAC", "action": "BUY", "price": 9.0, "votes": {}},
            {"date": "2026-11-02", "ticker": "UMAC", "action": "BUY", "price": 10.0, "votes": {"agreement_score_sa": 0.8}},
        ]
        res = backtest_decision_log(log, history_provider=lambda s: hist)
        self.assertEqual([e["entry_price"] for e in res["entries"]], [10.0])

    def test_amendment_a4_logs_one_scored_row_per_ticker(self):
        reply = "### 🎯 Actionable Recommendations\n- [TRIM] UMAC — sell 25% at $9.90\n- [SELL] UMAC — exit\n- [HOLD] AKAM — hold"
        logged = []
        fake_service = type("S", (), {"append_decision_log": lambda self, row: logged.append(row)})()
        with patch.object(web_server, "get_persistence_service", return_value=fake_service), \
                patch.object(web_server, "_live_spot_prices", return_value={"UMAC": 9.6}):
            web_server._log_chat_recommendations(
                reply, "turn-x", None, raw_payload_json=json.dumps({"risk_metrics": {"agreement_score_sa": 0.71, "agreement_score_basis": "estimate"}}))
            self.assertEqual(web_server._log_chat_recommendations(reply, "turn-y", None), 0)
        self.assertEqual([(r["session_id"], r["ticker"], r["action_proposed"]) for r in logged], [("turn-x", "UMAC", "TRIM"), ("turn-x", "AKAM", "HOLD")])
        self.assertEqual([r["votes"]["agreement_score_sa"] for r in logged], [0.71, 0.71])
        self.assertEqual([r["votes"]["agreement_score_basis"] for r in logged], ["estimate", "estimate"])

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
        with patch.object(web_server, "get_persistence_service", return_value=FakeSvc()),                 patch.object(web_server, "_live_spot_prices", return_value={"UMAC": 8.82}):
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


if __name__ == "__main__":
    unittest.main()
