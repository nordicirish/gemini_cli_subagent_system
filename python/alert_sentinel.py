"""Low-Power Free-Tier Gemini Trigger Sentinel with Automatic Model Fallback.

Runs opt-in, market-hours & event-gated passes over public market technicals
only (strictly excluding portfolio holdings, shares, WAC, and cash) to arm or
adjust `source="sentinel"` key-level triggers in AlertMonitor.
Supports automatic fallback across Gemini Free Tier models on 404/429/5xx errors
with per-model cooldown/exponential backoff and optional Antigravity fallback.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import json
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")

try:
    from alert_monitor import ALERT_MONITOR, AlertMonitor, _safe_float
except ImportError:
    from python.alert_monitor import ALERT_MONITOR, AlertMonitor, _safe_float

try:
    import thresholds
except ImportError:
    from python import thresholds

try:
    from analytics_engine import _thaw as _thaw_snapshot
except ImportError:
    try:
        from python.analytics_engine import _thaw as _thaw_snapshot
    except ImportError:
        def _thaw_snapshot(obj: Any) -> Any:
            if isinstance(obj, dict):
                return {k: _thaw_snapshot(v) for k, v in obj.items()}
            if isinstance(obj, Mapping):
                return {k: _thaw_snapshot(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)) or (isinstance(obj, Sequence) and not isinstance(obj, (str, bytes, bytearray))):
                return [_thaw_snapshot(v) for v in obj]
            return obj

DEFAULT_GEMINI_FREE_MODEL_CHAIN: List[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-2.5-flash",
]
DEFAULT_ANTIGRAVITY_FALLBACK_MODEL = "gemini-helium-low"
_RETIRED_ANTIGRAVITY_MODEL_MAP: Dict[str, str] = {
    "gemini-3.8-flash-high": "gemini-4-hydrogen-high",
    "gemini-3.8-flash-medium": "gemini-4-hydrogen-medium",
    "gemini-3.8-flash-low": "gemini-4-hydrogen-low",
    "gemini-3.8-flash": "gemini-4-hydrogen-low",
}
DEFAULT_SENTINEL_CONFIG_PATH = os.path.join("cache", "alert_sentinel_config.json")

VALID_PROVIDERS = {"deterministic", "gemini_free", "auto", "antigravity"}
DEFAULT_MOVE_PCT_THRESHOLD = 0.5


def _utc_iso(ts: Optional[float] = None) -> str:
    val = time.time() if ts is None else float(ts)
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_gemini_api_key(env_path: str = ".env") -> Optional[str]:
    """Reads GEMINI_API_KEY / GOOGLE_API_KEY from env or gitignored .env without logging it."""
    for var_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(var_name, "").strip()
        if val:
            return val
    if env_path and os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    key_name = k.strip()
                    if key_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                        secret = v.strip().strip('"').strip("'")
                        if secret:
                            return secret
        except Exception:
            return None
    return None


def _classify_provider_error(exc: Exception) -> str:
    """Classifies model invocation errors for automatic fallback & cooldown scheduling."""
    msg = str(exc or "").lower()
    if any(tok in msg for tok in ("401", "403", "api key not valid", "api_key_invalid", "permission_denied", "unauthenticated")):
        return "auth_error"
    if any(tok in msg for tok in ("404", "not found", "is not found", "not supported", "deprecated", "invalid model", "does not exist")):
        return "not_found"
    if any(tok in msg for tok in ("429", "resource_exhausted", "quota", "rate limit", "too many requests")):
        return "rate_limited"
    return "transient"


def build_public_technicals_payload(
    snapshot: Dict[str, Any],
    existing_sentinel_rules: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Builds a strictly sanitized public-technicals payload for Gemini Free Tier.

    Excludes portfolio_snapshot, shares, wac, cash balances, local_storage_state,
    and trade_lessons to uphold confidentiality on Free Tier endpoints.
    """
    snapshot = _thaw_snapshot(snapshot)
    raw_tickers = snapshot.get("tickers", []) if isinstance(snapshot, dict) else []
    public_tickers: List[Dict[str, Any]] = []
    macro_tickers: List[Dict[str, Any]] = []

    for item in raw_tickers:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("ticker") or "").strip().upper()
        if not sym or item.get("price_validity") != "VALID":
            continue
        price = _safe_float(item.get("price"))
        if price is None or price <= 0:
            continue

        fib = item.get("fib_forecast") if isinstance(item.get("fib_forecast"), dict) else {}
        compact = {
            "ticker": sym,
            "price": round(price, 4),
            "chg_pct": _safe_float(item.get("session_change_pct")),
            "vwap": _safe_float(item.get("vwap")),
            "rsi": _safe_float(item.get("rsi")),
            "rvol": _safe_float(item.get("rvol")),
            "trend": item.get("trend"),
            "macd_status": item.get("macd_status"),
            "gex": _safe_float(item.get("net_gex_total")),
            "gamma_flip": _safe_float(item.get("gamma_flip_price")),
            "fib": {
                "mode": fib.get("mode"),
                "low": fib.get("pA"),
                "hod": fib.get("pB"),
                "next_res": fib.get("next_resistance"),
                "peak_cap": fib.get("daily_peak_target"),
                "status": fib.get("daily_peak_status"),
            },
        }
        if sym.startswith("^") or sym in ("VIXY", "IEF", "UUP", "SPY", "QQQ"):
            macro_tickers.append(compact)
        else:
            public_tickers.append(compact)

    return {
        "market_status": snapshot.get("status", "UNKNOWN") if isinstance(snapshot, dict) else "UNKNOWN",
        "tickers": public_tickers[:15],
        "macro": macro_tickers[:8],
        "active_sentinel_rules": [
            {
                "ticker": r.get("ticker"),
                "metric": r.get("metric"),
                "op": r.get("op"),
                "target": r.get("target"),
                "target_ref": r.get("target_ref"),
                "label": r.get("label"),
            }
            for r in (existing_sentinel_rules or [])
        ],
    }


