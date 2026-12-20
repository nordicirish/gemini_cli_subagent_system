"""
Sector Rotation Strength & Early-Warning monitor (advisory dashboard signal only).

Tracks relative strength (1D, 5D, 20D vs SPY), momentum acceleration, and pace-normalized
volume flow across the 11 S&P GICS SPDR sector ETFs plus GEM's 4 thematic sub-sector ETFs
(SMH Semiconductors, IGV AI & Data, XBI Biotech, ITA Aerospace & Defense).

Market-wide dispersion (`rotation_index`, `spread_5d_pct`, `defensive_tilt_5d_pct`, and
`macro_tilt`) is computed strictly across the 11 GICS sector ETFs so Technology, Healthcare,
and Industrials are never double-counted. Portfolio and watchlist cross-checks run across
all 15 ETFs.

Data comes from Yahoo Finance's public daily chart endpoint (no API key, zero secrets sent)
via `fetch_stocks.safe_yf_get` when available and respects the shared `YAHOO_THROTTLE`
cooldown. All financial prices, returns, relative strength, and volume ratios use exact
`Decimal` arithmetic and fail closed (`UNAVAILABLE`) when data is missing or stale.

Advisory only: never modifies `gem_trading_rules/rules.md`, stops, position sizing, or
Protocol 06 assets.
"""

from __future__ import annotations

import datetime
import json
import os
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

try:
    from atomic_io import atomic_read_json, atomic_update_json
    from colab_calibration import load_colab_artifact
    from colab_workers.quant_scout_worker import _FALLBACK_SECTOR_MAP, infer_sector_for_ticker, normalize_sector_name
    from yahoo_throttle import YAHOO_THROTTLE, is_rate_limit_error
except ImportError:
    from python.atomic_io import atomic_read_json, atomic_update_json
    from python.colab_calibration import load_colab_artifact
    from python.colab_workers.quant_scout_worker import _FALLBACK_SECTOR_MAP, infer_sector_for_ticker, normalize_sector_name
    from python.yahoo_throttle import YAHOO_THROTTLE, is_rate_limit_error

NY_TZ = ZoneInfo("America/New_York")
BENCHMARK_SYMBOL = "SPY"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=6mo&interval=1d"
YAHOO_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search?q={symbol}&quotesCount=3&newsCount=0"

LOOKBACK_SHORT = 5
LOOKBACK_MED = 20
MIN_BARS = 21  # obs[-1] vs obs[-2], obs[-6], obs[-21]; prior 20 sessions obs[-21:-1] for avg volume
MAX_OBS_AGE_DAYS = 6
MIN_AVAILABLE_GICS = 8
FLOW_HISTORY_SESSIONS = 10  # flow_history length per sector (oldest first; last entry == today's flow_score_3d)
FLOW_SMOOTH_SESSIONS = 3  # flow_score_3d = mean of the last 3 session flow_scores (display/trend only)
FLOW_DELTA_SESSIONS = 5  # flow_delta_5d / rotation_index_delta_5d lookback

# Self-normalised relative-rotation scoring (open approximation of RS-Ratio / RS-Momentum; display only).
RRG_EMA_SPAN = 10  # EMA span applied to the sector/SPY relative-strength line
RRG_RATIO_WINDOW = 40  # z-score window for RS-Ratio (sessions)
RRG_MOM_LOOKBACK = 5  # RS-Momentum = change in RS-Ratio over this many sessions...
RRG_MOM_WINDOW = 20  # ...z-scored over this many sessions
RRG_TAIL_SESSIONS = 10  # chart tail / scaled-flow history length
RRG_SCALE = Decimal("100") / Decimal("3")  # +/-3 standard deviations -> +/-100 displayed score
# Exactly this many trailing SPY-aligned sessions feed the calculation (EMA seed + warm-up, windows, tail),
# so results do not depend on how much older history happens to be fetched.
RRG_SERIES_BARS = (
    2 * RRG_EMA_SPAN - 1 + (RRG_RATIO_WINDOW - 1) + RRG_MOM_LOOKBACK + (RRG_MOM_WINDOW - 1) + RRG_TAIL_SESSIONS
)
RRG_LEADING = "LEADING"
RRG_WEAKENING = "WEAKENING"
RRG_LAGGING = "LAGGING"
RRG_IMPROVING = "IMPROVING"
RRG_NEUTRAL = "NEUTRAL"
# Variance at or below this is treated as no dispersion: inexact Decimal EMA arithmetic on a mathematically
# flat line leaves ~1e-26 residue that would otherwise be blown up into a full-size z-score.
RRG_VARIANCE_EPSILON = Decimal("1e-12")
REFRESH_INTERVAL_SECONDS = 15 * 60
CLOSED_REFRESH_INTERVAL_SECONDS = 2 * 60 * 60
RETRY_INTERVAL_SECONDS = 3 * 60
MIN_MANUAL_REFRESH_SECONDS = 30.0
SETTINGS_PATH = os.path.join("cache", "sector_rotation_settings.json")
TICKER_SECTOR_CACHE_PATH = os.path.join("cache", "ticker_sectors_cache.json")
_EXT_SECTOR_MAP_TTL_SEC = 60.0
_TICKER_SECTOR_CACHE_TTL_SEC = 30 * 24 * 3600
_TICKER_SECTOR_MISS_TTL_SEC = 24 * 3600
_MAX_TICKER_LOOKUPS_PER_REFRESH = 8

ROTATION_SIGNAL_BUCKETS: Tuple[str, ...] = ("held_outflow", "early_inflow", "defensive_shift")
WATCH_MIN_ROTATION_INDEX = 50
DEFENSIVE_SHIFT_MIN_TILT_PCT = Decimal("2.00")
ROTATING_IN_MIN_RS_5D = Decimal("0.60")
ROTATING_OUT_MAX_RS_5D = Decimal("-0.60")

SECTOR_ROTATION_PARAM_SPECS: Dict[str, Dict[str, Any]] = {
    "held_outflow_min_strength": {
        "type": "int",
        "default": 45,
        "min": 25,
        "max": 85,
        "label": "Held outflow min strength",
        "description": "Minimum strength score (0-100) to warn & alert when a held position's sector rotates out.",
    },
    "early_inflow_min_strength": {
        "type": "int",
        "default": 65,
        "min": 40,
        "max": 95,
        "label": "Early inflow min strength",
        "description": "Minimum strength score (0-100) to emit an early sector inflow alert.",
    },
    "early_inflow_min_rvol": {
        "type": "decimal",
        "default": "1.20",
        "min": "0.90",
        "max": "2.50",
        "label": "Early inflow min 5D rVol",
        "description": "Minimum 5-day relative volume ratio required for early sector inflow alerts.",
    },
    "defensive_shift_min_index": {
        "type": "int",
        "default": 45,
        "min": 25,
        "max": 85,
        "label": "Defensive shift min index",
        "description": "Minimum market-wide rotation index (0-100) for macro defensive-shift warnings.",
    },
}

STATE_CALM = "CALM"
STATE_WATCH = "WATCH"
STATE_WARNING = "WARNING"
STATE_UNAVAILABLE = "UNAVAILABLE"

PHASE_ROTATING_IN = "ROTATING_IN"
PHASE_LEADING = "LEADING"
PHASE_NEUTRAL = "NEUTRAL"
PHASE_ROTATING_OUT = "ROTATING_OUT"
PHASE_LAGGING = "LAGGING"

TILT_DEFENSIVE_SHIFT = "DEFENSIVE_SHIFT"
TILT_RISK_ON = "RISK_ON"
TILT_CYCLICAL = "CYCLICAL_TILT"
TILT_BALANCED = "BALANCED"

_TWO_DP = Decimal("0.01")
_ONE_INT = Decimal("1")
_PRICE_MIN = Decimal("0")
_PRICE_MAX = Decimal("100000")
_ZERO = Decimal("0")
_HUNDRED = Decimal("100")


@dataclass(frozen=True)
class SectorSpec:
    etf: str
    sector: str
    short_label: str
    group: str  # "offensive" | "cyclical" | "defensive"
    is_thematic: bool = False
    parent_sector: Optional[str] = None


SECTOR_UNIVERSE: Tuple[SectorSpec, ...] = (
    # 11 S&P GICS sector ETFs
    SectorSpec("XLK", "Technology", "Tech", "offensive", False, None),
    SectorSpec("XLC", "Communication Services", "Comm Svcs", "offensive", False, None),
    SectorSpec("XLY", "Consumer Discretionary", "Cons Disc", "offensive", False, None),
    SectorSpec("XLF", "Financials", "Financials", "cyclical", False, None),
    SectorSpec("XLI", "Industrials", "Industrials", "cyclical", False, None),
    SectorSpec("XLE", "Energy", "Energy", "cyclical", False, None),
    SectorSpec("XLB", "Materials", "Materials", "cyclical", False, None),
    SectorSpec("XLV", "Healthcare", "Healthcare", "defensive", False, None),
    SectorSpec("XLP", "Consumer Staples", "Staples", "defensive", False, None),
    SectorSpec("XLU", "Utilities", "Utilities", "defensive", False, None),
    SectorSpec("XLRE", "Real Estate", "Real Estate", "defensive", False, None),
    # 4 GEM thematic sub-sector ETFs (aligns 1-to-1 with VERIFIED_SCOUT_SECTORS)
    SectorSpec("SMH", "Semiconductors", "Semis", "offensive", True, "Technology"),
    SectorSpec("IGV", "AI & Data", "AI & Data", "offensive", True, "Technology"),
    SectorSpec("XBI", "Biotech", "Biotech", "offensive", True, "Healthcare"),
    SectorSpec("ITA", "Aerospace & Defense", "Defense", "cyclical", True, "Industrials"),
)

_SPEC_BY_SECTOR: Dict[str, SectorSpec] = {s.sector: s for s in SECTOR_UNIVERSE}
_SPEC_BY_ETF: Dict[str, SectorSpec] = {s.etf: s for s in SECTOR_UNIVERSE}
_GICS_SPECS: Tuple[SectorSpec, ...] = tuple(s for s in SECTOR_UNIVERSE if not s.is_thematic)
_ALL_SYMBOLS: Tuple[str, ...] = (BENCHMARK_SYMBOL,) + tuple(s.etf for s in SECTOR_UNIVERSE)


