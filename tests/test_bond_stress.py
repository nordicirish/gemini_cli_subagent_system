"""
Rates + Credit Stress monitor (python/bond_stress.py): FRED CSV parsing, fail-closed freshness,
both-rising classification, refresh failure handling, and the read-only HTTP route.
"""

import datetime
import json
import os
import sys
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import bond_stress  # noqa: E402
from bond_stress import BondStressError  # noqa: E402

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
LATEST_DATE = datetime.date(2026, 12, 1)


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


def _csv(series_id, values, end=LATEST_DATE, header_date="observation_date"):
    """Builds FRED-style CSV with one row per business day ending at `end` (oldest first)."""
    dates = []
    d = end
    while len(dates) < len(values):
        if d.weekday() < 5:
            dates.append(d)
        d -= datetime.timedelta(days=1)
    dates.reverse()
    rows = [f"{header_date},{series_id}"] + [f"{dt.isoformat()},{v}" for dt, v in zip(dates, values)]
    return "\n".join(rows) + "\n"


def _ramp(start, end, n=21):
    """n values moving linearly from start to end (percent strings, 2dp)."""
    s, e = Decimal(start), Decimal(end)
    step = (e - s) / (n - 1)
    return [str((s + step * i).quantize(Decimal("0.01"))) for i in range(n)]


class BondStateMixin:
    def setUp(self):
        super().setUp()
        self._saved = (dict(bond_stress._latest), bond_stress._last_error)
        bond_stress._latest.clear()
        bond_stress._last_error = None
        clock = patch("bond_stress._utc_now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def tearDown(self):
        bond_stress._latest.clear()
        bond_stress._latest.update(self._saved[0])
        bond_stress._last_error = self._saved[1]
        super().tearDown()

    def _load(self, yield_values, spread_values, yield_end=LATEST_DATE, spread_end=LATEST_DATE):
        for sid, vals, end in ((bond_stress.YIELD_SERIES, yield_values, yield_end),
                               (bond_stress.SPREAD_SERIES, spread_values, spread_end)):
            bond_stress._latest[sid] = bond_stress.SeriesSnapshot(
                sid, bond_stress.parse_fred_csv(_csv(sid, vals, end), sid), "2026-12-02T15:00:00Z")


class TestParseFredCsv(unittest.TestCase):
    def test_parses_decimals_and_skips_missing_prints(self):
        text = "observation_date,DGS10\n2026-11-26,.\n2026-11-27,4.10\n2026-11-30,\n2026-12-01,4.15\n"
        obs = bond_stress.parse_fred_csv(text, "DGS10")
        self.assertEqual([o.date.isoformat() for o in obs], ["2026-11-27", "2026-12-01"])
        self.assertEqual(obs[-1].value, Decimal("4.15"))
        self.assertIsInstance(obs[-1].value, Decimal)

    def test_accepts_legacy_date_header(self):
        obs = bond_stress.parse_fred_csv("DATE,DGS10\n2026-12-01,4.15\n", "DGS10")
        self.assertEqual(len(obs), 1)

    def test_rejects_wrong_series_header(self):
        with self.assertRaises(BondStressError):
            bond_stress.parse_fred_csv("observation_date,DGS2\n2026-12-01,4.15\n", "DGS10")

    def test_rejects_malformed_and_insane_values(self):
        for bad in ("abc", "NaN", "999", "-20"):
            with self.subTest(bad=bad), self.assertRaises(BondStressError):
                bond_stress.parse_fred_csv(f"observation_date,DGS10\n2026-12-01,{bad}\n", "DGS10")

    def test_rejects_empty_and_bad_dates(self):
        with self.assertRaises(BondStressError):
            bond_stress.parse_fred_csv("observation_date,DGS10\n2026-12-01,.\n", "DGS10")
        with self.assertRaises(BondStressError):
            bond_stress.parse_fred_csv("observation_date,DGS10\n12/01/2026,4.1\n", "DGS10")


class TestClassify(unittest.TestCase):
    def test_thresholds(self):
        c = bond_stress.classify
        self.assertEqual(c(Decimal("25"), Decimal("50")), "WARNING")
        self.assertEqual(c(Decimal("24"), Decimal("80")), "WATCH")
        self.assertEqual(c(Decimal("10"), Decimal("15")), "WATCH")
        self.assertEqual(c(Decimal("40"), Decimal("14")), "CALM")   # rates alone are not the signal
        self.assertEqual(c(Decimal("9"), Decimal("90")), "CALM")    # spreads alone are not the signal
        self.assertEqual(c(Decimal("-30"), Decimal("-30")), "CALM")


class TestGetStatus(BondStateMixin, unittest.TestCase):
    def test_unavailable_before_first_fetch(self):
        status = bond_stress.get_status()
        self.assertFalse(status["available"])
        self.assertEqual(status["state"], "UNAVAILABLE")
        self.assertIsNone(status["both_rising"])
        self.assertIn("no data fetched yet", status["reason"])

    def test_warning_when_both_rise_sharply(self):
        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        status = bond_stress.get_status()
        self.assertTrue(status["available"])
        self.assertEqual(status["state"], "WARNING")
        self.assertTrue(status["both_rising"])
        y = status["series"]["DGS10"]
        self.assertEqual(y["change_bp"], "30")
        self.assertEqual(y["latest_pct"], "4.30")
        self.assertEqual(y["latest_date"], "2026-12-01")
        self.assertEqual(status["series"]["BAMLH0A0HYM2"]["change_bp"], "60")

    def test_watch_and_calm(self):
        self._load(_ramp("4.00", "4.12"), _ramp("3.00", "3.20"))
        self.assertEqual(bond_stress.get_status()["state"], "WATCH")
        self._load(_ramp("4.00", "4.40"), _ramp("3.20", "3.00"))
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "CALM")
        self.assertFalse(status["both_rising"])

    def test_compares_against_observation_lookback_obs_back(self):
        values = ["9.00"] * 5 + _ramp("4.00", "4.30")  # older noise must be ignored
        self._load(values, _ramp("3.00", "3.60"))
        self.assertEqual(bond_stress.get_status()["series"]["DGS10"]["change_bp"], "30")

    def test_stale_series_fails_closed(self):
        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"), spread_end=datetime.date(2026, 11, 20))
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "UNAVAILABLE")
        self.assertIn("BAMLH0A0HYM2", status["reason"])
        self.assertFalse(status["series"]["BAMLH0A0HYM2"]["available"])
        self.assertTrue(status["series"]["DGS10"]["available"])

    def test_insufficient_history_fails_closed(self):
        self._load(_ramp("4.00", "4.30", n=10), _ramp("3.00", "3.60"))
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "UNAVAILABLE")
        self.assertIn("only 10 observations", status["reason"])


