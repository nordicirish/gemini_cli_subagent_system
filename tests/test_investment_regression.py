"""
Regression Verification Suite for Financial & Investment Invariance
Governed by Protocol 06 and Stage 1 Section 2.1.
Guarantees zero modifications to investment mandates, Fibonacci formulas,
indicator calculations, and portfolio SSoT structures.
"""

import os
import sys
import json
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import fetch_stocks
import tools


class TestInvestmentRegression(unittest.TestCase):
    def test_fibonacci_forecast_calculation_invariance(self):
        """Verifies Fibonacci extension calculations against standard mathematical benchmarks.

        Uses a fixed price history only, with UMAC isolated from every live cache the forecast
        reads (history and today's session high/low/open). It previously read UMAC from the live
        on-disk cache, and other tests populate the session caches, so the result followed real
        prices (e.g. 40.09 / 40.12 instead of 26.84) and depended on cache contents and test order.
        """
        import pandas as pd
        from unittest.mock import patch

        hist_df = pd.DataFrame(
            {"Open": [25.71], "High": [26.70], "Low": [24.25], "Close": [24.39], "Volume": [100000]},
            index=[pd.Timestamp("2026-06-15 04:00:00+00:00", tz="UTC")],
        )
        # Unrelated UMAC prices in the live cache must not influence the benchmark.
        unrelated_live_history = pd.DataFrame(
            {"Open": [40.0, 55.0], "High": [60.0, 70.0], "Low": [35.0, 50.0], "Close": [58.0, 65.0], "Volume": [1, 1]},
            index=pd.to_datetime(["2026-11-20", "2026-11-21"], utc=True),
        )
        cache = fetch_stocks.cache
        with (
            patch.dict(cache.history, {"UMAC": unrelated_live_history}),
            patch.dict(cache.day_high), patch.dict(cache.day_low), patch.dict(cache.day_open),
            patch.object(fetch_stocks, "last_opened_session_date", return_value=date(2026, 6, 15)),
        ):
            # No live session values for UMAC: anchors come from the fixed history (restored on exit)
            for session_cache in (cache.day_high, cache.day_low, cache.day_open):
                session_cache.pop("UMAC", None)
            res = self._fib_forecast(hist_df)
        self.assertIsNotNone(res)
        self.assertEqual(res.get("mode"), "EXTENSION")
        self.assertAlmostEqual(res.get("pC"), 24.38, places=2)
        self.assertIn("t1_100", res)
        self.assertIn("t2_1618", res)
        self.assertIn("t3_2618", res)
        self.assertAlmostEqual(res["t1_100"], 26.83, places=2)
        self.assertAlmostEqual(res["t2_1618"], 28.34, places=2)
        self.assertAlmostEqual(res["t3_2618"], 30.79, places=2)
        # ENH_255 ceiling: open + 1.25 x ATR. The day already traded at 26.70, so the target is T1 above it.
        self.assertAlmostEqual(res["daily_peak_atr"], 26.26, places=2)
        self.assertAlmostEqual(res["daily_peak_target"], 26.83, places=2)

    def test_no_fib_levels_without_a_live_price_and_todays_range(self):
        """Just after startup only an old stored candle exists; its range must not become today's levels."""
        import pandas as pd
        from unittest.mock import patch

        old = pd.DataFrame(
            {"Open": [8.0], "High": [9.36], "Low": [7.94], "Close": [9.0], "Volume": [1000]},
            index=[pd.Timestamp("2026-11-24 15:00:00+00:00", tz="UTC")],
        )
        cache = fetch_stocks.cache
        with (
            patch.dict(cache.history, {"UMAC": old}),
            patch.dict(cache.day_high), patch.dict(cache.day_low),
            patch.object(fetch_stocks, "last_opened_session_date", return_value=date(2026, 11, 25)),
        ):
            for session_cache in (cache.day_high, cache.day_low):
                session_cache.pop("UMAC", None)
            for price in (0.0, 12.10):  # 12.10: a price arrived before today's high and low
                res = fetch_stocks.calculate_fib_forecast("UMAC", price, None)
                self.assertEqual((res["mode"], res["levels"], res["pB"], res["next_resistance"]), ("NONE", [], 0.0, 0.0))

    def test_last_opened_session_date(self):
        ny = ZoneInfo("America/New_York")
        for now, want in (
            (datetime(2026, 12, 21, 9, 30, tzinfo=ny), date(2026, 12, 21)),  # Monday, at the open
            (datetime(2026, 12, 21, 9, 29, tzinfo=ny), date(2026, 12, 18)),  # before it: Friday
            (datetime(2026, 12, 20, 12, 0, tzinfo=ny), date(2026, 12, 18)),  # Sunday
            (datetime(2026, 12, 25, 12, 0, tzinfo=ny), date(2026, 12, 24)),  # Christmas
        ):
            self.assertEqual(fetch_stocks.last_opened_session_date(now), want)

    def test_exhausted_means_an_outsized_day_not_just_near_the_high(self):
        from unittest.mock import patch

        cache = fetch_stocks.cache
        statuses = []
        for high in (10.60, 11.60):  # ATR 1.00: a normal day, then a range of 1.65 ATR
            with (
                patch.dict(cache.day_high, {"HIBETA": high}), patch.dict(cache.day_low, {"HIBETA": 9.95}),
                patch.dict(cache.day_open, {"HIBETA": 10.00}),
            ):
                res = fetch_stocks.calculate_fib_forecast(
                    "HIBETA", high - 0.02, None, open_price=10.00, atr=1.00, rsi=60, rvol=1.0, vwap=10.20,
                    session_change_pct=5.0, trend="UP",
                )
            statuses.append(res["daily_peak_status"])
            self.assertGreater(res["daily_peak_target"], high)
        self.assertEqual(statuses, ["EXPANDING", "PEAK_EXHAUSTED"])

    def test_avg_dollar_volume_5d_uses_completed_sessions_only(self):
        import pandas as pd
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo

        today = pd.Timestamp(_dt.now(ZoneInfo("America/New_York")).date())
        days = pd.DatetimeIndex([today - pd.Timedelta(days=n) for n in range(6, 0, -1)] + [today])
        df = pd.DataFrame({"Close": [10.0, 10.0, 10.0, 10.0, 10.0, 20.0, 999.0],
                           "Volume": [100_000] * 6 + [9_999_999]}, index=days)
        # The last 5 completed sessions: 4 x $1.0M and 1 x $2.0M -> $1.2M; today's bar is ignored.
        self.assertEqual(fetch_stocks.calculate_avg_dollar_volume_5d("X", hist=df), 1_200_000.0)
        self.assertIsNone(fetch_stocks.calculate_avg_dollar_volume_5d("X", hist=df.iloc[-4:]))
        zero = df.copy()
        zero.iloc[2, zero.columns.get_loc("Volume")] = 0
        self.assertIsNone(fetch_stocks.calculate_avg_dollar_volume_5d("X", hist=zero))

    def test_vwap_over_extension_exhaustion_follows_mandate_40(self):
        """ENH_255 VWAP over-extension = MANDATE_40: > +12.0% above intraday VWAP with RSI > 85."""
        from unittest.mock import patch

        cache = fetch_stocks.cache
        statuses = {}
        # ATR 1.20 keeps every session range under 1.5 ATR, and rVol 2.0 keeps the volume trigger off.
        for low, rsi in ((10.00, 90), (10.00, 84), (10.36, 90), (10.30, 90)):
            with (
                patch.dict(cache.day_high, {"PARA": 11.50}), patch.dict(cache.day_low, {"PARA": low}),
                patch.dict(cache.day_open, {"PARA": low}),
            ):
                res = fetch_stocks.calculate_fib_forecast(
                    "PARA", 11.50, None, open_price=low, atr=1.20, rsi=rsi, rvol=2.0, vwap=low,
                    session_change_pct=10.0, trend="UP",
                )
            self.assertGreaterEqual(11.50, res["t1_100"])
            statuses[(low, rsi)] = res["daily_peak_status"]
        self.assertEqual(statuses[(10.00, 90)], "PEAK_EXHAUSTED")  # +15.0%, RSI 90
        self.assertNotEqual(statuses[(10.00, 84)], "PEAK_EXHAUSTED")  # +15.0%, RSI 84
        self.assertNotEqual(statuses[(10.36, 90)], "PEAK_EXHAUSTED")  # +11.0%, RSI 90 (old 10% trigger)
        self.assertNotEqual(statuses[(10.30, 90)], "PEAK_EXHAUSTED")  # +11.65%, RSI 90

    def test_fibonacci_bearish_pullback_uses_retracement_and_caps_at_hod(self):
        """Red/down sessions must emit Fib retracement resistance capped at HOD, never EXPANDING."""
        import pandas as pd
        from unittest.mock import patch

        hist_df = pd.DataFrame(
            {"Open": [9.45], "High": [9.48], "Low": [8.65], "Close": [8.99], "Volume": [1490000]},
            index=[pd.Timestamp("2026-11-24 15:00:00+00:00", tz="UTC")],
        )
        cache = fetch_stocks.cache
        with (
            patch.dict(cache.history, {"UMAC": hist_df}),
            patch.dict(cache.day_high), patch.dict(cache.day_low), patch.dict(cache.day_open),
            patch.object(fetch_stocks, "last_opened_session_date", return_value=date(2026, 11, 24)),
        ):
            for session_cache in (cache.day_high, cache.day_low, cache.day_open):
                session_cache.pop("UMAC", None)
            res = fetch_stocks.calculate_fib_forecast(
                symbol="UMAC",
                current_price=8.99,
                hist_df=hist_df,
                open_price=9.45,
                atr=1.38,
                rsi=30.3,
                rvol=0.62,
                vwap=8.94,
                session_change_pct=-5.47,
                trend="DOWN",
            )

        self.assertEqual(res["mode"], "RETRACEMENT")
        self.assertEqual(res["daily_peak_status"], "PULLBACK")
        self.assertNotEqual(res["daily_peak_status"], "EXPANDING")
        self.assertAlmostEqual(res["next_resistance"], 9.07, places=2)
        self.assertLessEqual(res["daily_peak_target"], 9.48)
        self.assertAlmostEqual(res["daily_peak_target"], 9.48, places=2)

    def test_fibonacci_below_vwap_weak_rvol_status_and_cap(self):
        """Sub-VWAP weak-rVol sessions must report BELOW_VWAP and cap daily target at HOD."""
        import pandas as pd
        from unittest.mock import patch

        hist_df = pd.DataFrame(
            {"Open": [255.00], "High": [255.56], "Low": [250.53], "Close": [252.48], "Volume": [18590000]},
            index=[pd.Timestamp("2026-11-24 15:00:00+00:00", tz="UTC")],
        )
        cache = fetch_stocks.cache
        with (
            patch.dict(cache.history, {"AMZN": hist_df}),
            patch.dict(cache.day_high), patch.dict(cache.day_low), patch.dict(cache.day_open),
            patch.object(fetch_stocks, "last_opened_session_date", return_value=date(2026, 11, 24)),
        ):
            for session_cache in (cache.day_high, cache.day_low, cache.day_open):
                session_cache.pop("AMZN", None)
            res = fetch_stocks.calculate_fib_forecast(
                symbol="AMZN",
                current_price=252.48,
                hist_df=hist_df,
                open_price=255.00,
                atr=10.00,
                rsi=44.6,
                rvol=0.47,
                vwap=252.78,
                session_change_pct=-1.14,
                trend="FLAT",
            )

        self.assertEqual(res["mode"], "RETRACEMENT")
        self.assertEqual(res["daily_peak_status"], "BELOW_VWAP")
        self.assertLessEqual(res["next_resistance"], 255.56)
        self.assertAlmostEqual(res["next_resistance"], 253.05, delta=0.02)
        self.assertAlmostEqual(res["daily_peak_target"], 255.56, places=2)

    def test_fibonacci_extension_anchor_is_invariant_to_intraday_price_ticks_and_high_rvol_breakout(self):
        """Extension anchors must not drift upward as spot ticks inside the range; high-rVol breakout caps at ATR."""
        import pandas as pd
        from unittest.mock import patch

        hist_df = pd.DataFrame(
            {"Open": [121.00], "High": [125.00], "Low": [120.00], "Close": [123.00], "Volume": [5000000]},
            index=[pd.Timestamp("2026-11-24 15:00:00+00:00", tz="UTC")],
        )
        cache = fetch_stocks.cache
        with (
            patch.dict(cache.history, {"NVDA": hist_df}),
            patch.dict(cache.day_high), patch.dict(cache.day_low), patch.dict(cache.day_open),
            patch.object(fetch_stocks, "last_opened_session_date", return_value=date(2026, 11, 24)),
        ):
            for session_cache in (cache.day_high, cache.day_low, cache.day_open):
                session_cache.pop("NVDA", None)
            tick1 = fetch_stocks.calculate_fib_forecast(
                symbol="NVDA",
                current_price=123.00,
                hist_df=hist_df,
                open_price=121.00,
                atr=6.00,
                rsi=60.0,
                rvol=1.20,
                vwap=122.50,
                session_change_pct=1.65,
                trend="UP",
            )
            tick2 = fetch_stocks.calculate_fib_forecast(
                symbol="NVDA",
                current_price=124.50,
                hist_df=hist_df,
                open_price=121.00,
                atr=6.00,
                rsi=62.0,
                rvol=1.20,
                vwap=122.50,
                session_change_pct=2.89,
                trend="UP",
            )
            breakout = fetch_stocks.calculate_fib_forecast(
                symbol="NVDA",
                current_price=125.00,
                hist_df=hist_df,
                open_price=121.00,
                atr=6.00,
                rsi=64.0,
                rvol=1.85,
                vwap=122.50,
                session_change_pct=3.30,
                trend="UP",
            )

        self.assertEqual(tick1["mode"], "EXTENSION")
        self.assertAlmostEqual(tick1["pC"], tick2["pC"], places=2)
        self.assertAlmostEqual(tick1["t1_100"], tick2["t1_100"], places=2)
        self.assertAlmostEqual(tick1["t2_1618"], tick2["t2_1618"], places=2)
        self.assertAlmostEqual(tick1["t3_2618"], tick2["t3_2618"], places=2)

        self.assertEqual(breakout["mode"], "EXTENSION")
        self.assertAlmostEqual(breakout["daily_peak_atr"], 128.50, places=2)
        self.assertAlmostEqual(breakout["daily_peak_target"], 128.50, places=2)
        self.assertTrue(breakout["atr_confluence"])
        self.assertEqual(breakout["daily_peak_status"], "EXPANDING")

    @staticmethod
    def _fib_forecast(hist_df):
        return fetch_stocks.calculate_fib_forecast(
            symbol="UMAC",
            current_price=24.39,
            hist_df=hist_df,
            open_price=24.27,
            atr=1.59,
            rsi=52.8,
            rvol=0.97,
            vwap=24.38,
        )

    def test_ssot_structure_invariance(self):
        """Verifies that SSoT structure remains canonically intact via isolated fixture and any populated local context/ssot.json."""
        import tempfile
        from persistence.json_adapter import JsonPersistenceAdapter

        with tempfile.TemporaryDirectory() as tmp_dir:
            ctx_dir = os.path.join(tmp_dir, "context")
            os.makedirs(ctx_dir, exist_ok=True)
            with open(os.path.join(ctx_dir, "ssot.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "portfolio_snapshot": [{"ticker": "SPY", "shares": "10.0000", "wac": "500.0000"}],
                        "unallocated_cash_eur": "1000.00",
                        "watched_tickers": ["SPY"],
                    },
                    f,
                )
            isolated_ssot = JsonPersistenceAdapter(base_dir=tmp_dir).get_ssot_data()
            self.assertIn("portfolio_snapshot", isolated_ssot)

        ssot_path = os.path.join("context", "ssot.json")
        if not os.path.exists(ssot_path):
            return

        with open(ssot_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.assertIsInstance(data, dict)
        if not data:
            return
        # Verify canonical keys exist
        if "mutable_state" in data:
            ms = data["mutable_state"]
            self.assertIn("portfolio_snapshot", ms)
        else:
            self.assertIn("portfolio_snapshot", data)

    def test_rules_md_integrity(self):
        """Verifies canonical rules.md is present, intact, and contains core mandates."""
        rules_path = os.path.join("gem_trading_rules", "rules.md")
        self.assertTrue(os.path.exists(rules_path), "rules.md must exist")

        with open(rules_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertGreater(len(content), 1000)
        # Verify key mandates remain present
        self.assertIn("MANDATE_01", content)
        self.assertIn("MANDATE_18", content)
        self.assertIn("MANDATE_21", content)

    def test_all_engine_instructions_preserved(self):
        """Verifies that all 19 trading engine instructions are present and non-empty."""
        expected_engines = [
            "bullish_gem.md",
            "context_engine.md",
            "data_analyst.md",
            "execution.md",
            "gex_engine.md",
            "macro_narrative_engine.md",
            "macro_sentinel.md",
            "neutral_gem.md",
            "post_trade_review.md",
            "red_team_gem.md",
            "regime_engine.md",
            "research.md",
            "rule_enforcer_engine.md",
            "state_validation_router.md",
            "strategy_engine.md",
            "structural_engine.md",
            "technical_validator.md",
            "terminal.md",
            "sentiment_engine.md",
        ]
        for engine_file in expected_engines:
            path = os.path.join("engine_instructions", engine_file)
            self.assertTrue(os.path.exists(path), f"Engine instruction {engine_file} must exist")
            self.assertGreater(os.path.getsize(path), 100, f"Engine instruction {engine_file} must not be empty")


if __name__ == "__main__":
    unittest.main()