def _extract_sentinel_rules_from_response(raw_text: str) -> List[Dict[str, Any]]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response from Sentinel model")
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    parsed = json.loads(text)
    if isinstance(parsed, list):
        return [x for x in parsed if isinstance(x, dict)]
    if isinstance(parsed, dict):
        for key in ("triggers", "alert_triggers", "rules"):
            if isinstance(parsed.get(key), list):
                return [x for x in parsed[key] if isinstance(x, dict)]
    raise ValueError("Sentinel JSON missing 'triggers' list")


def _extract_held_tickers(snapshot: Dict[str, Any]) -> Set[str]:
    """Returns uppercase symbols with positive shares in authoritative portfolio_snapshot."""
    snap = _thaw_snapshot(snapshot) if isinstance(snapshot, (dict, Mapping)) else {}
    ssot = snap.get("local_storage_state") if ("local_storage_state" in snap and snap.get("local_storage_state") is not None) else None
    if ssot is None:
        try:
            try:
                from persistence import get_persistence_service
            except ImportError:
                from python.persistence import get_persistence_service
            ssot = _thaw_snapshot(get_persistence_service().get_ssot_data())
        except Exception:
            ssot = {}
    ms = ssot.get("mutable_state", ssot) if isinstance(ssot, dict) and isinstance(ssot.get("mutable_state"), dict) else (ssot if isinstance(ssot, dict) else {})
    rows = ms.get("portfolio_snapshot") if isinstance(ms, dict) else None
    held: Set[str] = set()
    if isinstance(rows, list):
        for pos in rows:
            if not isinstance(pos, dict):
                continue
            sym = str(pos.get("ticker") or "").strip().upper()
            sh = _safe_float(pos.get("shares"))
            if sym and sh is not None and sh > 0:
                held.add(sym)
    return held


# VWAP crosses in the first 15 minutes must hold this long before alerting (alert_monitor opening window).
OPEN_HOLD_SEC = 120

PEAK_SELL_LABEL = "Predicted Daily Peak Sell"
# A peak-sell limit must sit at least this far above spot when armed (0.1%).
PEAK_SELL_MIN_HEADROOM = 0.001
# After a peak-sell fires, re-arm for that ticker only if the new limit is this much higher (0.5%).
PEAK_SELL_REARM_STEP = 0.005
# Minimum spot separation from VWAP / Gamma Flip before arming a crossing trigger (0.15%).
VWAP_ARM_MIN_SEPARATION = 0.0015
# Minimum cooldown between VWAP or Gamma Flip alerts for the same ticker (15 min).
SENTINEL_KEY_LEVEL_COOLDOWN_SEC = 900


def _peak_sell_fired_today(events: Iterable[Dict[str, Any]], now_ts: float) -> Dict[str, float]:
    """Highest peak-sell target that already fired per ticker during the current New York session date."""
    today = datetime.fromtimestamp(now_ts, tz=NY_TZ).date()
    fired: Dict[str, float] = {}
    for ev in events or []:
        if not isinstance(ev, dict) or PEAK_SELL_LABEL not in str(ev.get("label") or ""):
            continue
        sym = str(ev.get("ticker") or "").strip().upper()
        target = _safe_float(ev.get("target_value"))
        raw_ts = str(ev.get("triggered_at_utc") or "")
        if not sym or target is None or not raw_ts:
            continue
        try:
            fired_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        if fired_dt.tzinfo is None or fired_dt.astimezone(NY_TZ).date() != today:
            continue
        fired[sym] = max(fired.get(sym, target), target)
    return fired


