"""Unit & Integration Tests for AlertMonitor, Auto-Arming, and Free-Tier Sentinel Fallback."""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import alert_monitor  # noqa: E402
import alert_sentinel  # noqa: E402
import web_server  # noqa: E402
from alert_monitor import AlertMonitor, extract_hold_tickers_from_chat, extract_triggers_from_chat  # noqa: E402
from alert_sentinel import AlertSentinel, build_public_technicals_payload  # noqa: E402


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


def _valid_tick(ticker: str, price: float, *, vwap: float = 10.0, rvol: float = 1.6, rsi: float = 55.0, hod: float = 12.0, fib_next: float = 11.5) -> dict:
    return {
        "ticker": ticker,
        "price": price,
        "price_validity": "VALID",
        "freshness": "CURRENT",
        "vwap": vwap,
        "rvol": rvol,
        "rsi": rsi,
        "session_change_pct": 1.2,
        "trend": "UP",
        "fib_forecast": {
            "mode": "EXTENSION",
            "pA": 9.5,
            "pB": hod,
            "next_resistance": fib_next,
            "daily_peak_target": hod,
            "daily_peak_status": "EXPANDING",
        },
    }


class TestAlertMonitor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.tmp.name, "triggers.json")
        self.monitor = AlertMonitor(state_path=self.state_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_threshold_crossing_dynamic_ref_confirm_and_fail_closed_gating(self):
        cross_rule = self.monitor.add_rule(
            {
                "ticker": "UMAC",
                "metric": "price",
                "op": "crosses_above",
                "target_ref": "fib_next",
                "confirm": {"rvol_gte": 1.5, "above_vwap": True},
                "label": "0.50 Reclaim",
                "severity": "warning",
                "one_shot": True,
            },
            source="council",
        )
        # 1. Stale/invalid tick must NOT seed or trigger
        stale = _valid_tick("UMAC", 12.00, vwap=10.5, fib_next=11.00)
        stale["price_validity"] = "INVALID"
        self.assertEqual(self.monitor.evaluate_snapshot([stale], now_ts=100.0), [])

        # 2. First valid observation below target seeds last_value without firing
        self.assertEqual(
            self.monitor.evaluate_snapshot([_valid_tick("UMAC", 10.80, vwap=10.5, fib_next=11.00, rvol=1.8)], now_ts=110.0),
            [],
        )

        # 3. Crosses above 11.00, but rVol confirm fails (0.8 < 1.5) -> must not fire
        self.assertEqual(
            self.monitor.evaluate_snapshot([_valid_tick("UMAC", 11.20, vwap=10.5, fib_next=11.00, rvol=0.8)], now_ts=120.0),
            [],
        )

        # 4. Re-seed below 11.00, then cross above with rVol >= 1.5 and above VWAP -> fires and disarms
        self.assertEqual(
            self.monitor.evaluate_snapshot([_valid_tick("UMAC", 10.90, vwap=10.5, fib_next=11.00, rvol=1.6)], now_ts=130.0),
            [],
        )
        events = self.monitor.evaluate_snapshot(
            [_valid_tick("UMAC", 11.15, vwap=10.5, fib_next=11.00, rvol=1.7)],
            market_status="OPEN",
            now_ts=140.0,
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["rule_id"], cross_rule["rule_id"])
        self.assertEqual(events[0]["severity"], "warning")
        # One-shot rule must now be disabled
        dash = self.monitor.get_dashboard_payload()
        self.assertEqual(dash["active_rules_count"], 0)
        self.assertEqual(dash["unacknowledged_count"], 1)
        self.assertTrue(self.monitor.acknowledge_event(events[0]["event_id"]))
        self.assertEqual(self.monitor.get_dashboard_payload()["unacknowledged_count"], 0)

    def test_repeating_cooldown_and_replace_source_preserves_manual_rules(self):
        self.monitor.add_rule(
            {"ticker": "NVDA", "metric": "price", "op": ">=", "target": 120.0, "label": "Manual Hold", "one_shot": True},
            source="manual",
        )
        self.monitor.upsert_rules(
            [{"ticker": "GOOG", "metric": "price", "op": "<=", "target": 270.0, "label": "Old Sentinel", "one_shot": False, "cooldown_sec": 60}],
            source="sentinel",
            replace_source=True,
        )
        # First fire at t=1000
        ev1 = self.monitor.evaluate_snapshot([_valid_tick("GOOG", 269.0)], now_ts=1000.0)
        self.assertEqual(len(ev1), 1)
        # Suppressed within 60s cooldown at t=1030
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("GOOG", 268.0)], now_ts=1030.0), [])
        # Fires again once cooldown expires at t=1065
        ev2 = self.monitor.evaluate_snapshot([_valid_tick("GOOG", 268.0)], now_ts=1065.0)
        self.assertEqual(len(ev2), 1)

        # Replacing sentinel rules keeps manual rule intact and removes old sentinel rule
        self.monitor.upsert_rules(
            [{"ticker": "AMZN", "metric": "rsi", "op": ">=", "target": 70.0, "label": "AMZN RSI"}],
            source="sentinel",
            replace_source=True,
        )
        rules = self.monitor.get_dashboard_payload()["rules"]
        tickers_by_source = {(r["source"], r["ticker"]) for r in rules}
        self.assertEqual(tickers_by_source, {("manual", "NVDA"), ("sentinel", "AMZN")})

    def test_chat_extraction_supports_structured_json_and_prose_fallback(self):
        raw_payload = json.dumps({
            "EXECUTION_PAYLOAD": {
                "timestamp_utc": "2026-11-24T20:00:00Z",
                "alert_triggers": [
                    {"ticker": "UMAC", "metric": "price", "op": "crosses_above", "target": 9.07, "label": "0.50 Reclaim"},
                    {"ticker": "UNKNOWN", "metric": "price", "op": ">=", "target": 50.0},
                ],
            }
        })
        structured = extract_triggers_from_chat("Analysis text", raw_payload_json=raw_payload, known_tickers={"UMAC", "AMZN"})
        self.assertEqual(len(structured), 1)
        self.assertEqual(structured[0]["ticker"], "UMAC")

        # JSON alert_triggers must reject implausible price targets outside [0.5x, 2.0x] spot (e.g. GOOG $1887.23 vs $287.81)
        implausible_payload = json.dumps({
            "EXECUTION_PAYLOAD": {
                "alert_triggers": [
                    {"ticker": "GOOG", "metric": "price", "op": ">=", "target": 1887.23, "label": "Notional leak"},
                    {"ticker": "GOOG", "metric": "price", "op": ">=", "target": 295.0, "label": "Valid breakout"},
                ],
            }
        })
        guarded = extract_triggers_from_chat(
            "Analysis",
            raw_payload_json=implausible_payload,
            known_tickers={"GOOG"},
            spot_prices={"GOOG": 287.81},
        )
        self.assertEqual(len(guarded), 1)
        self.assertEqual(guarded[0]["target"], 295.0)

        prose = """
        ### Actionable Recommendations
        - Watch UMAC breakout above $9.48 on volume.
        - Hold AMZN unless stop below $250.50 hits; keep $1000 cash buffer.
        - Rule L-01 and P/L stop below $8.75 or SL below $8.75 should never arm bogus symbols.
        """
        inferred = extract_triggers_from_chat(prose, known_tickers={"UMAC", "AMZN"})
        self.assertEqual({(t["ticker"], t["op"], t["target"]) for t in inferred}, {("UMAC", ">=", 9.48), ("AMZN", "<=", 250.5)})

        inferred_no_whitelist = extract_triggers_from_chat(
            "Rule L-01 and P/L stop below $8.75 or SL below $8.75",
            known_tickers=None,
        )
        self.assertEqual(inferred_no_whitelist, [])

    def test_prose_extraction_reads_thousands_separators(self):
        """Regression: "$1,004.27" was read as $1 and armed a REGN stop at $1.00 (2026-12-02)."""
        prose = (
            "- WATCH REGN — Avoid entry at $998.86 (-0.53% below $1,004.20 VWAP).\n"
            "- REGN reclaim above $1,004.27 to re-enter.\n"
            "- HOLD BRK — stop below $12,345.67 on a close.\n"
        )
        triggers = extract_triggers_from_chat(prose, known_tickers={"REGN", "BRK"})
        targets = {(t["ticker"], t["op"], t["target"]) for t in triggers}
        self.assertIn(("REGN", "<=", 1004.2), targets)
        self.assertIn(("REGN", ">=", 1004.27), targets)
        self.assertIn(("BRK", "<=", 12345.67), targets)
        self.assertFalse(any(t["target"] < 10 for t in triggers), targets)

    def test_dedupes_unacknowledged_alerts_one_per_ticker_and_acknowledges_group(self):
        self.monitor.add_rule(
            {"ticker": "UMAC", "metric": "price", "op": ">=", "target": 9.0, "label": "UMAC Info", "severity": "info", "one_shot": True},
            source="manual",
        )
        self.monitor.add_rule(
            {"ticker": "UMAC", "metric": "price", "op": "<=", "target": 9.5, "label": "UMAC Critical Stop", "severity": "critical", "one_shot": True},
            source="sentinel",
        )
        self.monitor.add_rule(
            {"ticker": "UMAC", "metric": "rsi", "op": "<=", "target": 60.0, "label": "UMAC Warning RSI", "severity": "warning", "one_shot": True},
            source="council",
        )
        self.monitor.add_rule(
            {"ticker": "NVDA", "metric": "price", "op": ">=", "target": 120.0, "label": "NVDA Info", "severity": "info", "one_shot": True},
            source="manual",
        )

        # Fire all four rules; UMAC has 3 conflicting alerts while NVDA has 1.
        self.monitor.evaluate_snapshot(
            [_valid_tick("UMAC", 9.10, rsi=45.0), _valid_tick("NVDA", 121.0)],
            market_status="OPEN",
            now_ts=1000.0,
        )
        # Fire a newer same-severity warning for NVDA to verify newest wins on severity ties.
        self.monitor.add_rule(
            {"ticker": "NVDA", "metric": "price", "op": ">=", "target": 120.5, "label": "NVDA Warning Old", "severity": "warning", "one_shot": True},
            source="manual",
        )
        self.monitor.evaluate_snapshot([_valid_tick("NVDA", 122.0)], market_status="OPEN", now_ts=1010.0)
        self.monitor.add_rule(
            {"ticker": "NVDA", "metric": "price", "op": ">=", "target": 121.5, "label": "NVDA Warning New", "severity": "warning", "one_shot": True},
            source="manual",
        )
        self.monitor.evaluate_snapshot([_valid_tick("NVDA", 123.0)], market_status="OPEN", now_ts=1020.0)

        payload = self.monitor.get_dashboard_payload()
        unacked = payload["unacknowledged_events"]
        self.assertEqual(len(payload["events"]), 6)
        self.assertEqual(payload["unacknowledged_count"], 2)
        self.assertEqual(len(unacked), 2)

        by_ticker = {ev["ticker"]: ev for ev in unacked}
        self.assertEqual(set(by_ticker.keys()), {"UMAC", "NVDA"})
        self.assertEqual(by_ticker["UMAC"]["label"], "UMAC Critical Stop")
        self.assertEqual(by_ticker["UMAC"]["severity"], "critical")
        self.assertEqual(by_ticker["NVDA"]["label"], "NVDA Warning New")

        # Dismissing UMAC's visible alert clears ALL unacknowledged UMAC events (no stale resurface)
        self.assertTrue(self.monitor.acknowledge_event(by_ticker["UMAC"]["event_id"]))
        after_ack = self.monitor.get_dashboard_payload()
        self.assertEqual(after_ack["unacknowledged_count"], 1)
        self.assertEqual([ev["ticker"] for ev in after_ack["unacknowledged_events"]], ["NVDA"])

    def test_enh_16_e_recovered_non_long_gamma_skips_and_auto_clears_stale_event(self):
        # Emit an active ENH_16_E while UMAC is red / LONG_GAMMA
        red_pos = [{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 7.95,
            "vwap": 8.34,
            "session_change_pct": -10.27,
            "dealer_posture": "LONG_GAMMA",
            "tranches": {},
            "triggered_mandates": [{
                "rule_id": "ENH_16_E",
                "action": "LONG_GAMMA_SHIELD_INVALIDATED",
                "severity": "critical",
                "detail": "SEC Rule 201 SSR active / <= -10% drop; LONG_GAMMA shield overridden.",
            }],
        }]
        emitted = self.monitor.record_mandate_alerts(red_pos, market_status="OPEN", now_ts=1795620000.0)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(self.monitor.get_dashboard_payload()["unacknowledged_count"], 1)

        # Once UMAC recovers green above VWAP under SHORT_GAMMA, ENH_16_E is auto-cleared & suppressed
        recovered_pos = [{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 8.98,
            "vwap": 8.34,
            "session_change_pct": 1.30,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": red_pos[0]["triggered_mandates"],
        }]
        self.assertEqual(
            self.monitor.record_mandate_alerts(recovered_pos, market_status="OPEN", cooldown_sec=900, now_ts=1795622000.0),
            [],
        )
        self.assertEqual(self.monitor.get_dashboard_payload()["unacknowledged_count"], 0)

        # Still fires if dealer_posture is LONG_GAMMA or session_change_pct is negative
        fresh_monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers_lg.json"))
        lg_green = [dict(recovered_pos[0], dealer_posture="LONG_GAMMA")]
        self.assertEqual(len(fresh_monitor.record_mandate_alerts(lg_green, market_status="OPEN", now_ts=1795622000.0)), 1)
        sg_red_monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers_sg_red.json"))
        sg_red = [dict(recovered_pos[0], session_change_pct=-2.0)]
        self.assertEqual(len(sg_red_monitor.record_mandate_alerts(sg_red, market_status="OPEN", now_ts=1795622000.0)), 1)

    def test_manual_ack_suppresses_session_mandates_and_rearms_when_cleared(self):
        t0 = 1795620000.0  # 2026-11-25 NY session
        enh_pos = [{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 8.40,
            "vwap": 8.50,
            "session_change_pct": -5.0,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": [
                {"rule_id": "ENH_16_E", "action": "LONG_GAMMA_SHIELD_INVALIDATED", "severity": "critical", "detail": "SSR active"},
                {"rule_id": "MANDATE_52", "action": "MANDATORY_25PCT_SWEEP_TRIM", "trim_pct": 25, "severity": "critical", "detail": "Sub-VWAP"},
            ],
        }]
        ev1 = self.monitor.record_mandate_alerts(enh_pos, market_status="OPEN", cooldown_sec=900, now_ts=t0)
        self.assertEqual(len(ev1), 2)
        self.assertTrue(self.monitor.acknowledge_event(ev1[0]["event_id"], now_ts=t0 + 5))

        # Past 900s cooldown, both dismissed mandates stay suppressed (even after reload from disk)
        reloaded = AlertMonitor(state_path=self.state_path)
        self.assertEqual(
            reloaded.record_mandate_alerts(enh_pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 1200),
            [],
        )

        # Non-sticky MANDATE_52 clears on next tick -> re-arms; ENH_16_E stays session-sticky
        cleared_pos = [dict(enh_pos[0], triggered_mandates=[enh_pos[0]["triggered_mandates"][0]])]
        self.assertEqual(
            reloaded.record_mandate_alerts(cleared_pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 1300),
            [],
        )
        ev_rearmed = reloaded.record_mandate_alerts(enh_pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 1400)
        self.assertEqual([e["op"] for e in ev_rearmed], ["MANDATE_52"])

        # Next NY session day resets session suppression so ENH_16_E can fire again
        next_day_ts = t0 + 86400.0
        ev_next_day = reloaded.record_mandate_alerts(enh_pos, market_status="OPEN", cooldown_sec=900, now_ts=next_day_ts)
        self.assertEqual(len(ev_next_day), 2)

    def test_extract_hold_tickers_and_reconcile_council_hold(self):
        payload = json.dumps({
            "EXECUTION_PAYLOAD": {
                "state_context": {"directive": "HOLD"},
                "portfolio_snapshot": [{"ticker": "UMAC", "shares": "1860", "wac": "12.6"}],
                "forensic_intelligence": {
                    "trailing_stop_audit": [
                        {"ticker": "UMAC", "recommended_action": "HOLD_MONITOR_STOP", "trim_shares": 0}
                    ]
                },
            }
        })
        self.assertEqual(
            extract_hold_tickers_from_chat("", raw_payload_json=payload, known_tickers={"UMAC", "AMZN"}),
            ["UMAC"],
        )

        prose_hold = (
            "### 🎯 Actionable Recommendations\n"
            "1. **Maintain Defensive HOLD on UMAC (1,860 Shares):** Retain current position intact. Do not initiate any sell orders while above VWAP.\n"
            "- **[HOLD] AMZN** — Keep current allocation.\n"
        )
        self.assertEqual(
            extract_hold_tickers_from_chat(prose_hold, known_tickers={"UMAC", "AMZN"}),
            ["AMZN", "UMAC"],
        )

        # Fail closed when a defensive TRIM is present for UMAC
        conflict_prose = (
            "### 🎯 Actionable Recommendations\n"
            "- **[TRIM] UMAC** — Sell 465 shares at $8.67.\n"
        )
        self.assertEqual(
            extract_hold_tickers_from_chat(conflict_prose, raw_payload_json=payload, known_tickers={"UMAC"}),
            [],
        )

        # Reconcile HOLD acknowledges UMAC ENH_16_E, suppresses it past cooldown, preserves NVDA, allows new MANDATE_54
        t0 = 1795620000.0
        umac_pos = {
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 8.40,
            "vwap": 8.50,
            "session_change_pct": -5.0,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": [
                {"rule_id": "ENH_16_E", "action": "LONG_GAMMA_SHIELD_INVALIDATED", "severity": "critical", "detail": "SSR active"}
            ],
        }
        nvda_pos = {
            "ticker": "NVDA",
            "valid_telemetry": True,
            "price": 120.0,
            "vwap": 124.0,
            "session_change_pct": -4.0,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": [
                {"rule_id": "MANDATE_52", "action": "MANDATORY_25PCT_SWEEP_TRIM", "trim_pct": 25, "severity": "critical", "detail": "Sub-VWAP"}
            ],
        }
        self.monitor.record_mandate_alerts([umac_pos, nvda_pos], market_status="OPEN", cooldown_sec=900, now_ts=t0)
        res = self.monitor.reconcile_council_hold(["UMAC"], active_mandates_by_ticker={"UMAC": ["ENH_16_E"]}, now_ts=t0 + 10)
        self.assertEqual(res["acknowledged"], 1)
        self.assertEqual(res["suppressed"], ["UMAC|ENH_16_E"])

        dash = self.monitor.get_dashboard_payload()
        self.assertEqual([e["ticker"] for e in dash["unacknowledged_events"]], ["NVDA"])

        # Past cooldown, UMAC ENH_16_E stays suppressed, but a brand-new MANDATE_54 still fires
        umac_worse = dict(
            umac_pos,
            triggered_mandates=[
                umac_pos["triggered_mandates"][0],
                {"rule_id": "MANDATE_54", "action": "MANDATORY_50PCT_TRIM", "trim_pct": 50, "severity": "critical", "detail": "<= -8%"},
            ],
        )
        ev_after = self.monitor.record_mandate_alerts([umac_worse], market_status="OPEN", cooldown_sec=900, now_ts=t0 + 1200)
        self.assertEqual([e["op"] for e in ev_after], ["MANDATE_54"])


