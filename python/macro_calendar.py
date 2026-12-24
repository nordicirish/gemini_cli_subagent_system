"""Deterministic US Macro Economic Calendar Shield (ENH_47 / ENH_259).

Tracks scheduled Tier-1/Tier-2 US macroeconomic releases (FOMC, CPI, Core PCE, NFP)
in America/New_York time with deterministic local merging from cache/macro_calendar.json.
Flags the 24-48 hour pre-event window for automatic trailing stop tightening (50%)
and sizing dampening without consuming LLM search turns.

Custom calendar merge semantics (fail-safe):
- Built-in ``DEFAULT_MACRO_EVENTS`` are always loaded as the protected base schedule
  (covering official FOMC, BLS CPI/NFP, and BEA Core PCE schedules through 2027-12).
- Valid entries from ``calendar_path`` merge deterministically by ``(normalized_name, date)``:
  new events are added and same-(name, date) entries override ``time_et`` / display casing.
- To reschedule an existing event to a new date without leaving a duplicate on the old date,
  include ``"replaces_date": "YYYY-MM-DD"`` on the replacement entry (validated within
  ``±MAX_RESCHEDULE_SHIFT_DAYS`` so stale-past entries cannot disable upcoming protection).
- Default ``TIER_1`` events can never be deleted or downgraded to ``TIER_2`` by custom data;
  malformed, stale, or incomplete custom files never disable required Tier-1 protection.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
DEFAULT_MACRO_CALENDAR_PATH = os.path.join("cache", "macro_calendar.json")
POST_EVENT_GRACE_MINUTES = 30
ENH_259_WATCH_HOURS = 48.0  # ENH_259: pre-event GEX degradation window (24–48h before Tier-1 release)
COVERAGE_WARNING_DAYS = 30  # proactively warn when <= 30 days remain before last scheduled TIER_1 event
MAX_RESCHEDULE_SHIFT_DAYS = 31  # maximum allowed day shift for a custom `replaces_date` reschedule

try:
    from thresholds import MACRO_CALENDAR_TIER1_HOURS
except ImportError:
    from python.thresholds import MACRO_CALENDAR_TIER1_HOURS

# Scheduled US Tier-1/Tier-2 releases (times in America/New_York HH:MM).
# Custom or updated dates can be merged from cache/macro_calendar.json.
DEFAULT_MACRO_EVENTS: List[Dict[str, str]] = [
    {"name": "Core PCE", "date": "2026-11-25", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2026-12-04", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2026-12-09", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2026-12-10", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2026-12-23", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-01-08", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-01-13", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-01-27", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-01-28", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-02-05", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-02-11", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-02-25", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-03-05", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-03-10", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-03-17", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-03-31", "time_et": "08:30", "tier": "TIER_1"},
    # Q2-Q4 2027 official US agency schedules (Federal Reserve FOMC, BLS CPI/Employment Situation, BEA PCE).
    {"name": "Non-Farm Payrolls", "date": "2027-04-02", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-04-13", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-04-28", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-04-29", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-05-07", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-05-12", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-05-27", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-06-04", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-06-09", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-06-10", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-06-25", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-07-02", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-07-14", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-07-28", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-07-29", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-08-06", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-08-11", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-08-25", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-09-03", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-09-14", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-09-15", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-09-30", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-10-08", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-10-14", "time_et": "08:30", "tier": "TIER_1"},
    # Note: The Federal Reserve's Oct 26-27, 2027 FOMC meeting is dedicated to monetary-policy
    # strategy rather than a scheduled rate decision (no rate-decision release time invented).
    {"name": "Core PCE", "date": "2027-10-28", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-11-05", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-11-10", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "FOMC Rate Decision", "date": "2027-11-17", "time_et": "14:00", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-11-24", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Non-Farm Payrolls", "date": "2027-12-03", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "US CPI", "date": "2027-12-10", "time_et": "08:30", "tier": "TIER_1"},
    {"name": "Core PCE", "date": "2027-12-22", "time_et": "08:30", "tier": "TIER_1"},
    # TIER_2: 10:00 ET releases used only for alert timing notes (market_timing.py). They never feed the
    # ENH_47 / ENH_259 shield. JOLTS dates: BLS release schedule (bls.gov/schedule/news_release/jolts.htm).
    # ISM: 1st (Manufacturing) / 3rd (Services) business day of the month at 10:00 ET per ISM's published rule.
    {"name": "ISM Manufacturing PMI", "date": "2026-12-01", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "JOLTS", "date": "2026-12-01", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Services PMI", "date": "2026-12-03", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Manufacturing PMI", "date": "2027-01-04", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "JOLTS", "date": "2027-01-05", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Services PMI", "date": "2027-01-06", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Manufacturing PMI", "date": "2027-02-01", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "JOLTS", "date": "2027-02-02", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Services PMI", "date": "2027-02-03", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Manufacturing PMI", "date": "2027-03-01", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "ISM Services PMI", "date": "2027-03-03", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "JOLTS", "date": "2027-03-09", "time_et": "10:00", "tier": "TIER_2"},
    {"name": "JOLTS", "date": "2027-03-30", "time_et": "10:00", "tier": "TIER_2"},
]

# Only Tier-1 releases drive the ENH_47 shield, stop tightening and sizing dampener.
VALID_TIERS = frozenset({"TIER_1", "TIER_2"})
SHIELD_TIERS = frozenset({"TIER_1"})
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")


def _normalize_event_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def _parse_event_dt(ev: Dict[str, Any]) -> Optional[datetime]:
    """Parse an event's strict YYYY-MM-DD and HH:MM (America/New_York) into an aware datetime."""
    if not isinstance(ev, dict):
        return None
    raw_date = ev.get("date")
    raw_time = "08:30" if ev.get("time_et") is None else ev.get("time_et")
    if not isinstance(raw_date, str) or not isinstance(raw_time, str):
        return None
    date_s = raw_date.strip()
    time_s = raw_time.strip()
    if not _DATE_RE.match(date_s) or not _TIME_RE.match(time_s):
        return None
    try:
        naive = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    dt = naive.replace(tzinfo=NY_TZ)
    # Reject nonexistent local wall-clock times skipped by a US spring-forward DST transition.
    roundtrip = dt.astimezone(timezone.utc).astimezone(NY_TZ)
    if (roundtrip.year, roundtrip.month, roundtrip.day, roundtrip.hour, roundtrip.minute) != (
        naive.year,
        naive.month,
        naive.day,
        naive.hour,
        naive.minute,
    ):
        return None
    return dt


