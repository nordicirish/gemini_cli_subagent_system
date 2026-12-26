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
YEAR_SESSIONS = 252
VOL_WINDOW = 20
MIN_VOL_READINGS = 120
MARKET_TICKER = "SPY"
# Travels with the numbers to the Council. "Drawdown" is avoided on purpose: MANDATE_54 has its own
# intraday drawdown trigger, which these one-year figures must never be mistaken for.
CONTEXT_NOTE = (
    "Background only, from daily closes; excludes cash. sp500_beta: typical % move per 1% S&P 500 move. "
    "below_1y_high_pct and worst_1y_fall are one-year context, not intraday drawdown triggers. "
    "vol_rank_pct: 20-day volatility ranked 0-100 against the stock's own past year. "
    "No rule, stop, veto or position size uses these."
)


def _daily_closes(hist: Any, sessions: int = LOOKBACK_SESSIONS) -> Optional[pd.Series]:
    if hist is None or getattr(hist, "empty", True) or "Close" not in hist.columns:
        return None
    close = hist["Close"]
    close = close[close > 0]
    # Cached histories can differ in time zone, so they meet on their New York dates.
    if isinstance(close.index, pd.DatetimeIndex):
        dates = (close.index.tz_convert(_NY_TZ) if close.index.tz is not None else close.index).date
    else:
        dates = [
            ts.tz_convert(_NY_TZ).date() if getattr(ts, "tzinfo", None) is not None else ts.date()
            for ts in close.index
        ]
    close = pd.Series(close.to_numpy(dtype=float), index=dates)
    return close[~close.index.duplicated(keep="last")].tail(sessions + 1)


def _finite(value: Any, digits: int) -> Optional[float]:
    number = float(value)
    return round(number, digits) if math.isfinite(number) else None


def _market_beta(returns: pd.Series, market: Optional[pd.Series]) -> Optional[float]:
    """Typical move for each 1% move of the market, over the sessions both have; None when unknown."""
    if market is None:
        return None
    pair = pd.concat([returns, market.pct_change()], axis=1, join="inner").dropna()
    if len(pair) < MIN_SESSIONS:
        return None
    variance = float(pair.iloc[:, 1].var())
    return _finite(pair.iloc[:, 0].cov(pair.iloc[:, 1]) / variance, 2) if variance > 0 else None


def _volatility_rank(closes: pd.Series) -> Optional[float]:
    """Share of the past year's 20-day volatility readings at or below today's, 0-100."""
    readings = closes.pct_change().rolling(VOL_WINDOW).std().dropna().tail(YEAR_SESSIONS)
    if len(readings) < MIN_VOL_READINGS or float(readings.max()) <= 0:
        return None
    return _finite((readings <= readings.iloc[-1]).mean() * 100, 0)


def _worst_fall(closes: Mapping[str, pd.Series], values: Mapping[str, float]) -> Optional[Dict[str, Any]]:
    """Largest peak-to-trough fall had today's share counts been held over the shared history."""
    prices = pd.DataFrame(closes).sort_index().dropna()
    if len(prices) <= MIN_SESSIONS:
        return None
    worth = (prices / prices.iloc[-1] * pd.Series(values)).sum(axis=1)
    pct = _finite((worth / worth.cummax() - 1).min() * 100, 1)
    return None if pct is None else {"pct": pct, "sessions": len(prices) - 1}


def compute_portfolio_risk(positions: Any, history_map: Mapping[str, Any]) -> Dict[str, Any]:
    """Volatility, market sensitivity, share of risk per holding and the pairs that move together most.

    ``positions`` are the analytics bundle's rows. A holding without a value or at least MIN_SESSIONS of
    prices is listed in ``not_measured``, and the weights cover only the holdings measured.
    """
    values: Dict[str, float] = {}
    closes: Dict[str, pd.Series] = {}
    year_closes: Dict[str, pd.Series] = {}
    not_measured: List[str] = []
    for pos in positions or []:
        ticker = str(pos.get("ticker") or "").strip().upper()
        value = float((pos.get("valuation") or {}).get("market_value_usd") or 0)
        # A year, plus enough sessions for its first 20-day volatility reading.
        long_series = _daily_closes(history_map.get(ticker), YEAR_SESSIONS + VOL_WINDOW)
        series = None if long_series is None else long_series.tail(LOOKBACK_SESSIONS + 1)
        if value <= 0 or series is None or len(series) <= MIN_SESSIONS:
            not_measured.append(ticker)
            continue
        values[ticker] = value
        closes[ticker] = series
        year_closes[ticker] = long_series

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
    market = _daily_closes(history_map.get(MARKET_TICKER))
    last_year = {t: s.tail(YEAR_SESSIONS) for t, s in year_closes.items()}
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
        "as_of": returns.index[-1].isoformat(),
        "annual_volatility_pct": round((variance * 252) ** 0.5 * 100, 1),
        "holdings": sorted(
            (
                {
                    "ticker": t,
                    "weight_pct": round(float(w) * 100, 1),
                    "risk_share_pct": round(float(r) * 100, 1),
                    "sp500_beta": _market_beta(closes[t].pct_change(), market),
                    "below_1y_high_pct": _finite((last_year[t].iloc[-1] / last_year[t].max() - 1) * 100, 1),
                    "vol_rank_pct": _volatility_rank(year_closes[t]),
                }
                for t, w, r in zip(tickers, weights, risk_shares)
            ),
            key=lambda h: -h["risk_share_pct"],
        ),
        "sp500_beta": _market_beta(returns @ weights, market),
        "worst_1y_fall": _worst_fall(last_year, values),
        "context_note": CONTEXT_NOTE,
        "average_correlation": round(sum(p["correlation"] for p in pairs) / len(pairs), 2),
        "most_correlated": pairs[:3],
        "not_measured": not_measured,
    }