class TestGeminiRequestConfig(unittest.TestCase):
    def test_request_omits_sampling_and_output_limits(self):
        with patch("google.genai.Client") as client_cls:
            generate = client_cls.return_value.models.generate_content
            generate.return_value.text = "{}"
            self.assertEqual(alert_sentinel._default_invoke_gemini("gemini-3.8-flash", "prompt", "test"), "{}")
        config = generate.call_args.kwargs["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        for field in ("temperature", "top_p", "top_k", "max_output_tokens"):
            self.assertIsNone(getattr(config, field), field)


class TestAlertSentinelFallbackAndPrivacy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers.json"))
        self.cfg_path = os.path.join(self.tmp.name, "sentinel_cfg.json")
        self.sample_snapshot = {
            "status": "OPEN",
            "local_storage_state": {
                "mutable_state": {
                    "portfolio_snapshot": [{"ticker": "UMAC", "shares": "250", "wac": "9.12"}],
                    "unallocated_cash_eur": "4200.50",
                }
            },
            "tickers": [_valid_tick("UMAC", 9.02, vwap=8.95, hod=9.48, fib_next=9.07)],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_privacy_sanitization_strips_portfolio_and_cash(self):
        public_payload = build_public_technicals_payload(self.sample_snapshot)
        serialized = json.dumps(public_payload)
        self.assertIn("UMAC", serialized)
        for forbidden in ("portfolio_snapshot", "shares", "wac", "4200.50", "unallocated_cash"):
            self.assertNotIn(forbidden, serialized)

    def test_model_fallback_on_404_and_429_with_cooldowns(self):
        calls = []

        def fake_gemini(model_name: str, prompt: str, api_key: str) -> str:
            calls.append(model_name)
            if model_name == "gemini-2.5-flash-lite":
                raise RuntimeError("404 NOT_FOUND: model gemini-2.5-flash-lite is not found")
            if model_name == "gemini-2.5-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
            return json.dumps({
                "triggers": [
                    {"ticker": "UMAC", "metric": "price", "op": "crosses_above", "target": 9.48, "label": "HOD Break"}
                ]
            })

        sentinel = AlertSentinel(
            alert_monitor=self.monitor,
            config_path=self.cfg_path,
            gemini_invoker=fake_gemini,
        )
        sentinel.update_config(
            {
                "provider": "gemini_free",
                "model_chain": ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash-lite", "gemini-2.0-flash"],
            },
            persist=False,
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-key"}):
            res = sentinel.run_once(snapshot=self.sample_snapshot, force=True, now_ts=5000.0)

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["provider_used"], "gemini_free")
        self.assertEqual(res["model_used"], "gemini-2.0-flash-lite")
        self.assertEqual(res["fallback_count"], 2)
        self.assertEqual(calls, ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash-lite"])

        # Subsequent non-forced call respects 404/429 cooldowns and starts directly on gemini-2.0-flash-lite
        calls.clear()
        moved_snap = json.loads(json.dumps(self.sample_snapshot))
        moved_snap["tickers"][0]["price"] = 9.20  # >= 0.5% move triggers event gate
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-key"}):
            res2 = sentinel.run_once(snapshot=moved_snap, force=False, now_ts=5060.0)
        self.assertEqual(res2["status"], "OK")
        self.assertEqual(calls, ["gemini-2.0-flash-lite"])

        # Same price on next check skips LLM call via event gate
        calls.clear()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-key"}):
            res3 = sentinel.run_once(snapshot=moved_snap, force=False, now_ts=5120.0)
        self.assertEqual(res3["status"], "SKIPPED")
        self.assertEqual(res3["skipped_reason"], "no_structural_change")
        self.assertEqual(calls, [])

    def test_auto_provider_falls_back_to_antigravity_and_never_leaks_key(self):
        ag_calls = []

        def fail_gemini(model_name: str, prompt: str, api_key: str) -> str:
            raise RuntimeError("401 UNAUTHENTICATED: api key not valid")

        def ok_ag(model_name: str, prompt: str) -> str:
            ag_calls.append(model_name)
            return json.dumps({
                "triggers": [{"ticker": "UMAC", "metric": "price", "op": ">=", "target": 9.10, "label": "AG Trigger"}]
            })

        sentinel = AlertSentinel(
            alert_monitor=self.monitor,
            config_path=self.cfg_path,
            gemini_invoker=fail_gemini,
            antigravity_invoker=ok_ag,
        )
        sentinel.update_config({"provider": "auto"}, persist=False)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "super-secret-value-123"}):
            res = sentinel.run_once(snapshot=self.sample_snapshot, force=True, now_ts=6000.0)
            status = sentinel.get_status()

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["provider_used"], "antigravity")
        self.assertEqual(ag_calls, ["gemini-helium-low"])
        self.assertTrue(status["api_key_configured"])
        self.assertNotIn("super-secret-value-123", json.dumps(status))

    def test_default_invoke_antigravity_uses_antigravity_agent_runner(self):
        """Stage A: _default_invoke_antigravity delegates via AntigravityAgentRunner (not missing AntigravityAppAgent)."""
        from types import SimpleNamespace
        with patch("agent_framework.AntigravityAgentRunner") as mock_runner_cls:
            mock_runner = mock_runner_cls.return_value
            mock_runner.run_prompt.return_value = SimpleNamespace(text='{"triggers": []}')
            out = alert_sentinel._default_invoke_antigravity("gemini-4-hydrogen-low", "Check NVDA")
        self.assertEqual(out, '{"triggers": []}')
        mock_runner.run_prompt.assert_called_once_with("Check NVDA", mode="FAST", model_name="gemini-4-hydrogen-low")
        sentinel = AlertSentinel(alert_monitor=self.monitor, config_path=self.cfg_path)
        self.assertEqual(
            sentinel.update_config({"antigravity_model": "gemini-3.8-flash-low"}, persist=False)["antigravity_model"],
            "gemini-4-hydrogen-low",
        )

    def test_deterministic_provider_arms_key_level_and_peak_triggers_without_llm(self):
        llm_calls = []

        def fail_if_called(*_args, **_kwargs):
            llm_calls.append(True)
            raise AssertionError("LLM invoker must not be called in deterministic mode")

        sentinel = AlertSentinel(
            alert_monitor=self.monitor,
            config_path=self.cfg_path,
            gemini_invoker=fail_if_called,
            antigravity_invoker=fail_if_called,
        )
        sentinel.update_config({"provider": "deterministic", "peak_predictor_enabled": True}, persist=False)
        snap = json.loads(json.dumps(self.sample_snapshot))
        snap["tickers"][0]["gamma_flip_price"] = 9.10
        snap["tickers"].append(_valid_tick("^VIX", 21.5))

        with patch(
            "peak_predictor.predict_daily_peak",
            return_value={
                "status": "ok",
                "front_run_sell_limit_usd": 9.55,
                "exhaustion_score": 60,
                "exhaustion_state": "APPROACHING_PEAK",
                "profile": {"median_peak_time_et": "10:02"},
            },
        ):
            res = sentinel.run_once(snapshot=snap, force=True, now_ts=7000.0)

        self.assertEqual(llm_calls, [])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["provider_used"], "deterministic")
        self.assertEqual(res["model_used"], "local-rules-v1")
        self.assertGreaterEqual(res["armed_count"], 4)

        armed_rules = [r for r in self.monitor.get_dashboard_payload()["rules"] if r.get("source") == "sentinel"]
        labels = {r["label"] for r in armed_rules}
        self.assertIn("VWAP Breakdown", labels)
        self.assertIn("Fib Resistance Break", labels)
        self.assertIn("Gamma Flip Boundary", labels)
        self.assertTrue(any("Predicted Daily Peak Sell" in lbl for lbl in labels))
        self.assertIn("VIX 25 Stress Gate", labels)

    def test_watchlist_entry_only_and_dynamic_adjustment_and_pruning(self):
        # Held UMAC + Watchlist AKAM (entry-worthy) + Watchlist OB (RSI 80 -> skipped)
        snap1 = {
            "status": "OPEN",
            "local_storage_state": {
                "mutable_state": {
                    "portfolio_snapshot": [{"ticker": "UMAC", "shares": "1660", "wac": "12.6"}],
                }
            },
            "tickers": [
                _valid_tick("UMAC", 9.55, vwap=9.33, hod=9.80, fib_next=9.70),
                {**_valid_tick("AKAM", 88.50, vwap=89.10, hod=91.00, fib_next=90.20, rsi=52.0), "trend": "UP"},
                {**_valid_tick("DFTX", 33.50, vwap=32.80, hod=34.20, fib_next=34.00, rsi=78.0), "trend": "UP"},
            ],
        }
        sentinel = AlertSentinel(alert_monitor=self.monitor, config_path=self.cfg_path)
        sentinel.update_config({"enabled": True, "provider": "deterministic", "peak_predictor_enabled": True}, persist=False)

        with patch(
            "peak_predictor.predict_daily_peak",
            return_value={"status": "ok", "front_run_sell_limit_usd": 9.85, "exhaustion_score": 55, "profile": {"median_peak_time_et": "10:02"}},
        ):
            res1 = sentinel.run_once(snapshot=snap1, force=False, now_ts=8000.0)
        self.assertEqual(res1["status"], "OK")

        rules1 = [r for r in self.monitor.get_dashboard_payload()["rules"] if r.get("source") == "sentinel"]
        umac_labels = {r["label"] for r in rules1 if r["ticker"] == "UMAC"}
        akam_labels = {r["label"] for r in rules1 if r["ticker"] == "AKAM"}
        dftx_rules = [r for r in rules1 if r["ticker"] == "DFTX"]

        self.assertIn("VWAP Breakdown", umac_labels)
        self.assertTrue(any("Predicted Daily Peak Sell" in lbl for lbl in umac_labels))
        # Watchlist AKAM must ONLY get entry triggers, never peak sell or VWAP breakdown
        self.assertTrue(akam_labels and all(lbl.startswith("Entry:") for lbl in akam_labels), f"Unexpected AKAM labels: {akam_labels}")
        self.assertIn("Entry: VWAP Reclaim", akam_labels)
        # Overbought watchlist ticker DFTX (RSI 78 >= 75) gets zero entry triggers
        self.assertEqual(dftx_rules, [])

        # Dynamic real-time adjustment: UMAC VWAP rises to 9.50 -> old 9.33 trigger replaced by 9.50
        snap2 = json.loads(json.dumps(snap1))
        snap2["tickers"][0]["vwap"] = 9.50
        snap2["tickers"] = [t for t in snap2["tickers"] if t["ticker"] != "DFTX"]
        with patch(
            "peak_predictor.predict_daily_peak",
            return_value={"status": "ok", "front_run_sell_limit_usd": 9.85, "exhaustion_score": 55, "profile": {"median_peak_time_et": "10:02"}},
        ):
            res2 = sentinel.run_once(snapshot=snap2, force=False, now_ts=8060.0)
        self.assertEqual(res2["status"], "OK")
        umac_vwap_targets = [
            r["target"] for r in self.monitor.get_dashboard_payload()["rules"]
            if r["ticker"] == "UMAC" and r["label"] == "VWAP Breakdown"
        ]
        self.assertEqual(umac_vwap_targets, [9.5])

        # Manual rule preserved while fired one-shot sentinel rule & out-of-universe council rule are pruned
        self.monitor.add_rule({"ticker": "UMAC", "metric": "price", "op": ">=", "target": 12.0, "label": "Owner Manual Target"}, source="manual")
        self.monitor.add_rule({"ticker": "OLDX", "metric": "price", "op": ">=", "target": 5.0, "label": "Removed Symbol"}, source="council")
        prune_out = self.monitor.prune_stale_auto_rules(["UMAC", "AKAM"])
        self.assertGreaterEqual(prune_out["removed_rules"], 1)
        remaining_rules = self.monitor.get_dashboard_payload()["rules"]
        self.assertTrue(any(r["source"] == "manual" and r["ticker"] == "UMAC" for r in remaining_rules))
        self.assertFalse(any(r["ticker"] == "OLDX" for r in remaining_rules))

        # Resolved non-sticky mandate event auto-clears
        ev_m52 = self.monitor.record_mandate_alerts([{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 8.80,
            "vwap": 9.10,
            "session_change_pct": -3.0,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": [{"rule_id": "MANDATE_52", "action": "MANDATORY_25PCT_SWEEP_TRIM", "trim_pct": 25, "severity": "critical", "detail": "Sub-VWAP"}],
        }], market_status="OPEN", now_ts=8100.0)
        self.assertEqual(len(ev_m52), 1)
        self.assertEqual(self.monitor.get_dashboard_payload()["unacknowledged_count"], 1)
        self.monitor.record_mandate_alerts([{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 9.30,
            "vwap": 9.10,
            "session_change_pct": 2.0,
            "dealer_posture": "SHORT_GAMMA",
            "tranches": {},
            "triggered_mandates": [],
        }], market_status="OPEN", now_ts=8160.0)
        self.assertEqual(self.monitor.get_dashboard_payload()["unacknowledged_count"], 0)


