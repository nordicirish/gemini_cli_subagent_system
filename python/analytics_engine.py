"""Deterministic Quantitative Analytics, Regime & Mandate Offload Engine (Phase 1).

Read-only analytics layer offloading deterministic math, Decimal position/trim
sizing, Volatility Regime Permissibility routing, GEX whiplash state tracking,
and rule/veto threshold evaluation from the LLM Council into DATA_PACKET and
GET /api/analytics. Zero mutations to SSoT, portfolio, or trading rules.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
import json
import math
import threading
from collections.abc import Mapping, Sequence
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

try:
    from macro_calendar import get_macro_calendar_status
    from colab_calibration import get_artifact_status, load_colab_artifact
    from sec_risk_overrides import annotate_sec_nlp_tickers
    import bond_stress
except ImportError:
    from python.macro_calendar import get_macro_calendar_status
    from python.colab_calibration import get_artifact_status, load_colab_artifact
    from python.sec_risk_overrides import annotate_sec_nlp_tickers
    from python import bond_stress

try:
    import thresholds
except ImportError:
    from python import thresholds

try:
    from broker_fees import EUR_OMXH_ROUND_TRIP_PCT, estimate_sale, round_trip_costs
except ImportError:
    from python.broker_fees import EUR_OMXH_ROUND_TRIP_PCT, estimate_sale, round_trip_costs

NY_TZ = ZoneInfo("America/New_York")

# Shared System Thresholds (python/thresholds.py, checked against gem_trading_rules/rules.md)
FRONT_RUN_FACTOR = Decimal("0.9975")
SWEEP_LIMIT_FACTOR = Decimal("0.9950")

VIX_NEW_RISK_VETO = thresholds.VIX_FEAR_THRESHOLD  # ENH_72 names VIX_FEAR_THRESHOLD
VVIX_NEW_RISK_VETO = thresholds.VVIX_SHOCK_THRESHOLD
VIXY_VELOCITY_ALERT = thresholds.VIXY_VELOCITY_CRITICAL
IEF_YIELD_ALERT = thresholds.IEF_YIELD_ALERT_THRESHOLD
RVOL_CONFIRMATION = thresholds.RVOL_CONFIRMATION
VWAP_EXECUTION_BLOCK_PCT = thresholds.VWAP_EXECUTION_BLOCK

# Owner-approved Amendment A-3 (RATES_CREDIT_STRESS_GATE, rules.md): new-BUY size caps by
# rates_credit_stress state, and setups barred from new BUYs/add-ons on WARNING.
A3_NEW_BUY_CAPS: Dict[str, Decimal] = {"WATCH": Decimal("0.75"), "WARNING": Decimal("0.50")}
A3_BLOCKED_SETUPS_ON_WARNING: Tuple[str, ...] = ("MOMENTUM_BREAKOUT", "EPISODIC_PIVOT")

TRIM_PCTS: Tuple[Tuple[str, Decimal], ...] = (
    ("10pct", Decimal("0.10")),
    ("15pct", Decimal("0.15")),
    ("25pct", Decimal("0.25")),
    ("50pct", Decimal("0.50")),
    ("100pct", Decimal("1.00")),
)


def _safe_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _to_decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, int):
            d = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                return None
            d = Decimal(str(value))
        else:
            s = str(value).strip()
            if not s:
                return None
            d = Decimal(s)
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_FLOOR)


def _is_ticker_valid_and_fresh(row: Dict[str, Any]) -> bool:
    if not isinstance(row, dict):
        return False
    if row.get("price_validity") != "VALID":
        return False
    if row.get("freshness") not in ("CURRENT", "DELAYED"):
        return False
    price = _safe_float(row.get("price"))
    return price is not None and price > 0


def _is_macro_row_usable(row: Dict[str, Any], market_status: str) -> bool:
    if _is_ticker_valid_and_fresh(row):
        return True
    if not isinstance(row, dict):
        return False
    if str(market_status or "").strip().upper() in ("CLOSED", "AFTER-HOURS", "PRE-MARKET"):
        if row.get("price_validity") == "VALID" and row.get("freshness") == "HISTORICAL":
            price = _safe_float(row.get("price"))
            return price is not None and price > 0
    return False


_VALUATION_FIELDS = (
    "price",
    "market_value_usd",
    "market_value_eur",
    "cost_basis_usd",
    "unrealized_pnl_usd",
    "unrealized_pnl_pct",
)


def _position_valuation(
    sym: str,
    pos: Dict[str, Any],
    row: Dict[str, Any],
    live_sizing: Dict[str, Any],
    live_valid: bool,
    eurusd_rate: Any,
) -> Optional[Dict[str, Any]]:
    """Display-only holding valuation that survives the closing bell.

    Outside a live session the last quote is tagged HISTORICAL (or STALE when an after-hours
    print is old), so `price`, `tranches` and everything the execution plan derives from them
    stay None (fail closed). Holdings should still show what they are worth, so this values
    them at the last known VALID/STALE quote and labels the basis. Nothing that sizes orders,
    sets stops or fires alerts reads this block.
    """
    if live_valid:
        basis = "LIVE"
        sizing = live_sizing
    else:
        if not isinstance(row, dict) or row.get("price_validity") not in ("VALID", "STALE"):
            return None
        last_px = _safe_float(row.get("price"))
        if last_px is None or last_px <= 0:
            return None
        basis = "LAST_CLOSE" if row.get("freshness") == "HISTORICAL" else "LAST_KNOWN"
        sizing = compute_position_tranches(
            ticker=sym,
            shares_raw=pos.get("shares"),
            wac_raw=pos.get("wac"),
            price_raw=row.get("price"),
            eurusd_rate_raw=eurusd_rate,
        )
    if sizing.get("price") is None:
        return None
    out = {k: sizing.get(k) for k in _VALUATION_FIELDS}
    out["basis"] = basis
    out["observation_time"] = row.get("observation_time") if isinstance(row, dict) else None
    return out


def _thaw(obj: Any) -> Any:
    """Deep-converts read-only snapshot containers to plain dict/list.

    The live GLOBAL_STATE snapshot is published as fetch_stocks.ImmutableDict / ImmutableList,
    which are collections.abc Mapping / Sequence but not dict / list. This module's
    isinstance(..., dict) checks would otherwise silently drop every ticker row, leaving held
    positions unpriced (blank P&L, "Awaiting live price" tickets, regime without VIX).
    """
    if isinstance(obj, dict):
        return {k: _thaw(v) for k, v in obj.items()}
    if isinstance(obj, Mapping):
        return {k: _thaw(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)) or (isinstance(obj, Sequence) and not isinstance(obj, (str, bytes, bytearray))):
        return [_thaw(v) for v in obj]
    return obj


def _fx_rate_from(fx_info: Any) -> Any:
    """USD-per-EUR rate from an FX snapshot, or None when no fresh quote is available.

    fx_rates.fx_public() publishes the rate under "rate"; older callers and tests use
    "eurusd_rate". Reading only "eurusd_rate" left live P&L / EUR proofs permanently blank.
    """
    if not isinstance(fx_info, dict) or not fx_info.get("available"):
        return None
    rate = fx_info.get("rate")
    return rate if rate is not None else fx_info.get("eurusd_rate")


def classify_regime(tickers: List[Dict[str, Any]], market_status: str = "UNKNOWN") -> Dict[str, Any]:
    """Deterministic Volatility State & Strategy Permissibility routing matrix
    mirroring engine_instructions/regime_engine.md.
    """
    tickers = _thaw(tickers)
    by_sym: Dict[str, Dict[str, Any]] = {
        str(t.get("ticker") or "").strip().upper(): t
        for t in (tickers or [])
        if isinstance(t, dict) and t.get("ticker")
    }

    vix_row = by_sym.get("^VIX", {})
    vvix_row = by_sym.get("^VVIX", {})
    vixy_row = by_sym.get("VIXY", {})
    ief_row = by_sym.get("IEF", {})
    spy_row = by_sym.get("SPY", {})
    qqq_row = by_sym.get("QQQ", {})

    vix_ok = _is_macro_row_usable(vix_row, market_status)
    vvix_ok = _is_macro_row_usable(vvix_row, market_status)
    vixy_ok = _is_macro_row_usable(vixy_row, market_status)
    ief_ok = _is_macro_row_usable(ief_row, market_status)
    spy_ok = _is_macro_row_usable(spy_row, market_status)
    qqq_ok = _is_macro_row_usable(qqq_row, market_status)

    vix = _safe_float(vix_row.get("price")) if vix_ok else None
    vvix = _safe_float(vvix_row.get("price")) if vvix_ok else None
    vixy_chg = _safe_float(vixy_row.get("session_change_pct")) if vixy_ok else None
    ief_chg = _safe_float(ief_row.get("session_change_pct")) if ief_ok else None

    spy_price = _safe_float(spy_row.get("price")) if spy_ok else None
    spy_ma20 = _safe_float(spy_row.get("ma_20")) if spy_ok else None
    spy_ma50 = _safe_float(spy_row.get("ma_50")) if spy_ok else None
    qqq_price = _safe_float(qqq_row.get("price")) if qqq_ok else None
    qqq_ma50 = _safe_float(qqq_row.get("ma_50")) if qqq_ok else None

    spy_posture = str(spy_row.get("dealer_posture") or "NEUTRAL").strip().upper() if spy_ok else "NEUTRAL"
    spy_net_gex = _safe_float(spy_row.get("net_gex_total")) if spy_ok else None
    if spy_net_gex is not None and spy_net_gex < 0 and spy_posture == "NEUTRAL":
        spy_posture = "SHORT_GAMMA"

    spy_above_50 = bool(spy_price and spy_ma50 and spy_price > spy_ma50)
    spy_below_50 = bool(spy_price and spy_ma50 and spy_price < spy_ma50)
    qqq_below_50 = bool(qqq_price and qqq_ma50 and qqq_price < qqq_ma50)

    vol_regime_tag = "NORMAL"
    for row, ok in ((spy_row, spy_ok), (qqq_row, qqq_ok), (vix_row, vix_ok)):
        if ok and row.get("volatility_regime"):
            vol_regime_tag = str(row["volatility_regime"]).strip().upper()
            break

    if (vix is not None and vix > thresholds.VOLATILITY_REGIME_HIGH) or (vixy_chg is not None and vixy_chg > VIXY_VELOCITY_ALERT):
        vol_state = "BEAR_VOLATILE"
    elif spy_below_50 and (qqq_below_50 or not qqq_ma50):
        vol_state = "BEAR_QUIET"
    elif spy_above_50 and (vix is not None and vix < thresholds.VIX_BULL_QUIET_CEILING):
        vol_state = "BULL_QUIET"
    elif spy_above_50 and (spy_ma20 is not None and spy_ma50 is not None and spy_ma20 > spy_ma50) and (vix is None or vix <= thresholds.VOLATILITY_REGIME_HIGH):
        vol_state = "BULL_VOLATILE"
    else:
        vol_state = "NEUTRAL"

    if vol_state in ("BULL_QUIET", "BULL_VOLATILE"):
        permissibility = {
            "Momentum_Breakouts": True,
            "High_Tight_Flags": True,
            "Long_Pullback_Continuations": True,
            "Short_Pullback_Continuations": False,
            "Mean_Reversion": False,
            "Episodic_Pivots": True,
            "Parabolic_Shorts": False,
        }
    elif vol_state in ("BEAR_VOLATILE", "BEAR_QUIET"):
        permissibility = {
            "Momentum_Breakouts": False,
            "High_Tight_Flags": False,
            "Long_Pullback_Continuations": False,
            "Short_Pullback_Continuations": True,
            "Mean_Reversion": True,
            "Episodic_Pivots": True,
            "Parabolic_Shorts": True,
        }
    else:
        permissibility = {
            "Momentum_Breakouts": False,
            "High_Tight_Flags": False,
            "Long_Pullback_Continuations": False,
            "Short_Pullback_Continuations": False,
            "Mean_Reversion": True,
            "Episodic_Pivots": True,
            "Parabolic_Shorts": False,
        }

    parts = [f"State={vol_state} ({vol_regime_tag})"]
    if vix is not None:
        parts.append(f"VIX={vix:.2f}")
    if vvix is not None:
        parts.append(f"VVIX={vvix:.1f}")
    if spy_posture != "NEUTRAL" or spy_net_gex is not None:
        gex_s = f"{spy_net_gex:.3f}" if spy_net_gex is not None else "n/a"
        parts.append(f"SPY_GEX={spy_posture} ({gex_s})")

    return {
        "market_status": str(market_status or "UNKNOWN").upper(),
        "volatility_state": vol_state,
        "volatility_regime": vol_regime_tag,
        "strategy_permissibility": permissibility,
        "vix": round(vix, 2) if vix is not None else None,
        "vvix": round(vvix, 2) if vvix is not None else None,
        "vixy_chg_pct": round(vixy_chg, 2) if vixy_chg is not None else None,
        "ief_chg_pct": round(ief_chg, 2) if ief_chg is not None else None,
        "spy_dealer_posture": spy_posture,
        "spy_net_gex": round(spy_net_gex, 4) if spy_net_gex is not None else None,
        "rationale": " | ".join(parts),
    }


def compute_position_tranches(
    ticker: str,
    shares_raw: Any,
    wac_raw: Any,
    price_raw: Any,
    prev_close_raw: Any = None,
    eurusd_rate_raw: Any = None,
) -> Dict[str, Any]:
    """Computes exact Decimal position valuation, 10/15/25/50/100% trim tranches,
    front-run & sweep limits, and MANDATE_06 math/FX proof strings.
    """
    shares = _to_decimal(shares_raw) or Decimal("0")
    wac = _to_decimal(wac_raw) or Decimal("0")
    price = _to_decimal(price_raw)
    prev_close = _to_decimal(prev_close_raw)
    fx_rate = _to_decimal(eurusd_rate_raw)
    has_fx = fx_rate is not None and fx_rate > Decimal("0")

    is_integer_shares = shares == shares.to_integral_value()

    tranches: Dict[str, Dict[str, Any]] = {}
    if price is not None and price > Decimal("0") and shares > Decimal("0"):
        mv_usd = _q2(shares * price)
        # WAC is stored in EUR (positions.wac_eur) while the price is USD, so the cost basis is
        # converted at the live EUR/USD rate. With no fresh rate, P&L stays unknown (never guessed).
        wac_usd = (wac * fx_rate).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if (wac > Decimal("0") and has_fx) else None
        cost_usd = _q2(shares * wac * fx_rate) if wac_usd is not None else None
        pnl_usd = _q2(mv_usd - cost_usd) if cost_usd is not None else None
        pnl_pct = (
            float(((mv_usd - cost_usd) / cost_usd * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            if cost_usd is not None and cost_usd > Decimal("0")
            else None
        )
        mv_eur = _q2(mv_usd / fx_rate) if has_fx else None

        front_run_limit = _q2(price * FRONT_RUN_FACTOR)
        sweep_limit = _q2(price * SWEEP_LIMIT_FACTOR)

        for key, pct in TRIM_PCTS:
            if is_integer_shares:
                total_int = int(shares)
                sell_d = (shares * pct).to_integral_value(rounding=ROUND_FLOOR)
                if total_int >= 1 and pct > Decimal("0") and sell_d < Decimal("1"):
                    sell_d = Decimal("1")
                sell_int = min(total_int, int(sell_d))
                rem_int = total_int - sell_int
                sell_val: Any = sell_int
                rem_val: Any = rem_int
                sell_dec = Decimal(sell_int)
            else:
                sell_dec = min(shares, _q4(shares * pct))
                rem_dec = shares - sell_dec
                sell_val = float(sell_dec)
                rem_val = float(rem_dec)

            proceeds_usd = _q2(sell_dec * price)
            proceeds_eur = _q2(proceeds_usd / fx_rate) if has_fx else None
            tranches[key] = {
                "sell_shares": sell_val,
                "remaining_shares": rem_val,
                "front_run_limit_usd": float(front_run_limit),
                "sweep_limit_usd": float(sweep_limit),
                "est_proceeds_usd": float(proceeds_usd),
                "est_proceeds_eur": float(proceeds_eur) if proceeds_eur is not None else None,
            }

        price_proof = None
        if prev_close is not None and prev_close > Decimal("0"):
            chg = ((price - prev_close) / prev_close * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            price_proof = f"Proof: ({_q2(price)} - {_q2(prev_close)}) / {_q2(prev_close)} = {chg:+.2f}%"
        fx_proof = (
            f"Proof: (${mv_usd} / {fx_rate}) = EUR {mv_eur}"
            if (has_fx and mv_eur is not None)
            else None
        )

        return {
            "ticker": ticker,
            "shares": int(shares) if is_integer_shares else float(shares),
            "wac": float(_q2(wac)) if wac > Decimal("0") else None,
            "price": float(_q2(price)),
            "market_value_usd": float(mv_usd),
            "market_value_eur": float(mv_eur) if mv_eur is not None else None,
            "wac_usd": float(wac_usd) if wac_usd is not None else None,
            "cost_basis_usd": float(cost_usd) if cost_usd is not None else None,
            "unrealized_pnl_usd": float(pnl_usd) if pnl_usd is not None else None,
            "unrealized_pnl_pct": pnl_pct,
            "front_run_limit_usd": float(front_run_limit),
            "sweep_limit_usd": float(sweep_limit),
            "tranches": tranches,
            "math_proof": price_proof,
            "fx_proof": fx_proof,
        }

    return {
        "ticker": ticker,
        "shares": int(shares) if is_integer_shares else float(shares),
        "wac": float(_q2(wac)) if wac > Decimal("0") else None,
        "price": None,
        "market_value_usd": None,
        "market_value_eur": None,
        "wac_usd": None,
        "cost_basis_usd": None,
        "unrealized_pnl_usd": None,
        "unrealized_pnl_pct": None,
        "tranches": {},
        "math_proof": None,
        "fx_proof": None,
    }


def compute_agreement_score(votes: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic ENH_16_C weighted consensus score (S_A) and <0.51 fragility flag."""
    if not isinstance(votes, dict) or not votes:
        return {
            "agreement_score": 0.0,
            "fragile": True,
            "status": "FRAGILE",
            "dominant_stance": "SPLIT",
            "total_weight": 0.0,
            "buckets": {"BULLISH": 0.0, "HOLD": 0.0, "BEARISH": 0.0},
        }

    buckets = {"BULLISH": 0.0, "HOLD": 0.0, "BEARISH": 0.0}
    total_weight = 0.0

    for entry in votes.values():
        if isinstance(entry, dict):
            raw_stance = str(entry.get("stance") or entry.get("action") or "HOLD").strip().upper()
            weight = _safe_float(entry.get("weight"))
            w = weight if (weight is not None and weight > 0) else 1.0
        else:
            raw_stance = str(entry or "HOLD").strip().upper()
            w = 1.0

        if any(k in raw_stance for k in ("BUY", "ADD", "ACCUMULATE", "LONG", "BULL")):
            bucket = "BULLISH"
        elif any(k in raw_stance for k in ("TRIM", "SELL", "REDUCE", "EXIT", "SHORT", "BEAR")):
            bucket = "BEARISH"
        else:
            bucket = "HOLD"

        buckets[bucket] += w
        total_weight += w

    if total_weight <= 0.0:
        return {
            "agreement_score": 0.0,
            "fragile": True,
            "status": "FRAGILE",
            "dominant_stance": "SPLIT",
            "total_weight": 0.0,
            "buckets": {k: round(v, 4) for k, v in buckets.items()},
        }

    max_weight = max(buckets.values())
    winners = [k for k, v in buckets.items() if math.isclose(v, max_weight, rel_tol=1e-9, abs_tol=1e-9)]
    dominant = winners[0] if len(winners) == 1 else "SPLIT"
    s_a = max_weight / total_weight
    fragile = s_a < 0.51

    return {
        "agreement_score": round(s_a, 4),
        "fragile": fragile,
        "status": "FRAGILE" if fragile else "ALIGNED",
        "dominant_stance": dominant,
        "total_weight": round(total_weight, 4),
        "buckets": {k: round(v, 4) for k, v in buckets.items()},
    }


