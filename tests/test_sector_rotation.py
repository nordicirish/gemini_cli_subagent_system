"""
Sector Rotation Strength & Early-Warning monitor (python/sector_rotation.py):
Yahoo chart JSON parsing, strict Decimal validation, RTH volume pace normalization,
fail-closed UNAVAILABLE handling, phase/tilt/strength classification, portfolio exposure
cross-checks, idempotent alert emission, Council summary, and read-only/refresh HTTP routes.
"""

import datetime
import json
import os
import sys
import tempfile
import unittest
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import alert_monitor  # noqa: E402
import sector_rotation as sr  # noqa: E402
from sector_rotation import SectorRotationError  # noqa: E402

NY_TZ = ZoneInfo("America/New_York")
NOW_NY = datetime.datetime(2026, 12, 2, 16, 30, tzinfo=NY_TZ)  # Post-close Wed Dec 2
LATEST_DATE = datetime.date(2026, 12, 2)


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


def _trading_dates(count=25, end=LATEST_DATE):
    dates = []
    d = end
    while len(dates) < count:
        if d.weekday() < 5:
            dates.append(d)
        d -= datetime.timedelta(days=1)
    dates.reverse()
    return dates


def _bars(start, mid, end, volumes=None, count=25, end_date=LATEST_DATE):
    """Build bars going linearly start -> mid (first count-6) -> end (last 6)."""
    dates = _trading_dates(count, end=end_date)
    s, m, e = Decimal(str(start)), Decimal(str(mid)), Decimal(str(end))
    cut = count - 6  # index of -6 (5 sessions prior to latest)
    prices = []
    for i in range(count):
        if i <= cut:
            frac = Decimal(i) / Decimal(max(1, cut))
            px = (s + (m - s) * frac).quantize(Decimal("0.01"))
        else:
            frac = Decimal(i - cut) / Decimal(max(1, count - 1 - cut))
            px = (m + (e - m) * frac).quantize(Decimal("0.01"))
        prices.append(px)
    if volumes is None:
        vols = [Decimal("1000000")] * count
    elif isinstance(volumes, (int, str, Decimal)):
        vols = [Decimal(str(volumes))] * count
    else:
        vols = [Decimal(str(v)) for v in volumes]
    return tuple(sr.DailyBar(d, p, v) for d, p, v in zip(dates, prices, vols))


def _chart_json(symbol="XLK", bars=None):
    bars = bars or _bars("100", "100", "102")
    ts_list = [
        int(datetime.datetime(b.date.year, b.date.month, b.date.day, 16, 0, tzinfo=NY_TZ).timestamp())
        for b in bars
    ]
    return json.dumps({
        "chart": {
            "result": [{
                "meta": {"symbol": symbol},
                "timestamp": ts_list,
                "indicators": {
                    "quote": [{
                        "close": [float(b.close) for b in bars],
                        "volume": [int(b.volume) for b in bars],
                    }]
                },
            }],
            "error": None,
        }
    })


class SectorRotationStateMixin:
    def setUp(self):
        super().setUp()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._settings_patch = patch.object(
            sr, "SETTINGS_PATH", os.path.join(self._tmpdir.name, "sector_rotation_settings.json")
        )
        self._settings_patch.start()
        self.addCleanup(self._settings_patch.stop)
        self._ticker_cache_patch = patch.object(
            sr, "TICKER_SECTOR_CACHE_PATH", os.path.join(self._tmpdir.name, "ticker_sectors_cache.json")
        )
        self._ticker_cache_patch.start()
        self.addCleanup(self._ticker_cache_patch.stop)
        self.addCleanup(self._tmpdir.cleanup)
        self._saved = (
            dict(sr._latest),
            sr._last_error,
            sr._last_attempt_mono,
            sr._settings_cache,
            sr._ext_sector_map_cache,
            sr._ticker_sector_disk_cache,
        )
        sr._latest.clear()
        sr._last_error = None
        sr._last_attempt_mono = 0.0
        sr._settings_cache = None
        sr._ext_sector_map_cache = None
        sr._ticker_sector_disk_cache = None
        sr.YAHOO_THROTTLE.reset()
        clock = patch("sector_rotation._ny_now", return_value=NOW_NY)
        clock.start()
        self.addCleanup(clock.stop)
        utc_clock = patch("sector_rotation._utc_now", return_value=NOW_NY.astimezone(datetime.timezone.utc))
        utc_clock.start()
        self.addCleanup(utc_clock.stop)

    def tearDown(self):
        sr._latest.clear()
        sr._latest.update(self._saved[0])
        sr._last_error = self._saved[1]
        sr._last_attempt_mono = self._saved[2]
        sr._settings_cache = self._saved[3]
        sr._ext_sector_map_cache = self._saved[4]
        sr._ticker_sector_disk_cache = self._saved[5]
        sr.YAHOO_THROTTLE.reset()
        super().tearDown()

    def _load_universe(self, overrides=None, spy_bars=None, end_date=LATEST_DATE):
        overrides = overrides or {}
        sr._latest["SPY"] = sr.SeriesSnapshot(
            "SPY", spy_bars or _bars("100", "100", "100", end_date=end_date), "2026-12-02T21:30:00Z"
        )
        for spec in sr.SECTOR_UNIVERSE:
            if spec.etf in overrides and overrides[spec.etf] is None:
                continue
            b = overrides.get(spec.etf) or _bars("100", "100", "100", end_date=end_date)
            sr._latest[spec.etf] = sr.SeriesSnapshot(spec.etf, b, "2026-12-02T21:30:00Z")


