"""Tests for the local vanna / vol-surface scheduler (paced fetch + live-spot recompute)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from colab_jobs import ColabJobManager  # noqa: E402
import vanna_scheduler  # noqa: E402
from vanna_scheduler import VannaScheduler, auto_refresh_enabled  # noqa: E402
from yahoo_throttle import YahooThrottle, is_rate_limit_error  # noqa: E402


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


class _Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _chains():
    return [{"dte": 30.0, "calls": [{"strike": 100.0, "impliedVolatility": 0.4, "openInterest": 10}], "puts": []}]


def _rate_limit_error():
    return type("YFRateLimitError", (Exception,), {})("Too Many Requests. Rate limited.")


class TestVannaScheduler(unittest.TestCase):
    def setUp(self):
        self.manager = ColabJobManager(client_factory=lambda cfg: None, service_provider=lambda: _Service())
        self.worker_inputs = []
        self.imported = []
        self.fetched = []
        self.sleeps = []
        self.session = "OPEN"
        self.stale = False
        self.clock = _Clock()
        self.mono = _Clock(500.0)
        self.throttle = YahooThrottle(clock=self.mono)
        self.spots = {"NVDA": 120.0}

    def _scheduler(self, worker=None, service=None, raw_fetch=None, compute=None):
        def _default_worker(inputs, chain_fetcher=None):
            # Mirrors run_vol_surface_job: per-symbol fetch, errors skipped.
            self.worker_inputs.append(inputs)
            tickers = {}
            for sym in inputs["symbols"]:
                try:
                    fetched = chain_fetcher(sym)
                except Exception:
                    continue
                if fetched:
                    tickers[sym] = {"vanna_exposure": 1.0, "atm_iv_30d": 42.0}
            return {"schema_version": "2.0", "generated_at_utc": "2026-12-01T15:00:00Z", "tickers": tickers}

        def _default_raw_fetch(sym):
            self.fetched.append(sym)
            return (100.0, _chains())

        return VannaScheduler(
            market_status=lambda: self.session,
            job_manager_provider=lambda: self.manager,
            service_provider=lambda: service or _Service(),
            worker=worker or _default_worker,
            raw_chain_fetcher=raw_fetch or _default_raw_fetch,
            compute=compute or (lambda spot, chains: {"vanna_exposure": float(spot)}),
            live_spots=lambda: dict(self.spots),
            importer=lambda t, payload: self.imported.append((t, payload)) or {"status": "success"},
            artifact_status=lambda t: {"freshness": {"stale": self.stale}},
            throttle=self.throttle,
            sleep=self.sleeps.append,
            clock=self.clock,
        )

    def test_defaults_are_15_min_fetch_and_60s_live(self):
        sch = VannaScheduler()
        self.assertEqual(sch.interval_seconds, 900)
        self.assertEqual(sch.live_interval_seconds, 60)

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

    def test_fetch_sends_ticker_strings_only_paces_and_tags_source(self):
        res = self._scheduler().run_once()
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(self.worker_inputs[0]["symbols"], ["NVDA", "AMD"])  # no 0-share rows, no ^indices
        self.assertEqual(set(self.worker_inputs[0].keys()), {"symbols", "requested_at_utc"})
        self.assertEqual(self.fetched, ["NVDA", "AMD"])
        self.assertEqual(self.sleeps, [vanna_scheduler.PACING_SECONDS], "pause between symbols, not before the first")
        artifact_type, payload = self.imported[0]
        self.assertEqual(artifact_type, "vol_surface")
        self.assertEqual(payload["source"], "local_scheduler")
        self.assertEqual(self.manager._active_by_type, {}, "slot released after the run")

    def test_rate_limited_fetch_is_discarded_and_starts_shared_cooldown(self):
        def _raw(sym):
            if sym == "AMD":
                raise _rate_limit_error()
            return (100.0, _chains())

        res = self._scheduler(raw_fetch=_raw).run_once()
        self.assertEqual(res["status"], "rate_limited")
        self.assertEqual(self.imported, [], "partial surface must not replace the cache")
        self.assertTrue(self.throttle.cooling_down())
        self.assertEqual(self.manager._active_by_type, {})

        # While cooling down no request reaches Yahoo at all.
        self.fetched.clear()
        res2 = self._scheduler().run_once()
        self.assertEqual(res2["status"], "rate_limited")
        self.assertEqual(self.fetched, [])

        # Cooldown expires -> fetches resume and the strike counter resets on success.
        self.mono.t += 61.0
        self.assertEqual(self._scheduler().run_once()["status"], "succeeded")
        self.assertEqual(self.throttle.status()["consecutive_rate_limits"], 0)

    def test_live_recompute_uses_live_spot_without_requests(self):
        sch = self._scheduler()
        sch.run_once()
        self.imported.clear()
        self.fetched.clear()
        self.clock.t += 60.0
        res = sch.recompute_live()
        self.assertEqual(res, {"status": "succeeded", "live": 1, "total": 2})
        self.assertEqual(self.fetched, [], "live recompute never calls Yahoo")
        payload = self.imported[0][1]
        self.assertEqual(payload["source"], "local_scheduler_live")
        self.assertEqual(payload["tickers"]["NVDA"]["vanna_exposure"], 120.0)   # exposures at live spot
        self.assertEqual(payload["tickers"]["NVDA"]["atm_iv_30d"], 42.0)        # IV surface from last download
        self.assertEqual(payload["tickers"]["AMD"], {"vanna_exposure": 1.0, "atm_iv_30d": 42.0})  # no quote: last saved

    def test_live_recompute_skips_stale_chains_and_missing_spots(self):
        sch = self._scheduler()
        self.assertEqual(sch.recompute_live()["reason"], "no_chains")
        sch.run_once()
        self.spots = {}
        self.assertEqual(sch.recompute_live()["reason"], "no_live_spot")
        self.spots = {"NVDA": 120.0}
        self.clock.t += vanna_scheduler.CHAIN_MAX_AGE_SECONDS
        self.assertEqual(sch.recompute_live()["reason"], "no_chains")

    def test_tick_fetches_when_due_else_recomputes(self):
        sch = self._scheduler()
        self.assertEqual(sch.tick(startup=True)["status"], "succeeded")
        self.clock.t += 60.0
        self.assertIn("live", sch.tick())
        self.clock.t += sch.interval_seconds
        self.fetched.clear()
        self.assertEqual(sch.tick()["status"], "succeeded")
        self.assertEqual(self.fetched, ["NVDA", "AMD"])
        self.session = "AFTER-HOURS"
        self.clock.t += 60.0
        self.assertIsNone(sch.tick(), "nothing after hours")

    def test_skips_when_a_colab_vol_surface_job_is_running(self):
        self.assertTrue(self.manager.try_reserve_job_slot("vol_surface", "colab-job"))
        sch = self._scheduler()
        self.assertEqual(sch.run_once()["status"], "skipped")
        self.assertEqual(sch.recompute_live()["status"], "skipped")
        self.assertEqual(self.worker_inputs, [])
        self.assertEqual(self.manager._active_by_type["vol_surface"], "colab-job", "foreign slot untouched")

    def test_empty_or_failed_worker_keeps_previous_cache_and_releases_slot(self):
        def _boom(_inputs, chain_fetcher=None):
            raise RuntimeError("yahoo down")

        for worker, reason in ((lambda _i, chain_fetcher=None: {"tickers": {}}, "empty"), (_boom, "yahoo down")):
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

    def test_status_reports_runs_and_throttle(self):
        sch = self._scheduler()
        sch.run_once()
        st = sch.status()
        self.assertEqual(st["last_run"]["state"], "succeeded")
        self.assertEqual(st["cached_chain_symbols"], 2)
        self.assertIn("cooling_down", st["yahoo_throttle"])
        self.assertFalse(st["enabled"])


class TestYahooThrottle(unittest.TestCase):
    def test_backoff_doubles_caps_and_resets(self):
        clock = _Clock(0.0)
        th = YahooThrottle(clock=clock)
        self.assertFalse(th.cooling_down())
        self.assertEqual([th.record_rate_limited() for _ in range(6)], [60.0, 120.0, 240.0, 480.0, 900.0, 900.0])
        self.assertTrue(th.cooling_down())
        with self.assertRaises(Exception):
            th.check()
        th.record_success()
        self.assertEqual(th.record_rate_limited(), 60.0, "a success resets the doubling")
        th.reset()
        self.assertFalse(th.cooling_down())

    def test_detects_only_real_429s(self):
        self.assertTrue(is_rate_limit_error(_rate_limit_error()))
        for msg in ("HTTP Error 429: Too Many Requests", "429 Client Error: Too Many Requests for url", "status 429"):
            self.assertTrue(is_rate_limit_error(RuntimeError(msg)), msg)
        for msg in ("options rate limit", "strike 4290 missing", "network down"):
            self.assertFalse(is_rate_limit_error(RuntimeError(msg)), msg)


if __name__ == "__main__":
    unittest.main()
