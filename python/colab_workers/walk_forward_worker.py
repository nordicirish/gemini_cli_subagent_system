"""
Google Colab MCP Worker #2: Walk-Forward Strategy & Rule Parameter Backtester.

Evaluates `rules.md` parameter grids across multi-year split/dividend-adjusted OHLCV
histories (`auto_adjust=False` using provider `Adj Close` as the primary adjusted close
series, with a discontinuity-verified `Stock Splits` fallback when `Adj Close` is absent)
using strict chronological train/test walk-forward splits (zero lookahead leak) and
broker-calibrated round-trip transaction friction hurdles.
Produces a strictly read-only Schema v2.0 Protocol 06 Evidence Pack (`backtest_evidence`)
for Human Owner inspection — never mutates `rules.md`.

Methodology invariants:
- OOS trade attribution: causal simulation runs over `[0:end_idx]` for indicator warm-up
  and position-state continuity, while OOS trade metrics (`hit_rate_pct`, `profit_factor`)
  attribute ONLY trades whose entry execution falls strictly inside `[start_idx:end_idx]`.
  Trades opened in-sample (`entry_idx < start_idx`) are excluded from OOS trade stats
  (their mark-to-market OOS daily returns remain in the OOS daily return series).
- Stitched adaptive walk-forward (`candidate_metrics`) vs. fixed modal parameter evaluation
  (`modal_evaluation`): `modal_params` are selected strictly from the selection folds
  (`0 .. selection_folds - 1`) and evaluated independently on the untouched final
  chronological holdout fold so stitched fold-varying returns are never misrepresented as
  fixed-parameter OOS evidence.
- Statistical validation & proposal gate: Bailey-Lopez de Prado Deflated Sharpe Ratio
  (daily sample `ddof=1` scale, empirical cross-sectional trial Sharpe dispersion floored
  at `1/sqrt(T-1)`, conservative upper-bound trial count `M = grid_size`) and paired
  moving-block bootstrap (`block_size=5`, `ddof=1`, one-sided H0: cand_SR <= base_SR).
  Proposals fail closed unless BOTH stitched walk-forward OOS and an independent untouched
  modal holdout (`evaluation_scope == "untouched_final_holdout_oos"`, consistent
  `holdout_bars == oos_observations >= 30`) are present and pass `oos_observations >= 30`,
  `bootstrap_p_value <= 0.05`, and `deflated_sharpe_prob >= 0.95` (one-sided alpha = 0.05).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

JSON_START_MARKER = "<<<GEM_COLAB_JSON_START>>>"
JSON_END_MARKER = "<<<GEM_COLAB_JSON_END>>>"

try:
    from broker_fees import (
        DEFAULT_US_FRICTION_HURDLE_PCT,
        EUR_OMXH_ROUND_TRIP_PCT,
        round_trip_costs as _broker_round_trip_costs,
    )
except ImportError:
    try:
        from python.broker_fees import (
            DEFAULT_US_FRICTION_HURDLE_PCT,
            EUR_OMXH_ROUND_TRIP_PCT,
            round_trip_costs as _broker_round_trip_costs,
        )
    except ImportError:
        DEFAULT_US_FRICTION_HURDLE_PCT = 0.85
        EUR_OMXH_ROUND_TRIP_PCT = 0.25
        _broker_round_trip_costs = None

STAT_GATE_ALPHA = 0.05
STAT_GATE_MIN_DSR_PROB = 1.0 - STAT_GATE_ALPHA  # 0.95 (consistent with one-sided alpha=0.05)
STAT_GATE_MAX_BOOTSTRAP_P = STAT_GATE_ALPHA     # 0.05 (one-sided H0: candidate_SR <= baseline_SR)
STAT_GATE_MIN_OOS_OBSERVATIONS = 30             # minimum daily OOS bars for Sharpe/block-bootstrap inference

BASELINE_RULE_PARAMS: Dict[str, float] = {
    "trailing_stop_vwap_ext_pct": 2.0,
    "rsi_overbought_gate": 75.0,
    "rvol_breakout_min": 1.5,
}

# Compact parameter grid centered on canonical rules.md thresholds (fast CPU default)
DEFAULT_PARAM_GRID: Tuple[Dict[str, float], ...] = tuple(
    {
        "trailing_stop_vwap_ext_pct": stop_pct,
        "rsi_overbought_gate": rsi_gate,
        "rvol_breakout_min": rvol_min,
    }
    for stop_pct in (1.5, 2.0, 2.5, 3.0)
    for rsi_gate in (70.0, 75.0, 80.0)
    for rvol_min in (1.25, 1.5)
)

# Expanded 180-combo grid used automatically on Colab CUDA GPUs (or when options.gpu_grid=True)
GPU_EXPANDED_PARAM_GRID: Tuple[Dict[str, float], ...] = tuple(
    {
        "trailing_stop_vwap_ext_pct": stop_pct,
        "rsi_overbought_gate": rsi_gate,
        "rvol_breakout_min": rvol_min,
    }
    for stop_pct in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0)
    for rsi_gate in (65.0, 70.0, 75.0, 80.0, 85.0)
    for rvol_min in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5)
)

DEFAULT_GPU_BOOTSTRAP_TRIALS = 2000
DEFAULT_CPU_BOOTSTRAP_TRIALS = 500


def _detect_torch_device(prefer_gpu: bool = True) -> Tuple[Any, str]:
    """Returns `(torch_module_or_None, device_label)` with transparent CPU fallback."""
    if not prefer_gpu:
        return None, "cpu_numpy"
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return torch, f"cuda:{torch.cuda.get_device_name(0)}"
        return torch, "cpu_torch"
    except Exception:
        return None, "cpu_numpy"


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam rational approximation to standard normal inverse CDF (no scipy dependency)."""
    p = max(1e-12, min(1.0 - 1e-12, float(p)))
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)


def _default_us_friction_pct() -> float:
    """Resolve the Owner's configured Nordea US round-trip percentage hurdle with safe fallback."""
    if _broker_round_trip_costs is not None:
        try:
            rt = float(_broker_round_trip_costs().get("us_round_trip_pct"))
            if math.isfinite(rt) and rt >= 0.0:
                return round(rt, 4)
        except Exception:
            pass
    return float(DEFAULT_US_FRICTION_HURDLE_PCT)