class TestAlertApiRoutes(unittest.TestCase):
    def test_alert_and_sentinel_http_routes(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            iso_monitor = AlertMonitor(state_path=os.path.join(tmp.name, "triggers.json"))
            iso_sentinel = AlertSentinel(
                alert_monitor=iso_monitor,
                config_path=os.path.join(tmp.name, "cfg.json"),
                gemini_invoker=lambda m, p, k: json.dumps({"triggers": []}),
            )
            client = TestClient(web_server.app, headers=_gem_session_headers())
            with patch.object(web_server, "ALERT_MONITOR", iso_monitor), patch.object(web_server, "ALERT_SENTINEL", iso_sentinel):
                create_res = client.post("/api/alerts", json={"ticker": "NVDA", "metric": "price", "op": ">=", "target": 125.0})
                self.assertEqual(create_res.status_code, 200)
                rule_id = create_res.json()["rule"]["rule_id"]

                tog_res = client.post(f"/api/alerts/{rule_id}/toggle")
                self.assertEqual(tog_res.status_code, 200)
                self.assertFalse(tog_res.json()["rule"]["enabled"])

                cfg_res = client.post("/api/alert_sentinel/config", json={"enabled": True, "provider": "auto", "interval_sec": 300})
                self.assertEqual(cfg_res.status_code, 200)
                self.assertTrue(cfg_res.json()["sentinel"]["enabled"])
                self.assertEqual(cfg_res.json()["sentinel"]["interval_sec"], 300)

                del_res = client.delete(f"/api/alerts/{rule_id}")
                self.assertEqual(del_res.status_code, 200)
                self.assertEqual(del_res.json()["alerts"]["total_rules_count"], 0)
        finally:
            tmp.cleanup()


class TestPeakSellRearmGuard(unittest.TestCase):
    """Regression: a held stock making new highs re-armed a peak-sell below spot every sync (AKAM, 16 alerts/65 min)."""

    TS = 1764518400.0  # 2025-11-30T16:00:00Z, 11:00 ET

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers.json"))
        self.sentinel = AlertSentinel(alert_monitor=self.monitor, config_path=os.path.join(self.tmp.name, "cfg.json"))
        self.sentinel.update_config({"enabled": True, "provider": "deterministic", "peak_predictor_enabled": True}, persist=False)

    def tearDown(self):
        self.tmp.cleanup()

    def _snap(self, price):
        return {
            "status": "OPEN",
            "local_storage_state": {"mutable_state": {"portfolio_snapshot": [{"ticker": "AKAM", "shares": "10", "wac": "88"}]}},
            "tickers": [_valid_tick("AKAM", price, vwap=90.6, hod=price, fib_next=price + 5.0)],
        }

    def _sync(self, price, limit, ts):
        with patch("peak_predictor.predict_daily_peak",
                   return_value={"status": "ok", "front_run_sell_limit_usd": limit, "exhaustion_score": 60,
                                 "profile": {"median_peak_time_et": "10:00"}}):
            self.sentinel.run_once(snapshot=self._snap(price), force=True, now_ts=ts)
        self.monitor.prune_stale_auto_rules(["AKAM"])

    def _peak_rules(self):
        return [r for r in self.monitor.get_dashboard_payload()["rules"]
                if r.get("source") == "sentinel" and alert_sentinel.PEAK_SELL_LABEL in r["label"] and r.get("enabled", True)]

    def _tick(self, price, ts):
        return self.monitor.evaluate_snapshot([_valid_tick("AKAM", price, vwap=90.6, hod=price)], market_status="OPEN", now_ts=ts)

    def test_limit_at_or_below_spot_is_never_armed(self):
        self._sync(92.15, 91.82, self.TS)
        self.assertEqual(self._peak_rules(), [], "a sell limit below the current price must not be armed")
        self.assertEqual(self._tick(92.30, self.TS + 30), [])

    def test_fires_once_on_cross_and_does_not_rearm_near_the_same_level(self):
        self._sync(91.50, 91.82, self.TS)
        rules = self._peak_rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["op"], "crosses_above")
        self.assertIn("sell limit $91.82", rules[0]["label"])

        self.assertEqual(self._tick(91.50, self.TS + 10), [], "first tick only seeds the crossing baseline")
        fired = self._tick(92.15, self.TS + 40)
        self.assertEqual(len(fired), 1)

        # Stock keeps making highs: predicted limit trails just under spot, then a pullback re-opens headroom.
        self._sync(92.15, 92.00, self.TS + 70)
        self._sync(91.70, 91.95, self.TS + 100)  # within 0.5% of the 91.82 that already fired today
        self.assertEqual(self._peak_rules(), [])
        self._tick(92.40, self.TS + 130)
        peak_events = [e for e in self.monitor.get_dashboard_payload()["events"] if alert_sentinel.PEAK_SELL_LABEL in e["label"]]
        self.assertEqual(len(peak_events), 1)

        # A materially higher limit (>= 0.5% above the fired one) may arm again.
        self._sync(92.10, 92.40, self.TS + 160)
        self.assertEqual(len(self._peak_rules()), 1)

    def test_previous_session_fires_do_not_block_today(self):
        events = [{"ticker": "AKAM", "label": "Predicted Daily Peak Sell (x)", "target_value": 91.82,
                   "triggered_at_utc": "2025-11-28T16:00:00Z"}]
        self.assertEqual(alert_sentinel._peak_sell_fired_today(events, self.TS), {})
        events[0]["triggered_at_utc"] = "2025-11-30T15:00:00Z"
        self.assertEqual(alert_sentinel._peak_sell_fired_today(events, self.TS), {"AKAM": 91.82})

    def test_llm_path_peak_sell_at_or_below_spot_is_dropped_and_ge_becomes_crossing(self):
        rules = [
            {"ticker": "AKAM", "metric": "price", "op": ">=", "target": 91.82, "label": "Predicted Daily Peak Sell"},
            {"ticker": "UMAC", "metric": "price", "op": ">=", "target": 10.47, "label": "Predicted Daily Peak Sell"},
            {"ticker": "AKAM", "metric": "price", "op": "crosses_below", "target": 90.6, "label": "VWAP Breakdown"},
        ]
        out = alert_sentinel.filter_peak_sell_triggers(rules, {"AKAM": 92.15, "UMAC": 9.90}, {})
        self.assertEqual([(r["ticker"], r["op"]) for r in out], [("UMAC", "crosses_above"), ("AKAM", "crosses_below")])


