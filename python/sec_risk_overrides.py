"""
Owner dismissals of Colab `sec_nlp` filing-risk flags (e.g. a completed acquisition read as dilution).

A dismissal never alters the deterministic `dilution_risk_score`: it only annotates the ticker entry with
`owner_dismissal` so the dashboard can grey the badge and the AI Council sees the Owner's reason next to the
raw score. Each dismissal is pinned to the artifact's `generated_at_utc`; a newer filing run re-arms the flag
automatically. Stored in gitignored `context/sec_risk_overrides.json` (atomic replace, process lock).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OVERRIDES_PATH = os.path.join(_REPO_ROOT, "context", "sec_risk_overrides.json")
MAX_REASON_CHARS = 280
_TICKER_RE = re.compile(r"^[A-Z0-9.\-]{1,10}$")
_LOCK = threading.Lock()


def normalize_ticker(ticker: Any) -> str:
    sym = str(ticker or "").strip().upper()
    if not _TICKER_RE.match(sym):
        raise ValueError(f"Invalid ticker symbol: {ticker!r}")
    return sym


def _read(path: str) -> Dict[str, Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}
    raw = data.get("dismissals") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for sym, rec in raw.items():
        if (
            isinstance(sym, str)
            and _TICKER_RE.match(sym)
            and isinstance(rec, dict)
            and isinstance(rec.get("reason"), str)
            and isinstance(rec.get("artifact_generated_at_utc"), str)
        ):
            out[sym] = dict(rec)
    return out


def _write(path: str, dismissals: Mapping[str, Any]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sec_risk_overrides.", suffix=".tmp", dir=os.path.dirname(path) or ".")
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "dismissals": dict(dismissals)}, fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
        replaced = True
    finally:
        if not replaced:
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_overrides(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    with _LOCK:
        return _read(path or DEFAULT_OVERRIDES_PATH)


def dismiss(
    ticker: Any,
    reason: Any,
    artifact_generated_at_utc: Any,
    path: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record an Owner dismissal for `ticker`, pinned to the current sec_nlp artifact timestamp."""
    sym = normalize_ticker(ticker)
    text = " ".join(str(reason or "").split())
    if not text:
        raise ValueError("A reason is required to dismiss a filing risk.")
    if len(text) > MAX_REASON_CHARS:
        raise ValueError(f"Reason must be at most {MAX_REASON_CHARS} characters.")
    gen_at = str(artifact_generated_at_utc or "").strip()
    if not gen_at:
        raise ValueError("No filing analysis run is loaded to dismiss against.")
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {"reason": text, "dismissed_at_utc": stamp, "artifact_generated_at_utc": gen_at}
    target = path or DEFAULT_OVERRIDES_PATH
    with _LOCK:
        current = _read(target)
        current[sym] = record
        _write(target, current)
    return {"ticker": sym, **record}


def restore(ticker: Any, path: Optional[str] = None) -> bool:
    """Remove an Owner dismissal. Returns False when none existed."""
    sym = normalize_ticker(ticker)
    target = path or DEFAULT_OVERRIDES_PATH
    with _LOCK:
        current = _read(target)
        if sym not in current:
            return False
        del current[sym]
        _write(target, current)
    return True


def active_dismissal(
    sym: str,
    artifact_generated_at_utc: Any,
    overrides: Mapping[str, Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    """The dismissal for `sym` if it was made against this exact filing run, else None."""
    rec = overrides.get(sym) if isinstance(overrides, Mapping) else None
    if not isinstance(rec, Mapping):
        return None
    if str(rec.get("artifact_generated_at_utc") or "") != str(artifact_generated_at_utc or ""):
        return None
    return {
        "reason": rec.get("reason"),
        "dismissed_at_utc": rec.get("dismissed_at_utc"),
        "artifact_generated_at_utc": rec.get("artifact_generated_at_utc"),
        "note": "Owner dismissed this filing risk as out of context; raw score retained for reference.",
    }


def annotate_sec_nlp_tickers(
    tickers: Mapping[str, Any],
    artifact_generated_at_utc: Any,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """Copy of `tickers` with `owner_dismissal` added to entries the Owner dismissed for this run."""
    try:
        overrides = load_overrides(path)
    except Exception:
        overrides = {}
    out: Dict[str, Any] = {}
    for sym, entry in (tickers or {}).items():
        if not isinstance(entry, dict):
            out[sym] = entry
            continue
        dismissal = active_dismissal(str(sym).upper(), artifact_generated_at_utc, overrides)
        out[sym] = {**entry, "owner_dismissal": dismissal} if dismissal else entry
    return out
