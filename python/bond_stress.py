"""
Rates + Credit Stress monitor (dashboard "Bonds" pill and the input to rule A-3).

Flags when the US 10-year Treasury yield (`DGS10`) and the US High Yield option-adjusted
spread (FRED `BAMLH0A0HYM2`, ICE BofA) are rising together. Rising yields alone usually mean
growth / inflation repricing; rising credit spreads alone mean risk aversion. Both rising at
once means bonds AND credit are selling off, which historically precedes equity stress.

Sources (2026-12-21: FRED's public CSV download is intermittently blocked by its CDN with HTTP 403):
- 10Y yield: the US Treasury's daily par yield curve CSV ("10 Yr" column; no key). It is the same
  constant-maturity yield FRED republishes as DGS10.
- HY spread: the official FRED API (api.stlouisfed.org) with the Owner's free key, read from the
  FRED_API_KEY environment variable or the gitignored repo-root .env. The key is never logged and never
  appears in errors, status or the DATA_PACKET. Without a key, the old public CSV download is tried.
Observations are daily and dated (no time of day). A background thread refreshes every
REFRESH_INTERVAL_SECONDS and keeps the last good snapshot on failure.

This module only reports the state. A compact summary (council_summary) is attached to
the Council DATA_PACKET and subagent prehydration as `rates_credit_stress`;
analytics_engine.compute_new_buy_limits uses the state to apply rule A-3 (new-BUY caps and setup blocks).
When data is missing or stale the state is UNAVAILABLE (fail closed, never CALM).
"""

import csv
import datetime
import io
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple

FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}"
FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_API_KEY_ENV = "FRED_API_KEY"
_FRED_KEY_RE = re.compile(r"^[a-z0-9]{32}$")
_REPO_ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
TREASURY_CSV_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
    "{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv"
)
TREASURY_10Y_COLUMN = "10 Yr"
SOURCE_TREASURY = "US Treasury daily yield curve"
SOURCE_FRED_API = "FRED API"
SOURCE_FRED_CSV = "FRED public CSV"
YIELD_SERIES = "DGS10"
SPREAD_SERIES = "BAMLH0A0HYM2"
SERIES_LABELS = {
    YIELD_SERIES: "10Y Treasury yield",
    SPREAD_SERIES: "US High Yield spread (OAS)",
}

# ~1 trading month of daily observations between the compared points.
LOOKBACK_OBS = 20
# Calendar days of history requested (covers LOOKBACK_OBS plus holidays and missing prints).
FETCH_CALENDAR_DAYS = 60
# Weekends + a US holiday + FRED's one-day publication lag.
MAX_OBS_AGE_DAYS = 6
REFRESH_INTERVAL_SECONDS = 6 * 3600
RETRY_INTERVAL_SECONDS = 15 * 60

# Display thresholds (basis points over LOOKBACK_OBS). Advisory only; not trading rules.
WATCH_YIELD_BP = Decimal("10")
WATCH_SPREAD_BP = Decimal("15")
WARNING_YIELD_BP = Decimal("25")
WARNING_SPREAD_BP = Decimal("50")

STATE_CALM = "CALM"
STATE_WATCH = "WATCH"
STATE_WARNING = "WARNING"
STATE_UNAVAILABLE = "UNAVAILABLE"

_PCT_SANE_MIN = Decimal("-5")
_PCT_SANE_MAX = Decimal("50")


class BondStressError(RuntimeError):
    """Raised when FRED data cannot be fetched or fails validation."""


@dataclass(frozen=True)
class Observation:
    date: datetime.date
    value: Decimal  # percent, e.g. Decimal("4.25")


@dataclass(frozen=True)
class SeriesSnapshot:
    series_id: str
    observations: Tuple[Observation, ...]  # oldest first
    fetched_at_utc: str
    source: str = SOURCE_FRED_CSV


