"""
Automatic vanna / vol-surface refresh.

The Options Flow & Vol Surface worker (`colab_workers/vol_surface_worker.py`) only needs
yfinance + numpy + scipy, so it does not have to run on Colab. This scheduler runs it
in-process on a timer while the US market is open (every 30 minutes, matching the GEX refresh
cadence) and once at startup when the cached artifact is stale, so the dashboard's V+/V- tags
stay current without clicking "Refresh All Cloud Insights".

Results go through the same fail-closed `import_colab_artifact("vol_surface", ...)` validation
and atomic cache write as a Colab run. The run holds the Colab job manager's single-flight slot
for `vol_surface`, so a manual Colab run and a scheduled local run never overlap. A failed run
keeps the previous cached artifact.

Only ticker strings (holdings + watchlist, plus SPY/QQQ added by the worker) are passed to the
worker; no shares, weights, cash or keys. Set VANNA_AUTO_REFRESH=0 to turn the schedule off.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional

try:
    from colab_calibration import get_artifact_status, import_colab_artifact
    from colab_jobs import ColabJobManager, get_colab_job_manager
    from colab_workers.vol_surface_worker import run_vol_surface_job
    from persistence import get_persistence_service
except ImportError:  # pragma: no cover - package-mode import
    from python.colab_calibration import get_artifact_status, import_colab_artifact
    from python.colab_jobs import ColabJobManager, get_colab_job_manager
    from python.colab_workers.vol_surface_worker import run_vol_surface_job
    from python.persistence import get_persistence_service

DEFAULT_INTERVAL_SECONDS = 1800
ARTIFACT_TYPE = "vol_surface"
ACTIVE_SESSIONS = frozenset({"OPEN"})
_MAX_SYMBOLS = 30  # the worker's own cap


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_market_status() -> str:
    try:
        from fetch_stocks import get_market_status
    except ImportError:  # pragma: no cover
        from python.fetch_stocks import get_market_status
    return str(get_market_status() or "UNKNOWN").upper()


def auto_refresh_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    raw = ((env if env is not None else os.environ).get("VANNA_AUTO_REFRESH") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class VannaScheduler:
    """Background thread refreshing the `vol_surface` artifact locally during market hours."""

    def __init__(
        self,
        *,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        market_status: Callable[[], str] = _default_market_status,
        job_manager_provider: Callable[[], ColabJobManager] = get_colab_job_manager,
        service_provider: Callable[[], Any] = get_persistence_service,
        worker: Callable[[Dict[str, Any]], Dict[str, Any]] = run_vol_surface_job,
        importer: Callable[..., Dict[str, Any]] = import_colab_artifact,
        artifact_status: Callable[..., Dict[str, Any]] = get_artifact_status,
        log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.interval_seconds = float(interval_seconds)
        self._market_status = market_status
        self._job_manager_provider = job_manager_provider
        self._service_provider = service_provider
        self._worker = worker
        self._importer = importer
        self._artifact_status = artifact_status
        self._log = log or (lambda _msg: None)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_run: Dict[str, Any] = {"state": "idle", "at_utc": None, "detail": None}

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

    def _set_last_run(self, state: str, detail: Any = None) -> None:
        with self._lock:
            self._last_run = {"state": state, "at_utc": _utc_now_iso(), "detail": detail}

    def status(self) -> Dict[str, Any]:
        with self._lock:
            last = dict(self._last_run)
        return {
            "enabled": self.is_running(),
            "interval_seconds": self.interval_seconds,
            "active_sessions": sorted(ACTIVE_SESSIONS),
            "last_run": last,
        }

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------ core
    def should_run(self, *, startup: bool = False) -> bool:
        """Run while the market is open; at startup also run if the cached surface is stale."""
        try:
            session = str(self._market_status() or "UNKNOWN").upper()
        except Exception:
            session = "UNKNOWN"
        if session in ACTIVE_SESSIONS:
            return True
        return bool(startup and self._artifact_is_stale())

    def run_once(self) -> Dict[str, Any]:
        """One local refresh. Never raises; returns a small result dict."""
        holder = f"local-vanna-{uuid.uuid4().hex[:8]}"
        manager = self._job_manager_provider()
        if not manager.try_reserve_job_slot(ARTIFACT_TYPE, holder):
            self._set_last_run("skipped", "A vol_surface job is already running")
            return {"status": "skipped", "reason": "busy"}
        try:
            symbols = self._symbols()
            if not symbols:
                self._set_last_run("skipped", "No holdings or watchlist symbols")
                return {"status": "skipped", "reason": "no_symbols"}
            result = self._worker({"symbols": symbols, "requested_at_utc": _utc_now_iso()})
            if not isinstance(result, dict) or not result.get("tickers"):
                # Keep the previous artifact rather than replacing it with an empty surface.
                self._set_last_run("failed", "Worker returned no ticker results (previous cache kept)")
                return {"status": "failed", "reason": "empty"}
            result = dict(result)
            result["source"] = "local_scheduler"
            summary = self._importer(ARTIFACT_TYPE, result)
            count = len(result.get("tickers") or {})
            self._set_last_run("succeeded", f"{count} symbol(s)")
            self._log(f"[Vanna] Local vol-surface refresh saved {count} symbol(s).")
            return {"status": "succeeded", "summary": summary}
        except Exception as exc:
            self._set_last_run("failed", str(exc)[:200])
            self._log(f"[Vanna] Local vol-surface refresh failed (previous cache kept): {exc}")
            return {"status": "failed", "reason": str(exc)[:200]}
        finally:
            manager.release_job_slot(ARTIFACT_TYPE, holder)

    def _loop(self) -> None:
        startup = True
        while not self._stop.is_set():
            if self.should_run(startup=startup):
                self.run_once()
            startup = False
            self._stop.wait(self.interval_seconds)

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
