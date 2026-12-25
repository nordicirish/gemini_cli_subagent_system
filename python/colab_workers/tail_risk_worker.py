"""
Google Colab MCP Worker (GPU Prototype #1):
Fat-Tail Portfolio Monte Carlo, CVaR & Stop-Slippage Simulator.

Runs on Google Colab T4/L4 GPU via PyTorch CUDA (with transparent NumPy CPU fallback
for local tests and offline runs). Consumes strictly zero-secret inputs: normalized
`portfolio_weights_pct` and public daily OHLCV histories (no cash balances, share
counts, or account identifiers).

Outputs a fail-closed Schema v2.0 `tail_risk` artifact:
- Normal-regime and VIX>30 stress-regime portfolio VaR / CVaR (1d, 5d, 20d)
  under correlated Student-t + Merton Poisson jump-diffusion paths
- Exact Euler Marginal CVaR decomposition per holding
- Counterfactual 15%-trim 5d 99% CVaR reduction per holding
- Overnight / 1-day gap-through-stop probabilities (-2% and -5% stops)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

JSON_START_MARKER = "<<<GEM_COLAB_JSON_START>>>"
JSON_END_MARKER = "<<<GEM_COLAB_JSON_END>>>"

DEFAULT_GPU_PATHS = 100_000
DEFAULT_CPU_PATHS = 10_000
MAX_SIM_PATHS = 1_000_000
MIN_SIM_PATHS = 1_000
MAX_HORIZON_DAYS = 20
STRESS_CORR_TARGET = 0.85
STRESS_VOL_MULT = 1.50
CHUNK_SIZE = 50_000


def _detect_torch_device(prefer_gpu: bool = True) -> Tuple[Any, str]:
    """Returns `(torch_module_or_None, device_label)` without requiring PyTorch locally."""
    if not prefer_gpu:
        return None, "cpu_numpy"
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return torch, f"cuda:{torch.cuda.get_device_name(0)}"
        return torch, "cpu_torch"
    except Exception:
        return None, "cpu_numpy"


def _nearest_psd_cholesky(corr: np.ndarray, floor: float = 1e-4) -> np.ndarray:
    """Projects a symmetric correlation matrix onto PSD space and returns its Cholesky factor."""
    sym = 0.5 * (corr + corr.T)
    eigvals, eigvecs = np.linalg.eigh(sym)
    eigvals = np.maximum(eigvals, floor)
    psd = (eigvecs * eigvals) @ eigvecs.T
    d = np.sqrt(np.maximum(np.diag(psd), floor))
    psd = psd / np.outer(d, d)
    np.fill_diagonal(psd, 1.0)
    return np.linalg.cholesky(psd + np.eye(psd.shape[0]) * 1e-6)


def _calibrate_return_panel(
    price_histories: Dict[str, pd.DataFrame],
    weights_pct: Dict[str, float],
) -> Dict[str, Any]:
    """Calibrates aligned daily log-returns, Student-t df, Merton jump params, and correlation."""
    clean_weights: Dict[str, float] = {}
    for raw_sym, raw_w in (weights_pct or {}).items():
        sym = str(raw_sym or "").strip().upper()
        try:
            w = float(raw_w)
        except (TypeError, ValueError):
            continue
        if sym and math.isfinite(w) and w > 0.0 and sym in price_histories:
            clean_weights[sym] = w

    if not clean_weights:
        # Equal-weight fallback across valid histories if weights omitted
        weight_basis = "EQUAL_WEIGHT_FALLBACK"
        for raw_sym, df in (price_histories or {}).items():
            sym = str(raw_sym or "").strip().upper()
            if sym and df is not None and not df.empty and "Close" in df.columns and len(df) >= 30:
                clean_weights[sym] = 1.0
    else:
        weight_basis = None

    symbols: List[str] = []
    close_series: Dict[str, pd.Series] = {}
    gap_series: Dict[str, pd.Series] = {}
    for sym in sorted(clean_weights.keys()):
        df = price_histories.get(sym)
        if df is None or df.empty or "Close" not in df.columns:
            continue
        c = pd.to_numeric(df["Close"], errors="coerce").dropna()
        c = c[c > 0.0]
        if len(c) < 30:
            continue
        # Normalize index to date strings for clean cross-asset alignment
        c_idx = pd.Series(c.values.astype(float), index=pd.Index([str(x)[:10] for x in c.index]))
        c_idx = c_idx[~c_idx.index.duplicated(keep="last")].sort_index()
        close_series[sym] = c_idx
        if "Open" in df.columns:
            o = pd.to_numeric(df["Open"], errors="coerce").reindex(df.index)
            o_idx = pd.Series(o.values.astype(float), index=pd.Index([str(x)[:10] for x in df.index]))
            o_idx = o_idx[~o_idx.index.duplicated(keep="last")].reindex(c_idx.index)
            prev_c = c_idx.shift(1)
            valid_gap = (o_idx > 0.0) & (prev_c > 0.0) & o_idx.notna() & prev_c.notna()
            gaps = np.where(valid_gap, (o_idx / prev_c) - 1.0, np.nan)
            gap_series[sym] = pd.Series(gaps, index=c_idx.index).dropna()
        symbols.append(sym)

    if not symbols:
        return {"symbols": []}

    price_df = pd.DataFrame(close_series).sort_index().ffill().dropna()
    log_rets_df = np.log(price_df / price_df.shift(1)).dropna()
    if len(log_rets_df) < 20:
        return {"symbols": []}

    # Keep last 252 trading sessions (or all available up to 504) for current regime fidelity
    log_rets_df = log_rets_df.iloc[-504:]
    ret_mat = log_rets_df[symbols].values.astype(np.float64)  # [T, N]
    n_obs, n_assets = ret_mat.shape

    w_raw = np.array([clean_weights[s] for s in symbols], dtype=np.float64)
    w_norm = w_raw / np.sum(w_raw)

    mu = np.mean(ret_mat, axis=0)
    sigma = np.std(ret_mat, axis=0, ddof=1)
    sigma = np.where(sigma > 1e-6, sigma, 1e-4)

    # Estimate empirical excess kurtosis & Student-t degrees of freedom
    z_emp = (ret_mat - mu) / sigma
    kurt_excess = np.mean(z_emp ** 4, axis=0) - 3.0
    port_emp = ret_mat @ w_norm
    p_std = float(np.std(port_emp, ddof=1)) or 1e-4
    port_kurt = float(np.mean(((port_emp - np.mean(port_emp)) / p_std) ** 4) - 3.0)
    eff_df = float(np.clip(4.0 + 6.0 / max(port_kurt, 0.25), 3.5, 30.0))

    # Merton jump-diffusion calibration from |z| > 3.0 tail sessions
    jump_prob = np.zeros(n_assets, dtype=np.float64)
    jump_mu = np.zeros(n_assets, dtype=np.float64)
    jump_sig = np.zeros(n_assets, dtype=np.float64)
    avg_jump_down = np.zeros(n_assets, dtype=np.float64)
    emp_gap_2pct = np.zeros(n_assets, dtype=np.float64)
    emp_gap_5pct = np.zeros(n_assets, dtype=np.float64)

    for j, sym in enumerate(symbols):
        col = ret_mat[:, j]
        tail_mask = np.abs(col - mu[j]) > (3.0 * sigma[j])
        n_jumps = int(np.sum(tail_mask))
        # Laplace-smoothed daily jump intensity capped at 8%
        jump_prob[j] = float(np.clip((n_jumps + 0.5) / (n_obs + 25.0), 0.002, 0.08))
        if n_jumps >= 2:
            j_vals = col[tail_mask] - mu[j]
            jump_mu[j] = float(np.clip(np.mean(j_vals), -0.25, 0.10))
            jump_sig[j] = float(np.clip(np.std(j_vals, ddof=1), 0.01, 0.25))
            neg_j = j_vals[j_vals < 0.0]
            avg_jump_down[j] = float(np.mean(neg_j)) if len(neg_j) > 0 else float(-2.5 * sigma[j])
        else:
            jump_mu[j] = float(np.clip(-1.5 * sigma[j], -0.15, -0.01))
            jump_sig[j] = float(np.clip(1.5 * sigma[j], 0.01, 0.15))
            avg_jump_down[j] = float(-2.5 * sigma[j])

        # Empirical overnight gap stats if Open available, else 1d simple return
        g = gap_series.get(sym)
        if g is not None and len(g) >= 20:
            g_arr = g.values
            emp_gap_2pct[j] = float(np.mean(g_arr <= -0.02))
            emp_gap_5pct[j] = float(np.mean(g_arr <= -0.05))
        else:
            simple_r = np.expm1(col)
            emp_gap_2pct[j] = float(np.mean(simple_r <= -0.02))
            emp_gap_5pct[j] = float(np.mean(simple_r <= -0.05))

    # Shrink correlation slightly (5%) toward identity for numerical stability
    if n_assets == 1:
        corr = np.ones((1, 1), dtype=np.float64)
        stress_corr = np.ones((1, 1), dtype=np.float64)
    else:
        raw_corr = np.corrcoef(ret_mat, rowvar=False)
        raw_corr = np.nan_to_num(raw_corr, nan=0.0, posinf=0.0, neginf=0.0)
        corr = 0.95 * raw_corr + 0.05 * np.eye(n_assets)
        np.fill_diagonal(corr, 1.0)
        # Stress correlation: push off-diagonal toward STRESS_CORR_TARGET (0.85)
        stress_corr = np.minimum(0.95, 0.5 * corr + 0.5 * STRESS_CORR_TARGET)
        np.fill_diagonal(stress_corr, 1.0)

    # Remove jump variance contribution from diffusion sigma so total variance isn't double-counted
    jump_var = jump_prob * (jump_sig ** 2 + jump_mu ** 2)
    diff_sigma = np.sqrt(np.maximum((sigma ** 2) - 0.5 * jump_var, (0.5 * sigma) ** 2))

    # Empirical annualized portfolio vol
    cov_mat = np.outer(sigma, sigma) * corr
    port_ann_vol = float(np.sqrt(max(0.0, float(w_norm @ cov_mat @ w_norm))) * math.sqrt(252.0))

    return {
        "symbols": symbols,
        "sessions_used": int(n_obs),
        "weights": w_norm,
        "mu": mu,
        "sigma": sigma,
        "diff_sigma": diff_sigma,
        "eff_df": eff_df,
        "jump_prob": jump_prob,
        "jump_mu": jump_mu,
        "jump_sig": jump_sig,
        "avg_jump_down": avg_jump_down,
        "emp_gap_2pct": emp_gap_2pct,
        "emp_gap_5pct": emp_gap_5pct,
        "chol_normal": _nearest_psd_cholesky(corr),
        "chol_stress": _nearest_psd_cholesky(stress_corr),
        "port_ann_vol": port_ann_vol,
        "kurt_excess": kurt_excess,
        "weight_basis_fallback": weight_basis,
    }


def _simulate_horizons_torch(
    torch_mod: Any,
    device_str: str,
    *,
    n_paths: int,
    mu: np.ndarray,
    diff_sigma: np.ndarray,
    chol: np.ndarray,
    eff_df: float,
    jump_prob: np.ndarray,
    jump_mu: np.ndarray,
    jump_sig: np.ndarray,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    GPU-accelerated (PyTorch CUDA or CPU) correlated Student-t + Merton jump-diffusion paths.
    Returns simple asset return arrays `(r1, r5, r20)` each of shape `[n_paths, n_assets]`.
    """
    dev = torch_mod.device("cuda" if device_str.startswith("cuda") else "cpu")
    gen = torch_mod.Generator(device=dev)
    gen.manual_seed(int(seed))

    n_assets = len(mu)
    mu_t = torch_mod.tensor(mu, dtype=torch_mod.float32, device=dev)
    sig_t = torch_mod.tensor(diff_sigma, dtype=torch_mod.float32, device=dev)
    chol_t = torch_mod.tensor(chol.T, dtype=torch_mod.float32, device=dev)  # [N, N]
    jp_t = torch_mod.tensor(jump_prob, dtype=torch_mod.float32, device=dev)
    jmu_t = torch_mod.tensor(jump_mu, dtype=torch_mod.float32, device=dev)
    jsig_t = torch_mod.tensor(jump_sig, dtype=torch_mod.float32, device=dev)
    t_scale = math.sqrt((eff_df - 2.0) / eff_df) if eff_df > 2.01 else 1.0

    r1_chunks: List[np.ndarray] = []
    r5_chunks: List[np.ndarray] = []
    r20_chunks: List[np.ndarray] = []

    gamma_dist = torch_mod.distributions.Gamma(
        torch_mod.tensor(eff_df / 2.0, dtype=torch_mod.float32, device=dev),
        torch_mod.tensor(eff_df / 2.0, dtype=torch_mod.float32, device=dev),
    )

    remaining = int(n_paths)
    while remaining > 0:
        bs = min(CHUNK_SIZE, remaining)
        remaining -= bs

        # z: [bs, 20, N]
        z = torch_mod.randn((bs, MAX_HORIZON_DAYS, n_assets), generator=gen, device=dev, dtype=torch_mod.float32)
        corr_z = torch_mod.matmul(z, chol_t)

        # Shared market-wide Student-t variance scaling per path/day creates realistic cross-asset tail co-movement
        w_chi = gamma_dist.sample((bs, MAX_HORIZON_DAYS, 1)).clamp(min=1e-4)
        t_shocks = corr_z * (t_scale / torch_mod.sqrt(w_chi))

        # Independent Merton jump events per asset/day
        u_jump = torch_mod.rand((bs, MAX_HORIZON_DAYS, n_assets), generator=gen, device=dev, dtype=torch_mod.float32)
        has_jump = (u_jump < jp_t).to(torch_mod.float32)
        jump_size = jmu_t + jsig_t * torch_mod.randn(
            (bs, MAX_HORIZON_DAYS, n_assets), generator=gen, device=dev, dtype=torch_mod.float32
        )

        # Compensate drift for mean jump so expected drift stays faithful
        step_log_r = (mu_t - jp_t * jmu_t) + sig_t * t_shocks + has_jump * jump_size
        cum_log = torch_mod.cumsum(step_log_r, dim=1)

        r1 = torch_mod.expm1(cum_log[:, 0, :].clamp(min=-4.0, max=4.0)).cpu().numpy()
        r5 = torch_mod.expm1(cum_log[:, 4, :].clamp(min=-4.0, max=4.0)).cpu().numpy()
        r20 = torch_mod.expm1(cum_log[:, 19, :].clamp(min=-4.0, max=4.0)).cpu().numpy()
        r1_chunks.append(r1)
        r5_chunks.append(r5)
        r20_chunks.append(r20)

    return np.vstack(r1_chunks), np.vstack(r5_chunks), np.vstack(r20_chunks)


