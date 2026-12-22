"""
Pure Black-Scholes Greeks and Dealer Gamma Exposure (GEX) profile calculations.

Extracted from `python/fetch_stocks.py` with full re-exports preserved there so
existing imports, tests, and monkeypatches remain backward-compatible without
altering any financial formula or threshold.
"""

import math
from typing import Any, Callable, Dict, List, Optional

import numpy as np
from scipy.stats import norm

try:
    import thresholds
except ImportError:  # pragma: no cover - package-mode import
    from python import thresholds


_GEX_REQUIRED_KEYS = (
    "net_gex",
    "flip_price",
    "inventory_velocity_delta",
    "gex_slope",
    "flip_proximity_percent",
    "strike_oi_magnet",
)


def calculate_gamma(S, K, T, r, sigma):
    """
    Black-Scholes Gamma.
    S     = spot price
    K     = strike
    T     = time to expiry (years)
    r     = risk-free rate
    sigma = implied volatility (decimal, e.g. 0.35)
    """
    try:
        if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
            return 0.0

        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        gamma = norm.pdf(d1) / (S * sigma * np.sqrt(T))

        # Numerical safety
        if np.isnan(gamma) or np.isinf(gamma):
            return 0.0

        return float(gamma)

    except Exception:
        return 0.0


def calculate_delta(S, K, T, r, sigma, option_type):
    """Black-Scholes Delta for a call or put option."""
    try:
        if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
            return 0.0
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        if option_type == "call":
            return float(norm.cdf(d1))
        elif option_type == "put":
            return float(norm.cdf(d1) - 1.0)
        return 0.0
    except Exception:
        return 0.0


def _default_gex_profile() -> dict:
    return {
        "net_gex": 0.0,
        "flip_price": 0.0,
        "inventory_velocity_delta": 0.0,
        "gex_slope": 0.0,
        "flip_proximity_percent": 0.0,
        "strike_oi_magnet": 0.0,
    }


def _sequential_sum(values: np.ndarray) -> float:
    """Left-to-right sum (np.cumsum), matching a Python `total += x` loop starting at 0.0."""
    if values.size == 0:
        return 0.0
    return float(np.cumsum(values)[-1])


def _bs_d1_vec(S: float, K: np.ndarray, T: np.ndarray, r: float, sigma: np.ndarray):
    valid = (K > 0) & (T > 0) & (sigma > 0) if S > 0 else np.zeros(K.shape, dtype=bool)
    d1 = np.zeros(K.shape, dtype=float)
    if valid.any():
        Kv, Tv, sv = K[valid], T[valid], sigma[valid]
        with np.errstate(all="ignore"):
            d1[valid] = (np.log(S / Kv) + (r + 0.5 * sv ** 2) * Tv) / (sv * np.sqrt(Tv))
    return d1, valid


def _bs_gamma_vec(S: float, K: np.ndarray, T: np.ndarray, r: float, sigma: np.ndarray) -> np.ndarray:
    """Vectorized calculate_gamma: same formula; 0.0 for invalid inputs or non-finite results."""
    out = np.zeros(K.shape, dtype=float)
    d1, valid = _bs_d1_vec(S, K, T, r, sigma)
    if valid.any():
        with np.errstate(all="ignore"):
            g = norm.pdf(d1[valid]) / (S * sigma[valid] * np.sqrt(T[valid]))
        g[~np.isfinite(g)] = 0.0
        out[valid] = g
    return out


def _bs_delta_vec(
    S: float,
    K: np.ndarray,
    T: np.ndarray,
    r: float,
    sigma: np.ndarray,
    is_call: np.ndarray,
    is_put: np.ndarray,
) -> np.ndarray:
    """Vectorized calculate_delta: call N(d1), put N(d1) - 1, 0.0 for invalid inputs / other types."""
    out = np.zeros(K.shape, dtype=float)
    d1, valid = _bs_d1_vec(S, K, T, r, sigma)
    if valid.any():
        cdf = norm.cdf(d1[valid])
        vals = np.where(is_call[valid], cdf, np.where(is_put[valid], cdf - 1.0, 0.0))
        vals[~np.isfinite(vals)] = 0.0
        out[valid] = vals
    return out