class SectorRotationError(RuntimeError):
    """Raised when Yahoo sector ETF data cannot be fetched or fails validation."""


@dataclass(frozen=True)
class DailyBar:
    date: datetime.date
    close: Decimal
    volume: Decimal
    high: Optional[Decimal] = None
    low: Optional[Decimal] = None


@dataclass(frozen=True)
class SeriesSnapshot:
    symbol: str
    bars: Tuple[DailyBar, ...]  # oldest first
    fetched_at_utc: str


_lock = threading.Lock()
_refresh_lock = threading.Lock()
_latest: Dict[str, SeriesSnapshot] = {}
_last_error: Optional[str] = None
_last_attempt_mono: float = 0.0
_refresher: Optional[threading.Thread] = None
_settings_cache: Optional[Tuple[str, Optional[int], Dict[str, Any]]] = None
_ext_sector_map_cache: Optional[Tuple[float, Optional[int], Dict[str, str]]] = None
_ticker_sector_disk_cache: Optional[Tuple[str, Optional[int], Dict[str, str]]] = None


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _ny_now() -> datetime.datetime:
    return _utc_now().astimezone(NY_TZ)


def _iso_z(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _validate_decimal(raw: Any, label: str, *, allow_zero: bool = False, max_val: Optional[Decimal] = None) -> Decimal:
    if isinstance(raw, bool) or isinstance(raw, float) or not isinstance(raw, (Decimal, int, str)):
        raise SectorRotationError(f"Invalid {label} type: {type(raw).__name__}")
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise SectorRotationError(f"Malformed {label}: {raw!r}") from exc
    if not dec.is_finite():
        raise SectorRotationError(f"Non-finite {label}: {raw!r}")
    if allow_zero:
        if dec < _ZERO:
            raise SectorRotationError(f"Negative {label}: {raw!r}")
    elif dec <= _PRICE_MIN:
        raise SectorRotationError(f"Non-positive {label}: {raw!r}")
    if max_val is not None and dec > max_val:
        raise SectorRotationError(f"{label} {raw!r} exceeds sane bound {max_val}")
    return dec


def parse_yahoo_chart_json(raw_text: str, symbol: str) -> SeriesSnapshot:
    """Parse Yahoo v8 chart JSON using exact Decimal values (rejects floats/malformed/negative)."""
    sym = str(symbol or "").strip().upper()
    if not raw_text or not isinstance(raw_text, str):
        raise SectorRotationError(f"Empty Yahoo chart payload for {sym}")
    try:
        payload = json.loads(raw_text, parse_float=Decimal)
    except (ValueError, TypeError) as exc:
        raise SectorRotationError(f"Invalid JSON payload for {sym}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SectorRotationError(f"Unexpected Yahoo payload shape for {sym}")
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        raise SectorRotationError(f"Missing chart object for {sym}")
    results = chart.get("result")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        raise SectorRotationError(f"No chart results returned for {sym}")
    res = results[0]
    timestamps = res.get("timestamp")
    indicators = res.get("indicators")
    if not isinstance(timestamps, list) or not isinstance(indicators, dict):
        raise SectorRotationError(f"Missing timestamps/indicators for {sym}")
    quotes = indicators.get("quote")
    if not isinstance(quotes, list) or not quotes or not isinstance(quotes[0], dict):
        raise SectorRotationError(f"Missing quote array for {sym}")
    closes = quotes[0].get("close")
    volumes = quotes[0].get("volume")
    highs = quotes[0].get("high") if isinstance(quotes[0].get("high"), list) and len(quotes[0].get("high")) == len(timestamps) else None
    lows = quotes[0].get("low") if isinstance(quotes[0].get("low"), list) and len(quotes[0].get("low")) == len(timestamps) else None
    adj_closes = None
    adj_arr = indicators.get("adjclose")
    if isinstance(adj_arr, list) and adj_arr and isinstance(adj_arr[0], dict):
        cand_adj = adj_arr[0].get("adjclose")
        if isinstance(cand_adj, list) and len(cand_adj) == len(timestamps):
            adj_closes = cand_adj
    if not isinstance(closes, list) or not isinstance(volumes, list):
        raise SectorRotationError(f"Missing close/volume arrays for {sym}")
    if len(timestamps) != len(closes) or len(timestamps) != len(volumes):
        raise SectorRotationError(f"Mismatched bar array lengths for {sym}")

    today_ny = _ny_now().date()
    by_date: Dict[datetime.date, DailyBar] = {}
    for i, (ts_raw, close_raw, vol_raw) in enumerate(zip(timestamps, closes, volumes)):
        if close_raw is None or vol_raw is None:
            continue
        if isinstance(ts_raw, bool) or not isinstance(ts_raw, int):
            raise SectorRotationError(f"Invalid timestamp {ts_raw!r} for {sym}")
        close_d = _validate_decimal(close_raw, f"{sym} close", allow_zero=False, max_val=_PRICE_MAX)
        vol_d = _validate_decimal(vol_raw, f"{sym} volume", allow_zero=True)
        bar_date = datetime.datetime.fromtimestamp(ts_raw, tz=datetime.timezone.utc).astimezone(NY_TZ).date()
        # Skip zero-volume pre-market placeholder bars for the current NY session.
        if bar_date == today_ny and vol_d == _ZERO:
            continue
        # Prefer split/dividend-adjusted close when available and scale high/low consistently.
        adj_factor = Decimal("1")
        out_close = close_d
        if adj_closes is not None and adj_closes[i] is not None:
            adj_d = _validate_decimal(adj_closes[i], f"{sym} adjclose", allow_zero=False, max_val=_PRICE_MAX)
            adj_factor = adj_d / close_d
            out_close = _q2(adj_d) if adj_d >= Decimal("0.01") else adj_d
        out_high: Optional[Decimal] = None
        out_low: Optional[Decimal] = None
        if highs is not None and highs[i] is not None:
            try:
                h_d = _validate_decimal(highs[i], f"{sym} high", allow_zero=False, max_val=_PRICE_MAX)
                out_high = _q2(h_d * adj_factor)
            except SectorRotationError:
                out_high = None
        if lows is not None and lows[i] is not None:
            try:
                l_d = _validate_decimal(lows[i], f"{sym} low", allow_zero=False, max_val=_PRICE_MAX)
                out_low = _q2(l_d * adj_factor)
            except SectorRotationError:
                out_low = None
        # Keep the latest valid entry for each NY trading date (handles Yahoo's RTH duplicate today bar).
        by_date[bar_date] = DailyBar(date=bar_date, close=out_close, volume=vol_d, high=out_high, low=out_low)

    if not by_date:
        raise SectorRotationError(f"No valid daily bars returned for {sym}")
    bars = tuple(by_date[d] for d in sorted(by_date))
    return SeriesSnapshot(symbol=sym, bars=bars, fetched_at_utc=_iso_z(_utc_now()))


def _http_get(url: str, timeout: float = 5.0):
    try:
        try:
            from fetch_stocks import safe_yf_get
        except ImportError:
            from python.fetch_stocks import safe_yf_get
        return safe_yf_get(url, timeout=timeout)
    except ImportError:
        import requests
        return requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})


def fetch_symbol_snapshot(symbol: str, timeout: float = 5.0) -> SeriesSnapshot:
    sym = str(symbol or "").strip().upper()
    url = YAHOO_CHART_URL.format(symbol=sym)
    resp = _http_get(url, timeout=timeout)
    status = getattr(resp, "status_code", None)
    if status == 429:
        raise SectorRotationError(f"HTTP 429 Too Many Requests for {sym}")
    if status != 200:
        raise SectorRotationError(f"Yahoo HTTP {status if status is not None else '?'} for {sym}")
    return parse_yahoo_chart_json(getattr(resp, "text", ""), sym)


def _rth_pace_fraction(latest_bar_date: datetime.date, obs_ny: datetime.datetime) -> Decimal:
    """Fraction of the 390-min US RTH session elapsed when normalizing today's live bar volume."""
    if latest_bar_date == obs_ny.date() and obs_ny.weekday() < 5:
        mins = obs_ny.hour * 60 + obs_ny.minute
        open_min = 9 * 60 + 30
        close_min = 16 * 60
        if open_min <= mins < close_min:
            elapsed = max(30, mins - open_min)
            return Decimal(elapsed) / Decimal(390)
    return Decimal("1")


def _pct_return(latest: Decimal, prior: Decimal) -> Decimal:
    if prior <= _ZERO:
        raise SectorRotationError("Prior close must be positive")
    return _q2(((latest - prior) / prior) * _HUNDRED)


def default_thresholds() -> Dict[str, Any]:
    """Factory default values for all tunable sector-rotation thresholds."""
    return {k: spec["default"] for k, spec in SECTOR_ROTATION_PARAM_SPECS.items()}


def parameter_bounds_public() -> Dict[str, Dict[str, Any]]:
    """JSON-safe copy of parameter metadata and hard [min, max] bounds."""
    return {k: dict(spec) for k, spec in SECTOR_ROTATION_PARAM_SPECS.items()}


def _coerce_param_value(key: str, raw: Any) -> Any:
    if key not in SECTOR_ROTATION_PARAM_SPECS:
        raise ValueError(f"Unknown sector rotation parameter: {key!r}")
    spec = SECTOR_ROTATION_PARAM_SPECS[key]
    if isinstance(raw, (bool, float)) or not isinstance(raw, (Decimal, int, str)):
        raise ValueError(f"Parameter {key!r} must be exact Decimal/int/str, got {type(raw).__name__}.")
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric value for {key!r}: {raw!r}.") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite value for {key!r}: {raw!r}.")
    lo_d, hi_d = Decimal(str(spec["min"])), Decimal(str(spec["max"]))
    if not (lo_d <= dec <= hi_d):
        raise ValueError(f"Parameter {key!r} value {dec} outside allowed range [{lo_d}, {hi_d}].")
    if spec["type"] == "int":
        if dec != int(dec):
            raise ValueError(f"Parameter {key!r} must be an integer, got {raw!r}.")
        return int(dec)
    return str(_q2(dec))


