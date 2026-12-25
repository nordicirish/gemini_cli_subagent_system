"""Unit & Integration Tests for 60d Peak Predictor & Sentinel 1m/Peak Modes."""

from datetime import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import web_server  # noqa: E402
from alert_monitor import AlertMonitor  # noqa: E402
from alert_sentinel import AlertSentinel  # noqa: E402
from peak_predictor import compute_historical_peak_profile, compute_intraday_rhythm, predict_daily_peak  # noqa: E402

NY_TZ = ZoneInfo("America/New_York")


def setUpModule():
    """The Owner's approved target changes must not affect these tests."""
    settings = patch("target_tuner.SETTINGS_PATH", "missing.json")
    settings.start()
    unittest.addModuleCleanup(settings.stop)


def _build_synthetic_5m_rth(num_days: int = 20) -> pd.DataFrame:
    """Builds 20 trading days where price opens at 10.00, peaks at 10:00 ET (+5%), and fades to 10.12."""
    rows = []
    idx = []
    dates = pd.bdate_range("2026-10-01", periods=num_days, tz=NY_TZ)
    for d in dates:
        bar_times = [
            (9, 30, 10.00, 10.15, 9.95, 10.10, 50000),
            (9, 35, 10.10, 10.22, 10.05, 10.20, 45000),
            (9, 45, 10.20, 10.35, 10.15, 10.30, 40000),
            (10, 0, 10.30, 10.50, 10.25, 10.42, 60000),  # Peak at 10:00 ET (+5.0% over open)
            (10, 15, 10.42, 10.44, 10.20, 10.25, 30000),
            (10, 30, 10.25, 10.28, 10.15, 10.18, 20000),
            (11, 0, 10.18, 10.20, 10.10, 10.15, 15000),
            (12, 0, 10.15, 10.18, 10.08, 10.14, 10000),
            (13, 30, 10.14, 10.16, 10.05, 10.10, 12000),
            (15, 55, 10.10, 10.15, 10.06, 10.12, 25000),
        ]
        for hh, mm, o, h, lo, c, v in bar_times:
            idx.append(d.replace(hour=hh, minute=mm, second=0))
            rows.append({"Open": o, "High": h, "Low": lo, "Close": c, "Volume": v})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