class TestParseYahooChart(unittest.TestCase):
    def test_parses_exact_decimals_and_deduplicates_same_ny_date(self):
        ts1 = int(datetime.datetime(2026, 12, 1, 16, 0, tzinfo=NY_TZ).timestamp())
        ts2 = int(datetime.datetime(2026, 12, 2, 10, 0, tzinfo=NY_TZ).timestamp())
        ts3 = int(datetime.datetime(2026, 12, 2, 15, 59, tzinfo=NY_TZ).timestamp())
        payload = json.dumps({
            "chart": {
                "result": [{
                    "timestamp": [ts1, ts2, ts3, ts3 + 60],
                    "indicators": {
                        "quote": [{
                            "close": [100.12, 101.00, 102.34, None],
                            "volume": [500, 100, 900, None],
                        }]
                    },
                }]
            }
        })
        snap = sr.parse_yahoo_chart_json(payload, "XLK")
        self.assertEqual(len(snap.bars), 2)
        self.assertEqual(snap.bars[-1].close, Decimal("102.34"))
        self.assertIsInstance(snap.bars[-1].close, Decimal)
        self.assertEqual(snap.bars[-1].volume, Decimal("900"))

    def test_parses_adjclose_high_low_and_skips_premarket_zero_vol_today(self):
        ts1 = int(datetime.datetime(2026, 12, 1, 16, 0, tzinfo=NY_TZ).timestamp())
        ts2 = int(datetime.datetime(2026, 12, 2, 9, 0, tzinfo=NY_TZ).timestamp())
        payload = json.dumps({
            "chart": {
                "result": [{
                    "timestamp": [ts1, ts2],
                    "indicators": {
                        "quote": [{
                            "close": [100.00, 101.00],
                            "high": [104.00, 101.00],
                            "low": [98.00, 101.00],
                            "volume": [1000, 0],
                        }],
                        "adjclose": [{"adjclose": [50.00, 50.50]}],
                    },
                }]
            }
        })
        with patch("sector_rotation._ny_now", return_value=NOW_NY):
            snap = sr.parse_yahoo_chart_json(payload, "XLK")
        self.assertEqual(len(snap.bars), 1)
        self.assertEqual(snap.bars[0].close, Decimal("50.00"))
        self.assertEqual(snap.bars[0].high, Decimal("52.00"))
        self.assertEqual(snap.bars[0].low, Decimal("49.00"))
        sr._latest["XLK"] = snap
        try:
            df = sr.snapshot_as_dataframe("XLK")
            self.assertEqual(float(df["High"].iloc[0]), 52.0)
            self.assertEqual(float(df["Low"].iloc[0]), 49.0)
        finally:
            sr._latest.pop("XLK", None)

    def test_rejects_malformed_negative_and_empty_payloads(self):
        for bad in (
            "",
            "{not-json",
            json.dumps({"chart": {"result": []}}),
            json.dumps({"chart": {"result": [{"timestamp": [1700000000], "indicators": {"quote": [{"close": [-5], "volume": [10]}]}}]}}),
            json.dumps({"chart": {"result": [{"timestamp": [1700000000], "indicators": {"quote": [{"close": [10], "volume": [-1]}]}}]}}),
            json.dumps({"chart": {"result": [{"timestamp": [1700000000], "indicators": {"quote": [{"close": [None], "volume": [None]}]}}]}}),
            json.dumps({"chart": {"result": [{"timestamp": [1700000000], "indicators": {"quote": [{"close": ["abc"], "volume": [10]}]}}]}}),
        ):
            with self.subTest(bad=bad[:40]), self.assertRaises(SectorRotationError):
                sr.parse_yahoo_chart_json(bad, "XLK")


class TestPhaseAndRvolMath(unittest.TestCase):
    def test_classify_all_five_phases(self):
        self.assertEqual(sr.classify_phase(Decimal("1.50"), Decimal("-1.00"), Decimal("1.75")), sr.PHASE_ROTATING_IN)
        self.assertEqual(sr.classify_phase(Decimal("1.20"), Decimal("3.00"), Decimal("0.45")), sr.PHASE_LEADING)
        self.assertEqual(sr.classify_phase(Decimal("0.10"), Decimal("0.20"), Decimal("0.05")), sr.PHASE_NEUTRAL)
        self.assertEqual(sr.classify_phase(Decimal("-1.00"), Decimal("2.50"), Decimal("-1.62")), sr.PHASE_ROTATING_OUT)
        self.assertEqual(sr.classify_phase(Decimal("-1.50"), Decimal("-3.00"), Decimal("-0.75")), sr.PHASE_LAGGING)

    def test_rth_volume_pace_normalization(self):
        early = datetime.datetime(2026, 12, 2, 9, 40, tzinfo=NY_TZ)  # floored to 30 min / 390
        morning = datetime.datetime(2026, 12, 2, 10, 30, tzinfo=NY_TZ)  # 60 min elapsed / 390
        afternoon = datetime.datetime(2026, 12, 2, 15, 0, tzinfo=NY_TZ)  # 330 min elapsed / 390
        closed = datetime.datetime(2026, 12, 2, 17, 0, tzinfo=NY_TZ)
        self.assertEqual(sr._rth_pace_fraction(LATEST_DATE, early), Decimal(30) / Decimal(390))
        f_morn = sr._rth_pace_fraction(LATEST_DATE, morning)
        f_aft = sr._rth_pace_fraction(LATEST_DATE, afternoon)
        f_cls = sr._rth_pace_fraction(LATEST_DATE, closed)
        self.assertLess(f_morn, f_aft)
        self.assertEqual(f_cls, Decimal("1"))
        # Prior day bar is never scaled
        self.assertEqual(sr._rth_pace_fraction(datetime.date(2026, 12, 1), morning), Decimal("1"))

    def test_compute_metrics_uses_snapshot_fetched_time_for_pace(self):
        bars = _bars("100", "100", "101", volumes=[1000000] * 24 + [500000])
        snap_morning = sr.SeriesSnapshot("XLK", bars, "2026-12-02T15:30:00Z")  # 10:30 ET
        # Reading after close must still pace against the 10:30 ET snapshot timestamp
        m = sr._compute_metrics(snap_morning, datetime.datetime(2026, 12, 2, 18, 0, tzinfo=NY_TZ))
        self.assertGreater(m["rvol_1d"], Decimal("2.00"))


def _wave_bars(count, amp, period, end_date=LATEST_DATE, drift="0"):
    """Bars whose close oscillates around 100 (sin wave) with an optional linear drift per session."""
    import math
    dates = _trading_dates(count, end=end_date)
    out = []
    for i, d in enumerate(dates):
        px = Decimal("100") + Decimal(drift) * i + Decimal(str(round(amp * math.sin(i / period), 2)))
        out.append(sr.DailyBar(d, px.quantize(Decimal("0.01")), Decimal("1000000")))
    return tuple(out)


def _reference_rrg(sector_bars, spy_bars):
    """Independent float implementation of the documented RS-Ratio / RS-Momentum method."""
    import statistics
    n = sr.RRG_SERIES_BARS
    spy = spy_bars[-n:]
    sec = {b.date: float(b.close) for b in sector_bars}
    rs = [100.0 * sec[b.date] / float(b.close) for b in spy]
    span = sr.RRG_EMA_SPAN
    a = 2.0 / (span + 1)
    ema = [sum(rs[:span]) / span]
    for v in rs[span:]:
        ema.append(a * v + (1 - a) * ema[-1])
    ema = ema[span:]

    def z(w):
        sd = statistics.pstdev(w)
        return 0.0 if sd == 0 else (w[-1] - statistics.fmean(w)) / sd

    w = sr.RRG_RATIO_WINDOW
    ratios = [100 + z(ema[i - w + 1:i + 1]) for i in range(w - 1, len(ema))]
    lb = sr.RRG_MOM_LOOKBACK
    rocs = [ratios[i] - ratios[i - lb] for i in range(lb, len(ratios))]
    mw = sr.RRG_MOM_WINDOW
    moms = [100 + z(rocs[i - mw + 1:i + 1]) for i in range(mw - 1, len(rocs))]
    return ratios[-sr.RRG_TAIL_SESSIONS:], moms