def validate_threshold_updates(updates: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a non-empty mapping of threshold updates against hard bounds."""
    if not isinstance(updates, Mapping) or not updates:
        raise ValueError("Threshold updates must be a non-empty mapping.")
    cleaned: Dict[str, Any] = {}
    for key, raw in updates.items():
        k = str(key or "").strip()
        cleaned[k] = _coerce_param_value(k, raw)
    return cleaned


def _check_owner_caller() -> None:
    try:
        from improvement_proposals import is_agent_caller
    except ImportError:
        from python.improvement_proposals import is_agent_caller
    if is_agent_caller():
        raise PermissionError("Only the owner can modify sector rotation thresholds.")


def _read_settings_payload() -> Dict[str, Any]:
    global _settings_cache
    abs_path = os.path.abspath(SETTINGS_PATH)
    try:
        mtime_ns: Optional[int] = os.stat(abs_path).st_mtime_ns
    except OSError:
        mtime_ns = None
    with _lock:
        if _settings_cache is not None and _settings_cache[0] == abs_path and _settings_cache[1] == mtime_ns:
            return dict(_settings_cache[2])
    if mtime_ns is None:
        payload: Dict[str, Any] = {}
    else:
        try:
            data = atomic_read_json(SETTINGS_PATH, default={})
            payload = data if isinstance(data, dict) else {}
        except Exception:
            payload = {}
    with _lock:
        _settings_cache = (abs_path, mtime_ns, dict(payload))
    return payload


def get_thresholds_metadata() -> Dict[str, Any]:
    """Active thresholds merged over defaults, plus labels and custom-key tracking metadata."""
    defaults = default_thresholds()
    active = dict(defaults)
    payload = _read_settings_payload()
    stored = payload.get("thresholds") if isinstance(payload.get("thresholds"), dict) else {}
    for key, raw in stored.items():
        if key not in SECTOR_ROTATION_PARAM_SPECS:
            continue
        try:
            active[key] = _coerce_param_value(key, raw)
        except ValueError:
            # Corrupt individual key on disk falls back safely to its default.
            continue
    custom_keys = sorted(k for k in defaults if str(active[k]) != str(defaults[k]))
    return {
        "active": active,
        "defaults": defaults,
        "labels": {k: spec["label"] for k, spec in SECTOR_ROTATION_PARAM_SPECS.items()},
        "custom_keys": custom_keys,
        "custom_count": len(custom_keys),
        "updated_at_utc": payload.get("updated_at_utc"),
        "updated_by": payload.get("updated_by"),
    }


def get_thresholds() -> Dict[str, Any]:
    """Active sector-rotation threshold values (validated overrides over factory defaults)."""
    return get_thresholds_metadata()["active"]


def update_thresholds(updates: Mapping[str, Any], source: str = "owner") -> Dict[str, Any]:
    """Atomically persist validated threshold overrides (owner-only)."""
    global _settings_cache
    _check_owner_caller()
    cleaned = validate_threshold_updates(updates)
    now_iso = _iso_z(_utc_now())
    defaults = default_thresholds()

    def _apply(current: Any) -> Dict[str, Any]:
        doc = dict(current) if isinstance(current, dict) else {}
        existing_th = doc.get("thresholds") if isinstance(doc.get("thresholds"), dict) else {}
        merged = dict(defaults)
        for k, raw in existing_th.items():
            if k in SECTOR_ROTATION_PARAM_SPECS:
                try:
                    merged[k] = _coerce_param_value(k, raw)
                except ValueError:
                    pass
        merged.update(cleaned)
        return {
            "thresholds": merged,
            "updated_at_utc": now_iso,
            "updated_by": str(source or "owner")[:64],
        }

    with _lock:
        parent = os.path.dirname(SETTINGS_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_update_json(SETTINGS_PATH, _apply, default_factory=lambda: {"thresholds": dict(defaults)})
        _settings_cache = None
    return get_thresholds_metadata()


def reset_thresholds(source: str = "owner_reset") -> Dict[str, Any]:
    """Atomically reset all sector-rotation thresholds back to factory defaults."""
    return update_thresholds(default_thresholds(), source=source)


def snapshot_as_dataframe(symbol: str) -> Optional[Any]:
    """Return cached daily bars for `symbol` as a Close/High/Low DataFrame for local backtesting."""
    sym = str(symbol or "").strip().upper()
    with _lock:
        snap = _latest.get(sym)
    if snap is None or not snap.bars:
        return None
    import pandas as pd
    dates = [pd.Timestamp(b.date) for b in snap.bars]
    closes = [float(b.close) for b in snap.bars]
    highs = [float(b.high) if b.high is not None else float(b.close) for b in snap.bars]
    lows = [float(b.low) if b.low is not None else float(b.close) for b in snap.bars]
    return pd.DataFrame({"Close": closes, "High": highs, "Low": lows}, index=pd.DatetimeIndex(dates))


def classify_phase(
    rs_5d: Decimal,
    rs_20d: Decimal,
    rs_accel: Decimal,
    *,
    rotating_in_min_rs_5d: Decimal = ROTATING_IN_MIN_RS_5D,
    rotating_out_max_rs_5d: Decimal = ROTATING_OUT_MAX_RS_5D,
) -> str:
    """Classify a sector's rotation quadrant from 5D/20D relative strength and acceleration."""
    if rs_20d >= Decimal("0.50") and (
        rs_5d <= rotating_out_max_rs_5d or (rs_5d < _ZERO and rs_accel <= Decimal("-1.00"))
    ):
        return PHASE_ROTATING_OUT
    if rs_20d <= Decimal("0.50") and (rs_5d >= rotating_in_min_rs_5d and rs_accel >= Decimal("0.60")):
        return PHASE_ROTATING_IN
    if rs_20d > Decimal("0.50") and rs_5d >= Decimal("0.50"):
        return PHASE_LEADING
    if rs_20d < Decimal("-0.50") and rs_5d <= Decimal("-0.50"):
        return PHASE_LAGGING
    return PHASE_NEUTRAL


def compute_strength(
    rs_1d: Decimal,
    rs_5d: Decimal,
    rs_accel: Decimal,
    rvol_5d: Optional[Decimal],
    phase: str,
) -> Tuple[int, int, str]:
    """Compute unsigned strength (0..100), signed flow_score (-100..+100), and conviction label."""
    mag = abs(rs_5d) * Decimal("14") + abs(rs_accel) * Decimal("8") + abs(rs_1d) * Decimal("4")
    if rvol_5d is None:
        vol_mult = Decimal("1.00")
    else:
        raw_mult = Decimal("0.75") + (rvol_5d - Decimal("0.75")) * Decimal("0.80")
        vol_mult = min(Decimal("1.35"), max(Decimal("0.75"), raw_mult))
    strength = int(min(_HUNDRED, max(_ZERO, (mag * vol_mult).quantize(_ONE_INT, rounding=ROUND_HALF_UP))))
    if phase in (PHASE_ROTATING_IN, PHASE_LEADING):
        sign = 1
    elif phase in (PHASE_ROTATING_OUT, PHASE_LAGGING):
        sign = -1
    else:
        sign = 1 if rs_5d >= _ZERO else -1
    flow_score = sign * strength
    conviction = "STRONG" if strength >= 65 else ("MODERATE" if strength >= 35 else "MILD")
    return strength, flow_score, conviction


def _parse_iso_utc(raw: Any) -> Optional[datetime.datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _read_raw_ticker_sector_cache() -> Dict[str, Any]:
    try:
        data = atomic_read_json(TICKER_SECTOR_CACHE_PATH, default={})
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_ticker_sector_cache() -> Dict[str, str]:
    """Read fresh mapped ticker -> canonical sector entries from TICKER_SECTOR_CACHE_PATH."""
    global _ticker_sector_disk_cache
    abs_path = os.path.abspath(TICKER_SECTOR_CACHE_PATH)
    try:
        mtime_ns: Optional[int] = os.stat(abs_path).st_mtime_ns
    except OSError:
        mtime_ns = None
    with _lock:
        if (
            _ticker_sector_disk_cache is not None
            and _ticker_sector_disk_cache[0] == abs_path
            and _ticker_sector_disk_cache[1] == mtime_ns
        ):
            return dict(_ticker_sector_disk_cache[2])

    out: Dict[str, str] = {}
    if mtime_ns is not None:
        raw = _read_raw_ticker_sector_cache()
        now_utc = _utc_now()
        for raw_sym, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            sym = str(raw_sym or "").strip().upper()
            sec = str(entry.get("sector") or "").strip()
            if not sym or not sec or sec == "Other":
                continue
            updated = _parse_iso_utc(entry.get("updated_at_utc"))
            if updated is None:
                continue
            if (now_utc - updated).total_seconds() <= _TICKER_SECTOR_CACHE_TTL_SEC:
                out[sym] = normalize_sector_name(sec, symbol=sym)
    with _lock:
        _ticker_sector_disk_cache = (abs_path, mtime_ns, dict(out))
    return out


def lookup_and_cache_ticker_sectors(
    symbols: Sequence[str],
    timeout: float = 5.0,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, str]:
    """Lookup unmapped equity sectors via Yahoo search and cache atomically with TTL."""
    global _ext_sector_map_cache, _ticker_sector_disk_cache
    ext_map = _load_external_sector_map()
    raw_cache = _read_raw_ticker_sector_cache()
    now_utc = _utc_now()

    seen = set()
    to_lookup: List[str] = []
    for raw in symbols or ():
        sym = str(raw or "").strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        if sym in _SPEC_BY_ETF or sym in _FALLBACK_SECTOR_MAP or sym in ext_map:
            continue
        entry = raw_cache.get(sym)
        if isinstance(entry, dict):
            updated = _parse_iso_utc(entry.get("updated_at_utc"))
            if updated is not None:
                age_sec = (now_utc - updated).total_seconds()
                cached_sec = str(entry.get("sector") or "").strip()
                ttl = _TICKER_SECTOR_CACHE_TTL_SEC if (cached_sec and cached_sec != "Other") else _TICKER_SECTOR_MISS_TTL_SEC
                if age_sec <= ttl:
                    continue
        to_lookup.append(sym)
        if len(to_lookup) >= _MAX_TICKER_LOOKUPS_PER_REFRESH:
            break

    if not to_lookup:
        return {}

    updates: Dict[str, Dict[str, str]] = {}
    resolved_out: Dict[str, str] = {}
    for sym in to_lookup:
        if YAHOO_THROTTLE.cooling_down():
            break
        try:
            resp = _http_get(YAHOO_SEARCH_URL.format(symbol=sym), timeout=timeout)
        except Exception as exc:
            if is_rate_limit_error(exc):
                YAHOO_THROTTLE.record_rate_limited(f"sector_lookup:{sym}")
                break
            if log:
                log(f"[Sector Rotation] Sector lookup failed for {sym}: {exc}")
            continue
        status_code = getattr(resp, "status_code", None)
        if status_code == 429:
            YAHOO_THROTTLE.record_rate_limited(f"sector_lookup:{sym}")
            break
        if status_code != 200:
            continue
        try:
            payload = json.loads(getattr(resp, "text", "") or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        quotes = payload.get("quotes")
        if not isinstance(quotes, list):
            continue
        match = next(
            (q for q in quotes if isinstance(q, dict) and str(q.get("symbol") or "").strip().upper() == sym),
            None,
        )
        raw_sec = ""
        raw_ind = ""
        if isinstance(match, dict):
            raw_sec = str(match.get("sectorDisp") or match.get("sector") or "").strip()
            raw_ind = str(match.get("industryDisp") or match.get("industry") or "").strip()
        resolved = normalize_sector_name(raw_sec, sub_industry=raw_ind, symbol=sym) if (raw_sec or raw_ind) else "Other"
        if not resolved:
            resolved = "Other"
        updates[sym] = {
            "sector": resolved,
            "raw_sector": raw_sec,
            "raw_industry": raw_ind,
            "updated_at_utc": _iso_z(now_utc),
        }
        resolved_out[sym] = resolved

    if updates:
        try:
            def _merge(existing: Any) -> Dict[str, Any]:
                base = dict(existing) if isinstance(existing, dict) else {}
                base.update(updates)
                return base

            atomic_update_json(TICKER_SECTOR_CACHE_PATH, _merge, default_factory=dict)
            with _lock:
                _ext_sector_map_cache = None
                _ticker_sector_disk_cache = None
        except Exception as exc:
            if log:
                log(f"[Sector Rotation Warning] Could not persist ticker sector cache: {exc}")

    return resolved_out


def _load_external_sector_map() -> Dict[str, str]:
    """Build cached read-only ticker -> canonical sector map from quant_scout artifact, config.json, and disk cache."""
    global _ext_sector_map_cache
    now_mono = time.monotonic()
    cfg_path = os.path.join("context", "config.json")
    try:
        cfg_mtime: Optional[int] = os.stat(cfg_path).st_mtime_ns
    except OSError:
        cfg_mtime = None
    with _lock:
        if (
            _ext_sector_map_cache is not None
            and (now_mono - _ext_sector_map_cache[0]) < _EXT_SECTOR_MAP_TTL_SEC
            and _ext_sector_map_cache[1] == cfg_mtime
        ):
            return dict(_ext_sector_map_cache[2])

    out: Dict[str, str] = {}
    try:
        scout = load_colab_artifact("quant_scout")
        cands = (scout or {}).get("candidates") if isinstance(scout, dict) else None
        if isinstance(cands, list):
            for item in cands:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("ticker") or "").strip().upper()
                sec = str(item.get("sector") or "").strip()
                if sym and sec:
                    out[sym] = normalize_sector_name(sec, symbol=sym)
    except Exception:
        pass
    try:
        if cfg_mtime is not None:
            with open(cfg_path, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            scout_map = cfg.get("SCOUT_TICKER_MAP") if isinstance(cfg, dict) else None
            if isinstance(scout_map, dict):
                for raw_sec, tickers in scout_map.items():
                    if not isinstance(tickers, list):
                        continue
                    norm_sec = normalize_sector_name(str(raw_sec))
                    for raw_sym in tickers:
                        sym = str(raw_sym or "").strip().upper()
                        if sym and sym not in out:
                            out[sym] = norm_sec
    except Exception:
        pass
    try:
        for sym, sec in _load_ticker_sector_cache().items():
            if sym and sym not in out:
                out[sym] = sec
    except Exception:
        pass
    with _lock:
        _ext_sector_map_cache = (now_mono, cfg_mtime, dict(out))
    return out


def _resolve_ticker_sector(symbol: str, ext_map: Dict[str, str]) -> str:
    sym = str(symbol or "").strip().upper()
    if not sym:
        return "Other"
    spec = _SPEC_BY_ETF.get(sym)
    if spec is not None:
        return spec.sector
    sec = infer_sector_for_ticker(sym, ext_map)
    return sec if sec else "Other"


def _check_snapshot_fresh(snap: Optional[SeriesSnapshot], today_ny: datetime.date) -> Tuple[Optional[SeriesSnapshot], Optional[str]]:
    if snap is None:
        return None, "no data fetched yet"
    if len(snap.bars) < MIN_BARS:
        return None, f"only {len(snap.bars)} observations (need {MIN_BARS})"
    latest_date = snap.bars[-1].date
    age_days = (today_ny - latest_date).days
    if age_days < -1:
        return None, f"latest bar {latest_date.isoformat()} is in the future"
    if age_days > MAX_OBS_AGE_DAYS:
        return None, f"latest bar {latest_date.isoformat()} is {age_days} days old"
    return snap, None


def _obs_ny_from_snapshot(snap: SeriesSnapshot, fallback_ny: datetime.datetime) -> datetime.datetime:
    raw = str(snap.fetched_at_utc or "").strip()
    if raw:
        try:
            dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(NY_TZ)
        except ValueError:
            pass
    return fallback_ny


def _compute_metrics(snap: SeriesSnapshot, fallback_ny: datetime.datetime) -> Dict[str, Any]:
    obs = snap.bars
    latest = obs[-1]
    prev_1d = obs[-2]
    prev_5d = obs[-1 - LOOKBACK_SHORT]
    prev_20d = obs[-1 - LOOKBACK_MED]

    ret_1d = _pct_return(latest.close, prev_1d.close)
    ret_5d = _pct_return(latest.close, prev_5d.close)
    ret_20d = _pct_return(latest.close, prev_20d.close)

    prior_20_vols = [b.volume for b in obs[-1 - LOOKBACK_MED:-1]]
    avg_vol_20d = sum(prior_20_vols, _ZERO) / Decimal(LOOKBACK_MED)
    pace = _rth_pace_fraction(latest.date, _obs_ny_from_snapshot(snap, fallback_ny))

    rvol_1d: Optional[Decimal] = None
    rvol_5d: Optional[Decimal] = None
    if avg_vol_20d > _ZERO:
        paced_today_vol = latest.volume / pace
        rvol_1d = _q2(paced_today_vol / avg_vol_20d)
        prev_4_vols = sum((b.volume for b in obs[-LOOKBACK_SHORT:-1]), _ZERO)
        vol_5d_avg = (prev_4_vols + paced_today_vol) / Decimal(LOOKBACK_SHORT)
        rvol_5d = _q2(vol_5d_avg / avg_vol_20d)

    return {
        "latest_price": latest.close,
        "latest_date": latest.date.isoformat(),
        "fetched_at_utc": snap.fetched_at_utc,
        "ret_1d_pct": ret_1d,
        "ret_5d_pct": ret_5d,
        "ret_20d_pct": ret_20d,
        "rvol_1d": rvol_1d,
        "rvol_5d": rvol_5d,
    }


def _mean_decimal(values: Sequence[Decimal]) -> Optional[Decimal]:
    if not values:
        return None
    return sum(values, _ZERO) / Decimal(len(values))


def _truncate_snapshot(snap: SeriesSnapshot, offset: int) -> Optional[SeriesSnapshot]:
    """Snapshot as it stood `offset` sessions ago (None when too few bars remain)."""
    if offset <= 0:
        return snap
    if len(snap.bars) - offset < MIN_BARS:
        return None
    return SeriesSnapshot(symbol=snap.symbol, bars=snap.bars[:-offset], fetched_at_utc=snap.fetched_at_utc)


def _relative_reading(m: Mapping[str, Any], spy_m: Mapping[str, Any]) -> Dict[str, Any]:
    """Relative-strength reading of one sector's metrics vs SPY metrics for the same session."""
    rs_1d = _q2(m["ret_1d_pct"] - spy_m["ret_1d_pct"])
    rs_5d = _q2(m["ret_5d_pct"] - spy_m["ret_5d_pct"])
    rs_20d = _q2(m["ret_20d_pct"] - spy_m["ret_20d_pct"])
    rs_accel = _q2(rs_5d - (rs_20d / Decimal("4")))
    phase = classify_phase(
        rs_5d,
        rs_20d,
        rs_accel,
        rotating_in_min_rs_5d=ROTATING_IN_MIN_RS_5D,
        rotating_out_max_rs_5d=ROTATING_OUT_MAX_RS_5D,
    )
    strength, flow_score, conviction = compute_strength(rs_1d, rs_5d, rs_accel, m["rvol_5d"], phase)
    return {
        "rs_1d": rs_1d,
        "rs_5d": rs_5d,
        "rs_20d": rs_20d,
        "rs_accel": rs_accel,
        "phase": phase,
        "strength": strength,
        "flow_score": flow_score,
        "conviction": conviction,
        "rvol_5d": m["rvol_5d"],
    }


def _smoothed_flow(raw_flow: Mapping[int, Optional[int]], offset: int) -> Optional[int]:
    """Mean of the FLOW_SMOOTH_SESSIONS raw flow scores ending `offset` sessions ago (None if any is missing)."""
    window = [raw_flow.get(offset + k) for k in range(FLOW_SMOOTH_SESSIONS)]
    if any(v is None for v in window):
        return None
    mean = Decimal(sum(window)) / Decimal(FLOW_SMOOTH_SESSIONS)
    return int(mean.quantize(_ONE_INT, rounding=ROUND_HALF_UP))


def _flow_delta(smoothed: Mapping[int, Optional[int]], offset: int) -> Optional[int]:
    """Change in smoothed flow score versus `offset` sessions ago (None when either end is missing)."""
    now, past = smoothed.get(0), smoothed.get(offset)
    if now is None or past is None:
        return None
    return now - past


def _ema(values: Sequence[Decimal], span: int) -> List[Decimal]:
    """EMA seeded with the SMA of the first `span` values; output[i] corresponds to values[span - 1 + i]."""
    if span <= 0 or len(values) < span:
        return []
    alpha = Decimal(2) / Decimal(span + 1)
    cur = sum(values[:span], _ZERO) / Decimal(span)
    out = [cur]
    for v in values[span:]:
        cur = alpha * v + (_ONE_INT - alpha) * cur
        out.append(cur)
    return out


def _zscore_last(window: Sequence[Decimal]) -> Decimal:
    """Population z-score of the last value within `window`; 0 when the window has no (or only rounding) dispersion."""
    n = Decimal(len(window))
    mean = sum(window, _ZERO) / n
    var = sum(((v - mean) * (v - mean) for v in window), _ZERO) / n
    if var <= RRG_VARIANCE_EPSILON:
        return _ZERO
    return (window[-1] - mean) / var.sqrt()


def _scale_rrg(value: Decimal) -> int:
    """Map a 100-centred RS-Ratio / RS-Momentum to the -100..+100 display scale (+/-3 sd = +/-100)."""
    scaled = ((value - _HUNDRED) * RRG_SCALE).quantize(_ONE_INT, rounding=ROUND_HALF_UP)
    return int(max(-_HUNDRED, min(_HUNDRED, scaled)))


def rrg_quadrant(rs_ratio: Decimal, rs_momentum: Decimal) -> str:
    """Quadrant of an (RS-Ratio, RS-Momentum) point; exactly (100, 100) (no relative movement) is NEUTRAL."""
    if rs_ratio == _HUNDRED and rs_momentum == _HUNDRED:
        return RRG_NEUTRAL
    if rs_ratio >= _HUNDRED:
        return RRG_LEADING if rs_momentum >= _HUNDRED else RRG_WEAKENING
    return RRG_IMPROVING if rs_momentum >= _HUNDRED else RRG_LAGGING


def compute_rrg(snap: SeriesSnapshot, spy_snap: SeriesSnapshot) -> Optional[Dict[str, Any]]:
    """Self-normalised relative rotation of one ETF vs SPY over the trailing RRG_SERIES_BARS SPY sessions.

    RS = 100 * close / SPY close; smoothed with an EMA; RS-Ratio = 100 + z-score of the smoothed line over
    RRG_RATIO_WINDOW sessions; RS-Momentum = 100 + z-score of the RRG_MOM_LOOKBACK-session change in RS-Ratio
    over RRG_MOM_WINDOW sessions. Returns None (fail closed) when any of those SPY sessions is missing for the ETF.
    """
    spy_bars = spy_snap.bars[-RRG_SERIES_BARS:]
    if len(spy_bars) < RRG_SERIES_BARS:
        return None
    sector_close = {b.date: b.close for b in snap.bars}
    rs: List[Decimal] = []
    for b in spy_bars:
        c = sector_close.get(b.date)
        if c is None or b.close <= _ZERO:
            return None
        rs.append(_HUNDRED * c / b.close)

    ema = _ema(rs, RRG_EMA_SPAN)[RRG_EMA_SPAN:]  # discard warm-up so the seed barely matters
    ratios = [
        _HUNDRED + _zscore_last(ema[i - RRG_RATIO_WINDOW + 1:i + 1])
        for i in range(RRG_RATIO_WINDOW - 1, len(ema))
    ]
    rocs = [ratios[i] - ratios[i - RRG_MOM_LOOKBACK] for i in range(RRG_MOM_LOOKBACK, len(ratios))]
    moms = [
        _HUNDRED + _zscore_last(rocs[i - RRG_MOM_WINDOW + 1:i + 1])
        for i in range(RRG_MOM_WINDOW - 1, len(rocs))
    ]
    if len(moms) != RRG_TAIL_SESSIONS:
        raise SectorRotationError(f"RRG window arithmetic produced {len(moms)} momentum points")
    tail_ratios = ratios[-RRG_TAIL_SESSIONS:]
    rs_ratio = tail_ratios[-1]
    rs_momentum = moms[-1]
    return {
        "rs_ratio": str(_q2(rs_ratio)),
        "rs_momentum": str(_q2(rs_momentum)),
        "rrg_quadrant": rrg_quadrant(rs_ratio, rs_momentum),
        "flow_scaled": _scale_rrg(rs_ratio),
        "momentum_scaled": _scale_rrg(rs_momentum),
        "flow_scaled_history": [_scale_rrg(r) for r in tail_ratios],
        "rrg_tail": [[str(_q2(r)), str(_q2(m))] for r, m in zip(tail_ratios, moms)],
    }


def _rrg_empty() -> Dict[str, Any]:
    """RRG fields for a row without enough aligned history (fresh lists per row; nothing shared)."""
    return {
        "rs_ratio": None,
        "rs_momentum": None,
        "rrg_quadrant": None,
        "flow_scaled": None,
        "momentum_scaled": None,
        "flow_scaled_history": [],
        "rrg_tail": [],
    }


def _rotation_index_from(readings: Sequence[Tuple[Decimal, Optional[Decimal]]]) -> Tuple[int, Decimal]:
    """Market-wide dispersion index (0..100) and top-3 vs bottom-3 5D spread from GICS (rs_5d, rvol_5d)."""
    by_rs = sorted(readings, key=lambda r: r[0], reverse=True)
    top3 = by_rs[:3]
    bot3 = by_rs[-3:]
    top3_avg = _mean_decimal([r[0] for r in top3]) or _ZERO
    bot3_avg = _mean_decimal([r[0] for r in bot3]) or _ZERO
    spread_5d = max(_ZERO, _q2(top3_avg - bot3_avg))
    mover_rvols = [r[1] for r in (top3 + bot3) if r[1] is not None]
    mover_rvol_mean = _mean_decimal(mover_rvols)
    if mover_rvol_mean is None:
        mkt_vol_mult = Decimal("1.00")
    else:
        raw_mkt_mult = Decimal("0.80") + (mover_rvol_mean - Decimal("0.80")) * Decimal("0.75")
        mkt_vol_mult = min(Decimal("1.25"), max(Decimal("0.80"), raw_mkt_mult))
    rotation_index = int(
        min(_HUNDRED, max(_ZERO, (spread_5d * Decimal("12.5") * mkt_vol_mult).quantize(_ONE_INT, rounding=ROUND_HALF_UP)))
    )
    return rotation_index, spread_5d


def get_status(
    held_tickers: Sequence[str] = (),
    watchlist_tickers: Sequence[str] = (),
    now_ny: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Build JSON-safe sector rotation status (all numeric prices/returns/ratios as exact strings)."""
    cur_ny = now_ny.astimezone(NY_TZ) if now_ny is not None else _ny_now()
    today_ny = cur_ny.date()
    with _lock:
        snaps = dict(_latest)
        last_error = _last_error

    th_meta = get_thresholds_metadata()
    th = th_meta["active"]
    held_outflow_min = int(th["held_outflow_min_strength"])
    def_min_idx = int(th["defensive_shift_min_index"])

    base: Dict[str, Any] = {
        "source": "Yahoo Finance (daily ETF bars)",
        "benchmark_symbol": BENCHMARK_SYMBOL,
        "lookback_short": LOOKBACK_SHORT,
        "lookback_med": LOOKBACK_MED,
        "last_error": last_error,
        "throttle": YAHOO_THROTTLE.status(),
        "thresholds": th_meta,
    }

    spy_snap, spy_err = _check_snapshot_fresh(snaps.get(BENCHMARK_SYMBOL), today_ny)
    if spy_snap is None:
        return {
            **base,
            "available": False,
            "state": STATE_UNAVAILABLE,
            "reason": f"{BENCHMARK_SYMBOL}: {spy_err}",
            "as_of_date": None,
            "fetched_at_utc": None,
            "gics_available": 0,
            "gics_total": len(_GICS_SPECS),
            "rotation_index": None,
            "rotation_index_prev_5d": None,
            "rotation_index_delta_5d": None,
            "intensity_label": None,
            "spread_5d_pct": None,
            "macro_tilt": None,
            "defensive_tilt_5d_pct": None,
            "benchmark": None,
            "sectors": [],
            "early_inflows": [],
            "early_outflows": [],
            "held_outflow_warnings": [],
            "held_inflow_tailwinds": [],
            "watchlist_inflow_leaders": [],
            "unclassified_holdings": [],
            "unavailable_held_sectors": [],
            "ticker_sectors": {},
        }

    spy_m = _compute_metrics(spy_snap, cur_ny)
    spy_latest_date = spy_snap.bars[-1].date

    # SPY metrics as they stood 1..N sessions ago (display-only smoothed flow history / trend deltas).
    max_offset = FLOW_HISTORY_SESSIONS + FLOW_SMOOTH_SESSIONS - 2
    spy_prior: Dict[int, Tuple[datetime.date, Dict[str, Any]]] = {}
    for offset in range(1, max_offset + 1):
        t_spy = _truncate_snapshot(spy_snap, offset)
        if t_spy is None:
            break
        try:
            spy_prior[offset] = (t_spy.bars[-1].date, _compute_metrics(t_spy, cur_ny))
        except SectorRotationError:
            break

    # Normalize & deduplicate held / watched lists; resolve each ticker once.
    ext_map = _load_external_sector_map()
    held_clean: List[str] = []
    held_seen = set()
    for raw in held_tickers or ():
        sym = str(raw or "").strip().upper()
        if sym and sym not in held_seen:
            held_seen.add(sym)
            held_clean.append(sym)
    watch_clean: List[str] = []
    watch_seen = set()
    for raw in watchlist_tickers or ():
        sym = str(raw or "").strip().upper()
        if sym and sym not in watch_seen and sym not in held_seen:
            watch_seen.add(sym)
            watch_clean.append(sym)

    ticker_sector_by_sym: Dict[str, str] = {}
    for sym in held_clean + watch_clean:
        ticker_sector_by_sym[sym] = _resolve_ticker_sector(sym, ext_map)

    unclassified_holdings = sorted(
        sym for sym in held_clean if ticker_sector_by_sym.get(sym, "Other") not in _SPEC_BY_SECTOR
    )

    rows: List[Dict[str, Any]] = []
    raw_gics: List[Dict[str, Any]] = []
    missing_reasons: List[str] = []
    unavailable_held_sectors: List[str] = []
    latest_fetched_utc = spy_m["fetched_at_utc"]

    for spec in SECTOR_UNIVERSE:
        snap, err = _check_snapshot_fresh(snaps.get(spec.etf), today_ny)
        if snap is not None and snap.bars[-1].date != spy_latest_date:
            err = f"bar date {snap.bars[-1].date.isoformat()} != {BENCHMARK_SYMBOL} {spy_latest_date.isoformat()}"
            snap = None
        if snap is None:
            missing_reasons.append(f"{spec.etf}: {err}")
            if any(ticker_sector_by_sym.get(sym) == spec.sector for sym in held_clean):
                unavailable_held_sectors.append(spec.sector)
            continue
        m = _compute_metrics(snap, cur_ny)
        if m["fetched_at_utc"] > latest_fetched_utc:
            latest_fetched_utc = m["fetched_at_utc"]
        cur = _relative_reading(m, spy_m)
        rs_1d, rs_5d, rs_20d, rs_accel = cur["rs_1d"], cur["rs_5d"], cur["rs_20d"], cur["rs_accel"]
        phase = cur["phase"]
        strength, flow_score, conviction = cur["strength"], cur["flow_score"], cur["conviction"]

        # Past readings on the same bars (strict SPY date alignment per offset; None when unavailable).
        prior_readings: Dict[int, Optional[Dict[str, Any]]] = {}
        for offset in range(1, max_offset + 1):
            reading: Optional[Dict[str, Any]] = None
            t_snap = _truncate_snapshot(snap, offset)
            spy_entry = spy_prior.get(offset)
            if t_snap is not None and spy_entry is not None and t_snap.bars[-1].date == spy_entry[0]:
                try:
                    reading = _relative_reading(_compute_metrics(t_snap, cur_ny), spy_entry[1])
                except SectorRotationError:
                    reading = None
            prior_readings[offset] = reading
        raw_flow: Dict[int, Optional[int]] = {0: flow_score}
        for offset, reading in prior_readings.items():
            raw_flow[offset] = reading["flow_score"] if reading else None
        smoothed = {o: _smoothed_flow(raw_flow, o) for o in range(FLOW_HISTORY_SESSIONS)}
        flow_score_3d = smoothed[0]
        flow_history: List[Optional[int]] = [smoothed[o] for o in range(FLOW_HISTORY_SESSIONS - 1, -1, -1)]
        prev_5d = prior_readings.get(FLOW_DELTA_SESSIONS)

        try:
            rrg = compute_rrg(snap, spy_snap) or _rrg_empty()
        except (SectorRotationError, InvalidOperation):
            rrg = _rrg_empty()

        matched_held = sorted(
            sym for sym in held_clean if ticker_sector_by_sym.get(sym) == spec.sector
        )
        matched_watch = sorted(
            sym for sym in watch_clean if ticker_sector_by_sym.get(sym) == spec.sector
        )

        rec = {
            "etf": spec.etf,
            "sector": spec.sector,
            "short_label": spec.short_label,
            "group": spec.group,
            "is_thematic": spec.is_thematic,
            "parent_sector": spec.parent_sector,
            "price": str(m["latest_price"]),
            "ret_1d_pct": str(m["ret_1d_pct"]),
            "ret_5d_pct": str(m["ret_5d_pct"]),
            "ret_20d_pct": str(m["ret_20d_pct"]),
            "rs_1d_pct": str(rs_1d),
            "rs_5d_pct": str(rs_5d),
            "rs_20d_pct": str(rs_20d),
            "rs_accel_pct": str(rs_accel),
            "rvol_1d": str(m["rvol_1d"]) if m["rvol_1d"] is not None else None,
            "rvol_5d": str(m["rvol_5d"]) if m["rvol_5d"] is not None else None,
            "phase": phase,
            "strength_score": strength,
            "flow_score": flow_score,
            "conviction": conviction,
            "flow_score_3d": flow_score_3d,
            "flow_history": flow_history,
            "flow_delta_1d": _flow_delta(smoothed, 1),
            "flow_delta_5d": _flow_delta(smoothed, FLOW_DELTA_SESSIONS),
            **rrg,
            "held_tickers": matched_held,
            "watchlist_tickers": matched_watch,
            "as_of_date": m["latest_date"],
            "_rs_5d": rs_5d,
            "_rvol_5d": m["rvol_5d"],
            "_prev_5d": prev_5d,
        }
        rows.append(rec)
        if not spec.is_thematic:
            raw_gics.append(rec)

    if len(raw_gics) < MIN_AVAILABLE_GICS:
        detail = f"only {len(raw_gics)}/{len(_GICS_SPECS)} GICS sectors available (need {MIN_AVAILABLE_GICS})"
        if missing_reasons:
            detail = f"{detail}; {'; '.join(missing_reasons[:4])}"
        return {
            **base,
            "available": False,
            "state": STATE_UNAVAILABLE,
            "reason": detail,
            "as_of_date": spy_m["latest_date"],
            "fetched_at_utc": latest_fetched_utc,
            "gics_available": len(raw_gics),
            "gics_total": len(_GICS_SPECS),
            "rotation_index": None,
            "rotation_index_prev_5d": None,
            "rotation_index_delta_5d": None,
            "intensity_label": None,
            "spread_5d_pct": None,
            "macro_tilt": None,
            "defensive_tilt_5d_pct": None,
            "benchmark": {
                "symbol": BENCHMARK_SYMBOL,
                "price": str(spy_m["latest_price"]),
                "ret_1d_pct": str(spy_m["ret_1d_pct"]),
                "ret_5d_pct": str(spy_m["ret_5d_pct"]),
                "ret_20d_pct": str(spy_m["ret_20d_pct"]),
                "as_of_date": spy_m["latest_date"],
            },
            "sectors": [],
            "early_inflows": [],
            "early_outflows": [],
            "held_outflow_warnings": [],
            "held_inflow_tailwinds": [],
            "watchlist_inflow_leaders": [],
            "unclassified_holdings": unclassified_holdings,
            "unavailable_held_sectors": sorted(unavailable_held_sectors),
            "ticker_sectors": {
                sym: (
                    {
                        "sector": _SPEC_BY_SECTOR[sec].sector,
                        "short_label": _SPEC_BY_SECTOR[sec].short_label,
                        "etf": _SPEC_BY_SECTOR[sec].etf,
                        "phase": None,
                        "strength_score": None,
                        "flow_score": None,
                        "flow_score_3d": None,
                        "flow_delta_5d": None,
                        "flow_scaled": None,
                        "momentum_scaled": None,
                        "rrg_quadrant": None,
                        "rs_5d_pct": None,
                        "rvol_5d": None,
                        "available": False,
                    }
                    if sec in _SPEC_BY_SECTOR
                    else {
                        "sector": "Other",
                        "short_label": "Other",
                        "etf": None,
                        "phase": None,
                        "strength_score": None,
                        "flow_score": None,
                        "flow_score_3d": None,
                        "flow_delta_5d": None,
                        "flow_scaled": None,
                        "momentum_scaled": None,
                        "rrg_quadrant": None,
                        "rs_5d_pct": None,
                        "rvol_5d": None,
                        "available": False,
                    }
                )
                for sym, sec in ticker_sector_by_sym.items()
            },
        }

    # Market-wide dispersion strictly across the 11 GICS sector ETFs (no double-counting thematics).
    rotation_index, spread_5d = _rotation_index_from([(r["_rs_5d"], r["_rvol_5d"]) for r in raw_gics])
    prior_gics = [r["_prev_5d"] for r in raw_gics if r["_prev_5d"] is not None]
    rotation_index_prev_5d: Optional[int] = None
    if len(prior_gics) >= MIN_AVAILABLE_GICS:
        rotation_index_prev_5d, _ = _rotation_index_from([(p["rs_5d"], p["rvol_5d"]) for p in prior_gics])
    if rotation_index < 30:
        intensity_label = "LOW"
    elif rotation_index < 55:
        intensity_label = "MODERATE"
    elif rotation_index < 75:
        intensity_label = "STRONG"
    else:
        intensity_label = "EXTREME"

    def_rs = [r["_rs_5d"] for r in raw_gics if r["group"] == "defensive"]
    off_rs = [r["_rs_5d"] for r in raw_gics if r["group"] == "offensive"]
    cyc_rs = [r["_rs_5d"] for r in raw_gics if r["group"] == "cyclical"]
    def_mean = _mean_decimal(def_rs) or _ZERO
    off_mean = _mean_decimal(off_rs) or _ZERO
    cyc_mean = _mean_decimal(cyc_rs) or _ZERO
    defensive_tilt_5d = _q2(def_mean - off_mean)
    def_pos_count = sum(1 for v in def_rs if v > _ZERO)
    off_pos_count = sum(1 for v in off_rs if v > _ZERO)

    if defensive_tilt_5d >= DEFENSIVE_SHIFT_MIN_TILT_PCT and def_pos_count >= 2:
        macro_tilt = TILT_DEFENSIVE_SHIFT
    elif defensive_tilt_5d <= -DEFENSIVE_SHIFT_MIN_TILT_PCT and off_pos_count >= 2:
        macro_tilt = TILT_RISK_ON
    elif (cyc_mean - off_mean) >= Decimal("1.00") and (cyc_mean - def_mean) >= Decimal("1.00"):
        macro_tilt = TILT_CYCLICAL
    else:
        macro_tilt = TILT_BALANCED

    # Sort all 15 sector rows by strength descending, then signed flow_score descending.
    rows.sort(key=lambda r: (r["strength_score"], r["flow_score"], r["sector"]), reverse=True)

    early_inflows: List[Dict[str, Any]] = []
    early_outflows: List[Dict[str, Any]] = []
    held_outflow_warnings: List[Dict[str, Any]] = []
    held_inflow_tailwinds: List[Dict[str, Any]] = []
    watchlist_inflow_leaders: List[Dict[str, Any]] = []

    clean_sectors: List[Dict[str, Any]] = []
    for r in rows:
        rs_5d_val = r["_rs_5d"]
        public = {k: v for k, v in r.items() if not k.startswith("_")}
        clean_sectors.append(public)
        brief = {
            "etf": public["etf"],
            "sector": public["sector"],
            "short_label": public["short_label"],
            "phase": public["phase"],
            "strength_score": public["strength_score"],
            "flow_score": public["flow_score"],
            "rs_5d_pct": public["rs_5d_pct"],
            "rs_accel_pct": public["rs_accel_pct"],
            "rvol_5d": public["rvol_5d"],
            "held_tickers": public["held_tickers"],
            "watchlist_tickers": public["watchlist_tickers"],
        }
        if public["phase"] == PHASE_ROTATING_IN:
            early_inflows.append(brief)
        elif public["phase"] == PHASE_ROTATING_OUT:
            early_outflows.append(brief)

        if public["held_tickers"]:
            if (
                public["phase"] == PHASE_ROTATING_OUT
                or (public["phase"] == PHASE_LAGGING and rs_5d_val <= Decimal("-1.50"))
            ) and public["strength_score"] >= held_outflow_min:
                held_outflow_warnings.append({
                    "etf": public["etf"],
                    "sector": public["sector"],
                    "phase": public["phase"],
                    "strength_score": public["strength_score"],
                    "rs_5d_pct": public["rs_5d_pct"],
                    "rvol_5d": public["rvol_5d"],
                    "tickers": list(public["held_tickers"]),
                })
            elif public["phase"] in (PHASE_ROTATING_IN, PHASE_LEADING) and public["strength_score"] >= 35:
                held_inflow_tailwinds.append({
                    "etf": public["etf"],
                    "sector": public["sector"],
                    "phase": public["phase"],
                    "strength_score": public["strength_score"],
                    "rs_5d_pct": public["rs_5d_pct"],
                    "tickers": list(public["held_tickers"]),
                })
        if public["watchlist_tickers"] and public["phase"] in (PHASE_ROTATING_IN, PHASE_LEADING) and public["strength_score"] >= 45:
            watchlist_inflow_leaders.append({
                "etf": public["etf"],
                "sector": public["sector"],
                "phase": public["phase"],
                "strength_score": public["strength_score"],
                "rs_5d_pct": public["rs_5d_pct"],
                "tickers": list(public["watchlist_tickers"]),
            })

    if (
        macro_tilt == TILT_DEFENSIVE_SHIFT
        and rotation_index >= def_min_idx
        and defensive_tilt_5d >= DEFENSIVE_SHIFT_MIN_TILT_PCT
    ) or bool(held_outflow_warnings):
        overall_state = STATE_WARNING
    elif (
        rotation_index >= WATCH_MIN_ROTATION_INDEX
        or macro_tilt in (TILT_DEFENSIVE_SHIFT, TILT_RISK_ON)
        or any(
            s["phase"] in (PHASE_ROTATING_IN, PHASE_ROTATING_OUT) and s["strength_score"] >= WATCH_MIN_ROTATION_INDEX
            for s in clean_sectors
        )
    ):
        overall_state = STATE_WATCH
    else:
        overall_state = STATE_CALM

    sector_row_by_name = {r["sector"]: r for r in clean_sectors}
    ticker_sectors: Dict[str, Dict[str, Any]] = {}
    for sym, sec in ticker_sector_by_sym.items():
        if sec in sector_row_by_name:
            r = sector_row_by_name[sec]
            ticker_sectors[sym] = {
                "sector": r["sector"],
                "short_label": r["short_label"],
                "etf": r["etf"],
                "phase": r["phase"],
                "strength_score": r["strength_score"],
                "flow_score": r["flow_score"],
                "flow_score_3d": r["flow_score_3d"],
                "flow_delta_5d": r["flow_delta_5d"],
                "flow_scaled": r["flow_scaled"],
                "momentum_scaled": r["momentum_scaled"],
                "rrg_quadrant": r["rrg_quadrant"],
                "rs_5d_pct": r["rs_5d_pct"],
                "rvol_5d": r["rvol_5d"],
                "available": True,
            }
        elif sec in _SPEC_BY_SECTOR:
            spec = _SPEC_BY_SECTOR[sec]
            ticker_sectors[sym] = {
                "sector": spec.sector,
                "short_label": spec.short_label,
                "etf": spec.etf,
                "phase": None,
                "strength_score": None,
                "flow_score": None,
                "flow_score_3d": None,
                "flow_delta_5d": None,
                "flow_scaled": None,
                "momentum_scaled": None,
                "rrg_quadrant": None,
                "rs_5d_pct": None,
                "rvol_5d": None,
                "available": False,
            }
        else:
            ticker_sectors[sym] = {
                "sector": "Other",
                "short_label": "Other",
                "etf": None,
                "phase": None,
                "strength_score": None,
                "flow_score": None,
                "flow_score_3d": None,
                "flow_delta_5d": None,
                "flow_scaled": None,
                "momentum_scaled": None,
                "rrg_quadrant": None,
                "rs_5d_pct": None,
                "rvol_5d": None,
                "available": False,
            }

    return {
        **base,
        "available": True,
        "state": overall_state,
        "reason": None,
        "as_of_date": spy_m["latest_date"],
        "fetched_at_utc": latest_fetched_utc,
        "gics_available": len(raw_gics),
        "gics_total": len(_GICS_SPECS),
        "rotation_index": rotation_index,
        "rotation_index_prev_5d": rotation_index_prev_5d,
        "rotation_index_delta_5d": (
            rotation_index - rotation_index_prev_5d if rotation_index_prev_5d is not None else None
        ),
        "intensity_label": intensity_label,
        "spread_5d_pct": str(spread_5d),
        "macro_tilt": macro_tilt,
        "defensive_tilt_5d_pct": str(defensive_tilt_5d),
        "benchmark": {
            "symbol": BENCHMARK_SYMBOL,
            "price": str(spy_m["latest_price"]),
            "ret_1d_pct": str(spy_m["ret_1d_pct"]),
            "ret_5d_pct": str(spy_m["ret_5d_pct"]),
            "ret_20d_pct": str(spy_m["ret_20d_pct"]),
            "as_of_date": spy_m["latest_date"],
        },
        "sectors": clean_sectors,
        "early_inflows": early_inflows[:4],
        "early_outflows": early_outflows[:4],
        "held_outflow_warnings": held_outflow_warnings,
        "held_inflow_tailwinds": held_inflow_tailwinds,
        "watchlist_inflow_leaders": watchlist_inflow_leaders[:4],
        "unclassified_holdings": unclassified_holdings,
        "unavailable_held_sectors": sorted(unavailable_held_sectors),
        "ticker_sectors": ticker_sectors,
    }


def emit_alerts_if_needed(
    status: Dict[str, Any],
    alert_sink: Callable[..., Any],
    ny_date: Optional[str] = None,
) -> int:
    """Emit idempotent once-per-bar-session advisory alerts for strong rotation signals."""
    if not isinstance(status, dict) or not status.get("available"):
        return 0
    day = str(ny_date or status.get("as_of_date") or "").strip()
    if not day:
        return 0
    th_active = ((status.get("thresholds") or {}).get("active")) if isinstance(status.get("thresholds"), dict) else None
    th = th_active if isinstance(th_active, dict) else get_thresholds()
    held_min_str = int(th["held_outflow_min_strength"])
    def_min_idx = int(th["defensive_shift_min_index"])
    inflow_min_str = int(th["early_inflow_min_strength"])
    inflow_min_rvol = Decimal(str(th["early_inflow_min_rvol"]))
    sectors_by_etf = {
        str(s.get("etf") or "").upper(): s
        for s in (status.get("sectors") or [])
        if isinstance(s, dict) and s.get("etf")
    }
    emitted = 0

    rot_idx = int(status.get("rotation_index") or 0)
    try:
        def_tilt_d = Decimal(str(status.get("defensive_tilt_5d_pct") or "0"))
    except InvalidOperation:
        def_tilt_d = _ZERO

    if (
        status.get("state") == STATE_WARNING
        and status.get("macro_tilt") == TILT_DEFENSIVE_SHIFT
        and rot_idx >= def_min_idx
        and def_tilt_d >= DEFENSIVE_SHIFT_MIN_TILT_PCT
    ):
        tilt_val = status.get("defensive_tilt_5d_pct") or "0"
        offensive_rows = [
            s for s in (status.get("sectors") or [])
            if isinstance(s, dict) and not s.get("is_thematic") and s.get("group") == "offensive"
        ]
        if offensive_rows:
            target_row = min(offensive_rows, key=lambda r: Decimal(str(r.get("rs_5d_pct") or "0")))
        else:
            target_row = sectors_by_etf.get("XLK") or {}
        target_etf = str(target_row.get("etf") or "XLK").upper()
        def_extra: Dict[str, Any] = {
            "news_category": "sector",
            "direction": "bearish",
            "rotation_signal": "defensive_shift",
            "rotation_snapshot": {
                "etf": target_etf,
                "sector": str(target_row.get("sector") or "Technology"),
                "phase": str(target_row.get("phase") or PHASE_ROTATING_OUT),
                "strength_score": rot_idx,
                "rs_5d_pct": str(tilt_val),
                "rvol_5d": target_row.get("rvol_5d"),
                "rotation_index": rot_idx,
                "defensive_tilt_5d_pct": str(tilt_val),
            },
        }
        if target_row.get("price") is not None:
            def_extra["price"] = target_row.get("price")
        res = alert_sink(
            source="sector_rotation",
            dedupe_key=f"{day}:defensive_shift",
            severity="warning",
            ticker=target_etf,
            label="Sector Rotation Warning",
            message=(
                f"Defensive shift detected: defensives beating offensive sectors by +{tilt_val}% (5D), "
                f"rotation strength {rot_idx}/100 ({target_etf} weakest offensive). Advisory only."
            ),
            extra=def_extra,
        )
        if res is not None:
            emitted += 1

    for w in status.get("held_outflow_warnings") or []:
        if int(w.get("strength_score") or 0) < held_min_str:
            continue
        etf = str(w.get("etf") or "").upper()
        sector = str(w.get("sector") or etf)
        tickers = [str(t).upper() for t in (w.get("tickers") or []) if t]
        if not etf or not tickers:
            continue
        etf_row = sectors_by_etf.get(etf) or {}
        held_extra: Dict[str, Any] = {
            "news_category": "sector",
            "direction": "bearish",
            "rotation_signal": "held_outflow",
            "rotation_snapshot": {
                "etf": etf,
                "sector": sector,
                "phase": str(w.get("phase") or PHASE_ROTATING_OUT),
                "strength_score": int(w.get("strength_score") or 0),
                "rs_5d_pct": str(w.get("rs_5d_pct") or "0"),
                "rvol_5d": w.get("rvol_5d"),
                "rotation_index": status.get("rotation_index"),
                "held_tickers": tickers[:6],
            },
        }
        if etf_row.get("price") is not None:
            held_extra["price"] = etf_row["price"]
        res = alert_sink(
            source="sector_rotation",
            dedupe_key=f"{day}:held_outflow:{etf}",
            severity="warning",
            ticker=etf,
            label=f"Sector Outflow ({sector})",
            message=(
                f"{sector} ({etf}) rotating out (strength {w.get('strength_score')}/100, "
                f"5D {w.get('rs_5d_pct')}% vs SPY); affects held {', '.join(tickers)}."
            ),
            extra=held_extra,
        )
        if res is not None:
            emitted += 1

    # Emit at most one top early-inflow notice per session when strength and volume confirm.
    strong_inflows = []
    for item in status.get("early_inflows") or []:
        rvol_raw = item.get("rvol_5d")
        if rvol_raw is None:
            continue
        try:
            rvol_d = Decimal(str(rvol_raw))
        except InvalidOperation:
            continue
        if int(item.get("strength_score") or 0) >= inflow_min_str and rvol_d >= inflow_min_rvol:
            strong_inflows.append(item)
    if strong_inflows:
        top = sorted(strong_inflows, key=lambda x: int(x.get("strength_score") or 0), reverse=True)[0]
        etf = str(top.get("etf") or "").upper()
        sector = str(top.get("sector") or etf)
        etf_row = sectors_by_etf.get(etf) or {}
        inflow_extra: Dict[str, Any] = {
            "news_category": "sector",
            "direction": "bullish",
            "rotation_signal": "early_inflow",
            "rotation_snapshot": {
                "etf": etf,
                "sector": sector,
                "phase": PHASE_ROTATING_IN,
                "strength_score": int(top.get("strength_score") or 0),
                "rs_5d_pct": str(top.get("rs_5d_pct") or "0"),
                "rvol_5d": top.get("rvol_5d"),
                "rotation_index": status.get("rotation_index"),
            },
        }
        if etf_row.get("price") is not None:
            inflow_extra["price"] = etf_row["price"]
        res = alert_sink(
            source="sector_rotation",
            dedupe_key=f"{day}:inflow:{etf}",
            severity="info",
            ticker=etf,
            label=f"Sector Inflow ({sector})",
            message=(
                f"Early inflow into {sector} ({etf}): strength {top.get('strength_score')}/100, "
                f"5D +{top.get('rs_5d_pct')}% vs SPY at {top.get('rvol_5d')}x vol."
            ),
            extra=inflow_extra,
        )
        if res is not None:
            emitted += 1

    return emitted


def refresh(
    force: bool = False,
    held_tickers: Sequence[str] = (),
    watchlist_tickers: Sequence[str] = (),
    alert_sink: Optional[Callable[..., Any]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> bool:
    """Fetch SPY + 15 sector ETFs sequentially; keeps last good snapshot on per-symbol failure."""
    global _last_error, _last_attempt_mono
    if not _refresh_lock.acquire(blocking=False):
        return bool(_latest)
    try:
        now_mono = time.monotonic()
        with _lock:
            if not force and _last_attempt_mono > 0 and (now_mono - _last_attempt_mono) < MIN_MANUAL_REFRESH_SECONDS:
                return bool(_latest)
            _last_attempt_mono = now_mono

        if YAHOO_THROTTLE.cooling_down():
            rem = int(YAHOO_THROTTLE.remaining_seconds())
            with _lock:
                _last_error = f"Yahoo rate-limit cooldown active ({rem}s remaining)"
            if log:
                log(f"[Sector Rotation] Skipped refresh: {_last_error}")
            return False

        errors: List[str] = []
        for sym in _ALL_SYMBOLS:
            if YAHOO_THROTTLE.cooling_down():
                errors.append(f"{sym}: cooldown active")
                break
            try:
                snap = fetch_symbol_snapshot(sym)
                with _lock:
                    _latest[sym] = snap
            except Exception as exc:
                errors.append(f"{sym}: {exc}")
                if is_rate_limit_error(exc):
                    YAHOO_THROTTLE.record_rate_limited(f"sector_rotation:{sym}")
                    break

        if not errors:
            YAHOO_THROTTLE.record_success()

        with _lock:
            _last_error = "; ".join(errors[:6]) if errors else None
        if errors and log:
            log(f"[Sector Rotation Warning] Partial/failed refresh: {'; '.join(errors[:4])}")

        if not YAHOO_THROTTLE.cooling_down() and (held_tickers or watchlist_tickers):
            try:
                lookup_and_cache_ticker_sectors(list(held_tickers) + list(watchlist_tickers), log=log)
            except Exception as exc:
                if log:
                    log(f"[Sector Rotation Warning] Ticker sector lookup failed: {exc}")

        if alert_sink is not None and not errors:
            try:
                emit_alerts_if_needed(
                    get_status(held_tickers=held_tickers, watchlist_tickers=watchlist_tickers),
                    alert_sink,
                )
            except Exception as exc:
                if log:
                    log(f"[Sector Rotation Warning] Alert emission failed: {exc}")

        return not errors
    finally:
        _refresh_lock.release()


def _refresh_sleep_seconds(ok: bool) -> int:
    if not ok:
        return RETRY_INTERVAL_SECONDS
    with _lock:
        has_data = bool(_latest)
    if not has_data:
        return RETRY_INTERVAL_SECONDS
    try:
        try:
            from fetch_stocks import get_market_status
        except ImportError:
            from python.fetch_stocks import get_market_status
        if get_market_status() == "OPEN":
            return REFRESH_INTERVAL_SECONDS
        return CLOSED_REFRESH_INTERVAL_SECONDS
    except Exception:
        return REFRESH_INTERVAL_SECONDS


def start_background_refresher(
    portfolio_provider: Optional[Callable[[], Tuple[Sequence[str], Sequence[str]]]] = None,
    alert_sink: Optional[Callable[..., Any]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> threading.Thread:
    """Starts the sector-rotation refresher thread once per process (idempotent)."""
    global _refresher

    def _loop() -> None:
        while True:
            held: Sequence[str] = ()
            watched: Sequence[str] = ()
            if portfolio_provider is not None:
                try:
                    held, watched = portfolio_provider()
                except Exception:
                    held, watched = (), ()
            ok = refresh(force=True, held_tickers=held, watchlist_tickers=watched, alert_sink=alert_sink, log=log)
            time.sleep(_refresh_sleep_seconds(ok))

    with _lock:
        if _refresher is None or not _refresher.is_alive():
            _refresher = threading.Thread(target=_loop, name="sector-rotation-refresher", daemon=True)
            _refresher.start()
        return _refresher


COUNCIL_NOTE = (
    "Advisory market context (dashboard 'Rotation' pill & Opportunities board): tracks 1D/5D/20D "
    "relative strength vs SPY across 11 GICS + 4 thematic ETFs. Not a rules.md mandate; does not "
    "change stops, sizing, or vetoes. UNAVAILABLE means unknown, not calm."
)


def council_summary(
    status: Optional[Dict[str, Any]] = None,
    held_tickers: Sequence[str] = (),
    watchlist_tickers: Sequence[str] = (),
) -> Dict[str, Any]:
    """Compact (< 1.4 KB) read-only summary for the Council DATA_PACKET and subagent prehydration."""
    s = status if isinstance(status, dict) else get_status(held_tickers=held_tickers, watchlist_tickers=watchlist_tickers)
    out: Dict[str, Any] = {
        "state": s.get("state", STATE_UNAVAILABLE),
        "available": bool(s.get("available")),
        "note": COUNCIL_NOTE,
    }
    if not out["available"]:
        out["reason"] = s.get("reason")
        return out
    out.update({
        "as_of_date": s.get("as_of_date"),
        "rotation_index": s.get("rotation_index"),
        "intensity_label": s.get("intensity_label"),
        "macro_tilt": s.get("macro_tilt"),
        "defensive_tilt_5d_pct": s.get("defensive_tilt_5d_pct"),
        "early_inflows": [
            {"etf": x["etf"], "sector": x["short_label"], "rs_5d": x["rs_5d_pct"], "str": x["strength_score"]}
            for x in (s.get("early_inflows") or [])[:3]
        ],
        "early_outflows": [
            {"etf": x["etf"], "sector": x["short_label"], "rs_5d": x["rs_5d_pct"], "str": x["strength_score"]}
            for x in (s.get("early_outflows") or [])[:3]
        ],
        "held_outflow_warnings": [
            {"etf": w["etf"], "sector": w["sector"], "tickers": w["tickers"][:4], "rs_5d": w["rs_5d_pct"], "str": w["strength_score"]}
            for w in (s.get("held_outflow_warnings") or [])[:3]
        ],
    })
    return out


def safe_council_summary(
    held_tickers: Sequence[str] = (),
    watchlist_tickers: Sequence[str] = (),
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """council_summary() that never raises: reports UNAVAILABLE on any internal error."""
    try:
        return council_summary(held_tickers=held_tickers, watchlist_tickers=watchlist_tickers)
    except Exception as exc:
        if log:
            log(f"[Sector Rotation Warning] Council summary failed: {exc}")
        return {"state": STATE_UNAVAILABLE, "available": False, "reason": "internal error", "note": COUNCIL_NOTE}