class TestRefresh(BondStateMixin, unittest.TestCase):
    def test_refresh_fetches_both_series(self):
        urls = []

        def fake_get(url, timeout):
            urls.append(url)
            sid = bond_stress.YIELD_SERIES if "DGS10" in url else bond_stress.SPREAD_SERIES
            vals = _ramp("4.00", "4.30") if sid == bond_stress.YIELD_SERIES else _ramp("3.00", "3.60")
            return SimpleNamespace(status_code=200, text=_csv(sid, vals))

        with patch("bond_stress._http_get", side_effect=fake_get):
            self.assertTrue(bond_stress.refresh())
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(u.startswith("https://fred.stlouisfed.org/") and "cosd=2026-10-03" in u for u in urls))
        self.assertTrue(all("api_key" not in u for u in urls))
        self.assertEqual(bond_stress.get_status()["state"], "WARNING")

    def test_failed_refresh_keeps_last_good_snapshot(self):
        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        logs = []
        with patch("bond_stress._http_get", return_value=SimpleNamespace(status_code=503, text="")):
            self.assertFalse(bond_stress.refresh(log=logs.append))
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "WARNING")
        self.assertIn("FRED HTTP 503", status["last_error"])
        self.assertTrue(logs and "FRED refresh failed" in logs[0])

    def test_network_exception_is_contained(self):
        with patch("bond_stress._http_get", side_effect=OSError("offline")):
            self.assertFalse(bond_stress.refresh())
        self.assertEqual(bond_stress.get_status()["state"], "UNAVAILABLE")


class TestCouncilSummary(BondStateMixin, unittest.TestCase):
    def test_available_summary_is_compact_and_exact(self):
        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        summary = bond_stress.council_summary()
        self.assertEqual(summary["state"], "WARNING")
        self.assertTrue(summary["both_rising"])
        self.assertEqual(summary["yield_10y"], {"latest_pct": "4.30", "prior_pct": "4.00", "change_bp": "30", "as_of": "2026-12-01"})
        self.assertEqual(summary["hy_oas"]["change_bp"], "60")
        self.assertIn("Not a rules.md mandate", summary["note"])
        self.assertNotIn("reason", summary)
        self.assertLess(len(json.dumps(summary, separators=(",", ":"))), 1024)

    def test_unavailable_summary_says_unknown_not_calm(self):
        summary = bond_stress.council_summary()
        self.assertEqual(summary["state"], "UNAVAILABLE")
        self.assertIsNone(summary["both_rising"])
        self.assertIn("no data fetched yet", summary["reason"])
        self.assertNotIn("yield_10y", summary)

    def test_safe_summary_never_raises(self):
        logs = []
        with patch("bond_stress.get_status", side_effect=RuntimeError("boom")):
            summary = bond_stress.safe_council_summary(log=logs.append)
        self.assertEqual(summary["state"], "UNAVAILABLE")
        self.assertTrue(logs and "boom" in logs[0])

    def test_subagent_prehydration_carries_signal(self):
        import agent_framework

        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        raw = agent_framework.build_subagent_prehydration_json(
            [{"ticker": "SPY", "price": 600}], {"cash": "1"}, "OPEN",
            rates_credit_stress=bond_stress.council_summary(),
        )
        self.assertEqual(json.loads(raw)["rates_credit_stress"]["state"], "WARNING")
        no_signal = json.loads(agent_framework.build_subagent_prehydration_json([], {}, "OPEN"))
        self.assertNotIn("rates_credit_stress", no_signal)


class TestBondStressRoute(BondStateMixin, unittest.TestCase):
    def test_http_route_is_read_only_and_json_safe(self):
        from fastapi.testclient import TestClient
        import web_server

        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        client = TestClient(web_server.app, headers=_gem_session_headers())
        res = client.get("/api/analytics/bond_stress")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["state"], "WARNING")
        self.assertEqual(body["series"]["DGS10"]["change_bp"], "30")
        self.assertEqual(client.post("/api/analytics/bond_stress").status_code, 405)


if __name__ == "__main__":
    unittest.main()
