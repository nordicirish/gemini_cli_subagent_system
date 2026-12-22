"""Unit tests for Colab GPU Prototypes #1 (tail_risk) and #2 (GPU walk_forward + DSR bootstrap)."""

import json
import os
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "python")))

import colab_calibration
import colab_jobs
import mcp_readonly_server
import tools
import web_server
from analytics_engine import ANALYTICS_ENGINE
from unittest.mock import patch
from colab_workers import tail_risk_worker, walk_forward_worker


def _make_synthetic_ohlcv(n_bars: int = 240, *, drift: float = 0.0005, vol: float = 0.03, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2025-01-02", periods=n_bars, freq="B")
    rets = rng.normal(drift, vol, size=n_bars)
    # Inject a few realistic fat-tail jump days within bounds
    if n_bars > 40:
        rets[40] = -0.14
    if n_bars > 80:
        rets[80] = -0.11
    if n_bars > 110:
        rets[110] = 0.13
    close = 50.0 * np.exp(np.cumsum(rets))
    open_px = close * np.exp(rng.normal(0.0, vol * 0.4, size=n_bars))
    high = np.maximum(open_px, close) * (1.0 + np.abs(rng.normal(0.0, 0.01, size=n_bars)))
    low = np.minimum(open_px, close) * (1.0 - np.abs(rng.normal(0.0, 0.01, size=n_bars)))
    vol_arr = rng.integers(200_000, 1_500_000, size=n_bars)
    return pd.DataFrame(
        {"Open": open_px, "High": high, "Low": low, "Close": close, "Volume": vol_arr},
        index=dates,
    )


class TestTailRiskPrototype(unittest.TestCase):
    def test_tail_risk_simulation_schema_euler_sum_and_stress_dominance(self):
        histories = {
            "UMAC": _make_synthetic_ohlcv(240, vol=0.055, seed=11),
            "KOPN": _make_synthetic_ohlcv(240, vol=0.045, seed=22),
            "AKAM": _make_synthetic_ohlcv(240, vol=0.018, seed=33),
        }
        weights = {"UMAC": 55.0, "KOPN": 25.0, "AKAM": 20.0}

        raw = tail_risk_worker.run_tail_risk_simulation(
            histories,
            weights,
            n_paths=4_000,
            prefer_gpu=False,
            seed=99,
        )
        validated = colab_calibration.validate_tail_risk_artifact(raw)
        port = validated["portfolio"]

        # Left-tail ordering: CVaR 99% <= CVaR 95% <= VaR 95% <= 0
        self.assertLessEqual(port["cvar_99_5d_pct"], port["cvar_95_5d_pct"])
        self.assertLessEqual(port["cvar_95_5d_pct"], port["var_95_5d_pct"])
        self.assertLess(port["var_95_5d_pct"], 0.0)

        # VIX>30 stress regime (1.5x vol + 0.85 corr target) must worsen 5d 99% CVaR
        self.assertLess(port["stress_vix30_cvar_99_5d_pct"], port["cvar_99_5d_pct"])

        # Exact Euler decomposition: sum of marginal 5d 95% CVaR equals portfolio 5d 95% CVaR
        euler_sum = sum(v["marginal_cvar_95_5d_pct"] for v in validated["tickers"].values())
        self.assertAlmostEqual(euler_sum, port["cvar_95_5d_pct"], delta=0.05)

        # Dominant high-vol holding (UMAC) has larger 15%-trim tail reduction than lower-weight low-vol AKAM
        self.assertGreater(
            validated["tickers"]["UMAC"]["trim_15_cvar99_reduction_pct"],
            validated["tickers"]["AKAM"]["trim_15_cvar99_reduction_pct"],
        )

    def test_tail_risk_import_load_and_mcp_read_only_lookup(self):
        histories = {"UMAC": _make_synthetic_ohlcv(120, vol=0.04, seed=5)}
        raw = tail_risk_worker.run_tail_risk_job(
            {"portfolio_weights_pct": {"UMAC": 100.0}, "options": {"n_paths": 2_000}},
            history_fetcher=lambda syms, yrs: histories,
        )
        with tempfile.TemporaryDirectory() as td:
            res = colab_calibration.import_colab_artifact("tail_risk", raw, cache_dir=td)
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["artifact_type"], "tail_risk")

            out = json.loads(tools.read_colab_quant_signals(artifact_type="tail_risk", ticker="UMAC", cache_dir=td))
            self.assertTrue(out["artifacts"]["tail_risk"]["loaded"])
            self.assertIn("UMAC", out["artifacts"]["tail_risk"]["data"]["tickers"])

    def test_tail_risk_job_spec_is_t4_manual_only_and_mcp_listed(self):
        spec = colab_jobs.JOB_SPEC["tail_risk"]
        self.assertEqual(spec["default_accelerator"], "T4")
        self.assertNotIn("tail_risk", colab_jobs.STARTUP_PIPELINE_ORDER)
        read_tool = next(t for t in mcp_readonly_server.TOOLS if t["name"] == "read_colab_quant_signals")
        self.assertIn("tail_risk", read_tool["inputSchema"]["properties"]["artifact_type"]["enum"])

    def test_tail_risk_validator_fails_closed_on_invalid_bounds(self):
        histories = {"UMAC": _make_synthetic_ohlcv(120, vol=0.04, seed=5)}
        bad = tail_risk_worker.run_tail_risk_simulation(histories, {"UMAC": 100.0}, n_paths=2_000, prefer_gpu=False)
        bad["portfolio"]["cvar_95_5d_pct"] = 5.0  # positive loss invalid
        with self.assertRaises(ValueError):
            colab_calibration.validate_tail_risk_artifact(bad)

    def test_analytics_engine_and_llm_compaction_integrate_tail_risk(self):
        histories = {"UMAC": _make_synthetic_ohlcv(120, vol=0.05, seed=9)}
        raw = tail_risk_worker.run_tail_risk_simulation(histories, {"UMAC": 100.0}, n_paths=2_000, prefer_gpu=False)
        validated = colab_calibration.validate_tail_risk_artifact(raw)
        ssot = {
            "mutable_state": {
                "portfolio_snapshot": [{"ticker": "UMAC", "shares": 100, "wac": 10.0}],
                "unallocated_cash_eur": 1000.0,
                "exchange_rate": 1.07,
            }
        }
        live_state = {
            "status": "OPEN",
            "tickers": [{"ticker": "UMAC", "price": 12.0, "price_validity": "LIVE", "freshness": "FRESH"}],
        }
        with (
            patch("analytics_engine.load_colab_artifact", side_effect=lambda t: validated if t == "tail_risk" else None),
            patch("analytics_engine.get_artifact_status", return_value={"freshness": {"fresh": True, "stale": False, "age_hours": 0.2}}),
        ):
            ev = ANALYTICS_ENGINE.evaluate(live_state, ssot)
        self.assertTrue(ev["colab_tail_risk"]["loaded"])
        self.assertIn("UMAC", ev["colab_tail_risk"]["tickers"])
        self.assertIn("tail_risk", ev["positions"][0])

        _, compact_ev, _ = web_server._compact_data_packet_for_llm([], ev, [])
        self.assertNotIn("tickers", compact_ev["colab_tail_risk"])
        self.assertIn("portfolio", compact_ev["colab_tail_risk"])
        self.assertEqual(compact_ev["colab_tail_risk"]["ticker_count"], 1)
        self.assertIn("tail_risk", compact_ev["positions"][0])