class TestRelativeRotationScoring(unittest.TestCase):
    def test_ema_zscore_scale_and_quadrants(self):
        ema = sr._ema([Decimal(v) for v in (1, 2, 3, 4, 5)], 3)
        self.assertEqual([str(v) for v in ema], ["2", "3.0", "4.00"])
        self.assertEqual(sr._ema([Decimal(1)], 3), [])
        self.assertEqual(sr._zscore_last([Decimal(5)] * 4), Decimal(0))
        z = sr._zscore_last([Decimal(1), Decimal(2), Decimal(3)])
        self.assertAlmostEqual(float(z), 1.224744871, places=8)
        self.assertEqual(sr._scale_rrg(Decimal("100")), 0)
        self.assertEqual(sr._scale_rrg(Decimal("101.5")), 50)
        self.assertEqual(sr._scale_rrg(Decimal("103")), 100)
        self.assertEqual(sr._scale_rrg(Decimal("97")), -100)
        self.assertEqual(sr._scale_rrg(Decimal("90")), -100)  # clamped
        self.assertEqual(sr._scale_rrg(Decimal("100.015")), 1)  # 0.5 rounds half up
        self.assertEqual(sr._scale_rrg(Decimal("99.985")), -1)  # symmetric
        self.assertEqual(sr.rrg_quadrant(Decimal("101"), Decimal("101")), sr.RRG_LEADING)
        self.assertEqual(sr.rrg_quadrant(Decimal("101"), Decimal("99")), sr.RRG_WEAKENING)
        self.assertEqual(sr.rrg_quadrant(Decimal("99"), Decimal("99")), sr.RRG_LAGGING)
        self.assertEqual(sr.rrg_quadrant(Decimal("99"), Decimal("101")), sr.RRG_IMPROVING)
        self.assertEqual(sr.rrg_quadrant(Decimal("100"), Decimal("100")), sr.RRG_NEUTRAL)
        self.assertEqual(sr.rrg_quadrant(Decimal("100"), Decimal("99.99")), sr.RRG_WEAKENING)

    def test_compute_rrg_matches_independent_reference(self):
        spy = _wave_bars(130, 1.5, 13, drift="0.05")
        for amp, period in ((3.0, 9), (5.0, 6), (2.0, 15)):
            sec = _wave_bars(130, amp, period, drift="0.03")
            out = sr.compute_rrg(sr.SeriesSnapshot("XLK", sec, ""), sr.SeriesSnapshot("SPY", spy, ""))
            self.assertIsNotNone(out)
            ref_ratios, ref_moms = _reference_rrg(sec, spy)
            self.assertEqual(len(out["rrg_tail"]), sr.RRG_TAIL_SESSIONS)
            self.assertEqual(len(out["flow_scaled_history"]), sr.RRG_TAIL_SESSIONS)
            for (r, m), rr, rm in zip(out["rrg_tail"], ref_ratios, ref_moms):
                self.assertAlmostEqual(float(r), rr, places=2)
                self.assertAlmostEqual(float(m), rm, places=2)
            self.assertEqual(out["rs_ratio"], out["rrg_tail"][-1][0])
            self.assertEqual(out["rs_momentum"], out["rrg_tail"][-1][1])
            self.assertEqual(out["flow_scaled"], out["flow_scaled_history"][-1])
            self.assertLessEqual(abs(out["flow_scaled"] - round((ref_ratios[-1] - 100) * 100 / 3)), 1)
            self.assertLessEqual(abs(out["momentum_scaled"] - max(-100, min(100, round((ref_moms[-1] - 100) * 100 / 3)))), 1)
            self.assertEqual(out["rrg_quadrant"], sr.rrg_quadrant(Decimal(str(ref_ratios[-1])), Decimal(str(ref_moms[-1]))))
            self.assertTrue(-100 <= out["flow_scaled"] <= 100 and -100 <= out["momentum_scaled"] <= 100)
            json.dumps(out)

    def test_compute_rrg_ignores_older_history_and_fails_closed(self):
        spy = _wave_bars(130, 1.5, 13)
        sec = _wave_bars(130, 3.0, 9)
        full = sr.compute_rrg(sr.SeriesSnapshot("XLK", sec, ""), sr.SeriesSnapshot("SPY", spy, ""))
        trimmed = sr.compute_rrg(
            sr.SeriesSnapshot("XLK", sec[-sr.RRG_SERIES_BARS:], ""),
            sr.SeriesSnapshot("SPY", spy[-sr.RRG_SERIES_BARS:], ""),
        )
        self.assertEqual(full, trimmed, "only the trailing RRG_SERIES_BARS sessions may affect the result")
        # Too little history -> None
        short = sr.RRG_SERIES_BARS - 1
        self.assertIsNone(sr.compute_rrg(sr.SeriesSnapshot("XLK", sec[-short:], ""), sr.SeriesSnapshot("SPY", spy[-short:], "")))
        # A sector missing one SPY session inside the window -> None (no silent re-alignment)
        gappy = sec[:-30] + sec[-29:]
        self.assertIsNone(sr.compute_rrg(sr.SeriesSnapshot("XLK", gappy, ""), sr.SeriesSnapshot("SPY", spy, "")))
        # A missing session older than the window is irrelevant
        old_gap = sec[:5] + sec[6:]
        self.assertEqual(sr.compute_rrg(sr.SeriesSnapshot("XLK", old_gap, ""), sr.SeriesSnapshot("SPY", spy, "")), full)
        # Constant but non-unit ratio (ETF = 2.5 x SPY): RS is a flat 250 line; Decimal EMA rounding residue
        # must not be scaled up into a z-score.
        scaled = tuple(sr.DailyBar(b.date, (b.close * Decimal("2.5")).quantize(Decimal("0.0001")), b.volume) for b in spy)
        const = sr.compute_rrg(sr.SeriesSnapshot("XLK", scaled, ""), sr.SeriesSnapshot("SPY", spy, ""))
        self.assertEqual((const["rs_ratio"], const["rs_momentum"], const["rrg_quadrant"]), ("100.00", "100.00", sr.RRG_NEUTRAL))
        self.assertEqual(sr._zscore_last([Decimal("250"), Decimal("250.0000000000000000000000001")]), Decimal(0))
        # Identical series -> no relative movement -> neutral 100 / 100
        flat = sr.compute_rrg(sr.SeriesSnapshot("XLK", spy, ""), sr.SeriesSnapshot("SPY", spy, ""))
        self.assertEqual((flat["rs_ratio"], flat["rs_momentum"], flat["rrg_quadrant"]), ("100.00", "100.00", sr.RRG_NEUTRAL))
        self.assertEqual((flat["flow_scaled"], flat["momentum_scaled"]), (0, 0))

    def test_rrg_series_bars_fits_fetch_range(self):
        # range=6mo yields ~125 sessions; the calculation needs RRG_SERIES_BARS of them.
        self.assertIn("range=6mo", sr.YAHOO_CHART_URL)
        self.assertEqual(sr.RRG_SERIES_BARS, 92)
        self.assertLess(sr.RRG_SERIES_BARS, 120)


