"""
Automated post-close (16:30 ET Mon-Fri) Daily Trade-Lesson & Decision-Log Review.

Runs once per completed trading day after 16:30 America/New_York (with startup catch-up
if the server was offline at the close), reusing the read-only Review Engine and staging
any `[RULE_PROPOSAL]` / `[ROTATION_TUNE]` cards into `IMPROVEMENT_STORE` for explicit
Human Owner approval. Never autonomously modifies Protocol 06 assets, rules, or lessons.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

try:
    from atomic_io import atomic_read_json, atomic_write_json
except ImportError:  # pragma: no cover - package-mode import
    from python.atomic_io import atomic_read_json, atomic_write_json

NY_TZ = ZoneInfo("America/New_York")
REVIEW_HOUR_ET = 16
REVIEW_MINUTE_ET = 30
CHECK_INTERVAL_SECONDS = 900  # 15 minutes
STARTUP_DELAY_SECONDS = 90    # let market data & startup warm up first
FAILURE_RETRY_COOLDOWN_SECONDS = 3600

LATEST_PATH = os.path.join("cache", "daily_review_latest.json")
ARCHIVE_DIR = os.path.join("cache", "daily_reviews")

_state_lock = threading.Lock()
_run_lock = threading.Lock()
_last_failure_monotonic: float = 0.0


def is_auto_enabled() -> bool:
    """Whether the 16:30 ET background daily review scheduler is enabled (opt-out via DAILY_REVIEW_AUTO=0)."""
    raw = str(os.environ.get("DAILY_REVIEW_AUTO", "1")).strip().lower()
    return raw not in {"0", "false", "off", "no"}


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def last_review_session(now: Optional[_dt.datetime] = None) -> _dt.date:
    """Latest Mon-Fri trading date whose 16:30 America/New_York post-close window has passed."""
    eff_now = (now or _dt.datetime.now(NY_TZ)).astimezone(NY_TZ)
    if eff_now.weekday() < 5 and (eff_now.hour, eff_now.minute) >= (REVIEW_HOUR_ET, REVIEW_MINUTE_ET):
        day = eff_now.date()
    else:
        day = eff_now.date() - _dt.timedelta(days=1)
    while day.weekday() >= 5:
        day -= _dt.timedelta(days=1)
    return day


def load_latest_review(latest_path: str = LATEST_PATH) -> Dict[str, Any]:
    """Reads the persisted latest daily review metadata/digest atomically; returns {} if absent or invalid."""
    with _state_lock:
        if not os.path.exists(latest_path):
            return {}
        try:
            data = atomic_read_json(latest_path, default={})
        except Exception:
            return {}
    return data if isinstance(data, dict) else {}


def _save_latest_review(record: Dict[str, Any], latest_path: str = LATEST_PATH) -> Dict[str, Any]:
    with _state_lock:
        parent = os.path.dirname(latest_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_write_json(latest_path, record)
    return record


def _write_markdown_archive(ny_date: str, record: Dict[str, Any], archive_dir: str = ARCHIVE_DIR) -> Optional[str]:
    """Writes an optional daily markdown archive atomically to cache/daily_reviews/YYYY-MM-DD.md."""
    try:
        os.makedirs(archive_dir, exist_ok=True)
        rel_path = os.path.join(archive_dir, f"{ny_date}.md")
        tmp_path = f"{rel_path}.tmp"
        header = (
            f"# GEM Daily Review — {ny_date}\n\n"
            f"- Generated (UTC): `{record.get('created_at_utc', '')}`\n"
            f"- Trigger: `{record.get('source', 'scheduled')}`\n"
            f"- Staged proposals: `{len(record.get('proposal_ids') or [])}`\n\n---\n\n"
        )
        body = str(record.get("digest") or "").strip() + "\n"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(header + body)
        os.replace(tmp_path, rel_path)
        return rel_path.replace("\\", "/")
    except OSError:
        return None


def get_daily_review_status(
    store: Any = None,
    *,
    latest_path: str = LATEST_PATH,
    now: Optional[_dt.datetime] = None,
) -> Dict[str, Any]:
    """Returns dashboard-ready daily review state, live pending proposal count, and banner visibility."""
    record = load_latest_review(latest_path=latest_path)
    target_day = last_review_session(now).isoformat()
    last_date = record.get("last_review_ny_date")
    dismissed_date = record.get("dismissed_ny_date")
    status = record.get("status") or "idle"

    pending_proposals: List[Dict[str, Any]] = []
    if store is not None:
        try:
            all_pending = store.list(status="pending") or []
            tracked_ids = set(record.get("proposal_ids") or [])
            if tracked_ids:
                pending_proposals = [p for p in all_pending if isinstance(p, dict) and p.get("id") in tracked_ids]
            else:
                pending_proposals = [p for p in all_pending if isinstance(p, dict)]
        except Exception:
            pending_proposals = []

    banner_visible = bool(
        status == "ready"
        and last_date
        and dismissed_date != last_date
        and str(record.get("digest") or "").strip()
    )
    return {
        "status": status,
        "auto_enabled": is_auto_enabled(),
        "target_session_ny_date": target_day,
        "last_review_ny_date": last_date,
        "created_at_utc": record.get("created_at_utc"),
        "source": record.get("source"),
        "turn_id": record.get("turn_id"),
        "digest": record.get("digest") or "",
        "evidence": record.get("evidence") or {},
        "proposal_ids": list(record.get("proposal_ids") or []),
        "pending_proposal_count": len(pending_proposals),
        "pending_proposals": pending_proposals,
        "archive_path": record.get("archive_path"),
        "dismissed_ny_date": dismissed_date,
        "banner_visible": banner_visible,
    }


def dismiss_daily_review(
    ny_date: Optional[str] = None,
    *,
    latest_path: str = LATEST_PATH,
) -> Dict[str, Any]:
    """Marks the latest daily review banner as dismissed for its session date."""
    record = load_latest_review(latest_path=latest_path)
    eff_date = str(ny_date or record.get("last_review_ny_date") or "").strip()
    if eff_date:
        record["dismissed_ny_date"] = eff_date
        _save_latest_review(record, latest_path=latest_path)
    return {"status": "success", "dismissed_ny_date": eff_date or None}


def run_daily_review(
    run_review_fn: Callable[[str], Dict[str, Any]],
    *,
    source: str = "scheduled",
    force: bool = False,
    now: Optional[_dt.datetime] = None,
    notify: Optional[Callable[[Dict[str, Any]], Any]] = None,
    log: Optional[Callable[[str], Any]] = None,
    latest_path: str = LATEST_PATH,
    archive_dir: str = ARCHIVE_DIR,
) -> Dict[str, Any]:
    """
    Runs the Review Engine once per completed trading day (idempotent on `last_review_ny_date`
    unless `force=True`) and persists the digest + staged proposal IDs atomically.
    """
    global _last_failure_monotonic
    target_day = last_review_session(now).isoformat()

    if not _run_lock.acquire(blocking=False):
        return {
            "status": "busy",
            "skipped": True,
            "reason": "Daily review is already running.",
            "target_session_ny_date": target_day,
        }

    try:
        existing = load_latest_review(latest_path=latest_path)
        if not force and existing.get("status") == "ready" and existing.get("last_review_ny_date") == target_day:
            return {
                "status": "ready",
                "skipped": True,
                "already_completed": True,
                "record": existing,
            }

        turn_id = f"daily-review-{target_day}-{uuid.uuid4().hex[:8]}"
        if log:
            log(f"[Daily Review] Running post-close review for trading session {target_day} ({source})...")

        result = run_review_fn(turn_id)
        if not isinstance(result, dict) or result.get("status") != "success":
            _last_failure_monotonic = time.monotonic()
            msg = (result or {}).get("message") if isinstance(result, dict) else "Review returned invalid payload"
            if log:
                log(f"[Daily Review] Review failed for {target_day}: {msg}")
            return {
                "status": "error",
                "skipped": False,
                "message": str(msg or "Daily review failed"),
                "target_session_ny_date": target_day,
            }

        if result.get("cancelled"):
            return {
                "status": "cancelled",
                "skipped": True,
                "target_session_ny_date": target_day,
            }

        proposals = result.get("improvement_proposals") or []
        proposal_ids = [p["id"] for p in proposals if isinstance(p, dict) and p.get("id")]
        record: Dict[str, Any] = {
            "last_review_ny_date": target_day,
            "created_at_utc": _utc_now_iso(),
            "status": "ready",
            "source": source,
            "turn_id": result.get("turn_id") or turn_id,
            "digest": str(result.get("response") or "").strip(),
            "evidence": result.get("evidence") or {},
            "proposal_ids": proposal_ids,
            "dismissed_ny_date": None,
        }
        archive_path = _write_markdown_archive(target_day, record, archive_dir=archive_dir)
        if archive_path:
            record["archive_path"] = archive_path
        _save_latest_review(record, latest_path=latest_path)
        _last_failure_monotonic = 0.0

        if log:
            log(
                f"[Daily Review] Completed for {target_day}: "
                f"{len(proposal_ids)} pending proposal(s) staged for owner approval."
            )
        if notify:
            try:
                notify(record)
            except Exception as ne:
                if log:
                    log(f"[Daily Review] Notification callback failed: {type(ne).__name__}")

        return {
            "status": "ready",
            "skipped": False,
            "record": record,
            "improvement_proposals": proposals,
        }
    except Exception as exc:
        _last_failure_monotonic = time.monotonic()
        if log:
            log(f"[Daily Review] Unexpected error for {target_day}: {type(exc).__name__}")
        return {
            "status": "error",
            "skipped": False,
            "message": str(exc),
            "target_session_ny_date": target_day,
        }
    finally:
        _run_lock.release()


def start(
    run_review_fn: Callable[[str], Dict[str, Any]],
    *,
    has_evidence_fn: Optional[Callable[[], bool]] = None,
    notify: Optional[Callable[[Dict[str, Any]], Any]] = None,
    log: Optional[Callable[[str], Any]] = None,
    startup_delay_sec: float = STARTUP_DELAY_SECONDS,
    check_interval_sec: float = CHECK_INTERVAL_SECONDS,
    latest_path: str = LATEST_PATH,
    archive_dir: str = ARCHIVE_DIR,
) -> Optional[threading.Thread]:
    """Starts the 16:30 ET Mon-Fri background daily review scheduler (daemon thread)."""
    if not is_auto_enabled():
        if log:
            log("[Daily Review] Auto-scheduler disabled (DAILY_REVIEW_AUTO=0).")
        return None

    stop_wait = threading.Event()

    def _loop() -> None:
        stop_wait.wait(startup_delay_sec)
        while not stop_wait.is_set():
            try:
                now_ny = _dt.datetime.now(NY_TZ)
                target_day = last_review_session(now_ny).isoformat()
                latest = load_latest_review(latest_path=latest_path)
                in_cooldown = (
                    _last_failure_monotonic > 0
                    and (time.monotonic() - _last_failure_monotonic) < FAILURE_RETRY_COOLDOWN_SECONDS
                )
                if (
                    not in_cooldown
                    and not (latest.get("status") == "ready" and latest.get("last_review_ny_date") == target_day)
                ):
                    if has_evidence_fn is None or has_evidence_fn():
                        run_daily_review(
                            run_review_fn,
                            source="scheduled",
                            force=False,
                            now=now_ny,
                            notify=notify,
                            log=log,
                            latest_path=latest_path,
                            archive_dir=archive_dir,
                        )
            except Exception as exc:
                if log:
                    log(f"[Daily Review] Scheduler tick failed: {type(exc).__name__}")
            stop_wait.wait(check_interval_sec)

    thread = threading.Thread(target=_loop, name="daily-review-scheduler", daemon=True)
    thread.start()
    if log:
        log("[Daily Review] Post-close scheduler active (16:30 ET Mon-Fri, with startup catch-up).")
    return thread