_lock = threading.Lock()
_latest: Dict[str, SeriesSnapshot] = {}
_last_error: Optional[str] = None
_refresher: Optional[threading.Thread] = None


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_z(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_value(raw: str) -> Optional[Decimal]:
    text = (raw or "").strip()
    if text in ("", ".", "N/A"):  # FRED marks holidays / missing prints with "."; Treasury may use N/A
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as e:
        raise BondStressError(f"Invalid FRED value {raw!r}") from e
    if not value.is_finite() or not (_PCT_SANE_MIN <= value <= _PCT_SANE_MAX):
        raise BondStressError(f"FRED value {raw!r} outside sane range")
    return value


def parse_fred_csv(text: str, series_id: str) -> Tuple[Observation, ...]:
    """Parses FRED `fredgraph.csv` output (header `observation_date|DATE,<series_id>`)."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or len(header) < 2 or header[1].strip() != series_id:
        raise BondStressError(f"Unexpected FRED CSV header for {series_id}: {header!r}")
    by_date: Dict[datetime.date, Decimal] = {}
    for row in reader:
        if len(row) < 2 or not row[0].strip():
            continue
        try:
            obs_date = datetime.date.fromisoformat(row[0].strip())
        except ValueError as e:
            raise BondStressError(f"Invalid FRED date {row[0]!r}") from e
        value = _parse_value(row[1])
        if value is not None:
            by_date[obs_date] = value
    if not by_date:
        raise BondStressError(f"No observations returned for {series_id}")
    return tuple(Observation(d, by_date[d]) for d in sorted(by_date))


def parse_treasury_csv(text: str) -> Tuple[Observation, ...]:
    """Parses the Treasury daily par yield curve CSV (header `Date,...,"10 Yr",...`; dates MM/DD/YYYY)."""
    reader = csv.reader(io.StringIO(text))
    header = [h.strip() for h in (next(reader, None) or [])]
    if not header or header[0] != "Date" or TREASURY_10Y_COLUMN not in header:
        raise BondStressError(f"Unexpected Treasury CSV header: {header[:3]!r}")
    col = header.index(TREASURY_10Y_COLUMN)
    by_date: Dict[datetime.date, Decimal] = {}
    for row in reader:
        if len(row) <= col or not row[0].strip():
            continue
        try:
            obs_date = datetime.datetime.strptime(row[0].strip(), "%m/%d/%Y").date()
        except ValueError as e:
            raise BondStressError(f"Invalid Treasury date {row[0]!r}") from e
        value = _parse_value(row[col])
        if value is not None:
            by_date[obs_date] = value
    return tuple(Observation(d, by_date[d]) for d in sorted(by_date))


def parse_fred_api_json(text: str, series_id: str) -> Tuple[Observation, ...]:
    """Parses FRED API `series/observations` JSON ({"observations": [{"date", "value"}, ...]})."""
    try:
        payload = json.loads(text)
    except ValueError as e:
        raise BondStressError(f"FRED API returned invalid JSON for {series_id}") from e
    rows = payload.get("observations") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise BondStressError(f"FRED API returned no observations list for {series_id}")
    by_date: Dict[datetime.date, Decimal] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise BondStressError(f"Invalid FRED API observation for {series_id}")
        try:
            obs_date = datetime.date.fromisoformat(str(row.get("date") or "").strip())
        except ValueError as e:
            raise BondStressError(f"Invalid FRED API date {row.get('date')!r}") from e
        value = _parse_value(str(row.get("value") or ""))
        if value is not None:
            by_date[obs_date] = value
    if not by_date:
        raise BondStressError(f"No observations returned for {series_id}")
    return tuple(Observation(d, by_date[d]) for d in sorted(by_date))


def load_fred_api_key(env_path: Optional[str] = None) -> Optional[str]:
    """FRED_API_KEY from the environment, else from the gitignored repo-root .env. Returns None unless it is a
    well-formed FRED key (32 lowercase letters/digits). Never logs or returns the key in any message."""
    candidates: List[str] = [os.environ.get(FRED_API_KEY_ENV, "")]
    path = env_path or _REPO_ENV_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() == FRED_API_KEY_ENV:
                    candidates.append(value.strip().strip('"').strip("'"))
    except OSError:
        pass
    for candidate in candidates:
        key = (candidate or "").strip()
        if _FRED_KEY_RE.match(key):
            return key
    return None


def _http_get(url: str, timeout: float, params: Optional[Dict[str, str]] = None):
    import requests
    return requests.get(url, params=params, timeout=timeout, headers={"User-Agent": "gem-dashboard/1.0"})


def _fetch_treasury_10y(timeout: float = 15.0) -> SeriesSnapshot:
    """10Y yield from the Treasury's per-year CSV; adds the previous year while the current one is too short."""
    today = _utc_now().date()
    merged: Dict[datetime.date, Decimal] = {}
    for year in (today.year, today.year - 1):
        resp = _http_get(TREASURY_CSV_URL.format(year=year), timeout)
        status = getattr(resp, "status_code", None)
        if status != 200:
            raise BondStressError(f"Treasury HTTP {status if status is not None else '?'} for {year}")
        for obs in parse_treasury_csv(resp.text):
            merged[obs.date] = obs.value
        if len(merged) >= LOOKBACK_OBS + 1:
            break
    if not merged:
        raise BondStressError("No Treasury 10Y observations returned")
    observations = tuple(Observation(d, merged[d]) for d in sorted(merged))
    return SeriesSnapshot(YIELD_SERIES, observations, _iso_z(_utc_now()), SOURCE_TREASURY)


def _fetch_fred_api(series_id: str, api_key: str, timeout: float = 15.0) -> SeriesSnapshot:
    start = (_utc_now().date() - datetime.timedelta(days=FETCH_CALENDAR_DAYS)).isoformat()
    params = {"series_id": series_id, "api_key": api_key, "file_type": "json", "observation_start": start}
    try:
        resp = _http_get(FRED_API_URL, timeout, params=params)
    except Exception as e:  # the exception text may contain the request URL (and so the key): never pass it on
        raise BondStressError(f"FRED API request failed for {series_id} ({type(e).__name__})") from None
    status = getattr(resp, "status_code", None)
    if status != 200:
        raise BondStressError(f"FRED API HTTP {status if status is not None else '?'} for {series_id}")
    return SeriesSnapshot(series_id, parse_fred_api_json(resp.text, series_id), _iso_z(_utc_now()), SOURCE_FRED_API)


def _fetch_spread() -> SeriesSnapshot:
    """HY spread from the FRED API with the Owner's key; without a key, the (intermittently blocked) CSV."""
    api_key = load_fred_api_key()
    if api_key:
        return _fetch_fred_api(SPREAD_SERIES, api_key)
    try:
        return fetch_series(SPREAD_SERIES)
    except BondStressError as e:
        raise BondStressError(f"{e} (no FRED API key: add {FRED_API_KEY_ENV} to .env)") from None


def fetch_series(series_id: str, timeout: float = 10.0) -> SeriesSnapshot:
    start = (_utc_now().date() - datetime.timedelta(days=FETCH_CALENDAR_DAYS)).isoformat()
    resp = _http_get(FRED_CSV_URL.format(series=series_id, start=start), timeout)
    status = getattr(resp, "status_code", None)
    if status != 200:
        raise BondStressError(f"FRED HTTP {status if status is not None else '?'} for {series_id}")
    observations = parse_fred_csv(resp.text, series_id)
    return SeriesSnapshot(series_id, observations, _iso_z(_utc_now()))


def refresh(log: Optional[Callable[[str], None]] = None) -> bool:
    """Fetches both series; a failed series keeps its last good snapshot. True if all succeeded."""
    global _last_error
    errors: List[str] = []
    fetchers = {YIELD_SERIES: _fetch_treasury_10y, SPREAD_SERIES: _fetch_spread}
    for series_id in (YIELD_SERIES, SPREAD_SERIES):
        try:
            snap = fetchers[series_id]()
            with _lock:
                _latest[series_id] = snap
        except Exception as e:  # network, HTTP, or validation failure
            errors.append(f"{series_id}: {e}")
    with _lock:
        _last_error = "; ".join(errors) or None
    if errors and log:
        log(f"[Bond Stress Warning] FRED refresh failed: {'; '.join(errors)}")
    return not errors


def start_background_refresher(log: Optional[Callable[[str], None]] = None) -> threading.Thread:
    """Starts the refresher thread once per process (idempotent)."""
    global _refresher

    def _loop():
        while True:
            ok = refresh(log=log)
            time.sleep(REFRESH_INTERVAL_SECONDS if ok else RETRY_INTERVAL_SECONDS)

    with _lock:
        if _refresher is None or not _refresher.is_alive():
            _refresher = threading.Thread(target=_loop, name="bond-stress-refresher", daemon=True)
            _refresher.start()
        return _refresher


def _bp(delta_pct: Decimal) -> Decimal:
    return (delta_pct * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _series_change(snap: Optional[SeriesSnapshot], today: datetime.date) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if snap is None:
        return None, "no data fetched yet"
    obs = snap.observations
    if len(obs) < LOOKBACK_OBS + 1:
        return None, f"only {len(obs)} observations (need {LOOKBACK_OBS + 1})"
    latest, prior = obs[-1], obs[-1 - LOOKBACK_OBS]
    age_days = (today - latest.date).days
    if age_days > MAX_OBS_AGE_DAYS:
        return None, f"latest observation {latest.date.isoformat()} is {age_days} days old"
    return {
        "label": SERIES_LABELS[snap.series_id],
        "latest_pct": latest.value,
        "latest_date": latest.date.isoformat(),
        "prior_pct": prior.value,
        "prior_date": prior.date.isoformat(),
        "change_bp": _bp(latest.value - prior.value),
        "fetched_at_utc": snap.fetched_at_utc,
        "source": snap.source,
    }, None


def classify(yield_bp: Decimal, spread_bp: Decimal) -> str:
    if yield_bp >= WARNING_YIELD_BP and spread_bp >= WARNING_SPREAD_BP:
        return STATE_WARNING
    if yield_bp >= WATCH_YIELD_BP and spread_bp >= WATCH_SPREAD_BP:
        return STATE_WATCH
    return STATE_CALM


def get_status() -> Dict[str, Any]:
    """JSON-safe status for the dashboard (all numbers as exact strings)."""
    with _lock:
        snaps = dict(_latest)
        last_error = _last_error
    today = _utc_now().date()
    series_out: Dict[str, Any] = {}
    problems: List[str] = []
    changes: Dict[str, Decimal] = {}
    for series_id in (YIELD_SERIES, SPREAD_SERIES):
        info, problem = _series_change(snaps.get(series_id), today)
        if info is None:
            problems.append(f"{series_id}: {problem}")
            series_out[series_id] = {"label": SERIES_LABELS[series_id], "available": False}
            continue
        changes[series_id] = info["change_bp"]
        series_out[series_id] = {
            "available": True,
            **{k: (str(v) if isinstance(v, Decimal) else v) for k, v in info.items()},
        }

    thresholds = {
        "watch": {"yield_bp": str(WATCH_YIELD_BP), "spread_bp": str(WATCH_SPREAD_BP)},
        "warning": {"yield_bp": str(WARNING_YIELD_BP), "spread_bp": str(WARNING_SPREAD_BP)},
    }
    base = {
        "source": "US Treasury (10Y yield) + FRED (HY spread)",
        "lookback_obs": LOOKBACK_OBS,
        "thresholds": thresholds,
        "series": series_out,
        "last_error": last_error,
    }
    if problems:
        return {**base, "available": False, "state": STATE_UNAVAILABLE, "both_rising": None,
                "reason": "; ".join(problems)}
    y_bp, s_bp = changes[YIELD_SERIES], changes[SPREAD_SERIES]
    return {**base, "available": True, "state": classify(y_bp, s_bp),
            "both_rising": bool(y_bp > 0 and s_bp > 0), "reason": None}


COUNCIL_NOTE = (
    "Advisory macro context (dashboard 'Bonds' pill): WARNING/WATCH means the 10Y Treasury yield and "
    "US High Yield spread are rising together over the lookback (bond + credit sell-off). "
    "Rule A-3 applies: WATCH caps new BUYs at 75% of normal size; WARNING caps them at 50% and blocks new "
    "Momentum_Breakouts / Episodic_Pivots buys. It never forces trims or stop changes. "
    "UNAVAILABLE means unknown, not calm."
)


def council_summary(status: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Compact (<1 KB) read-only view of get_status() for the Council DATA_PACKET and subagent prehydration."""
    s = status if isinstance(status, dict) else get_status()
    out: Dict[str, Any] = {
        "state": s.get("state", STATE_UNAVAILABLE),
        "both_rising": s.get("both_rising"),
        "lookback_trading_days": s.get("lookback_obs", LOOKBACK_OBS),
        "thresholds_bp": s.get("thresholds"),
        "source": s.get("source"),
        "note": COUNCIL_NOTE,
    }
    if not s.get("available"):
        out["reason"] = s.get("reason")
        return out
    for key, series_id in (("yield_10y", YIELD_SERIES), ("hy_oas", SPREAD_SERIES)):
        info = (s.get("series") or {}).get(series_id) or {}
        out[key] = {
            "latest_pct": info.get("latest_pct"),
            "prior_pct": info.get("prior_pct"),
            "change_bp": info.get("change_bp"),
            "as_of": info.get("latest_date"),
        }
    return out


def safe_council_summary(log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """council_summary() that never raises: on an internal error it reports UNAVAILABLE."""
    try:
        return council_summary()
    except Exception as e:
        if log:
            log(f"[Bond Stress Warning] Council summary failed: {e}")
        return {"state": STATE_UNAVAILABLE, "both_rising": None, "reason": "internal error", "note": COUNCIL_NOTE}
