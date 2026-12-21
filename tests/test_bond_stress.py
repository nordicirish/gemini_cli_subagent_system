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


class TestTreasuryAndFredApiParsers(unittest.TestCase):
    def test_treasury_csv_reads_the_10y_column(self):
        text = ('Date,"1 Mo","10 Yr","30 Yr"\n12/18/2026,4.31,4.98,5.37\n12/17/2026,4.31,4.99,5.38\n'
                '12/16/2026,4.30,N/A,5.30\n')
        obs = bond_stress.parse_treasury_csv(text)
        self.assertEqual([(o.date.isoformat(), o.value) for o in obs],
                         [("2026-12-17", Decimal("4.99")), ("2026-12-18", Decimal("4.98"))])

    def test_treasury_csv_rejects_bad_header_dates_and_values(self):
        for text in ('Date,"1 Mo"\n12/18/2026,4.31\n', 'Day,"10 Yr"\n12/18/2026,4.98\n',
                     'Date,"10 Yr"\n2026-12-18,4.98\n', 'Date,"10 Yr"\n12/18/2026,abc\n', 'Date,"10 Yr"\n12/18/2026,99\n'):
            with self.assertRaises(BondStressError, msg=text):
                bond_stress.parse_treasury_csv(text)

    def test_fred_api_json(self):
        text = json.dumps({"observations": [{"date": "2026-12-16", "value": "3.70"}, {"date": "2026-12-17", "value": "."},
                                            {"date": "2026-12-18", "value": "3.71"}]})
        obs = bond_stress.parse_fred_api_json(text, "BAMLH0A0HYM2")
        self.assertEqual([o.value for o in obs], [Decimal("3.70"), Decimal("3.71")])
        for bad in ("not json", "{}", json.dumps({"observations": []}), json.dumps({"observations": [{"date": "x", "value": "1"}]}),
                    json.dumps({"error_code": 400, "error_message": "Bad Request"})):
            with self.assertRaises(BondStressError):
                bond_stress.parse_fred_api_json(bad, "BAMLH0A0HYM2")


class TestFredApiKey(unittest.TestCase):
    KEY = "0123456789abcdef0123456789abcdef"

    def _env_file(self, text):
        import tempfile
        fd, path = tempfile.mkstemp(suffix=".env")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_environment_wins_then_env_file(self):
        path = self._env_file(f'OTHER=1\nFRED_API_KEY="{"f" * 32}"\n')
        with patch.dict(os.environ, {"FRED_API_KEY": self.KEY}):
            self.assertEqual(bond_stress.load_fred_api_key(path), self.KEY)
        with patch.dict(os.environ, {"FRED_API_KEY": ""}):
            self.assertEqual(bond_stress.load_fred_api_key(path), "f" * 32)
            self.assertEqual(bond_stress.load_fred_api_key(self._env_file(f"export FRED_API_KEY={self.KEY}\n")), self.KEY)

    def test_missing_or_malformed_key_is_none(self):
        with patch.dict(os.environ, {"FRED_API_KEY": ""}):
            self.assertIsNone(bond_stress.load_fred_api_key(os.path.join(os.path.dirname(__file__), "no_such.env")))
            for bad in ("FRED_API_KEY=\n", "FRED_API_KEY=short\n", f"FRED_API_KEY={self.KEY.upper()}\n",
                        f"# FRED_API_KEY={self.KEY}\n", f"FRED_API_KEY={self.KEY}x\n"):
                self.assertIsNone(bond_stress.load_fred_api_key(self._env_file(bad)), bad)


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


def _treasury_csv(values, end=LATEST_DATE):
    """Treasury daily yield curve CSV (newest first, MM/DD/YYYY) with the 10Y in the "10 Yr" column."""
    dates, d = [], end
    while len(dates) < len(values):
        if d.weekday() < 5:
            dates.append(d)
        d -= datetime.timedelta(days=1)
    rows = ['Date,"1 Mo","2 Yr","10 Yr","30 Yr"']
    for dt, v in zip(dates, reversed(values)):
        rows.append(f"{dt.strftime('%m/%d/%Y')},4.30,4.80,{v},5.40")
    return "\n".join(rows) + "\n"


def _fred_api_json(values, end=LATEST_DATE):
    csv_text = _csv(bond_stress.SPREAD_SERIES, values, end)
    obs = [{"date": line.split(",")[0], "value": line.split(",")[1]} for line in csv_text.strip().splitlines()[1:]]
    return json.dumps({"observations": obs})


FAKE_KEY = "0123456789abcdef0123456789abcdef"


