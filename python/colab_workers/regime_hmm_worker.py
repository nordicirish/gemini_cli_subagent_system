"""
Google Colab MCP Worker: Multi-Asset 4-State HMM Regime Probabilities & Correlation-Spike Detector.

Runs multi-start Baum-Welch EM on Google Colab T4 GPU via PyTorch CUDA (with transparent
vectorized NumPy CPU fallback for local runs/tests). Consumes strictly public macro and
GICS sector ETF histories (zero portfolio weights, balances, or secrets).

Outputs a fail-closed Schema v2.0 `regime_hmm` artifact (advisory only):
- 4 semantically ordered regimes: CALM_TREND, ROTATION_CHOP, HIGH_VOL_STRESS, CRISIS_CONTAGION
- Posterior state probabilities summing to 1.0
- 5-day forward regime transition probabilities (P^5)
- 20-day cross-sector correlation level, z-score, and contagion spike warning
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

REGIME_STATES: Tuple[str, ...] = (
    "CALM_TREND",
    "ROTATION_CHOP",
    "HIGH_VOL_STRESS",
    "CRISIS_CONTAGION",
)
N_STATES = len(REGIME_STATES)

MACRO_CORE_SYMBOLS: Tuple[str, ...] = ("SPY", "QQQ", "IWM", "^VIX", "IEF", "HYG", "UUP")
SECTOR_ETF_SYMBOLS: Tuple[str, ...] = (
    "XLK", "XLF", "XLV", "XLE", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC",
)
ALL_HMM_SYMBOLS: Tuple[str, ...] = MACRO_CORE_SYMBOLS + SECTOR_ETF_SYMBOLS

STRESS_5D_ALERT_THRESHOLD_PCT = 35.0
CORR_SPIKE_LEVEL_THRESHOLD = 0.72
CORR_SPIKE_ZSCORE_THRESHOLD = 2.0


def _detect_torch_device(prefer_gpu: bool = True) -> Tuple[Any, str]:
    if not prefer_gpu:
        return None, "cpu_numpy"
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return torch, f"cuda:{torch.cuda.get_device_name(0)}"
        return torch, "cpu_torch"
    except Exception:
        return None, "cpu_numpy"


def _extract_close_series(df: Any) -> Optional[pd.Series]:
    if df is None or getattr(df, "empty", True) or "Close" not in df.columns:
        return None
    c = pd.to_numeric(df["Close"], errors="coerce").dropna()
    c = c[c > 0.0]
    if len(c) < 60:
        return None
    idx = pd.Index([str(x)[:10] for x in c.index])
    ser = pd.Series(c.values.astype(float), index=idx)
    return ser[~ser.index.duplicated(keep="last")].sort_index()


def _build_feature_panel(price_histories: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    """Builds aligned daily macro/sector feature matrix `[T, 6]` for HMM estimation."""
    closes: Dict[str, pd.Series] = {}
    for raw_sym, df in (price_histories or {}).items():
        sym = str(raw_sym or "").strip().upper()
        ser = _extract_close_series(df)
        if sym and ser is not None:
            closes[sym] = ser

    if "SPY" not in closes:
        return {"X": np.zeros((0, 6), dtype=np.float64), "symbols_used": []}

    spy = closes["SPY"]
    idx = spy.index
    spy_log_r = np.log(spy / spy.shift(1))
    spy_ret_5d = np.log(spy / spy.shift(5))
    spy_rv_20d = spy_log_r.rolling(20, min_periods=15).std() * math.sqrt(252.0) * 100.0

    # VIX level (or SPY 20d realized vol proxy when ^VIX missing)
    if "^VIX" in closes:
        vix = closes["^VIX"].reindex(idx).ffill()
    else:
        vix = spy_rv_20d.copy()

    # Credit stress: negative 20d return of HYG/IEF (positive when HY underperforms Treasuries)
    if "HYG" in closes and "IEF" in closes:
        hyg = closes["HYG"].reindex(idx).ffill()
        ief = closes["IEF"].reindex(idx).ffill()
        ratio = hyg / ief.replace(0.0, np.nan)
        credit_stress = -np.log(ratio / ratio.shift(20)) * 100.0
    else:
        credit_stress = -spy_ret_5d * 100.0

    # Cross-sector 20d average pairwise correlation & 5d dispersion
    sec_syms = [s for s in SECTOR_ETF_SYMBOLS if s in closes]
    if len(sec_syms) < 3:
        sec_syms = [s for s in ("SPY", "QQQ", "IWM", "IEF", "HYG", "UUP") if s in closes]

    sec_df = pd.DataFrame({s: closes[s].reindex(idx).ffill() for s in sec_syms})
    sec_rets = np.log(sec_df / sec_df.shift(1))
    sec_ret_5d = np.log(sec_df / sec_df.shift(5))
    sector_disp_5d = sec_ret_5d.std(axis=1) * 100.0 if sec_df.shape[1] >= 2 else pd.Series(0.0, index=idx)

    # Rolling 20d mean off-diagonal correlation
    n_t = len(idx)
    avg_corr = np.full(n_t, np.nan, dtype=np.float64)
    if sec_rets.shape[1] >= 2:
        mat = sec_rets.values.astype(np.float64)
        for t in range(20, n_t):
            win = mat[t - 20:t]
            valid_cols = np.all(np.isfinite(win), axis=0) & (np.std(win, axis=0) > 1e-8)
            if int(np.sum(valid_cols)) >= 2:
                cmat = np.corrcoef(win[:, valid_cols], rowvar=False)
                k = cmat.shape[0]
                off_sum = float(np.sum(cmat) - np.trace(cmat))
                avg_corr[t] = float(np.clip(off_sum / (k * (k - 1)), -1.0, 1.0))
            elif t > 20 and math.isfinite(avg_corr[t - 1]):
                avg_corr[t] = avg_corr[t - 1]
    else:
        avg_corr[:] = 0.40
    avg_corr_ser = pd.Series(avg_corr, index=idx).ffill()

    feat_df = pd.DataFrame(
        {
            "spy_ret_5d": spy_ret_5d * 100.0,
            "spy_rv_20d": spy_rv_20d,
            "vix_level": vix,
            "credit_stress": credit_stress,
            "avg_corr_20d": avg_corr_ser,
            "sector_disp_5d": sector_disp_5d,
        },
        index=idx,
    ).replace([np.inf, -np.inf], np.nan).dropna()

    # Keep up to 756 sessions (~3 years) so HMM sees multiple regimes
    feat_df = feat_df.iloc[-756:]
    if len(feat_df) < 60:
        return {"X": np.zeros((0, 6), dtype=np.float64), "symbols_used": []}

    raw_x = feat_df.values.astype(np.float64)
    mean_x = np.mean(raw_x, axis=0)
    std_x = np.std(raw_x, axis=0)
    std_x = np.where(std_x > 1e-6, std_x, 1.0)
    z_x = np.clip((raw_x - mean_x) / std_x, -6.0, 6.0)

    corr_vals = feat_df["avg_corr_20d"].values.astype(np.float64)
    latest_corr = float(corr_vals[-1])
    corr_win = corr_vals[-252:]
    corr_mean = float(np.mean(corr_win))
    corr_std = float(np.std(corr_win))
    corr_z = float((latest_corr - corr_mean) / corr_std) if corr_std > 1e-5 else 0.0

    return {
        "X": z_x,
        "sessions_used": int(len(feat_df)),
        "as_of_date": str(feat_df.index[-1]),
        "symbols_used": sorted(closes.keys()),
        "latest_corr_20d": latest_corr,
        "corr_zscore": corr_z,
        "latest_vix": float(feat_df["vix_level"].iloc[-1]),
        "latest_spy_rv_20d": float(feat_df["spy_rv_20d"].iloc[-1]),
    }


def _logsumexp_np(a: np.ndarray, axis: int = -1, keepdims: bool = False) -> np.ndarray:
    m = np.max(a, axis=axis, keepdims=True)
    out = m + np.log(np.sum(np.exp(a - m), axis=axis, keepdims=True) + 1e-300)
    return out if keepdims else np.squeeze(out, axis=axis)


def _fit_hmm_numpy(X: np.ndarray, *, n_states: int = N_STATES, n_restarts: int = 4, n_iter: int = 40, seed: int = 42) -> Dict[str, Any]:
    """Numerically stable log-space Baum-Welch EM for diagonal Gaussian HMM (NumPy fallback)."""
    T, D = X.shape
    rng = np.random.default_rng(int(seed))
    best_ll = -1e18
    best_model: Dict[str, Any] = {}

    # Stress proxy for deterministic quantile-seeded first restart
    stress_idx = X[:, 1] + X[:, 2] + X[:, 4] - 0.5 * X[:, 0]

    for restart in range(n_restarts):
        if restart == 0:
            qs = np.quantile(stress_idx, np.linspace(0.15, 0.85, n_states))
            means = np.zeros((n_states, D), dtype=np.float64)
            for k in range(n_states):
                nearest = int(np.argmin(np.abs(stress_idx - qs[k])))
                means[k] = X[nearest]
        else:
            pick = rng.choice(T, size=n_states, replace=False)
            means = X[pick].copy()

        variances = np.ones((n_states, D), dtype=np.float64)
        pi = np.full(n_states, 1.0 / n_states, dtype=np.float64)
        A = np.full((n_states, n_states), 0.15 / max(1, n_states - 1), dtype=np.float64)
        np.fill_diagonal(A, 0.85)

        prev_ll = -1e18
        gamma = np.full((T, n_states), 1.0 / n_states, dtype=np.float64)
        ll = -1e18

        for _ in range(n_iter):
            # Log emission probabilities: [T, K]
            diff = X[:, None, :] - means[None, :, :]
            log_B = -0.5 * np.sum(np.log(2.0 * math.pi * variances[None, :, :]) + (diff * diff) / variances[None, :, :], axis=2)

            log_A = np.log(np.clip(A, 1e-12, 1.0))
            log_pi = np.log(np.clip(pi, 1e-12, 1.0))

            # Forward pass
            log_alpha = np.zeros((T, n_states), dtype=np.float64)
            log_alpha[0] = log_pi + log_B[0]
            for t in range(1, T):
                log_alpha[t] = log_B[t] + _logsumexp_np(log_alpha[t - 1][:, None] + log_A, axis=0)

            ll = float(_logsumexp_np(log_alpha[-1], axis=0))

            # Backward pass
            log_beta = np.zeros((T, n_states), dtype=np.float64)
            for t in range(T - 2, -1, -1):
                log_beta[t] = _logsumexp_np(log_A + log_B[t + 1][None, :] + log_beta[t + 1][None, :], axis=1)

            log_gamma = log_alpha + log_beta
            log_gamma -= _logsumexp_np(log_gamma, axis=1, keepdims=True)
            gamma = np.exp(log_gamma)

            # Expected transitions xi summed over t=0..T-2: [K, K]
            xi_sum = np.zeros((n_states, n_states), dtype=np.float64)
            for t in range(T - 1):
                log_xi_t = log_alpha[t][:, None] + log_A + log_B[t + 1][None, :] + log_beta[t + 1][None, :]
                log_xi_t -= float(_logsumexp_np(log_xi_t.ravel(), axis=0))
                xi_sum += np.exp(log_xi_t)

            # M-step with mild Dirichlet/variance floor regularization
            pi = (gamma[0] + 0.05) / (np.sum(gamma[0]) + 0.05 * n_states)
            A_num = xi_sum + 0.05
            A = A_num / np.sum(A_num, axis=1, keepdims=True)

            g_sum = np.sum(gamma, axis=0) + 1e-6  # [K]
            means = (gamma.T @ X) / g_sum[:, None]
            diff_new = X[:, None, :] - means[None, :, :]
            variances = np.sum(gamma[:, :, None] * (diff_new * diff_new), axis=0) / g_sum[:, None]
            variances = np.maximum(variances, 0.12)

            if abs(ll - prev_ll) < 1e-4:
                break
            prev_ll = ll

        if math.isfinite(ll) and ll > best_ll:
            best_ll = ll
            best_model = {"means": means, "variances": variances, "A": A, "gamma": gamma, "ll": ll}

    return best_model


def _fit_hmm_torch(
    torch_mod: Any,
    device_str: str,
    X: np.ndarray,
    *,
    n_states: int = N_STATES,
    n_restarts: int = 12,
    n_iter: int = 45,
    seed: int = 42,
) -> Dict[str, Any]:
    """GPU-batched multi-start Baum-Welch EM across `[R_restarts, ...]` tensors on PyTorch CUDA."""
    dev = torch_mod.device("cuda" if device_str.startswith("cuda") else "cpu")
    T, D = X.shape
    R = int(n_restarts)
    X_t = torch_mod.tensor(X, dtype=torch_mod.float32, device=dev)  # [T, D]

    rng = np.random.default_rng(int(seed))
    stress_idx = X[:, 1] + X[:, 2] + X[:, 4] - 0.5 * X[:, 0]
    init_means = np.zeros((R, n_states, D), dtype=np.float32)
    qs = np.quantile(stress_idx, np.linspace(0.15, 0.85, n_states))
    for k in range(n_states):
        init_means[0, k] = X[int(np.argmin(np.abs(stress_idx - qs[k])))]
    for r in range(1, R):
        pick = rng.choice(T, size=n_states, replace=False)
        init_means[r] = X[pick]

    means = torch_mod.tensor(init_means, dtype=torch_mod.float32, device=dev)  # [R, K, D]
    variances = torch_mod.ones((R, n_states, D), dtype=torch_mod.float32, device=dev)
    pi = torch_mod.full((R, n_states), 1.0 / n_states, dtype=torch_mod.float32, device=dev)
    A_base = np.full((n_states, n_states), 0.15 / max(1, n_states - 1), dtype=np.float32)
    np.fill_diagonal(A_base, 0.85)
    A = torch_mod.tensor(A_base, dtype=torch_mod.float32, device=dev).unsqueeze(0).repeat(R, 1, 1)  # [R, K, K]

    log_2pi = math.log(2.0 * math.pi)
    gamma = torch_mod.full((R, T, n_states), 1.0 / n_states, dtype=torch_mod.float32, device=dev)
    ll = torch_mod.full((R,), -1e18, dtype=torch_mod.float32, device=dev)

    for _ in range(n_iter):
        # X_t: [1, T, 1, D], means: [R, 1, K, D] -> diff: [R, T, K, D]
        diff = X_t.view(1, T, 1, D) - means.unsqueeze(1)
        log_B = -0.5 * (
            log_2pi * D
            + torch_mod.log(variances.unsqueeze(1)).sum(dim=-1)
            + ((diff * diff) / variances.unsqueeze(1)).sum(dim=-1)
        )  # [R, T, K]

        log_A = torch_mod.log(A.clamp(min=1e-7))
        log_pi = torch_mod.log(pi.clamp(min=1e-7))

        # Forward: [R, T, K]
        log_alpha = torch_mod.empty((R, T, n_states), dtype=torch_mod.float32, device=dev)
        log_alpha[:, 0, :] = log_pi + log_B[:, 0, :]
        for t in range(1, T):
            # [R, K, 1] + [R, K, K] -> logsumexp dim=1 -> [R, K]
            log_alpha[:, t, :] = log_B[:, t, :] + torch_mod.logsumexp(log_alpha[:, t - 1, :].unsqueeze(2) + log_A, dim=1)

        ll = torch_mod.logsumexp(log_alpha[:, -1, :], dim=1)  # [R]

        # Backward: [R, T, K]
        log_beta = torch_mod.zeros((R, T, n_states), dtype=torch_mod.float32, device=dev)
        for t in range(T - 2, -1, -1):
            log_beta[:, t, :] = torch_mod.logsumexp(
                log_A + (log_B[:, t + 1, :] + log_beta[:, t + 1, :]).unsqueeze(1), dim=2
            )

        log_gamma = log_alpha + log_beta
        log_gamma = log_gamma - torch_mod.logsumexp(log_gamma, dim=2, keepdim=True)
        gamma = torch_mod.exp(log_gamma)  # [R, T, K]

        # Batched xi_sum across all T-1 steps: [R, T-1, K, K]
        log_xi = (
            log_alpha[:, :-1, :].unsqueeze(3)
            + log_A.unsqueeze(1)
            + (log_B[:, 1:, :] + log_beta[:, 1:, :]).unsqueeze(2)
        )
        log_xi = log_xi - torch_mod.logsumexp(log_xi.reshape(R, T - 1, n_states * n_states), dim=2).view(R, T - 1, 1, 1)
        xi_sum = torch_mod.exp(log_xi).sum(dim=1)  # [R, K, K]

        # M-step
        pi = (gamma[:, 0, :] + 0.05) / (gamma[:, 0, :].sum(dim=1, keepdim=True) + 0.05 * n_states)
        A_num = xi_sum + 0.05
        A = A_num / A_num.sum(dim=2, keepdim=True)

        g_sum = gamma.sum(dim=1) + 1e-6  # [R, K]
        means = torch_mod.matmul(gamma.transpose(1, 2), X_t.unsqueeze(0)) / g_sum.unsqueeze(2)  # [R, K, D]
        diff_new = X_t.view(1, T, 1, D) - means.unsqueeze(1)
        variances = (gamma.unsqueeze(3) * (diff_new * diff_new)).sum(dim=1) / g_sum.unsqueeze(2)
        variances = variances.clamp(min=0.12)

    ll_np = ll.detach().cpu().numpy()
    finite_mask = np.isfinite(ll_np)
    best_r = int(np.argmax(np.where(finite_mask, ll_np, -1e18)))
    return {
        "means": means[best_r].detach().cpu().numpy().astype(np.float64),
        "variances": variances[best_r].detach().cpu().numpy().astype(np.float64),
        "A": A[best_r].detach().cpu().numpy().astype(np.float64),
        "gamma": gamma[best_r].detach().cpu().numpy().astype(np.float64),
        "ll": float(ll_np[best_r]),
    }


def run_regime_hmm_analysis(
    price_histories: Dict[str, pd.DataFrame],
    *,
    prefer_gpu: bool = True,
    seed: int = 42,
) -> Dict[str, Any]:
    """Fits the 4-state multi-asset HMM and returns a Schema v2.0 `regime_hmm` artifact."""
    torch_mod, device_used = _detect_torch_device(prefer_gpu=prefer_gpu)
    is_cuda = device_used.startswith("cuda")

    panel = _build_feature_panel(price_histories)
    X = panel.get("X")
    if X is None or len(X) < 60:
        return {
            "schema_version": "2.0",
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "google_colab_mcp",
            "notes": "Insufficient aligned macro/sector history for HMM regime estimation.",
            "advisory_only": True,
            "device_used": device_used,
            "sessions_used": 0,
            "current_state": "ROTATION_CHOP",
            "state_probs": {s: 0.25 for s in REGIME_STATES},
            "p_stress_or_crisis_5d_pct": 50.0,
            "p_regime_shift_5d_pct": 50.0,
            "avg_corr_20d": 0.4,
            "corr_zscore": 0.0,
            "correlation_spike_warning": False,
            "stress_early_warning": False,
        }

    model = (
        _fit_hmm_torch(torch_mod, device_used, X, n_restarts=12, seed=seed)
        if (torch_mod is not None and is_cuda)
        else _fit_hmm_numpy(X, n_restarts=4, seed=seed)
    )

    means = model["means"]  # [K, 6] -> [spy_ret_5d, spy_rv_20d, vix, credit_stress, avg_corr, disp]
    A_raw = model["A"]
    gamma_raw = model["gamma"]

    # Deterministic ordering from calmest -> most stressed using composite state severity score
    severity = means[:, 1] + means[:, 2] + 0.75 * means[:, 3] + 0.75 * means[:, 4] - 0.5 * means[:, 0]
    order = np.argsort(severity)  # ascending: CALM_TREND -> ROTATION_CHOP -> HIGH_VOL_STRESS -> CRISIS_CONTAGION

    A = A_raw[np.ix_(order, order)]
    # Ensure stochastic rows
    A = np.clip(A, 0.0, 1.0)
    A = A / np.sum(A, axis=1, keepdims=True)

    cur_probs = gamma_raw[-1, order]
    cur_probs = np.clip(cur_probs, 0.0, 1.0)
    cur_probs = cur_probs / max(1e-12, float(np.sum(cur_probs)))

    cur_idx = int(np.argmax(cur_probs))
    current_state = REGIME_STATES[cur_idx]

    # 5-day forward state distribution: pi_{t+5} = pi_t @ A^5
    A5 = np.linalg.matrix_power(A, 5)
    fwd_5d = cur_probs @ A5
    fwd_5d = np.clip(fwd_5d, 0.0, 1.0)
    fwd_5d = fwd_5d / max(1e-12, float(np.sum(fwd_5d)))

    p_stress_5d_pct = float((fwd_5d[2] + fwd_5d[3]) * 100.0)
    p_shift_5d_pct = float((1.0 - fwd_5d[cur_idx]) * 100.0)

    avg_corr_20d = float(np.clip(panel["latest_corr_20d"], -1.0, 1.0))
    corr_zscore = float(np.clip(panel["corr_zscore"], -10.0, 10.0))
    corr_spike = bool(avg_corr_20d >= CORR_SPIKE_LEVEL_THRESHOLD or corr_zscore >= CORR_SPIKE_ZSCORE_THRESHOLD)
    stress_warn = bool(p_stress_5d_pct >= STRESS_5D_ALERT_THRESHOLD_PCT or corr_spike or current_state in {"HIGH_VOL_STRESS", "CRISIS_CONTAGION"})

    state_probs_map = {REGIME_STATES[i]: round(float(cur_probs[i]), 4) for i in range(N_STATES)}
    # Re-normalize rounding residual onto dominant state so sum is exact 1.0000
    residual = round(1.0 - sum(state_probs_map.values()), 4)
    state_probs_map[current_state] = round(max(0.0, min(1.0, state_probs_map[current_state] + residual)), 4)

    return {
        "schema_version": "2.0",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "google_colab_mcp",
        "notes": (
            f"4-state multi-asset HMM across {len(panel['symbols_used'])} macro/sector ETFs "
            f"({panel['sessions_used']} sessions on {device_used}); current={current_state} "
            f"({state_probs_map[current_state] * 100:.0f}%), 5d stress/crisis={p_stress_5d_pct:.1f}%."
        ),
        "advisory_only": True,
        "device_used": device_used,
        "sessions_used": int(panel["sessions_used"]),
        "current_state": current_state,
        "state_probs": state_probs_map,
        "p_stress_or_crisis_5d_pct": round(max(0.0, min(100.0, p_stress_5d_pct)), 2),
        "p_regime_shift_5d_pct": round(max(0.0, min(100.0, p_shift_5d_pct)), 2),
        "avg_corr_20d": round(avg_corr_20d, 4),
        "corr_zscore": round(corr_zscore, 2),
        "correlation_spike_warning": corr_spike,
        "stress_early_warning": stress_warn,
    }


def _yfinance_hmm_fetcher(symbols: Sequence[str], lookback_years: int = 3) -> Dict[str, pd.DataFrame]:
    import yfinance as yf

    period = f"{max(1, min(5, int(lookback_years or 3)))}y"
    out: Dict[str, pd.DataFrame] = {}
    syms = list(dict.fromkeys(symbols))
    try:
        data = yf.download(
            syms,
            period=period,
            interval="1d",
            group_by="ticker",
            progress=False,
            threads=True,
            auto_adjust=False,
        )
    except Exception:
        return out
    if data is None or data.empty:
        return out
    if len(syms) == 1:
        out[syms[0]] = data
    elif isinstance(data.columns, pd.MultiIndex):
        top_cols = set(data.columns.get_level_values(0))
        for sym in syms:
            if sym in top_cols:
                sub = data[sym].dropna(how="all")
                if not sub.empty:
                    out[sym] = sub
    return out


def run_regime_hmm_job(
    job_inputs: Dict[str, Any],
    *,
    history_fetcher: Optional[Callable[[Sequence[str], int], Dict[str, pd.DataFrame]]] = None,
) -> Dict[str, Any]:
    """Run Multi-Asset 4-State HMM Regime worker from strictly public macro/sector symbols."""
    options = job_inputs.get("options") or {}
    lookback_years = int(options.get("lookback_years") or 3)
    fetcher = history_fetcher or _yfinance_hmm_fetcher
    histories = fetcher(ALL_HMM_SYMBOLS, lookback_years)
    return run_regime_hmm_analysis(histories)


if __name__ == "__main__":
    _inputs = globals().get("GEM_JOB_INPUTS") or {}
    _result = run_regime_hmm_job(_inputs)
    print(JSON_START_MARKER + json.dumps(_result, separators=(",", ":")) + JSON_END_MARKER)
