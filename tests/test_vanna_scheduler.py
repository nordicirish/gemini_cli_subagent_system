"""Tests for the local vanna / vol-surface auto-refresh scheduler."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from colab_jobs import ColabJobManager  # noqa: E402
import vanna_scheduler  # noqa: E402
from vanna_scheduler import VannaScheduler, auto_refresh_enabled  # noqa: E402


class _Service:
    def __init__(self, portfolio=None, watchlist=None):
        self._portfolio = portfolio if portfolio is not None else [
            {"ticker": "NVDA", "shares": 10, "wac": 100.0},
            {"ticker": "SOLD", "shares": 0, "wac": 5.0},
        ]
        self._watchlist = watchlist if watchlist is not None else ["amd", "^VIX"]

    def get_portfolio_basket(self):
        return {"portfolio": self._portfolio}

    def get_watchlist(self):
        return self._watchlist


def _surface(sym="NVDA"):
    return {
        "schema_version": "2.0",
        "generated_at_utc": "2026-12-01T15:00:00Z",
        "source": "google_colab_mcp",
        "tickers": {sym: {"vanna_exposure": 1.5}},
    }


class TestVannaScheduler(unittest.TestCase):
    def setUp(self):
        self.manager = ColabJobManager(client_factory=lambda cfg: None, service_provider=lambda: _Service())
        self.worker_inputs = []
        self.imported = []
        self.session = "OPEN"
        self.stale = False

    def _scheduler(self, worker=None, service=None):
        def _default_worker(inputs):
            self.worker_inputs.append(inputs)
            return _surface()

        return VannaScheduler(
            market_status=lambda: self.session,
            job_manager_provider=lambda: self.manager,
            service_provider=lambda: service or _Service(),
            worker=worker or _default_worker,
            importer=lambda t, payload: self.imported.append((t, payload)) or {"status": "success"},
            artifact_status=lambda t: {"freshness": {"stale": self.stale}},
        )

    def test_runs_only_while_open_or_stale_at_startup(self):
        sch = self._scheduler()
        self.assertTrue(sch.should_run())
        for session in ("PRE-MARKET", "AFTER-HOURS", "CLOSED"):
            self.session = session
            self.assertFalse(sch.should_run(), session)
            self.assertFalse(sch.should_run(startup=True), f"{session} fresh cache")
        self.stale = True
        self.assertTrue(sch.should_run(startup=True), "stale cache refreshes once at startup")
        self.assertFalse(sch.should_run(), "but not on later off-hours ticks")

    def test_run_once_sends_ticker_strings_only_and_tags_source(self):
        res = self._scheduler().run_once()
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(len(self.worker_inputs), 1)
        self.assertEqual(self.worker_inputs[0]["symbols"], ["NVDA", "AMD"])  # no 0-share rows, no ^indices
        self.assertEqual(set(self.worker_inputs[0].keys()), {"symbols", "requested_at_utc"})
        artifact_type, payload = self.imported[0]
        self.assertEqual(artifact_type, "vol_surface")
        self.assertEqual(payload["source"], "local_scheduler")
        self.assertEqual(self.manager._active_by_type, {}, "slot released after the run")

    def test_skips_when_a_colab_vol_surface_job_is_running(self):
        self.assertTrue(self.manager.try_reserve_job_slot("vol_surface", "colab-job"))
        res = self._scheduler().run_once()
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(self.worker_inputs, [])
        self.assertEqual(self.manager._active_by_type["vol_surface"], "colab-job", "foreign slot untouched")

    def test_empty_or_failed_worker_keeps_previous_cache_and_releases_slot(self):
        def _boom(_inputs):
            raise RuntimeError("yahoo down")

        for worker, reason in ((lambda _i: {"tickers": {}}, "empty"), (_boom, "yahoo down")):
            with self.subTest(reason=reason):
                res = self._scheduler(worker=worker).run_once()
                self.assertEqual(res["status"], "failed")
                self.assertIn(reason, res["reason"])
                self.assertEqual(self.imported, [])
                self.assertEqual(self.manager._active_by_type, {})

    def test_no_symbols_skips_worker(self):
        res = self._scheduler(service=_Service(portfolio=[], watchlist=[])).run_once()
        self.assertEqual(res, {"status": "skipped", "reason": "no_symbols"})
        self.assertEqual(self.worker_inputs, [])

    def test_slot_reservation_blocks_colab_submit(self):
        self.assertTrue(self.manager.try_reserve_job_slot("vol_surface", "local-1"))
        self.assertFalse(self.manager.try_reserve_job_slot("vol_surface", "local-2"))
        self.manager.release_job_slot("vol_surface", "local-2")  # not the owner: no-op
        self.assertEqual(self.manager._active_by_type["vol_surface"], "local-1")
        self.manager.release_job_slot("vol_surface", "local-1")
        self.assertEqual(self.manager._active_by_type, {})
        with self.assertRaises(ValueError):
            self.manager.try_reserve_job_slot("bogus", "x")

    def test_auto_refresh_env_opt_out(self):
        self.assertTrue(auto_refresh_enabled({}))
        for off in ("0", "false", "OFF", "no"):
            self.assertFalse(auto_refresh_enabled({"VANNA_AUTO_REFRESH": off}))

    def test_status_reports_last_run(self):
        sch = self._scheduler()
        sch.run_once()
        st = sch.status()
        self.assertEqual(st["last_run"]["state"], "succeeded")
        self.assertEqual(st["interval_seconds"], vanna_scheduler.DEFAULT_INTERVAL_SECONDS)
        self.assertFalse(st["enabled"])


if __name__ == "__main__":
    unittest.main()
