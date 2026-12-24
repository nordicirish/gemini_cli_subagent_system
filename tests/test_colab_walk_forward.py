"""
Stage M4 Unit & Integration Tests for Walk-Forward Strategy Backtester (#2),
Read-Only `read_colab_quant_signals` Council Tool, and Protocol 06 Evidence Pack:
- Causal simulation zero-lookahead invariant (mutating future bar t+1 never alters signal at bar t)
- Round-trip friction hurdle invariant (higher friction strictly <= return)
- Chronological walk-forward sweep -> strict Schema v2.0 `backtest_evidence` (`protocol_06_read_only=True`)
- `tools.read_colab_quant_signals` strictly READ classification, role permissions & ticker filter
"""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import colab_calibration
from colab_workers import walk_forward_worker
import tool_registry
import tools


def _make_trend_ohlcv(n_bars: int = 320, seed: int = 99) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-02", periods=n_bars, freq="B")
    rets = rng.normal(0.0012, 0.014, n_bars)
    closes = 100.0 * np.cumprod(1.0 + rets)
    vols = rng.integers(800_000, 2_500_000, size=n_bars).astype(float)
    # Inject periodic high-rVol breakout days so signals fire realistically
    for idx in range(30, n_bars, 25):
        vols[idx] *= 2.2
        closes[idx:] *= 1.01
    return pd.DataFrame({"Close": closes, "Volume": vols}, index=dates)