class TestPeakPredictor(unittest.TestCase):
    def test_historical_profile_and_exhaustion_states(self):
        df = _build_synthetic_5m_rth(20)
        prof = compute_historical_peak_profile("UMAC", bars_df=df, cache_path=None)
        self.assertEqual(prof["status"], "ok")
        self.assertEqual(prof["sessions_analyzed"], 20)
        self.assertEqual(prof["median_peak_time_et"], "10:00")
        self.assertEqual(prof["pct_peaking_before_1030"], 100.0)
        self.assertAlmostEqual(prof["upside_from_open_p50_pct"], 5.0, places=2)
        self.assertLess(prof["avg_fade_from_peak_pct"], -3.0)

        # Hot 10:05 ET sell zone near p50 ($10.50) + VWAP +3.5% + RSI 74 + rVol decel
        sell_row = {
            "ticker": "UMAC",
            "open": 10.00,
            "price": 10.48,
            "vwap": 10.12,
            "distance_from_vwap": 3.56,
            "rsi": 74.0,
            "rvol": 0.85,
            "dealer_posture": "LONG_GAMMA",
            "fib_forecast": {"pB": 10.50, "t1_100": 10.55, "daily_peak_target": 10.55},
        }
        pred_hot = predict_daily_peak(
            "UMAC",
            live_row=sell_row,
            tracker={"rvol_contracting_2x": True},
            bars_df=df,
            ny_dt=datetime(2026, 11, 25, 10, 5, tzinfo=NY_TZ),
            cache_path=None,
        )
        self.assertEqual(pred_hot["exhaustion_state"], "SELL_ZONE")
        self.assertGreaterEqual(pred_hot["exhaustion_score"], 70)
        self.assertEqual(pred_hot["p50_peak_usd"], 10.50)
        self.assertEqual(pred_hot["front_run_sell_limit_usd"], 10.50)
        self.assertGreater(pred_hot["front_run_sell_limit_usd"], sell_row["price"])
        self.assertFalse(pred_hot["peak_zone_exceeded"])

        # Afternoon pullback well below open & low RSI -> BUILDING
        cool_row = {"ticker": "UMAC", "open": 10.00, "price": 9.85, "vwap": 10.10, "rsi": 42.0, "rvol": 1.2}
        pred_cool = predict_daily_peak(
            "UMAC",
            live_row=cool_row,
            bars_df=df,
            ny_dt=datetime(2026, 11, 25, 14, 15, tzinfo=NY_TZ),
            cache_path=None,
        )
        self.assertEqual(pred_cool["exhaustion_state"], "BUILDING")
        self.assertLess(pred_cool["exhaustion_score"], 45)

    def test_peak_zone_is_not_capped_at_todays_high_but_must_be_reachable(self):
        df = _build_synthetic_5m_rth(20)  # a typical day peaks at 10.50
        row = {"open": 10.00, "price": 10.10, "atr": 0.70, "fib_forecast": {"pB": 10.12, "daily_peak_target": 10.12, "daily_peak_atr": 10.30}}
        early, late = (
            predict_daily_peak("UMAC", live_row=row, bars_df=df, ny_dt=datetime(2026, 11, 25, h, 50, tzinfo=NY_TZ), cache_path=None)
            for h in (9, 15)
        )
        self.assertEqual(early["predicted_peak_low_usd"], 10.50)
        self.assertEqual(late["predicted_peak_low_usd"], 10.18)  # 10 minutes left

    def test_peak_sell_limit_steps_up_in_zone_and_clears_above_peak_zone(self):
        """Early sell limit steps up to peak_high inside the Peak Zone and clears above it."""
        rows = []
        idx = []
        dates = pd.bdate_range("2026-10-01", periods=20, tz=NY_TZ)
        for i, d in enumerate(dates):
            # 12 sessions peak at 10.61 (+6.1% -> p50 = 10.61), 8 sessions peak at 10.79 (+7.9% -> p75 = 10.79)
            peak_hi = 10.61 if i < 12 else 10.79
            bar_times = [
                (9, 30, 10.00, 10.20, 9.95, 10.15, 50000),
                (10, 0, 10.15, peak_hi, 10.10, 10.40, 60000),
                (10, 30, 10.40, 10.42, 10.15, 10.20, 20000),
                (11, 0, 10.20, 10.25, 10.10, 10.15, 15000),
                (12, 0, 10.15, 10.18, 10.08, 10.14, 10000),
                (13, 0, 10.14, 10.16, 10.05, 10.10, 12000),
                (13, 30, 10.10, 10.14, 10.05, 10.10, 12000),
                (14, 0, 10.10, 10.14, 10.05, 10.10, 12000),
                (14, 30, 10.10, 10.14, 10.05, 10.10, 12000),
                (15, 55, 10.10, 10.15, 10.06, 10.12, 25000),
            ]
            for hh, mm, o, h, lo, c, v in bar_times:
                idx.append(d.replace(hour=hh, minute=mm, second=0))
                rows.append({"Open": o, "High": h, "Low": lo, "Close": c, "Volume": v})
        df = pd.DataFrame(rows, index=pd.DatetimeIndex(idx))

        base_row = {"ticker": "UMAC", "open": 10.00, "vwap": 10.42, "rsi": 64.0, "rvol": 1.1}
        ny_t = datetime(2026, 11, 25, 9, 50, tzinfo=NY_TZ)

        # 1. Below Peak Zone ($10.30 < $10.61): front-runs peak_low ($10.61 -> $10.58)
        pred_below = predict_daily_peak("UMAC", live_row={**base_row, "price": 10.30}, bars_df=df, ny_dt=ny_t, cache_path=None)
        self.assertEqual(pred_below["predicted_peak_low_usd"], 10.61)
        self.assertEqual(pred_below["predicted_peak_high_usd"], 10.79)
        self.assertEqual(pred_below["front_run_target_usd"], 10.61)
        self.assertEqual(pred_below["front_run_sell_limit_usd"], 10.58)
        self.assertGreater(pred_below["front_run_sell_limit_usd"], 10.30)
        self.assertFalse(pred_below["peak_zone_exceeded"])

        # 2. Inside Peak Zone ($10.66 in $10.61-$10.79): steps up to front-run peak_high ($10.79 -> $10.76)
        pred_in = predict_daily_peak("UMAC", live_row={**base_row, "price": 10.66}, bars_df=df, ny_dt=ny_t, cache_path=None)
        self.assertEqual(pred_in["front_run_target_usd"], 10.79)
        self.assertEqual(pred_in["front_run_sell_limit_usd"], 10.76)
        self.assertGreater(pred_in["front_run_sell_limit_usd"], 10.66)
        self.assertFalse(pred_in["peak_zone_exceeded"])

        # 3. Above entire Peak Zone ($10.90 > $10.79): clears sell limit & flags peak_zone_exceeded
        pred_above = predict_daily_peak("UMAC", live_row={**base_row, "price": 10.90}, bars_df=df, ny_dt=ny_t, cache_path=None)
        self.assertIsNone(pred_above["front_run_sell_limit_usd"])
        self.assertTrue(pred_above["peak_zone_exceeded"])
        self.assertTrue(any("ABOVE_PEAK_ZONE" in s for s in pred_above["signals"]))

    def test_predict_daily_peak_handles_frozen_immutable_live_row(self):
        import fetch_stocks

        df = _build_synthetic_5m_rth(20)
        frozen_row = fetch_stocks.freeze_snapshot({
            "ticker": "UMAC",
            "open": 10.00,
            "price": 10.48,
            "vwap": 10.12,
            "distance_from_vwap": 3.56,
            "rsi": 74.0,
            "rvol": 0.85,
            "dealer_posture": "LONG_GAMMA",
            "fib_forecast": {"pB": 10.50, "t1_100": 10.55, "daily_peak_target": 10.55},
        })
        self.assertNotIsInstance(frozen_row, dict)
        pred = predict_daily_peak(
            "UMAC",
            live_row=frozen_row,
            bars_df=df,
            ny_dt=datetime(2026, 11, 25, 10, 5, tzinfo=NY_TZ),
            cache_path=None,
        )
        self.assertEqual(pred["status"], "ok")
        self.assertEqual(pred["anchor_open_usd"], 10.0)
        self.assertEqual(pred["current_price_usd"], 10.48)
        self.assertIsNotNone(pred["predicted_peak_low_usd"])
        self.assertIsNotNone(pred["predicted_peak_high_usd"])
        self.assertIsNotNone(pred["front_run_sell_limit_usd"])