def compute_new_buy_limits(rates_credit_stress: Any, macro_calendar: Any) -> Dict[str, Any]:
    """Effective cap on new-BUY size: the stricter of Amendment A-3 and the ENH_47 macro shield.

    Caps never stack multiplicatively (A-3). An UNAVAILABLE / unknown A-3 state adds no cap but
    grants no relief from the macro shield. The cap is a fraction of the normally computed size;
    it restricts new exposure only and never triggers trims or stop changes.
    """
    rcs = rates_credit_stress if isinstance(rates_credit_stress, Mapping) else {}
    state = str(rcs.get("state") or "UNAVAILABLE").upper()
    a3_cap = A3_NEW_BUY_CAPS.get(state)

    cal = macro_calendar if isinstance(macro_calendar, Mapping) else {}
    macro_cap: Optional[Decimal] = None
    if cal.get("shield_active"):
        damp = _to_decimal(cal.get("sizing_dampener"))
        if damp is not None and Decimal("0") < damp < Decimal("1"):
            macro_cap = damp

    candidates = [(cap, rule) for cap, rule in ((a3_cap, "A-3"), (macro_cap, "ENH_47")) if cap is not None]
    if candidates:
        size_cap, binding_rule = min(candidates, key=lambda pair: pair[0])
    else:
        size_cap, binding_rule = Decimal("1.00"), None
    blocked = list(A3_BLOCKED_SETUPS_ON_WARNING) if state == "WARNING" else []

    return {
        "size_cap": str(size_cap.quantize(Decimal("0.01"))),
        "binding_rule": binding_rule,
        "rates_credit_stress_state": state,
        "rates_credit_stress_cap": str(a3_cap) if a3_cap is not None else None,
        "macro_shield_cap": str(macro_cap) if macro_cap is not None else None,
        "blocked_setups": blocked,
        "unknown_inputs": ["rates_credit_stress"] if state not in ("CALM", "WATCH", "WARNING") else [],
    }