class TestGetStatusAndAlerts(SectorRotationStateMixin, unittest.TestCase):
    def test_status_rows_carry_rrg_fields_and_alerts_ignore_them(self):
        # Short (25-bar) history: RRG fields are empty and the existing alert path is unchanged.
        self._load_universe(overrides={"XLK": _bars("100", "103", "99")})
        short_status = sr.get_status(held_tickers=["NVDA"])
        for row in short_status["sectors"]:
            self.assertIsNone(row["flow_scaled"])
            self.assertIsNone(row["rrg_quadrant"])
            self.assertEqual(row["rrg_tail"], [])
            self.assertEqual(row["flow_scaled_history"], [])
        rows = short_status["sectors"]
        self.assertIsNot(rows[0]["rrg_tail"], rows[1]["rrg_tail"], "unscored rows must not share list objects")
        self.assertIsNot(rows[0]["flow_scaled_history"], rows[1]["flow_scaled_history"])

        # Long history: every sector gets the full RRG block; strength/phase still come from the classic rules.
        spy = _wave_bars(130, 1.5, 13)
        overrides = {s.etf: _wave_bars(130, 2.0 + (i % 5), 5 + i % 7) for i, s in enumerate(sr.SECTOR_UNIVERSE)}
        self._load_universe(overrides=overrides, spy_bars=spy)
        status = sr.get_status(held_tickers=["NVDA"])
        self.assertTrue(status["available"])
        quads = set()
        for row in status["sectors"]:
            self.assertIn(row["rrg_quadrant"], {sr.RRG_LEADING, sr.RRG_WEAKENING, sr.RRG_LAGGING, sr.RRG_IMPROVING, sr.RRG_NEUTRAL})
            self.assertEqual(len(row["rrg_tail"]), sr.RRG_TAIL_SESSIONS)
            self.assertEqual(row["flow_scaled"], row["flow_scaled_history"][-1])
            snap = sr._latest[row["etf"]]
            classic = sr._relative_reading(sr._compute_metrics(snap, NOW_NY), sr._compute_metrics(sr._latest["SPY"], NOW_NY))
            self.assertEqual(row["strength_score"], classic["strength"])
            self.assertEqual(row["phase"], classic["phase"])
            quads.add(row["rrg_quadrant"])
        self.assertGreaterEqual(len(quads), 2, "fixture should spread sectors across quadrants")
        nvda = status["ticker_sectors"]["NVDA"]
        smh = next(r for r in status["sectors"] if r["etf"] == "SMH")
        self.assertIsNotNone(smh["flow_scaled"])
        self.assertEqual((nvda["flow_scaled"], nvda["momentum_scaled"], nvda["rrg_quadrant"]),
                         (smh["flow_scaled"], smh["momentum_scaled"], smh["rrg_quadrant"]))
        json.dumps(status)

    def test_unavailable_when_missing_or_insufficient_gics(self):
        self.assertEqual(sr.get_status()["state"], sr.STATE_UNAVAILABLE)
        self.assertFalse(sr.get_status()["available"])

        overrides = {spec.etf: None for spec in sr.SECTOR_UNIVERSE[:5]}  # only 6 GICS left (<8)
        self._load_universe(overrides=overrides)
        status = sr.get_status()
        self.assertEqual(status["state"], sr.STATE_UNAVAILABLE)
        self.assertIn("only 6/11 GICS", status["reason"])

    def test_stale_spy_and_future_bars_fail_closed(self):
        self._load_universe(end_date=datetime.date(2026, 11, 15))
        status = sr.get_status()
        self.assertEqual(status["state"], sr.STATE_UNAVAILABLE)
        self.assertIn("SPY", status["reason"])

        future_bars = _bars("100", "100", "100", end_date=datetime.date(2026, 12, 10))
        sr._latest["SPY"] = sr.SeriesSnapshot("SPY", future_bars, "2026-12-02T21:30:00Z")
        status_future = sr.get_status()
        self.assertEqual(status_future["state"], sr.STATE_UNAVAILABLE)
        self.assertIn("future", status_future["reason"])

    def test_mismatched_bar_date_excluded_and_reports_unavailable_held_sectors(self):
        prev_day = datetime.date(2026, 12, 1)
        self._load_universe(overrides={"SMH": _bars("100", "100", "98", end_date=prev_day)})
        status = sr.get_status(held_tickers=["NVDA"])
        self.assertTrue(status["available"])
        etfs = {s["etf"] for s in status["sectors"]}
        self.assertNotIn("SMH", etfs)
        self.assertIn("Semiconductors", status["unavailable_held_sectors"])

    def test_partial_refresh_skips_alert_emission(self):
        self._load_universe()
        emitted = []
        calls = {"n": 0}

        def fake_get(_url, timeout=5.0):
            calls["n"] += 1
            if calls["n"] == 3:
                return SimpleNamespace(status_code=500, text="Server Error")
            return SimpleNamespace(status_code=200, text=_chart_json())

        with patch("sector_rotation._http_get", side_effect=fake_get), \
             patch("sector_rotation.emit_alerts_if_needed", side_effect=lambda *a, **kw: emitted.append(1)):
            ok = sr.refresh(force=True, alert_sink=lambda **kw: kw)
        self.assertFalse(ok)
        self.assertEqual(emitted, [])

    def test_acknowledge_external_alert_does_not_suppress_analytics_mandate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mon = alert_monitor.AlertMonitor(state_path=os.path.join(tmpdir, "alerts.json"))
            mon.record_mandate_alerts(
                [{"ticker": "NVDA", "valid_telemetry": True, "price": 120.0, "triggered_mandates": [{"rule_id": "ENH_16_E", "severity": "critical", "action": "TRIM", "detail": "Gamma breach"}]}],
                now_ts=NOW_NY.timestamp(),
            )
            ext = mon.record_external_event(
                source="sector_rotation",
                dedupe_key="2026-12-02:held_outflow:NVDA",
                severity="warning",
                ticker="NVDA",
                label="Sector Outflow",
                message="Advisory warning.",
                now_ts=NOW_NY.timestamp(),
            )
            self.assertIsNotNone(ext)
            self.assertTrue(mon.acknowledge_event(ext["event_id"], now_ts=NOW_NY.timestamp()))
            payload = mon.get_dashboard_payload()
            mandate_evs = [e for e in payload["events"] if e.get("source") == "analytics"]
            self.assertEqual(len(mandate_evs), 1)
            self.assertFalse(mandate_evs[0]["acknowledged"])

    def test_external_dedupe_survives_max_events_eviction(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mon = alert_monitor.AlertMonitor(state_path=os.path.join(tmpdir, "alerts.json"))
            first = mon.record_external_event(
                source="sector_rotation",
                dedupe_key="2026-12-02:inflow:XBI",
                severity="info",
                ticker="XBI",
                message="First inflow.",
                now_ts=NOW_NY.timestamp(),
            )
            self.assertIsNotNone(first)
            for i in range(alert_monitor.MAX_EVENTS + 5):
                mon.record_external_event(
                    source="news_monitor",
                    dedupe_key=f"news-{i}",
                    severity="info",
                    ticker="",
                    message=f"Filler {i}",
                    now_ts=NOW_NY.timestamp(),
                )
            dup = mon.record_external_event(
                source="sector_rotation",
                dedupe_key="2026-12-02:inflow:XBI",
                severity="info",
                ticker="XBI",
                message="Should stay deduped.",
                now_ts=NOW_NY.timestamp(),
            )
            self.assertIsNone(dup)

    def test_defensive_shift_and_held_outflow_trigger_warning(self):
        high_vols = [1000000] * 20 + [1800000] * 5
        overrides = {
            # Offensive rotating out hard
            "XLK": _bars("100", "103", "99", volumes=high_vols),
            "XLC": _bars("100", "102", "99", volumes=high_vols),
            "XLY": _bars("100", "102", "98.5", volumes=high_vols),
            # Thematic Semis rotating out with held NVDA
            "SMH": _bars("100", "104", "99", volumes=high_vols),
            # Defensive rotating in strongly
            "XLV": _bars("100", "99", "103", volumes=high_vols),
            "XLP": _bars("100", "99", "102.5", volumes=high_vols),
            "XLU": _bars("100", "99", "103.5", volumes=high_vols),
            "XLRE": _bars("100", "99", "102", volumes=high_vols),
            # Thematic Biotech rotating in strongly with watched REGN
            "XBI": _bars("100", "98", "102", volumes=high_vols),
        }
        self._load_universe(overrides=overrides)
        status = sr.get_status(held_tickers=["NVDA"], watchlist_tickers=["REGN"])
        self.assertTrue(status["available"])
        self.assertEqual(status["state"], sr.STATE_WARNING)
        self.assertEqual(status["macro_tilt"], sr.TILT_DEFENSIVE_SHIFT)
        self.assertGreaterEqual(status["rotation_index"], 45)
        self.assertEqual(len(status["sectors"]), 15)
        held_warn = {w["etf"]: w for w in status["held_outflow_warnings"]}
        self.assertIn("SMH", held_warn)
        self.assertEqual(held_warn["SMH"]["tickers"], ["NVDA"])
        watch_in = {w["etf"]: w for w in status["watchlist_inflow_leaders"]}
        self.assertIn("XBI", watch_in)
        self.assertEqual(watch_in["XBI"]["tickers"], ["REGN"])

        # Emits alerts through AlertMonitor and deduplicates by as_of_date (not wall-clock date)
        with tempfile.TemporaryDirectory() as tmpdir:
            mon = alert_monitor.AlertMonitor(state_path=os.path.join(tmpdir, "alert_triggers.json"))
            count1 = sr.emit_alerts_if_needed(status, mon.record_external_event)
            count2 = sr.emit_alerts_if_needed(status, mon.record_external_event)
        self.assertGreaterEqual(count1, 2)  # defensive_shift + held_outflow:SMH (+ optional inflow)
        self.assertEqual(count2, 0)

    def test_smoothed_flow_rounding_and_missing_values(self):
        self.assertEqual(sr._smoothed_flow({0: 100, 1: 100, 2: 40}, 0), 80)
        self.assertEqual(sr._smoothed_flow({0: 1, 1: 1, 2: 0}, 0), 1)  # 0.67 -> 1
        self.assertEqual(sr._smoothed_flow({0: -1, 1: -1, 2: 0}, 0), -1)  # -0.67 -> -1 (symmetric)
        self.assertEqual(sr._smoothed_flow({0: 1, 1: 0, 2: 0}, 0), 0)  # 0.33 -> 0
        self.assertEqual(sr._smoothed_flow({0: -100, 1: 100, 2: -100}, 0), -33)
        self.assertIsNone(sr._smoothed_flow({0: 50, 1: None, 2: 50}, 0))
        self.assertIsNone(sr._smoothed_flow({0: 50, 1: 50}, 0))
        self.assertEqual(sr._smoothed_flow({1: 10, 2: 20, 3: 30}, 1), 20)
        self.assertEqual(sr._flow_delta({0: 30, 5: 10}, 5), 20)
        self.assertIsNone(sr._flow_delta({0: 30, 5: None}, 5))

    def test_flow_history_nulls_when_bars_are_short(self):
        # 25 bars support raw offsets 1..4 only (MIN_BARS = 21), so 3-session smoothing reaches offsets 0..2.
        self._load_universe(overrides={"XLK": _bars("100", "103", "99")})
        status = sr.get_status()
        self.assertTrue(status["available"])
        self.assertIsNone(status["rotation_index_prev_5d"])
        self.assertIsNone(status["rotation_index_delta_5d"])
        xlk = next(s for s in status["sectors"] if s["etf"] == "XLK")
        hist = xlk["flow_history"]
        self.assertEqual(len(hist), sr.FLOW_HISTORY_SESSIONS)
        self.assertEqual(hist[-1], xlk["flow_score_3d"])
        self.assertTrue(all(v is None for v in hist[:7]), hist)
        self.assertTrue(all(isinstance(v, int) for v in hist[7:]), hist)
        self.assertIsNone(xlk["flow_delta_5d"])
        self.assertEqual(xlk["flow_delta_1d"], hist[-1] - hist[-2])
        self.assertIsInstance(xlk["flow_score"], int)  # raw reading still published for alerts/back-compat
        self.assertNotIn("_prev_5d", xlk)
        json.dumps(status)  # JSON-safe

    def test_flow_history_matches_status_recomputed_on_truncated_bars(self):
        high_vols = [1000000] * 29 + [1800000] * 6
        overrides = {
            "XLK": _bars("100", "106", "99", volumes=high_vols, count=35),
            "XLC": _bars("100", "104", "99", count=35),
            "XLV": _bars("100", "97", "103", volumes=high_vols, count=35),
            "XLU": _bars("100", "98", "103.5", count=35),
            "XLE": _bars("100", "101", "104", count=35),
            "SMH": _bars("100", "108", "98", volumes=high_vols, count=35),
        }
        filler = {s.etf: _bars("100", "100", "100", count=35) for s in sr.SECTOR_UNIVERSE if s.etf not in overrides}
        spy = _bars("100", "101", "100.5", count=35)
        self._load_universe(overrides={**filler, **overrides}, spy_bars=spy)
        now_status = sr.get_status()
        self.assertTrue(now_status["available"])
        for row in now_status["sectors"]:
            self.assertTrue(all(isinstance(v, int) for v in row["flow_history"]), row["etf"])
        self.assertIsInstance(now_status["rotation_index_prev_5d"], int)
        self.assertEqual(
            now_status["rotation_index_delta_5d"],
            now_status["rotation_index"] - now_status["rotation_index_prev_5d"],
        )

        # Recompute status on bars as they stood 5 sessions ago: must equal the back-calculated values.
        full = dict(sr._latest)
        for sym, snap in full.items():
            sr._latest[sym] = sr.SeriesSnapshot(sym, snap.bars[:-5], snap.fetched_at_utc)
        past_date = sr._latest["SPY"].bars[-1].date
        past_now = datetime.datetime(past_date.year, past_date.month, past_date.day, 16, 30, tzinfo=NY_TZ)
        past_status = sr.get_status(now_ny=past_now)
        self.assertTrue(past_status["available"])
        self.assertEqual(past_status["rotation_index"], now_status["rotation_index_prev_5d"])
        past_by_etf = {r["etf"]: r for r in past_status["sectors"]}
        moved = 0
        for row in now_status["sectors"]:
            past_smoothed = past_by_etf[row["etf"]]["flow_score_3d"]
            self.assertIsInstance(past_smoothed, int, row["etf"])
            self.assertEqual(row["flow_history"][-6], past_smoothed, row["etf"])
            self.assertEqual(row["flow_delta_5d"], row["flow_score_3d"] - past_smoothed, row["etf"])
            if row["flow_delta_5d"] != 0:
                moved += 1
        self.assertGreater(moved, 0, "fixture should produce non-trivial trend deltas")
        smh = next(r for r in now_status["sectors"] if r["etf"] == "SMH")
        self.assertLess(smh["flow_score_3d"], 0)
        self.assertLess(smh["flow_delta_5d"], 0)

        # flow_score_3d is the rounded mean of today's and the 2 prior raw flow scores.
        for sym, snap in full.items():
            sr._latest[sym] = snap
        raws = []
        for off in range(3):
            for sym, snap in full.items():
                sr._latest[sym] = sr.SeriesSnapshot(sym, snap.bars[: len(snap.bars) - off], snap.fetched_at_utc)
            d = sr._latest["SPY"].bars[-1].date
            st = sr.get_status(now_ny=datetime.datetime(d.year, d.month, d.day, 16, 30, tzinfo=NY_TZ))
            raws.append({r["etf"]: r["flow_score"] for r in st["sectors"]})
        for row in now_status["sectors"]:
            expected = (Decimal(sum(r[row["etf"]] for r in raws)) / Decimal(3)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            self.assertEqual(row["flow_score_3d"], int(expected), row["etf"])
            self.assertEqual(row["flow_score"], raws[0][row["etf"]], row["etf"])

    def test_flow_history_requires_spy_date_alignment(self):
        # A sector bar series missing one session diverges from SPY at every offset that straddles the gap.
        bars = list(_bars("100", "103", "99", count=35))
        del bars[-3]
        bars.insert(0, sr.DailyBar(bars[0].date - datetime.timedelta(days=7), bars[0].close, bars[0].volume))
        filler = {s.etf: _bars("100", "100", "100", count=35) for s in sr.SECTOR_UNIVERSE}
        filler["XLK"] = tuple(bars)
        self._load_universe(overrides=filler, spy_bars=_bars("100", "100", "100", count=35))
        status = sr.get_status()
        xlk = next(s for s in status["sectors"] if s["etf"] == "XLK")
        hist = xlk["flow_history"]
        # Gap sits between offsets 1 and 2: every raw offset >= 2 is misaligned -> None, so no 3-session
        # window is complete and smoothing fails closed (UI falls back to the raw flow_score).
        self.assertIsInstance(xlk["flow_score"], int)
        self.assertIsNone(xlk["flow_score_3d"])
        self.assertTrue(all(v is None for v in hist), hist)
        self.assertIsNone(xlk["flow_delta_1d"])
        self.assertIsNone(xlk["flow_delta_5d"])

    def test_council_summary_and_prehydration(self):
        import agent_framework

        self._load_universe()
        status = sr.get_status()
        summary = sr.council_summary(status=status)
        self.assertTrue(summary["available"])
        self.assertLess(len(json.dumps(summary, separators=(",", ":"))), 1400)
        self.assertIn("Not a rules.md mandate", summary["note"])

        raw = agent_framework.build_subagent_prehydration_json(
            [{"ticker": "SPY", "price": 500}], {}, "OPEN", sector_rotation=summary
        )
        self.assertIn("sector_rotation", json.loads(raw))

        logs = []
        with patch("sector_rotation.get_status", side_effect=RuntimeError("boom")):
            bad = sr.safe_council_summary(log=logs.append)
        self.assertEqual(bad["state"], sr.STATE_UNAVAILABLE)
        self.assertFalse(bad["available"])
        self.assertTrue(logs)

    def test_refresh_respects_rate_limit_cooldown_and_keeps_snapshot(self):
        self._load_universe()
        with patch("sector_rotation._http_get", return_value=SimpleNamespace(status_code=429, text="Too Many Requests")):
            ok = sr.refresh(force=True)
        self.assertFalse(ok)
        self.assertTrue(sr.YAHOO_THROTTLE.cooling_down())
        # Last good snapshot remains available
        self.assertTrue(sr.get_status()["available"])
        # Subsequent call skips HTTP while cooling down
        with patch("sector_rotation._http_get") as mock_get:
            self.assertFalse(sr.refresh(force=True))
            mock_get.assert_not_called()

    def test_routes_get_and_post_refresh(self):
        from fastapi.testclient import TestClient
        import web_server

        self._load_universe()
        client = TestClient(web_server.app, headers=_gem_session_headers())
        res = client.get("/api/analytics/sector_rotation")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["available"])
        self.assertEqual(len(body["sectors"]), 15)
        self.assertEqual(client.post("/api/analytics/sector_rotation").status_code, 405)

        with patch("sector_rotation._http_get", return_value=SimpleNamespace(status_code=200, text=_chart_json())):
            r2 = client.post("/api/analytics/sector_rotation/refresh")
        self.assertEqual(r2.status_code, 200)
        self.assertIn("alerts", r2.json())
        self.assertIn("alert_performance", r2.json())
        self.assertIn("thresholds", r2.json())

        # Threshold reset route restores defaults
        sr.update_thresholds({"held_outflow_min_strength": 60}, source="test")
        self.assertEqual(sr.get_thresholds()["held_outflow_min_strength"], 60)
        r3 = client.post("/api/analytics/sector_rotation/thresholds/reset")
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["thresholds"]["active"]["held_outflow_min_strength"], 45)


