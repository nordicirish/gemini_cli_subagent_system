"""Empirical 60-Day Intraday Peak Window & Exhaustion Predictor.

Analyzes 60 trading days of 5-minute Regular Trading Hours (09:30-16:00 ET) bars
to quantify when a high-beta ticker statistically prints its daily high, its empirical
upside excursion percentiles from open (p50/p75/p90) and post-peak fade, and combines
those with live VWAP, RSI, rVol deceleration, Fib/ATR confluence, and dealer posture
into a deterministic 0-100 Exhaustion Score and front-run sell limit zone.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
import json
import math
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

try:
    from target_tuner import get_scale
except ImportError:
    from python.target_tuner import get_scale

try:
    import thresholds
except ImportError:
    from python import thresholds

NY_TZ = ZoneInfo("America/New_York")
DEFAULT_PEAK_CACHE_PATH = os.path.join("cache", "peak_profiles_cache.json")
PEAK_PROFILE_TTL_SEC = 21600  # 6 hours
REACHABLE_ATR = 0.7
PEAK_SELL_MIN_HEADROOM = 0.001  # 0.1% above spot minimum for actionable front-run sell limit

_CACHE_LOCK = threading.RLock()


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (max(0.0, min(100.0, float(pct))) / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac)


def _minutes_to_et_str(minutes_from_open: float) -> str:
    total = int(round(9 * 60 + 30 + max(0.0, min(390.0, float(minutes_from_open)))))
    hh, mm = divmod(total, 60)
    return f"{hh:02d}:{mm:02d}"


def _read_cache(cache_path: Optional[str]) -> Dict[str, Any]:
    if not cache_path or not os.path.exists(cache_path):
        return {"tickers": {}}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("tickers"), dict):
            return data
    except Exception:
        pass
    return {"tickers": {}}


def _write_cache(cache_path: Optional[str], payload: Dict[str, Any]) -> None:
    if not cache_path:
        return
    parent = os.path.dirname(os.path.abspath(cache_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{cache_path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, cache_path)


# Half-hour rhythm: 13 RTH slots (09:30-10:00 ... 15:30-16:00). A slot is "consistent" only when its
# mean return clears a Bonferroni-corrected |t| bar across all 13 slots (two-sided 5% / 13 ~= 2.9), so
# roughly one in twenty stocks shows a spurious slot by chance rather than most of them.
RHYTHM_SLOT_MINUTES = 30
RHYTHM_NUM_SLOTS = 13
RHYTHM_MIN_SESSIONS = 30
RHYTHM_T_THRESHOLD = 2.9


def _slot_label(slot: int) -> str:
    start = _minutes_to_et_str(slot * RHYTHM_SLOT_MINUTES)
    end = _minutes_to_et_str((slot + 1) * RHYTHM_SLOT_MINUTES)
    return f"{start}-{end}"


def compute_intraday_rhythm(slot_returns: Dict[int, List[float]]) -> Dict[str, Any]:
    """Per half-hour slot mean return (%), share of down days and t-stat; flags only consistent slots."""
    slots: List[Dict[str, Any]] = []
    sessions = max((len(v) for v in slot_returns.values()), default=0)
    for slot in range(RHYTHM_NUM_SLOTS):
        vals = slot_returns.get(slot) or []
        n = len(vals)
        if n < 2:
            continue
        mean = sum(vals) / n
        var = sum((v - mean) ** 2 for v in vals) / (n - 1)
        sd = math.sqrt(var)
        if sd > 0:
            t_stat = max(-99.0, min(99.0, mean / (sd / math.sqrt(n))))
        else:  # identical every day: perfectly consistent unless flat
            t_stat = 0.0 if mean == 0 else math.copysign(99.0, mean)
        slots.append({
            "slot": _slot_label(slot),
            "sessions": n,
            "avg_return_pct": round(mean, 3),
            "pct_down_days": round(sum(1 for v in vals if v < 0) / n * 100.0, 1),
            "t_stat": round(t_stat, 2),
            "consistent": bool(n >= RHYTHM_MIN_SESSIONS and abs(t_stat) >= RHYTHM_T_THRESHOLD),
        })
    return {
        "sessions": sessions,
        "min_sessions": RHYTHM_MIN_SESSIONS,
        "t_threshold": RHYTHM_T_THRESHOLD,
        "enough_history": sessions >= RHYTHM_MIN_SESSIONS,
        "slots": slots,
        "consistent_slots": [s for s in slots if s["consistent"]],
    }


def compute_historical_peak_profile(
    ticker: str,
    bars_df: Any = None,
    cache_path: Optional[str] = DEFAULT_PEAK_CACHE_PATH,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Computes 60d 5m RTH empirical peak timing, upside percentiles, and fade stats."""
    sym = str(ticker or "").strip().upper()
    if not re.match(r"^[A-Z0-9.\-\^]{1,12}$", sym):
        return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": "Invalid ticker"}

    ts = time.time() if now_ts is None else float(now_ts)
    if bars_df is None and cache_path:
        with _CACHE_LOCK:
            cdata = _read_cache(cache_path)
            hit = cdata["tickers"].get(sym)
            if (
                isinstance(hit, dict)
                and (ts - float(hit.get("cached_at", 0.0))) < PEAK_PROFILE_TTL_SEC
                and "morning_drop_p50_pct" in (hit.get("profile") or {})
            ):
                out = dict(hit["profile"])
                out["cached"] = True
                return out

    used_yfinance = False
    df = bars_df
    if df is None:
        try:
            import yfinance as yf
            df = yf.Ticker(sym).history(period="60d", interval="5m", prepost=False, auto_adjust=False)
            used_yfinance = True
        except Exception as exc:
            return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": str(exc)}

    if df is None or getattr(df, "empty", True):
        return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": "No 5m history returned"}

    try:
        idx = df.index
        ny_idx = idx.tz_convert(NY_TZ) if getattr(idx, "tz", None) is not None else idx.tz_localize(NY_TZ)
        work = df.copy()
        work.index = ny_idx
    except Exception as exc:
        return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": f"Index error: {exc}"}

    # Filter strictly to Regular Trading Hours [09:30, 16:00)
    hhmm = work.index.hour * 100 + work.index.minute
    rth = work[(hhmm >= 930) & (hhmm < 1600)].sort_index()
    if rth.empty:
        return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": "No RTH bars found"}

    peak_minutes: List[float] = []
    upsides_pct: List[float] = []
    fades_pct: List[float] = []
    morning_fades_pct: List[float] = []
    morning_drops_pct: List[float] = []  # from the high before 11:30 to the lowest price later that day
    gap_up_upsides: List[float] = []
    gap_up_minutes: List[float] = []
    slot_returns: Dict[int, List[float]] = {}
    prev_close: Optional[float] = None

    for _day, day_df in rth.groupby(rth.index.date):
        if len(day_df) < 10:
            continue
        open_px = _safe_float(day_df.iloc[0].get("Open")) or _safe_float(day_df.iloc[0].get("Close"))
        if open_px is not None and open_px > 0:
            ref_px = open_px
            day_slots = ((day_df.index.hour * 60 + day_df.index.minute) - (9 * 60 + 30)) // RHYTHM_SLOT_MINUTES
            for slot in range(RHYTHM_NUM_SLOTS):
                slot_df = day_df[day_slots == slot]
                if slot_df.empty:
                    continue
                slot_close = _safe_float(slot_df.iloc[-1].get("Close"))
                if slot_close is None or slot_close <= 0:
                    continue
                slot_returns.setdefault(slot, []).append((slot_close / ref_px - 1.0) * 100.0)
                ref_px = slot_close
        close_px = _safe_float(day_df.iloc[-1].get("Close"))
        high_series = day_df.get("High")
        if high_series is None or open_px is None or open_px <= 0 or close_px is None or close_px <= 0:
            prev_close = close_px if (close_px and close_px > 0) else prev_close
            continue

        high_val = _safe_float(high_series.max())
        if high_val is None or high_val <= 0:
            prev_close = close_px
            continue

        peak_ts = high_series.idxmax()
        mins_from_open = float((peak_ts.hour * 60 + peak_ts.minute) - (9 * 60 + 30))
        mins_from_open = max(0.0, min(390.0, mins_from_open))

        up_pct = ((high_val - open_px) / open_px) * 100.0
        fade_pct = ((close_px - high_val) / high_val) * 100.0

        morning = day_df[day_df.index.hour * 60 + day_df.index.minute < 11 * 60 + 30]
        if not morning.empty:
            later = day_df[day_df.index > morning["High"].idxmax()]
            if not later.empty:
                morning_drops_pct.append(max(0.0, (1.0 - float(later["Low"].min()) / float(morning["High"].max())) * 100.0))

        peak_minutes.append(mins_from_open)
        upsides_pct.append(up_pct)
        fades_pct.append(fade_pct)
        if mins_from_open <= 60.0:
            morning_fades_pct.append(fade_pct)
        if prev_close is not None and prev_close > 0 and open_px > prev_close * 1.005:
            gap_up_upsides.append(up_pct)
            gap_up_minutes.append(mins_from_open)
        prev_close = close_px

    n = len(peak_minutes)
    if n == 0:
        return {"status": "unavailable", "ticker": sym, "sessions_analyzed": 0, "error": "Insufficient RTH sessions"}

    mins_sorted = sorted(peak_minutes)
    up_sorted = sorted(upsides_pct)
    gap_up_sorted = sorted(gap_up_upsides)

    p25_min = _percentile(mins_sorted, 25)
    p50_min = _percentile(mins_sorted, 50)
    p75_min = _percentile(mins_sorted, 75)

    pct_before_1030 = round((sum(1 for m in peak_minutes if m <= 60.0) / n) * 100.0, 1)
    pct_before_1100 = round((sum(1 for m in peak_minutes if m <= 90.0) / n) * 100.0, 1)

    gap_n = len(gap_up_minutes)
    profile = {
        "status": "ok",
        "ticker": sym,
        "sessions_analyzed": n,
        "gap_up_sessions": gap_n,
        "p25_minute_from_open": round(p25_min, 1),
        "p50_minute_from_open": round(p50_min, 1),
        "p75_minute_from_open": round(p75_min, 1),
        "peak_window_start_et": _minutes_to_et_str(p25_min),
        "median_peak_time_et": _minutes_to_et_str(p50_min),
        "peak_window_end_et": _minutes_to_et_str(p75_min),
        "pct_peaking_before_1030": pct_before_1030,
        "pct_peaking_before_1100": pct_before_1100,
        "upside_from_open_p50_pct": round(_percentile(up_sorted, 50), 2),
        "upside_from_open_p75_pct": round(_percentile(up_sorted, 75), 2),
        "upside_from_open_p90_pct": round(_percentile(up_sorted, 90), 2),
        "gap_up_upside_p50_pct": round(_percentile(gap_up_sorted, 50), 2) if gap_n > 0 else None,
        "gap_up_pct_before_1030": round((sum(1 for m in gap_up_minutes if m <= 60.0) / gap_n) * 100.0, 1) if gap_n > 0 else None,
        "avg_fade_from_peak_pct": round(sum(fades_pct) / n, 2),
        "avg_morning_fade_pct": round(sum(morning_fades_pct) / len(morning_fades_pct), 2) if morning_fades_pct else None,
        "morning_drop_p50_pct": round(_percentile(sorted(morning_drops_pct), 50), 1) if morning_drops_pct else None,
        "morning_drop_p25_pct": round(_percentile(sorted(morning_drops_pct), 25), 1) if morning_drops_pct else None,
        "intraday_rhythm": compute_intraday_rhythm(slot_returns),
        "cached": False,
    }

    if used_yfinance and cache_path:
        with _CACHE_LOCK:
            cdata = _read_cache(cache_path)
            cdata["tickers"][sym] = {"cached_at": ts, "profile": profile}
            _write_cache(cache_path, cdata)

    return profile