def _parse_iso_date(raw_date: Any) -> Optional[date]:
    if not isinstance(raw_date, str):
        return None
    s = raw_date.strip()
    if not _DATE_RE.match(s):
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _validate_custom_event(item: Any) -> Optional[Tuple[Dict[str, str], Optional[str]]]:
    """Validate one custom calendar entry; returns (cleaned_event, replaces_date) or None if malformed."""
    if not isinstance(item, dict):
        return None
    raw_name = item.get("name")
    raw_date = item.get("date")
    raw_time = "08:30" if item.get("time_et") is None else item.get("time_et")
    raw_tier = "TIER_1" if item.get("tier") is None else item.get("tier")
    raw_replaces = item.get("replaces_date")
    if not (
        isinstance(raw_name, str)
        and isinstance(raw_date, str)
        and isinstance(raw_time, str)
        and isinstance(raw_tier, str)
    ):
        return None
    name = " ".join(raw_name.strip().split())
    date_s = raw_date.strip()
    time_s = raw_time.strip()
    tier_s = raw_tier.strip().upper()
    if not name or tier_s not in VALID_TIERS:
        return None
    candidate = {"name": name, "date": date_s, "time_et": time_s, "tier": tier_s}
    new_dt = _parse_event_dt(candidate)
    if new_dt is None:
        return None

    replaces_date: Optional[str] = None
    if raw_replaces is not None:
        old_d = _parse_iso_date(raw_replaces)
        if old_d is None:
            return None
        if abs((new_dt.date() - old_d).days) > MAX_RESCHEDULE_SHIFT_DAYS:
            return None
        replaces_date = old_d.isoformat()

    return candidate, replaces_date