class TestOpeningNoiseHold(unittest.TestCase):
    """VWAP crosses inside 09:30-09:45 ET must hold 2 minutes before alerting."""

    MON_0935 = 1764599700.0  # Mon 2025-12-01 09:35 ET (14:35Z)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.monitor = AlertMonitor(state_path=os.path.join(self.tmp.name, "triggers.json"))
        self.monitor.upsert_rules([{
            "ticker": "AKAM", "metric": "price", "op": "crosses_below", "target": 90.60,
            "confirm": {"open_hold_sec": 120}, "severity": "warning", "label": "VWAP Breakdown", "one_shot": True,
        }], source="sentinel")

    def tearDown(self):
        self.tmp.cleanup()

    def _tick(self, price, ts):
        return self.monitor.evaluate_snapshot([_valid_tick("AKAM", price, vwap=90.6)], market_status="OPEN", now_ts=ts)

    def test_cross_that_holds_fires_after_two_minutes(self):
        t0 = self.MON_0935
        self.assertEqual(self._tick(90.80, t0), [])
        self.assertEqual(self._tick(90.40, t0 + 10), [], "cross inside the opening window waits")
        self.assertEqual(self._tick(90.30, t0 + 70), [])
        fired = self._tick(90.35, t0 + 135)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["label"], "VWAP Breakdown")

    def test_cross_that_snaps_back_is_ignored_then_later_cross_fires_at_once(self):
        t0 = self.MON_0935
        self._tick(90.80, t0)
        self._tick(90.40, t0 + 10)
        self.assertEqual(self._tick(90.70, t0 + 40), [], "snapped back above VWAP: noise")
        self.assertEqual(self._tick(90.30, t0 + 200), [], "still before 09:45 -> new hold starts")
        self._tick(90.90, t0 + 230)
        t_after = t0 + 15 * 60  # 09:50 ET, outside the window
        self.assertEqual(self._tick(90.90, t_after), [])
        self.assertEqual(len(self._tick(90.20, t_after + 5)), 1, "outside the window a cross fires immediately")

    def test_rules_without_hold_are_unchanged_in_the_window(self):
        self.monitor.upsert_rules([{"ticker": "AKAM", "metric": "price", "op": "crosses_above", "target": 91.00,
                                    "label": "Manual 91", "one_shot": True}], source="manual")
        t0 = self.MON_0935
        self._tick(90.80, t0)
        fired = self._tick(91.10, t0 + 10)
        self.assertEqual([e["label"] for e in fired], ["Manual 91"])