def filter_peak_sell_triggers(
    triggers: List[Dict[str, Any]],
    prices: Dict[str, float],
    fired_today: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Drops peak-sell triggers that would fire at once or repeat today's alert; forces a crossing op.

    A '>=' peak-sell armed at or below spot fires on the next tick; after a one-shot fires, the rule is
    pruned and re-armed, so a rising stock produced an alert every sync (AKAM: 16 alerts in 65 minutes).
    """
    out: List[Dict[str, Any]] = []
    for rule in triggers or []:
        if not isinstance(rule, dict) or PEAK_SELL_LABEL not in str(rule.get("label") or ""):
            out.append(rule)
            continue
        sym = str(rule.get("ticker") or "").strip().upper()
        target = _safe_float(rule.get("target"))
        price = _safe_float(prices.get(sym))
        if target is None or price is None or price <= 0:
            continue
        if target < price * (1.0 + PEAK_SELL_MIN_HEADROOM):
            continue
        last = fired_today.get(sym)
        if last is not None and target < last * (1.0 + PEAK_SELL_REARM_STEP):
            continue
        if rule.get("op") in (">=", None):
            rule = {**rule, "op": "crosses_above"}
        out.append(rule)
    return out


def build_deterministic_triggers(
    public_payload: Dict[str, Any],
    peak_predictor_enabled: bool = True,
    held_tickers: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Builds zero-LLM deterministic key-level triggers.

    Held positions receive exit/risk levels (Peak Sell, VWAP Breakdown/Reclaim, Fib/HOD break,
    Gamma Flip boundary). Unheld watchlist symbols receive strictly ENTRY-POINT triggers only
    (VWAP Reclaim, VWAP Pullback in UP trend, or Fib/HOD breakout) when non-overbought.
    """
    if not isinstance(public_payload, dict):
        return []

    held_set: Optional[Set[str]] = (
        {str(s).strip().upper() for s in held_tickers if str(s).strip()}
        if held_tickers is not None
        else None
    )

    vs_tickers: Dict[str, Any] = {}
    try:
        try:
            from colab_calibration import load_colab_artifact
        except ImportError:
            from python.colab_calibration import load_colab_artifact
        vs_data = load_colab_artifact("vol_surface")
        if isinstance(vs_data, dict) and isinstance(vs_data.get("tickers"), dict):
            vs_tickers = vs_data["tickers"]
    except Exception:
        vs_tickers = {}

    triggers: List[Dict[str, Any]] = []
    seen: set = set()
    per_ticker_counts: Dict[str, int] = {}
    total_cap = 16

    def _add_rule(rule: Dict[str, Any], per_cap: int = 4) -> bool:
        if len(triggers) >= total_cap:
            return False
        sym = str(rule.get("ticker") or "").strip().upper()
        target = _safe_float(rule.get("target"))
        if not sym or target is None:
            return False
        if per_ticker_counts.get(sym, 0) >= per_cap:
            return False
        key = (sym, rule.get("metric"), rule.get("op"), round(target, 2))
        if key in seen:
            return False
        seen.add(key)
        per_ticker_counts[sym] = per_ticker_counts.get(sym, 0) + 1
        triggers.append(rule)
        return True

    for item in public_payload.get("tickers") or []:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("ticker") or "").strip().upper()
        price = _safe_float(item.get("price"))
        if not sym or price is None or price <= 0:
            continue

        is_held = True if held_set is None else (sym in held_set)
        vwap = _safe_float(item.get("vwap"))
        fib = item.get("fib") if isinstance(item.get("fib"), dict) else {}
        fib_next = _safe_float(fib.get("next_res"))
        hod = _safe_float(fib.get("hod"))
        rsi = _safe_float(item.get("rsi"))
        trend = str(item.get("trend") or "FLAT").strip().upper()

        if not is_held:
            # Watchlist: ENTRY-POINT triggers only (never exit/peak-sell/breakdown triggers).
            if rsi is not None and rsi >= thresholds.MANDATE_38_RSI:
                continue
            if vwap is not None and vwap > 0:
                if price < vwap and VWAP_ARM_MIN_SEPARATION <= (vwap - price) / price <= 0.05:
                    _add_rule({
                        "ticker": sym,
                        "metric": "price",
                        "op": "crosses_above",
                        "target": round(vwap, 2),
                        "confirm": {"rvol_gte": 1.2, "open_hold_sec": OPEN_HOLD_SEC},
                        "severity": "info",
                        "label": "Entry: VWAP Reclaim",
                        "one_shot": True,
                        "cooldown_sec": SENTINEL_KEY_LEVEL_COOLDOWN_SEC,
                    }, per_cap=2)
                elif trend == "UP" and vwap * 1.003 <= price <= vwap * 1.04:
                    _add_rule({
                        "ticker": sym,
                        "metric": "price",
                        "op": "<=",
                        "target": round(vwap * 1.002, 2),
                        "severity": "info",
                        "label": "Entry: VWAP Pullback",
                        "one_shot": True,
                    }, per_cap=2)

            if fib_next is not None and price * 1.003 <= fib_next <= price * 1.06:
                _add_rule({
                    "ticker": sym,
                    "metric": "price",
                    "op": "crosses_above",
                    "target": round(fib_next, 2),
                    "confirm": {"rvol_gte": 1.5, "above_vwap": True},
                    "severity": "info",
                    "label": "Entry: Fib Breakout",
                    "one_shot": True,
                }, per_cap=2)
            elif hod is not None and price * 1.003 <= hod <= price * 1.06:
                _add_rule({
                    "ticker": sym,
                    "metric": "price",
                    "op": "crosses_above",
                    "target": round(hod, 2),
                    "confirm": {"rvol_gte": 1.5, "above_vwap": True},
                    "severity": "info",
                    "label": "Entry: HOD Breakout",
                    "one_shot": True,
                }, per_cap=2)
            continue

        if peak_predictor_enabled and isinstance(item.get("peak_zone"), dict):
            pz = item["peak_zone"]
            peak_lim = _safe_float(pz.get("front_run_sell_limit_usd"))
            ex_score = _safe_float(pz.get("exhaustion_score")) or 0.0
            # Arm only while the limit is still above spot: a level already passed would fire on the next tick.
            if peak_lim is not None and peak_lim >= price * (1.0 + PEAK_SELL_MIN_HEADROOM):
                _add_rule({
                    "ticker": sym,
                    "metric": "price",
                    "op": "crosses_above",
                    "target": round(peak_lim, 2),
                    "severity": "warning" if ex_score >= 45.0 else "info",
                    "label": f"{PEAK_SELL_LABEL} — price reached sell limit ${peak_lim:.2f}",
                    "one_shot": True,
                })

        if vwap is not None and vwap > 0 and abs(price - vwap) / vwap >= VWAP_ARM_MIN_SEPARATION:
            if price >= vwap:
                _add_rule({
                    "ticker": sym,
                    "metric": "price",
                    "op": "crosses_below",
                    "target": round(vwap, 2),
                    "confirm": {"open_hold_sec": OPEN_HOLD_SEC},
                    "severity": "warning",
                    "label": "VWAP Breakdown",
                    "one_shot": True,
                    "cooldown_sec": SENTINEL_KEY_LEVEL_COOLDOWN_SEC,
                })
            else:
                _add_rule({
                    "ticker": sym,
                    "metric": "price",
                    "op": "crosses_above",
                    "target": round(vwap, 2),
                    "confirm": {"rvol_gte": 1.2, "open_hold_sec": OPEN_HOLD_SEC},
                    "severity": "info",
                    "label": "VWAP Reclaim",
                    "one_shot": True,
                    "cooldown_sec": SENTINEL_KEY_LEVEL_COOLDOWN_SEC,
                })

        if fib_next is not None and fib_next >= price * 1.002:
            _add_rule({
                "ticker": sym,
                "metric": "price",
                "op": "crosses_above",
                "target": round(fib_next, 2),
                "confirm": {"rvol_gte": 1.2},
                "severity": "info",
                "label": "Fib Resistance Break",
                "one_shot": True,
            })
        elif hod is not None and hod >= price * 1.002:
            _add_rule({
                "ticker": sym,
                "metric": "price",
                "op": "crosses_above",
                "target": round(hod, 2),
                "confirm": {"rvol_gte": 1.2},
                "severity": "warning",
                "label": "HOD Breakout",
                "one_shot": True,
            })

        gflip = _safe_float(item.get("gamma_flip"))
        if gflip is None and isinstance(vs_tickers.get(sym), dict):
            gflip = _safe_float(vs_tickers[sym].get("gamma_flip_multi_expiry"))
        if gflip is not None and gflip > 0 and VWAP_ARM_MIN_SEPARATION <= abs(gflip - price) / price <= 0.12:
            _add_rule({
                "ticker": sym,
                "metric": "price",
                "op": "crosses_below" if price >= gflip else "crosses_above",
                "target": round(gflip, 2),
                "severity": "warning",
                "label": "Gamma Flip Boundary",
                "one_shot": True,
                "cooldown_sec": SENTINEL_KEY_LEVEL_COOLDOWN_SEC,
            })

    for macro in public_payload.get("macro") or []:
        if not isinstance(macro, dict):
            continue
        msym = str(macro.get("ticker") or "").strip().upper()
        mprice = _safe_float(macro.get("price"))
        if msym == "^VIX" and mprice is not None and mprice > 0:
            if mprice < thresholds.VIX_FEAR_THRESHOLD:
                _add_rule({"ticker": "^VIX", "metric": "price", "op": ">=", "target": thresholds.VIX_FEAR_THRESHOLD, "severity": "critical", "label": f"VIX {thresholds.VIX_FEAR_THRESHOLD:g} Risk Gate", "one_shot": True})
            elif mprice < 25.0:
                _add_rule({"ticker": "^VIX", "metric": "price", "op": ">=", "target": 25.0, "severity": "warning", "label": "VIX 25 Stress Gate", "one_shot": True})
            else:
                _add_rule({"ticker": "^VIX", "metric": "price", "op": ">=", "target": round(mprice * 1.08, 2), "severity": "critical", "label": "VIX +8% Spike Alert", "one_shot": True})
            break

    return triggers