def _compute_gex_profile_from_inventory(
    symbol: str,
    spot_price: float,
    option_inventory: List[dict],
    strike_oi_map: Dict[float, float],
    avg_vol: Any = 0,
    *,
    gamma_vec_fn: Optional[Callable[..., np.ndarray]] = None,
    delta_vec_fn: Optional[Callable[..., np.ndarray]] = None,
) -> dict:
    """
    Pure GEX, Gamma Flip, and Inventory Velocity Delta calculation on detached option inventory.
    Preserves existing mathematical formulas, thresholds, and output fields identically.
    """
    eff_gamma_vec = gamma_vec_fn or _bs_gamma_vec
    eff_delta_vec = delta_vec_fn or _bs_delta_vec
    magnet_price = 0.0
    if strike_oi_map:
        magnet_price = max(strike_oi_map, key=lambda k: strike_oi_map.get(k, 0.0))

    r = thresholds.RISK_FREE_RATE

    # Vectorized over contracts (same formulas and edge cases as calculate_gamma/calculate_delta).
    # Sums use left-to-right cumulative addition, matching the original per-contract loop.
    K_arr = np.array([float(opt["K"]) for opt in option_inventory], dtype=float)
    T_arr = np.array([float(opt["T"]) for opt in option_inventory], dtype=float)
    sig_arr = np.array([float(opt["sigma"]) for opt in option_inventory], dtype=float)
    oi_arr = np.array([float(opt["oi"]) for opt in option_inventory], dtype=float)
    types = [opt["type"] for opt in option_inventory]
    is_call = np.array([t == "call" for t in types], dtype=bool)
    is_put = np.array([t == "put" for t in types], dtype=bool)
    sign_arr = np.where(is_call, 1.0, -1.0)  # calls add, every other type subtracts

    def _signed_gex_sum(price: float) -> float:
        g = eff_gamma_vec(price, K_arr, T_arr, r, sig_arr)
        return _sequential_sum(sign_arr * (g * oi_arr * (price ** 2)))

    # 1. Calc Current GEX and Net Delta (Inventory Velocity Delta)
    # Standard GEX = Gamma * S^2 * OI (Dollar Gamma per 1% move)
    net_gex = _signed_gex_sum(spot_price)
    delta_arr = eff_delta_vec(spot_price, K_arr, T_arr, r, sig_arr, is_call, is_put)
    net_delta = _sequential_sum(-delta_arr * oi_arr * 100)  # Dealer short calls and puts

    final_gex = net_gex
    final_slope = 0.0

    if avg_vol and avg_vol > 0:
        final_gex = net_gex / (avg_vol * spot_price)
    else:
        # Fallback for indices or missing volume: Assume 100M volume to align with UI decimal thresholds (e.g. 0.015)
        final_gex = net_gex / (100_000_000 * spot_price)

    # 2. Calc Gamma Flip (Scan +/- 50%)
    flip_price = 0.0
    low_p = spot_price * 0.50
    high_p = spot_price * 1.50
    steps = 100
    step_size = (high_p - low_p) / steps
    prices = [low_p + i * step_size for i in range(steps + 1)]
    gex_values = []

    for p_sim in prices:
        gex_values.append(_signed_gex_sum(p_sim))

    for i in range(len(gex_values) - 1):
        if (gex_values[i] > 0 and gex_values[i + 1] < 0) or (gex_values[i] < 0 and gex_values[i + 1] > 0):
            y1, y2 = gex_values[i], gex_values[i + 1]
            x1, x2 = prices[i], prices[i + 1]
            if (y2 - y1) != 0:
                flip_price = x1 - y1 * (x2 - x1) / (y2 - y1)
            else:
                flip_price = x1
            break

    # 3. Calc GEX Slope (Local derivative at spot)
    p_up = spot_price * 1.01
    gex_up = _signed_gex_sum(p_up)

    raw_slope = (gex_up - net_gex) / (p_up - spot_price)
    final_slope = raw_slope
    if avg_vol and avg_vol > 0:
        final_slope = raw_slope / (avg_vol * spot_price)

    # ENH_262: Mathematical bound check for gamma flip interpolation outliers
    sym = str(symbol or "").strip().upper()
    is_index = sym in ["SPY", "QQQ", "IWM", "DIA"]
    bound = 0.05 if is_index else 0.15
    if flip_price > 0 and spot_price > 0:
        if abs(flip_price - spot_price) / spot_price > bound:
            # Quarantined outlier per ENH_262
            flip_price = 0.0

    flip_prox = 0.0
    if flip_price > 0:
        flip_prox = (spot_price - flip_price) / spot_price

    res = {
        "net_gex": final_gex,
        "flip_price": flip_price,
        "inventory_velocity_delta": net_delta,
        "gex_slope": final_slope,
        "flip_proximity_percent": flip_prox,
        "strike_oi_magnet": magnet_price,
    }
    sanitized = {}
    for key, value in res.items():
        if isinstance(value, bool):
            raise ValueError(f"Invalid boolean GEX result for {key}")

        try:
            numeric_value = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"Invalid GEX calculation result for {key}: {value!r}"
            ) from exc

        if not math.isfinite(numeric_value):
            raise ValueError(
                f"Non-finite GEX calculation result for {key}: {value!r}"
            )

        sanitized[key] = numeric_value

    return sanitized