class TestRefresh(BondStateMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        key = patch("bond_stress.load_fred_api_key", return_value=FAKE_KEY)
        key.start()
        self.addCleanup(key.stop)

    def test_refresh_uses_treasury_and_fred_api(self):
        calls = []

        def fake_get(url, timeout, params=None):
            calls.append((url, params))
            if url.startswith("https://home.treasury.gov/"):
                return SimpleNamespace(status_code=200, text=_treasury_csv(_ramp("4.00", "4.30")))
            return SimpleNamespace(status_code=200, text=_fred_api_json(_ramp("3.00", "3.60")))

        with patch("bond_stress._http_get", side_effect=fake_get):
            self.assertTrue(bond_stress.refresh())
        self.assertEqual([u.split("/")[2] for u, _ in calls], ["home.treasury.gov", "api.stlouisfed.org"])
        self.assertIn("/2026/", calls[0][0])
        self.assertEqual(calls[1][1], {"series_id": "BAMLH0A0HYM2", "api_key": FAKE_KEY, "file_type": "json",
                                       "observation_start": "2026-10-03"})
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "WARNING")
        self.assertEqual(status["series"]["DGS10"]["source"], bond_stress.SOURCE_TREASURY)
        self.assertEqual(status["series"]["BAMLH0A0HYM2"]["source"], bond_stress.SOURCE_FRED_API)
        self.assertNotIn(FAKE_KEY, json.dumps(status))
        self.assertNotIn(FAKE_KEY, json.dumps(bond_stress.council_summary()))

    def test_treasury_adds_previous_year_early_in_january(self):
        years = []
        jan = datetime.datetime(2027, 1, 6, 15, 0, tzinfo=UTC)

        def fake_get(url, timeout, params=None):
            year = url.split("daily-treasury-rates.csv/")[1].split("/")[0]
            years.append(year)
            if year == "2027":
                return SimpleNamespace(status_code=200, text=_treasury_csv(["4.40", "4.41", "4.42"], datetime.date(2027, 1, 5)))
            return SimpleNamespace(status_code=200, text=_treasury_csv(_ramp("4.00", "4.30"), datetime.date(2026, 12, 31)))

        with patch("bond_stress._utc_now", return_value=jan), patch("bond_stress._http_get", side_effect=fake_get):
            snap = bond_stress._fetch_treasury_10y()
        self.assertEqual(years, ["2027", "2026"])
        self.assertEqual(snap.observations[-1].date, datetime.date(2027, 1, 5))
        self.assertGreaterEqual(len(snap.observations), bond_stress.LOOKBACK_OBS + 1)

    def test_fred_api_errors_never_carry_the_key(self):
        def boom(url, timeout, params=None):
            raise OSError(f"connection failed for {url}?api_key={params['api_key']}")

        for side_effect in (boom, lambda url, timeout, params=None: SimpleNamespace(status_code=400, text="")):
            with self.assertRaises(BondStressError) as ctx:
                with patch("bond_stress._http_get", side_effect=side_effect):
                    bond_stress._fetch_fred_api("BAMLH0A0HYM2", FAKE_KEY)
            self.assertNotIn(FAKE_KEY, str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)
            self.assertTrue(ctx.exception.__suppress_context__ or ctx.exception.__context__ is None)

    def test_without_key_spread_falls_back_to_csv_and_says_how_to_fix(self):
        def fake_get(url, timeout, params=None):
            if url.startswith("https://home.treasury.gov/"):
                return SimpleNamespace(status_code=200, text=_treasury_csv(_ramp("4.00", "4.30")))
            self.assertTrue(url.startswith("https://fred.stlouisfed.org/graph/fredgraph.csv"))
            return SimpleNamespace(status_code=403, text="")

        with patch("bond_stress.load_fred_api_key", return_value=None), \
             patch("bond_stress._http_get", side_effect=fake_get):
            self.assertFalse(bond_stress.refresh())
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "UNAVAILABLE")
        self.assertTrue(status["series"]["DGS10"]["available"])
        self.assertIn("FRED HTTP 403", status["last_error"])
        self.assertIn("add FRED_API_KEY to .env", status["last_error"])

    def test_failed_refresh_keeps_last_good_snapshot(self):
        self._load(_ramp("4.00", "4.30"), _ramp("3.00", "3.60"))
        logs = []
        with patch("bond_stress._http_get", return_value=SimpleNamespace(status_code=503, text="")):
            self.assertFalse(bond_stress.refresh(log=logs.append))
        status = bond_stress.get_status()
        self.assertEqual(status["state"], "WARNING")
        self.assertIn("Treasury HTTP 503", status["last_error"])
        self.assertIn("FRED API HTTP 503", status["last_error"])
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
        self.assertIn("Rule A-3 applies", summary["note"])
        from analytics_engine import A3_NEW_BUY_CAPS
        for state, cap in A3_NEW_BUY_CAPS.items():  # the note must quote the caps the engine applies
            self.assertIn(state, summary["note"])
            self.assertIn(f"{int(cap * 100)}%", summary["note"])
        self.assertNotIn("does not change", summary["note"])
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