def _default_invoke_gemini(model_name: str, prompt: str, api_key: str) -> str:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            # No temperature (newer Gemini models reject it) and no max_output_tokens (it also caps thinking).
            response_mime_type="application/json",
        ),
    )
    return getattr(resp, "text", "") or ""


def _default_invoke_antigravity(model_name: str, prompt: str) -> str:
    try:
        from agent_framework import AntigravityAgentRunner
    except ImportError:
        from python.agent_framework import AntigravityAgentRunner

    runner = AntigravityAgentRunner()
    resp = runner.run_prompt(prompt, mode="FAST", model_name=model_name)
    return getattr(resp, "text", "") or ""


class AlertSentinel:
    """Opt-in low-power LLM daemon for adjusting key-level technical triggers."""

    def __init__(
        self,
        alert_monitor: Optional[AlertMonitor] = None,
        config_path: str = DEFAULT_SENTINEL_CONFIG_PATH,
        env_path: str = ".env",
        gemini_invoker: Optional[Callable[[str, str, str], str]] = None,
        antigravity_invoker: Optional[Callable[[str, str], str]] = None,
    ):
        self.alert_monitor = alert_monitor or ALERT_MONITOR
        self.config_path = config_path
        self.env_path = env_path
        self._gemini_invoker = gemini_invoker or _default_invoke_gemini
        self._antigravity_invoker = antigravity_invoker or _default_invoke_antigravity
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._snapshot_provider: Optional[Callable[[], Dict[str, Any]]] = None
        self._log_callback: Optional[Callable[[str], None]] = None

        env_models = [
            m.strip() for m in os.environ.get("SENTINEL_GEMINI_MODELS", "").split(",") if m.strip()
        ]
        self._config: Dict[str, Any] = {
            "enabled": False,
            "provider": "deterministic",
            "interval_sec": 600,
            "market_hours_only": True,
            "peak_predictor_enabled": False,
            "model_chain": env_models or list(DEFAULT_GEMINI_FREE_MODEL_CHAIN),
            "antigravity_model": DEFAULT_ANTIGRAVITY_FALLBACK_MODEL,
        }
        self._model_health: Dict[str, Dict[str, Any]] = {}
        self._last_fingerprints: Dict[str, Tuple[Any, ...]] = {}
        self._last_run_ts: Optional[float] = None
        self._last_status: Dict[str, Any] = {
            "status": "IDLE",
            "model_used": None,
            "provider_used": None,
            "fallback_count": 0,
            "armed_count": 0,
            "skipped_reason": None,
            "error": None,
            "last_run_at_utc": None,
        }
        self._load_config()

    def set_snapshot_provider(self, fn: Callable[[], Dict[str, Any]]) -> None:
        self._snapshot_provider = fn

    def set_log_callback(self, fn: Optional[Callable[[str], None]]) -> None:
        self._log_callback = fn

    def _log(self, msg: str) -> None:
        if self._log_callback:
            try:
                self._log_callback(msg)
                return
            except Exception:
                pass
        print(msg)

    def _load_config(self) -> None:
        if not os.path.exists(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                self.update_config(saved, persist=False)
        except Exception:
            pass

    def _persist_config(self) -> None:
        parent = os.path.dirname(os.path.abspath(self.config_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{self.config_path}.tmp.{os.getpid()}.{threading.get_ident()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2)
        os.replace(tmp_path, self.config_path)

    def update_config(self, updates: Dict[str, Any], persist: bool = True) -> Dict[str, Any]:
        if not isinstance(updates, dict):
            return self.get_status()
        with self._lock:
            if "enabled" in updates:
                self._config["enabled"] = bool(updates["enabled"])
            if "provider" in updates:
                prov = str(updates["provider"]).strip().lower()
                if prov in VALID_PROVIDERS:
                    self._config["provider"] = prov
            if "interval_sec" in updates:
                iv = _safe_float(updates["interval_sec"])
                if iv is not None:
                    self._config["interval_sec"] = max(60, min(3600, int(iv)))
            if "market_hours_only" in updates:
                self._config["market_hours_only"] = bool(updates["market_hours_only"])
            if "peak_predictor_enabled" in updates:
                self._config["peak_predictor_enabled"] = bool(updates["peak_predictor_enabled"])
            if "model_chain" in updates and isinstance(updates["model_chain"], list):
                cleaned = [str(m).strip() for m in updates["model_chain"] if str(m).strip()]
                if cleaned:
                    self._config["model_chain"] = cleaned[:8]
            if "antigravity_model" in updates and str(updates["antigravity_model"]).strip():
                raw_ag = str(updates["antigravity_model"]).strip()
                self._config["antigravity_model"] = _RETIRED_ANTIGRAVITY_MODEL_MAP.get(raw_ag.lower(), raw_ag)
            if persist:
                self._persist_config()
            return dict(self._config)

    def _has_structural_change(
        self,
        public_payload: Dict[str, Any],
        has_sentinel_rules: bool,
        deterministic_mode: bool = False,
        held_tickers: Optional[Set[str]] = None,
    ) -> bool:
        tickers = public_payload.get("tickers", [])
        if not tickers:
            return False

        move_thresh = 0.25 if deterministic_mode else DEFAULT_MOVE_PCT_THRESHOLD
        changed = not has_sentinel_rules
        new_fps: Dict[str, Tuple[Any, ...]] = {}
        for item in tickers:
            sym = item["ticker"]
            price = item["price"]
            vwap = item.get("vwap") or 0.0
            above_vwap = bool(vwap > 0 and price >= vwap)
            fib = item.get("fib") or {}
            if deterministic_mode:
                peak_lim = round(_safe_float((item.get("peak_zone") or {}).get("front_run_sell_limit_usd")) or 0.0, 2)
                is_held = bool(sym in held_tickers) if held_tickers is not None else True
                rsi_overbought = (_safe_float(item.get("rsi")) or 50.0) >= thresholds.MANDATE_38_RSI
                fp: Tuple[Any, ...] = (
                    price,
                    above_vwap,
                    item.get("trend"),
                    fib.get("mode"),
                    fib.get("status"),
                    round(_safe_float(vwap) or 0.0, 2),
                    round(_safe_float(fib.get("next_res")) or 0.0, 2),
                    round(_safe_float(fib.get("hod")) or 0.0, 2),
                    round(_safe_float(item.get("gamma_flip")) or 0.0, 2),
                    peak_lim,
                    is_held,
                    rsi_overbought,
                )
            else:
                fp = (
                    price,
                    above_vwap,
                    item.get("trend"),
                    fib.get("mode"),
                    fib.get("status"),
                )
            new_fps[sym] = fp
            old_fp = self._last_fingerprints.get(sym)
            if old_fp is None:
                changed = True
                continue
            old_price = float(old_fp[0] or 0.0)
            pct_move = abs(price - old_price) / old_price * 100.0 if old_price > 0 else 0.0
            if pct_move >= move_thresh or fp[1:] != old_fp[1:]:
                changed = True

        if set(new_fps.keys()) != set(self._last_fingerprints.keys()):
            changed = True

        if changed:
            self._last_fingerprints = new_fps
        return changed

    def _guard_peak_sells(
        self, triggers: List[Dict[str, Any]], public_payload: Dict[str, Any], now_ts: float
    ) -> List[Dict[str, Any]]:
        prices = {
            str(t.get("ticker") or "").strip().upper(): _safe_float(t.get("price"))
            for t in (public_payload.get("tickers") or [])
            if isinstance(t, dict)
        }
        events = self.alert_monitor.get_dashboard_payload().get("events") or []
        return filter_peak_sell_triggers(triggers, prices, _peak_sell_fired_today(events, now_ts))

    def is_deterministic_live_sync_enabled(self) -> bool:
        with self._lock:
            return bool(self._config.get("enabled") and self._config.get("provider") == "deterministic")

    def sync_if_deterministic(self, snapshot: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Immediately prunes stale auto rules and re-syncs deterministic Sentinel on portfolio/watchlist edits."""
        with self._lock:
            prov = self._config.get("provider")
            enabled = bool(self._config.get("enabled"))
        if prov != "deterministic":
            return None
        raw_snap = snapshot if snapshot is not None else (self._snapshot_provider() if self._snapshot_provider else {})
        snap = _thaw_snapshot(raw_snap) if isinstance(raw_snap, (dict, Mapping)) else {}
        if isinstance(snap, dict) and snap.get("tickers"):
            active_syms = [t.get("ticker") for t in (snap.get("tickers") or []) if isinstance(t, dict) and t.get("ticker")]
            if active_syms:
                self.alert_monitor.prune_stale_auto_rules(active_syms)
        if not enabled or not isinstance(snap, dict) or not snap.get("tickers"):
            return None
        return self.run_once(snapshot=snap, force=True)

    @staticmethod
    def _build_prompt(public_payload: Dict[str, Any], peak_predictor_enabled: bool = False) -> str:
        peak_note = (
            " When an entry has peak_zone (from 60d intraday peak prediction), also arm a 'crosses_above' trigger at "
            "peak_zone.front_run_sell_limit_usd labeled 'Predicted Daily Peak Sell' whenever exhaustion_score >= 45 "
            "or during morning RTH, but only when that limit is above the current price."
            if peak_predictor_enabled
            else ""
        )
        return (
            "You are a concise intraday technical trigger tuner. "
            "Given ONLY public market technicals below (note held=true vs held=false watchlist), "
            "for watchlist tickers (held=false) emit ONLY entry-point triggers (VWAP reclaim/pullback or Fib/HOD breakout); "
            "never emit peak-sell or stop-loss breakdown triggers for watchlist tickers. "
            "Return JSON with key 'triggers' containing 1 to 6 "
            "actionable key-level alerts. Allowed metrics: price, rsi, rvol, macd_hist, session_change_pct. "
            "Allowed ops: >=, <=, crosses_above, crosses_below. Allowed target_ref: vwap, hod, fib_next, fib_cap, gamma_flip. "
            "Each item: {\"ticker\": str, \"metric\": \"price\", \"op\": \">=\"|\"<=\"|\"crosses_above\"|\"crosses_below\", "
            "\"target\": number (or omit if using target_ref), \"target_ref\": optional str, "
            "\"confirm\": {\"rvol_gte\": number, \"above_vwap\": bool}, "
            "\"severity\": \"info\"|\"warning\"|\"critical\", \"label\": short str, \"one_shot\": true}."
            f"{peak_note}\n\n"
            f"MARKET_TECHNICALS_JSON:\n{json.dumps(public_payload, separators=(',', ':'))}"
        )

    def _is_in_cooldown(self, model_name: str, now_ts: float) -> bool:
        rec = self._model_health.get(model_name)
        if not rec:
            return False
        return now_ts < float(rec.get("cooldown_until", 0.0))

    def _record_failure(self, model_name: str, kind: str, exc: Exception, now_ts: float) -> None:
        rec = self._model_health.setdefault(model_name, {"failures": 0})
        failures = int(rec.get("failures", 0)) + 1
        if kind == "not_found":
            cooldown = 21600
        elif kind == "rate_limited":
            schedule = (120, 300, 900, 1800)
            cooldown = schedule[min(failures - 1, len(schedule) - 1)]
        elif kind == "auth_error":
            cooldown = 3600
        else:
            cooldown = 180

        rec.update({
            "failures": failures,
            "last_error_kind": kind,
            "last_error": str(exc)[:180],
            "cooldown_until": now_ts + cooldown,
            "last_checked_utc": _utc_iso(now_ts),
        })

    def _record_success(self, model_name: str, now_ts: float) -> None:
        self._model_health[model_name] = {
            "failures": 0,
            "last_error_kind": None,
            "last_error": None,
            "cooldown_until": 0.0,
            "last_checked_utc": _utc_iso(now_ts),
        }

    def run_once(
        self,
        snapshot: Optional[Dict[str, Any]] = None,
        force: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = time.time() if now_ts is None else float(now_ts)
        raw_snap = snapshot if snapshot is not None else (self._snapshot_provider() if self._snapshot_provider else {})
        snap = _thaw_snapshot(raw_snap)
        if not isinstance(snap, dict) or not snap.get("tickers"):
            return self._finish_status("SKIPPED", skipped_reason="no_market_data", now_ts=ts)

        with self._lock:
            cfg = dict(self._config)

        market_status = str(snap.get("status") or "UNKNOWN").upper()
        if not force and cfg["market_hours_only"] and market_status not in ("OPEN", "PRE-MARKET"):
            return self._finish_status("SKIPPED", skipped_reason=f"market_{market_status.lower()}", now_ts=ts)

        dash_alerts = self.alert_monitor.get_dashboard_payload()
        sentinel_rules = [r for r in dash_alerts.get("rules", []) if r.get("source") == "sentinel"]
        held_tickers = _extract_held_tickers(snap)
        public_payload = build_public_technicals_payload(snap, sentinel_rules)
        if not public_payload["tickers"]:
            return self._finish_status("SKIPPED", skipped_reason="no_valid_tickers", now_ts=ts)

        for pub in public_payload["tickers"]:
            pub["held"] = pub["ticker"] in held_tickers

        if cfg.get("peak_predictor_enabled"):
            try:
                try:
                    from peak_predictor import predict_daily_peak
                except ImportError:
                    from python.peak_predictor import predict_daily_peak
                raw_by_sym = {
                    str(item.get("ticker") or "").strip().upper(): item
                    for item in (snap.get("tickers") or [])
                    if isinstance(item, dict) and item.get("ticker")
                }
                for pub in public_payload["tickers"][:8]:
                    sym = pub["ticker"]
                    if held_tickers and sym not in held_tickers:
                        continue
                    pk = predict_daily_peak(sym, live_row=raw_by_sym.get(sym, {}))
                    if pk.get("status") == "ok" and pk.get("front_run_sell_limit_usd") is not None:
                        pub["peak_zone"] = {
                            "front_run_sell_limit_usd": pk.get("front_run_sell_limit_usd"),
                            "median_peak_time_et": (pk.get("profile") or {}).get("median_peak_time_et"),
                            "exhaustion_score": pk.get("exhaustion_score"),
                            "exhaustion_state": pk.get("exhaustion_state"),
                        }
            except Exception:
                pass

        provider_pref = cfg["provider"]
        is_det = provider_pref == "deterministic"
        has_effective_sentinel_rules = bool(sentinel_rules) and (
            not is_det or all(bool(r.get("enabled", True)) for r in sentinel_rules)
        )
        if not force and not self._has_structural_change(
            public_payload,
            has_effective_sentinel_rules,
            deterministic_mode=is_det,
            held_tickers=held_tickers,
        ):
            return self._finish_status("SKIPPED", skipped_reason="no_structural_change", now_ts=ts)

        valid_symbols = {t["ticker"] for t in public_payload["tickers"]} | {t["ticker"] for t in public_payload["macro"]}

        if is_det:
            parsed_triggers = build_deterministic_triggers(
                public_payload,
                peak_predictor_enabled=bool(cfg.get("peak_predictor_enabled")),
                held_tickers=held_tickers,
            )
            scoped_triggers = self._guard_peak_sells(
                [t for t in parsed_triggers if str(t.get("ticker") or "").strip().upper() in valid_symbols],
                public_payload,
                ts,
            )
            arm_outcome = self.alert_monitor.upsert_rules(scoped_triggers, source="sentinel", replace_source=True)
            self._last_run_ts = ts
            self._log(f"[AlertSentinel] deterministic/local-rules-v1 armed {len(arm_outcome['armed'])} trigger(s)")
            return self._finish_status(
                "OK",
                model_used="local-rules-v1",
                provider_used="deterministic",
                fallback_count=0,
                armed_count=len(arm_outcome["armed"]),
                now_ts=ts,
            )

        prompt = self._build_prompt(public_payload, peak_predictor_enabled=bool(cfg.get("peak_predictor_enabled")))
        api_key = _load_gemini_api_key(self.env_path)

        raw_response: Optional[str] = None
        model_used: Optional[str] = None
        provider_used: Optional[str] = None
        fallback_count = 0
        last_err: Optional[str] = None
        auth_failed = False

        # 1. Try Gemini Free Tier model chain if requested or auto
        if provider_pref in ("gemini_free", "auto"):
            if not api_key:
                last_err = "GEMINI_API_KEY not configured"
                if provider_pref == "gemini_free":
                    return self._finish_status("DEGRADED", error=last_err, now_ts=ts)
            else:
                chain = list(cfg["model_chain"])
                eligible = [m for m in chain if not self._is_in_cooldown(m, ts)]
                if not eligible:
                    # Wait complete? If every model is in cooldown, probe least-recently-failed when forced
                    eligible = chain if force else []
                for idx, candidate in enumerate(eligible):
                    try:
                        raw_response = self._gemini_invoker(candidate, prompt, api_key)
                        self._record_success(candidate, ts)
                        model_used = candidate
                        provider_used = "gemini_free"
                        break
                    except Exception as exc:
                        kind = _classify_provider_error(exc)
                        self._record_failure(candidate, kind, exc, ts)
                        last_err = f"{candidate} ({kind}): {str(exc)[:120]}"
                        self._log(f"[AlertSentinel] Fallback from {candidate} ({kind})")
                        if kind == "auth_error":
                            auth_failed = True
                            break
                        fallback_count += 1

        # 2. Fallback or explicit Antigravity local model
        if raw_response is None and (provider_pref == "antigravity" or provider_pref == "auto"):
            ag_model = cfg["antigravity_model"]
            try:
                if provider_pref == "auto" and (not api_key or auth_failed or last_err):
                    fallback_count += 1
                raw_response = self._antigravity_invoker(ag_model, prompt)
                self._record_success(ag_model, ts)
                model_used = ag_model
                provider_used = "antigravity"
            except Exception as exc:
                self._record_failure(ag_model, _classify_provider_error(exc), exc, ts)
                last_err = f"{ag_model}: {str(exc)[:120]}"

        if raw_response is None:
            return self._finish_status(
                "DEGRADED",
                fallback_count=fallback_count,
                error=last_err or "All sentinel models in cooldown or unavailable",
                now_ts=ts,
            )

        try:
            parsed_triggers = _extract_sentinel_rules_from_response(raw_response)
        except Exception as parse_err:
            return self._finish_status(
                "DEGRADED",
                model_used=model_used,
                provider_used=provider_used,
                fallback_count=fallback_count,
                error=f"Invalid Sentinel JSON: {parse_err}",
                now_ts=ts,
            )

        valid_symbols = {t["ticker"] for t in public_payload["tickers"]} | {t["ticker"] for t in public_payload["macro"]}
        scoped_triggers = self._guard_peak_sells(
            [t for t in parsed_triggers if str(t.get("ticker") or "").strip().upper() in valid_symbols],
            public_payload,
            ts,
        )
        arm_outcome = self.alert_monitor.upsert_rules(scoped_triggers, source="sentinel", replace_source=True)
        self._last_run_ts = ts
        self._log(
            f"[AlertSentinel] {provider_used}/{model_used} armed {len(arm_outcome['armed'])} trigger(s)"
            + (f" (fallbacks={fallback_count})" if fallback_count else "")
        )
        return self._finish_status(
            "OK",
            model_used=model_used,
            provider_used=provider_used,
            fallback_count=fallback_count,
            armed_count=len(arm_outcome["armed"]),
            now_ts=ts,
        )

    def _finish_status(
        self,
        status: str,
        model_used: Optional[str] = None,
        provider_used: Optional[str] = None,
        fallback_count: int = 0,
        armed_count: int = 0,
        skipped_reason: Optional[str] = None,
        error: Optional[str] = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = time.time() if now_ts is None else float(now_ts)
        res = {
            "status": status,
            "model_used": model_used,
            "provider_used": provider_used,
            "fallback_count": fallback_count,
            "armed_count": armed_count,
            "skipped_reason": skipped_reason,
            "error": error,
            "last_run_at_utc": _utc_iso(ts),
        }
        with self._lock:
            self._last_status = dict(res)
            self._last_run_ts = ts
        return res

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            api_key_configured = bool(_load_gemini_api_key(self.env_path))
            return {
                "enabled": bool(self._config["enabled"]),
                "provider": self._config["provider"],
                "interval_sec": int(self._config["interval_sec"]),
                "market_hours_only": bool(self._config["market_hours_only"]),
                "peak_predictor_enabled": bool(self._config.get("peak_predictor_enabled", False)),
                "model_chain": list(self._config["model_chain"]),
                "antigravity_model": self._config["antigravity_model"],
                "api_key_configured": api_key_configured,
                "model_health": {k: dict(v) for k, v in self._model_health.items()},
                "last_run": dict(self._last_status),
            }

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="AlertSentinelWorker")
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.wait(5.0):
            try:
                with self._lock:
                    enabled = bool(self._config["enabled"])
                    interval_sec = int(self._config["interval_sec"])
                    last_ts = self._last_run_ts
                if not enabled:
                    continue
                now_ts = time.time()
                if last_ts is not None and (now_ts - last_ts) < interval_sec:
                    continue
                self.run_once(now_ts=now_ts)
            except Exception as exc:
                self._log(f"[AlertSentinel] Worker iteration error: {exc}")


ALERT_SENTINEL = AlertSentinel(alert_monitor=ALERT_MONITOR)