def _apply_a3_setup_blocks(signals: List[Dict[str, Any]], limits: Dict[str, Any]) -> None:
    """Amendment A-3 WARNING: marks barred setups as not permissible (in place)."""
    blocked = set(limits.get("blocked_setups") or [])
    if not blocked:
        return
    for item in signals:
        if item.get("setup") in blocked:
            item["strategy_permissible"] = False
            item["blocked_by"] = "A-3"


def _classify_watchlist_setup(row: Dict[str, Any], permissibility: Dict[str, bool]) -> Dict[str, Any]:
    sym = str(row.get("ticker") or "").strip().upper()
    valid = _is_ticker_valid_and_fresh(row)
    price = _safe_float(row.get("price"))
    vwap = _safe_float(row.get("vwap"))
    dist_vwap = _safe_float(row.get("distance_from_vwap"))
    gap_pct = _safe_float(row.get("gap_percent")) or 0.0
    rvol = _safe_float(row.get("rvol"))
    rsi = _safe_float(row.get("rsi"))
    trend = str(row.get("trend") or "FLAT").strip().upper()
    fib = row.get("fib_forecast") if isinstance(row.get("fib_forecast"), dict) else {}

    setup = "RANGE_WAIT"
    perm_key = "Mean_Reversion"
    direction = None
    if valid and (gap_pct >= 10.0 or (gap_pct >= 5.0 and (rvol or 0.0) >= 3.0)):
        setup = "EPISODIC_PIVOT"
        perm_key = "Episodic_Pivots"
        direction = "LONG"
    elif valid and trend == "UP" and vwap and price and price >= vwap:
        direction = "LONG"
        if fib.get("mode") == "EXTENSION" and (rvol or 0.0) >= RVOL_CONFIRMATION:
            setup = "MOMENTUM_BREAKOUT"
            perm_key = "Momentum_Breakouts"
        else:
            setup = "PULLBACK_CONTINUATION"
            perm_key = "Long_Pullback_Continuations"
    elif valid and ((rsi is not None and rsi < 38.0) or (dist_vwap is not None and dist_vwap <= -1.5)):
        setup = "MEAN_REVERSION"
        perm_key = "Mean_Reversion"
        direction = "LONG"
    elif valid and trend == "DOWN" and vwap and price and price <= vwap:
        # Mirror of the long pullback: a downtrend trading at or below VWAP that is not
        # oversold (oversold names were taken by the mean-reversion branch above).
        setup = "PULLBACK_CONTINUATION"
        perm_key = "Short_Pullback_Continuations"
        direction = "SHORT"

    rvol_confirmed = bool(valid and rvol is not None and rvol >= RVOL_CONFIRMATION)
    vwap_blocked = bool(valid and dist_vwap is not None and abs(dist_vwap) > VWAP_EXECUTION_BLOCK_PCT)

    return {
        "ticker": sym,
        "valid_telemetry": valid,
        "setup": setup,
        "direction": direction,
        "strategy_permissible": bool(permissibility.get(perm_key, False)),
        "rvol": round(rvol, 2) if rvol is not None else None,
        "rvol_confirmed": rvol_confirmed,
        "distance_from_vwap": round(dist_vwap, 2) if dist_vwap is not None else None,
        "vwap_execution_blocked": vwap_blocked,
        "next_resistance": _safe_float(fib.get("next_resistance")),
        "daily_peak_target": _safe_float(fib.get("daily_peak_target")),
        "fib_status": fib.get("daily_peak_status"),
    }


def _short_setup_trim(row: Dict[str, Any], permissibility: Dict[str, bool]) -> Optional[Dict[str, Any]]:
    """ENH_263: a held stock that classifies as a permitted short pullback gets a trim, since
    the account cannot sell short."""
    sig = _classify_watchlist_setup(row, permissibility)
    if sig["direction"] != "SHORT" or not sig["strategy_permissible"]:
        return None
    return {
        "rule_id": "ENH_263",
        "action": f"MANDATORY_{thresholds.ENH_263_TRIM_PCT}PCT_SHORT_SETUP_TRIM",
        "trim_pct": thresholds.ENH_263_TRIM_PCT,
        "severity": "warning",
        "detail": (
            f"Short pullback setup on a held stock (downtrend at or below VWAP, "
            f"dist_VWAP={sig['distance_from_vwap']}%); the account cannot short, so trim."
        ),
    }


# ENH_258 double-top confirmation parameters (Peak 1 -> pullback valley -> Peak 2 retest)
DOUBLE_TOP_MIN_SEPARATION_SEC = 15 * 60  # 15 minutes between Peak 1 and Peak 2
DOUBLE_TOP_MIN_PULLBACK_PCT = 1.5        # >= 1.5% pullback below Peak 1 required
DOUBLE_TOP_RETEST_FLOOR = 1.0 - thresholds.ENH_258_RETEST_WITHIN_PCT / 100.0  # Peak 2 within 0.5% below Peak 1
DOUBLE_TOP_BREAKOUT_BUFFER = 1.005       # > 0.5% above Peak 1 resets to a fresh high