class TestAlertEventLoggingAndBacktest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.tmp.name, "alerts.json")
        self.monitor = AlertMonitor(state_path=self.state_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_event_logger_receives_rule_mandate_and_external_events_with_spot_price(self):
        logged = []
        self.monitor.set_event_logger(lambda ev: logged.append(ev))

        self.monitor.add_rule(
            {"ticker": "UMAC", "metric": "rsi", "op": ">=", "target": 70.0, "label": "RSI Overbought"},
            source="manual",
        )
        fired = self.monitor.evaluate_snapshot([_valid_tick("UMAC", 10.50, rsi=74.0)], market_status="OPEN", now_ts=1700000000.0)
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["price"], 10.50)

        self.monitor.record_mandate_alerts(
            [{
                "ticker": "UMAC",
                "valid_telemetry": True,
                "price": 10.20,
                "triggered_mandates": [{"rule_id": "ENH_16_F", "severity": "critical", "trim_pct": 50, "action": "MANDATORY_TRIM", "detail": "Gap down"}],
            }],
            market_status="PRE-MARKET",
            now_ts=1700000100.0,
        )
        self.monitor.record_external_event(
            source="news_monitor",
            dedupe_key="umac-1",
            message="UMAC contract",
            severity="warning",
            ticker="UMAC",
            extra={"news_category": "contract", "direction": "bullish"},
            now_ts=1700000200.0,
        )
        self.assertEqual(len(logged), 3)
        self.assertEqual(logged[0]["price"], 10.50)
        self.assertEqual(logged[1]["rule_id"], "mandate:ENH_16_F")
        self.assertEqual(logged[1]["price"], 10.20)
        self.assertEqual(logged[2]["source"], "news_monitor")

        # Failing logger must never break firing
        def _boom(_ev):
            raise RuntimeError("disk full")
        self.monitor.set_event_logger(_boom)
        ev = self.monitor.record_external_event(
            source="news_monitor", dedupe_key="umac-2", message="Another", ticker="UMAC", now_ts=1700000300.0
        )
        self.assertIsNotNone(ev)

    def test_backtest_alert_log_scores_false_alarms_and_isolates_council_backtest(self):
        import pandas as pd
        from decision_backtester import backtest_alert_log, backtest_decision_log, infer_alert_action

        self.assertEqual(infer_alert_action({"source": "analytics", "label": "ENH_16_F (MANDATORY_TRIM)"}), "TRIM")
        self.assertEqual(infer_alert_action({"source": "manual", "op": "crosses_above", "label": "Breakout 15"}), "BUY")
        self.assertEqual(infer_alert_action({"source": "local_rules", "op": "crosses_above", "label": "T1 Peak Trim"}), "TRIM")
        self.assertEqual(infer_alert_action({"source": "news_monitor", "direction": "bearish"}), "TRIM")

        dates = pd.date_range("2025-01-02", periods=10, freq="B")
        # UMAC rallies +10% after alert -> TRIM alert is a false alarm
        umac_df = pd.DataFrame({
            "Close": [10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 11.1, 11.2, 11.3, 11.4],
            "High":  [10.1, 10.3, 10.5, 10.7, 10.9, 11.2, 11.3, 11.4, 11.5, 11.6],
            "Low":   [9.9,  10.1, 10.3, 10.5, 10.7, 10.9, 11.0, 11.1, 11.2, 11.3],
        }, index=dates)
        # XTND drops -10% after alert -> TRIM alert is a true hit
        xtnd_df = pd.DataFrame({
            "Close": [10.0, 9.8, 9.6, 9.4, 9.2, 9.0, 8.9, 8.8, 8.7, 8.6],
            "High":  [10.1, 9.9, 9.7, 9.5, 9.3, 9.1, 9.0, 8.9, 8.8, 8.7],
            "Low":   [9.8,  9.5, 9.3, 9.1, 8.9, 8.8, 8.7, 8.6, 8.5, 8.4],
        }, index=dates)
        spy_df = pd.DataFrame({
            "Close": [100.0] * 10,
            "High":  [100.5] * 10,
            "Low":   [99.5] * 10,
        }, index=dates)
        hist = {"UMAC": umac_df, "XTND": xtnd_df, "SPY": spy_df}

        log_rows = [
            # Duplicate UMAC ENH_16_F on same day -> deduped to 1
            {
                "session_id": "alert:evt-1",
                "ticker": "UMAC",
                "action_proposed": "TRIM",
                "decision_outcome": "ALERT_FIRED",
                "votes": {"source": "alert_sentinel", "alert_source": "analytics", "rule_id": "mandate:ENH_16_F", "label": "ENH_16_F", "severity": "critical", "price": 10.0},
                "timestamp": "2025-01-02T14:30:00Z",
            },
            {
                "session_id": "alert:evt-2",
                "ticker": "UMAC",
                "action_proposed": "TRIM",
                "decision_outcome": "ALERT_FIRED",
                "votes": {"source": "alert_sentinel", "alert_source": "analytics", "rule_id": "mandate:ENH_16_F", "label": "ENH_16_F", "severity": "critical", "price": 10.0},
                "timestamp": "2025-01-02T15:00:00Z",
            },
            # XTND MANDATE_52 -> true hit
            {
                "session_id": "alert:evt-3",
                "ticker": "XTND",
                "action_proposed": "TRIM",
                "decision_outcome": "ALERT_FIRED",
                "votes": {"source": "alert_sentinel", "alert_source": "analytics", "rule_id": "mandate:MANDATE_52", "label": "MANDATE_52", "severity": "critical", "price": 10.0},
                "timestamp": "2025-01-02T14:35:00Z",
            },
        ]

        # Council backtester MUST ignore alert rows (no agreement_score_sa)
        council_bt = backtest_decision_log(log_rows, history_provider=lambda s: hist.get(s))
        self.assertEqual(council_bt["total_logged"], 0)
        self.assertEqual(council_bt["evaluated_count"], 0)

        # Alert backtester scores both unique alerts and ranks oversensitive rule first
        alert_bt = backtest_alert_log(log_rows, history_provider=lambda s: hist.get(s))
        self.assertEqual(alert_bt["total_logged"], 3)
        self.assertEqual(alert_bt["duplicates_removed"], 1)
        self.assertEqual(alert_bt["evaluated_count"], 2)
        self.assertEqual(alert_bt["hit_rate_pct"], 50.0)
        self.assertEqual(alert_bt["false_alarm_rate_pct"], 50.0)
        self.assertEqual(list(alert_bt["by_rule"].keys())[0], "mandate:ENH_16_F")
        self.assertEqual(alert_bt["by_rule"]["mandate:ENH_16_F"]["false_alarm_rate_pct"], 100.0)
        self.assertEqual(alert_bt["by_rule"]["mandate:MANDATE_52"]["false_alarm_rate_pct"], 0.0)


