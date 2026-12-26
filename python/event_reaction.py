"""How each stock moved when past US macro releases came out (FOMC, CPI, jobs report, Core PCE).

Read-only statistics over cached daily closes. Nothing here sizes orders, sets stops or fires alerts, and
the ENH_47 / ENH_259 shield does not read it.

Release dates are the days the figures were really published, not the first schedule: the autumn 2025 and
early 2026 government shutdowns moved several, and the October 2025 CPI and jobs report were never issued
on their own. Checked 2026-12-26 against federalreserve.gov (FOMC), bea.gov release pages (PCE), and the
OMB release schedules plus BLS archive and revised-date pages (CPI, jobs report). Later releases come from
macro_calendar once they have happened, so this list needs no upkeep.
"""

from __future__ import annotations

from bisect import bisect_left
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import numpy as np

try:
    from macro_calendar import DEFAULT_MACRO_CALENDAR_PATH, NY_TZ, _load_calendar_events
    from portfolio_risk import MARKET_TICKER, daily_closes
except ImportError:
    from python.macro_calendar import DEFAULT_MACRO_CALENDAR_PATH, NY_TZ, _load_calendar_events
    from python.portfolio_risk import MARKET_TICKER, daily_closes

PAST_RELEASES: Dict[str, Tuple[str, ...]] = {
    "FOMC Rate Decision": (
        "2024-12-18", "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29",
        "2025-12-10", "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28",
    ),
    "US CPI": (
        "2024-12-11", "2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10", "2025-05-13", "2025-06-11", "2025-07-15",
        "2025-08-12", "2025-09-11", "2025-10-24", "2025-12-18", "2026-01-13", "2026-02-13", "2026-03-11", "2026-04-10",
        "2026-05-12", "2026-06-10", "2026-07-14", "2026-08-12", "2026-09-11", "2026-10-14", "2026-11-10",
    ),
    "Non-Farm Payrolls": (
        "2024-12-06", "2025-01-10", "2025-02-07", "2025-03-07", "2025-04-04", "2025-05-02", "2025-06-06", "2025-07-03",
        "2025-08-01", "2025-09-05", "2025-11-20", "2025-12-16", "2026-01-09", "2026-02-11", "2026-03-06", "2026-04-03",
        "2026-05-08", "2026-06-05", "2026-07-02", "2026-08-07", "2026-09-04", "2026-10-02", "2026-11-06",
    ),
    "Core PCE": (
        "2024-12-20", "2025-01-31", "2025-02-28", "2025-03-28", "2025-04-30", "2025-05-30", "2025-06-27", "2025-07-31",
        "2025-08-29", "2025-09-26", "2025-12-05", "2026-01-22", "2026-02-20", "2026-03-13", "2026-04-09", "2026-04-30",
        "2026-05-28", "2026-06-25", "2026-07-30", "2026-08-26", "2026-09-30", "2026-10-29",
    ),
}
HISTORY_SESSIONS = 520
MIN_RELEASES = 6
AFTER_SESSIONS = 5
# A release on a market holiday (the 2026-04-03 jobs report was on Good Friday) moves the next session.
MAX_SESSION_GAP_DAYS = 4
CONTEXT_NOTE = (
    "Background only: small samples from daily closes, not a forecast. typical_move_pct is the median size of the "
    "release-day move in either direction; normal_move_pct is the same for other days. "
    "No rule, stop, veto or position size uses these."
)


def _release_dates(today: date, calendar_path: Optional[str]) -> Dict[str, List[date]]:
    """Every known release before today, so a half-finished session is never counted."""
    dates = {name: {date.fromisoformat(d) for d in days} for name, days in PAST_RELEASES.items()}
    for event in _load_calendar_events(calendar_path):
        if event["name"] in dates:
            dates[event["name"]].add(date.fromisoformat(event["date"]))
    return {name: sorted(d for d in days if d < today) for name, days in dates.items()}


def _median_pct(values: np.ndarray) -> Optional[float]:
    return round(float(np.median(values)) * 100, 1) if len(values) else None


def _session_positions(sessions: List[date], releases: Iterable[date]) -> List[int]:
    """Index of the first session on or after each release; skips releases outside the history."""
    found = []
    for day in releases:
        pos = bisect_left(sessions, day)
        if 1 <= pos < len(sessions) and (sessions[pos] - day).days <= MAX_SESSION_GAP_DAYS:
            found.append(pos)
    return found


def _reaction_row(ticker: str, prices: np.ndarray, positions: List[int], normal_move_pct: Optional[float]) -> Dict[str, Any]:
    row: Dict[str, Any] = {"ticker": ticker, "releases": len(positions)}
    if len(positions) < MIN_RELEASES or normal_move_pct is None:
        return {**row, "up": None, "typical_move_pct": None, "normal_move_pct": None, "next_5d_pct": None}
    at = np.asarray(positions)
    moves = prices[at] / prices[at - 1] - 1
    done = at[at + AFTER_SESSIONS < len(prices)]
    return {
        **row,
        "up": int((moves > 0).sum()),
        "typical_move_pct": _median_pct(np.abs(moves)),
        "normal_move_pct": normal_move_pct,
        "next_5d_pct": _median_pct(prices[done + AFTER_SESSIONS] / prices[done] - 1) if len(done) >= MIN_RELEASES else None,
    }


def compute_event_reactions(
    tickers: Iterable[str],
    history_map: Mapping[str, Any],
    next_event: Optional[str] = None,
    now_ny: Optional[datetime] = None,
    calendar_path: Optional[str] = DEFAULT_MACRO_CALENDAR_PATH,
) -> Dict[str, Any]:
    """Release-day moves per event for the S&P 500 (SPY) and each ticker.

    ``next_event`` is the upcoming release's calendar name; it is passed through only when it is one of the
    events measured here.
    """
    today = (now_ny or datetime.now(NY_TZ)).astimezone(NY_TZ).date()
    releases = _release_dates(today, calendar_path)
    every_release = sorted({d for days in releases.values() for d in days})
    names = [MARKET_TICKER] + sorted({str(t or "").strip().upper() for t in tickers} - {"", MARKET_TICKER})

    events: Dict[str, List[Dict[str, Any]]] = {name: [] for name in releases}
    as_of: Optional[date] = None
    for ticker in names:
        closes = daily_closes(history_map.get(ticker), HISTORY_SESSIONS)
        if closes is None:
            continue
        sessions = list(closes.index)
        sessions = sessions[:bisect_left(sessions, today)]
        if len(sessions) < 2:
            continue
        prices = closes.to_numpy(dtype=float)[:len(sessions)]
        as_of = max(as_of, sessions[-1]) if as_of else sessions[-1]
        other_day = np.ones(len(sessions), dtype=bool)
        other_day[[0] + _session_positions(sessions, every_release)] = False
        changes = np.zeros(len(sessions))
        changes[1:] = prices[1:] / prices[:-1] - 1
        normal = _median_pct(np.abs(changes[other_day]))
        for name, days in releases.items():
            events[name].append(_reaction_row(ticker, prices, _session_positions(sessions, days), normal))
    if as_of is None:
        return {"available": False, "reason": "Needs price history."}
    return {
        "available": True,
        "as_of": as_of.isoformat(),
        "next_event": next_event if next_event in events else None,
        "context_note": CONTEXT_NOTE,
        "events": events,
    }