class TestSentinel1mAndPeakMode(unittest.TestCase):
    def test_sentinel_1m_interval_peak_mode_and_privacy(self):
        tmp = tempfile.TemporaryDirectory()
        captured_prompts = []
        try:
            monitor = AlertMonitor(state_path=os.path.join(tmp.name, "triggers.json"))

            def fake_gemini(model_name, prompt, api_key):
                captured_prompts.append(prompt)
                return json.dumps({
                    "triggers": [
                        {"ticker": "UMAC", "metric": "price", "op": ">=", "target": 10.47, "severity": "warning", "label": "Predicted Daily Peak Sell", "one_shot": True}
                    ]
                })

            sentinel = AlertSentinel(
                alert_monitor=monitor,
                config_path=os.path.join(tmp.name, "sentinel.json"),
                env_path=os.path.join(tmp.name, ".env"),
                gemini_invoker=fake_gemini,
            )
            cfg = sentinel.update_config({"enabled": True, "interval_sec": 60, "peak_predictor_enabled": True, "provider": "gemini_free"})
            self.assertEqual(cfg["interval_sec"], 60)
            self.assertTrue(cfg["peak_predictor_enabled"])

            snap = {
                "status": "OPEN",
                "tickers": [{"ticker": "UMAC", "price": 10.40, "open": 10.00, "vwap": 10.10, "rsi": 72.0, "rvol": 1.4, "price_validity": "VALID", "freshness": "CURRENT"}],
                "local_storage_state": {"mutable_state": {"unallocated_cash_eur": 9999.0, "portfolio_snapshot": [{"ticker": "UMAC", "shares": "1860", "wac": "9.12"}]}},
            }
            fake_peak = {
                "status": "ok",
                "front_run_sell_limit_usd": 10.47,
                "exhaustion_score": 78,
                "exhaustion_state": "SELL_ZONE",
                "profile": {"median_peak_time_et": "10:00"},
            }
            with (
                patch("alert_sentinel._load_gemini_api_key", return_value="dummy-key"),
                patch("peak_predictor.predict_daily_peak", return_value=fake_peak),
            ):
                outcome = sentinel.run_once(snapshot=snap, force=True, now_ts=1795600000.0)

            self.assertEqual(outcome["status"], "OK")
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn("peak_zone", captured_prompts[0])
            self.assertIn("10.47", captured_prompts[0])
            self.assertNotIn("9999", captured_prompts[0])
            self.assertNotIn("1860", captured_prompts[0])
        finally:
            tmp.cleanup()

    def test_peak_http_endpoint(self):
        client = TestClient(web_server.app)
        with patch.object(web_server, "predict_daily_peak", return_value={"status": "ok", "ticker": "UMAC", "exhaustion_score": 75, "exhaustion_state": "SELL_ZONE"}):
            res = client.get("/api/analytics/peak/UMAC")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["ticker"], "UMAC")
        self.assertEqual(res.json()["exhaustion_state"], "SELL_ZONE")

    def test_peak_http_endpoint_populates_prices_from_frozen_immutable_snapshot(self):
        import fetch_stocks

        frozen_snap = fetch_stocks.freeze_snapshot({
            "status": "OPEN",
            "tickers": [
                {
                    "ticker": "UMAC",
                    "price": 9.28,
                    "regular_close": 9.07,
                    "gap_percent": 4.85,
                    "vwap": 9.26,
                    "rsi": 33.4,
                    "rvol": 1.38,
                    "fib_forecast": {"pB": 9.58, "t1_100": 9.58, "t2_1618": 9.86, "daily_peak_target": 9.58},
                }
            ],
            "local_storage_state": {"mutable_state": {"portfolio_snapshot": [], "watched_tickers": []}},
        })
        fake_profile = {
            "status": "ok",
            "ticker": "UMAC",
            "sessions_analyzed": 60,
            "gap_up_sessions": 26,
            "p25_minute_from_open": 4.0,
            "p50_minute_from_open": 32.0,
            "p75_minute_from_open": 165.0,
            "peak_window_start_et": "09:34",
            "median_peak_time_et": "10:02",
            "peak_window_end_et": "12:15",
            "pct_peaking_before_1030": 60.0,
            "upside_from_open_p50_pct": 3.05,
            "upside_from_open_p75_pct": 4.51,
            "gap_up_upside_p50_pct": 2.73,
            "avg_fade_from_peak_pct": -4.65,
        }
        client = TestClient(web_server.app)
        with (
            patch("fetch_stocks.get_global_state_snapshot", return_value=frozen_snap),
            patch("peak_predictor.compute_historical_peak_profile", return_value=fake_profile),
        ):
            res = client.get("/api/analytics/peak/UMAC")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["current_price_usd"], 9.28)
        self.assertIsNotNone(body["anchor_open_usd"])
        self.assertIsNotNone(body["predicted_peak_low_usd"])
        self.assertIsNotNone(body["predicted_peak_high_usd"])
        self.assertIsNotNone(body["front_run_sell_limit_usd"])

    def test_sentinel_handles_frozen_immutable_snapshot_provider(self):
        import fetch_stocks

        tmp = tempfile.TemporaryDirectory()
        captured = []
        try:
            monitor = AlertMonitor(state_path=os.path.join(tmp.name, "triggers.json"))

            def fake_gemini(model_name, prompt, api_key):
                captured.append(prompt)
                return json.dumps({"triggers": []})

            frozen_snap = fetch_stocks.freeze_snapshot({
                "status": "OPEN",
                "tickers": [{"ticker": "UMAC", "price": 10.40, "open": 10.00, "vwap": 10.10, "rsi": 72.0, "rvol": 1.4, "price_validity": "VALID", "freshness": "CURRENT"}],
                "local_storage_state": {"mutable_state": {"unallocated_cash_eur": 9999.0, "portfolio_snapshot": [{"ticker": "UMAC", "shares": "1860", "wac": "9.12"}]}},
            })
            sentinel = AlertSentinel(
                alert_monitor=monitor,
                config_path=os.path.join(tmp.name, "sentinel.json"),
                env_path=os.path.join(tmp.name, ".env"),
                gemini_invoker=fake_gemini,
            )
            sentinel.set_snapshot_provider(lambda: frozen_snap)
            sentinel.update_config({"enabled": True, "interval_sec": 60, "peak_predictor_enabled": True, "provider": "gemini_free"})
            with (
                patch("alert_sentinel._load_gemini_api_key", return_value="dummy-key"),
                patch("peak_predictor.predict_daily_peak", return_value={"status": "ok", "front_run_sell_limit_usd": 10.47, "exhaustion_score": 78, "exhaustion_state": "SELL_ZONE", "profile": {"median_peak_time_et": "10:00"}}),
            ):
                outcome = sentinel.run_once(force=True, now_ts=1795600000.0)
            self.assertEqual(outcome["status"], "OK")
            self.assertEqual(len(captured), 1)
            self.assertIn("peak_zone", captured[0])
            self.assertNotIn("9999", captured[0])
        finally:
            tmp.cleanup()


