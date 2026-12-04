"""Live prediction-market odds from Polymarket's public search (no key; only the search topic is sent)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional

SEARCH_URL = "https://gamma-api.polymarket.com/public-search"
MAX_TOPIC_CHARS = 80
MAX_MARKETS = 8


def _http_get(params: Dict[str, Any]) -> Dict[str, Any]:
    import requests
    resp = requests.get(SEARCH_URL, params=params, timeout=12, headers={"User-Agent": "gem-dashboard/1.0"})
    resp.raise_for_status()
    return resp.json()


def _parse_market(market: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    """An open market's odds, or None when it is closed, already past its end date or malformed."""
    try:
        if market.get("closed") or market.get("archived") or market.get("active") is False:
            return None
        end = datetime.fromisoformat(market["endDate"].replace("Z", "+00:00"))
        if end <= now:
            return None
        outcomes = json.loads(market["outcomes"])
        prices = [float(p) for p in json.loads(market["outcomePrices"])]
        if not prices or len(outcomes) != len(prices) or not all(0 <= p <= 1 for p in prices):
            return None
        week = market.get("oneWeekPriceChange")
        return {
            "question": str(market["question"]),
            "odds_pct": {str(name): round(p * 100, 1) for name, p in zip(outcomes, prices)},
            "first_outcome_1w_change_pts": round(float(week) * 100, 1) if week is not None else None,
            "volume_usd": round(float(market.get("volumeNum") or 0)),
            "ends_utc": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def fetch_prediction_odds(topic: str) -> Dict[str, Any]:
    """The most-traded open markets matching `topic`."""
    query = " ".join(str(topic or "").split())[:MAX_TOPIC_CHARS]
    if not query:
        return {"status": "error", "error": "topic is required", "markets": []}
    try:
        data = _http_get({"q": query, "limit_per_type": 20})
        now = datetime.now(timezone.utc)
        markets: List[Dict[str, Any]] = []
        for event in data.get("events") or []:
            for raw in event.get("markets") or []:
                parsed = _parse_market(raw, now)
                if parsed:
                    markets.append(parsed)
    except Exception as exc:
        return {"status": "error", "error": f"Polymarket is unavailable: {str(exc)[:160]}", "markets": []}
    markets.sort(key=lambda m: -m["volume_usd"])
    return {
        "status": "ok",
        "source": "Polymarket",
        "as_of_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "topic": query,
        "markets": markets[:MAX_MARKETS],
    }