def _thaw_value(obj: Any) -> Any:
    """Recursively converts read-only Mapping/Sequence snapshots to plain dict/list."""
    if isinstance(obj, dict):
        return {k: _thaw_value(v) for k, v in obj.items()}
    if isinstance(obj, Mapping):
        return {k: _thaw_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)) or (isinstance(obj, Sequence) and not isinstance(obj, (str, bytes, bytearray))):
        return [_thaw_value(v) for v in obj]
    return obj


def _is_regular_trading_day(ny_dt: datetime) -> bool:
    """True on Mon-Fri non-holiday US equity sessions."""
    if ny_dt.weekday() >= 5:
        return False
    try:
        try:
            from fetch_stocks import is_market_holiday
        except ImportError:
            from python.fetch_stocks import is_market_holiday
        return not bool(is_market_holiday(ny_dt.date()))
    except Exception:
        return True


def predict_daily_peak(
    ticker: str,
    live_row: Optional[Dict[str, Any]] = None,
    tracker: Optional[Dict[str, Any]] = None,
    bars_df: Any = None,
    ny_dt: Optional[datetime] = None,
    cache_path: Optional[str] = DEFAULT_PEAK_CACHE_PATH,
    calibration_path: Optional[str] = None,
    market_status: Optional[str] = None,
) -> Dict[str, Any]:
    """Combines 60d empirical RTH profile + live telemetry (and optional Colab priors) into peak price & exhaustion score."""
    sym = str(ticker or "").strip().upper()
    now_ny = ny_dt or datetime.now(NY_TZ)
    if now_ny.tzinfo is None:
        now_ny = now_ny.replace(tzinfo=NY_TZ)
    else:
        now_ny = now_ny.astimezone(NY_TZ)

    cur_min = float((now_ny.hour * 60 + now_ny.minute) - (9 * 60 + 30))
    if market_status is not None and str(market_status).strip():
        eff_market_status = str(market_status).strip().upper()
        is_session_open = eff_market_status == "OPEN"
    else:
        is_session_open = _is_regular_trading_day(now_ny) and (0.0 <= cur_min <= 390.0)
        eff_market_status = "OPEN" if is_session_open else "CLOSED"

    thawed_row = _thaw_value(live_row)
    thawed_trk = _thaw_value(tracker)
    row = thawed_row if isinstance(thawed_row, dict) else {}
    trk = thawed_trk if isinstance(thawed_trk, dict) else {}
    profile = compute_historical_peak_profile(sym, bars_df=bars_df, cache_path=cache_path, now_ts=now_ny.timestamp())

    colab_prior = None
    try:
        try:
            from colab_calibration import DEFAULT_CALIBRATION_PATH, get_ticker_peak_prior
        except ImportError:
            from python.colab_calibration import DEFAULT_CALIBRATION_PATH, get_ticker_peak_prior
        eff_cal_path = DEFAULT_CALIBRATION_PATH if calibration_path is None else calibration_path
        colab_prior = get_ticker_peak_prior(sym, calibration_path=eff_cal_path)
    except Exception:
        colab_prior = None

    if profile.get("status") != "ok" and isinstance(colab_prior, dict) and colab_prior:
        profile = {
            "status": "ok",
            "ticker": sym,
            "source": "colab_calibration",
            **colab_prior,
            "cached": False,
        }

    price = _safe_float(row.get("price"))
    open_px = _safe_float(row.get("open"))
    prev_close = _safe_float(row.get("regular_close"))
    gap_pct = _safe_float(row.get("gap_percent")) or 0.0
    vwap = _safe_float(row.get("vwap"))
    dist_vwap = _safe_float(row.get("distance_from_vwap"))
    if dist_vwap is None and price and vwap and vwap > 0:
        dist_vwap = ((price - vwap) / vwap) * 100.0
    rsi = _safe_float(row.get("rsi")) or 50.0
    rvol = _safe_float(row.get("rvol"))
    atr = _safe_float(row.get("atr"))
    atr_pct = (atr / price * 100.0) if (atr and atr > 0 and price and price > 0) else 0.0
    posture = str(row.get("dealer_posture") or "NEUTRAL").strip().upper()
    fib = row.get("fib_forecast") if isinstance(row.get("fib_forecast"), dict) else {}

    anchor = None
    if open_px and open_px > 0:
        anchor = open_px
    elif prev_close and prev_close > 0:
        anchor = prev_close * (1.0 + gap_pct / 100.0) if gap_pct != 0.0 else prev_close
    elif price and price > 0:
        anchor = price

    p50_peak = None
    p75_peak = None
    peak_low = None
    peak_high = None
    front_run_sell = None
    front_run_target = None
    peak_zone_exceeded = False

    if profile.get("status") == "ok" and anchor and anchor > 0:
        use_gap = gap_pct > 0.5 and (profile.get("gap_up_sessions") or 0) >= 8 and profile.get("gap_up_upside_p50_pct") is not None
        scale = get_scale(sym)  # Owner-approved adjustment from the daily target check
        base_up = float(profile["gap_up_upside_p50_pct"] if use_gap else profile["upside_from_open_p50_pct"]) * scale
        stretch_up = max(base_up, float(profile["upside_from_open_p75_pct"]) * scale)
        p50_peak = round(anchor * (1.0 + base_up / 100.0), 2)
        p75_peak = round(anchor * (1.0 + stretch_up / 100.0), 2)

        # The zone is the stock's own typical (p50) to strong (p75) day, stepping up to p90 once today's
        # high has passed the typical level.
        peak_low, peak_high = p50_peak, p75_peak
        p90_up = _safe_float(profile.get("upside_from_open_p90_pct"))
        hod_now = _safe_float(fib.get("pB"))
        if p90_up is not None and hod_now and hod_now > p50_peak:
            peak_low, peak_high = p75_peak, max(p75_peak, round(anchor * (1.0 + p90_up * scale / 100.0), 2))

        # Never above what is still reachable in the time left (about 1 day in 10 climbs further).
        mins_left = 390.0 - cur_min
        if is_session_open and price and atr and 0.0 <= mins_left <= 390.0:
            reach = max(price + REACHABLE_ATR * atr * math.sqrt(mins_left / 390.0), hod_now or 0.0)
            peak_low, peak_high = round(min(peak_low, reach), 2), round(min(peak_high, reach), 2)

        if price is not None and price > 0:
            min_above_spot = max(
                math.ceil(price * (1.0 + PEAK_SELL_MIN_HEADROOM) * 100.0 - 1e-9) / 100.0,
                round(price + 0.01, 2),
            )
            for cand in (peak_low, peak_high):
                if cand is not None and cand >= min_above_spot:
                    front_run_target = cand
                    front_run_sell = min(cand, max(round(cand * 0.9975, 2), min_above_spot))
                    break
            if front_run_sell is None:
                peak_zone_exceeded = True
        else:
            front_run_target = peak_low
            front_run_sell = round(peak_low * 0.9975, 2)

    # Exhaustion Score (0-100)
    score = 0
    signals: List[str] = []

    if is_session_open and profile.get("status") == "ok" and 0.0 <= cur_min <= 390.0:
        win_start = float(profile.get("p25_minute_from_open", 15.0))
        win_end = float(profile.get("p75_minute_from_open", 90.0))
        in_morning_spike = (5.0 <= cur_min <= 75.0 and float(profile.get("pct_peaking_before_1030", 0.0)) >= 35.0)
        in_emp_window = (win_start <= cur_min <= win_end)
        if in_morning_spike or in_emp_window:
            score += 20
            signals.append(f"TIME_WINDOW ({now_ny.strftime('%H:%M')} ET inside peak corridor)")

    if price and p50_peak and p50_peak > 0:
        if peak_high and price > peak_high:
            score += 25
            signals.append(f"ABOVE_PEAK_ZONE (spot > ${peak_high:.2f})")
        elif p75_peak and price >= p75_peak:
            score += 25
            signals.append(f"RANGE_REACHED (spot >= p75 ${p75_peak:.2f})")
        elif price >= p50_peak:
            score += 15
            signals.append(f"ABOVE_P50 (${p50_peak:.2f})")

    if dist_vwap is not None:
        # A volatile stock has to be further from VWAP before it counts as stretched.
        if dist_vwap >= max(3.0, 0.6 * atr_pct):
            score += 15
            signals.append(f"VWAP_EXTENDED (+{dist_vwap:.2f}%)")
        elif dist_vwap >= max(2.0, 0.4 * atr_pct):
            score += 10
            signals.append(f"ABOVE_VWAP (+{dist_vwap:.2f}%)")

    if rsi >= 72.0:
        score += 15
        signals.append(f"RSI_OVERBOUGHT ({rsi:.1f})")
    elif rsi >= 68.0:
        score += 10
        signals.append(f"RSI_STRETCHED ({rsi:.1f})")

    hod = _safe_float(fib.get("pB"))
    if price and hod and hod > 0 and price >= hod * (1 - thresholds.ENH_258_RETEST_WITHIN_PCT / 100):  # ENH_258
        if (rvol is not None and rvol > 0 and rvol < thresholds.ENH_258_RVOL) or trk.get("rvol_contracting_2x"):
            score += 15
            signals.append("HOD_RVOL_DECEL (fade risk near HOD)")

    t1 = _safe_float(fib.get("t1_100"))
    t2 = _safe_float(fib.get("t2_1618"))
    fib_cap = _safe_float(fib.get("daily_peak_target"))
    near_pct = min(0.012, 0.001 * atr_pct) if atr_pct else 0.012
    near_res = any(
        lvl and lvl > 0 and price and abs(price - lvl) / lvl <= near_pct
        for lvl in (fib_cap, t1, t2)
    )
    if near_res or (posture == "LONG_GAMMA" and dist_vwap is not None and dist_vwap > 1.0):
        score += 10
        signals.append("RESISTANCE_GEX_CONFLUENCE")

    score = max(0, min(100, score))
    if score >= 70:
        ex_state = "SELL_ZONE"
    elif score >= 45:
        ex_state = "APPROACHING_PEAK"
    else:
        ex_state = "BUILDING"

    result = {
        "status": profile.get("status", "unavailable"),
        "ticker": sym,
        "as_of_ny": now_ny.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "market_status": eff_market_status,
        "session_active": is_session_open,
        "anchor_open_usd": round(anchor, 2) if anchor else None,
        "current_price_usd": round(price, 2) if price else None,
        "p50_peak_usd": p50_peak,
        "p75_peak_usd": p75_peak,
        "predicted_peak_low_usd": peak_low,
        "predicted_peak_high_usd": peak_high,
        "front_run_sell_limit_usd": front_run_sell,
        "front_run_target_usd": front_run_target,
        "peak_zone_exceeded": peak_zone_exceeded,
        "exhaustion_score": score,
        "exhaustion_state": ex_state,
        "signals": signals,
        "profile": profile,
    }
    if colab_prior is not None:
        result["colab_prior"] = colab_prior
    return result