def _adjusted_close_series(df: pd.DataFrame) -> pd.Series:
    """Return a split/dividend-consistent close series without double-adjusting splits.

    Provider-boundary normalisation contract:
    1. Prefer provider-supplied `Adj Close` whenever it is present, strictly positive, and
       covers at least as many valid bars as `Close` (handles both splits and dividends).
    2. When `Adj Close` is unavailable, do NOT assume `Close` is unadjusted simply because
       `Adj Close` is absent (for example, `yfinance.download(..., auto_adjust=True)` omits
       `Adj Close` while still returning a non-zero `Stock Splits` column alongside already
       split-adjusted `Close`).
    3. If `df.attrs.get("auto_adjust") is True`, return `Close` as already adjusted.
    4. Otherwise, when `Stock Splits` has a non-unit split ratio `s > 0` at bar `k > 0`,
       apply backward split division ONLY when `Close` exhibits the unadjusted split jump at
       bar `k`: `|log((prev_close / close[k]) / s)| < |log(prev_close / close[k])|`.
       Already-adjusted closes (where `prev_close / close[k] ~= 1.0`) are never adjusted twice.
    """
    close = pd.to_numeric(df["Close"], errors="coerce").astype(float)
    if "Adj Close" in df.columns:
        adj = pd.to_numeric(df["Adj Close"], errors="coerce").astype(float)
        adj_valid = adj.dropna()
        if len(adj_valid) > 0 and len(adj_valid) >= int(close.notna().sum()) and (adj_valid > 0.0).all():
            return adj

    if df.attrs.get("auto_adjust") is True:
        return close

    if "Stock Splits" in df.columns and len(close) > 1:
        splits = pd.to_numeric(df["Stock Splits"], errors="coerce").reindex(close.index).fillna(0.0).astype(float)
        raw_ratios = np.where((splits > 0.0) & np.isfinite(splits), splits, 1.0)
        if np.any(raw_ratios != 1.0):
            close_vals = close.to_numpy(dtype=float)
            effective_ratios = np.ones(len(close_vals), dtype=float)
            last_valid_px: Optional[float] = None
            for k in range(len(close_vals)):
                cur_px = close_vals[k]
                cur_valid = math.isfinite(cur_px) and cur_px > 0.0
                split_val = float(raw_ratios[k])
                if k > 0 and split_val != 1.0 and cur_valid and last_valid_px is not None:
                    obs_ratio = last_valid_px / cur_px
                    # Symmetric in log-ratio space for both forward (s > 1) and reverse (0 < s < 1) splits.
                    if abs(math.log(obs_ratio / split_val)) < abs(math.log(obs_ratio)):
                        effective_ratios[k] = split_val
                if cur_valid:
                    last_valid_px = cur_px
            if np.any(effective_ratios != 1.0):
                # Cumulative future unadjusted splits strictly after each bar t divide pre-split closes.
                rev_cum = np.cumprod(effective_ratios[::-1])[::-1]
                future_factor = np.ones_like(rev_cum)
                future_factor[:-1] = rev_cum[1:]
                return pd.Series(close_vals / future_factor, index=close.index, dtype=float)
    return close