class TestWalkForwardGpuPrototype(unittest.TestCase):
    def test_walk_forward_includes_statistical_validation_and_dsr_bootstrap(self):
        histories = {
            "SPY": _make_synthetic_ohlcv(260, drift=0.0006, vol=0.015, seed=101),
            "NVDA": _make_synthetic_ohlcv(260, drift=0.0012, vol=0.032, seed=202),
        }
        payload = walk_forward_worker.run_walk_forward_sweep(
            histories,
            folds=4,
            prefer_gpu=False,
            gpu_grid=False,
            bootstrap_trials=300,
        )
        validated = colab_calibration.validate_backtest_evidence_artifact(payload)
        sv = validated["statistical_validation"]
        self.assertEqual(sv["grid_size"], len(walk_forward_worker.DEFAULT_PARAM_GRID))
        self.assertEqual(sv["bootstrap_trials"], 300)
        self.assertGreaterEqual(sv["deflated_sharpe_prob"], 0.0)
        self.assertLessEqual(sv["deflated_sharpe_prob"], 1.0)
        self.assertGreaterEqual(sv["bootstrap_p_value"], 0.0)
        self.assertLessEqual(sv["bootstrap_p_value"], 1.0)
        self.assertLessEqual(sv["bootstrap_sharpe_ci95"][0], sv["bootstrap_sharpe_ci95"][1])

    def test_walk_forward_expanded_grid_and_t4_accelerator_config(self):
        self.assertEqual(len(walk_forward_worker.GPU_EXPANDED_PARAM_GRID), 180)
        self.assertEqual(colab_jobs.JOB_SPEC["walk_forward"]["default_accelerator"], "T4")
        self.assertNotIn("walk_forward", colab_jobs.STARTUP_PIPELINE_ORDER)

        # Verify options sanitizer accepts new GPU prototype options and rejects invalid types
        opts = colab_jobs._sanitize_options({"n_paths": 250_000, "gpu_grid": True, "bootstrap_trials": 2000})
        self.assertEqual(opts["n_paths"], 250_000)
        self.assertTrue(opts["gpu_grid"])
        self.assertEqual(opts["bootstrap_trials"], 2000)
        with self.assertRaises(ValueError):
            colab_jobs._sanitize_options({"n_paths": 50})
        with self.assertRaises(ValueError):
            colab_jobs._sanitize_options({"gpu_grid": "yes"})

    def test_deflated_sharpe_distinguishes_strong_signal_from_noise(self):
        rng = np.random.default_rng(123)
        base = rng.normal(0.0, 0.01, size=200)
        strong = base + 0.004  # clearly positive daily alpha over baseline
        res = walk_forward_worker.compute_deflated_sharpe_and_bootstrap(
            base,
            strong,
            n_trials_tested=24,
            bootstrap_trials=400,
            prefer_gpu=False,
            seed=42,
        )
        self.assertGreater(res["deflated_sharpe_prob"], 0.90)
        self.assertLess(res["bootstrap_p_value"], 0.05)