def _simulate_horizons_numpy(
    *,
    n_paths: int,
    mu: np.ndarray,
    diff_sigma: np.ndarray,
    chol: np.ndarray,
    eff_df: float,
    jump_prob: np.ndarray,
    jump_mu: np.ndarray,
    jump_sig: np.ndarray,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Deterministic vectorized NumPy fallback with identical Student-t + Merton jump math."""
    rng = np.random.default_rng(int(seed))
    n_assets = len(mu)
    t_scale = math.sqrt((eff_df - 2.0) / eff_df) if eff_df > 2.01 else 1.0
    chol_t = chol.T

    r1_chunks: List[np.ndarray] = []
    r5_chunks: List[np.ndarray] = []
    r20_chunks: List[np.ndarray] = []

    remaining = int(n_paths)
    while remaining > 0:
        bs = min(CHUNK_SIZE, remaining)
        remaining -= bs

        z = rng.standard_normal((bs, MAX_HORIZON_DAYS, n_assets))
        corr_z = z @ chol_t
        w_chi = np.maximum(rng.gamma(eff_df / 2.0, 2.0 / eff_df, size=(bs, MAX_HORIZON_DAYS, 1)), 1e-4)
        t_shocks = corr_z * (t_scale / np.sqrt(w_chi))

        has_jump = (rng.random((bs, MAX_HORIZON_DAYS, n_assets)) < jump_prob).astype(np.float64)
        jump_size = jump_mu + jump_sig * rng.standard_normal((bs, MAX_HORIZON_DAYS, n_assets))

        step_log_r = (mu - jump_prob * jump_mu) + diff_sigma * t_shocks + has_jump * jump_size
        cum_log = np.cumsum(step_log_r, axis=1)

        r1_chunks.append(np.expm1(np.clip(cum_log[:, 0, :], -4.0, 4.0)))
        r5_chunks.append(np.expm1(np.clip(cum_log[:, 4, :], -4.0, 4.0)))
        r20_chunks.append(np.expm1(np.clip(cum_log[:, 19, :], -4.0, 4.0)))

    return np.vstack(r1_chunks), np.vstack(r5_chunks), np.vstack(r20_chunks)


def _var_cvar_pct(port_returns: np.ndarray, alpha: float) -> Tuple[float, float]:
    """Returns `(VaR_pct, CVaR_pct)` in `[-100.0, 0.0]` for left-tail probability `alpha` (e.g. 0.05 or 0.01)."""
    q = float(np.quantile(port_returns, alpha))
    tail = port_returns[port_returns <= q]
    cvar = float(np.mean(tail)) if len(tail) > 0 else q
    return (
        round(max(-100.0, min(0.0, q * 100.0)), 4),
        round(max(-100.0, min(0.0, cvar * 100.0)), 4),
    )


def run_tail_risk_simulation(
    price_histories: Dict[str, pd.DataFrame],
    portfolio_weights_pct: Dict[str, float],
    *,
    n_paths: Optional[int] = None,
    prefer_gpu: bool = True,
    seed: int = 42,
    weight_basis: Optional[str] = None,
    unpriced_excluded: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Calibrates and runs fat-tail Student-t + Merton jump-diffusion Monte Carlo simulation,
    returning a fail-closed Schema v2.0 `tail_risk` artifact.
    """
    torch_mod, device_used = _detect_torch_device(prefer_gpu=prefer_gpu)
    is_cuda = device_used.startswith("cuda")
    eff_paths = int(n_paths) if n_paths is not None else (DEFAULT_GPU_PATHS if is_cuda else DEFAULT_CPU_PATHS)
    eff_paths = max(MIN_SIM_PATHS, min(MAX_SIM_PATHS, eff_paths))

    clean_unpriced = sorted({
        str(s or "").strip().upper()
        for s in (unpriced_excluded or ())
        if str(s or "").strip() and not str(s or "").strip().startswith("^")
    })
    cal = _calibrate_return_panel(price_histories, portfolio_weights_pct)
    eff_weight_basis = cal.get("weight_basis_fallback") or (
        str(weight_basis).strip().upper() if weight_basis else None
    )
    symbols: List[str] = cal.get("symbols") or []
    if not symbols:
        empty_out: Dict[str, Any] = {
            "schema_version": "2.0",
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "google_colab_mcp",
            "notes": "Insufficient aligned daily history for tail-risk simulation.",
            "device_used": device_used,
            "n_paths": eff_paths,
            "sessions_used": 0,
            "portfolio": {
                "ann_vol_pct": 0.0,
                "effective_df": 6.0,
                "var_95_1d_pct": 0.0,
                "cvar_95_1d_pct": 0.0,
                "cvar_99_1d_pct": 0.0,
                "var_95_5d_pct": 0.0,
                "cvar_95_5d_pct": 0.0,
                "cvar_99_5d_pct": 0.0,
                "var_95_20d_pct": 0.0,
                "cvar_95_20d_pct": 0.0,
                "cvar_99_20d_pct": 0.0,
                "stress_vix30_cvar_95_5d_pct": 0.0,
                "stress_vix30_cvar_99_5d_pct": 0.0,
            },
            "tickers": {},
        }
        if eff_weight_basis:
            empty_out["weight_basis"] = eff_weight_basis
        if clean_unpriced:
            empty_out["unpriced_excluded"] = clean_unpriced
        return empty_out

    sim_fn = (
        (lambda **kw: _simulate_horizons_torch(torch_mod, device_used, **kw))
        if torch_mod is not None
        else _simulate_horizons_numpy
    )

    r1, r5, r20 = sim_fn(
        n_paths=eff_paths,
        mu=cal["mu"],
        diff_sigma=cal["diff_sigma"],
        chol=cal["chol_normal"],
        eff_df=cal["eff_df"],
        jump_prob=cal["jump_prob"],
        jump_mu=cal["jump_mu"],
        jump_sig=cal["jump_sig"],
        seed=seed,
    )

    # Stress simulation: VIX > 30 correlation spike (0.85 target) + 1.5x diffusion vol + 1.5x jump intensity
    s_r1, s_r5, _ = sim_fn(
        n_paths=eff_paths,
        mu=cal["mu"],
        diff_sigma=cal["diff_sigma"] * STRESS_VOL_MULT,
        chol=cal["chol_stress"],
        eff_df=max(3.5, cal["eff_df"] - 1.5),
        jump_prob=np.minimum(0.15, cal["jump_prob"] * 1.5),
        jump_mu=cal["jump_mu"],
        jump_sig=cal["jump_sig"] * 1.25,
        seed=seed + 101,
    )

    w = cal["weights"]
    p1 = r1 @ w
    p5 = r5 @ w
    p20 = r20 @ w
    sp5 = s_r5 @ w

    var95_1d, cvar95_1d = _var_cvar_pct(p1, 0.05)
    _, cvar99_1d = _var_cvar_pct(p1, 0.01)
    var95_5d, cvar95_5d = _var_cvar_pct(p5, 0.05)
    _, cvar99_5d = _var_cvar_pct(p5, 0.01)
    var95_20d, cvar95_20d = _var_cvar_pct(p20, 0.05)
    _, cvar99_20d = _var_cvar_pct(p20, 0.01)
    _, stress_cvar95_5d = _var_cvar_pct(sp5, 0.05)
    _, stress_cvar99_5d = _var_cvar_pct(sp5, 0.01)

    # Exact Euler marginal CVaR decomposition at 5d 95% tail
    q95_5d = float(np.quantile(p5, 0.05))
    tail_mask_5d = p5 <= q95_5d
    if not np.any(tail_mask_5d):
        tail_mask_5d = np.ones_like(p5, dtype=bool)
    tail_r5 = r5[tail_mask_5d]  # [M, N]

    tickers_out: Dict[str, Dict[str, Any]] = {}
    for j, sym in enumerate(symbols):
        marg_cvar95 = float(np.mean(w[j] * tail_r5[:, j])) * 100.0
        # Counterfactual 15% trim of position j moved into 0%-return cash
        w_trim = w.copy()
        w_trim[j] = w[j] * 0.85
        p5_trim = r5 @ w_trim
        _, trim_cvar99_5d = _var_cvar_pct(p5_trim, 0.01)
        # Positive number means tail loss shrank (e.g., +4.2% reduction in 99% CVaR magnitude)
        if cvar99_5d < -1e-6:
            cvar99_red_pct = ((abs(cvar99_5d) - abs(trim_cvar99_5d)) / abs(cvar99_5d)) * 100.0
        else:
            cvar99_red_pct = 0.0

        # Blend simulated 1d fat-tail drop prob and empirical overnight gap prob (50/50)
        sim_gap_2 = float(np.mean(r1[:, j] <= -0.02))
        sim_gap_5 = float(np.mean(r1[:, j] <= -0.05))
        gap_2_pct = 0.5 * (sim_gap_2 + cal["emp_gap_2pct"][j]) * 100.0
        gap_5_pct = 0.5 * (sim_gap_5 + cal["emp_gap_5pct"][j]) * 100.0

        tickers_out[sym] = {
            "weight_pct": round(float(w[j] * 100.0), 2),
            "ann_vol_pct": round(min(500.0, float(cal["sigma"][j] * math.sqrt(252.0) * 100.0)), 2),
            "jump_prob_daily_pct": round(float(cal["jump_prob"][j] * 100.0), 2),
            "avg_jump_down_pct": round(max(-100.0, min(0.0, float(cal["avg_jump_down"][j] * 100.0))), 2),
            "marginal_cvar_95_5d_pct": round(max(-100.0, min(100.0, marg_cvar95)), 4),
            "trim_15_cvar99_reduction_pct": round(max(-50.0, min(100.0, cvar99_red_pct)), 2),
            "gap_through_2pct_stop_prob_pct": round(max(0.0, min(100.0, gap_2_pct)), 2),
            "gap_through_5pct_stop_prob_pct": round(max(0.0, min(100.0, gap_5_pct)), 2),
        }

    result_out: Dict[str, Any] = {
        "schema_version": "2.0",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "google_colab_mcp",
        "notes": (
            f"Correlated Student-t (df={cal['eff_df']:.1f}) + Merton jump-diffusion Monte Carlo "
            f"({eff_paths:,} paths on {device_used}) across {len(symbols)} holding(s)."
        ),
        "device_used": device_used,
        "n_paths": eff_paths,
        "sessions_used": int(cal["sessions_used"]),
        "portfolio": {
            "ann_vol_pct": round(min(500.0, float(cal["port_ann_vol"] * 100.0)), 2),
            "effective_df": round(float(cal["eff_df"]), 2),
            "var_95_1d_pct": var95_1d,
            "cvar_95_1d_pct": cvar95_1d,
            "cvar_99_1d_pct": cvar99_1d,
            "var_95_5d_pct": var95_5d,
            "cvar_95_5d_pct": cvar95_5d,
            "cvar_99_5d_pct": cvar99_5d,
            "var_95_20d_pct": var95_20d,
            "cvar_95_20d_pct": cvar95_20d,
            "cvar_99_20d_pct": cvar99_20d,
            "stress_vix30_cvar_95_5d_pct": stress_cvar95_5d,
            "stress_vix30_cvar_99_5d_pct": stress_cvar99_5d,
        },
        "tickers": tickers_out,
    }
    if eff_weight_basis:
        result_out["weight_basis"] = eff_weight_basis
    if clean_unpriced:
        result_out["unpriced_excluded"] = clean_unpriced
    return result_out


def _yfinance_tail_risk_fetcher(symbols: Sequence[str], lookback_years: int = 2) -> Dict[str, pd.DataFrame]:
    import yfinance as yf

    period = f"{max(1, min(5, int(lookback_years or 2)))}y"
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
        if len(chunk) == 1:
            out[chunk[0]] = data
        elif isinstance(data.columns, pd.MultiIndex):
            top_cols = set(data.columns.get_level_values(0))
            for sym in chunk:
                if sym in top_cols:
                    sub = data[sym].dropna(how="all")
                    if not sub.empty:
                        out[sym] = sub
    return out


def run_tail_risk_job(
    job_inputs: Dict[str, Any],
    *,
    history_fetcher: Optional[Callable[[Sequence[str], int], Dict[str, pd.DataFrame]]] = None,
) -> Dict[str, Any]:
    """Run GPU Prototype #1 (Fat-Tail Monte Carlo & CVaR Stress Simulator) from zero-secret `job_inputs`."""
    options = job_inputs.get("options") or {}
    lookback_years = int(options.get("lookback_years") or 2)
    n_paths = options.get("n_paths")
    weights = job_inputs.get("portfolio_weights_pct") or {}

    raw_syms = list(weights.keys()) if weights else list(job_inputs.get("symbols") or [])
    seen = set()
    symbols: List[str] = []
    for raw in raw_syms:
        sym = str(raw or "").strip().upper()
        if sym and sym not in seen and not sym.startswith("^"):
            seen.add(sym)
            symbols.append(sym)

    fetcher = history_fetcher or _yfinance_tail_risk_fetcher
    histories = fetcher(symbols[:40], lookback_years) if symbols else {}
    return run_tail_risk_simulation(
        histories,
        weights,
        n_paths=int(n_paths) if n_paths is not None else None,
        weight_basis=job_inputs.get("weight_basis"),
        unpriced_excluded=job_inputs.get("unpriced_excluded"),
    )


if __name__ == "__main__":
    _inputs = globals().get("GEM_JOB_INPUTS") or {}
    _result = run_tail_risk_job(_inputs)
    print(JSON_START_MARKER + json.dumps(_result, separators=(",", ":")) + JSON_END_MARKER)