class TestIntradayRhythm(unittest.TestCase):
    """Half-hour rhythm: names a time slot only when it moves the same way consistently."""

    def test_consistent_slot_is_flagged_and_noise_is_not(self):
        import random
        rng = random.Random(7)
        slots = {s: [rng.gauss(0.0, 0.3) for _ in range(60)] for s in range(13)}
        slots[1] = [rng.gauss(-0.25, 0.2) for _ in range(60)]  # 10:00-10:30 reliably down
        rhythm = compute_intraday_rhythm(slots)
        self.assertTrue(rhythm["enough_history"])
        self.assertEqual([x["slot"] for x in rhythm["consistent_slots"]], ["10:00-10:30"])
        flagged = rhythm["consistent_slots"][0]
        self.assertLess(flagged["avg_return_pct"], 0)
        self.assertGreater(flagged["pct_down_days"], 70)

    def test_short_history_never_flags_a_slot(self):
        rhythm = compute_intraday_rhythm({1: [-0.3] * 20, 2: [0.1, -0.1] * 10})
        self.assertFalse(rhythm["enough_history"])
        self.assertEqual(rhythm["consistent_slots"], [])
        self.assertEqual(json.loads(json.dumps(rhythm)), rhythm, "must stay JSON-safe (no inf/nan)")

    def test_profile_carries_rhythm_from_5m_bars(self):
        prof = compute_historical_peak_profile("UMAC", bars_df=_build_synthetic_5m_rth(35), cache_path=None)
        rhythm = prof["intraday_rhythm"]
        self.assertEqual(rhythm["sessions"], 35)
        by_slot = {x["slot"]: x for x in rhythm["slots"]}
        # Synthetic days fade after the 10:00 peak every session: 10:00-10:30 always down, 09:30-10:00 always up.
        self.assertTrue(by_slot["10:00-10:30"]["consistent"])
        self.assertEqual(by_slot["10:00-10:30"]["pct_down_days"], 100.0)
        self.assertGreater(by_slot["09:30-10:00"]["avg_return_pct"], 0)

    def test_closed_market_suppresses_time_window_and_reachability_clamp(self):
        df = _build_synthetic_5m_rth(20)
        row = {"ticker": "UMAC", "open": 10.00, "price": 10.10, "atr": 0.70, "vwap": 10.10, "rsi": 50.0}
        # 2026-12-25 10:10 ET is Christmas Day (holiday) during RTH clock hours
        pred_holiday = predict_daily_peak("UMAC", live_row=row, bars_df=df, ny_dt=datetime(2026, 12, 25, 10, 10, tzinfo=NY_TZ), cache_path=None)
        self.assertFalse(pred_holiday["session_active"])
        self.assertFalse(any("TIME_WINDOW" in s for s in pred_holiday["signals"]))
        # Explicit market_status='CLOSED' also disables TIME_WINDOW on a regular weekday
        pred_closed = predict_daily_peak("UMAC", live_row=row, bars_df=df, ny_dt=datetime(2026, 11, 25, 10, 10, tzinfo=NY_TZ), cache_path=None, market_status="CLOSED")
        self.assertFalse(pred_closed["session_active"])
        self.assertEqual(pred_closed["market_status"], "CLOSED")
        self.assertFalse(any("TIME_WINDOW" in s for s in pred_closed["signals"]))
        # Explicit market_status='OPEN' enables TIME_WINDOW
        pred_open = predict_daily_peak("UMAC", live_row=row, bars_df=df, ny_dt=datetime(2026, 11, 25, 10, 10, tzinfo=NY_TZ), cache_path=None, market_status="OPEN")
        self.assertTrue(pred_open["session_active"])
        self.assertTrue(any("TIME_WINDOW" in s for s in pred_open["signals"]))


if __name__ == "__main__":
    unittest.main()
