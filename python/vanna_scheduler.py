"""
Automatic vanna / vol-surface refresh.

The Options Flow & Vol Surface worker (`colab_workers/vol_surface_worker.py`) only needs
yfinance + numpy + scipy, so it does not have to run on Colab. This scheduler runs it in-process:

- Fetch: every 15 minutes while the US market is OPEN (and once at startup when the cached
  artifact is stale), it downloads option chains for holdings + watchlist (+ SPY/QQQ). Requests
  are paced (0.5 s between symbols) and respect the shared Yahoo 429 cooldown
  (`yahoo_throttle.YAHOO_THROTTLE`). A run that hits a rate limit is discarded, so the artifact
  never shrinks to a partial symbol list.
- Live recompute: every 60 seconds while OPEN, the spot-dependent dealer fields (GEX, vanna,
  charm, gamma flip, regime) are recomputed from the cached chains against the live spot price
  (no Yahoo requests, ~10 ms per symbol). The implied-vol surface fields (ATM IV, skew, term
  slope, fit RMSE) come from the last download, the only time their IV inputs change. Yahoo's
  free option data is ~15 min delayed and open interest updates daily, so spot is the input that
  moves intraday. Cached chains older than 30 minutes are not reused.

Results go through the same fail-closed `import_colab_artifact("vol_surface", ...)` validation
and atomic cache write as a Colab run. Each write holds the Colab job manager's single-flight
slot for `vol_surface`, so a manual Colab run and a scheduled local run never overlap. A failed
run keeps the previous cached artifact.

Only ticker strings are passed to the worker; no shares, weights, cash or keys.
Set VANNA_AUTO_REFRESH=0 to turn the schedule off.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from colab_calibration import get_artifact_status, import_colab_artifact
    from colab_jobs import ColabJobManager, get_colab_job_manager
    from colab_workers.vol_surface_worker import (
        _yfinance_chain_fetcher,
        compute_dealer_exposures,
        run_vol_surface_job,
    )
    from persistence import get_persistence_service
    from yahoo_throttle import YAHOO_THROTTLE, YahooRateLimited, YahooThrottle, is_rate_limit_error
except ImportError:  # pragma: no cover - package-mode import
    from python.colab_calibration import get_artifact_status, import_colab_artifact
    from python.colab_jobs import ColabJobManager, get_colab_job_manager
    from python.colab_workers.vol_surface_worker import (
        _yfinance_chain_fetcher,
        compute_dealer_exposures,
        run_vol_surface_job,
    )
    from python.persistence import get_persistence_service
    from python.yahoo_throttle import YAHOO_THROTTLE, YahooRateLimited, YahooThrottle, is_rate_limit_error

DEFAULT_INTERVAL_SECONDS = 900        # option-chain fetch cadence
LIVE_RECOMPUTE_SECONDS = 60           # recompute from cached chains + live spot
CHAIN_MAX_AGE_SECONDS = 1800          # never reuse chains older than this
PACING_SECONDS = 0.5                  # pause between symbols during a fetch
ARTIFACT_TYPE = "vol_surface"
ACTIVE_SESSIONS = frozenset({"OPEN"})
_MAX_SYMBOLS = 30  # the worker's own cap

ChainData = Tuple[float, List[Dict[str, Any]]]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_market_status() -> str:
    try:
        from fetch_stocks import get_market_status
    except ImportError:  # pragma: no cover
        from python.fetch_stocks import get_market_status
    return str(get_market_status() or "UNKNOWN").upper()


def _default_live_spots() -> Dict[str, float]:
    """Actionable live prices from the dashboard snapshot (VALID + CURRENT/DELAYED only)."""
    try:
        try:
            from fetch_stocks import get_global_state_snapshot
        except ImportError:  # pragma: no cover
            from python.fetch_stocks import get_global_state_snapshot
        snap = get_global_state_snapshot() or {}
    except Exception:
        return {}
    out: Dict[str, float] = {}
    for row in snap.get("tickers") or []:
        if not isinstance(row, dict):
            continue
        if row.get("price_validity") != "VALID" or row.get("freshness") not in ("CURRENT", "DELAYED"):
            continue
        price = row.get("price")
        if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0:
            out[str(row.get("ticker") or "").strip().upper()] = float(price)
    return out


def auto_refresh_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    raw = ((env if env is not None else os.environ).get("VANNA_AUTO_REFRESH") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class VannaScheduler:
    """Background thread: paced chain fetch every 15 min + live-spot recompute every 60 s."""

    def __init__(
        self,
        *,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        live_interval_seconds: float = LIVE_RECOMPUTE_SECONDS,
        market_status: Callable[[], str] = _default_market_status,
        job_manager_provider: Callable[[], ColabJobManager] = get_colab_job_manager,
        service_provider: Callable[[], Any] = get_persistence_service,
        worker: Callable[..., Dict[str, Any]] = run_vol_surface_job,
        raw_chain_fetcher: Callable[[str], Optional[ChainData]] = _yfinance_chain_fetcher,
        compute: Callable[[float, List[Dict[str, Any]]], Optional[Dict[str, Any]]] = compute_dealer_exposures,
        live_spots: Callable[[], Dict[str, float]] = _default_live_spots,
        importer: Callable[..., Dict[str, Any]] = import_colab_artifact,
        artifact_status: Callable[..., Dict[str, Any]] = get_artifact_status,
        throttle: YahooThrottle = YAHOO_THROTTLE,
        pacing_seconds: float = PACING_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.interval_seconds = float(interval_seconds)
        self.live_interval_seconds = float(live_interval_seconds)
        self._market_status = market_status
        self._job_manager_provider = job_manager_provider
        self._service_provider = service_provider
        self._worker = worker
        self._raw_chain_fetcher = raw_chain_fetcher
        self._compute = compute
        self._live_spots = live_spots
        self._importer = importer
        self._artifact_status = artifact_status
        self._throttle = throttle
        self._pacing_seconds = float(pacing_seconds)
        self._sleep = sleep
        self._clock = clock
        self._log = log or (lambda _msg: None)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_run: Dict[str, Any] = {"state": "idle", "at_utc": None, "detail": None}
        self._last_live: Dict[str, Any] = {"state": "idle", "at_utc": None, "detail": None}
        self._last_fetch_attempt: Optional[float] = None
        # symbol -> (fetched_at, spot_at_fetch, chains); written only by the fetch path
        self._chains: Dict[str, Tuple[float, float, List[Dict[str, Any]]]] = {}
        # symbol -> full surface metrics from the last successful download (IV-surface fields)
        self._surface: Dict[str, Dict[str, Any]] = {}
        self._run_rate_limited = False
        self._fetched_this_run = 0

    # ------------------------------------------------------------------ helpers
    def _symbols(self) -> List[str]:
        service = self._service_provider()
        syms = ColabJobManager._held_and_watched_symbols(service)
        return syms[:_MAX_SYMBOLS]

    def _artifact_is_stale(self) -> bool:
        try:
            status = self._artifact_status(ARTIFACT_TYPE) or {}
            freshness = status.get("freshness") or {}
            return bool(freshness.get("stale", True))
        except Exception:
            return True

    def _set(self, which: str, state: str, detail: Any = None) -> None:
        with self._lock:
            setattr(self, which, {"state": state, "at_utc": _utc_now_iso(), "detail": detail})

    def status(self) -> Dict[str, Any]:
        with self._lock:
            last, live = dict(self._last_run), dict(self._last_live)
            cached = len(self._chains)
        return {
            "enabled": self.is_running(),
            "interval_seconds": self.interval_seconds,
            "live_interval_seconds": self.live_interval_seconds,
            "active_sessions": sorted(ACTIVE_SESSIONS),
            "cached_chain_symbols": cached,
            "last_run": last,
            "last_live_recompute": live,
            "yahoo_throttle": self._throttle.status(),
        }

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _session(self) -> str:
        try:
            return str(self._market_status() or "UNKNOWN").upper()
        except Exception:
            return "UNKNOWN"

    # ------------------------------------------------------------------ fetch path
    def _fetch_and_cache(self, symbol: str) -> Optional[ChainData]:
        """Chain fetcher handed to the worker: shared 429 cooldown, pacing, and caching."""
        try:
            self._throttle.check(f"vanna option chains for {symbol}")
        except YahooRateLimited:
            self._run_rate_limited = True
            raise
        if self._fetched_this_run:
            self._sleep(self._pacing_seconds)
        self._fetched_this_run += 1
        try:
            fetched = self._raw_chain_fetcher(symbol)
        except Exception as exc:
            if is_rate_limit_error(exc):
                self._run_rate_limited = True
                self._throttle.record_rate_limited(f"vanna {symbol}: {exc}")
            raise
        self._throttle.record_success()
        if fetched:
            spot, chains = fetched
            self._chains[str(symbol).strip().upper()] = (self._clock(), float(spot), list(chains))
        return fetched

    def should_run(self, *, startup: bool = False) -> bool:
        """Run while the market is open; at startup also run if the cached surface is stale."""
        if self._session() in ACTIVE_SESSIONS:
            return True
        return bool(startup and self._artifact_is_stale())

    def fetch_due(self) -> bool:
        last = self._last_fetch_attempt
        return last is None or (self._clock() - last) >= self.interval_seconds

    def run_once(self) -> Dict[str, Any]:
        """Fetch chains and recompute the surface. Never raises; returns a small result dict."""
        self._last_fetch_attempt = self._clock()
        holder = f"local-vanna-{uuid.uuid4().hex[:8]}"
        manager = self._job_manager_provider()
        if not manager.try_reserve_job_slot(ARTIFACT_TYPE, holder):
            self._set("_last_run", "skipped", "A vol_surface job is already running")
            return {"status": "skipped", "reason": "busy"}
        try:
            symbols = self._symbols()
            if not symbols:
                self._set("_last_run", "skipped", "No holdings or watchlist symbols")
                return {"status": "skipped", "reason": "no_symbols"}
            self._run_rate_limited = False
            self._fetched_this_run = 0
            result = self._worker(
                {"symbols": symbols, "requested_at_utc": _utc_now_iso()},
                chain_fetcher=self._fetch_and_cache,
            )
            if self._run_rate_limited:
                # A partial surface would silently drop symbols: keep the previous artifact.
                self._set("_last_run", "rate_limited", "Yahoo rate limit hit; previous cache kept")
                self._log("[Vanna] Yahoo rate limit hit; keeping previous vol-surface (cooldown active).")
                return {"status": "rate_limited"}
            if not isinstance(result, dict) or not result.get("tickers"):
                self._set("_last_run", "failed", "Worker returned no ticker results (previous cache kept)")
                return {"status": "failed", "reason": "empty"}
            result = dict(result)
            result["source"] = "local_scheduler"
            summary = self._importer(ARTIFACT_TYPE, result)
            self._surface = {
                str(sym).strip().upper(): dict(metrics)
                for sym, metrics in (result.get("tickers") or {}).items()
                if isinstance(metrics, dict)
            }
            count = len(result.get("tickers") or {})
            self._set("_last_run", "succeeded", f"{count} symbol(s)")
            self._log(f"[Vanna] Local vol-surface refresh saved {count} symbol(s).")
            return {"status": "succeeded", "summary": summary}
        except Exception as exc:
            self._set("_last_run", "failed", str(exc)[:200])
            self._log(f"[Vanna] Local vol-surface refresh failed (previous cache kept): {exc}")
            return {"status": "failed", "reason": str(exc)[:200]}
        finally:
            manager.release_job_slot(ARTIFACT_TYPE, holder)

    # ------------------------------------------------------------------ live path
    def recompute_live(self) -> Dict[str, Any]:
        """Recompute every cached symbol against live spot (no Yahoo requests). Never raises."""
        now = self._clock()
        fresh = {s: v for s, v in list(self._chains.items()) if 0 <= now - v[0] < CHAIN_MAX_AGE_SECONDS}
        if not fresh:
            self._set("_last_live", "skipped", "No fresh cached chains")
            return {"status": "skipped", "reason": "no_chains"}
        holder = f"local-vanna-live-{uuid.uuid4().hex[:8]}"
        manager = self._job_manager_provider()
        if not manager.try_reserve_job_slot(ARTIFACT_TYPE, holder):
            self._set("_last_live", "skipped", "A vol_surface job is already running")
            return {"status": "skipped", "reason": "busy"}
        try:
            spots = self._live_spots() or {}
            tickers: Dict[str, Dict[str, Any]] = {}
            live_count = 0
            for sym, (_fetched, _spot_at_fetch, chains) in fresh.items():
                surface = self._surface.get(sym)
                if not surface:
                    continue  # not in the last saved artifact: nothing to update
                spot = spots.get(sym)
                if spot is None or spot <= 0:
                    tickers[sym] = dict(surface)  # no live quote: keep the last saved values
                    continue
                try:
                    exposures = self._compute(spot, chains)
                except Exception:
                    exposures = None
                if exposures:
                    tickers[sym] = {**surface, **exposures}
                    live_count += 1
                else:
                    tickers[sym] = dict(surface)
            if not tickers or live_count == 0:
                self._set("_last_live", "skipped", "No live spot prices to recompute against")
                return {"status": "skipped", "reason": "no_live_spot"}
            artifact = {
                "schema_version": "2.0",
                "generated_at_utc": _utc_now_iso(),
                "source": "local_scheduler_live",
                "notes": f"Vanna/charm recomputed at live spot for {live_count} of {len(tickers)} symbol(s) from cached chains.",
                "tickers": tickers,
            }
            self._importer(ARTIFACT_TYPE, artifact)
            self._set("_last_live", "succeeded", f"{live_count}/{len(tickers)} at live spot")
            return {"status": "succeeded", "live": live_count, "total": len(tickers)}
        except Exception as exc:
            self._set("_last_live", "failed", str(exc)[:200])
            return {"status": "failed", "reason": str(exc)[:200]}
        finally:
            manager.release_job_slot(ARTIFACT_TYPE, holder)

    # ------------------------------------------------------------------ loop
    def tick(self, *, startup: bool = False) -> Optional[Dict[str, Any]]:
        """One scheduler step: fetch when due, otherwise live recompute while OPEN."""
        if not self.should_run(startup=startup):
            return None
        if startup or self.fetch_due():
            return self.run_once()
        if self._session() in ACTIVE_SESSIONS:
            return self.recompute_live()
        return None

    def _loop(self) -> None:
        startup = True
        while not self._stop.is_set():
            self.tick(startup=startup)
            startup = False
            self._stop.wait(self.live_interval_seconds)

    def start(self) -> threading.Thread:
        """Start the background thread once (idempotent)."""
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, name="vanna-scheduler", daemon=True)
                self._thread.start()
            return self._thread

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout=timeout)


_DEFAULT: Optional[VannaScheduler] = None
_DEFAULT_LOCK = threading.Lock()


def get_vanna_scheduler(log: Optional[Callable[[str], None]] = None) -> VannaScheduler:
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = VannaScheduler(log=log)
        return _DEFAULT
