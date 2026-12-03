"""The Owner's buy-back checklist for one stock: facts to weigh after selling a morning peak, not a buy signal.

Uses 5-minute prices. Only today's prices count; anything missing is reported as unknown, never as passed.
"""

import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

try:
    import borrow_fees
    from broker_fees import round_trip_costs
    from peak_predictor import compute_historical_peak_profile
except ImportError:
    from python import borrow_fees
    from python.broker_fees import round_trip_costs
    from python.peak_predictor import compute_historical_peak_profile

NY_TZ = ZoneInfo("America/New_York")
CACHE_SECONDS = 60
MORNING_END = 11 * 60 + 30
# Yearly cost to borrow. In a 2018-2026 test (scripts/quantconnect_borrow_test.py) rises faded more from 5%, and
# from 20% stocks lagged by about 4% in the 5 days after a surge.
COSTLY_PCT, VERY_COSTLY_PCT = 5.0, 20.0
_cache: Dict[str, Tuple[float, Any]] = {}
_lock = threading.Lock()


def _fetch_bars(symbol: str, period: str = "5d", interval: str = "5m") -> Any:
    """Price bars in New York time, or None."""
    key = f"{symbol} {interval}"
    with _lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        import yfinance as yf
        bars = yf.Ticker(symbol).history(period=period, interval=interval, prepost=False, auto_adjust=False)
        bars = bars.dropna(subset=["High", "Close"]).tz_convert(NY_TZ)
    except Exception:
        return None  # shown as unknown; not cached, so the next open tries again
    with _lock:
        _cache[key] = (time.monotonic(), bars)
    return bars


def _today(symbol: str, now: datetime) -> Any:
    bars = _fetch_bars(symbol)
    if bars is None or bars.empty or bars.index[-1].date() != now.date():
        return None
    return bars


def _ema(bars: Any, span: int) -> float:
    return float(bars["Close"].ewm(span=span, adjust=False).mean().iloc[-1])


def _check(label: str, ok: Optional[bool] = None, detail: str = "No prices for today yet") -> Dict[str, Any]:
    return {"label": label, "ok": ok, "detail": detail}


def recent_surge(daily: Any) -> bool:
    """A rise of at least the stock's normal daily range on double its usual volume, today or in the 4 sessions before."""
    close, prev = daily["Close"], daily["Close"].shift()
    spans = [daily["High"] - daily["Low"], (daily["High"] - prev).abs(), (daily["Low"] - prev).abs()]
    true_range = spans[0].combine(spans[1], max).combine(spans[2], max)
    normal = (true_range.rolling(14).mean() / close).shift()
    usual_volume = daily["Volume"].rolling(20).mean().shift()
    return bool(((close / prev - 1 >= normal) & (daily["Volume"] >= 2 * usual_volume)).tail(5).any())


def borrow_note(fee: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if fee is None:
        return {"warn": False, "text": "Unknown: no recent figure for this stock."}
    text = f"{fee['fee_pct']:.1f}% a year ({fee['day']})."
    if fee["fee_pct"] >= VERY_COSTLY_PCT:
        return {"warn": True, "text": f"{text} Very high. Rises in stocks like this have usually faded, most of all after a surge. Favours selling at your target over holding on."}
    if fee["fee_pct"] >= COSTLY_PCT:
        return {"warn": True, "text": f"{text} High. Rises in stocks like this have tended to fade. Favours selling at your target over holding on."}
    return {"warn": False, "text": f"{text} Normal."}


def buyback_checklist(ticker: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    sym = str(ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", sym):
        raise ValueError("invalid ticker")
    now = (now or datetime.now(NY_TZ)).astimezone(NY_TZ)
    used = []

    drop_label, ema_label = "Drop since morning high", f"{sym} trend"
    drop, trend = _check(drop_label), _check(ema_label)
    bars = _today(sym, now)
    if bars is not None:
        used.append(bars.index[-1])
        price = float(bars["Close"].iloc[-1])
        day = bars[bars.index.date == now.date()]
        morning = day[day.index.hour * 60 + day.index.minute < MORNING_END]
        if not morning.empty:
            high = float(morning["High"].max())
            fall = (1 - price / high) * 100
            usual = compute_historical_peak_profile(sym).get("morning_drop_p25_pct")
            where = f"{fall:.1f}% below" if fall >= 0 else f"{-fall:.1f}% above"
            detail = f"{where} the ${high:.2f} high"
            if usual is None:
                drop = _check(drop_label, None, f"{detail}; usual drop unknown")
            else:
                # A dip smaller than the cost of selling and buying back never counts.
                needed = max(usual, round_trip_costs()["us_round_trip_pct"])
                drop = _check(drop_label, fall >= needed, f"{detail}; looking for {needed:.1f}% or more")
        fast, slow = _ema(bars, 9), _ema(bars, 20)
        up = price > fast > slow
        trend = _check(ema_label, up, f"${price:.2f}, 9 EMA ${fast:.2f}, 20 EMA ${slow:.2f}")

    checks = [drop, trend]
    for symbol, label, want_above in (("^VIX", "VIX falling", False), ("SPY", "SPY rising", True), ("QQQ", "QQQ rising", True)):
        market = _today(symbol, now)
        if market is None:
            checks.append(_check(label))
            continue
        used.append(market.index[-1])
        last, ema = float(market["Close"].iloc[-1]), _ema(market, 20)
        ok = last > ema if want_above else last < ema
        side = "above" if last > ema else "below" if last < ema else "at"
        checks.append(_check(label, ok, f"{last:.2f}, {side} its 20 EMA of {ema:.2f}"))

    fee = borrow_fees.latest(sym, now.date())
    if fee and fee["fee_pct"] >= VERY_COSTLY_PCT:
        label = "No surge in the last 5 days"
        daily = _fetch_bars(sym, "3mo", "1d")
        if daily is None or len(daily) < 26:
            checks.append(_check(label, None, "Not enough daily prices"))
        else:
            surged = recent_surge(daily)
            checks.append(_check(label, not surged, "Stocks this costly to short usually fell back after one" if surged else "None found"))

    return {"borrow": borrow_note(fee), "ticker": sym, "as_of_et": min(used).strftime("%H:%M") if used else None, "checks": checks}