class AnalyticsEngine:
    """Stateful intraday tracker & deterministic rule/sizer evaluator."""

    def __init__(self):
        self._lock = threading.RLock()
        self._session_date: Optional[str] = None
        self._ticker_state: Dict[str, Dict[str, Any]] = {}

    def _ensure_session_date(self, ny_dt: datetime) -> None:
        day_str = ny_dt.strftime("%Y-%m-%d")
        if self._session_date != day_str:
            self._session_date = day_str
            self._ticker_state.clear()

    def record_tick(
        self,
        tickers: List[Dict[str, Any]],
        market_status: str = "UNKNOWN",
        ny_dt: Optional[datetime] = None,
    ) -> None:
        tickers = _thaw(tickers)
        if not isinstance(tickers, list):
            return
        now_ny = ny_dt or datetime.now(NY_TZ)
        now_ts = now_ny.timestamp()
        status_upper = str(market_status or "UNKNOWN").upper()

        with self._lock:
            self._ensure_session_date(now_ny)
            for row in tickers:
                if not _is_ticker_valid_and_fresh(row):
                    continue
                sym = str(row.get("ticker") or "").strip().upper()
                if not sym:
                    continue
                st = self._ticker_state.setdefault(
                    sym,
                    {
                        "gamma_history": [],
                        "gamma_whiplash_lock": False,
                        "gamma_flicker_overbought": False,
                        "rsi_gt_75_since_ts": None,
                        "rsi_overbought_minutes": 0.0,
                        "rvol_window": [],
                        "rvol_decelerating_3x": False,
                        "rvol_contracting_2x": False,
                        "dt_peak_price": None,
                        "dt_peak_ts": None,
                        "dt_valley_price": None,
                        "dt_pullback_confirmed": False,
                        "double_top_retest": False,
                    },
                )

                # ENH_17_B: Track intraday dealer posture flips (LONG_GAMMA -> SHORT_GAMMA -> LONG_GAMMA)
                posture = str(row.get("dealer_posture") or "").strip().upper()
                if posture in ("LONG_GAMMA", "SHORT_GAMMA"):
                    hist = st["gamma_history"]
                    if not hist or hist[-1] != posture:
                        hist.append(posture)
                        if len(hist) >= 3 and hist[-3:] == ["LONG_GAMMA", "SHORT_GAMMA", "LONG_GAMMA"]:
                            st["gamma_whiplash_lock"] = True

                # MANDATE_38 & ENH_111: Overbought RSI > 75 timer & gamma flicker stop tighten
                rsi = _safe_float(row.get("rsi"))
                if rsi is not None and rsi > thresholds.MANDATE_38_RSI:
                    if st["rsi_gt_75_since_ts"] is None:
                        st["rsi_gt_75_since_ts"] = now_ts
                    st["rsi_overbought_minutes"] = max(0.0, (now_ts - float(st["rsi_gt_75_since_ts"])) / 60.0)
                elif rsi is not None:
                    st["rsi_gt_75_since_ts"] = None
                    st["rsi_overbought_minutes"] = 0.0
                if rsi is not None and rsi > thresholds.ENH_111_RSI and (
                    posture == "SHORT_GAMMA" or ("SHORT_GAMMA" in st["gamma_history"])
                ):
                    st["gamma_flicker_overbought"] = True

                # ENH_253: Track 3 consecutive decelerating rVol reads during OPEN
                rvol = _safe_float(row.get("rvol"))
                if status_upper == "OPEN" and rvol is not None and rvol > 0:
                    win = st["rvol_window"]
                    if not win or abs(win[-1] - rvol) >= 1e-4:
                        win.append(rvol)
                        if len(win) > 3:
                            del win[:-3]
                    # ENH_253: rVol decelerating from > 3.0 to < 1.50 across 3 consecutive turns
                    if len(win) == 3 and win[0] > win[1] > win[2] and win[0] > thresholds.ENH_253_RVOL_START and win[2] < thresholds.ENH_253_RVOL_END:
                        st["rvol_decelerating_3x"] = True
                    else:
                        st["rvol_decelerating_3x"] = False
                    # ENH_258: rVol contracts across two consecutive turns (no starting level)
                    st["rvol_contracting_2x"] = len(win) == 3 and win[0] > win[1] > win[2]

                # ENH_258: Genuine double-top state machine (Peak 1 -> >=1.5% pullback -> Peak 2 after >=15m)
                price = _safe_float(row.get("price"))
                fib = row.get("fib_forecast") if isinstance(row.get("fib_forecast"), dict) else {}
                hod = _safe_float(fib.get("pB")) or 0.0
                if status_upper == "OPEN" and price is not None and price > 0:
                    peak = st.get("dt_peak_price")
                    if peak is None or peak <= 0:
                        init_peak = max(price, hod) if hod > 0 else price
                        st["dt_peak_price"] = init_peak
                        st["dt_peak_ts"] = now_ts
                        st["dt_valley_price"] = price
                        st["dt_pullback_confirmed"] = price <= init_peak * (1.0 - DOUBLE_TOP_MIN_PULLBACK_PCT / 100.0)
                        st["double_top_retest"] = False
                    else:
                        pullback_confirmed = bool(st.get("dt_pullback_confirmed", False))
                        # Breakout above Peak 1 (>+0.5%) or new high before any pullback resets Peak 1
                        if price > peak * DOUBLE_TOP_BREAKOUT_BUFFER or (not pullback_confirmed and price > peak):
                            st["dt_peak_price"] = max(price, hod) if hod > 0 else price
                            st["dt_peak_ts"] = now_ts
                            st["dt_valley_price"] = price
                            st["dt_pullback_confirmed"] = False
                            st["double_top_retest"] = False
                        else:
                            valley = st.get("dt_valley_price")
                            if valley is None or price < valley:
                                st["dt_valley_price"] = price
                                valley = price
                            if valley <= peak * (1.0 - DOUBLE_TOP_MIN_PULLBACK_PCT / 100.0):
                                st["dt_pullback_confirmed"] = True
                                pullback_confirmed = True
                            elapsed = now_ts - float(st.get("dt_peak_ts") or now_ts)
                            st["double_top_retest"] = (
                                pullback_confirmed
                                and elapsed >= DOUBLE_TOP_MIN_SEPARATION_SEC
                                and (peak * DOUBLE_TOP_RETEST_FLOOR <= price <= peak * DOUBLE_TOP_BREAKOUT_BUFFER)
                            )
                else:
                    st["double_top_retest"] = False

    def _get_tracker_snapshot(self, sym: str) -> Dict[str, Any]:
        with self._lock:
            st = self._ticker_state.get(sym, {})
            return {
                "gamma_whiplash_lock": bool(st.get("gamma_whiplash_lock", False)),
                "gamma_flicker_overbought": bool(st.get("gamma_flicker_overbought", False)),
                "rsi_overbought_minutes": round(float(st.get("rsi_overbought_minutes", 0.0)), 1),
                "rvol_decelerating_3x": bool(st.get("rvol_decelerating_3x", False)),
                "rvol_contracting_2x": bool(st.get("rvol_contracting_2x", False)),
                "double_top_retest": bool(st.get("double_top_retest", False)),
                "dt_peak_price": st.get("dt_peak_price"),
                "dt_valley_price": st.get("dt_valley_price"),
            }

    @staticmethod
    def _evaluate_global_vetoes(regime: Dict[str, Any]) -> List[Dict[str, Any]]:
        vetoes: List[Dict[str, Any]] = []
        vix = regime.get("vix")
        vvix = regime.get("vvix")
        ief_chg = regime.get("ief_chg_pct")
        spy_posture = regime.get("spy_dealer_posture", "NEUTRAL")
        spy_gex = regime.get("spy_net_gex")

        if (vix is not None and vix > VIX_NEW_RISK_VETO) or (vvix is not None and vvix > VVIX_NEW_RISK_VETO):
            vetoes.append({
                "rule_id": "ENH_72",
                "action": "VETO_NEW_RISK",
                "reason": f"Volatility barrier breached (VIX={vix}, VVIX={vvix}); new non-hedge risk vetoed (ENH_57 exempts clinical biotechs).",
            })
        if spy_posture == "SHORT_GAMMA" or (spy_gex is not None and spy_gex < 0):
            vetoes.append({
                "rule_id": "MANDATE_48",
                "action": "FREEZE_NEW_CAPITAL",
                "reason": "SPY net GEX is SHORT_GAMMA; freeze unexempt capital deployment and scale defensive entries -25%.",
            })
        if ief_chg is not None and ief_chg < IEF_YIELD_ALERT:
            vetoes.append({
                "rule_id": "IEF_YIELD_ALERT",
                "action": "YIELDS_RISING_RISK",
                "reason": f"IEF down {ief_chg:.2f}% (< -0.15%); rising yields headwind active.",
            })
        return vetoes

    @staticmethod
    def _evaluate_position_mandates(
        row: Dict[str, Any],
        tracker: Dict[str, Any],
        regime: Dict[str, Any],
        market_status: str,
        ny_dt: datetime,
    ) -> List[Dict[str, Any]]:
        if not _is_ticker_valid_and_fresh(row):
            return []

        mandates: List[Dict[str, Any]] = []
        status_upper = str(market_status or "UNKNOWN").upper()
        spy_short_gamma = regime.get("spy_dealer_posture") == "SHORT_GAMMA" or (
            regime.get("spy_net_gex") is not None and regime["spy_net_gex"] < 0
        )

        price = float(row["price"])
        vwap = _safe_float(row.get("vwap")) or 0.0
        dist_vwap = _safe_float(row.get("distance_from_vwap"))
        if dist_vwap is None and vwap > 0:
            dist_vwap = ((price - vwap) / vwap) * 100.0
        chg_pct = _safe_float(row.get("session_change_pct")) or 0.0
        gap_pct = _safe_float(row.get("gap_percent")) or 0.0
        rsi = _safe_float(row.get("rsi")) or 50.0
        rvol = _safe_float(row.get("rvol")) or 1.0
        trend = str(row.get("trend") or "FLAT").strip().upper()
        trend_score = _safe_float(row.get("trend_score")) or 0.0
        score = _safe_float(row.get("score")) or 0.0
        posture = str(row.get("dealer_posture") or "NEUTRAL").strip().upper()
        ssr_active = bool(row.get("ssr_active")) or chg_pct <= thresholds.SSR_DROP_PCT

        fib = row.get("fib_forecast") if isinstance(row.get("fib_forecast"), dict) else {}
        hod = _safe_float(fib.get("pB")) or 0.0

        hhmm = ny_dt.hour * 100 + ny_dt.minute

        if ssr_active:
            mandates.append({
                "rule_id": "ENH_16_E",
                "action": "LONG_GAMMA_SHIELD_INVALIDATED",
                "severity": "critical",
                "detail": "SEC Rule 201 SSR active / <= -10% drop; LONG_GAMMA shield overridden.",
            })
        elif chg_pct <= thresholds.MANDATE_54_DRAWDOWN_PCT:
            mandates.append({
                "rule_id": "MANDATE_54",
                "action": "MANDATORY_50PCT_TRIM",
                "trim_pct": 50,
                "severity": "critical",
                "detail": f"Intraday drawdown {chg_pct:.2f}% <= -8.0% pre-SSR floor.",
            })

        if status_upper == "PRE-MARKET":
            gap_thresh = thresholds.ENH_16_F_SHORT_GAMMA_GAP_PCT if spy_short_gamma else thresholds.ENH_16_F_GAP_PCT
            if gap_pct <= gap_thresh and (trend_score < 0 or score < 0):
                mandates.append({
                    "rule_id": "ENH_16_F",
                    "action": "MANDATORY_50PCT_TRIM",
                    "trim_pct": 50,
                    "severity": "critical",
                    "detail": f"Pre-market gap {gap_pct:.2f}% <= {gap_thresh:.2f}% with negative trend/score.",
                })
            if chg_pct <= thresholds.ENH_115_DROP_PCT and posture == "SHORT_GAMMA":
                mandates.append({
                    "rule_id": "ENH_115",
                    "action": "ADVISE_25PCT_OPEN_TRIM",
                    "trim_pct": 25,
                    "severity": "warning",
                    "detail": f"Pre-market drop {chg_pct:.2f}% <= -4.0% under SHORT_GAMMA.",
                })

        if status_upper == "OPEN":
            if spy_short_gamma and vwap > 0 and dist_vwap is not None and dist_vwap <= thresholds.MANDATE_52_VWAP_BREACH_PCT:
                mandates.append({
                    "rule_id": "MANDATE_52",
                    "action": "MANDATORY_25PCT_SWEEP_TRIM",
                    "trim_pct": 25,
                    "severity": "critical",
                    "detail": f"SPY SHORT_GAMMA and price {dist_vwap:.2f}% below VWAP (<= -2.0%); sweeping limit -0.5% required.",
                })

            if hhmm < thresholds.MANDATE_47_SHIELD_END_HHMM and vwap > 0 and price < vwap:
                if rvol >= thresholds.MANDATE_47_OVERRIDE_RVOL and trend == "DOWN":
                    mandates.append({
                        "rule_id": "MANDATE_43",
                        "action": "VOLUME_OVERRIDE_25_50PCT_TRIM",
                        "trim_pct": 25,
                        "severity": "critical",
                        "detail": f"Pre-10:30 ET VWAP breakdown with rVol {rvol:.2f}x >= 3.0x overrides whipsaw shield.",
                    })
                else:
                    mandates.append({
                        "rule_id": "MANDATE_47",
                        "action": "OPENING_WHIPSAW_SHIELD_ACTIVE",
                        "severity": "info",
                        "detail": "Pre-10:30 ET sub-VWAP whipsaw shield active unless 15m confirmed or rVol >= 3.0x.",
                    })
            elif hhmm >= thresholds.ENH_249_START_HHMM and spy_short_gamma and vwap > 0 and price < vwap and trend == "DOWN":
                mandates.append({
                    "rule_id": "ENH_249",
                    "action": "MANDATORY_25PCT_TRIM",
                    "trim_pct": 25,
                    "severity": "warning",
                    "detail": "Post-10:30 ET sub-VWAP downtrend under SPY SHORT_GAMMA.",
                })

            if (thresholds.MANDATE_50_START_HHMM <= hhmm < thresholds.MANDATE_50_END_HHMM and spy_short_gamma and vwap > 0
                    and dist_vwap is not None and dist_vwap <= thresholds.MANDATE_50_SUB_VWAP_PCT and rvol < thresholds.MANDATE_50_RVOL):
                mandates.append({
                    "rule_id": "MANDATE_50",
                    "action": "MANDATORY_25PCT_MIDDAY_TRIM",
                    "trim_pct": 25,
                    "severity": "warning",
                    "detail": f"Midday sub-VWAP ({dist_vwap:.2f}%) with contracting volume (rVol {rvol:.2f}x < {thresholds.MANDATE_50_RVOL:.2f}).",
                })

            if tracker.get("double_top_retest") and (rvol < thresholds.ENH_258_RVOL or tracker.get("rvol_contracting_2x")):
                dt_peak = _safe_float(tracker.get("dt_peak_price")) or hod
                dt_valley = _safe_float(tracker.get("dt_valley_price"))
                valley_note = (
                    f"; valley ${dt_valley:.2f}, {((dt_valley - dt_peak) / dt_peak) * 100.0:.1f}%"
                    if dt_peak and dt_valley is not None and dt_peak > 0
                    else ""
                )
                mandates.append({
                    "rule_id": "ENH_258",
                    "action": "MANDATORY_10_15PCT_DOUBLE_TOP_TRIM",
                    "trim_pct": 15,
                    "severity": "warning",
                    "detail": f"Double-top retest within {thresholds.ENH_258_RETEST_WITHIN_PCT:g}% of Peak 1 (${dt_peak:.2f}{valley_note}) with weak/decelerating rVol ({rvol:.2f}x).",
                })

        if tracker.get("rsi_overbought_minutes", 0.0) >= thresholds.MANDATE_38_HOURS * 60.0:
            mandates.append({
                "rule_id": "MANDATE_38",
                "action": "MANDATORY_15PCT_TIMER_TRIM",
                "trim_pct": 15,
                "severity": "warning",
                "detail": f"RSI > {thresholds.MANDATE_38_RSI:g} sustained for {tracker['rsi_overbought_minutes']:.0f}m (>= {thresholds.MANDATE_38_HOURS * 60:g}m timer).",
            })

        if dist_vwap is not None and dist_vwap > thresholds.MANDATE_40_VWAP_EXTENSION_PCT and rsi > thresholds.MANDATE_40_RSI:
            mandates.append({
                "rule_id": "MANDATE_40",
                "action": "MANDATORY_15PCT_SWEEP_TRIM",
                "trim_pct": 15,
                "severity": "critical",
                "detail": f"Parabolic +{dist_vwap:.2f}% VWAP extension with RSI {rsi:.1f} > {thresholds.MANDATE_40_RSI:g}.",
            })

        if tracker.get("gamma_whiplash_lock"):
            mandates.append({
                "rule_id": "ENH_17_B",
                "action": "GAMMA_WHIPLASH_LOCK",
                "severity": "warning",
                "detail": "Intraday LONG->SHORT->LONG gamma flip detected; GEX dampening untrusted until next close.",
            })

        if tracker.get("gamma_flicker_overbought"):
            mandates.append({
                "rule_id": "ENH_111",
                "action": "STOP_TIGHTEN_50PCT",
                "severity": "warning",
                "detail": f"RSI > {thresholds.ENH_111_RSI:g} overlapped SHORT_GAMMA intraday; tighten trailing stop by 50%.",
            })

        return mandates

    def evaluate(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Builds a compact deterministic analytics bundle for DATA_PACKET & /api/analytics."""
        live_state, ssot, fx_info = _thaw(live_state), _thaw(ssot), _thaw(fx_info)
        now_ny = ny_dt or datetime.now(NY_TZ)
        tickers = live_state.get("tickers", []) if isinstance(live_state, dict) else []
        market_status = str(live_state.get("status") or "UNKNOWN").upper() if isinstance(live_state, dict) else "UNKNOWN"

        by_sym: Dict[str, Dict[str, Any]] = {
            str(t.get("ticker") or "").strip().upper(): t
            for t in (tickers or [])
            if isinstance(t, dict) and t.get("ticker")
        }

        regime = classify_regime(tickers, market_status=market_status)
        global_vetoes = self._evaluate_global_vetoes(regime)

        ms = ssot.get("mutable_state", ssot) if isinstance(ssot, dict) and isinstance(ssot.get("mutable_state"), dict) else (ssot if isinstance(ssot, dict) else {})
        portfolio_rows = ms.get("portfolio_snapshot", []) if isinstance(ms, dict) else []
        watched_raw = ms.get("watched_tickers", []) if isinstance(ms, dict) else []

        eurusd_rate = _fx_rate_from(fx_info)

        permissibility = regime["strategy_permissibility"]
        held_symbols = set()
        positions_out: List[Dict[str, Any]] = []
        for pos in (portfolio_rows or []):
            if not isinstance(pos, dict):
                continue
            sym = str(pos.get("ticker") or "").strip().upper()
            if not sym:
                continue
            shares_d = _to_decimal(pos.get("shares")) or Decimal("0")
            if shares_d <= Decimal("0"):
                continue
            held_symbols.add(sym)
            row = by_sym.get(sym, {})
            valid = _is_ticker_valid_and_fresh(row)
            sizing = compute_position_tranches(
                ticker=sym,
                shares_raw=pos.get("shares"),
                wac_raw=pos.get("wac"),
                price_raw=row.get("price") if valid else None,
                prev_close_raw=row.get("regular_close"),
                eurusd_rate_raw=eurusd_rate,
            )
            tracker = self._get_tracker_snapshot(sym)
            mandates = self._evaluate_position_mandates(row, tracker, regime, market_status, now_ny)
            # ENH_263 runs like the other intraday trims: regular hours only, never inside the
            # MANDATE_47 opening shield, and only when no other trim has fired on this stock.
            if (
                market_status == "OPEN"
                and now_ny.hour * 100 + now_ny.minute >= thresholds.MANDATE_47_SHIELD_END_HHMM
                and not any(isinstance(m, dict) and m.get("trim_pct") is not None for m in mandates)
            ):
                short_trim = _short_setup_trim(row, permissibility)
                if short_trim:
                    mandates.append(short_trim)
            sizing["valid_telemetry"] = valid
            sizing["valuation"] = _position_valuation(sym, pos, row, sizing, valid, eurusd_rate)
            sizing["triggered_mandates"] = mandates
            sizing["tracker"] = tracker
            sizing["dealer_posture"] = str(row.get("dealer_posture") or "NEUTRAL").strip().upper()
            sizing["session_change_pct"] = _safe_float(row.get("session_change_pct"))
            sizing["vwap"] = _safe_float(row.get("vwap"))
            positions_out.append(sizing)

        watchlist_out: List[Dict[str, Any]] = []
        for w in (watched_raw or []):
            wsym = str(w).strip().upper()
            if not wsym or wsym in held_symbols:
                continue
            row = by_sym.get(wsym)
            if row:
                sig = _classify_watchlist_setup(row, permissibility)
                if sig["direction"] == "SHORT":
                    # ENH_263: the account cannot sell short, so a short setup on a stock that
                    # is not held is never an entry.
                    sig["strategy_permissible"] = False
                    sig["blocked_by"] = "ENH_263"
                watchlist_out.append(sig)

        macro_cal = get_macro_calendar_status(now_ny=now_ny)
        new_buy_limits = compute_new_buy_limits(bond_stress.safe_council_summary(), macro_cal)
        _apply_a3_setup_blocks(watchlist_out, new_buy_limits)

        colab_vol_surface = {
            "loaded": False,
            "fresh": False,
            "stale": True,
            "age_hours": None,
            "generated_at_utc": None,
            "tickers": {},
        }
        try:
            vs_data = load_colab_artifact("vol_surface")
            vs_status = get_artifact_status("vol_surface")
            vs_tickers = (vs_data or {}).get("tickers", {}) if isinstance(vs_data, dict) else {}
            if isinstance(vs_data, dict) and vs_tickers:
                freshness = (vs_status or {}).get("freshness", {}) if isinstance(vs_status, dict) else {}
                gen_at = vs_data.get("generated_at_utc")
                is_stale = bool(freshness.get("stale", True))
                colab_vol_surface = {
                    "loaded": True,
                    "fresh": bool(freshness.get("fresh", False)),
                    "stale": is_stale,
                    "age_hours": freshness.get("age_hours"),
                    "generated_at_utc": gen_at,
                    "tickers": {
                        sym: {**entry, "stale": is_stale, "as_of_utc": gen_at}
                        for sym, entry in vs_tickers.items()
                        if isinstance(entry, dict)
                    },
                }
        except Exception:
            pass

        colab_sec_nlp = {
            "loaded": False,
            "fresh": False,
            "stale": True,
            "age_hours": None,
            "generated_at_utc": None,
            "model_used": None,
            "tickers": {},
        }
        try:
            nlp_data = load_colab_artifact("sec_nlp")
            nlp_status = get_artifact_status("sec_nlp")
            nlp_tickers = (nlp_data or {}).get("tickers", {}) if isinstance(nlp_data, dict) else {}
            if isinstance(nlp_data, dict) and nlp_tickers:
                freshness = (nlp_status or {}).get("freshness", {}) if isinstance(nlp_status, dict) else {}
                gen_at = nlp_data.get("generated_at_utc")
                model_used = nlp_data.get("model_used")
                is_stale = bool(freshness.get("stale", True))
                colab_sec_nlp = {
                    "loaded": True,
                    "fresh": bool(freshness.get("fresh", False)),
                    "stale": is_stale,
                    "age_hours": freshness.get("age_hours"),
                    "generated_at_utc": gen_at,
                    "model_used": model_used,
                    "tickers": annotate_sec_nlp_tickers(
                        {
                            sym: {**entry, "stale": is_stale, "as_of_utc": gen_at, "model_used": model_used}
                            for sym, entry in nlp_tickers.items()
                            if isinstance(entry, dict)
                        },
                        gen_at,
                    ),
                }
        except Exception:
            pass

        colab_tail_risk = {
            "loaded": False,
            "fresh": False,
            "stale": True,
            "age_hours": None,
            "generated_at_utc": None,
            "device_used": None,
            "n_paths": None,
            "portfolio": {},
            "tickers": {},
        }
        try:
            tr_data = load_colab_artifact("tail_risk")
            tr_status = get_artifact_status("tail_risk")
            tr_tickers = (tr_data or {}).get("tickers", {}) if isinstance(tr_data, dict) else {}
            if isinstance(tr_data, dict) and tr_tickers:
                freshness = (tr_status or {}).get("freshness", {}) if isinstance(tr_status, dict) else {}
                gen_at = tr_data.get("generated_at_utc")
                is_stale = bool(freshness.get("stale", True))
                colab_tail_risk = {
                    "loaded": True,
                    "fresh": bool(freshness.get("fresh", False)),
                    "stale": is_stale,
                    "age_hours": freshness.get("age_hours"),
                    "generated_at_utc": gen_at,
                    "device_used": tr_data.get("device_used"),
                    "n_paths": tr_data.get("n_paths"),
                    "portfolio": dict(tr_data.get("portfolio") or {}),
                    "tickers": {
                        sym: {**entry, "stale": is_stale, "as_of_utc": gen_at}
                        for sym, entry in tr_tickers.items()
                        if isinstance(entry, dict)
                    },
                }
        except Exception:
            pass

        colab_news_digest = {
            "loaded": False,
            "fresh": False,
            "stale": True,
            "age_hours": None,
            "generated_at_utc": None,
            "model_used": None,
            "universe_size": 0,
            "matched_tickers": 0,
        }
        nd_lookup: Dict[str, Dict[str, Any]] = {}
        try:
            nd_data = load_colab_artifact("news_digest")
            nd_status = get_artifact_status("news_digest")
            nd_tickers = (nd_data or {}).get("tickers", {}) if isinstance(nd_data, dict) else {}
            if isinstance(nd_data, dict) and nd_tickers:
                freshness = (nd_status or {}).get("freshness", {}) if isinstance(nd_status, dict) else {}
                gen_at = nd_data.get("generated_at_utc")
                is_stale = bool(freshness.get("stale", True))
                focus_syms = held_symbols | {
                    str(w.get("ticker") or "").strip().upper()
                    for w in watchlist_out
                    if isinstance(w, dict) and w.get("ticker")
                }
                for sym in focus_syms:
                    entry = nd_tickers.get(sym)
                    if not isinstance(entry, dict):
                        continue
                    row: Dict[str, Any] = {
                        "stale": is_stale,
                        "as_of_utc": gen_at,
                    }
                    for fk in (
                        "sentiment_score",
                        "finbert_sentiment",
                        "catalyst_type",
                        "earnings_call_tone",
                        "one_line_summary",
                        "llm_reviewed",
                    ):
                        if fk in entry and entry[fk] is not None:
                            row[fk] = entry[fk]
                    nd_lookup[sym] = row
                colab_news_digest = {
                    "loaded": True,
                    "fresh": bool(freshness.get("fresh", False)),
                    "stale": is_stale,
                    "age_hours": freshness.get("age_hours"),
                    "generated_at_utc": gen_at,
                    "model_used": nd_data.get("model_used"),
                    "universe_size": int(nd_data.get("universe_size") or len(nd_tickers)),
                    "matched_tickers": len(nd_lookup),
                }
        except Exception:
            pass

        colab_regime_hmm = {
            "loaded": False,
            "fresh": False,
            "stale": True,
            "age_hours": None,
            "generated_at_utc": None,
        }
        try:
            hmm_data = load_colab_artifact("regime_hmm")
            hmm_status = get_artifact_status("regime_hmm")
            if isinstance(hmm_data, dict) and hmm_data.get("current_state"):
                freshness = (hmm_status or {}).get("freshness", {}) if isinstance(hmm_status, dict) else {}
                colab_regime_hmm = {
                    "loaded": True,
                    "fresh": bool(freshness.get("fresh", False)),
                    "stale": bool(freshness.get("stale", True)),
                    "age_hours": freshness.get("age_hours"),
                    "generated_at_utc": hmm_data.get("generated_at_utc"),
                    "advisory_only": True,
                    "device_used": hmm_data.get("device_used"),
                    "current_state": hmm_data.get("current_state"),
                    "state_probs": dict(hmm_data.get("state_probs") or {}),
                    "p_stress_or_crisis_5d_pct": hmm_data.get("p_stress_or_crisis_5d_pct"),
                    "p_regime_shift_5d_pct": hmm_data.get("p_regime_shift_5d_pct"),
                    "avg_corr_20d": hmm_data.get("avg_corr_20d"),
                    "corr_zscore": hmm_data.get("corr_zscore"),
                    "correlation_spike_warning": bool(hmm_data.get("correlation_spike_warning")),
                    "stress_early_warning": bool(hmm_data.get("stress_early_warning")),
                }
        except Exception:
            pass

        vs_lookup = colab_vol_surface["tickers"]
        nlp_lookup = colab_sec_nlp["tickers"]
        tr_lookup = colab_tail_risk["tickers"]
        for pos_item in positions_out:
            sym = pos_item.get("ticker")
            if sym and sym in vs_lookup:
                pos_item["vol_surface"] = dict(vs_lookup[sym])
            if sym and sym in nlp_lookup:
                pos_item["sec_nlp"] = dict(nlp_lookup[sym])
            if sym and sym in tr_lookup:
                pos_item["tail_risk"] = dict(tr_lookup[sym])
            if sym and sym in nd_lookup:
                pos_item["news_digest"] = dict(nd_lookup[sym])
        for wl_item in watchlist_out:
            sym = wl_item.get("ticker")
            if sym and sym in vs_lookup:
                wl_item["vol_surface"] = dict(vs_lookup[sym])
            if sym and sym in nlp_lookup:
                wl_item["sec_nlp"] = dict(nlp_lookup[sym])
            if sym and sym in nd_lookup:
                wl_item["news_digest"] = dict(nd_lookup[sym])

        return {
            "as_of_ny": now_ny.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "friction_hurdles": {
                **round_trip_costs(),
                "eur_omxh_round_trip_pct": EUR_OMXH_ROUND_TRIP_PCT,
            },
            "regime": regime,
            "macro_calendar": macro_cal,
            "global_vetoes": global_vetoes,
            "new_buy_limits": new_buy_limits,
            "positions": positions_out,
            "watchlist_signals": watchlist_out,
            "colab_vol_surface": colab_vol_surface,
            "colab_sec_nlp": colab_sec_nlp,
            "colab_tail_risk": colab_tail_risk,
            "colab_news_digest": colab_news_digest,
            "colab_regime_hmm": colab_regime_hmm,
        }

    def format_regime_engine_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/regime_engine.md."""
        bundle = self.evaluate(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)
        reg = bundle["regime"]
        payload = {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "Volatility_State": reg["volatility_state"],
            "Volatility_Regime": reg["volatility_regime"],
            "Strategy_Permissibility": reg["strategy_permissibility"],
            "VIX": reg["vix"],
            "VVIX": reg["vvix"],
            "SPY_Dealer_Posture": reg["spy_dealer_posture"],
            "SPY_Net_GEX": reg["spy_net_gex"],
            "Global_Vetoes": bundle["global_vetoes"],
            "New_Buy_Limits": bundle["new_buy_limits"],
            "Rationale": reg["rationale"],
        }
        return json.dumps(payload, indent=2)

    def format_gex_engine_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/gex_engine.md."""
        live_state, ssot = _thaw(live_state), _thaw(ssot)
        bundle = self.evaluate(live_state, ssot=ssot, ny_dt=ny_dt)
        tickers = live_state.get("tickers", []) if isinstance(live_state, dict) else []
        gex_rows: List[Dict[str, Any]] = []
        vs_lookup = (bundle.get("colab_vol_surface") or {}).get("tickers", {})
        for item in (tickers or []):
            if not isinstance(item, dict) or not item.get("ticker"):
                continue
            sym = str(item["ticker"]).strip().upper()
            tracker = self._get_tracker_snapshot(sym)
            chg_pct = _safe_float(item.get("session_change_pct")) or 0.0
            ssr_override = bool(item.get("ssr_active")) or chg_pct <= thresholds.SSR_DROP_PCT
            gex_entry = {
                "ticker": sym,
                "dealer_posture": str(item.get("dealer_posture") or "NEUTRAL").upper(),
                "net_gex_total": _safe_float(item.get("net_gex_total")),
                "gamma_flip_price": _safe_float(item.get("gamma_flip_price")),
                "flip_proximity_percent": _safe_float(item.get("flip_proximity_percent")),
                "ssr_override": ssr_override,
                "gamma_whiplash_lock": tracker["gamma_whiplash_lock"],
                "gamma_flicker_overbought": tracker["gamma_flicker_overbought"],
            }
            if sym in vs_lookup:
                gex_entry["vol_surface"] = dict(vs_lookup[sym])
            gex_rows.append(gex_entry)
        payload = {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "spy_dealer_posture": bundle["regime"]["spy_dealer_posture"],
            "spy_short_gamma": bundle["regime"]["spy_dealer_posture"] == "SHORT_GAMMA",
            "global_vetoes": bundle["global_vetoes"],
            "tickers": gex_rows,
        }
        return json.dumps(payload, indent=2)

    def format_technical_validator_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/technical_validator.md."""
        bundle = self.evaluate(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)
        payload = {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "friction_hurdles": bundle["friction_hurdles"],
            "global_vetoes": bundle["global_vetoes"],
            "new_buy_limits": bundle["new_buy_limits"],
            "positions": bundle["positions"],
            "watchlist_signals": bundle["watchlist_signals"],
        }
        return json.dumps(payload, indent=2)

    def format_rule_enforcer_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
        sec_fetcher: Optional[Any] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/rule_enforcer_engine.md."""
        bundle = self.evaluate(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)

        sec_dilution_vetoes: List[Dict[str, Any]] = []
        if callable(sec_fetcher):
            macro_skip = {"SPY", "QQQ", "IWM", "DIA", "VIXY", "IEF", "UUP", "GDX"}
            candidate_syms: List[str] = []
            seen = set()
            for item in bundle["positions"] + bundle["watchlist_signals"]:
                sym = str(item.get("ticker") or "").strip().upper()
                if not sym or sym.startswith("^") or sym in macro_skip or sym in seen:
                    continue
                seen.add(sym)
                candidate_syms.append(sym)
                if len(candidate_syms) >= 10:
                    break

            for sym in candidate_syms:
                try:
                    sec_res = sec_fetcher(sym)
                except Exception:
                    continue
                if not isinstance(sec_res, dict) or not sec_res.get("dilution_warning_72h"):
                    continue
                filings = sec_res.get("filings") if isinstance(sec_res.get("filings"), list) else []
                dil_filing = next((f for f in filings if isinstance(f, dict) and f.get("is_dilution_form")), None)
                sec_dilution_vetoes.append({
                    "ticker": sym,
                    "rule_id": "ENH_117",
                    "action": "VETO_NEW_LONGS_72H_DILUTION",
                    "severity": "critical",
                    "form": sec_res.get("latest_dilution_form") or (dil_filing.get("form") if dil_filing else "DILUTION"),
                    "filing_date": sec_res.get("latest_dilution_date") or (dil_filing.get("filing_date") if dil_filing else None),
                    "url": dil_filing.get("url") if dil_filing else None,
                })

        has_trim_mandate = any(
            isinstance(m, dict) and m.get("trim_pct") is not None
            for p in bundle["positions"]
            for m in (p.get("triggered_mandates") or [])
        )
        if has_trim_mandate:
            verdict = "TRIM_REQUIRED"
        elif bundle["global_vetoes"] or sec_dilution_vetoes:
            verdict = "VETO"
        else:
            verdict = "CLEAR"

        payload = {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "verdict": verdict,
            "has_global_vetoes": bool(bundle["global_vetoes"]),
            "has_sec_dilution_vetoes": bool(sec_dilution_vetoes),
            "friction_hurdles": bundle["friction_hurdles"],
            "global_vetoes": bundle["global_vetoes"],
            "new_buy_limits": bundle["new_buy_limits"],
            "sec_dilution_vetoes": sec_dilution_vetoes,
            "positions": bundle["positions"],
        }
        return json.dumps(payload, indent=2)

    def format_strategy_engine_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/strategy_engine.md."""
        live_state, ssot, fx_info = _thaw(live_state), _thaw(ssot), _thaw(fx_info)
        bundle = self.evaluate(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)
        reg = bundle["regime"]
        permissibility = reg["strategy_permissibility"]
        tickers = live_state.get("tickers", []) if isinstance(live_state, dict) else []
        by_sym: Dict[str, Dict[str, Any]] = {
            str(t.get("ticker") or "").strip().upper(): t
            for t in (tickers or [])
            if isinstance(t, dict) and t.get("ticker")
        }

        held = {
            str(p.get("ticker") or "").strip().upper() for p in bundle["positions"] if isinstance(p, dict)
        }
        target_syms: List[str] = []
        seen = set()
        for entry in bundle["positions"] + bundle["watchlist_signals"]:
            sym = str(entry.get("ticker") or "").strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                target_syms.append(sym)

        setups: List[Dict[str, Any]] = []
        for sym in target_syms:
            row = by_sym.get(sym, {"ticker": sym})
            sig = _classify_watchlist_setup(row, permissibility)
            target_setup = "UNKNOWN" if sig["setup"] == "RANGE_WAIT" else sig["setup"]
            if not sig["valid_telemetry"] or target_setup == "UNKNOWN":
                status = "INVALID_SETUP"
            elif sig["direction"] == "SHORT" and sym not in held:
                status = "NO_SHORTING"
            elif sig["direction"] == "SHORT" and sig["strategy_permissible"]:
                status = "TRIM_SIGNAL"
            elif sig["strategy_permissible"]:
                status = "PERMITTED"
            else:
                status = "BLOCKED_BY_REGIME"
            justification = (
                f"Setup={target_setup}, Direction={sig['direction'] or 'NONE'}, rVol={sig['rvol']}x, dist_VWAP={sig['distance_from_vwap']}%, "
                f"Regime={reg['volatility_state']}."
            )
            setups.append({
                "Ticker": sym,
                "Target_Setup": target_setup,
                "Direction": sig["direction"] if target_setup != "UNKNOWN" and sig["direction"] else "NONE",
                "Strategy_Status": status,
                "Setup_Justification": justification,
                "rvol_confirmed": sig["rvol_confirmed"],
                "vwap_execution_blocked": sig["vwap_execution_blocked"],
            })

        payload = {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "Volatility_State": reg["volatility_state"],
            "Strategy_Permissibility": permissibility,
            "setups": setups,
        }
        return json.dumps(payload, indent=2)

    def build_execution_plan(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Builds deterministic trailing stop audits, ENH_96 Fib ladders & cash proofs."""
        live_state, ssot, fx_info = _thaw(live_state), _thaw(ssot), _thaw(fx_info)
        bundle = self.evaluate(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)
        macro_cal = bundle.get("macro_calendar") or {}
        ms = ssot.get("mutable_state", ssot) if isinstance(ssot, dict) and isinstance(ssot.get("mutable_state"), dict) else (ssot if isinstance(ssot, dict) else {})
        cash_eur = _to_decimal(ms.get("unallocated_cash_eur") if isinstance(ms, dict) else None) or Decimal("0.00")
        fx_rate = _to_decimal(_fx_rate_from(fx_info))
        cash_usd = _q2(cash_eur * fx_rate) if (fx_rate is not None and fx_rate > Decimal("0")) else (_to_decimal(ms.get("unallocated_cash_usd") if isinstance(ms, dict) else None) or Decimal("0.00"))
        cash_proof = (
            f"Proof: Internally verified { _q2(cash_eur) } EUR Cash Active / "
            f"0.00 EUR Allocated this cycle = { _q2(cash_eur) } EUR Unallocated"
        )

        tickers = live_state.get("tickers", []) if isinstance(live_state, dict) else []
        by_sym: Dict[str, Dict[str, Any]] = {
            str(t.get("ticker") or "").strip().upper(): t
            for t in (tickers or [])
            if isinstance(t, dict) and t.get("ticker")
        }

        trailing_audits: List[Dict[str, Any]] = []
        plan_positions: List[Dict[str, Any]] = []
        all_directives: List[Dict[str, Any]] = []

        for pos in bundle["positions"]:
            sym = pos["ticker"]
            row = by_sym.get(sym, {})
            price_val = _safe_float(pos.get("price"))
            vwap_val = _safe_float(row.get("vwap"))
            prev_close_val = _safe_float(row.get("regular_close"))
            rsi_val = _safe_float(row.get("rsi")) or 50.0
            tracker = pos.get("tracker") if isinstance(pos.get("tracker"), dict) else {}

            if vwap_val is not None and vwap_val > 0:
                anchor_val = vwap_val
                anchor_source = "vwap"
            elif prev_close_val is not None and prev_close_val > 0:
                anchor_val = prev_close_val
                anchor_source = "prev_close"
            elif price_val is not None and price_val > 0:
                anchor_val = price_val
                anchor_source = "live"
            else:
                anchor_val = None
                anchor_source = None
            pct_dist = (
                round(((price_val - anchor_val) / anchor_val) * 100.0, 2)
                if (price_val is not None and price_val > 0 and anchor_val is not None and anchor_val > 0)
                else None
            )

            tighten_factor = 0.5 if (macro_cal.get("shield_active") or tracker.get("gamma_flicker_overbought")) else 1.0
            eff_stop_pct = round(2.0 * tighten_factor, 2)
            base_ref = price_val if (price_val and anchor_val and price_val < anchor_val) else anchor_val
            stop_price = None
            if base_ref and base_ref > 0:
                stop_dec = _q2(Decimal(str(base_ref)) * (Decimal("1") - (Decimal(str(eff_stop_pct)) / Decimal("100"))))
                stop_price = float(stop_dec)

            trig_cond = "ACTIVE_HOLDING"
            if rsi_val > 70.0 and pct_dist is not None and pct_dist > 2.0:
                trig_cond = "BOTH"
            elif rsi_val > 70.0:
                trig_cond = "RSI > 70"
            elif pct_dist is not None and pct_dist > 2.0:
                trig_cond = "VWAP_DIST > 2%"

            stop_audit = {
                "ticker": sym,
                "anchor_price": round(anchor_val, 2) if anchor_val else None,
                "anchor_source": anchor_source,
                "current_price": price_val,
                "pct_distance_from_anchor": pct_dist,
                "stop_tighten_factor": tighten_factor,
                "effective_stop_pct": eff_stop_pct,
                "effective_stop_price": stop_price,
                "extended_vwap_sweep": bool(pct_dist is not None and pct_dist > 4.0),
                "trigger_condition": trig_cond,
            }
            if price_val is not None:
                trailing_audits.append(stop_audit)

            # ENH_96 / ENH_254 / ENH_255 Fibonacci Front-Run Limit Ladder
            fib = row.get("fib_forecast") if isinstance(row.get("fib_forecast"), dict) else {}
            ladder: List[Dict[str, Any]] = []
            tranches = pos.get("tranches") or {}
            if price_val and price_val > 0 and tranches:
                t1_raw = _safe_float(fib.get("t1_100")) or _safe_float(fib.get("daily_peak_target")) or (price_val * 1.03)
                t2_raw = _safe_float(fib.get("t2_1618")) or (price_val * 1.06)
                t3_raw = _safe_float(fib.get("t3_2618")) or (price_val * 1.10)
                specs = [
                    ("T1", "1.000 Measured Move", "25pct", t1_raw),
                    ("T2", "1.618 Golden Ratio", "50pct", t2_raw),
                    ("T3", "2.618 Runner Extension", "100pct", t3_raw),
                ]
                for tier_code, tier_desc, t_key, raw_lvl in specs:
                    t_info = tranches.get(t_key) or {}
                    sell_sh = t_info.get("sell_shares")
                    if not sell_sh or not raw_lvl or raw_lvl <= 0:
                        continue
                    lim_dec = _q2(Decimal(str(raw_lvl)) * FRONT_RUN_FACTOR)
                    est_usd = _q2(Decimal(str(sell_sh)) * lim_dec)
                    est_eur = _q2(est_usd / fx_rate) if (fx_rate is not None and fx_rate > Decimal("0")) else None
                    lim_f = float(lim_dec)
                    ladder.append({
                        "tier": tier_code,
                        "label": tier_desc,
                        "tranche_pct": int(t_key.replace("pct", "")),
                        "sell_shares": sell_sh,
                        "raw_target_usd": round(raw_lvl, 2),
                        "limit_usd": lim_f,
                        "est_proceeds_usd": float(est_usd),
                        "est_proceeds_eur": float(est_eur) if est_eur is not None else None,
                        "after_fees": estimate_sale(est_usd, fx_rate),
                        "order_text": f"SELL {sell_sh} {sym} LMT ${lim_f:.2f}",
                    })

            pos_directives: List[Dict[str, Any]] = []
            for m in (pos.get("triggered_mandates") or []):
                if not isinstance(m, dict) or m.get("trim_pct") is None:
                    continue
                trim_pct = int(m["trim_pct"])
                t_info = tranches.get(f"{trim_pct}pct") or tranches.get("25pct") or {}
                sell_sh = t_info.get("sell_shares")
                lim_usd = t_info.get("sweep_limit_usd") or pos.get("sweep_limit_usd")
                if sell_sh and lim_usd is not None:
                    directive = {
                        "ticker": sym,
                        "rule_id": m.get("rule_id"),
                        "action": m.get("action"),
                        "trim_pct": trim_pct,
                        "sell_shares": sell_sh,
                        "limit_price_usd": lim_usd,
                        "order_type": "SWEEP_LIMIT",
                        "order_text": f"SELL {sell_sh} {sym} SWEEP LMT ${float(lim_usd):.2f}",
                    }
                    pos_directives.append(directive)
                    all_directives.append(directive)

            plan_positions.append({
                "ticker": sym,
                "shares": pos.get("shares"),
                "wac": pos.get("wac"),
                "price": price_val,
                "valid_telemetry": pos.get("valid_telemetry"),
                "sweep_limit_usd": pos.get("sweep_limit_usd"),
                "front_run_limit_usd": pos.get("front_run_limit_usd"),
                "tranches": tranches,
                "trim_after_fees": {
                    key: estimate_sale(Decimal(str(tranches[key]["sell_shares"])) * Decimal(str(tranches[key]["sweep_limit_usd"])), fx_rate)
                    for key in ("25pct", "50pct") if key in tranches
                },
                "trailing_stop": stop_audit,
                "fib_limit_ladder": ladder,
                "triggered_mandates": pos.get("triggered_mandates") or [],
                "order_directives": pos_directives,
            })

        return {
            "source": "python_deterministic",
            "as_of_ny": bundle["as_of_ny"],
            "regime": bundle["regime"],
            "macro_calendar": macro_cal,
            "global_vetoes": bundle["global_vetoes"],
            "new_buy_limits": bundle["new_buy_limits"],
            "cash_reconciliation": {
                "unallocated_cash_eur": float(_q2(cash_eur)),
                "unallocated_cash_usd": float(_q2(cash_usd)),
                "proof": cash_proof,
            },
            "trailing_stop_audit": trailing_audits,
            "positions": plan_positions,
            "order_directives": all_directives,
        }

    def format_execution_engine_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
    ) -> str:
        """Zero-LLM deterministic response matching engine_instructions/execution.md."""
        return json.dumps(self.build_execution_plan(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt), indent=2)

    def format_state_validation_router_response(
        self,
        live_state: Dict[str, Any],
        ssot: Optional[Dict[str, Any]] = None,
        fx_info: Optional[Dict[str, Any]] = None,
        ny_dt: Optional[datetime] = None,
        votes: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Zero-LLM deterministic response enforcing ENH_32/ENH_99/MANDATE_36 & EXECUTION_PAYLOAD."""
        plan = self.build_execution_plan(live_state, ssot=ssot, fx_info=fx_info, ny_dt=ny_dt)
        pruned_snapshot = [
            {
                "ticker": p["ticker"],
                "shares": p["shares"],
                "wac": p["wac"],
                "price": p["price"],
                "status": "TRIM_REQUIRED" if p["order_directives"] else "HOLDING",
            }
            for p in plan["positions"]
            if (p.get("shares") or 0) > 0
        ]
        agreement = compute_agreement_score(votes) if votes else {
            "agreement_score": None,
            "fragile": False,
            "status": "UNAVAILABLE",
            "dominant_stance": None,
            "total_weight": 0.0,
            "buckets": {"BULLISH": 0.0, "HOLD": 0.0, "BEARISH": 0.0},
        }
        active_mandates = sorted({
            str(m.get("rule_id"))
            for p in plan["positions"]
            for m in (p.get("triggered_mandates") or [])
            if isinstance(m, dict) and m.get("rule_id")
        })
        if (plan.get("macro_calendar") or {}).get("shield_active"):
            for r in plan["macro_calendar"].get("active_rules", []):
                if r not in active_mandates:
                    active_mandates.append(r)
        buy_limits = plan.get("new_buy_limits") or {}
        if buy_limits.get("rates_credit_stress_cap") is not None and "A-3" not in active_mandates:
            active_mandates.append("A-3")

        directive = "EXECUTE" if plan["order_directives"] else "HOLD"
        payload = {
            "source": "python_deterministic",
            "Consensus_Status": "VERIFIED",
            "Drift_Status": "STABLE",
            "Agreement_Score_Sa": agreement["agreement_score"],
            "Agreement_Status": agreement["status"],
            "EXECUTION_PAYLOAD": {
                "thoughtSignature": "python_deterministic_state_validation_router",
                "state_context": {
                    "timestamp": plan["as_of_ny"],
                    "directive": directive,
                    "status": plan["regime"]["market_status"],
                    "risk_regime": plan["regime"]["volatility_state"],
                },
                "risk_metrics": {
                    "active_mandates": active_mandates,
                    "global_vetoes": plan["global_vetoes"],
                    "macro_shield_active": bool((plan.get("macro_calendar") or {}).get("shield_active")),
                    "new_buy_limits": buy_limits,
                },
                "portfolio_snapshot": pruned_snapshot,
                "unallocated_cash_eur": plan["cash_reconciliation"]["unallocated_cash_eur"],
                "unallocated_cash_usd": plan["cash_reconciliation"]["unallocated_cash_usd"],
                "order_directives": plan["order_directives"],
                "forensic_intelligence": {
                    "math_proof_liquidity": plan["cash_reconciliation"]["proof"],
                    "trailing_stop_audit": plan["trailing_stop_audit"],
                },
            },
        }
        return json.dumps(payload, indent=2)


ANALYTICS_ENGINE = AnalyticsEngine()
