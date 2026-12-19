"""Portfolio risk: how the current holdings move together and which ones carry the risk.

Read-only statistics over cached daily closes. Nothing here sizes orders, sets stops or fires alerts.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

_NY_TZ = ZoneInfo("America/New_York")

LOOKBACK_SESSIONS = 120
MIN_SESSIONS = 40


def _daily_closes(hist: Any) -> Optional[pd.Series]:
    if hist is None or getattr(hist, "empty", True) or "Close" not in hist.columns:
        return None
    close = hist["Close"]
    close = close[close > 0]
    # Cached histories can differ in time zone, so they meet on their New York dates.
    dates = [
        ts.tz_convert(_NY_TZ).date() if getattr(ts, "tzinfo", None) is not None else ts.date()
        for ts in close.index
    ]
    close = pd.Series(close.to_numpy(dtype=float), index=dates)
    return close[~close.index.duplicated(keep="last")].tail(LOOKBACK_SESSIONS + 1)


def compute_portfolio_risk(positions: Any, history_map: Mapping[str, Any]) -> Dict[str, Any]:
    """Volatility, share of risk per holding and the pairs that move together most.

    ``positions`` are the analytics bundle's rows. A holding without a value or at least MIN_SESSIONS of
    prices is listed in ``not_measured``, and the weights cover only the holdings measured.
    """
    values: Dict[str, float] = {}
    closes: Dict[str, pd.Series] = {}
    not_measured: List[str] = []
    for pos in positions or []:
        ticker = str(pos.get("ticker") or "").strip().upper()
        value = float((pos.get("valuation") or {}).get("market_value_usd") or 0)
        series = _daily_closes(history_map.get(ticker))
        if value <= 0 or series is None or len(series) <= MIN_SESSIONS:
            not_measured.append(ticker)
            continue
        values[ticker] = value
        closes[ticker] = series

    if len(values) < 2:
        return {"available": False, "reason": "Needs at least two holdings with price history.", "not_measured": not_measured}
    returns = pd.DataFrame(closes).sort_index().dropna().pct_change().dropna()
    if len(returns) < MIN_SESSIONS or (returns.std() == 0).any():
        return {"available": False, "reason": "Not enough shared price history.", "not_measured": not_measured}

    tickers = list(returns.columns)
    weights = np.array([values[t] for t in tickers])
    weights = weights / weights.sum()
    cov = returns.cov().to_numpy()
    variance = float(weights @ cov @ weights)
    if not math.isfinite(variance) or variance <= 0:
        return {"available": False, "reason": "Portfolio variance is zero or non-finite.", "not_measured": not_measured}
    risk_shares = weights * (cov @ weights) / variance
    corr = returns.corr()
    pairs = sorted(
        (
            {"tickers": [a, b], "correlation": round(float(corr.loc[a, b]), 2)}
            for i, a in enumerate(tickers)
            for b in tickers[i + 1:]
        ),
        key=lambda p: -p["correlation"],
    )
    return {
        "available": True,
        "sessions": len(returns),
        "annual_volatility_pct": round((variance * 252) ** 0.5 * 100, 1),
        "holdings": sorted(
            (
                {"ticker": t, "weight_pct": round(float(w) * 100, 1), "risk_share_pct": round(float(r) * 100, 1)}
                for t, w, r in zip(tickers, weights, risk_shares)
            ),
            key=lambda h: -h["risk_share_pct"],
        ),
        "average_correlation": round(sum(p["correlation"] for p in pairs) / len(pairs), 2),
        "most_correlated": pairs[:3],
        "not_measured": not_measured,
    }