def compute_deflated_sharpe_and_bootstrap(
    baseline_daily: Sequence[float],
    candidate_daily: Sequence[float],
    *,
    n_trials_tested: int,
    trial_daily_sharpes: Optional[Sequence[float]] = None,
    bootstrap_trials: Optional[int] = None,
    block_size: int = 5,
    prefer_gpu: bool = True,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Computes Bailey-Lopez de Prado Deflated Sharpe Ratio (DSR) probability and paired
    moving-block bootstrap p-value / 95% CIs (GPU-accelerated via PyTorch when available).

    Assumptions & scale:
    - Daily non-annualized sample Sharpe (`ddof=1`) is used inside DSR; annualized Sharpe
      values in bootstrap CIs use `sqrt(252)` with `ddof=1`.
    - `sr_std_trials` uses the empirical cross-sectional std of tested grid daily Sharpes
      (`trial_daily_sharpes`, `ddof=1`) when >= 2 finite values are supplied, floored at
      `1 / sqrt(T - 1)` so degenerate identical grids cannot yield `SR_0 = 0`.
    - Because neighboring 3D grid combinations are correlated, `M = max(2, n_trials_tested)`
      is a conservative upper bound on the effective number of independent trials (`M_eff <= M`).
    - Moving-block bootstrap (`block_size=5` trading days) resamples paired `(baseline, candidate)`
      blocks and computes the one-sided tail probability `P*(SR_cand* - SR_base* <= 0)`.
    """
    torch_mod, device_used = _detect_torch_device(prefer_gpu=prefer_gpu)
    is_cuda = device_used.startswith("cuda")
    eff_boot = int(bootstrap_trials) if bootstrap_trials is not None else (
        DEFAULT_GPU_BOOTSTRAP_TRIALS if is_cuda else DEFAULT_CPU_BOOTSTRAP_TRIALS
    )
    eff_boot = max(100, min(10_000, eff_boot))

    b_arr = np.asarray(baseline_daily, dtype=np.float64)
    c_arr = np.asarray(candidate_daily, dtype=np.float64)
    n = min(len(b_arr), len(c_arr))
    b_arr = b_arr[:n]
    c_arr = c_arr[:n]
    valid = np.isfinite(b_arr) & np.isfinite(c_arr)
    b_arr = b_arr[valid]
    c_arr = c_arr[valid]
    n = len(c_arr)

    if n < 15:
        return {
            "device_used": device_used,
            "grid_size": max(1, int(n_trials_tested)),
            "oos_observations": n,
            "bootstrap_trials": eff_boot,
            "block_size": int(block_size),
            "sharpe_scale": "daily_sample_ddof1",
            "trial_count_assumption": "conservative_grid_size_upper_bound",
            "deflated_sharpe_prob": 0.0,
            "bootstrap_p_value": 1.0,
            "bootstrap_sharpe_ci95": [0.0, 0.0],
            "bootstrap_delta_sharpe_ci95": [0.0, 0.0],
        }

    # 1. Bailey-Lopez de Prado Deflated Sharpe Ratio (daily sample ddof=1 scale)
    c_mean = float(np.mean(c_arr))
    c_std = float(np.std(c_arr, ddof=1))
    null_sr_se = 1.0 / math.sqrt(max(1.0, n - 1.0))
    emp_trial_std = 0.0
    if trial_daily_sharpes is not None:
        t_arr = np.asarray(trial_daily_sharpes, dtype=np.float64)
        t_arr = t_arr[np.isfinite(t_arr)]
        if len(t_arr) >= 2:
            emp_trial_std = float(np.std(t_arr, ddof=1))
    sr_std_trials = max(null_sr_se, emp_trial_std)

    if c_std <= 1e-10:
        dsr_prob = 0.0
    else:
        sr_hat = c_mean / c_std
        z = (c_arr - c_mean) / c_std
        skew = float(np.mean(z ** 3))
        kurt = float(np.mean(z ** 4))
        m_trials = max(2, int(n_trials_tested))
        euler_gamma = 0.5772156649
        sr_zero = sr_std_trials * (
            (1.0 - euler_gamma) * _norm_ppf(1.0 - 1.0 / m_trials)
            + euler_gamma * _norm_ppf(1.0 - 1.0 / (m_trials * math.e))
        )
        denom_sq = max(1e-6, 1.0 - skew * sr_hat + ((kurt - 1.0) / 4.0) * (sr_hat ** 2))
        z_dsr = ((sr_hat - sr_zero) * math.sqrt(max(1.0, n - 1.0))) / math.sqrt(denom_sq)
        dsr_prob = _norm_cdf(z_dsr)

    # 2. Moving-block bootstrap (block_size=5 trading days) for paired candidate vs. baseline OOS Sharpe
    blk = max(1, min(block_size, n // 3))
    n_blocks = int(math.ceil(n / blk))
    max_start = max(1, n - blk + 1)

    if torch_mod is not None and is_cuda:
        dev = torch_mod.device("cuda")
        gen = torch_mod.Generator(device=dev)
        gen.manual_seed(int(seed))
        starts = torch_mod.randint(0, max_start, (eff_boot, n_blocks), generator=gen, device=dev)
        offsets = torch_mod.arange(blk, device=dev).view(1, 1, blk)
        idx = (starts.unsqueeze(-1) + offsets).reshape(eff_boot, -1)[:, :n]
        c_t = torch_mod.tensor(c_arr, dtype=torch_mod.float32, device=dev)
        b_t = torch_mod.tensor(b_arr, dtype=torch_mod.float32, device=dev)
        c_samp = c_t[idx]
        b_samp = b_t[idx]
        c_sr = (c_samp.mean(dim=1) / c_samp.std(dim=1, unbiased=True).clamp(min=1e-8)) * math.sqrt(252.0)
        b_sr = (b_samp.mean(dim=1) / b_samp.std(dim=1, unbiased=True).clamp(min=1e-8)) * math.sqrt(252.0)
        c_sr_np = c_sr.cpu().numpy()
        diff_np = (c_sr - b_sr).cpu().numpy()
    else:
        rng = np.random.default_rng(int(seed))
        starts = rng.integers(0, max_start, size=(eff_boot, n_blocks))
        offsets = np.arange(blk)[None, None, :]
        idx = (starts[:, :, None] + offsets).reshape(eff_boot, -1)[:, :n]
        c_samp = c_arr[idx]
        b_samp = b_arr[idx]
        c_std_b = np.maximum(np.std(c_samp, axis=1, ddof=1), 1e-8)
        b_std_b = np.maximum(np.std(b_samp, axis=1, ddof=1), 1e-8)
        c_sr_np = (np.mean(c_samp, axis=1) / c_std_b) * math.sqrt(252.0)
        b_sr_np = (np.mean(b_samp, axis=1) / b_std_b) * math.sqrt(252.0)
        diff_np = c_sr_np - b_sr_np

    boot_p = float(np.mean(diff_np <= 0.0))
    ci_lo = float(np.quantile(c_sr_np, 0.025))
    ci_hi = float(np.quantile(c_sr_np, 0.975))
    diff_lo = float(np.quantile(diff_np, 0.025))
    diff_hi = float(np.quantile(diff_np, 0.975))
    return {
        "device_used": device_used,
        "grid_size": max(1, int(n_trials_tested)),
        "oos_observations": n,
        "bootstrap_trials": eff_boot,
        "block_size": blk,
        "sharpe_scale": "daily_sample_ddof1",
        "trial_count_assumption": "conservative_grid_size_upper_bound",
        "deflated_sharpe_prob": round(max(0.0, min(1.0, dsr_prob)), 4),
        "bootstrap_p_value": round(max(0.0, min(1.0, boot_p)), 4),
        "bootstrap_sharpe_ci95": [
            round(max(-10.0, min(20.0, ci_lo)), 4),
            round(max(-10.0, min(20.0, ci_hi)), 4),
        ],
        "bootstrap_delta_sharpe_ci95": [
            round(max(-30.0, min(30.0, diff_lo)), 4),
            round(max(-30.0, min(30.0, diff_hi)), 4),
        ],
    }


def _select_best_params_batched_torch(
    torch_mod: Any,
    device_str: str,
    histories: Dict[str, pd.DataFrame],
    end_idx: int,
    grid: Sequence[Dict[str, float]],
    default_friction_pct: float,
) -> Tuple[Dict[str, float], List[float]]:
    """
    GPU-vectorized in-sample parameter grid selection across `[G_combos, N_symbols]` tensors.
    Evaluates causal signal[t-1] * ret[t] with exact per-market friction strictly on `[25:end_idx]`.
    Returns `(best_params, daily_trial_sharpes)`.
    """
    dev = torch_mod.device("cuda" if device_str.startswith("cuda") else "cpu")
    syms = [s for s, df in histories.items() if len(df) >= end_idx]
    if not syms or not grid:
        return dict(BASELINE_RULE_PARAMS), []

    n_sym = len(syms)
    n_grid = len(grid)
    close_mat = np.zeros((n_sym, end_idx), dtype=np.float32)
    ema_mat = np.zeros((n_sym, end_idx), dtype=np.float32)
    rvol_mat = np.zeros((n_sym, end_idx), dtype=np.float32)
    rsi_mat = np.zeros((n_sym, end_idx), dtype=np.float32)
    raw_rets_mat = np.zeros((n_sym, end_idx), dtype=np.float32)
    half_cost_vec = np.zeros(n_sym, dtype=np.float32)

    for i, sym in enumerate(syms):
        sub = histories[sym].iloc[:end_idx]
        c = _adjusted_close_series(sub).ffill().fillna(0.0).astype(float)
        v = pd.to_numeric(sub["Volume"], errors="coerce").reindex(c.index).fillna(0.0).astype(float)
        ema20 = c.ewm(span=20, adjust=False).mean()
        avg_v = v.rolling(20, min_periods=10).mean().replace(0.0, np.nan)
        rvol = (v / avg_v).fillna(1.0)
        rsi = _compute_rsi(c, window=14)
        c_arr = c.values
        rets = np.zeros(end_idx, dtype=np.float64)
        rets[1:] = (c_arr[1:] / np.where(c_arr[:-1] > 0.0, c_arr[:-1], 1.0)) - 1.0
        close_mat[i] = c_arr
        ema_mat[i] = ema20.values
        rvol_mat[i] = rvol.values
        rsi_mat[i] = rsi.values
        raw_rets_mat[i] = rets
        fric = EUR_OMXH_ROUND_TRIP_PCT if sym.endswith(".HE") else default_friction_pct
        half_cost_vec[i] = max(0.0, float(fric)) / 200.0

    c_t = torch_mod.tensor(close_mat, dtype=torch_mod.float32, device=dev)          # [N, T]
    e_t = torch_mod.tensor(ema_mat, dtype=torch_mod.float32, device=dev)            # [N, T]
    rv_t = torch_mod.tensor(rvol_mat, dtype=torch_mod.float32, device=dev)          # [N, T]
    rsi_t = torch_mod.tensor(rsi_mat, dtype=torch_mod.float32, device=dev)          # [N, T]
    ret_t = torch_mod.tensor(raw_rets_mat, dtype=torch_mod.float32, device=dev)     # [N, T]
    hc_t = torch_mod.tensor(half_cost_vec, dtype=torch_mod.float32, device=dev).view(1, n_sym)

    stop_t = torch_mod.tensor([float(p["trailing_stop_vwap_ext_pct"]) for p in grid], dtype=torch_mod.float32, device=dev).view(n_grid, 1)
    rsi_gate_t = torch_mod.tensor([float(p["rsi_overbought_gate"]) for p in grid], dtype=torch_mod.float32, device=dev).view(n_grid, 1)
    rvol_min_t = torch_mod.tensor([float(p["rvol_breakout_min"]) for p in grid], dtype=torch_mod.float32, device=dev).view(n_grid, 1)

    in_pos = torch_mod.zeros((n_grid, n_sym), dtype=torch_mod.bool, device=dev)
    peak_px = torch_mod.zeros((n_grid, n_sym), dtype=torch_mod.float32, device=dev)
    prev_pos = torch_mod.zeros((n_grid, n_sym), dtype=torch_mod.float32, device=dev)
    cur_sig = torch_mod.zeros((n_grid, n_sym), dtype=torch_mod.float32, device=dev)

    slice_len = max(1, end_idx - 25)
    port_daily = torch_mod.zeros((n_grid, slice_len), dtype=torch_mod.float32, device=dev)

    for t in range(20, end_idx):
        # Active position on bar t is causal signal from t-1
        pos_t = cur_sig
        if t >= 25:
            turnover = torch_mod.abs(pos_t - prev_pos)
            net_r = pos_t * ret_t[:, t].view(1, n_sym) - turnover * hc_t
            port_daily[:, t - 25] = net_r.mean(dim=1)
        prev_pos = pos_t

        px = c_t[:, t].view(1, n_sym)
        em = e_t[:, t].view(1, n_sym)
        rv = rv_t[:, t].view(1, n_sym)
        rs = rsi_t[:, t].view(1, n_sym)
        valid_px = torch_mod.isfinite(px) & (px > 0.0)

        enter = (~in_pos) & valid_px & (px > em) & (rv >= rvol_min_t) & (rs < rsi_gate_t)
        new_peak = torch_mod.where(in_pos, torch_mod.maximum(peak_px, px), torch_mod.where(enter, px, torch_mod.zeros_like(px)))
        dd_pct = torch_mod.where(new_peak > 0.0, ((new_peak - px) / new_peak) * 100.0, torch_mod.zeros_like(px))
        vwap_breach = (px < em) & (em > 0.0) & ((((em - px) / em.clamp(min=1e-6)) * 100.0) >= stop_t)
        exit_cond = in_pos & ((~valid_px) | (rs >= rsi_gate_t) | (dd_pct >= (stop_t * 1.5)) | vwap_breach)

        in_pos = torch_mod.where(exit_cond, torch_mod.zeros_like(in_pos), in_pos | enter)
        peak_px = torch_mod.where(in_pos, new_peak, torch_mod.zeros_like(new_peak))
        cur_sig = in_pos.to(torch_mod.float32)

    means = port_daily.mean(dim=1)
    stds = port_daily.std(dim=1, unbiased=True)
    daily_sharpes = torch_mod.where(stds > 1e-8, means / stds.clamp(min=1e-8), torch_mod.zeros_like(means))
    best_idx = int(torch_mod.argmax(daily_sharpes).item())
    return dict(grid[best_idx]), [float(x) for x in daily_sharpes.detach().cpu().numpy().tolist()]

_PARAM_RULE_MAP: Dict[str, str] = {
    "trailing_stop_vwap_ext_pct": "ENH_104",
    "rsi_overbought_gate": "MANDATE_38",
    "rvol_breakout_min": "ENH_18",
}


REQUIRED_MODAL_EVALUATION_SCOPE = "untouched_final_holdout_oos"


def _parse_strict_nonneg_int(val: Any) -> Optional[int]:
    """Return strict non-negative integer, rejecting None, bool, float, str, and negative values."""
    if isinstance(val, bool) or not isinstance(val, int):
        return None
    if val < 0:
        return None
    return val


def _extract_finite_metric(metrics: Any, key: str) -> Optional[float]:
    """Extract a finite numeric metric from a metrics dict, rejecting bools and missing/non-numeric values."""
    if not isinstance(metrics, dict) or key not in metrics:
        return None
    val = metrics.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def evaluate_proposal_gate(
    baseline_metrics: Dict[str, Any],
    candidate_metrics: Dict[str, Any],
    stability_score: float,
    statistical_validation: Optional[Dict[str, Any]] = None,
    modal_evaluation: Optional[Dict[str, Any]] = None,
    *,
    max_dd_worsening_pct: float = 1.0,
    min_stability: float = 0.5,
    min_oos_observations: int = STAT_GATE_MIN_OOS_OBSERVATIONS,
    min_dsr_prob: float = STAT_GATE_MIN_DSR_PROB,
    max_bootstrap_p: float = STAT_GATE_MAX_BOOTSTRAP_P,
) -> Dict[str, Any]:
    """Fail-closed statistical and economic gate for walk-forward rule-delta proposals.

    Proposals are eligible ONLY when ALL of the following hold:
    1. Stitched OOS candidate Sharpe exceeds baseline Sharpe without worsening MaxDD > 1.0pp.
    2. Fold stability >= 0.5.
    3. Stitched OOS statistical validation is present with mandatory integer
       `oos_observations >= 30`, `bootstrap_p_value <= 0.05` (one-sided alpha=0.05), and
       `deflated_sharpe_prob >= 0.95`.
    4. Independent `modal_evaluation` is present with
       `evaluation_scope == "untouched_final_holdout_oos"`, valid baseline and modal metrics
       passing Sharpe and MaxDD criteria, positive `holdout_bars >= 30`, complete holdout
       statistical validation with mandatory `oos_observations >= 30`, `deflated_sharpe_prob >= 0.95`,
       `bootstrap_p_value <= 0.05`, and exact sample consistency (`holdout_bars == oos_observations`).
    """
    reasons: List[str] = []
    b_sharpe = _extract_finite_metric(baseline_metrics, "sharpe_ratio")
    c_sharpe = _extract_finite_metric(candidate_metrics, "sharpe_ratio")
    b_dd = _extract_finite_metric(baseline_metrics, "max_drawdown_pct")
    c_dd = _extract_finite_metric(candidate_metrics, "max_drawdown_pct")

    if None in (b_sharpe, c_sharpe, b_dd, c_dd):
        reasons.append("stitched_oos_invalid_metrics")
    else:
        assert b_sharpe is not None and c_sharpe is not None and b_dd is not None and c_dd is not None
        if not (c_sharpe > b_sharpe):
            reasons.append("stitched_oos_sharpe_not_improved")
        if c_dd < (b_dd - max_dd_worsening_pct):
            reasons.append("stitched_oos_drawdown_worsened")

    if isinstance(stability_score, bool) or not isinstance(stability_score, (int, float)) or not math.isfinite(float(stability_score)):
        reasons.append("stability_invalid")
    elif float(stability_score) < min_stability:
        reasons.append("stability_below_threshold")

    def _check_stat_block(sv: Any, prefix: str) -> Optional[int]:
        if not isinstance(sv, dict):
            reasons.append(f"{prefix}_missing_statistical_validation")
            return None

        parsed_obs: Optional[int] = None
        if "oos_observations" not in sv or sv.get("oos_observations") is None:
            reasons.append(f"{prefix}_missing_oos_observations")
        else:
            parsed_obs = _parse_strict_nonneg_int(sv.get("oos_observations"))
            if parsed_obs is None:
                reasons.append(f"{prefix}_invalid_oos_observations")
            elif parsed_obs < min_oos_observations:
                reasons.append(f"{prefix}_insufficient_oos_observations")

        dsr_raw = sv.get("deflated_sharpe_prob")
        boot_raw = sv.get("bootstrap_p_value")
        if (
            isinstance(dsr_raw, bool)
            or isinstance(boot_raw, bool)
            or not isinstance(dsr_raw, (int, float))
            or not isinstance(boot_raw, (int, float))
        ):
            reasons.append(f"{prefix}_invalid_statistical_validation")
            return parsed_obs
        dsr_f = float(dsr_raw)
        boot_f = float(boot_raw)
        if not (math.isfinite(dsr_f) and math.isfinite(boot_f) and 0.0 <= dsr_f <= 1.0 and 0.0 <= boot_f <= 1.0):
            reasons.append(f"{prefix}_invalid_statistical_validation")
            return parsed_obs
        if dsr_f < min_dsr_prob:
            reasons.append(f"{prefix}_dsr_below_0.95")
        if boot_f > max_bootstrap_p:
            reasons.append(f"{prefix}_bootstrap_p_above_0.05")
        return parsed_obs

    _check_stat_block(statistical_validation, "stitched")

    if modal_evaluation is None:
        reasons.append("modal_evaluation_missing")
    elif not isinstance(modal_evaluation, dict):
        reasons.append("modal_evaluation_invalid")
    else:
        scope_val = modal_evaluation.get("evaluation_scope")
        if not isinstance(scope_val, str) or scope_val.strip() != REQUIRED_MODAL_EVALUATION_SCOPE:
            reasons.append("modal_holdout_invalid_scope")

        parsed_bars: Optional[int] = None
        if "holdout_bars" not in modal_evaluation or modal_evaluation.get("holdout_bars") is None:
            reasons.append("modal_holdout_missing_bars")
        else:
            parsed_bars = _parse_strict_nonneg_int(modal_evaluation.get("holdout_bars"))
            if parsed_bars is None:
                reasons.append("modal_holdout_invalid_bars")
            elif parsed_bars < min_oos_observations:
                reasons.append("modal_holdout_insufficient_bars")

        mb_sr = _extract_finite_metric(modal_evaluation.get("baseline_metrics"), "sharpe_ratio")
        mm_sr = _extract_finite_metric(modal_evaluation.get("modal_metrics"), "sharpe_ratio")
        mb_dd = _extract_finite_metric(modal_evaluation.get("baseline_metrics"), "max_drawdown_pct")
        mm_dd = _extract_finite_metric(modal_evaluation.get("modal_metrics"), "max_drawdown_pct")
        if None in (mb_sr, mm_sr, mb_dd, mm_dd):
            reasons.append("modal_holdout_invalid_metrics")
        else:
            assert mb_sr is not None and mm_sr is not None and mb_dd is not None and mm_dd is not None
            if not (mm_sr > mb_sr):
                reasons.append("modal_holdout_sharpe_not_improved")
            if mm_dd < (mb_dd - max_dd_worsening_pct):
                reasons.append("modal_holdout_drawdown_worsened")

        modal_oos_obs = _check_stat_block(modal_evaluation.get("statistical_validation"), "modal_holdout")
        if parsed_bars is not None and modal_oos_obs is not None and parsed_bars != modal_oos_obs:
            reasons.append("modal_holdout_observation_count_mismatch")

    return {
        "eligible": len(reasons) == 0,
        "reasons": reasons,
        "criteria": {
            "alpha": STAT_GATE_ALPHA,
            "min_dsr_prob": min_dsr_prob,
            "max_bootstrap_p": max_bootstrap_p,
            "min_oos_observations": min_oos_observations,
            "min_stability": min_stability,
            "max_dd_worsening_pct": max_dd_worsening_pct,
            "require_modal_evaluation": True,
            "required_modal_scope": REQUIRED_MODAL_EVALUATION_SCOPE,
        },
    }


def rule_deltas_improve_baseline(
    baseline_metrics: Dict[str, Any],
    candidate_metrics: Dict[str, Any],
    stability_score: float,
    statistical_validation: Optional[Dict[str, Any]] = None,
    modal_evaluation: Optional[Dict[str, Any]] = None,
    *,
    max_dd_worsening_pct: float = 1.0,
    min_stability: float = 0.5,
) -> bool:
    """Fail-closed proposal gate requiring economic improvement, stability, and statistical significance."""
    gate = evaluate_proposal_gate(
        baseline_metrics,
        candidate_metrics,
        stability_score,
        statistical_validation=statistical_validation,
        modal_evaluation=modal_evaluation,
        max_dd_worsening_pct=max_dd_worsening_pct,
        min_stability=min_stability,
    )
    return bool(gate["eligible"])


def _compute_rsi(close: pd.Series, window: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0).rolling(window, min_periods=window).mean()
    loss = (-delta.clip(upper=0.0)).rolling(window, min_periods=window).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def compute_signal_series(df: pd.DataFrame, params: Dict[str, float]) -> np.ndarray:
    """
    Causal signal generator: position[t] uses strictly information up to bar t close
    (and is applied to bar t+1 close-to-close return to guarantee zero lookahead).
    """
    close = _adjusted_close_series(df).astype(float)
    volume = pd.to_numeric(df["Volume"], errors="coerce").reindex(close.index).fillna(0.0).astype(float)
    n = len(close)
    if n < 25:
        return np.zeros(n, dtype=float)

    ema20 = close.ewm(span=20, adjust=False).mean()
    avg_vol20 = volume.rolling(20, min_periods=10).mean().replace(0.0, np.nan)
    rvol = (volume / avg_vol20).fillna(1.0)
    rsi = _compute_rsi(close, window=14)

    stop_ext_pct = float(params.get("trailing_stop_vwap_ext_pct", 2.0))
    rsi_gate = float(params.get("rsi_overbought_gate", 75.0))
    rvol_min = float(params.get("rvol_breakout_min", 1.5))

    close_arr = close.values
    ema_arr = ema20.values
    rvol_arr = rvol.values
    rsi_arr = rsi.values

    sig = np.zeros(n, dtype=float)
    in_pos = False
    peak_px = 0.0
    for t in range(20, n):
        px = close_arr[t]
        if not math.isfinite(px) or px <= 0.0:
            in_pos = False
            peak_px = 0.0
            continue
        if not in_pos:
            if px > ema_arr[t] and rvol_arr[t] >= rvol_min and rsi_arr[t] < rsi_gate:
                in_pos = True
                peak_px = px
                sig[t] = 1.0
        else:
            peak_px = max(peak_px, px)
            drawdown_from_peak_pct = ((peak_px - px) / peak_px) * 100.0 if peak_px > 0 else 0.0
            vwap_ext_breach = px < ema_arr[t] and (((ema_arr[t] - px) / ema_arr[t]) * 100.0) >= stop_ext_pct
            if rsi_arr[t] >= rsi_gate or drawdown_from_peak_pct >= (stop_ext_pct * 1.5) or vwap_ext_breach:
                in_pos = False
                peak_px = 0.0
                sig[t] = 0.0
            else:
                sig[t] = 1.0
    return sig


def simulate_strategy_with_trades(
    df: pd.DataFrame,
    params: Dict[str, float],
    *,
    friction_hurdle_pct: float = DEFAULT_US_FRICTION_HURDLE_PCT,
) -> Tuple[np.ndarray, List[Dict[str, Any]]]:
    """
    Simulate net daily returns with next-bar execution (`signal[t-1] * ret[t]`)
    and half round-trip friction deducted on each entry/exit edge, returning
    per-trade records with exact `entry_idx` and `exit_idx` bar indices.
    """
    if df is None or df.empty or "Close" not in df.columns or "Volume" not in df.columns:
        return np.zeros(0, dtype=float), []

    close = _adjusted_close_series(df).dropna().astype(float)
    if len(close) < 25:
        return np.zeros(len(close), dtype=float), []

    work_df = df.loc[close.index]
    signals = compute_signal_series(work_df, params)
    close_arr = close.values
    raw_rets = np.zeros(len(close_arr), dtype=float)
    raw_rets[1:] = (close_arr[1:] / np.where(close_arr[:-1] > 0.0, close_arr[:-1], 1.0)) - 1.0

    # Causal shift: position active on bar t was decided at close of bar t-1
    pos = np.zeros(len(close_arr), dtype=float)
    pos[1:] = signals[:-1]

    half_cost = max(0.0, float(friction_hurdle_pct)) / 200.0
    net_rets = np.zeros(len(close_arr), dtype=float)
    trade_records: List[Dict[str, Any]] = []
    cur_trade_eq = 1.0
    was_in = False
    entry_idx = -1

    for t in range(1, len(close_arr)):
        prev_p = pos[t - 1]
        cur_p = pos[t]
        turnover = abs(cur_p - prev_p)
        cost = turnover * half_cost
        step_r = (cur_p * raw_rets[t]) - cost
        net_rets[t] = step_r

        if cur_p > 0.5 and not was_in:
            cur_trade_eq = 1.0 * (1.0 + step_r)
            was_in = True
            entry_idx = t
        elif was_in and cur_p > 0.5:
            cur_trade_eq *= (1.0 + step_r)
        elif was_in and cur_p <= 0.5:
            cur_trade_eq *= (1.0 - cost)
            trade_records.append({
                "entry_idx": entry_idx,
                "exit_idx": t,
                "closed": True,
                "return": cur_trade_eq - 1.0,
            })
            was_in = False
            cur_trade_eq = 1.0
            entry_idx = -1

    if was_in:
        trade_records.append({
            "entry_idx": entry_idx,
            "exit_idx": len(close_arr) - 1,
            "closed": False,
            "return": cur_trade_eq - 1.0,
        })

    return net_rets, trade_records


def simulate_strategy_returns(
    df: pd.DataFrame,
    params: Dict[str, float],
    *,
    friction_hurdle_pct: float = DEFAULT_US_FRICTION_HURDLE_PCT,
) -> Tuple[np.ndarray, List[float]]:
    """
    Simulate net daily returns with next-bar execution (`signal[t-1] * ret[t]`)
    and half round-trip friction deducted on each entry/exit edge.
    """
    net_rets, trade_records = simulate_strategy_with_trades(
        df, params, friction_hurdle_pct=friction_hurdle_pct
    )
    return net_rets, [float(tr["return"]) for tr in trade_records]


def compute_performance_metrics(
    daily_returns: Sequence[float],
    trade_returns: Sequence[float],
) -> Dict[str, float]:
    """Compute bounded Schema v2.0 performance summary metrics (sample std ddof=1 for Sharpe)."""
    arr = np.asarray(daily_returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 5:
        return {
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "max_drawdown_pct": 0.0,
            "hit_rate_pct": 0.0,
            "profit_factor": 1.0,
        }

    mean_r = float(np.mean(arr))
    std_r = float(np.std(arr, ddof=1))
    sharpe = (mean_r / std_r) * math.sqrt(252.0) if std_r > 1e-8 else 0.0

    downside = arr[arr < 0.0]
    down_std = float(np.sqrt(np.mean(downside * downside))) if len(downside) > 0 else 0.0
    sortino = (mean_r / down_std) * math.sqrt(252.0) if down_std > 1e-8 else sharpe

    equity = np.cumprod(1.0 + np.clip(arr, -0.95, 5.0))
    peaks = np.maximum.accumulate(equity)
    dd = ((equity / np.where(peaks > 0.0, peaks, 1.0)) - 1.0) * 100.0
    max_dd = float(np.min(dd)) if len(dd) > 0 else 0.0

    trades = [float(t) for t in trade_returns if math.isfinite(t)]
    if trades:
        wins = [t for t in trades if t > 0.0]
        losses = [-t for t in trades if t < 0.0]
        hit_rate = (len(wins) / len(trades)) * 100.0
        sum_win = sum(wins)
        sum_loss = sum(losses)
        profit_factor = (sum_win / sum_loss) if sum_loss > 1e-8 else (10.0 if sum_win > 0 else 1.0)
    else:
        hit_rate = 0.0
        profit_factor = 1.0

    return {
        "sharpe_ratio": round(max(-10.0, min(20.0, sharpe)), 4),
        "sortino_ratio": round(max(-10.0, min(40.0, sortino)), 4),
        "max_drawdown_pct": round(max(-100.0, min(0.0, max_dd)), 4),
        "hit_rate_pct": round(max(0.0, min(100.0, hit_rate)), 4),
        "profit_factor": round(max(0.0, min(100.0, profit_factor)), 4),
    }


def _evaluate_params_across_slice(
    histories: Dict[str, pd.DataFrame],
    start_idx: int,
    end_idx: int,
    params: Dict[str, float],
    default_friction_pct: float,
) -> Tuple[List[float], List[float], Dict[str, float]]:
    """Run causal simulation over [0:end_idx] for warm-up/state continuity, then attribute strictly OOS [start_idx:end_idx].

    OOS trade attribution rule:
    - Only trades whose entry execution falls strictly within `[start_idx, end_idx)` (`start_idx <= entry_idx < end_idx`)
      are included in `oos_trades` (for OOS `hit_rate_pct` and `profit_factor`).
    - Trades opened before `start_idx` (even if closed inside the OOS slice) were entered in-sample and carry
      in-sample P&L; they are excluded from OOS trade stats while their OOS daily mark-to-market returns remain
      accurately reflected in `oos_slice = rets[start_idx:end_idx]`.
    """
    per_sym_rets: List[np.ndarray] = []
    oos_trades: List[float] = []
    for sym, df in histories.items():
        if len(df) < end_idx:
            continue
        sub = df.iloc[:end_idx]
        friction = EUR_OMXH_ROUND_TRIP_PCT if sym.endswith(".HE") else default_friction_pct
        rets, trade_records = simulate_strategy_with_trades(sub, params, friction_hurdle_pct=friction)
        oos_slice = rets[start_idx:end_idx]
        if len(oos_slice) > 0:
            per_sym_rets.append(oos_slice)
            for tr in trade_records:
                if start_idx <= int(tr["entry_idx"]) < end_idx:
                    oos_trades.append(float(tr["return"]))

    if not per_sym_rets:
        return [], [], compute_performance_metrics([], [])
    min_len = min(len(r) for r in per_sym_rets)
    port_daily = np.mean(np.vstack([r[-min_len:] for r in per_sym_rets]), axis=0)
    return port_daily.tolist(), oos_trades, compute_performance_metrics(port_daily, oos_trades)


def run_walk_forward_sweep(
    price_histories: Dict[str, pd.DataFrame],
    *,
    folds: int = 6,
    friction_hurdle_pct: Optional[float] = None,
    param_grid: Optional[Sequence[Dict[str, float]]] = None,
    prefer_gpu: bool = True,
    gpu_grid: Optional[bool] = None,
    bootstrap_trials: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute rolling chronological walk-forward sweep returning Schema v2.0 `backtest_evidence`.

    Chronological separation:
    - Selection folds `0 .. selection_folds - 1` perform rolling train/test walk-forward selection,
      producing stitched adaptive OOS returns (`candidate_metrics`) and selecting `modal_params`.
    - When >= 2 total folds exist, the final untouched chronological fold (`[holdout_start:min_bars]`)
      independently evaluates fixed `modal_params` vs `BASELINE_RULE_PARAMS` (`modal_evaluation`)
      so stitched adaptive metrics are never misrepresented as fixed-parameter OOS evidence.
    """
    torch_mod, device_used = _detect_torch_device(prefer_gpu=prefer_gpu)
    is_cuda = device_used.startswith("cuda")
    use_expanded_grid = bool(gpu_grid) if gpu_grid is not None else is_cuda
    eff_friction = _default_us_friction_pct() if friction_hurdle_pct is None else float(friction_hurdle_pct)

    valid_hist: Dict[str, pd.DataFrame] = {}
    for raw_sym, df in (price_histories or {}).items():
        sym = str(raw_sym or "").strip().upper()
        if sym and df is not None and not df.empty and "Close" in df.columns and "Volume" in df.columns and len(df) >= 140:
            valid_hist[sym] = df.sort_index()

    if not valid_hist:
        empty_metrics = compute_performance_metrics([], [])
        empty_sv = {
            "device_used": device_used,
            "grid_size": len(param_grid or (GPU_EXPANDED_PARAM_GRID if use_expanded_grid else DEFAULT_PARAM_GRID)),
            "oos_observations": 0,
            "bootstrap_trials": int(bootstrap_trials or (DEFAULT_GPU_BOOTSTRAP_TRIALS if is_cuda else DEFAULT_CPU_BOOTSTRAP_TRIALS)),
            "block_size": 5,
            "sharpe_scale": "daily_sample_ddof1",
            "trial_count_assumption": "conservative_grid_size_upper_bound",
            "deflated_sharpe_prob": 0.0,
            "bootstrap_p_value": 1.0,
            "bootstrap_sharpe_ci95": [0.0, 0.0],
            "bootstrap_delta_sharpe_ci95": [0.0, 0.0],
        }
        gate = evaluate_proposal_gate(empty_metrics, empty_metrics, 0.0, statistical_validation=empty_sv)
        return {
            "schema_version": "2.0",
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "google_colab_mcp",
            "notes": "Insufficient history for walk-forward backtest.",
            "protocol_06_read_only": True,
            "folds": 1,
            "universe_count": 1,
            "friction_hurdle_pct": round(eff_friction, 4),
            "baseline_metrics": empty_metrics,
            "candidate_metrics": empty_metrics,
            "stability_score": 0.0,
            "proposed_rule_deltas": [],
            "statistical_validation": empty_sv,
            "proposal_gate": gate,
            "methodology": {
                "candidate_evaluation_scope": "stitched_rolling_adaptive_oos",
                "modal_evaluation_scope": "unavailable",
                "oos_trade_attribution_rule": "entry_idx_strictly_within_oos_slice",
                "price_adjustment": "adj_close_primary_with_verified_split_fallback",
            },
        }

    min_bars = min(len(df) for df in valid_hist.values())
    eff_folds = max(2, min(int(folds or 6), max(2, (min_bars - 60) // 25)))
    train_init = max(60, min_bars // 2)
    fold_len = max(20, (min_bars - train_init) // eff_folds)

    # Reserve the final chronological fold as an untouched holdout for fixed modal_params evaluation.
    selection_folds = max(1, eff_folds - 1)

    default_grid = GPU_EXPANDED_PARAM_GRID if use_expanded_grid else DEFAULT_PARAM_GRID
    grid = list(param_grid or default_grid)
    if BASELINE_RULE_PARAMS not in grid:
        grid.insert(0, dict(BASELINE_RULE_PARAMS))

    baseline_oos_daily: List[float] = []
    baseline_trades: List[float] = []
    candidate_oos_daily: List[float] = []
    candidate_trades: List[float] = []
    chosen_keys: List[Tuple[float, float, float]] = []
    all_trial_daily_sharpes: List[float] = []

    last_selection_test_end = train_init
    for f_idx in range(selection_folds):
        train_end = train_init + (f_idx * fold_len)
        test_end = min(min_bars, train_end + fold_len)
        if test_end - train_end < 10:
            break
        last_selection_test_end = test_end

        # Baseline evaluation strictly on OOS test fold
        b_daily, b_tr, _ = _evaluate_params_across_slice(valid_hist, train_end, test_end, BASELINE_RULE_PARAMS, eff_friction)
        baseline_oos_daily.extend(b_daily)
        baseline_trades.extend(b_tr)

        # In-sample parameter selection strictly up to `train_end` (never touches test fold)
        if torch_mod is not None and (is_cuda or len(grid) > 36):
            best_params, fold_trial_sharpes = _select_best_params_batched_torch(
                torch_mod, device_used, valid_hist, train_end, grid, eff_friction
            )
            all_trial_daily_sharpes.extend(fold_trial_sharpes)
        else:
            best_params = dict(BASELINE_RULE_PARAMS)
            best_sharpe = -999.0
            for cand in grid:
                tr_daily, _, tr_metrics = _evaluate_params_across_slice(valid_hist, 25, train_end, cand, eff_friction)
                arr_tr = np.asarray(tr_daily, dtype=np.float64)
                arr_tr = arr_tr[np.isfinite(arr_tr)]
                if len(arr_tr) >= 5:
                    s_tr = float(np.std(arr_tr, ddof=1))
                    all_trial_daily_sharpes.append(float(np.mean(arr_tr)) / s_tr if s_tr > 1e-8 else 0.0)
                if tr_metrics["sharpe_ratio"] > best_sharpe:
                    best_sharpe = tr_metrics["sharpe_ratio"]
                    best_params = dict(cand)

        c_daily, c_tr, _ = _evaluate_params_across_slice(valid_hist, train_end, test_end, best_params, eff_friction)
        candidate_oos_daily.extend(c_daily)
        candidate_trades.extend(c_tr)
        chosen_keys.append((
            float(best_params["trailing_stop_vwap_ext_pct"]),
            float(best_params["rsi_overbought_gate"]),
            float(best_params["rvol_breakout_min"]),
        ))

    baseline_metrics = compute_performance_metrics(baseline_oos_daily, baseline_trades)
    candidate_metrics = compute_performance_metrics(candidate_oos_daily, candidate_trades)
    stat_val = compute_deflated_sharpe_and_bootstrap(
        baseline_oos_daily,
        candidate_oos_daily,
        n_trials_tested=len(grid),
        trial_daily_sharpes=all_trial_daily_sharpes,
        bootstrap_trials=bootstrap_trials,
        prefer_gpu=prefer_gpu,
    )

    if chosen_keys:
        modal_key, modal_count = Counter(chosen_keys).most_common(1)[0]
        stability_score = round(modal_count / len(chosen_keys), 4)
        modal_params = {
            "trailing_stop_vwap_ext_pct": modal_key[0],
            "rsi_overbought_gate": modal_key[1],
            "rvol_breakout_min": modal_key[2],
        }
    else:
        stability_score = 0.0
        modal_params = dict(BASELINE_RULE_PARAMS)

    # Independent untouched chronological holdout evaluation of fixed `modal_params`.
    modal_evaluation: Optional[Dict[str, Any]] = None
    holdout_start = last_selection_test_end
    holdout_end = min_bars
    if holdout_end - holdout_start >= 10:
        hb_daily, hb_tr, hb_metrics = _evaluate_params_across_slice(
            valid_hist, holdout_start, holdout_end, BASELINE_RULE_PARAMS, eff_friction
        )
        hm_daily, hm_tr, hm_metrics = _evaluate_params_across_slice(
            valid_hist, holdout_start, holdout_end, modal_params, eff_friction
        )
        holdout_sv = compute_deflated_sharpe_and_bootstrap(
            hb_daily,
            hm_daily,
            n_trials_tested=len(grid),
            trial_daily_sharpes=all_trial_daily_sharpes,
            bootstrap_trials=bootstrap_trials,
            prefer_gpu=prefer_gpu,
        )
        modal_evaluation = {
            "evaluation_scope": REQUIRED_MODAL_EVALUATION_SCOPE,
            "modal_params": dict(modal_params),
            "holdout_bars": int(holdout_sv["oos_observations"]),
            "baseline_oos_trades": len(hb_tr),
            "modal_oos_trades": len(hm_tr),
            "baseline_metrics": hb_metrics,
            "modal_metrics": hm_metrics,
            "statistical_validation": holdout_sv,
        }

    proposal_gate = evaluate_proposal_gate(
        baseline_metrics,
        candidate_metrics,
        stability_score,
        statistical_validation=stat_val,
        modal_evaluation=modal_evaluation,
    )

    proposed_deltas: List[Dict[str, Any]] = []
    if proposal_gate["eligible"]:
        for param_name, rule_id in _PARAM_RULE_MAP.items():
            cur_v = BASELINE_RULE_PARAMS[param_name]
            prop_v = modal_params[param_name]
            if prop_v != cur_v:
                proposed_deltas.append({
                    "rule_id": rule_id,
                    "parameter": param_name,
                    "current_value": cur_v,
                    "proposed_value": prop_v,
                    "rationale": (
                        f"Cleared stitched OOS & untouched modal holdout gates ({len(chosen_keys)} selection folds, "
                        f"grid={len(grid)}, stability {stability_score:.2f}, DSR {stat_val['deflated_sharpe_prob']:.2f}, "
                        f"boot p={stat_val['bootstrap_p_value']:.2f}; Sharpe {baseline_metrics['sharpe_ratio']:.2f} -> "
                        f"{candidate_metrics['sharpe_ratio']:.2f})."
                    )[:300],
                })

    return {
        "schema_version": "2.0",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "google_colab_mcp",
        "notes": (
            f"Read-only Protocol 06 walk-forward evidence across {len(valid_hist)} ticker(s), "
            f"{max(1, len(chosen_keys))} chronological selection fold(s) + untouched modal holdout, "
            f"{len(grid)} grid combos ({device_used})."
        ),
        "protocol_06_read_only": True,
        "folds": max(1, min(100, len(chosen_keys) + (1 if modal_evaluation is not None else 0))),
        "universe_count": max(1, min(2000, len(valid_hist))),
        "friction_hurdle_pct": round(max(0.0, min(10.0, eff_friction)), 4),
        "baseline_metrics": baseline_metrics,
        "candidate_metrics": candidate_metrics,
        "stability_score": stability_score,
        "proposed_rule_deltas": proposed_deltas[:25],
        "statistical_validation": stat_val,
        "modal_evaluation": modal_evaluation,
        "proposal_gate": proposal_gate,
        "methodology": {
            "candidate_evaluation_scope": "stitched_rolling_adaptive_oos",
            "modal_evaluation_scope": "untouched_final_holdout_oos" if modal_evaluation is not None else "unavailable",
            "oos_trade_attribution_rule": "entry_idx_strictly_within_oos_slice",
            "baseline_oos_trades": len(baseline_trades),
            "candidate_oos_trades": len(candidate_trades),
            "price_adjustment": "adj_close_primary_with_verified_split_fallback",
        },
    }


def _yfinance_walk_forward_fetcher(symbols: Sequence[str], lookback_years: int = 3) -> Dict[str, pd.DataFrame]:
    import yfinance as yf

    period = f"{max(1, min(10, int(lookback_years or 3)))}y"
    out: Dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), 25):
        chunk = list(symbols[i:i + 25])
        try:
            data = yf.download(
                chunk,
                period=period,
                interval="1d",
                group_by="ticker",
                progress=False,
                threads=True,
                auto_adjust=False,
            )
        except Exception:
            continue
        if data is None or data.empty:
            continue
        if isinstance(data.columns, pd.MultiIndex):
            top_cols = set(data.columns.get_level_values(0))
            for sym in chunk:
                if sym in top_cols:
                    sub = data[sym].dropna(how="all")
                    if not sub.empty:
                        out[sym] = sub
        elif len(chunk) == 1:
            sub = data.dropna(how="all")
            if not sub.empty:
                out[chunk[0]] = sub
    return out


def run_walk_forward_job(
    job_inputs: Dict[str, Any],
    *,
    history_fetcher: Optional[Callable[[Sequence[str], int], Dict[str, pd.DataFrame]]] = None,
) -> Dict[str, Any]:
    """Run #2 Walk-Forward Rule Parameter Backtester from `job_inputs`."""
    options = job_inputs.get("options") or {}
    lookback_years = int(options.get("lookback_years") or 3)
    raw_syms = list(job_inputs.get("symbols") or [])
    for bench in ("SPY", "QQQ"):
        if bench not in raw_syms:
            raw_syms.append(bench)

    seen = set()
    symbols: List[str] = []
    for raw in raw_syms:
        sym = str(raw or "").strip().upper()
        if sym and sym not in seen and not sym.startswith("^"):
            seen.add(sym)
            symbols.append(sym)

    fetcher = history_fetcher or _yfinance_walk_forward_fetcher
    histories = fetcher(symbols[:50], lookback_years)
    gpu_grid_opt = options.get("gpu_grid")
    boot_opt = options.get("bootstrap_trials")
    return run_walk_forward_sweep(
        histories,
        folds=6,
        friction_hurdle_pct=_default_us_friction_pct(),
        gpu_grid=bool(gpu_grid_opt) if gpu_grid_opt is not None else None,
        bootstrap_trials=int(boot_opt) if boot_opt is not None else None,
    )


if __name__ == "__main__":
    _inputs = globals().get("GEM_JOB_INPUTS") or {}
    _result = run_walk_forward_job(_inputs)
    print(JSON_START_MARKER + json.dumps(_result, separators=(",", ":")) + JSON_END_MARKER)
