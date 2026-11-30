"""
Time-of-day context for fired alerts: scheduled US data releases and the European cash close.

Context only: these tags never block, delay or change an alert. They tell the Owner that a level was
hit during a window known for whipsaw, so the move deserves a second look before acting.
"""

from __future__ import annotations

from datetime import datetime, time as dtime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

try:
    from macro_calendar import DEFAULT_MACRO_CALENDAR_PATH, _load_calendar_events, _parse_event_dt
except ImportError:
    from python.macro_calendar import DEFAULT_MACRO_CALENDAR_PATH, _load_calendar_events, _parse_event_dt

NY_TZ = ZoneInfo("America/New_York")
LONDON_TZ = ZoneInfo("Europe/London")

# Calendar releases: tag from 5 minutes before to 15 minutes after (FOMC: through the 14:30 press conference).
RELEASE_BEFORE_MIN = 5
RELEASE_AFTER_MIN = 15
FOMC_AFTER_MIN = 45
# Generic 10:00 ET slot: ISM, JOLTS, consumer confidence/sentiment, home sales are scheduled here.
TEN_AM_START = dtime(9, 55)
TEN_AM_END = dtime(10, 10)
# London and Xetra cash markets close at 16:30 London time: 11:30 ET most of the year, 12:30 ET for the
# few weeks when US and UK clocks change on different dates. Derived from the London clock, never hardcoded.
EUROPE_CLOSE_LONDON = dtime(16, 30)
EUROPE_CLOSE_WINDOW_MIN = 10


def european_close_et(day: datetime) -> datetime:
    """The 16:30 London cash close on `day`'s calendar date, expressed in New York time."""
    ny_day = day.astimezone(NY_TZ) if day.tzinfo else day.replace(tzinfo=NY_TZ)
    london_close = datetime.combine(ny_day.date(), EUROPE_CLOSE_LONDON, tzinfo=LONDON_TZ)
    return london_close.astimezone(NY_TZ)


def timing_context(now: datetime, calendar_path: Optional[str] = DEFAULT_MACRO_CALENDAR_PATH) -> List[Dict[str, Any]]:
    """Context tags for an alert firing at `now` (aware datetime). Empty on weekends or outside windows."""
    ny = now.astimezone(NY_TZ) if now.tzinfo else now.replace(tzinfo=NY_TZ)
    if ny.weekday() >= 5:
        return []
    tags: List[Dict[str, Any]] = []

    covers_ten_am = False
    try:
        events = _load_calendar_events(calendar_path) if calendar_path else []
    except Exception:
        events = []
    # Releases sharing a timestamp (e.g. ISM Manufacturing + JOLTS at 10:00) become one tag.
    active: Dict[datetime, List[str]] = {}
    for ev in events:
        ev_dt = _parse_event_dt(ev)
        if ev_dt is None:
            continue
        after = FOMC_AFTER_MIN if "FOMC" in str(ev.get("name") or "").upper() else RELEASE_AFTER_MIN
        if ev_dt - timedelta(minutes=RELEASE_BEFORE_MIN) <= ny <= ev_dt + timedelta(minutes=after):
            names = active.setdefault(ev_dt, [])
            if ev["name"] not in names:
                names.append(ev["name"])
    for ev_dt in sorted(active):
        if ev_dt.time() == dtime(10, 0):
            covers_ten_am = True
        names = active[ev_dt]
        label = f"{names[0]} release" if len(names) == 1 else f"{' + '.join(names)} releases"
        tags.append({
            "kind": "data_release",
            "text": f"fired around the {label} ({ev_dt.strftime('%H:%M')} ET): expect whipsaw",
        })

    if not covers_ten_am and TEN_AM_START <= ny.time() < TEN_AM_END:
        tags.append({
            "kind": "data_release",
            "text": "fired in the 10:00 ET data-release slot (ISM, JOLTS, sentiment often land here): moves can reverse",
        })

    eu_close = european_close_et(ny)
    if abs((ny - eu_close).total_seconds()) <= EUROPE_CLOSE_WINDOW_MIN * 60:
        tags.append({
            "kind": "european_close",
            "text": f"fired near the European close ({eu_close.strftime('%H:%M')} ET): order flow can shift",
        })
    return tags