def _load_calendar_events_with_meta(calendar_path: Optional[str]) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """Deterministically merge validated custom events onto DEFAULT_MACRO_EVENTS.

    Defaults are always preserved so malformed, stale, or incomplete custom files can never
    silently disable Tier-1 shield protection. Matching (normalized_name, date) entries update
    time_et/name in place; entries with a validated ``replaces_date`` move an existing event
    within ``±MAX_RESCHEDULE_SHIFT_DAYS`` while preserving TIER_1 monotonicity.
    """
    merged: Dict[Tuple[str, str], Dict[str, str]] = {}
    origin_dates: Dict[Tuple[str, str], date] = {}
    for ev in DEFAULT_MACRO_EVENTS:
        key = (_normalize_event_name(ev["name"]), ev["date"])
        merged[key] = dict(ev)
        parsed_d = _parse_iso_date(ev["date"])
        if parsed_d is not None:
            origin_dates[key] = parsed_d

    meta: Dict[str, Any] = {
        "calendar_source": "defaults_only",
        "custom_events_applied": 0,
        "custom_events_rejected": 0,
        "tier1_downgrades_blocked": 0,
        "reschedules_applied": 0,
    }

    if calendar_path and os.path.exists(calendar_path):
        try:
            with open(calendar_path, "r", encoding="utf-8") as f:
                custom = json.load(f)
        except Exception:
            meta["calendar_source"] = "defaults_fallback_invalid_custom"
            custom = None

        if custom is not None:
            if not isinstance(custom, list):
                meta["calendar_source"] = "defaults_fallback_invalid_custom"
            else:
                for item in custom:
                    validated = _validate_custom_event(item)
                    if validated is None:
                        meta["custom_events_rejected"] += 1
                        continue
                    cleaned, replaces_date = validated
                    norm_name = _normalize_event_name(cleaned["name"])
                    key = (norm_name, cleaned["date"])
                    new_d = _parse_iso_date(cleaned["date"])

                    replaced_existing = None
                    origin_d = origin_dates.get(key)
                    if replaces_date and replaces_date != cleaned["date"]:
                        old_key = (norm_name, replaces_date)
                        if old_key in merged:
                            old_origin = origin_dates.get(old_key) or _parse_iso_date(replaces_date)
                            if (
                                old_origin is not None
                                and new_d is not None
                                and abs((new_d - old_origin).days) > MAX_RESCHEDULE_SHIFT_DAYS
                            ):
                                meta["custom_events_rejected"] += 1
                                continue
                            replaced_existing = merged.pop(old_key)
                            origin_dates.pop(old_key, None)
                            origin_d = old_origin
                            meta["reschedules_applied"] += 1

                    existing = merged.get(key)
                    prior_tier1 = (
                        (existing is not None and existing["tier"] in SHIELD_TIERS)
                        or (replaced_existing is not None and replaced_existing["tier"] in SHIELD_TIERS)
                    )
                    if prior_tier1 and cleaned["tier"] not in SHIELD_TIERS:
                        cleaned["tier"] = "TIER_1"
                        meta["tier1_downgrades_blocked"] += 1
                    merged[key] = cleaned
                    if origin_d is not None:
                        origin_dates[key] = origin_d
                    meta["custom_events_applied"] += 1
                meta["calendar_source"] = (
                    "merged" if meta["custom_events_applied"] > 0 else "defaults_fallback_invalid_custom"
                )

    ordered = sorted(
        merged.values(),
        key=lambda ev: (
            _parse_event_dt(ev) or datetime.max.replace(tzinfo=NY_TZ),
            0 if ev.get("tier") in SHIELD_TIERS else 1,
            _normalize_event_name(ev.get("name", "")),
        ),
    )
    return ordered, meta