class TestThresholdsAndBacktestTuning(SectorRotationStateMixin, unittest.TestCase):
    def test_threshold_validation_persistence_owner_guard_and_reset(self):
        self.assertEqual(len(sr.SECTOR_ROTATION_PARAM_SPECS), 4)
        meta = sr.update_thresholds({"held_outflow_min_strength": 55, "early_inflow_min_rvol": "1.40"}, source="test")
        self.assertEqual(meta["active"]["held_outflow_min_strength"], 55)
        self.assertEqual(meta["active"]["early_inflow_min_rvol"], "1.40")
        self.assertEqual(meta["custom_count"], 2)
        self.assertIn("labels", meta)

        for bad in (
            {},
            {"unknown_param": 10},
            {"watch_min_rotation_index": 55},  # removed in 8->4 trim
            {"held_outflow_min_strength": 10},
            {"held_outflow_min_strength": True},
            {"early_inflow_min_rvol": 1.5},  # float rejected
            {"early_inflow_min_rvol": "9.99"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sr.validate_threshold_updates(bad)

        with patch("improvement_proposals.is_agent_caller", return_value=True):
            with self.assertRaises(PermissionError):
                sr.update_thresholds({"held_outflow_min_strength": 60})
            with self.assertRaises(PermissionError):
                sr.reset_thresholds()

        reset_meta = sr.reset_thresholds()
        self.assertEqual(reset_meta["custom_count"], 0)
        self.assertEqual(reset_meta["active"]["held_outflow_min_strength"], 45)

    def test_defensive_shift_does_not_fire_when_only_held_outflow_triggered_warning(self):
        status = {
            "available": True,
            "as_of_date": "2026-12-02",
            "state": sr.STATE_WARNING,
            "macro_tilt": sr.TILT_DEFENSIVE_SHIFT,
            "rotation_index": 30,  # below def_min_idx=45
            "defensive_tilt_5d_pct": "2.10",
            "thresholds": {"active": sr.default_thresholds()},
            "sectors": [{"etf": "SMH", "sector": "Semiconductors", "group": "offensive", "is_thematic": True, "rs_5d_pct": "-2.5", "price": "200.00"}],
            "held_outflow_warnings": [{"etf": "SMH", "sector": "Semiconductors", "phase": sr.PHASE_ROTATING_OUT, "strength_score": 55, "rs_5d_pct": "-2.5", "tickers": ["NVDA"]}],
            "early_inflows": [],
        }
        emitted = []
        sr.emit_alerts_if_needed(status, lambda **kw: emitted.append(kw) or kw)
        sigs = [e["extra"]["rotation_signal"] for e in emitted]
        self.assertEqual(sigs, ["held_outflow"])

    def test_all_three_alerts_emit_scorable_tickers_snapshots_and_backtest_separately(self):
        import pandas as pd
        import decision_backtester as db
        import web_server

        high_vols = [1000000] * 20 + [1800000] * 5
        overrides = {
            "XLK": _bars("100", "103", "99", volumes=high_vols),
            "XLC": _bars("100", "102", "99", volumes=high_vols),
            "XLY": _bars("100", "102", "98.5", volumes=high_vols),
            "SMH": _bars("100", "104", "99", volumes=high_vols),
            "XLV": _bars("100", "99", "103", volumes=high_vols),
            "XLP": _bars("100", "99", "102.5", volumes=high_vols),
            "XLU": _bars("100", "99", "103.5", volumes=high_vols),
            "XLRE": _bars("100", "99", "102", volumes=high_vols),
            "XBI": _bars("100", "95", "99", volumes=high_vols),
        }
        self._load_universe(overrides=overrides)
        status = sr.get_status(held_tickers=["NVDA"], watchlist_tickers=["REGN"])

        recorded = []
        mon = alert_monitor.AlertMonitor(state_path=os.path.join(self._tmpdir.name, "alerts.json"))
        mon.set_event_logger(recorded.append)
        with patch("alert_monitor.time.time", return_value=NOW_NY.timestamp()):
            count = sr.emit_alerts_if_needed(status, mon.record_external_event)
        self.assertEqual(count, 3)

        by_sig = {ev.get("rotation_signal"): ev for ev in recorded}
        self.assertEqual(set(by_sig.keys()), {"defensive_shift", "held_outflow", "early_inflow"})
        self.assertTrue(by_sig["defensive_shift"]["ticker"] in {"XLK", "XLY", "XLC"})
        # held_outflow emits on the ETF (SMH) while keeping held_tickers inside snapshot
        self.assertEqual(by_sig["held_outflow"]["ticker"], "SMH")
        self.assertEqual(by_sig["held_outflow"]["rotation_snapshot"]["held_tickers"], ["NVDA"])
        self.assertEqual(by_sig["early_inflow"]["ticker"], "XBI")
        for sig, ev in by_sig.items():
            self.assertIn("rotation_snapshot", ev, f"missing snapshot for {sig}")
            self.assertIn("strength_score", ev["rotation_snapshot"])
            self.assertIn("rs_5d_pct", ev["rotation_snapshot"])

        # Capture rows via web_server._log_alert_event into an in-memory decision_log
        decision_log = []
        fake_service = SimpleNamespace(append_decision_log=decision_log.append)
        with patch.object(web_server, "get_persistence_service", return_value=fake_service), \
             patch.object(web_server, "_live_spot_prices", return_value={"NVDA": 120.0}):
            for ev in recorded:
                self.assertTrue(web_server._log_alert_event(ev))
        self.assertEqual(len(decision_log), 3)
        for row in decision_log:
            self.assertNotIn("thresholds_at_fire", row["votes"])
            self.assertIn("rotation_snapshot", row["votes"])

        # Backtest 5 full trading sessions forward against SPY (reusing precomputed alert_bt)
        dates = pd.date_range("2026-12-02", periods=7, freq="B")
        spy_df = pd.DataFrame({"Close": [100, 100, 100, 100, 100, 100, 100], "High": [101]*7, "Low": [99]*7}, index=dates)
        xbi_df = pd.DataFrame({"Close": [102, 103, 104, 105, 106, 107.1, 108], "High": [108]*7, "Low": [101]*7}, index=dates)
        smh_df = pd.DataFrame({"Close": [120, 119, 118, 117, 116, 115.2, 115], "High": [121]*7, "Low": [114]*7}, index=dates)
        off_sym = by_sig["defensive_shift"]["ticker"]
        off_px = float(by_sig["defensive_shift"]["price"])
        off_df = pd.DataFrame({"Close": [off_px, off_px*1.01, off_px*1.02, off_px*1.02, off_px*1.03, off_px*1.03, off_px*1.04], "High": [off_px*1.05]*7, "Low": [off_px*0.99]*7}, index=dates)
        hist_map = {"SPY": spy_df, "XBI": xbi_df, "SMH": smh_df, off_sym: off_df}

        alert_bt = db.backtest_alert_log(decision_log, history_provider=lambda s: hist_map.get(s))
        summary = db.summarize_rotation_alert_backtest(decision_log, alert_backtest=alert_bt)
        self.assertEqual(summary["total_logged"], 3)
        self.assertEqual(summary["evaluated_count"], 3)
        self.assertEqual(summary["by_signal"]["held_outflow"]["hits"], 1)
        self.assertEqual(summary["by_signal"]["early_inflow"]["hits"], 1)
        self.assertEqual(summary["by_signal"]["defensive_shift"]["false_alarms"], 1)
        self.assertIsNotNone(summary["by_signal"]["held_outflow"]["hit_avg_strength"])
        self.assertIsNotNone(summary["by_signal"]["defensive_shift"]["false_alarm_avg_strength"])

    def test_review_rotation_tune_strict_extraction_cap_stale_conflict_and_sample_gate(self):
        import improvement_proposals as ip
        import web_server

        reply = (
            "### 📝 Notes\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=70 — Outside section should be ignored.\n\n"
            "### 🎯 Actionable Recommendations\n"
            "```\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=75 — Inside fence should be ignored.\n"
            "```\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=60, early_inflow_min_rvol=1.35 — "
            "Raise outflow strength and inflow volume cutoffs. Justification: 5 of 6 false alarms fired low.\n"
            "- [ROTATION_TUNE] defensive_shift_min_index=55 — Raise defensive shift index. Justification: noisy.\n"
            "- [ROTATION_TUNE] early_inflow_min_strength=75 — Third valid line capped out.\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=60, trailing garbage — Malformed token ignored.\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=60, held_outflow_min_strength=65 — Duplicate key ignored.\n"
            "- [ROTATION_TUNE] held_outflow_min_strength=999 — Out of bounds should be ignored.\n"
            "- [ROTATION_TUNE] bogus_key=12 — Unknown key should be ignored.\n"
        )
        extracted = ip.extract_rotation_tune_proposals(reply)
        self.assertEqual(len(extracted), 2)
        self.assertEqual(extracted[0]["changes"], {"held_outflow_min_strength": 60, "early_inflow_min_rvol": "1.35"})
        self.assertEqual(extracted[1]["changes"], {"defensive_shift_min_index": 55})

        store = ip.ImprovementProposalStore(store_path=os.path.join(self._tmpdir.name, "imp.json"))
        rec = store.stage_rotation_tuning(
            extracted[0]["changes"], extracted[0]["text"], justification=extracted[0]["justification"]
        )
        self.assertEqual(rec["kind"], ip.KIND_ROTATION_TUNING)
        self.assertEqual(rec["previous_values"]["held_outflow_min_strength"], 45)

        # Overlapping key supersedes the previous pending card
        rec2 = store.stage_rotation_tuning({"held_outflow_min_strength": 65}, "Newer outflow threshold.")
        self.assertEqual(store.get(rec["id"])["status"], "superseded")

        # Stale previous_values rejects apply()
        sr.update_thresholds({"held_outflow_min_strength": 50}, source="manual_change")
        with self.assertRaises(ip.ImprovementStateError):
            store.apply(rec2["id"])
        sr.reset_thresholds()

        # Re-stage & verify agent blocked, owner succeeds
        rec3 = store.stage_rotation_tuning(
            {"held_outflow_min_strength": 60, "early_inflow_min_rvol": "1.35"}, "Raise thresholds."
        )
        with patch("improvement_proposals.is_agent_caller", return_value=True):
            with self.assertRaises(PermissionError):
                store.apply(rec3["id"])

        applied = store.apply(rec3["id"])
        self.assertEqual(applied["status"], ip.STATUS_APPLIED)
        self.assertEqual(sr.get_thresholds()["held_outflow_min_strength"], 60)
        self.assertEqual(sr.get_thresholds()["early_inflow_min_rvol"], "1.35")

        # Server-side evaluated >= 5 sample gate skips under-sampled buckets
        store2 = ip.ImprovementProposalStore(store_path=os.path.join(self._tmpdir.name, "imp2.json"))
        low_perf = {"by_signal": {"held_outflow": {"evaluated": 4}, "early_inflow": {"evaluated": 5}}}
        with patch.object(web_server, "IMPROVEMENT_STORE", store2):
            staged = web_server._stage_review_rule_proposals(reply, "turn-test", rot_perf=low_perf)
        self.assertEqual(staged, [])

    def test_drone_ticker_sector_mapping_and_ticker_sectors_contract(self):
        ext_map = {}
        for sym in ("UMAC", "XTND", "AVEX", "KOPN", "RCAT", "DPRO", "ONDS", "AVAV", "KTOS"):
            self.assertEqual(sr._resolve_ticker_sector(sym, ext_map), "Aerospace & Defense", f"{sym} should map to ITA")
        self.assertEqual(sr._resolve_ticker_sector("AKAM", ext_map), "Technology")
        self.assertEqual(sr._resolve_ticker_sector("DFTX", ext_map), "Biotech")
        self.assertEqual(sr._resolve_ticker_sector("FRVO", ext_map), "Utilities")
        self.assertEqual(sr._resolve_ticker_sector("PDYN", ext_map), "AI & Data")
        self.assertEqual(sr._resolve_ticker_sector("JOBY", ext_map), "Industrials")

        self._load_universe({
            "ITA": _bars("100", "100", "104", volumes=[1000000] * 20 + [1500000] * 5),
            "XBI": _bars("100", "102", "98", volumes=[1000000] * 25),
        })
        status = sr.get_status(held_tickers=["UMAC", "REGN", "ZZZZ"], watchlist_tickers=["FRVO"])
        self.assertTrue(status["available"])
        ts = status["ticker_sectors"]
        self.assertEqual(ts["UMAC"]["sector"], "Aerospace & Defense")
        self.assertEqual(ts["UMAC"]["etf"], "ITA")
        self.assertTrue(ts["UMAC"]["available"])
        self.assertIsInstance(ts["UMAC"]["strength_score"], int)
        self.assertIsInstance(ts["UMAC"]["flow_score"], int)
        ita_row = next(r for r in status["sectors"] if r["etf"] == "ITA")
        self.assertIn("flow_delta_5d", ts["UMAC"])
        self.assertEqual(ts["UMAC"]["flow_delta_5d"], ita_row["flow_delta_5d"])
        self.assertEqual(ts["UMAC"]["flow_score_3d"], ita_row["flow_score_3d"])
        self.assertIsNone(ts["ZZZZ"]["flow_score_3d"])
        self.assertIn("flow_delta_5d", ts["ZZZZ"])
        self.assertIsNone(ts["ZZZZ"]["flow_delta_5d"])
        self.assertEqual(ts["REGN"]["sector"], "Biotech")
        self.assertEqual(ts["REGN"]["etf"], "XBI")
        self.assertEqual(ts["FRVO"]["sector"], "Utilities")
        self.assertEqual(ts["FRVO"]["etf"], "XLU")
        self.assertEqual(ts["ZZZZ"]["sector"], "Other")
        self.assertFalse(ts["ZZZZ"]["available"])
        self.assertIsNone(ts["ZZZZ"]["etf"])

    def test_lookup_and_cache_ticker_sectors_yahoo_aliases_and_throttle(self):
        responses = {
            "NEWFIN": SimpleNamespace(
                status_code=200,
                text=json.dumps({
                    "quotes": [{
                        "symbol": "NEWFIN",
                        "sectorDisp": "Financial Services",
                        "industryDisp": "Asset Management",
                    }]
                }),
            ),
            "NEWBIO": SimpleNamespace(
                status_code=200,
                text=json.dumps({
                    "quotes": [{
                        "symbol": "NEWBIO",
                        "sectorDisp": "Healthcare",
                        "industryDisp": "Biotechnology",
                    }]
                }),
            ),
            "NEWDEF": SimpleNamespace(
                status_code=200,
                text=json.dumps({
                    "quotes": [{
                        "symbol": "NEWDEF",
                        "sectorDisp": "Industrials",
                        "industryDisp": "Aerospace & Defense",
                    }]
                }),
            ),
        }
        calls = []

        def fake_get(url, timeout=5.0):
            calls.append(url)
            for sym, resp in responses.items():
                if f"q={sym}&" in url:
                    return resp
            return SimpleNamespace(status_code=404, text="{}")

        with patch("sector_rotation._http_get", side_effect=fake_get):
            resolved = sr.lookup_and_cache_ticker_sectors(["NEWFIN", "NEWBIO", "NEWDEF", "UMAC"])
            self.assertEqual(resolved, {
                "NEWFIN": "Financials",
                "NEWBIO": "Biotech",
                "NEWDEF": "Aerospace & Defense",
            })
            # UMAC is already in curated fallback map so only 3 lookups happen.
            self.assertEqual(len(calls), 3)
            # Second call hits disk cache (zero extra HTTP calls).
            again = sr.lookup_and_cache_ticker_sectors(["NEWFIN", "NEWBIO", "NEWDEF"])
            self.assertEqual(again, {})
            self.assertEqual(len(calls), 3)

        # Verify persisted entries merge into _load_external_sector_map()
        ext = sr._load_external_sector_map()
        self.assertEqual(ext["NEWFIN"], "Financials")
        self.assertEqual(ext["NEWBIO"], "Biotech")
        self.assertEqual(ext["NEWDEF"], "Aerospace & Defense")

        # HTTP 429 records throttle cooldown and fails closed without corrupting cache
        with patch("sector_rotation._http_get", return_value=SimpleNamespace(status_code=429, text="")):
            rl_out = sr.lookup_and_cache_ticker_sectors(["RATEHIT"])
        self.assertEqual(rl_out, {})
        self.assertTrue(sr.YAHOO_THROTTLE.cooling_down())


if __name__ == "__main__":
    unittest.main()