class TestWalkForwardWorkerAndTool(unittest.TestCase):
    def test_zero_lookahead_and_friction_hurdle_invariants(self):
        df = _make_trend_ohlcv(120, seed=11)
        params = walk_forward_worker.BASELINE_RULE_PARAMS

        sig_orig = walk_forward_worker.compute_signal_series(df, params)
        # Mutate future closing prices at and after cutoff=60; signals strictly before 60 must be identical
        df_mut = df.copy()
        df_mut.iloc[60:, df_mut.columns.get_loc("Close")] *= 0.5
        df_mut.iloc[60:, df_mut.columns.get_loc("Volume")] *= 3.0
        sig_mut = walk_forward_worker.compute_signal_series(df_mut, params)
        self.assertTrue(np.array_equal(sig_orig[:60], sig_mut[:60]), "Future bar mutation altered past signal!")

        # Friction hurdle monotonicity: 2.0% hurdle <= 0.25% hurdle total compounded return
        r_low, _ = walk_forward_worker.simulate_strategy_returns(df, params, friction_hurdle_pct=0.25)
        r_high, _ = walk_forward_worker.simulate_strategy_returns(df, params, friction_hurdle_pct=2.00)
        eq_low = float(np.prod(1.0 + r_low))
        eq_high = float(np.prod(1.0 + r_high))
        self.assertLessEqual(eq_high, eq_low + 1e-12)

    def test_run_walk_forward_job_produces_valid_protocol06_evidence_pack(self):
        histories = {
            "NVDA": _make_trend_ohlcv(300, seed=1),
            "MSFT": _make_trend_ohlcv(300, seed=2),
            "SPY": _make_trend_ohlcv(300, seed=3),
        }
        payload = walk_forward_worker.run_walk_forward_job(
            {"symbols": ["NVDA", "MSFT"], "options": {"lookback_years": 3}},
            history_fetcher=lambda _syms, _yrs: histories,
        )
        validated = colab_calibration.validate_backtest_evidence_artifact(payload)
        self.assertEqual(validated["schema_version"], "2.0")
        self.assertTrue(validated["protocol_06_read_only"])
        self.assertGreaterEqual(validated["folds"], 2)
        self.assertEqual(validated["universe_count"], 3)
        self.assertAlmostEqual(
            validated["friction_hurdle_pct"],
            walk_forward_worker._default_us_friction_pct(),
            places=2,
        )
        self.assertGreaterEqual(validated["stability_score"], 0.0)
        self.assertLessEqual(validated["stability_score"], 1.0)
        self.assertIn("modal_evaluation", validated)
        self.assertIn("proposal_gate", validated)
        self.assertIn("methodology", validated)

    def test_oos_trade_attribution_excludes_in_sample_and_cross_boundary_trades(self):
        # Construct deterministic close/volume series with 4 known trades:
        # 1) Strictly in-sample trade (entry=22, exit=26): winner (must NOT contaminate OOS!)
        # 2) Cross-boundary trade (entry=36 < start_idx=40, exit=44): winner (must be excluded from OOS!)
        # 3) OOS trade #1 (entry=48, exit=52): winner
        # 4) OOS trade #2 (entry=60, exit=63): loser
        n_bars = 80
        dates = pd.date_range("2025-01-02", periods=n_bars, freq="B")
        closes = np.full(n_bars, 100.0, dtype=float)
        vols = np.full(n_bars, 1_000_000.0, dtype=float)

        params = {
            "trailing_stop_vwap_ext_pct": 1.0,  # exit if drawdown from peak >= 1.5% or close < ema20 * 0.99
            "rvol_breakout_min": 1.8,
            "rsi_overbought_gate": 99.0,
        }
        # Trade 1 (strictly in-sample): signal at bar 21 -> entry at bar 22, exit at bar 26
        closes[21] = 102.0
        vols[21] = 3_000_000.0
        closes[22:25] = [104.0, 108.0, 112.0]
        closes[25] = 98.0   # drawdown from 112 > 1.5% -> exit signal at 25, closed at bar 26
        closes[26:35] = 98.0

        # Trade 2 (cross-boundary, entry at bar 36 < start_idx=40, exit at bar 44 inside OOS):
        closes[35] = 104.0  # strictly above EMA20 (~99)
        vols[35] = 3_500_000.0
        closes[36:43] = [105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 112.0]
        closes[43] = 98.0   # exit signal at 43 -> closed at bar 44
        closes[44:47] = 98.0

        # Trade 3 (strictly OOS, entry at bar 48, exit at bar 52): winner
        closes[47] = 105.0
        vols[47] = 4_000_000.0
        closes[48:51] = [107.0, 110.0, 114.0]
        closes[51] = 108.0  # >1.5% off peak 114 -> exit signal at 51, closed at bar 52 (>105 -> net winner)
        closes[52:59] = 100.0

        # Trade 4 (strictly OOS, entry at bar 60, exit at bar 62): loser
        closes[59] = 106.0
        vols[59] = 4_500_000.0
        closes[60] = 106.0
        closes[61] = 95.0   # sharp drop triggers exit signal at 61 -> closed at bar 62 (net loser)
        closes[62:] = 95.0

        df = pd.DataFrame({"Close": closes, "Volume": vols}, index=dates)
        _, all_trades = walk_forward_worker.simulate_strategy_with_trades(df, params, friction_hurdle_pct=0.0)
        in_sample_trades = [t for t in all_trades if t["entry_idx"] < 40]
        cross_boundary = [t for t in all_trades if t["entry_idx"] < 40 and t["exit_idx"] >= 40]
        oos_trades_expected = [t for t in all_trades if 40 <= t["entry_idx"] < 75]
        self.assertGreaterEqual(len(in_sample_trades), 2)
        self.assertEqual(len(cross_boundary), 1)
        self.assertEqual(len(oos_trades_expected), 2)

        _, attributed_trades, oos_metrics = walk_forward_worker._evaluate_params_across_slice(
            {"TEST": df}, 40, 75, params, default_friction_pct=0.0
        )
        # Only trades opened inside [40, 75) are attributed to OOS — never in-sample or cross-boundary trades.
        self.assertEqual(len(attributed_trades), len(oos_trades_expected))
        expected_rets = [t["return"] for t in oos_trades_expected]
        self.assertEqual(attributed_trades, expected_rets)

        # Verify exact OOS hit rate and profit factor from attributed OOS trades only.
        wins = [r for r in expected_rets if r > 0]
        losses = [-r for r in expected_rets if r <= 0]
        self.assertEqual((len(wins), len(losses)), (1, 1))
        expected_hit = round((len(wins) / len(expected_rets)) * 100.0, 2)
        expected_pf = round(sum(wins) / sum(losses), 4)
        self.assertAlmostEqual(oos_metrics["hit_rate_pct"], expected_hit, places=2)
        self.assertAlmostEqual(oos_metrics["profit_factor"], expected_pf, places=4)

    def test_modal_evaluation_uses_untouched_chronological_holdout_and_handles_splits(self):
        # 1) Unadjusted OHLC with 2:1 split on a flat economic price series -> zero return, zero drawdown.
        dates = pd.date_range("2025-01-02", periods=60, freq="B")
        raw_close = np.array([100.0] * 30 + [50.0] * 30, dtype=float)
        splits = np.zeros(60, dtype=float)
        splits[30] = 2.0
        vols = np.full(60, 1_000_000.0, dtype=float)
        df_unadjusted_split = pd.DataFrame(
            {"Open": raw_close, "High": raw_close, "Low": raw_close, "Close": raw_close, "Stock Splits": splits, "Volume": vols},
            index=dates,
        )
        adj_unadjusted = walk_forward_worker._adjusted_close_series(df_unadjusted_split)
        self.assertTrue(np.allclose(adj_unadjusted, 50.0))
        rets_u, _ = walk_forward_worker.simulate_strategy_returns(
            df_unadjusted_split, walk_forward_worker.BASELINE_RULE_PARAMS, friction_hurdle_pct=0.0
        )
        metrics_u = walk_forward_worker.compute_performance_metrics(rets_u, [])
        self.assertTrue(np.allclose(rets_u, 0.0))
        self.assertEqual(metrics_u["max_drawdown_pct"], 0.0)
        self.assertEqual(metrics_u["sharpe_ratio"], 0.0)

        # 2) Already-adjusted OHLC with Stock Splits=2.0 (yfinance auto_adjust=True shape, no Adj Close):
        #    MUST NOT be adjusted a second time!
        already_adj_close = np.full(60, 50.0, dtype=float)
        df_already_adj_split = pd.DataFrame(
            {
                "Open": already_adj_close,
                "High": already_adj_close,
                "Low": already_adj_close,
                "Close": already_adj_close,
                "Stock Splits": splits,
                "Volume": vols,
            },
            index=dates,
        )
        adj_already = walk_forward_worker._adjusted_close_series(df_already_adj_split)
        self.assertTrue(np.allclose(adj_already, 50.0))
        rets_a, _ = walk_forward_worker.simulate_strategy_returns(
            df_already_adj_split, walk_forward_worker.BASELINE_RULE_PARAMS, friction_hurdle_pct=0.0
        )
        metrics_a = walk_forward_worker.compute_performance_metrics(rets_a, [])
        self.assertTrue(np.allclose(rets_a, 0.0))
        self.assertEqual(metrics_a["max_drawdown_pct"], 0.0)

        # Reverse split (1:4, ratio=0.25): unadjusted adjusts 10->40 to flat 40; already-adjusted stays flat 40.
        rev_splits = np.zeros(60, dtype=float)
        rev_splits[30] = 0.25
        df_rev_unadj = pd.DataFrame(
            {"Close": np.array([10.0] * 30 + [40.0] * 30), "Stock Splits": rev_splits, "Volume": vols},
            index=dates,
        )
        df_rev_adj = pd.DataFrame(
            {"Close": np.full(60, 40.0), "Stock Splits": rev_splits, "Volume": vols},
            index=dates,
        )
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(df_rev_unadj), 40.0))
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(df_rev_adj), 40.0))

        # 3) Dividend-adjusted data where provider supplies Adj Close (ex-dividend drop in raw Close,
        #    flat total-return Adj Close): uses Adj Close and creates zero artificial loss or drawdown.
        div_raw_close = np.array([100.0] * 30 + [96.0] * 30, dtype=float)
        div_adj_close = np.full(60, 96.0, dtype=float)
        df_div = pd.DataFrame(
            {"Close": div_raw_close, "Adj Close": div_adj_close, "Stock Splits": splits, "Volume": vols},
            index=dates,
        )
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(df_div), 96.0))
        rets_d, _ = walk_forward_worker.simulate_strategy_returns(
            df_div, walk_forward_worker.BASELINE_RULE_PARAMS, friction_hurdle_pct=0.0
        )
        self.assertTrue(np.allclose(rets_d, 0.0))
        self.assertEqual(walk_forward_worker.compute_performance_metrics(rets_d, [])["max_drawdown_pct"], 0.0)

        # 4) Actual data shape produced by _yfinance_walk_forward_fetcher (auto_adjust=False with Adj Close):
        #    verify both multi-ticker MultiIndex and single-ticker MultiIndex/flat outputs preserve Adj Close.
        calls = []
        multi_cols = pd.MultiIndex.from_product(
            [["NVDA", "SPY"], ["Open", "High", "Low", "Close", "Adj Close", "Volume"]]
        )
        nvda_vals = np.column_stack([raw_close, raw_close, raw_close, raw_close, np.full(60, 50.0), vols])
        spy_vals = np.column_stack([div_raw_close, div_raw_close, div_raw_close, div_raw_close, div_adj_close, vols])
        multi_df = pd.DataFrame(np.hstack([nvda_vals, spy_vals]), index=dates, columns=multi_cols)

        def _fake_download(chunk, **kwargs):
            calls.append((list(chunk), dict(kwargs)))
            if len(chunk) == 1:
                single_cols = pd.MultiIndex.from_product(
                    [[chunk[0]], ["Open", "High", "Low", "Close", "Adj Close", "Volume"]]
                )
                return pd.DataFrame(nvda_vals, index=dates, columns=single_cols)
            return multi_df

        fake_yf = type("FakeYF", (), {"download": staticmethod(_fake_download)})()
        with patch.dict(sys.modules, {"yfinance": fake_yf}):
            fetched_multi = walk_forward_worker._yfinance_walk_forward_fetcher(["NVDA", "SPY"], lookback_years=3)
            fetched_single = walk_forward_worker._yfinance_walk_forward_fetcher(["NVDA"], lookback_years=3)

        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0][1]["auto_adjust"])
        self.assertFalse(calls[1][1]["auto_adjust"])
        self.assertIn("Adj Close", fetched_multi["NVDA"].columns)
        self.assertIn("Adj Close", fetched_single["NVDA"].columns)
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(fetched_multi["NVDA"]), 50.0))
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(fetched_multi["SPY"]), 96.0))
        self.assertTrue(np.allclose(walk_forward_worker._adjusted_close_series(fetched_single["NVDA"]), 50.0))

        # 5) Modal holdout fold is strictly after selection folds (non-overlapping chronological separation)
        #    and holdout_bars equals modal statistical_validation.oos_observations.
        histories = {
            "NVDA": _make_trend_ohlcv(300, seed=1),
            "MSFT": _make_trend_ohlcv(300, seed=2),
            "SPY": _make_trend_ohlcv(300, seed=3),
        }
        payload = walk_forward_worker.run_walk_forward_sweep(
            histories, folds=4, prefer_gpu=False, gpu_grid=False, bootstrap_trials=200
        )
        modal_ev = payload["modal_evaluation"]
        self.assertEqual(modal_ev["evaluation_scope"], "untouched_final_holdout_oos")
        self.assertGreater(modal_ev["holdout_bars"], 0)
        self.assertEqual(modal_ev["holdout_bars"], modal_ev["statistical_validation"]["oos_observations"])
        self.assertEqual(payload["folds"], 4)  # 3 selection folds + 1 untouched chronological holdout
        self.assertEqual(payload["methodology"]["oos_trade_attribution_rule"], "entry_idx_strictly_within_oos_slice")
        self.assertEqual(payload["methodology"]["candidate_evaluation_scope"], "stitched_rolling_adaptive_oos")
        self.assertEqual(payload["methodology"]["modal_evaluation_scope"], "untouched_final_holdout_oos")
        self.assertEqual(
            payload["methodology"]["price_adjustment"],
            "adj_close_primary_with_verified_split_fallback",
        )

        # 6) Short dataset unable to produce >= 30 holdout bars returns evidence with proposals suppressed.
        short_histories = {
            "NVDA": _make_trend_ohlcv(160, seed=1),
            "MSFT": _make_trend_ohlcv(160, seed=2),
        }
        short_payload = walk_forward_worker.run_walk_forward_sweep(
            short_histories, folds=6, prefer_gpu=False, gpu_grid=False, bootstrap_trials=200
        )
        self.assertLess(short_payload["modal_evaluation"]["holdout_bars"], 30)
        self.assertEqual(
            short_payload["modal_evaluation"]["holdout_bars"],
            short_payload["modal_evaluation"]["statistical_validation"]["oos_observations"],
        )
        self.assertFalse(short_payload["proposal_gate"]["eligible"])
        self.assertEqual(short_payload["proposed_rule_deltas"], [])
        self.assertIn("modal_holdout_insufficient_bars", short_payload["proposal_gate"]["reasons"])
        self.assertIn("modal_holdout_insufficient_oos_observations", short_payload["proposal_gate"]["reasons"])

    def test_read_colab_quant_signals_tool_is_strictly_read_only_and_filters(self):
        tool_spec = tool_registry.GLOBAL_TOOL_REGISTRY.get("read_colab_quant_signals")
        self.assertIsNotNone(tool_spec)
        self.assertEqual(tool_spec.classification, "READ")
        self.assertFalse(tool_spec.affects_financial_state)
        self.assertIn("Bullish Advocate", tool_spec.allowed_roles)
        self.assertIn("Architecture Agent", tool_spec.allowed_roles)

        with tempfile.TemporaryDirectory() as td:
            colab_calibration.import_colab_artifact(
                "vol_surface",
                {
                    "schema_version": "2.0",
                    "generated_at_utc": "2026-11-26T20:00:00Z",
                    "tickers": {
                        "NVDA": {"vanna_exposure": 12.0, "dealer_flow_regime": "VANNA_TAILWIND"},
                        "PLTR": {"vanna_exposure": -4.0, "dealer_flow_regime": "CHARM_BLEED"},
                    },
                },
                cache_dir=td,
            )
            raw = tools.read_colab_quant_signals(artifact_type="vol_surface", ticker="NVDA", cache_dir=td)
            parsed = json.loads(raw)
            self.assertEqual(parsed["source"], "colab_cache_read_only")
            self.assertEqual(parsed["ticker_filter"], "NVDA")
            self.assertTrue(parsed["artifacts"]["vol_surface"]["loaded"])
            self.assertEqual(list(parsed["artifacts"]["vol_surface"]["data"]["tickers"].keys()), ["NVDA"])

    def test_non_improving_candidates_suppress_proposed_rule_deltas(self):
        base_metrics = {
            "sharpe_ratio": 0.8144,
            "sortino_ratio": 1.15,
            "max_drawdown_pct": -4.5759,
            "hit_rate_pct": 48.8189,
            "profit_factor": 1.25,
        }
        sample_delta = {
            "rule_id": "ENH_104",
            "parameter": "trailing_stop_vwap_ext_pct",
            "current_value": 2.0,
            "proposed_value": 1.5,
            "rationale": "Test delta.",
        }
        passing_stat_val = {
            "grid_size": 24,
            "oos_observations": 120,
            "block_size": 5,
            "sharpe_scale": "daily_sample_ddof1",
            "deflated_sharpe_prob": 0.97,
            "bootstrap_p_value": 0.02,
            "bootstrap_sharpe_ci95": [0.95, 1.55],
            "bootstrap_delta_sharpe_ci95": [0.12, 0.78],
            "bootstrap_trials": 500,
            "device_used": "cpu",
        }
        passing_modal_stat_val = {
            **passing_stat_val,
            "oos_observations": 100,
        }
        passing_modal_eval = {
            "evaluation_scope": "untouched_final_holdout_oos",
            "holdout_bars": 100,
            "modal_params": {"trailing_stop_vwap_ext_pct": 1.5, "rvol_breakout_min": 1.5, "rsi_overbought_gate": 75.0},
            "baseline_metrics": base_metrics,
            "modal_metrics": {
                "sharpe_ratio": 1.20,
                "sortino_ratio": 1.65,
                "max_drawdown_pct": -4.10,
                "hit_rate_pct": 55.0,
                "profit_factor": 1.55,
            },
            "statistical_validation": passing_modal_stat_val,
        }
        base_pack = {
            "schema_version": "2.0",
            "generated_at_utc": "2026-11-27T14:51:04Z",
            "source": "google_colab_mcp",
            "protocol_06_read_only": True,
            "folds": 6,
            "universe_count": 9,
            "friction_hurdle_pct": 0.85,
            "stability_score": 0.5,
            "baseline_metrics": base_metrics,
            "proposed_rule_deltas": [sample_delta],
        }

        # 1. Worsening candidate OOS Sharpe (0.81 -> 0.69) suppresses deltas on validation and disk load
        worse_pack = {
            **base_pack,
            "candidate_metrics": {
                "sharpe_ratio": 0.686,
                "sortino_ratio": 0.92,
                "max_drawdown_pct": -4.9273,
                "hit_rate_pct": 47.0284,
                "profit_factor": 1.10,
            },
            "statistical_validation": passing_stat_val,
        }
        self.assertEqual(colab_calibration.validate_backtest_evidence_artifact(worse_pack)["proposed_rule_deltas"], [])
        with tempfile.TemporaryDirectory() as td:
            p = colab_calibration.get_artifact_cache_path("backtest_evidence", cache_dir=td)
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(worse_pack, fh)
            loaded = colab_calibration.load_colab_artifact("backtest_evidence", cache_dir=td)
            self.assertEqual(loaded["proposed_rule_deltas"], [])

        # 2. Better Sharpe but >1.0% worse MaxDD also suppresses deltas
        bad_dd_pack = {
            **base_pack,
            "candidate_metrics": {
                "sharpe_ratio": 1.15,
                "sortino_ratio": 1.60,
                "max_drawdown_pct": -7.50,
                "hit_rate_pct": 54.0,
                "profit_factor": 1.55,
            },
            "statistical_validation": passing_stat_val,
        }
        self.assertEqual(colab_calibration.validate_backtest_evidence_artifact(bad_dd_pack)["proposed_rule_deltas"], [])

        # 3. Missing statistical_validation fails closed and suppresses deltas (cannot bypass statistical gate)
        good_cand = {
            "sharpe_ratio": 1.25,
            "sortino_ratio": 1.75,
            "max_drawdown_pct": -4.20,
            "hit_rate_pct": 56.0,
            "profit_factor": 1.65,
        }
        no_stats_pack = {**base_pack, "candidate_metrics": good_cand}
        no_stats_val = colab_calibration.validate_backtest_evidence_artifact(no_stats_pack)
        self.assertEqual(no_stats_val["proposed_rule_deltas"], [])
        self.assertFalse(no_stats_val["proposal_gate"]["eligible"])

        # 4. Inconclusive DSR / bootstrap p-value suppresses deltas even when point-estimate Sharpe improves
        weak_stats_pack = {
            **base_pack,
            "candidate_metrics": good_cand,
            "statistical_validation": {**passing_stat_val, "deflated_sharpe_prob": 0.72, "bootstrap_p_value": 0.14},
        }
        weak_val = colab_calibration.validate_backtest_evidence_artifact(weak_stats_pack)
        self.assertEqual(weak_val["proposed_rule_deltas"], [])
        self.assertFalse(weak_val["proposal_gate"]["eligible"])

        # 5. Failing modal holdout suppresses deltas even when stitched adaptive OOS passes
        bad_modal_pack = {
            **base_pack,
            "candidate_metrics": good_cand,
            "statistical_validation": passing_stat_val,
            "modal_evaluation": {
                **passing_modal_eval,
                "modal_metrics": {**passing_modal_eval["modal_metrics"], "sharpe_ratio": 0.50},
            },
        }
        bad_modal_val = colab_calibration.validate_backtest_evidence_artifact(bad_modal_pack)
        self.assertEqual(bad_modal_val["proposed_rule_deltas"], [])
        self.assertFalse(bad_modal_val["proposal_gate"]["eligible"])

        # 6. Passing economic + stability + statistical validation + modal holdout preserves deltas
        good_pack = {
            **base_pack,
            "candidate_metrics": good_cand,
            "statistical_validation": passing_stat_val,
            "modal_evaluation": passing_modal_eval,
        }
        good_val = colab_calibration.validate_backtest_evidence_artifact(good_pack)
        self.assertEqual(len(good_val["proposed_rule_deltas"]), 1)
        self.assertTrue(good_val["proposal_gate"]["eligible"])

    def test_proposal_gate_requires_oos_observations_and_independent_modal_holdout(self):
        base_metrics = {
            "sharpe_ratio": 0.80,
            "sortino_ratio": 1.15,
            "max_drawdown_pct": -4.50,
            "hit_rate_pct": 49.0,
            "profit_factor": 1.25,
        }
        cand_metrics = {
            "sharpe_ratio": 1.30,
            "sortino_ratio": 1.80,
            "max_drawdown_pct": -4.10,
            "hit_rate_pct": 56.0,
            "profit_factor": 1.65,
        }
        sample_delta = {
            "rule_id": "ENH_104",
            "parameter": "trailing_stop_vwap_ext_pct",
            "current_value": 2.0,
            "proposed_value": 1.5,
            "rationale": "Test delta.",
        }
        valid_stitched_sv = {
            "device_used": "cpu",
            "grid_size": 24,
            "oos_observations": 30,
            "block_size": 5,
            "sharpe_scale": "daily_sample_ddof1",
            "deflated_sharpe_prob": 0.96,
            "bootstrap_p_value": 0.03,
            "bootstrap_sharpe_ci95": [0.95, 1.60],
            "bootstrap_delta_sharpe_ci95": [0.10, 0.80],
            "bootstrap_trials": 500,
        }
        valid_modal_sv = {**valid_stitched_sv, "oos_observations": 30}
        valid_modal = {
            "evaluation_scope": "untouched_final_holdout_oos",
            "holdout_bars": 30,
            "modal_params": {"trailing_stop_vwap_ext_pct": 1.5, "rvol_breakout_min": 1.5, "rsi_overbought_gate": 75.0},
            "baseline_metrics": base_metrics,
            "modal_metrics": {**cand_metrics, "sharpe_ratio": 1.18},
            "statistical_validation": valid_modal_sv,
        }
        valid_pack = {
            "schema_version": "2.0",
            "generated_at_utc": "2026-12-25T10:00:00Z",
            "source": "google_colab_mcp",
            "protocol_06_read_only": True,
            "folds": 6,
            "universe_count": 9,
            "friction_hurdle_pct": 0.85,
            "stability_score": 0.75,
            "baseline_metrics": base_metrics,
            "candidate_metrics": cand_metrics,
            "statistical_validation": valid_stitched_sv,
            "modal_evaluation": valid_modal,
            "proposed_rule_deltas": [sample_delta],
        }

        def _assert_cached_and_imported_suppressed(pack, expected_reason):
            validated = colab_calibration.validate_backtest_evidence_artifact(pack)
            self.assertFalse(validated["proposal_gate"]["eligible"])
            self.assertEqual(validated["proposed_rule_deltas"], [])
            self.assertIn(expected_reason, validated["proposal_gate"]["reasons"])
            with tempfile.TemporaryDirectory() as td:
                p = colab_calibration.get_artifact_cache_path("backtest_evidence", cache_dir=td)
                # Write even with a forged eligible=True proposal_gate to verify fail-closed reload.
                forged = {**pack, "proposal_gate": {"eligible": True, "reasons": []}}
                with open(p, "w", encoding="utf-8") as fh:
                    json.dump(forged, fh)
                loaded = colab_calibration.load_colab_artifact("backtest_evidence", cache_dir=td)
                self.assertIsNotNone(loaded)
                self.assertFalse(loaded["proposal_gate"]["eligible"])
                self.assertEqual(loaded["proposed_rule_deltas"], [])
                self.assertIn(expected_reason, loaded["proposal_gate"]["reasons"])

        # A. Boundary valid case (oos_observations == 30, holdout_bars == 30) qualifies directly,
        #    through import validation, and through disk cache reload.
        direct_ok = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=valid_modal
        )
        self.assertTrue(direct_ok["eligible"])
        self.assertEqual(direct_ok["reasons"], [])
        val_ok = colab_calibration.validate_backtest_evidence_artifact(valid_pack)
        self.assertTrue(val_ok["proposal_gate"]["eligible"])
        self.assertEqual(len(val_ok["proposed_rule_deltas"]), 1)
        with tempfile.TemporaryDirectory() as td:
            colab_calibration.import_colab_artifact("backtest_evidence", valid_pack, cache_dir=td)
            reloaded_ok = colab_calibration.load_colab_artifact("backtest_evidence", cache_dir=td)
            self.assertTrue(reloaded_ok["proposal_gate"]["eligible"])
            self.assertEqual(len(reloaded_ok["proposed_rule_deltas"]), 1)

        # B. Mandatory oos_observations checks (stitched AND modal holdout): missing, null, invalid, sub-30.
        stitched_no_obs = {k: v for k, v in valid_stitched_sv.items() if k != "oos_observations"}
        g_missing_obs = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=stitched_no_obs, modal_evaluation=valid_modal
        )
        self.assertFalse(g_missing_obs["eligible"])
        self.assertIn("stitched_missing_oos_observations", g_missing_obs["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "statistical_validation": stitched_no_obs},
            "stitched_missing_oos_observations",
        )

        stitched_null_obs = {**valid_stitched_sv, "oos_observations": None}
        g_null_obs = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=stitched_null_obs, modal_evaluation=valid_modal
        )
        self.assertFalse(g_null_obs["eligible"])
        self.assertIn("stitched_missing_oos_observations", g_null_obs["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "statistical_validation": stitched_null_obs},
            "stitched_missing_oos_observations",
        )

        for bad_obs in ("30", True, 30.5, -1):
            g_bad = walk_forward_worker.evaluate_proposal_gate(
                base_metrics,
                cand_metrics,
                0.75,
                statistical_validation={**valid_stitched_sv, "oos_observations": bad_obs},
                modal_evaluation=valid_modal,
            )
            self.assertFalse(g_bad["eligible"])
            self.assertIn("stitched_invalid_oos_observations", g_bad["reasons"])
            with self.assertRaises(ValueError):
                colab_calibration.validate_backtest_evidence_artifact(
                    {**valid_pack, "statistical_validation": {**valid_stitched_sv, "oos_observations": bad_obs}}
                )

        g_sub30 = walk_forward_worker.evaluate_proposal_gate(
            base_metrics,
            cand_metrics,
            0.75,
            statistical_validation={**valid_stitched_sv, "oos_observations": 29},
            modal_evaluation=valid_modal,
        )
        self.assertFalse(g_sub30["eligible"])
        self.assertIn("stitched_insufficient_oos_observations", g_sub30["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "statistical_validation": {**valid_stitched_sv, "oos_observations": 29}},
            "stitched_insufficient_oos_observations",
        )

        # Modal holdout oos_observations missing / sub-30 also fails closed.
        modal_no_obs = {**valid_modal, "statistical_validation": {k: v for k, v in valid_modal_sv.items() if k != "oos_observations"}}
        g_modal_no_obs = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=modal_no_obs
        )
        self.assertFalse(g_modal_no_obs["eligible"])
        self.assertIn("modal_holdout_missing_oos_observations", g_modal_no_obs["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "modal_evaluation": modal_no_obs},
            "modal_holdout_missing_oos_observations",
        )

        # C. Mandatory independent modal holdout evidence checks.
        # 1. Missing modal_evaluation suppresses proposals (direct, import, cache).
        g_no_modal = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=None
        )
        self.assertFalse(g_no_modal["eligible"])
        self.assertIn("modal_evaluation_missing", g_no_modal["reasons"])
        pack_no_modal = {k: v for k, v in valid_pack.items() if k != "modal_evaluation"}
        _assert_cached_and_imported_suppressed(pack_no_modal, "modal_evaluation_missing")

        # 2. Incorrect evaluation_scope suppresses proposals.
        bad_scope_modal = {**valid_modal, "evaluation_scope": "stitched_rolling_adaptive_oos"}
        g_bad_scope = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=bad_scope_modal
        )
        self.assertFalse(g_bad_scope["eligible"])
        self.assertIn("modal_holdout_invalid_scope", g_bad_scope["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "modal_evaluation": bad_scope_modal},
            "modal_holdout_invalid_scope",
        )

        # 3. Zero or insufficient holdout observations suppress proposals.
        for bad_bars in (0, 29):
            short_modal = {
                **valid_modal,
                "holdout_bars": bad_bars,
                "statistical_validation": {**valid_modal_sv, "oos_observations": bad_bars},
            }
            g_short_modal = walk_forward_worker.evaluate_proposal_gate(
                base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=short_modal
            )
            self.assertFalse(g_short_modal["eligible"])
            self.assertIn("modal_holdout_insufficient_bars", g_short_modal["reasons"])
            self.assertIn("modal_holdout_insufficient_oos_observations", g_short_modal["reasons"])
            _assert_cached_and_imported_suppressed(
                {**valid_pack, "modal_evaluation": short_modal},
                "modal_holdout_insufficient_bars",
            )

        # 4. Inconsistent holdout_bars vs modal statistical_validation.oos_observations suppresses proposals.
        mismatch_modal = {
            **valid_modal,
            "holdout_bars": 60,
            "statistical_validation": {**valid_modal_sv, "oos_observations": 45},
        }
        g_mismatch = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=mismatch_modal
        )
        self.assertFalse(g_mismatch["eligible"])
        self.assertIn("modal_holdout_observation_count_mismatch", g_mismatch["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "modal_evaluation": mismatch_modal},
            "modal_holdout_observation_count_mismatch",
        )

        # 5. Missing holdout statistical_validation suppresses proposals.
        modal_no_sv = {k: v for k, v in valid_modal.items() if k != "statistical_validation"}
        g_modal_no_sv = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation=modal_no_sv
        )
        self.assertFalse(g_modal_no_sv["eligible"])
        self.assertIn("modal_holdout_missing_statistical_validation", g_modal_no_sv["reasons"])
        _assert_cached_and_imported_suppressed(
            {**valid_pack, "modal_evaluation": modal_no_sv},
            "modal_holdout_missing_statistical_validation",
        )

        # 6. Malformed modal_evaluation fails closed directly and rejects on import.
        g_malformed_modal = walk_forward_worker.evaluate_proposal_gate(
            base_metrics, cand_metrics, 0.75, statistical_validation=valid_stitched_sv, modal_evaluation="corrupt"
        )
        self.assertFalse(g_malformed_modal["eligible"])
        self.assertIn("modal_evaluation_invalid", g_malformed_modal["reasons"])
        with self.assertRaises(ValueError):
            colab_calibration.validate_backtest_evidence_artifact({**valid_pack, "modal_evaluation": "corrupt"})


if __name__ == "__main__":
    unittest.main()