class TestAlertAccuracyFixes(unittest.TestCase):
    """Regressions from the 2026-12-18 alert vs. telemetry audit."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.tmp.name, "triggers.json")
        self.monitor = AlertMonitor(state_path=self.state_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_enh_17_b_fires_once_per_ny_session_even_unacknowledged_and_across_reload(self):
        t0 = 1795620000.0  # 2026-11-25 NY session
        pos = [{
            "ticker": "UMAC",
            "valid_telemetry": True,
            "price": 11.27,
            "vwap": 10.90,
            "session_change_pct": 5.0,
            "dealer_posture": "LONG_GAMMA",
            "tranches": {},
            "triggered_mandates": [{
                "rule_id": "ENH_17_B",
                "action": "GAMMA_WHIPLASH_LOCK",
                "severity": "warning",
                "detail": "Intraday LONG->SHORT->LONG gamma flip detected.",
            }],
        }]
        first = self.monitor.record_mandate_alerts(pos, market_status="OPEN", cooldown_sec=900, now_ts=t0)
        self.assertEqual(len(first), 1)
        # Past cooldown, still unacknowledged -> must NOT re-emit same NY session
        self.assertEqual(
            self.monitor.record_mandate_alerts(pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 1800),
            [],
        )
        # Across disk reload -> still suppressed for the same NY session
        reloaded = AlertMonitor(state_path=self.state_path)
        self.assertEqual(
            reloaded.record_mandate_alerts(pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 3600),
            [],
        )
        # Next NY session date resets and allows firing again
        next_day = reloaded.record_mandate_alerts(pos, market_status="OPEN", cooldown_sec=900, now_ts=t0 + 86400.0)
        self.assertEqual(len(next_day), 1)

    def test_sentinel_vwap_and_gamma_flip_share_event_history_cooldown_and_hysteresis(self):
        t0 = 1764522000.0  # 2025-11-30 12:00 ET (outside opening noise window)
        # Arm and fire VWAP Breakdown on AKAM
        self.monitor.upsert_rules([{
            "ticker": "AKAM", "metric": "price", "op": "crosses_below", "target": 117.54,
            "severity": "warning", "label": "VWAP Breakdown", "one_shot": True, "cooldown_sec": 900,
        }], source="sentinel", replace_source=True)
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.70, vwap=117.54)], market_status="OPEN", now_ts=t0), [])
        fired = self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.42, vwap=117.54)], market_status="OPEN", now_ts=t0 + 30)
        self.assertEqual([e["label"] for e in fired], ["VWAP Breakdown"])

        # Prune and re-arm opposite VWAP Reclaim rule (AKAM whipsaw scenario)
        self.monitor.prune_stale_auto_rules(["AKAM"])
        self.monitor.upsert_rules([{
            "ticker": "AKAM", "metric": "price", "op": "crosses_above", "target": 117.54,
            "severity": "info", "label": "VWAP Reclaim", "one_shot": True, "cooldown_sec": 900,
        }], source="sentinel", replace_source=True)
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.42, vwap=117.54)], market_status="OPEN", now_ts=t0 + 60), [])
        # Suppressed within 900s cooldown
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.63, vwap=117.54)], market_status="OPEN", now_ts=t0 + 120), [])

        # Re-seed below and cross again after 900s -> allowed
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.40, vwap=117.54)], market_status="OPEN", now_ts=t0 + 950), [])
        fired2 = self.monitor.evaluate_snapshot([_valid_tick("AKAM", 117.65, vwap=117.54)], market_status="OPEN", now_ts=t0 + 960)
        self.assertEqual([e["label"] for e in fired2], ["VWAP Reclaim"])

        # Gamma Flip re-arm cooldown
        self.monitor.upsert_rules([{
            "ticker": "UMAC", "metric": "price", "op": "crosses_above", "target": 11.16,
            "severity": "warning", "label": "Gamma Flip Boundary", "one_shot": True, "cooldown_sec": 900,
        }], source="sentinel", replace_source=True)
        self.monitor.evaluate_snapshot([_valid_tick("UMAC", 11.05, vwap=10.80)], market_status="OPEN", now_ts=t0 + 1000)
        gf1 = self.monitor.evaluate_snapshot([_valid_tick("UMAC", 11.20, vwap=10.80)], market_status="OPEN", now_ts=t0 + 1020)
        self.assertEqual(len(gf1), 1)
        self.monitor.prune_stale_auto_rules(["UMAC"])
        self.monitor.upsert_rules([{
            "ticker": "UMAC", "metric": "price", "op": "crosses_above", "target": 11.16,
            "severity": "warning", "label": "Gamma Flip Boundary", "one_shot": True, "cooldown_sec": 900,
        }], source="sentinel", replace_source=True)
        self.monitor.evaluate_snapshot([_valid_tick("UMAC", 11.10, vwap=10.80)], market_status="OPEN", now_ts=t0 + 1100)
        self.assertEqual(self.monitor.evaluate_snapshot([_valid_tick("UMAC", 11.22, vwap=10.80)], market_status="OPEN", now_ts=t0 + 1120), [])

        # Hysteresis: build_deterministic_triggers skips VWAP & Gamma Flip within 0.15% of spot
        near_payload = {
            "tickers": [{
                "ticker": "UMAC", "price": 10.78, "vwap": 10.77, "gamma_flip": 10.79,
                "rsi": 55.0, "trend": "UP", "fib": {},
            }],
            "macro": [],
        }
        near_rules = alert_sentinel.build_deterministic_triggers(near_payload, peak_predictor_enabled=False, held_tickers={"UMAC"})
        self.assertEqual(near_rules, [])

        # Outside 0.15% buffer, both arm with 900s cooldown
        clear_payload = {
            "tickers": [{
                "ticker": "UMAC", "price": 10.90, "vwap": 10.75, "gamma_flip": 11.00,
                "rsi": 55.0, "trend": "UP", "fib": {},
            }],
            "macro": [],
        }
        clear_rules = alert_sentinel.build_deterministic_triggers(clear_payload, peak_predictor_enabled=False, held_tickers={"UMAC"})
        by_label = {r["label"]: r for r in clear_rules}
        self.assertEqual(by_label["VWAP Breakdown"]["cooldown_sec"], 900)
        self.assertEqual(by_label["Gamma Flip Boundary"]["cooldown_sec"], 900)

    def test_prose_extractor_trim_direction_avoid_filter_and_spot_guards(self):
        from decision_backtester import infer_alert_action

        # 1. Without spot_prices, "trim near $34.82" maps to Trim Target -> TRIM (never BUY)
        trim_only = extract_triggers_from_chat(
            "- DFTX trim near $34.82 on bounce.",
            known_tickers={"DFTX"},
        )
        self.assertEqual(len(trim_only), 1)
        self.assertIn("Trim Target", trim_only[0]["label"])
        self.assertEqual(infer_alert_action(trim_only[0]), "TRIM")

        # 2. With spot_prices + held_tickers: filter satisfied, AVOID, unheld stop/trim, and cash-ratio leakage
        prose = "\n".join([
            "- DFTX trim near $34.82 on bounce.",
            "- REGN reclaim above $1,029.01 confirms strength.",
            "- AVOID FRVO — below $17.99 VWAP with weak volume.",
            "- WATCH GOOG — breakout above $1,887.23 cash buffer.",
            "- UMAC breakout above $12.00 on volume.",
            "- HOLD AVEX — stop below $17.00 on close.",
            "- WATCH KOPN — stop below $2.20 on close.",
        ])
        out = extract_triggers_from_chat(
            prose,
            known_tickers={"DFTX", "REGN", "FRVO", "GOOG", "UMAC", "AVEX", "KOPN"},
            spot_prices={
                "DFTX": 34.87,   # >= 34.82 (already passed) -> skipped
                "REGN": 1029.90, # >= 1029.01 (already passed) -> skipped
                "FRVO": 17.89,   # AVOID line + unheld + <= 17.99 -> skipped
                "GOOG": 279.00,  # 1887.23 > 2x spot -> skipped
                "UMAC": 11.50,   # valid upcoming breakout -> crosses_above
                "AVEX": 18.14,   # held, valid downside stop -> crosses_below
                "KOPN": 2.78,    # unheld downside stop -> skipped
            },
            held_tickers={"DFTX", "REGN", "UMAC", "AVEX"},
        )
        self.assertEqual(
            {(r["ticker"], r["op"], r["target"]) for r in out},
            {("UMAC", "crosses_above", 12.0), ("AVEX", "crosses_below", 17.0)},
        )

    def test_evaluate_snapshot_embeds_stock_and_spy_provenance_without_fabricating(self):
        t0 = 1764522000.0
        self.monitor.upsert_rules([{
            "ticker": "UMAC", "metric": "price", "op": ">=", "target": 10.0,
            "severity": "info", "label": "Breakout 10", "one_shot": True,
        }], source="manual")
        snapshot = [
            {
                "ticker": "UMAC", "price": 10.25, "price_validity": "VALID",
                "freshness": "CURRENT", "observation_time": "2026-11-03T15:30:00+00:00",
            },
            {
                "ticker": "SPY", "price": 605.0, "price_validity": "VALID",
                "freshness": "DELAYED", "observation_time": "2026-11-03T15:30:40+00:00",
            },
        ]
        fired = self.monitor.evaluate_snapshot(snapshot, market_status="OPEN", now_ts=t0)
        self.assertEqual(len(fired), 1)
        ev = fired[0]
        self.assertEqual(ev["price_validity"], "VALID")
        self.assertEqual(ev["price_freshness"], "CURRENT")
        self.assertEqual(ev["price_observed_at_utc"], "2026-11-03T15:30:00+00:00")
        self.assertAlmostEqual(ev["spy_price"], 605.0, places=2)
        self.assertEqual(ev["spy_price_validity"], "VALID")
        self.assertEqual(ev["spy_freshness"], "DELAYED")
        self.assertEqual(ev["spy_observed_at_utc"], "2026-11-03T15:30:40+00:00")

        # Stale SPY and missing stock observation_time are excluded rather than fabricated.
        self.monitor.upsert_rules([{
            "ticker": "AKAM", "metric": "price", "op": ">=", "target": 90.0,
            "severity": "info", "label": "Breakout 90", "one_shot": True,
        }], source="manual")
        degraded = [
            {
                "ticker": "AKAM", "price": 91.0, "price_validity": "VALID",
                "freshness": "CURRENT", "observation_time": None,
            },
            {
                "ticker": "SPY", "price": 605.0, "price_validity": "STALE",
                "freshness": "STALE", "observation_time": "2026-11-02T20:00:00+00:00",
            },
        ]
        fired2 = self.monitor.evaluate_snapshot(degraded, market_status="OPEN", now_ts=t0 + 60)
        self.assertEqual(len(fired2), 1)
        self.assertNotIn("price_observed_at_utc", fired2[0])
        self.assertNotIn("spy_price", fired2[0])
        self.assertNotIn("spy_observed_at_utc", fired2[0])


if __name__ == "__main__":
    unittest.main()