class TestColabSessionAutoScheduler(unittest.TestCase):
    def test_schedule_persistence_validation_and_slot_dispatch(self):
        import datetime as dt
        from zoneinfo import ZoneInfo

        ny = ZoneInfo("America/New_York")
        with tempfile.TemporaryDirectory() as td:
            mgr = colab_jobs.ColabJobManager(cache_dir=td)
            init_st = mgr.get_schedule_status()
            self.assertFalse(init_st["enabled"])
            self.assertEqual(init_st["slots_et"], ["09:45", "12:30", "15:15"])

            # Reject heavy/manual jobs from intraday auto-schedule
            with self.assertRaises(ValueError):
                mgr.update_schedule(enabled=True, jobs=["news_digest"])
            with self.assertRaises(ValueError):
                mgr.update_schedule(enabled=True, jobs=["walk_forward"])

            # Persist valid selection
            updated = mgr.update_schedule(enabled=True, jobs=["vol_surface", "sec_nlp", "tail_risk"])
            self.assertTrue(updated["enabled"])
            self.assertEqual(updated["jobs"], ["vol_surface", "sec_nlp", "tail_risk"])

            # Slot matching: Tue 15:20 ET is inside 15:15 slot; Sat 10:00 ET is weekend (None)
            tue_1520 = dt.datetime(2026, 12, 22, 15, 20, tzinfo=ny)
            sat_1000 = dt.datetime(2026, 12, 26, 10, 0, tzinfo=ny)
            self.assertEqual(mgr.active_session_slot(tue_1520), ("2026-12-22@15:15", "15:15"))
            self.assertIsNone(mgr.active_session_slot(sat_1000))

            # Due run at 15:15 dispatches vol_surface, sec_nlp (use_llm=True L4 default), tail_risk once (idempotent)
            dispatched = []
            with patch.object(
                mgr,
                "run_pipeline",
                side_effect=lambda **kw: dispatched.append(kw) or {"state": "running"},
            ):
                p1 = mgr.run_scheduled_slot_if_due(now=tue_1520, daemon=False)
                p2 = mgr.run_scheduled_slot_if_due(now=tue_1520, daemon=False)
            self.assertIsNotNone(p1)
            self.assertIsNone(p2)  # idempotent within same slot
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0]["job_types"], ["vol_surface", "sec_nlp", "tail_risk"])
            self.assertEqual(dispatched[0]["options_by_job"]["sec_nlp"], {"use_llm": True})
            self.assertEqual(dispatched[0]["trigger"], "session_schedule")

    def test_sec_nlp_defaults_to_l4_deeper_ai_review_with_t4_opt_out(self):
        self.assertEqual(colab_jobs.JOB_SPEC["sec_nlp"]["default_accelerator"], "L4")
        with tempfile.TemporaryDirectory() as td:
            mgr = colab_jobs.ColabJobManager(
                cache_dir=td,
                config_loader=lambda: colab_jobs.ColabMCPConfig(mode="stdio"),
                client_factory=lambda cfg: type(
                    "FakeClient",
                    (),
                    {"execute_python_script_sync": lambda self, *a, **kw: {"ok": False, "error": "stop"}},
                )(),
            )
            rec_default = mgr.submit_job("sec_nlp", daemon=False)
            self.assertEqual(rec_default["accelerator"], "L4")
            rec_fast = mgr.submit_job("sec_nlp", options={"use_llm": False}, daemon=False)
            self.assertEqual(rec_fast["accelerator"], "T4")

    def test_deep_research_auto_injection_news_digest_and_review_backtest_evidence(self):
        nd_payload = {
            "schema_version": "2.0",
            "generated_at_utc": "2026-12-22T22:00:00Z",
            "model_used": "google/gemma-4-26b-a4b-it",
            "universe_size": 500,
            "lookback_hours": 24,
            "tickers": {
                "UMAC": {
                    "finbert_sentiment": 0.4,
                    "sentiment_score": 0.65,
                    "headline_count": 3,
                    "catalyst_type": "earnings",
                    "earnings_call_tone": "confident",
                    "one_line_summary": "Strong defense drone backlog.",
                    "llm_reviewed": True,
                },
                "UNRELATED": {
                    "finbert_sentiment": -0.5,
                    "sentiment_score": -0.5,
                    "headline_count": 2,
                    "one_line_summary": "Should not enter held/watched DATA_PACKET.",
                    "llm_reviewed": False,
                },
            },
        }
        ssot = {
            "mutable_state": {
                "portfolio_snapshot": [{"ticker": "UMAC", "shares": 100, "wac": 10.0}],
                "watched_tickers": [],
                "unallocated_cash_eur": 1000.0,
                "exchange_rate": 1.07,
            }
        }
        live_state = {
            "status": "OPEN",
            "tickers": [{"ticker": "UMAC", "price": 12.0, "price_validity": "LIVE", "freshness": "FRESH"}],
        }
        with (
            patch("analytics_engine.load_colab_artifact", side_effect=lambda t: nd_payload if t == "news_digest" else None),
            patch("analytics_engine.get_artifact_status", return_value={"freshness": {"fresh": True, "stale": False, "age_hours": 0.5}}),
        ):
            ev = ANALYTICS_ENGINE.evaluate(live_state, ssot)
        self.assertTrue(ev["colab_news_digest"]["loaded"])
        self.assertEqual(ev["colab_news_digest"]["matched_tickers"], 1)
        self.assertEqual(ev["positions"][0]["news_digest"]["earnings_call_tone"], "confident")
        self.assertNotIn("UNRELATED", json.dumps(ev))

        # Review Engine evidence automatically embeds cached GPU walk-forward backtest
        wf_art = {
            "generated_at_utc": "2026-12-22T23:00:00Z",
            "folds": 6,
            "universe_count": 10,
            "friction_hurdle_pct": 0.85,
            "baseline_metrics": {"sharpe_ratio": 0.5},
            "candidate_metrics": {"sharpe_ratio": 1.1},
            "stability_score": 0.83,
            "statistical_validation": {"grid_size": 180, "deflated_sharpe_prob": 0.72, "bootstrap_p_value": 0.04},
            "proposed_rule_deltas": [],
        }
        with patch.object(web_server, "load_colab_artifact", side_effect=lambda t: wf_art if t == "backtest_evidence" else None):
            rev_ev = web_server._build_review_evidence(limit=5)
        self.assertTrue(rev_ev["gpu_walk_forward_backtest"]["loaded"])
        self.assertEqual(rev_ev["gpu_walk_forward_backtest"]["statistical_validation"]["grid_size"], 180)


if __name__ == "__main__":
    unittest.main()