def _load_calendar_events(calendar_path: Optional[str]) -> List[Dict[str, str]]:
    events, _ = _load_calendar_events_with_meta(calendar_path)
    return events


def get_macro_calendar_status(
    now_ny: Optional[datetime] = None,
    calendar_path: str = DEFAULT_MACRO_CALENDAR_PATH,
) -> Dict[str, Any]:
    """Evaluates ENH_47 Macro Calendar Shield & ENH_259 48h pre-event stop tightening."""
    current = now_ny or datetime.now(NY_TZ)
    if current.tzinfo is None:
        current = current.replace(tzinfo=NY_TZ)
    else:
        current = current.astimezone(NY_TZ)

    events, meta = _load_calendar_events_with_meta(calendar_path)
    cutoff = current - timedelta(minutes=POST_EVENT_GRACE_MINUTES)
    upcoming: List[Tuple[datetime, Dict[str, Any]]] = []
    tier1_dates: List[date] = []
    for ev in events:
        if str(ev.get("tier") or "TIER_1").upper() not in SHIELD_TIERS:
            continue
        ev_dt = _parse_event_dt(ev)
        if ev_dt is None:
            continue
        tier1_dates.append(ev_dt.date())
        if ev_dt < cutoff:
            continue
        hours_away = max(0.0, round((ev_dt - current).total_seconds() / 3600.0, 1))
        upcoming.append((
            ev_dt,
            {
                "name": ev["name"],
                "date": ev["date"],
                "time_et": ev.get("time_et", "08:30"),
                "tier": ev.get("tier", "TIER_1"),
                "hours_away": hours_away,
                "in_release_window": bool(ev_dt <= current),
            },
        ))

    upcoming.sort(key=lambda pair: (pair[0], _normalize_event_name(pair[1]["name"])))
    upcoming_list = [pair[1] for pair in upcoming[:4]]
    next_event = upcoming_list[0] if upcoming_list else None
    hours_to_next = next_event["hours_away"] if next_event else None

    last_tier1_date = max(tier1_dates) if tier1_dates else None
    days_until_exhausted = (
        max(0, (last_tier1_date - current.date()).days) if last_tier1_date is not None else 0
    )
    coverage_exhausted = next_event is None
    coverage_warning = coverage_exhausted or (days_until_exhausted <= COVERAGE_WARNING_DAYS)

    shield_active = bool(next_event is not None and hours_to_next is not None and hours_to_next <= ENH_259_WATCH_HOURS)
    stop_tighten_factor = 0.5 if shield_active else 1.0
    if shield_active and hours_to_next is not None and hours_to_next <= float(MACRO_CALENDAR_TIER1_HOURS):
        sizing_dampener = 0.5
    elif shield_active:
        sizing_dampener = 0.75
    else:
        sizing_dampener = 1.0

    return {
        "as_of_ny": current.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "shield_active": shield_active,
        "stop_tighten_factor": stop_tighten_factor,
        "sizing_dampener": sizing_dampener,
        "active_rules": ["ENH_47", "ENH_259"] if shield_active else [],
        "next_event": next_event,
        "upcoming_events": upcoming_list,
        "calendar_source": meta["calendar_source"],
        "custom_events_applied": meta["custom_events_applied"],
        "custom_events_rejected": meta["custom_events_rejected"],
        "tier1_downgrades_blocked": meta["tier1_downgrades_blocked"],
        "reschedules_applied": meta["reschedules_applied"],
        "last_tier1_event_date": last_tier1_date.isoformat() if last_tier1_date is not None else None,
        "days_until_calendar_exhausted": days_until_exhausted,
        "calendar_coverage_warning": coverage_warning,
        "calendar_coverage_exhausted": coverage_exhausted,
    }
