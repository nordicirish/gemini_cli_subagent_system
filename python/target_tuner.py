"""After each trading day, checks every holding's peak targets and suggests better ones.

It can only suggest one number per stock: a scale on the typical climb from the open that sets the Peak
Zone. A suggestion must beat the current setting on past days it was not chosen from, and nothing changes
until the Owner approves it. It never edits code, rules, stops or holdings.
"""

import json
import os
import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
SETTINGS_PATH = os.path.join("cache", "target_settings.json")
SCALES = [0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6]
WINDOW = 60  # days behind each target, as in peak_predictor
MIN_TEST_DAYS = 40
MIN_GAIN = 0.03
CHECK_SECONDS = 900
_lock = threading.Lock()


def _read() -> Dict[str, Any]:
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _update(key: str, value: Any) -> None:
    with _lock:
        data = {**_read(), key: value}
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        tmp = f"{SETTINGS_PATH}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, SETTINGS_PATH)


def last_result() -> str:
    return _read().get("last_result") or "Runs after the next market close."


def get_scale(ticker: str) -> float:
    scale = (_read().get("scales") or {}).get(ticker)
    return scale if scale in SCALES else 1.0


def set_scale(ticker: str, scale: float) -> None:
    if scale not in SCALES:
        raise ValueError("scale is outside the allowed range")
    _update("scales", {**(_read().get("scales") or {}), ticker: scale})


def _percentile(values: List[float], pct: float) -> float:
    vals = sorted(values)
    pos = pct * (len(vals) - 1)
    lo = int(pos)
    return vals[lo] + (vals[min(lo + 1, len(vals) - 1)] - vals[lo]) * (pos - lo)


def suggest_scale(climbs: List[float], current: float) -> Optional[Dict[str, float]]:
    """`climbs` is each day's open-to-high move in %, oldest first. None when the current scale should stay."""
    days = []
    for i in range(20, len(climbs)):
        past = climbs[max(0, i - WINDOW):i]
        days.append((climbs[i], _percentile(past, 0.5), _percentile(past, 0.75)))
    if len(days) < MIN_TEST_DAYS:
        return None

    def miss(part: List[Any], scale: float) -> float:
        """Average miss of the typical (p50) and strong-day (p75) targets."""
        total = 0.0
        for actual, p50, p75 in part:
            for q, target in ((0.5, p50 * scale), (0.75, p75 * scale)):
                total += max(q * (actual - target), (q - 1) * (actual - target))
        return total / len(part)

    half = len(days) // 2
    older, newer = days[:half], days[half:]
    best = min(SCALES, key=lambda s: miss(older, s))
    gains = [1 - miss(part, best) / miss(part, current) if miss(part, current) > 0 else 0.0 for part in (older, newer)]
    if best == current or min(gains) < MIN_GAIN:
        return None
    return {"scale": best, "gain_pct": round(gains[1] * 100, 1), "days": len(newer)}


def daily_climbs(ticker: str, last_day: date) -> List[float]:
    import yfinance as yf

    bars = yf.Ticker(ticker).history(period="1y", interval="1d", auto_adjust=False)
    return [
        (float(h) / float(o) - 1.0) * 100.0
        for day, o, h in zip(bars.index, bars["Open"], bars["High"])
        if day.date() <= last_day and o > 0 and h >= o
    ]


def last_session(now: datetime) -> date:
    """The latest weekday whose session has ended (16:15 New York, so the final prices are in)."""
    now = now.astimezone(NY_TZ)
    day = now.date() if (now.hour, now.minute) >= (16, 15) else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def run(tickers: List[str], store: Any, last_day: date, climbs: Callable[[str, date], List[float]] = daily_climbs) -> List[str]:
    """Stages a suggestion for each holding that earns one; returns their tickers."""
    suggested = []
    for ticker in tickers:
        current = get_scale(ticker)
        found = suggest_scale(climbs(ticker, last_day), current)
        for old in store.list(status="pending"):
            if old.get("kind") == "target" and old.get("ticker") == ticker:
                store.discard(old["id"], status="superseded")
        if not found:
            continue
        if any(p.get("kind") == "target" and p.get("ticker") == ticker and p.get("scale") == found["scale"] for p in store.list(status="discarded")):
            continue  # the Owner already said no to this one
        change = round((found["scale"] / current - 1) * 100)
        store.stage_target(
            ticker,
            found["scale"],
            f"{'Raise' if change > 0 else 'Lower'} {ticker}'s expected climb from the open by {abs(change)}%. "
            f"On the {found['days']} most recent days, which were not used to choose it, its peak targets would have been "
            f"{found['gain_pct']}% more accurate.",
        )
        suggested.append(ticker)
    return suggested


def start(get_tickers: Callable[[], List[str]], store: Any, notify: Callable[[List[str], date], Any], log: Callable[[str], Any]) -> threading.Thread:
    """Runs once per trading day after the close, or at the next start if the app was off."""
    wait = threading.Event()

    def _loop() -> None:
        wait.wait(60)  # let the first prices load
        while True:
            day = last_session(datetime.now(NY_TZ))
            if _read().get("last_run") != day.isoformat():
                try:
                    tickers = get_tickers()
                    suggested = run(tickers, store, day)
                    _update("last_run", day.isoformat())
                    _update("last_result", f"{day}: {len(tickers)} holdings checked, {', '.join(suggested) or 'no changes'} suggested.")
                    log(f"[Target check] {last_result()}")
                    if suggested:
                        notify(suggested, day)
                except Exception as exc:
                    log(f"[System Warning] Target check failed, will retry: {type(exc).__name__}")
            wait.wait(CHECK_SECONDS)

    thread = threading.Thread(target=_loop, name="target-tuner", daemon=True)
    thread.start()
    return thread
