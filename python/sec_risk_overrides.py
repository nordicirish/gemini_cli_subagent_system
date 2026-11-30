"""
Owner dismissals of Colab `sec_nlp` filing-risk flags (e.g. a completed acquisition read as dilution).

A dismissal never alters the deterministic `dilution_risk_score`: it only annotates the ticker entry with
`owner_dismissal` so the dashboard can grey the badge and the AI Council sees the Owner's reason next to the
raw score. Stored in gitignored `context/sec_risk_overrides.json` (atomic replace, process lock).

Pinning (fail-closed):
- When the dismissed run listed `filing_ids` (SEC accession numbers), the dismissal is pinned to those
  filings: it stays active across re-scans while every filing a run analysed is one the Owner already
  dismissed, and re-arms as soon as a new filing appears.
- Otherwise (older artifacts or dismissals without filing IDs) it is pinned to the artifact's
  `generated_at_utc`, and any newer run re-arms it.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OVERRIDES_PATH = os.path.join(_REPO_ROOT, "context", "sec_risk_overrides.json")
MAX_REASON_CHARS = 280
_TICKER_RE = re.compile(r"^[A-Z0-9.\-]{1,10}$")
_ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")
MAX_FILING_IDS = 20
_LOCK = threading.Lock()


def clean_filing_ids(raw: Any) -> List[str]:
    """Sorted unique valid SEC accession numbers from `raw`; [] for anything else (never raises)."""
    if not isinstance(raw, (list, tuple)):
        return []
    ids = {str(x).strip() for x in raw if isinstance(x, str) and _ACCESSION_RE.match(x.strip())}
    return sorted(ids)[:MAX_FILING_IDS]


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
            clean = dict(rec)
            ids = clean_filing_ids(rec.get("filing_ids"))
            if ids:
                clean["filing_ids"] = ids
            else:
                clean.pop("filing_ids", None)  # malformed IDs never widen a dismissal
            out[sym] = clean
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
    filing_ids: Any = None,
) -> Dict[str, Any]:
    """Record an Owner dismissal for `ticker`.

    Pinned to `filing_ids` (the flagged filings' SEC accession numbers) when the run supplied them,
    else to the current sec_nlp artifact timestamp.
    """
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
    record: Dict[str, Any] = {"reason": text, "dismissed_at_utc": stamp, "artifact_generated_at_utc": gen_at}
    ids = clean_filing_ids(filing_ids)
    if ids:
        record["filing_ids"] = ids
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
    filing_ids: Any = None,
) -> Optional[Dict[str, Any]]:
    """The Owner dismissal for `sym` if it still applies to this run, else None.

    With filing IDs on both the dismissal and the current entry: active while every filing the run
    analysed was among those dismissed (a new filing re-arms the flag). Otherwise: active only for
    the exact run it was made against.
    """
    rec = overrides.get(sym) if isinstance(overrides, Mapping) else None
    if not isinstance(rec, Mapping):
        return None
    dismissed_ids = clean_filing_ids(rec.get("filing_ids"))
    current_ids = clean_filing_ids(filing_ids)
    if dismissed_ids and current_ids:
        if not set(current_ids) <= set(dismissed_ids):
            return None
    elif str(rec.get("artifact_generated_at_utc") or "") != str(artifact_generated_at_utc or ""):
        return None
    out: Dict[str, Any] = {
        "reason": rec.get("reason"),
        "dismissed_at_utc": rec.get("dismissed_at_utc"),
        "artifact_generated_at_utc": rec.get("artifact_generated_at_utc"),
        "note": "Owner dismissed this filing risk as out of context; raw score retained for reference.",
    }
    if dismissed_ids:
        out["filing_ids"] = dismissed_ids
    return out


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
        dismissal = active_dismissal(str(sym).upper(), artifact_generated_at_utc, overrides, entry.get("filing_ids"))
        out[sym] = {**entry, "owner_dismissal": dismissal} if dismissal else entry
    return out
