import os
import collections
import contextlib
from fastapi import BackgroundTasks, Body, HTTPException, Request
import sys
import uvicorn
import asyncio
import json
import html
import math
import re
import collections.abc
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
import threading
import glob

# `python python/web_server.py` puts only python/ on sys.path, but the database package imports
# `python.database...`, which also needs the repo root (tests get it from running in the root).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(1, _REPO_ROOT)

from agent_framework import types, Part

from agent_framework import AgentFramework
import agent_framework
import tools
from audit_logger import redact_secrets
try:
    from chat_payload_parser import (
        PAYLOAD_MARKERS as _PAYLOAD_MARKERS,
        assemble_slim_tickers,
        is_halted_execution_payload as _is_halted_execution_payload,
        looks_like_execution_payload as _looks_like_execution_payload,
        normalize_for_json as _normalize_for_json,
    )
    from colab_calibration import (
        ARTIFACT_REGISTRY,
        export_colab_bundle,
        get_artifact_status,
        get_calibration_status,
        import_colab_artifact,
        import_colab_calibration,
        load_colab_artifact,
    )
    from colab_jobs import ColabJobConflictError, get_colab_job_manager
    from vanna_scheduler import auto_refresh_enabled, get_vanna_scheduler
except ImportError:
    from python.chat_payload_parser import (
        PAYLOAD_MARKERS as _PAYLOAD_MARKERS,
        assemble_slim_tickers,
        is_halted_execution_payload as _is_halted_execution_payload,
        looks_like_execution_payload as _looks_like_execution_payload,
        normalize_for_json as _normalize_for_json,
    )
    from python.colab_calibration import (
        ARTIFACT_REGISTRY,
        export_colab_bundle,
        get_artifact_status,
        get_calibration_status,
        import_colab_artifact,
        import_colab_calibration,
        load_colab_artifact,
    )
    from python.colab_jobs import ColabJobConflictError, get_colab_job_manager
    from python.vanna_scheduler import auto_refresh_enabled, get_vanna_scheduler
# cloud_sync removed — GDrive Decoupling Guardrail (ANTIGRAVITY v11.03)

try:
    from persistence import get_persistence_service, PersistenceIntegrityError, PersistenceValidationError, strip_ssot_history
    from persistence.contracts import (
        serialize_json_with_exact_decimals,
        validate_financial_decimal,
    )
except ImportError:
    from python.persistence import get_persistence_service, PersistenceIntegrityError, PersistenceValidationError, strip_ssot_history
    from python.persistence.contracts import (
        serialize_json_with_exact_decimals,
        validate_financial_decimal,
    )

try:
    from atomic_io import FileLock, atomic_read_json, atomic_update_json, atomic_write_json
except ImportError:
    from python.atomic_io import FileLock, atomic_read_json, atomic_update_json, atomic_write_json

import fx_rates
import bond_stress
import sector_rotation
import broker_fees
import borrow_fees
import buyback_check
import chart_terminal
import rules_publisher
import target_tuner
from portfolio_proposals import (
    PROPOSAL_STORE,
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStateError,
)
try:
    from alert_monitor import ALERT_MONITOR, extract_hold_tickers_from_chat, extract_triggers_from_chat
    from alert_sentinel import ALERT_SENTINEL
    from news_alert_monitor import NEWS_ALERT_MONITOR
    from analytics_engine import ANALYTICS_ENGINE
    from event_reaction import compute_event_reactions
    from portfolio_risk import compute_portfolio_risk
    from decision_backtester import (
        backtest_alert_log,
        backtest_decision_log,
        build_market_evidence_snapshot,
        extract_agreement_basis,
        extract_agreement_score,
        extract_agreement_score_with_status,
        extract_chat_recommendations,
        infer_alert_action,
        summarize_rotation_alert_backtest,
    )
    from improvement_proposals import (
        IMPROVEMENT_STORE,
        ImprovementNotFoundError,
        ImprovementStateError,
        ImprovementValidationError,
        extract_rotation_tune_proposals,
        extract_rule_proposals,
        is_agent_caller,
    )
    from macro_calendar import get_macro_calendar_status
    from peak_predictor import predict_daily_peak
    from sec_edgar import fetch_recent_sec_filings
    import daily_review
    import sec_risk_overrides
except ImportError:
    from python.alert_monitor import ALERT_MONITOR, extract_hold_tickers_from_chat, extract_triggers_from_chat
    from python.alert_sentinel import ALERT_SENTINEL
    from python.news_alert_monitor import NEWS_ALERT_MONITOR
    from python.analytics_engine import ANALYTICS_ENGINE
    from python.event_reaction import compute_event_reactions
    from python.portfolio_risk import compute_portfolio_risk
    from python.decision_backtester import (
        backtest_alert_log,
        backtest_decision_log,
        build_market_evidence_snapshot,
        extract_agreement_basis,
        extract_agreement_score,
        extract_agreement_score_with_status,
        extract_chat_recommendations,
        infer_alert_action,
        summarize_rotation_alert_backtest,
    )
    from python.improvement_proposals import (
        IMPROVEMENT_STORE,
        ImprovementNotFoundError,
        ImprovementStateError,
        ImprovementValidationError,
        extract_rotation_tune_proposals,
        extract_rule_proposals,
        is_agent_caller,
    )
    from python.macro_calendar import get_macro_calendar_status
    from python.peak_predictor import predict_daily_peak
    from python.sec_edgar import fetch_recent_sec_filings
    from python import daily_review
    from python import sec_risk_overrides

# Import the existing FastAPI app from fetch_stocks
from fetch_stocks import app, run_daemon, GLOBAL_STATE, CHART_SCREENSHOTS_BUFFER

def get_chart_parts() -> tuple[list, list]:
    """Chart PNG capture is disabled; intraday 1m text structure is injected instead when requested."""
    return [], []

class DecimalJSONResponse(JSONResponse):
    """JSONResponse preserving exact Decimal numeric representations without binary float conversion."""

    def render(self, content: Any) -> bytes:
        return serialize_json_with_exact_decimals(content).encode("utf-8")


def _reject_non_finite_json_constant(const: str) -> None:
    raise PersistenceValidationError(f"Non-finite JSON constant not allowed: {const}")


class BasketItem(BaseModel):
    ticker: str
    shares: Decimal
    wac: Decimal

    @field_validator("shares", mode="before")
    @classmethod
    def _validate_shares(cls, v: Any) -> Decimal:
        return validate_financial_decimal(
            v, "shares", max_scale=4, allow_zero=True, non_negative=True
        )

    @field_validator("wac", mode="before")
    @classmethod
    def _validate_wac(cls, v: Any) -> Decimal:
        return validate_financial_decimal(
            v, "wac", max_scale=4, allow_zero=True, non_negative=True
        )

    @model_validator(mode="after")
    def _validate_active_position_wac(self) -> "BasketItem":
        if self.shares > Decimal("0") and self.wac == Decimal("0"):
            raise PersistenceValidationError(
                f"Cost basis (WAC) must be greater than 0 for active position {self.ticker.strip().upper()}"
            )
        return self


class BasketRequest(BaseModel):
    basket: List[BasketItem]


class BasketSaveRequest(BaseModel):
    portfolio: List[BasketItem]
    unallocated_cash_eur: Decimal
    # Omitted -> derived server-side from EUR at the live EUR/USD rate (unchanged if no fresh rate)
    unallocated_cash_usd: Optional[Decimal] = None

    @field_validator("unallocated_cash_eur", mode="before")
    @classmethod
    def _validate_cash_eur(cls, v: Any) -> Decimal:
        return validate_financial_decimal(
            v, "unallocated_cash_eur", max_scale=2, allow_zero=True, non_negative=True
        )

    @field_validator("unallocated_cash_usd", mode="before")
    @classmethod
    def _validate_cash_usd(cls, v: Any) -> Optional[Decimal]:
        if v is None:
            return None
        return validate_financial_decimal(
            v, "unallocated_cash_usd", max_scale=2, allow_zero=True, non_negative=True
        )

class TradeRecordRequest(BaseModel):
    """An executed buy/sell entered by the Owner (exact Decimals; see python/trade_accounting.py)."""
    model_config = ConfigDict(extra="forbid")

    ticker: str
    side: str
    shares: Decimal
    price_usd: Decimal
    fee: Optional[Decimal] = None
    fee_currency: Optional[str] = None
    eurusd_rate: Optional[Decimal] = None
    executed_at_utc: Optional[str] = None
    note: Optional[str] = None

    @field_validator("shares", "price_usd", "fee", "eurusd_rate", mode="before")
    @classmethod
    def _reject_float(cls, v: Any) -> Any:
        if isinstance(v, (float, bool)):
            raise ValueError("Binary float/bool not allowed at the financial boundary")
        return v


class TradeCostCorrectionRequest(BaseModel):
    """The correct average cost (EUR) a recorded sale should have been booked against."""
    model_config = ConfigDict(extra="forbid")

    wac_eur: Decimal
    update_holding: bool = False

    @field_validator("wac_eur", mode="before")
    @classmethod
    def _reject_float(cls, v: Any) -> Any:
        if isinstance(v, (float, bool)):
            raise ValueError("Binary float/bool not allowed at the financial boundary")
        return v

    @field_validator("update_holding", mode="before")
    @classmethod
    def _strict_bool(cls, v: Any) -> Any:
        if not isinstance(v, bool):
            raise ValueError("update_holding must be true or false")
        return v


class TradeEditRequest(BaseModel):
    """Editable fill fields for a recorded BUY or SELL trade."""
    model_config = ConfigDict(extra="forbid")

    shares: Optional[Decimal] = None
    price_usd: Optional[Decimal] = None
    fee: Optional[Decimal] = None
    fee_currency: Optional[str] = None
    eurusd_rate: Optional[Decimal] = None
    wac_eur_before: Optional[Decimal] = None
    note: Optional[str] = None
    apply_to_portfolio: bool = True

    @field_validator("shares", "price_usd", "fee", "eurusd_rate", "wac_eur_before", mode="before")
    @classmethod
    def _reject_float_fields(cls, v: Any) -> Any:
        if v is None or v == "":
            return None
        if isinstance(v, (float, bool)):
            raise ValueError("Binary float/bool not allowed at the financial boundary")
        return v

    @field_validator("apply_to_portfolio", mode="before")
    @classmethod
    def _strict_apply_bool(cls, v: Any) -> Any:
        if not isinstance(v, bool):
            raise ValueError("apply_to_portfolio must be true or false")
        return v

# --- LOGGING SYSTEM ---
_log_subscribers: set[asyncio.Queue] = set()
_log_subscribers_lock = threading.Lock()
main_loop = None


def _trigger_force_refresh(fetch_stocks_mod: Any) -> None:
    if hasattr(fetch_stocks_mod, "trigger_force_refresh"):
        fetch_stocks_mod.trigger_force_refresh()
    else:
        fetch_stocks_mod.FORCE_REFRESH = True


def get_log_queue():
    global _system_logs_queue
    if _system_logs_queue is None:
        _system_logs_queue = asyncio.Queue(maxsize=100)
    return _system_logs_queue


def subscribe_log_queue() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=256)
    with _log_subscribers_lock:
        _log_subscribers.add(q)
    return q


def unsubscribe_log_queue(q: asyncio.Queue) -> None:
    with _log_subscribers_lock:
        _log_subscribers.discard(q)


def _enqueue_log_nonblocking(q: asyncio.Queue, message: str) -> None:
    try:
        q.put_nowait(message)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
            q.put_nowait(message)
        except Exception:
            pass
    except Exception:
        pass


def log_to_queue(message: str):
    """Callback for AgentFramework to push logs to all active SSE subscribers."""
    global main_loop
    if not main_loop:
        return
    with _log_subscribers_lock:
        targets = list(_log_subscribers)
    for q in targets:
        try:
            main_loop.call_soon_threadsafe(_enqueue_log_nonblocking, q, message)
        except Exception:
            pass

_MAX_TRACKED_TURN_IDS = 256
cancel_event = threading.Event()
_chat_execution_lock = threading.RLock()
_turn_registry_lock = threading.Lock()
_active_turn_id: Optional[str] = None
_active_turn_event: Optional[threading.Event] = None
_turn_events: Dict[str, threading.Event] = {}
_completed_turn_ids: collections.deque = collections.deque(maxlen=_MAX_TRACKED_TURN_IDS)
_precancelled_turn_ids: collections.OrderedDict = collections.OrderedDict()


def _record_bounded_precancelled_turn(turn_id: str) -> None:
    """Record pre-arrival cancellation up to _MAX_TRACKED_TURN_IDS while holding _turn_registry_lock."""
    _precancelled_turn_ids[turn_id] = True
    _precancelled_turn_ids.move_to_end(turn_id)
    while len(_precancelled_turn_ids) > _MAX_TRACKED_TURN_IDS:
        _precancelled_turn_ids.popitem(last=False)


def _consume_precancelled_turn(turn_id: str) -> bool:
    """Atomically consume a pre-arrival cancellation marker while holding _turn_registry_lock."""
    return _precancelled_turn_ids.pop(turn_id, None) is not None


@contextlib.contextmanager
def _registered_turn(turn_id: str):
    """Register an active-turn cancellation event and guarantee cleanup on exit."""
    with _turn_registry_lock:
        turn_event = _turn_events.get(turn_id)
        if turn_event is None:
            turn_event = threading.Event()
            _turn_events[turn_id] = turn_event
        if _consume_precancelled_turn(turn_id):
            turn_event.set()
    try:
        yield turn_event
    finally:
        with _turn_registry_lock:
            _turn_events.pop(turn_id, None)


def check_cancelled():
    with _turn_registry_lock:
        active_evt = _active_turn_event
        return bool(cancel_event.is_set() or (active_evt is not None and active_evt.is_set()))

def _agy_violation_message(events: Any) -> str:
    """Chat error for a turn discarded because an agy run used a blocked built-in tool."""
    tools: List[str] = []
    for ev in events or []:
        if isinstance(ev, dict) and ev.get("completed"):
            for name in ev.get("tools") or ["(not on the locked agent)"]:
                if str(name) not in tools:
                    tools.append(str(name))
    return ("This Council answer was discarded for safety: the AI engine used a built-in capability that GEM blocks "
            f"({', '.join(tools) or 'unknown'}). Nothing from it was kept. Please ask again; if this repeats, "
            "re-run scripts/probe_agy_lockdown.py, scripts/probe_agy_news_agent.py and scripts/probe_agy_mcp.py.")


def _discard_agy_violation_turn(turn_id: str, events: Any) -> Dict[str, Any]:
    """Lockdown layer 3, fail closed: drop everything a turn produced once one of its agy runs used a built-in tool.

    Runs before the turn's answer is processed, so no proposal is staged from it, no decision-log row is written and
    no alert is armed or reconciled. Proposals that tool rounds already staged for this turn are discarded here, and
    the agy conversation is never resumed.
    """
    _retire_session_conversation(global_chat_session, "blocked built-in tool use in turn")
    discarded = 0
    for proposal in PROPOSAL_STORE.list(status="pending", turn_id=turn_id):
        try:
            PROPOSAL_STORE.discard(proposal["proposal_id"])
            discarded += 1
        except Exception as exc:
            framework.log(f"[Security Alert] Could not discard proposal from a discarded turn: {redact_secrets(str(exc))}")
    for proposal in IMPROVEMENT_STORE.list(status="pending", turn_id=turn_id):
        try:
            IMPROVEMENT_STORE.discard(proposal["id"])
            discarded += 1
        except Exception as exc:
            framework.log(f"[Security Alert] Could not discard improvement proposal from a discarded turn: "
                          f"{redact_secrets(str(exc))}")
    framework.log(f"[Security Alert] Council turn discarded: an AI engine run used a blocked built-in tool "
                  f"({discarded} pending proposal(s) from the turn discarded).")
    return {"status": "error", "code": "agy_tool_violation", "message": _agy_violation_message(events),
            "turn_id": turn_id}


def _agy_tool_attempt_warning(events: Any, base_warning: Optional[str] = None) -> Optional[str]:
    """Chat notice for built-in tool attempts that were blocked (the answer itself was kept)."""
    tools: List[str] = []
    for ev in events or []:
        if isinstance(ev, dict) and not ev.get("completed"):
            for name in ev.get("tools") or []:
                if str(name) not in tools:
                    tools.append(str(name))
    if not tools:
        return base_warning
    msg = f"The AI engine tried to use blocked built-in tools ({', '.join(tools)}); they were blocked and the answer was kept."
    return f"{msg} {base_warning}" if base_warning else msg


def _data_packet_shed_warning(events: Any, base_warning: Optional[str] = None) -> Optional[str]:
    """Chat notice naming the DATA_PACKET sections left out this turn to fit the model's input limit."""
    sections: List[str] = []
    clipped = False
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        for name in ev.get("omitted_sections") or []:
            if str(name) not in sections:
                sections.append(str(name))
        clipped = clipped or not ev.get("fitted", True)
    if not sections:
        return base_warning
    msg = f"Live data was too large for the model's input limit, so these sections were left out this turn: {', '.join(sections)}."
    if clipped:
        msg += " It was still too large, so part of the remaining data was also cut."
    return f"{msg} {base_warning}" if base_warning else msg


def load_data_packet_injection_prompt(data_packet_json: str) -> str:
    prompt_path = "prompts/data_packet_injection_prompt.txt"
    template = ""
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                template = f.read().strip()
        except Exception: pass
    if not template:
        template = "[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET — Do NOT ask the user to provide data, it is already below. CRITICAL DIRECTIVE: NEVER echo or output this JSON payload back to the user in your response.]"
    return f"\n{template}\n```json\n{data_packet_json}\n```\n[END_DATA_PACKET]\n"

def load_history_recovery_header_prompt() -> str:
    prompt_path = "prompts/history_recovery_header_prompt.txt"
    template = ""
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                template = f.read().strip()
        except Exception: pass
    if not template:
        template = "[CRITICAL: SESSION_HISTORY_RECOVERY_BLOCK]\nThe following messages are from the current active session before the system was rebooted. Continue the conversation as if no interruption occurred:"
    return f"\n{template}\n"

def load_history_recovery_footer_prompt() -> str:
    prompt_path = "prompts/history_recovery_footer_prompt.txt"
    template = ""
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                template = f.read().strip()
        except Exception: pass
    if not template:
        template = "[RECOVERY_COMPLETE: END_OF_PRIOR_CONTEXT]"
    return f"\n{template}\n\n"

# Initialize the AgentFramework with cloud-fallback
framework = AgentFramework(log_callback=log_to_queue)
framework.cancel_check = check_cancelled

def check_invalid_tickers(symbols: List[str]) -> List[str]:
    # Normalize symbols to uppercase and strip whitespace
    symbols = [s.strip().upper() for s in symbols if s.strip()]
    if not symbols:
        return []
    
    try:
        from fetch_stocks import safe_yf_get
        syms = ",".join(symbols)
        url = f"https://query1.finance.yahoo.com/v7/finance/quote?symbols={syms}"
        r = safe_yf_get(url, timeout=3)
        if r.status_code != 200:
            # API failure, do not block the user to avoid false positives
            return []
        data = r.json()
        results = data.get('quoteResponse', {}).get('result', [])
        valid_symbols = {q['symbol'].upper() for q in results}
        # A ticker is invalid if it was queried but is not in the valid_symbols returned
        invalid = [s for s in symbols if s not in valid_symbols]
        return invalid
    except Exception as e:
        print(f"[Validation Error] Exception in check_invalid_tickers: {e}")
        # Network/Parsing failure, do not block the user
        return []

# ---------------------------------------------------------------------------
# Subagent & Council Tool Definitions
# ---------------------------------------------------------------------------

def _load_live_analytics_context() -> tuple:
    try:
        from agent_factory import load_live_analytics_context
    except ImportError:
        from python.agent_factory import load_live_analytics_context
    return load_live_analytics_context()


def _compact_data_packet_for_llm(
    slim_tickers: List[Dict[str, Any]],
    precomputed_analytics: Optional[Dict[str, Any]],
    trade_lessons_list: List[Any],
) -> tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], List[Any]]:
    """
    Losslessly trims redundant/bulky fields from DATA_PACKET before LLM injection
    (without mutating inputs or touching /api/analytics responses):
    - Drops None/empty optional fields from slim_tickers (keeps fail-closed price/validity/freshness).
    - Deduplicates top-level colab_vol_surface / colab_sec_nlp ticker maps (already attached
      per-ticker on positions/watchlist_signals and available via MCP read_colab_quant_signals).
    - Strips bulky raw SEC NLP quote arrays from inline rows (still available via MCP).
    - Compacts trade_lessons to concise summaries (full memory searchable via MCP search_trade_memory).
    """
    always_keep = {"ticker", "price", "price_validity", "freshness"}
    compact_tickers: List[Dict[str, Any]] = []
    for item in slim_tickers or []:
        if not isinstance(item, collections.abc.Mapping):
            continue
        compact_tickers.append({
            k: v for k, v in item.items()
            if k in always_keep or (v is not None and v != "")
        })

    compact_analytics: Optional[Dict[str, Any]] = None
    if isinstance(precomputed_analytics, collections.abc.Mapping):
        compact_analytics = dict(precomputed_analytics)
        for colab_key in ("colab_vol_surface", "colab_sec_nlp", "colab_tail_risk"):
            blob = compact_analytics.get(colab_key)
            if isinstance(blob, collections.abc.Mapping) and isinstance(blob.get("tickers"), collections.abc.Mapping):
                meta = {k: v for k, v in blob.items() if k != "tickers"}
                meta["ticker_count"] = len(blob.get("tickers") or {})
                meta["note"] = "Per-ticker details attached on positions/watchlist_signals; use MCP read_colab_quant_signals for full data."
                compact_analytics[colab_key] = meta
        for list_key in ("positions", "watchlist_signals"):
            rows = compact_analytics.get(list_key)
            if isinstance(rows, list):
                trimmed_rows = []
                for row in rows:
                    if not isinstance(row, collections.abc.Mapping):
                        trimmed_rows.append(row)
                        continue
                    row_copy = dict(row)
                    sec_nlp = row_copy.get("sec_nlp")
                    if isinstance(sec_nlp, collections.abc.Mapping):
                        row_copy["sec_nlp"] = {
                            k: v for k, v in sec_nlp.items()
                            if k not in ("snippets", "evidence_quotes", "raw_filings")
                        }
                    trimmed_rows.append(row_copy)
                compact_analytics[list_key] = trimmed_rows

    compact_lessons: List[Any] = []
    for entry in (trade_lessons_list or [])[-10:]:
        if isinstance(entry, collections.abc.Mapping):
            compact_entry: Dict[str, Any] = {}
            for key in ("rule_code", "id", "category", "status", "ticker", "date"):
                if entry.get(key) not in (None, ""):
                    compact_entry[key] = entry.get(key)
            for text_key in ("directive_text", "rule", "lesson"):
                raw_txt = entry.get(text_key)
                if isinstance(raw_txt, str) and raw_txt.strip():
                    cleaned = " ".join(raw_txt.split())
                    compact_entry[text_key] = cleaned[:180] + ("…" if len(cleaned) > 180 else "")
                    break
            compact_lessons.append(compact_entry or dict(entry))
        elif isinstance(entry, str):
            cleaned = " ".join(entry.split())
            compact_lessons.append(cleaned[:180] + ("…" if len(cleaned) > 180 else ""))
        else:
            compact_lessons.append(entry)

    return compact_tickers, compact_analytics, compact_lessons


def _with_portfolio_risk(analytics: Dict[str, Any]) -> Dict[str, Any]:
    """Adds how the holdings move together, measured over the cached daily history."""
    try:
        import fetch_stocks
        risk = compute_portfolio_risk(analytics.get("positions"), fetch_stocks.cache.history)
    except Exception as e:
        framework.log(f"[System Warning] Portfolio risk failed: {redact_secrets(str(e))}")
        risk = {"available": False, "reason": "Calculation failed."}
    return {**analytics, "portfolio_risk": risk}


def _with_event_reactions(analytics: Dict[str, Any], next_event_only: bool = False) -> Dict[str, Any]:
    """Adds how the holdings moved on past macro releases. The Council gets only the next release's table."""
    try:
        import fetch_stocks
        next_event = ((analytics.get("macro_calendar") or {}).get("next_event") or {}).get("name")
        tickers = [p.get("ticker") for p in analytics.get("positions") or []]
        reactions = compute_event_reactions(tickers, fetch_stocks.cache.history, next_event)
        if next_event_only and reactions["available"]:
            name = reactions["next_event"]
            if name is None:
                return analytics
            reactions = {**reactions, "events": {name: reactions["events"][name]}}
    except Exception as e:
        framework.log(f"[System Warning] Event reactions failed: {redact_secrets(str(e))}")
        reactions = {"available": False, "reason": "Calculation failed."}
    return {**analytics, "event_reactions": reactions}


try:
    from agent_factory import build_agent_runtime
except ImportError:
    from python.agent_factory import build_agent_runtime

_runtime = build_agent_runtime(
    framework,
    analytics_context_loader=_load_live_analytics_context,
    analytics_engine_provider=lambda: ANALYTICS_ENGINE,
    sec_fetcher_provider=lambda: fetch_recent_sec_filings,
)
macro_sentinel = _runtime.macro_sentinel
research_engine = _runtime.research_engine
macro_narrative_engine = _runtime.macro_narrative_engine
data_analyst = _runtime.data_analyst
state_validation_router = _runtime.state_validation_router
rule_enforcer_engine = _runtime.rule_enforcer_engine
execution = _runtime.execution
gex_engine = _runtime.gex_engine
regime_engine = _runtime.regime_engine
strategy_engine = _runtime.strategy_engine
sentiment_engine = _runtime.sentiment_engine
structural_engine = _runtime.structural_engine
context_engine = _runtime.context_engine
technical_validator = _runtime.technical_validator
post_trade_review = _runtime.post_trade_review
review_log_engine = _runtime.review_log_engine
bullish_advocate = _runtime.bullish_advocate
red_team_pessimist = _runtime.red_team_pessimist
neutral_structuralist = _runtime.neutral_structuralist
refresh_analytics = _runtime.refresh_analytics_tool
council_members = _runtime.council_members
ask_council = _runtime.ask_council
terminal_tools = _runtime.terminal_tools
terminal_instruction = _runtime.terminal_instruction
ORCHESTRATOR_MODEL = _runtime.orchestrator_model



active_model_warning = None

def check_model_validity(model_name: str) -> str:
    """
    Antigravity App Agent execution model validity check.
    All registered Antigravity models are valid locally.
    """
    return None

active_model_warning = check_model_validity(ORCHESTRATOR_MODEL)
if active_model_warning:
    framework.log(f"[System Warning] {active_model_warning}")


# Initialize the global Chat object
def create_new_session():
    global ORCHESTRATOR_MODEL
    sys_instruction = framework._get_sys_instruction(terminal_instruction)
    return framework.create_chat_session(sys_instruction, terminal_tools, ORCHESTRATOR_MODEL)

global_chat_session = create_new_session()
_session_hydrated = False # Global flag for tracking memory hydration


def _retire_session_conversation(session: Any, reason: str) -> None:
    """S5b: delete a replaced chat session's resumable agy conversation (never fatal)."""
    try:
        retire = getattr(session, "retire_conversation", None)
        if callable(retire):
            retire(reason)
    except Exception as exc:
        framework.log(f"[System Warning] Could not retire Council conversation: {exc}")

class ChatRequest(BaseModel):
    message: str
    history: list = []
    skip_debate: bool = False # New: Support for browser session memory
    include_charts: bool = False
    quick_mode: bool = False
    turn_id: Optional[str] = None


QUICK_MODE_ALLOWED_TOOLS = frozenset({
    "read_ssot",
    "update_ssot",
    "read_trade_lessons",
    "update_trade_lessons",
    "get_market_data",
    "read_decision_log",
    "search_trade_memory",
    "run_decision_backtest",
    "fetch_sec_filings",
    "read_colab_quant_signals",
    "refresh_analytics",
    "ask_state_validation_router",
})


class CancelChatRequest(BaseModel):
    turn_id: Optional[str] = None


def should_attach_charts(req: ChatRequest) -> bool:
    """Attach chart screenshots only when explicitly requested by the client."""
    return bool(getattr(req, "include_charts", False))


def _known_tickers() -> set:
    """Tracked + live-feed ticker symbols, used to filter symbols parsed out of model prose."""
    try:
        import fetch_stocks
        snap_tickers = fetch_stocks.get_global_state_snapshot().get("tickers", [])
        known = {
            str(t.get("ticker")).strip().upper()
            for t in snap_tickers
            if isinstance(t, dict) and t.get("ticker")
        }
        known.update(
            str(t).strip().upper()
            for t in (list(getattr(fetch_stocks, "ALL_TICKERS", []) or []) + list(getattr(fetch_stocks, "TICKERS", []) or []))
            if str(t).strip()
        )
        return known
    except Exception as e:
        framework.log(f"[System Warning] Known-ticker lookup failed: {redact_secrets(str(e))}")
        return set()


_ACTIONABLE_SPOT_FRESHNESS = frozenset({"CURRENT", "DELAYED"})


def _canonical_aware_iso(raw: Any) -> Optional[str]:
    """Return canonical UTC ISO-8601 for a strict aware timestamp; None if absent, naive, or -00:00."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or s.endswith("-00:00"):
        return None
    iso = f"{s[:-1]}+00:00" if s.endswith(("Z", "z")) else s
    from datetime import datetime as _dt, timezone as _tz
    try:
        parsed = _dt.fromisoformat(iso)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(_tz.utc).isoformat()


def _market_only_snapshot_view(live_state: Optional[Any] = None) -> Dict[str, Any]:
    """Extract a market-only copy (`status` and `tickers` only) from an existing snapshot.

    Never reads protected financial state (`local_storage_state`, SSOT, balances) and never
    initiates new external market-data requests.
    """
    source = live_state
    if not isinstance(source, collections.abc.Mapping):
        try:
            import fetch_stocks
            source = fetch_stocks.get_global_state_snapshot()
        except Exception as e:
            framework.log(f"[System Warning] Market snapshot lookup for decision logging failed: {redact_secrets(str(e))}")
            return {"status": None, "tickers": []}
    if not isinstance(source, collections.abc.Mapping):
        return {"status": None, "tickers": []}

    raw_tickers = source.get("tickers")
    clean_tickers: List[Dict[str, Any]] = []
    if isinstance(raw_tickers, collections.abc.Sequence) and not isinstance(raw_tickers, (str, bytes)):
        for t in raw_tickers:
            if isinstance(t, collections.abc.Mapping) and t.get("ticker"):
                clean_tickers.append(dict(t))
    return {
        "status": source.get("status"),
        "tickers": clean_tickers,
    }


def _live_spot_observations(live_state: Optional[Any] = None) -> Dict[str, Dict[str, Any]]:
    """Latest actionable live spot observations with provenance from the market daemon snapshot.

    Enforces the existing market-data validity/freshness policy (`price > 0`,
    `price_validity == 'VALID'`, `freshness in ('CURRENT', 'DELAYED')`) and retains each
    symbol's actual source `observation_time` without substituting wall-clock time.
    """
    observations: Dict[str, Dict[str, Any]] = {}
    try:
        snapshot = _market_only_snapshot_view(live_state)
        for t in snapshot.get("tickers", []) or []:
            if not isinstance(t, dict) or not t.get("ticker"):
                continue
            try:
                val = float(t.get("price"))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(val) or val <= 0:
                continue
            validity = str(t.get("price_validity") or "UNAVAILABLE").strip().upper()
            freshness = str(t.get("freshness") or "UNAVAILABLE").strip().upper()
            if validity != "VALID" or freshness not in _ACTIONABLE_SPOT_FRESHNESS:
                continue
            sym = str(t["ticker"]).strip().upper()
            observations[sym] = {
                "price": val,
                "price_validity": validity,
                "freshness": freshness,
                "observation_time": _canonical_aware_iso(t.get("observation_time")),
            }
    except Exception as e:
        framework.log(f"[System Warning] Live price lookup for decision logging failed: {redact_secrets(str(e))}")
    return observations


def _live_spot_prices(live_state: Optional[Any] = None) -> Dict[str, float]:
    """Latest actionable live price per ticker from the market daemon snapshot (empty when unavailable)."""
    return {sym: obs["price"] for sym, obs in _live_spot_observations(live_state=live_state).items()}


_VALID_LOG_REGIME_STATES = frozenset({"BULL_QUIET", "BULL_VOLATILE", "BEAR_QUIET", "BEAR_VOLATILE", "NEUTRAL"})


def _extract_contemporaneous_regime(
    precomputed_analytics: Optional[Dict[str, Any]],
    spy_obs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Extract verifiable decision-time regime metadata without inventing defaults when telemetry is absent."""
    if not isinstance(precomputed_analytics, collections.abc.Mapping):
        return {}
    reg = precomputed_analytics.get("regime")
    if not isinstance(reg, collections.abc.Mapping):
        return {}
    vol_state = str(reg.get("volatility_state") or "").strip().upper()
    if vol_state not in _VALID_LOG_REGIME_STATES:
        return {}
    raw_vix = reg.get("vix")
    vix_val = None
    if raw_vix is not None and not isinstance(raw_vix, bool):
        try:
            vf = float(raw_vix)
            if math.isfinite(vf) and vf > 0:
                vix_val = round(vf, 2)
        except (TypeError, ValueError):
            vix_val = None
    # NEUTRAL is the analytics fallback when neither VIX nor SPY telemetry is usable;
    # only record NEUTRAL when contemporaneous macro telemetry (VIX or actionable SPY) verified it.
    if vol_state == "NEUTRAL" and vix_val is None and spy_obs is None:
        return {}
    meta: Dict[str, Any] = {"regime": vol_state}
    if vix_val is not None:
        meta["vix_at_eval"] = vix_val
    vol_regime = str(reg.get("volatility_regime") or "").strip().upper()
    if vol_regime:
        meta["volatility_regime"] = vol_regime
    return meta


def _log_chat_recommendations(
    response_text: str,
    turn_id: str,
    known_tickers: Optional[set],
    raw_payload_json: Optional[str] = None,
    precomputed_analytics: Optional[Dict[str, Any]] = None,
    *,
    live_state: Optional[Any] = None,
    snapshot_fingerprint: Optional[str] = None,
    capture_stats: Optional[Dict[str, Any]] = None,
) -> int:
    """Appends one decision_log row per `[ACTION] TICKER ... $price` recommendation in a Council reply.

    Persists every valid, parsed per-ticker recommendation regardless of S_A status (`VALID`,
    `MISSING`, or `INVALID`). `agreement_score_sa` is stored ONLY when status is `VALID` (never
    coerced to 0 or a default, and raw invalid values are never persisted); explicit three-state
    `agreement_score_status` is preserved for exact backtest reconciliation.

    Attaches a compact, validated, market-only contemporaneous evidence snapshot derived strictly
    from the decision-time `live_state` and `precomputed_analytics` (never copying SSOT/balances
    or initiating new market-data requests).
    """
    conflicts: List[Dict[str, Any]] = []
    try:
        recos = extract_chat_recommendations(response_text, known_tickers or None, conflicts_out=conflicts)
    except Exception as e:
        framework.log(f"[System Warning] Recommendation extraction failed: {redact_secrets(str(e))}")
        return 0
    for c in conflicts:
        # Amendment A-1: a reply that both holds and trims a ticker is not logged for that ticker.
        framework.log(
            f"[System Warning] Not logging {c['ticker']}: the reply recommends conflicting actions "
            f"({' + '.join(c['actions'])}) in the same session (amendment A-1)."
        )
    parsed_count = len(recos)
    if not recos:
        if isinstance(capture_stats, dict):
            capture_stats.update({
                "parsed_count": 0,
                "conflicting_tickers": [c["ticker"] for c in conflicts],
                "conflicts": list(conflicts),
                "recos": [],
                "deduped_count": 0,
                "logged_count": 0,
                "agreement_score_available": False,
                "agreement_score_status": "MISSING",
                "agreement_score_sa": None,
            })
        return 0
    try:
        agreement_sa, agreement_sa_status = extract_agreement_score_with_status(raw_payload_json, response_text)
    except Exception:
        agreement_sa, agreement_sa_status = None, "INVALID"
    if agreement_sa_status != "VALID" or agreement_sa is None:
        agreement_sa = None
        if agreement_sa_status not in ("MISSING", "INVALID"):
            agreement_sa_status = "INVALID"
    agreement_basis = extract_agreement_basis(raw_payload_json) if agreement_sa_status == "VALID" else None
    if agreement_sa_status != "VALID":
        framework.log(
            f"[System] Council reply S_A status={agreement_sa_status}; logging "
            f"{len(recos)} recommendation(s) without agreement_score_sa."
        )
    recos = list({r["ticker"]: r for r in reversed(recos)}.values())[::-1]
    from datetime import datetime as _dt, timezone as _tz
    ts = _dt.now(_tz.utc).isoformat()
    snapshot_view = _market_only_snapshot_view(live_state)
    obs_by_ticker = _live_spot_observations(live_state=snapshot_view)
    spy_obs = obs_by_ticker.get("SPY")
    regime_meta = _extract_contemporaneous_regime(precomputed_analytics, spy_obs=spy_obs)
    plain_analytics = (
        {"regime": dict(precomputed_analytics["regime"])}
        if isinstance(precomputed_analytics, collections.abc.Mapping)
        and isinstance(precomputed_analytics.get("regime"), collections.abc.Mapping)
        else None
    )
    logged = 0
    try:
        service = get_persistence_service()
        for reco in recos:
            stock_obs = obs_by_ticker.get(reco["ticker"])
            spot = stock_obs["price"] if stock_obs else None
            votes: Dict[str, Any] = {
                "source": "chat_recommendation",
                "price": spot,
                "level": reco["level"],
                "agreement_score_status": agreement_sa_status,
            }
            if agreement_sa_status == "VALID" and agreement_sa is not None:
                votes["agreement_score_sa"] = agreement_sa
                if agreement_basis is not None:
                    votes["agreement_score_basis"] = agreement_basis
            if regime_meta:
                votes.update(regime_meta)
            if stock_obs is not None:
                votes["price_validity"] = stock_obs["price_validity"]
                votes["price_freshness"] = stock_obs["freshness"]
                if stock_obs["observation_time"] is not None:
                    votes["price_observed_at_utc"] = stock_obs["observation_time"]
            if spy_obs is not None:
                votes["spy_price"] = spy_obs["price"]
                votes["spy_price_validity"] = spy_obs["price_validity"]
                votes["spy_freshness"] = spy_obs["freshness"]
                if spy_obs["observation_time"] is not None:
                    votes["spy_observed_at_utc"] = spy_obs["observation_time"]
            try:
                votes["market_evidence"] = build_market_evidence_snapshot(
                    decision_timestamp_utc=ts,
                    session_id=turn_id,
                    ticker=reco["ticker"],
                    action=reco["action"],
                    live_state=snapshot_view,
                    precomputed_analytics=plain_analytics,
                    snapshot_fingerprint=snapshot_fingerprint,
                )
            except Exception as ev_err:
                framework.log(
                    f"[System Warning] Market evidence snapshot skipped for {reco['ticker']}: "
                    f"{redact_secrets(str(ev_err))}"
                )
            service.append_decision_log({
                "session_id": turn_id,
                "ticker": reco["ticker"],
                "action_proposed": reco["action"],
                "decision_outcome": "RECOMMENDED",
                # price = live spot at decision time (backtest entry); level = stop/limit the bullet cites
                "votes": votes,
                "transcript_text": reco["text"],
                "timestamp": ts,
                "price": spot,
            })
            logged += 1
    except PermissionError:
        raise
    except Exception as e:
        framework.log(f"[System Warning] Recommendation logging stopped after {logged} row(s): {redact_secrets(str(e))}")
    if isinstance(capture_stats, dict):
        capture_stats.update({
            "parsed_count": parsed_count,
            "conflicting_tickers": [c["ticker"] for c in conflicts],
            "conflicts": list(conflicts),
            "recos": [
                {
                    "ticker": r.get("ticker"),
                    "action": r.get("action"),
                    "level": r.get("level"),
                    "text": r.get("text"),
                }
                for r in recos
            ],
            "deduped_count": len(recos),
            "logged_count": logged,
            "agreement_score_available": agreement_sa_status == "VALID",
            "agreement_score_status": agreement_sa_status,
            "agreement_score_sa": agreement_sa if agreement_sa_status == "VALID" else None,
            "agreement_score_basis": agreement_basis if agreement_sa_status == "VALID" else None,
        })
    if logged:
        framework.log(f"[System] Logged {logged} per-ticker recommendation(s) to decision_log for backtesting.")
    return logged


_ACTIONABLE_ACTIONS = frozenset({"BUY", "ADD", "EXECUTE", "TRIM", "SELL"})
_LONG_ENTRY_ACTIONS = frozenset({"BUY", "ADD", "EXECUTE"})
_INFORMATIONAL_ACTIONS = frozenset({"HOLD", "WATCH", "WAIT", "AVOID", "REJECT"})
_INFORMATIONAL_MACRO_WARNING_RULES = frozenset({"IEF_YIELD_ALERT"})
_INFORMATIONAL_MACRO_WARNING_ACTIONS = frozenset({"YIELDS_RISING_RISK"})


def _is_informational_macro_warning(veto_item: Any) -> bool:
    """True for advisory macro headwind warnings (e.g. intraday IEF drop) that do not block entries."""
    if not isinstance(veto_item, collections.abc.Mapping):
        return False
    rid = str(veto_item.get("rule_id") or "").strip().upper()
    act = str(veto_item.get("action") or "").strip().upper()
    return rid in _INFORMATIONAL_MACRO_WARNING_RULES or act in _INFORMATIONAL_MACRO_WARNING_ACTIONS


def _evaluate_reco_trigger_state(
    reco_text: str,
    level_val: Optional[float],
    act_spot: Optional[float],
) -> tuple[str, bool]:
    """Deterministically check whether a BUY/TRIM/SELL recommendation's price condition is met.

    Returns ``(trigger_state, is_immediately_actionable)``:
    - ``("DATA_NOT_LIVE", False)`` when no valid current/delayed spot exists.
    - ``("CONDITION_MET", True)`` only when an explicit threshold is already satisfied by spot
      (or spot is at the stated price within 0.25% with no conditional wait phrasing).
    - ``("AWAITING_TRIGGER", False)`` when a stated trigger price has not been reached, or
      conditional language appears without a verifiable reached threshold.
    - ``("IMMEDIATE", True)`` only when no price condition or conditional wait phrasing exists.
    """
    import re

    if act_spot is None or not math.isfinite(act_spot) or act_spot <= 0:
        return ("DATA_NOT_LIVE", False)

    txt = str(reco_text or "")
    upside_re = re.compile(
        r"\b(?:rall(?:y|ies|ied)|breaks?|rises?|crosses?|closes?|moves?|pushes?|breakout|reclaims?)"
        r"\s+(?:above|over|through)\b|\babove\s+\$",
        re.IGNORECASE,
    )
    downside_re = re.compile(
        r"\b(?:breaks?|drops?|falls?|closes?|slips?|breach(?:es|ed)?|loses?)"
        r"\s+(?:below|under)\b|\b(?:breach(?:es|ed)?|below|pullback\s+to|dip\s+to|retest(?:s|ing)?)"
        r"\s+(?:the\s+)?\$",
        re.IGNORECASE,
    )
    conditional_re = re.compile(
        r"\b(?:if\b|when\b|once\b|wait\s+for\b|"
        r"on\s+(?:a\s+)?(?:pullback|dip|breakout|reclaim|retest|breach)|"
        r"above\s+\$|below\s+\$)",
        re.IGNORECASE,
    )

    if level_val is not None:
        if upside_re.search(txt):
            return ("CONDITION_MET", True) if act_spot >= level_val else ("AWAITING_TRIGGER", False)
        if downside_re.search(txt):
            return ("CONDITION_MET", True) if act_spot <= level_val else ("AWAITING_TRIGGER", False)
        if (abs(act_spot - level_val) / act_spot) <= 0.0025 and not conditional_re.search(txt):
            return ("CONDITION_MET", True)
        return ("AWAITING_TRIGGER", False)

    if conditional_re.search(txt):
        return ("AWAITING_TRIGGER", False)
    return ("IMMEDIATE", True)


def _build_chat_recommendation_meta(
    *,
    response_text: str,
    raw_payload_json: Optional[str],
    capture_stats: Dict[str, Any],
    live_state: Optional[Any],
    precomputed_analytics: Optional[Any],
    payload_result: Optional[Dict[str, Any]],
    pending_proposals: List[Dict[str, Any]],
    pending_improvements: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build additive, read-only recommendation metadata for POST /api/chat.

    Uses only already-captured decision-time market state and authoritative precomputed
    analytics (never triggers new market-data fetches and never copies SSOT or cash balances).
    """
    raw_meta = live_state.get("_meta") if isinstance(live_state, collections.abc.Mapping) else None
    snap_ts = _canonical_aware_iso(raw_meta.get("timestamp_utc")) if isinstance(raw_meta, collections.abc.Mapping) else None
    if snap_ts and snap_ts.endswith("+00:00"):
        snap_ts = snap_ts[:-6] + "Z"
    as_of_utc = snap_ts

    snapshot_view = _market_only_snapshot_view(live_state)
    market_status = str(snapshot_view.get("status") or "UNKNOWN").strip() or "UNKNOWN"
    raw_rows_by_ticker: Dict[str, Dict[str, Any]] = {}
    for row in snapshot_view.get("tickers") or []:
        if isinstance(row, dict) and row.get("ticker"):
            raw_rows_by_ticker[str(row["ticker"]).strip().upper()] = row
    actionable_obs = _live_spot_observations(live_state=snapshot_view)
    spy_obs = actionable_obs.get("SPY")

    # Overall market freshness from ALL observed snapshot rows without masking stale/missing tickers.
    if raw_rows_by_ticker:
        row_fresh = {str(r.get("freshness") or "UNAVAILABLE").strip().upper() for r in raw_rows_by_ticker.values()}
        non_live = row_fresh - {"CURRENT", "DELAYED"}
        if actionable_obs and not non_live:
            fresh_set = {obs["freshness"] for obs in actionable_obs.values()}
            market_freshness = "CURRENT" if "CURRENT" in fresh_set else "DELAYED"
        elif actionable_obs and non_live:
            market_freshness = "PARTIAL"
        elif "HISTORICAL" in row_fresh:
            market_freshness = "HISTORICAL"
        elif "STALE" in row_fresh:
            market_freshness = "STALE"
        else:
            market_freshness = "UNAVAILABLE"
    else:
        market_freshness = "UNAVAILABLE"

    # Resolve three-state S_A strictly (VALID / MISSING / INVALID); never coerce invalid/missing.
    sa_val = capture_stats.get("agreement_score_sa")
    sa_status = str(capture_stats.get("agreement_score_status") or "").strip().upper()
    sa_basis = capture_stats.get("agreement_score_basis")
    if sa_status not in ("VALID", "MISSING", "INVALID") or (sa_status == "MISSING" and not capture_stats.get("recos")):
        try:
            sa_val, sa_status = extract_agreement_score_with_status(raw_payload_json, response_text)
        except Exception:
            sa_val, sa_status = None, "INVALID"
        if sa_status != "VALID" or sa_val is None:
            sa_val = None
            if sa_status not in ("MISSING", "INVALID"):
                sa_status = "INVALID"
        sa_basis = extract_agreement_basis(raw_payload_json) if sa_status == "VALID" else None

    # Deterministic market & risk facts (strictly from precomputed_analytics — never narrative).
    has_analytics = isinstance(precomputed_analytics, collections.abc.Mapping)
    regime_meta = _extract_contemporaneous_regime(precomputed_analytics, spy_obs=spy_obs) if has_analytics else {}
    raw_vetoes = list(precomputed_analytics.get("global_vetoes") or []) if has_analytics else []
    global_vetoes: List[Dict[str, Any]] = []
    for v in raw_vetoes:
        if isinstance(v, collections.abc.Mapping):
            global_vetoes.append({
                "rule_id": str(v.get("rule_id") or "").strip() or None,
                "action": str(v.get("action") or "").strip() or None,
                "reason": str(v.get("reason") or "").strip() or None,
            })
    macro_cal = precomputed_analytics.get("macro_calendar") if has_analytics else None
    macro_shield_active = (
        bool(macro_cal.get("shield_active"))
        if isinstance(macro_cal, collections.abc.Mapping) and macro_cal.get("shield_active") is not None
        else None
    )
    raw_buy_limits = precomputed_analytics.get("new_buy_limits") if has_analytics else None
    new_buy_limits = None
    if isinstance(raw_buy_limits, collections.abc.Mapping):
        size_cap = raw_buy_limits.get("size_cap")
        blocked_setups = list(raw_buy_limits.get("blocked_setups") or [])
        if size_cap is not None or blocked_setups:
            new_buy_limits = {
                "size_cap": size_cap,
                "binding_rule": raw_buy_limits.get("binding_rule"),
                "blocked_setups": blocked_setups,
            }

    # Authoritative per-ticker exposure & P&L percentages only (no SSOT/cash balances copied).
    exposure_by_ticker: Dict[str, Dict[str, Any]] = {}
    if has_analytics:
        risk_weights: Dict[str, Dict[str, Any]] = {}
        pr = precomputed_analytics.get("portfolio_risk")
        if isinstance(pr, collections.abc.Mapping) and pr.get("available"):
            for h in pr.get("holdings") or []:
                if isinstance(h, collections.abc.Mapping) and h.get("ticker"):
                    risk_weights[str(h["ticker"]).strip().upper()] = {
                        "weight_pct": h.get("weight_pct"),
                        "risk_share_pct": h.get("risk_share_pct"),
                    }
        positions_list = [p for p in (precomputed_analytics.get("positions") or []) if isinstance(p, collections.abc.Mapping)]
        total_mv = 0.0
        for p in positions_list:
            val_obj = p.get("valuation") if isinstance(p.get("valuation"), collections.abc.Mapping) else {}
            mv = p.get("market_value_usd") if p.get("market_value_usd") is not None else val_obj.get("market_value_usd")
            try:
                mv_f = float(mv)
                if math.isfinite(mv_f) and mv_f > 0:
                    total_mv += mv_f
            except (TypeError, ValueError):
                pass
        for p in positions_list:
            sym = str(p.get("ticker") or "").strip().upper()
            if not sym:
                continue
            val_obj = p.get("valuation") if isinstance(p.get("valuation"), collections.abc.Mapping) else {}
            pnl_pct = p.get("unrealized_pnl_pct")
            price_basis = "LIVE"
            if pnl_pct is None and val_obj.get("unrealized_pnl_pct") is not None:
                pnl_pct = val_obj.get("unrealized_pnl_pct")
                price_basis = str(val_obj.get("basis") or "LAST_KNOWN").upper()
            elif p.get("price") is None and val_obj.get("basis"):
                price_basis = str(val_obj.get("basis")).upper()
            weight_pct = risk_weights.get(sym, {}).get("weight_pct")
            if weight_pct is None and total_mv > 0:
                mv = p.get("market_value_usd") if p.get("market_value_usd") is not None else val_obj.get("market_value_usd")
                try:
                    mv_f = float(mv)
                    if math.isfinite(mv_f) and mv_f > 0:
                        weight_pct = round((mv_f / total_mv) * 100.0, 1)
                except (TypeError, ValueError):
                    pass
            exposure_by_ticker[sym] = {
                "held": True,
                "weight_pct": weight_pct,
                "risk_share_pct": risk_weights.get(sym, {}).get("risk_share_pct"),
                "unrealized_pnl_pct": round(float(pnl_pct), 2) if pnl_pct is not None and math.isfinite(float(pnl_pct)) else None,
                "price_basis": price_basis,
            }

    pending_proposal_tickers = set()
    for prop in pending_proposals or []:
        if isinstance(prop, collections.abc.Mapping):
            for pos_chg in prop.get("positions") or []:
                if isinstance(pos_chg, collections.abc.Mapping) and pos_chg.get("ticker"):
                    pending_proposal_tickers.add(str(pos_chg["ticker"]).strip().upper())

    is_halted = bool(payload_result is not None and payload_result.get("state") == "skipped")
    has_pending = bool(pending_proposals or pending_improvements)
    blocking_vetoes = [v for v in global_vetoes if not _is_informational_macro_warning(v)]
    informational_warnings = [v for v in global_vetoes if _is_informational_macro_warning(v)]
    has_blocking_vetoes = len(blocking_vetoes) > 0

    structured_recos: List[Dict[str, Any]] = []
    for r in capture_stats.get("recos") or []:
        sym = str(r.get("ticker") or "").strip().upper()
        action = str(r.get("action") or "").strip().upper()
        if not sym or not action:
            continue
        raw_row = raw_rows_by_ticker.get(sym) or {}
        act_obs = actionable_obs.get(sym)
        validity = str(raw_row.get("price_validity") or "UNAVAILABLE").strip().upper()
        freshness = str(raw_row.get("freshness") or "UNAVAILABLE").strip().upper()
        obs_time = _canonical_aware_iso(raw_row.get("observation_time"))
        if obs_time and obs_time.endswith("+00:00"):
            obs_time = obs_time[:-6] + "Z"
        raw_price = raw_row.get("price")
        try:
            spot_val = float(raw_price) if raw_price is not None else None
            if spot_val is not None and (not math.isfinite(spot_val) or spot_val <= 0):
                spot_val = None
        except (TypeError, ValueError):
            spot_val = None

        raw_level = r.get("level")
        try:
            level_val = float(raw_level) if raw_level is not None else None
            if level_val is not None and (not math.isfinite(level_val) or level_val <= 0):
                level_val = None
        except (TypeError, ValueError):
            level_val = None

        act_spot = act_obs["price"] if act_obs is not None else None
        trigger_state, condition_ready = _evaluate_reco_trigger_state(
            str(r.get("text") or ""),
            level_val,
            act_spot,
        )

        # Deterministic direction_hint ONLY when contemporaneous actionable spot and unreached target differ.
        direction_hint = None
        if act_spot is not None and level_val is not None:
            if level_val > act_spot:
                direction_hint = ">="
            elif level_val < act_spot:
                direction_hint = "<="

        if is_halted or (action in _LONG_ENTRY_ACTIONS and has_blocking_vetoes):
            item_status = "BLOCKED"
        elif sym in pending_proposal_tickers:
            item_status = "PENDING_APPROVAL"
        elif action in _ACTIONABLE_ACTIONS:
            item_status = "ACTIONABLE" if condition_ready else "INFORMATIONAL"
        elif action in _INFORMATIONAL_ACTIONS:
            item_status = "INFORMATIONAL"
        else:
            item_status = "UNAVAILABLE"

        structured_recos.append({
            "ticker": sym,
            "action": action,
            "level": level_val,
            "direction_hint": direction_hint,
            "trigger_state": trigger_state if action in _ACTIONABLE_ACTIONS else None,
            "price": spot_val,
            "price_validity": validity,
            "freshness": freshness,
            "observation_time": obs_time,
            "price_source": raw_row.get("price_source"),
            "portfolio_exposure": exposure_by_ticker.get(sym),
            "item_status": item_status,
        })

    conflicts = [
        {"ticker": c.get("ticker"), "actions": list(c.get("actions") or [])}
        for c in (capture_stats.get("conflicts") or [])
        if isinstance(c, collections.abc.Mapping) and c.get("ticker")
    ]

    # Turn-level deterministic status (never inferred from narrative prose).
    if is_halted:
        turn_status = "BLOCKED"
        status_reason = str(payload_result.get("reason") or "Council halt or state-absence veto active")
    elif has_pending:
        turn_status = "PENDING_APPROVAL"
        status_reason = "Proposed changes require explicit Owner approval"
    elif any(item["item_status"] == "BLOCKED" for item in structured_recos) and not any(
        item["item_status"] == "ACTIONABLE" for item in structured_recos
    ):
        turn_status = "BLOCKED"
        status_reason = "Active global risk veto blocks proposed entry"
    elif any(item["item_status"] == "ACTIONABLE" for item in structured_recos):
        turn_status = "ACTIONABLE"
        status_reason = "Live market quotes verify active setup condition"
    elif structured_recos:
        has_awaiting_trigger = any(
            item.get("trigger_state") == "AWAITING_TRIGGER"
            for item in structured_recos
        )
        has_non_fresh_action = any(
            item.get("trigger_state") == "DATA_NOT_LIVE"
            for item in structured_recos
        )
        turn_status = "INFORMATIONAL"
        if has_awaiting_trigger and not has_non_fresh_action:
            status_reason = "Conditional setup(s) awaiting stated price trigger — advisory only"
        elif has_non_fresh_action:
            status_reason = "Market data is stale, historical, or unavailable — advisory only"
        else:
            status_reason = "Advisory posture (no immediate execution proposed)"
    elif has_analytics or market_status != "UNKNOWN":
        turn_status = "INFORMATIONAL"
        status_reason = "Advisory briefing only"
    else:
        turn_status = "UNAVAILABLE"
        status_reason = "Market and analytics context unavailable"

    return {
        "as_of_utc": as_of_utc,
        "market_status": market_status,
        "market_freshness": market_freshness,
        "status": turn_status,
        "status_reason": status_reason,
        "agreement_score_sa": sa_val if sa_status == "VALID" else None,
        "agreement_score_status": sa_status,
        "agreement_score_basis": sa_basis,
        "agreement_score_note": "Inter-agent consensus strength (S_A), not a probability of trade success.",
        "deterministic_facts": {
            "regime": regime_meta.get("regime"),
            "vix": regime_meta.get("vix_at_eval"),
            "global_vetoes": global_vetoes,
            "blocking_vetoes": blocking_vetoes,
            "informational_warnings": informational_warnings,
            "macro_shield_active": macro_shield_active,
            "new_buy_limits": new_buy_limits,
        },
        "recommendations": structured_recos,
        "conflicts": conflicts,
        "pending_proposal_count": len(pending_proposals or []),
        "pending_improvement_count": len(pending_improvements or []),
    }


def _log_alert_event(event: Dict[str, Any]) -> bool:
    """Persists a fired AlertMonitor event into decision_log for false-alarm backtesting.

    Explicitly isolated from Council `backtest_decision_log()` via `source="alert_sentinel"`
    and `decision_outcome="ALERT_FIRED"`, while `backtest_alert_log()` scores alerts per rule.
    """
    if not isinstance(event, dict):
        return False
    ticker = str(event.get("ticker") or "").strip().upper()
    if not ticker or ticker in {"SESSION", "PORTFOLIO", "SYSTEM", "MARKET", "COUNCIL", "GLOBAL"}:
        return False
    event_price = event.get("price")
    if event_price is None and str(event.get("metric") or "").lower() == "price":
        event_price = event.get("observed_value")

    live_obs = _live_spot_observations()
    ticker_obs = live_obs.get(ticker)
    spy_obs = live_obs.get("SPY")

    price_validity: Optional[str] = None
    price_freshness: Optional[str] = None
    price_observed_at_utc: Optional[str] = None

    if event_price is not None:
        try:
            price = float(event_price)
            price = price if (math.isfinite(price) and price > 0) else None
        except (TypeError, ValueError):
            price = None
        if price is not None:
            raw_pv = str(event.get("price_validity") or "").strip().upper()
            raw_pf = str(event.get("price_freshness") or event.get("freshness") or "").strip().upper()
            raw_po = _canonical_aware_iso(event.get("price_observed_at_utc") or event.get("observation_time"))
            if raw_pv and raw_pf:
                price_validity = raw_pv
                price_freshness = raw_pf
                price_observed_at_utc = raw_po
            elif ticker_obs is not None and math.isclose(price, ticker_obs["price"], rel_tol=1e-6, abs_tol=1e-4):
                price_validity = ticker_obs["price_validity"]
                price_freshness = ticker_obs["freshness"]
                price_observed_at_utc = raw_po or ticker_obs["observation_time"]
    elif ticker_obs is not None:
        price = ticker_obs["price"]
        price_validity = ticker_obs["price_validity"]
        price_freshness = ticker_obs["freshness"]
        price_observed_at_utc = ticker_obs["observation_time"]
    else:
        price = None

    spy_price: Optional[float] = None
    spy_validity: Optional[str] = None
    spy_freshness: Optional[str] = None
    spy_observed_at_utc: Optional[str] = None

    if event.get("spy_price") is not None:
        try:
            sp = float(event.get("spy_price"))
            spy_price = sp if (math.isfinite(sp) and sp > 0) else None
        except (TypeError, ValueError):
            spy_price = None
        if spy_price is not None:
            spy_validity = str(event.get("spy_price_validity") or "").strip().upper() or None
            spy_freshness = str(event.get("spy_freshness") or "").strip().upper() or None
            spy_observed_at_utc = _canonical_aware_iso(event.get("spy_observed_at_utc"))
    elif spy_obs is not None:
        spy_price = spy_obs["price"]
        spy_validity = spy_obs["price_validity"]
        spy_freshness = spy_obs["freshness"]
        spy_observed_at_utc = spy_obs["observation_time"]

    action = infer_alert_action(event)
    votes: Dict[str, Any] = {
        "source": "alert_sentinel",
        "alert_source": str(event.get("source") or "alert"),
        "rule_id": str(event.get("rule_id") or ""),
        "label": str(event.get("label") or ""),
        "severity": str(event.get("severity") or "info"),
        "metric": str(event.get("metric") or ""),
        "op": event.get("op"),
        "price": price,
        "observed_value": event.get("observed_value"),
        "target_value": event.get("target_value"),
        "market_status": str(event.get("market_status") or "UNKNOWN"),
    }
    if price_validity:
        votes["price_validity"] = price_validity
    if price_freshness:
        votes["price_freshness"] = price_freshness
    if price_observed_at_utc:
        votes["price_observed_at_utc"] = price_observed_at_utc
    if spy_price is not None:
        votes["spy_price"] = spy_price
    if spy_validity:
        votes["spy_price_validity"] = spy_validity
    if spy_freshness:
        votes["spy_freshness"] = spy_freshness
    if spy_observed_at_utc:
        votes["spy_observed_at_utc"] = spy_observed_at_utc
    if event.get("news_category"):
        votes["news_category"] = str(event.get("news_category"))
    if event.get("direction"):
        votes["direction"] = str(event.get("direction"))
    if event.get("rotation_signal"):
        votes["rotation_signal"] = str(event.get("rotation_signal"))
    if isinstance(event.get("rotation_snapshot"), dict):
        votes["rotation_snapshot"] = dict(event.get("rotation_snapshot"))

    try:
        get_persistence_service().append_decision_log({
            "session_id": f"alert:{event.get('event_id') or ''}",
            "ticker": ticker,
            "action_proposed": action,
            "decision_outcome": "ALERT_FIRED",
            "votes": votes,
            "transcript_text": str(event.get("message") or event.get("label") or "")[:500],
            "timestamp": str(event.get("triggered_at_utc") or ""),
            "price": price,
        })
        return True
    except Exception as e:
        framework.log(f"[System Warning] Alert event logging failed: {redact_secrets(str(e))}")
        return False


def _process_execution_payload(json_text: str, turn_id: str) -> Dict[str, Any]:
    """
    Stages a model-emitted payload as an owner-approved proposal (never a direct write).
    Returns {"state": "skipped" | "pending" | "no_changes" | "failed", ...}.
    """
    halt_reason = _is_halted_execution_payload(json_text)
    if halt_reason:
        framework.log(f"[System Warning] Skipping SSoT proposal for halted payload: {halt_reason}")
        return {"state": "skipped", "reason": halt_reason}
    try:
        from tool_registry import TRUSTED_SYSTEM_ROLES, execution_role_context, get_active_caller_role
    except ImportError:
        from python.tool_registry import TRUSTED_SYSTEM_ROLES, execution_role_context, get_active_caller_role
    try:
        if get_active_caller_role() in TRUSTED_SYSTEM_ROLES:
            with execution_role_context("Terminal Orchestrator"):
                outcome = PROPOSAL_STORE.submit(json_text, source_role="Terminal Orchestrator", turn_id=turn_id)
        else:
            outcome = PROPOSAL_STORE.submit(json_text, source_role="Terminal Orchestrator", turn_id=turn_id)
    except Exception as pe:
        reason = redact_secrets(str(pe))
        framework.log(f"[System Error] EXECUTION_PAYLOAD rejected: {reason}")
        return {"state": "failed", "reason": reason}
    if outcome.get("status") == "pending":
        proposal = outcome["proposal"]
        framework.log(f"[System] Portfolio proposal {proposal['proposal_id']} staged for owner approval: {proposal['summary']}")
        return {"state": "pending", "proposal": proposal}
    framework.log("[System] EXECUTION_PAYLOAD recorded; no portfolio or cash changes proposed.")
    return {"state": "no_changes"}


def _payload_outcome_text(result: Dict[str, Any]) -> tuple:
    """(fallback text when the model wrote no prose, status badge appended to the response)."""
    state = result["state"]
    if state == "skipped":
        reason = result["reason"]
        return (
            f"*(An Execution Payload was emitted under a Council halt/veto ({reason}); no portfolio change was proposed and authoritative state was preserved.)*",
            f"*⚠️ SSoT update skipped ({reason}). Authoritative state preserved.*",
        )
    if state == "pending":
        summary = result["proposal"]["summary"]
        return (
            "*(The AI Council proposed a portfolio change but did not output a conversational summary for this turn.)*",
            f"*⏳ Portfolio change proposed: {summary}. Nothing has been written yet. Review the diff and click Apply to update your portfolio.*",
        )
    if state == "no_changes":
        return (
            "*(The AI Council completed its routine without proposing portfolio or cash changes.)*",
            "*⚖️ Council payload recorded. No portfolio or cash changes proposed.*",
        )
    reason = result.get("reason", "invalid payload")
    return (
        "*(An Execution Payload was detected in this response, but it was rejected and authoritative state was not updated.)*",
        f"*⚠️ Portfolio payload rejected ({reason}). SSoT synchronization failed. Authoritative state was not updated.*",
    )


def _extract_cancel_turn_id(req: Any) -> Optional[str]:
    if req is None:
        return None
    if isinstance(req, str):
        val = req.strip()
        return val or None
    if isinstance(req, dict):
        val = req.get("turn_id")
        return val.strip() if isinstance(val, str) and val.strip() else None
    val = getattr(req, "turn_id", None)
    return val.strip() if isinstance(val, str) and val.strip() else None


@app.post("/api/cancel_chat")
def cancel_chat(req: Optional[Any] = Body(default=None)):
    global cancel_event, _active_turn_id, _active_turn_event
    requested_turn_id = _extract_cancel_turn_id(req)
    with _turn_registry_lock:
        if requested_turn_id is not None:
            if requested_turn_id == _active_turn_id:
                if _active_turn_event is not None:
                    _active_turn_event.set()
                cancel_event.set()
                framework.log(f"[System] Cancellation signal received for active turn {requested_turn_id}.")
                return {"status": "cancelled", "turn_id": requested_turn_id}
            if requested_turn_id in _completed_turn_ids:
                framework.log(
                    f"[System] Ignored stale cancellation for completed turn {requested_turn_id} (active: {_active_turn_id})."
                )
                return {
                    "status": "ignored_stale",
                    "turn_id": requested_turn_id,
                    "active_turn_id": _active_turn_id,
                }
            evt = _turn_events.get(requested_turn_id)
            if evt is not None:
                evt.set()
            else:
                _record_bounded_precancelled_turn(requested_turn_id)
            framework.log(f"[System] Pre-execution cancellation recorded for turn {requested_turn_id}.")
            return {"status": "cancelled", "turn_id": requested_turn_id}

        if _active_turn_event is not None:
            _active_turn_event.set()
        cancel_event.set()
        active_id = _active_turn_id
    framework.log("[System] Cancellation signal received.")
    return {"status": "cancelled", "turn_id": active_id}

@app.get("/api/prompts/boot")
def get_boot_prompt():
    prompt_path = "prompts/boot_prompt.txt"
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                return {"prompt": f.read().strip()}
        except Exception as e:
            return {"prompt": "", "error": str(e)}
    return {"prompt": ""}

@app.get("/api/prompts/snapshot")
def get_snapshot_prompt():
    prompt_path = "prompts/market_snapshot_prompt.txt"
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                return {"prompt": f.read().strip()}
        except Exception as e:
            return {"prompt": "", "error": str(e)}
    return {"prompt": ""}

@app.get("/api/prompts/news_scan")
def get_news_scan_prompt():
    prompt_path = "prompts/news_scan_prompt.txt"
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                return {"prompt": f.read().strip()}
        except Exception as e:
            return {"prompt": "", "error": str(e)}
    return {"prompt": ""}



@app.get("/api/list_models")
def list_models_endpoint():
    """Return authorized Antigravity App Agent models for local execution."""
    try:
        runner = getattr(framework, "antigravity_runner", None)
        if runner is not None and hasattr(runner, "list_available_models"):
            models = runner.list_available_models()
        else:
            models = [dict(m) for m in getattr(agent_framework, "DEFAULT_ANTIGRAVITY_MODELS", [])]
        global active_model_warning
        active_model_warning = check_model_validity(ORCHESTRATOR_MODEL)
        return {"status": "success", "models": models, "current_model": ORCHESTRATOR_MODEL, "warning": active_model_warning}
    except Exception as e:
        framework.log(f"[Error] Failed to compile models: {e}")
        return {"status": "error", "message": str(e)}

@app.post("/api/reset_chat")
def reset_chat():
    global global_chat_session, _session_hydrated
    with _chat_execution_lock:
        _retire_session_conversation(global_chat_session, "chat reset")
        global_chat_session = create_new_session()
        _session_hydrated = False
        framework.clear_subagent_cache()
    framework.log("[System] Chat session reset.")
    return {"status": "success"}

@app.post("/api/set_cache_policy")
def set_cache_policy(data: Optional[dict] = None):
    framework.log("[System] Context caching control invoked; context caching is deprecated and inactive in the local Antigravity runtime.")
    return {
        "status": "deprecated",
        "caching_supported": False,
        "caching_active": False,
        "disable_cache": True,
        "message": "Context caching is deprecated and inactive in the local Antigravity runtime.",
    }

@app.post("/api/set_model")
def set_model(data: dict):
    global ORCHESTRATOR_MODEL, global_chat_session, _session_hydrated, active_model_warning
    with _chat_execution_lock:
        prev_model = ORCHESTRATOR_MODEL
        prev_free = getattr(framework, "free_tier_only", True)
        prev_linked = getattr(framework, "gemini_subscription_linked", False)
        prev_session = global_chat_session
        prev_hydrated = _session_hydrated
        prev_warning = active_model_warning

        def _restore_in_memory_state():
            global ORCHESTRATOR_MODEL, global_chat_session, _session_hydrated, active_model_warning
            ORCHESTRATOR_MODEL = prev_model
            global_chat_session = prev_session
            _session_hydrated = prev_hydrated
            active_model_warning = prev_warning
            try:
                framework.free_tier_only = prev_free
            except Exception:
                pass
            try:
                framework.gemini_subscription_linked = prev_linked
            except Exception:
                pass

        # Fallback to current model if none provided
        new_model = data.get("model", prev_model)
        include_paid = data.get("include_paid", True)
        gemini_linked = data.get("gemini_subscription_linked", False)
        new_free = not include_paid
        needs_recalibration = (new_model != prev_model) or (prev_free != new_free)

        try:
            framework.gemini_subscription_linked = gemini_linked
            framework.free_tier_only = new_free
            if prev_free != new_free:
                framework.log(f"[System] Paid Tiers Policy toggled. Free Tier Only: {framework.free_tier_only}")

            if needs_recalibration:
                framework.log(f"[System] Switching Reasoning Tier to {new_model}...")
                ORCHESTRATOR_MODEL = new_model
                new_session = create_new_session()
                _retire_session_conversation(prev_session, f"model switched to {new_model}")
                global_chat_session = new_session
                _session_hydrated = False
                framework.log(f"[System] Council re-calibrated on {new_model}.")

            active_model_warning = check_model_validity(ORCHESTRATOR_MODEL)
        except Exception:
            _restore_in_memory_state()
            raise

        # Update config.json atomically only after in-memory policy/session transition succeeds
        try:
            config_path = "context/config.json"
            if os.path.exists(config_path):
                def update_subscription_policy(config_data):
                    if not isinstance(config_data, dict):
                        raise ValueError("Configuration must be a JSON object")

                    updated = dict(config_data)
                    updated["GEMINI_SUBSCRIPTION_LINKED"] = gemini_linked
                    return updated

                with FileLock(config_path + ".lock"):
                    # Recheck after obtaining the lock.
                    if os.path.exists(config_path):
                        atomic_update_json(
                            config_path,
                            update_subscription_policy,
                        )
        except Exception as ce:
            _restore_in_memory_state()
            try:
                framework.log(f"[System Error] Failed to write subscription policy to config.json: {ce}")
            except Exception:
                pass
            raise

        return {"status": "success", "current_model": ORCHESTRATOR_MODEL, "warning": active_model_warning}

@app.post("/api/chat")
def chat_endpoint(req: ChatRequest):
    """Primary chat route. Auto-injects live GLOBAL_STATE as DATA_PACKET before each user message."""
    global global_chat_session, cancel_event, _session_hydrated, ORCHESTRATOR_MODEL
    global _active_turn_id, _active_turn_event

    raw_tid = getattr(req, "turn_id", None)
    turn_id = (raw_tid.strip() if isinstance(raw_tid, str) and raw_tid.strip() else None) or f"turn-{uuid.uuid4().hex}"

    with _registered_turn(turn_id) as turn_event, _chat_execution_lock:
        activated = False
        orig_framework_cancel_check = getattr(framework, "cancel_check", check_cancelled)
        try:
            # 1. Map names to actual tool functions for manual execution
            tool_map = {f.__name__: f for f in terminal_tools}

            # Current New York time (DST-aware: EST UTC-5 / EDT UTC-4)
            current_iso = agent_framework.format_ny_timestamp(agent_framework.ny_now())

            # --- AUTO DATA INJECTION ---
            # Build a structured DATA_PACKET from live GLOBAL_STATE for automatic context hydration.
            # This replaces all manual clipboard copy/paste operations.
            framework.log("[System] Auto-injecting live DATA_PACKET into context...")
            try:
                from fetch_stocks import get_global_state_snapshot
                live_state = get_global_state_snapshot()
            except (ImportError, AttributeError):
                try:
                    from fetch_stocks import GLOBAL_STATE as live_state
                except ImportError:
                    live_state = {}

            # 1. Authoritative financial state boundary enforcement
            financial_valid = live_state.get("financial_state_valid")
            local_storage = live_state.get("local_storage_state")

            if (
                financial_valid is False
                or (local_storage is None and "local_storage_state" in live_state)
                or ("local_storage_state" in live_state and not isinstance(local_storage, (dict, collections.abc.Mapping)))
            ):
                err_msg = live_state.get("persistence_error") or live_state.get("status") or "Authoritative financial state unavailable"
                framework.log(f"[Security Alert] Chat dispatch halted: financial state degraded ({err_msg}).")
                return {
                    "status": "error",
                    "code": "financial_state_degraded",
                    "message": "Authoritative financial state is currently unavailable or corrupted. Chat dispatch halted to prevent unauthorized or hallucinated mutations.",
                    "turn_id": turn_id,
                }

            if "local_storage_state" not in live_state:
                # First run / startup check before daemon cycles:
                # Validate authoritative financial basket (shares, WAC, cash, rate) and SSoT structure fail-closed
                try:
                    service = get_persistence_service()
                    service.get_portfolio_basket()
                    ssot_direct = service.get_ssot_data()
                    if not isinstance(ssot_direct, (dict, collections.abc.Mapping)):
                        raise PersistenceValidationError("SSoT root must be a dictionary")
                    ssot = ssot_direct
                except Exception as pe:
                    framework.log(f"[Security Alert] Chat dispatch halted: persistence check failed on startup ({pe}).")
                    return {
                        "status": "error",
                        "code": "financial_state_degraded",
                        "message": "Authoritative financial state is currently unavailable or corrupted. Chat dispatch halted to prevent unauthorized or hallucinated mutations.",
                        "turn_id": turn_id,
                    }
            else:
                ssot = local_storage

            # 2. Authoritative SSoT Structure Validation & Extraction
            try:
                if not isinstance(ssot, (dict, collections.abc.Mapping)):
                    raise PersistenceValidationError(f"Authoritative SSoT root must be a dict, got {type(ssot).__name__}")

                # Validate mutable_state if present
                if "mutable_state" in ssot:
                    ms = ssot["mutable_state"]
                    if not isinstance(ms, (dict, collections.abc.Mapping)):
                        raise PersistenceValidationError(
                            f"Authoritative SSoT mutable_state must be a dict, got {type(ms).__name__}"
                        )
                else:
                    ms = ssot

                # Validate portfolio structure
                raw_portfolio = ms.get("portfolio_snapshot")
                if raw_portfolio is None and "portfolio_snapshot" in ssot:
                    raw_portfolio = ssot.get("portfolio_snapshot")

                if raw_portfolio is None:
                    portfolio = []
                elif not isinstance(raw_portfolio, (list, collections.abc.Sequence)) or isinstance(raw_portfolio, (str, bytes)):
                    raise PersistenceValidationError(
                        f"Authoritative portfolio_snapshot must be a list, got {type(raw_portfolio).__name__}"
                    )
                else:
                    for idx, p in enumerate(raw_portfolio):
                        if not isinstance(p, (dict, collections.abc.Mapping)):
                            raise PersistenceValidationError(
                                f"Authoritative portfolio entry {idx} must be a dict, got {type(p).__name__}"
                            )
                    portfolio = raw_portfolio

                # Validate state_context
                raw_state_ctx = ms.get("state_context")
                if raw_state_ctx is None and "state_context" in ssot:
                    raw_state_ctx = ssot.get("state_context")
                if raw_state_ctx is not None and not isinstance(raw_state_ctx, (dict, collections.abc.Mapping)):
                    raise PersistenceValidationError(
                        f"Authoritative state_context must be a dict, got {type(raw_state_ctx).__name__}"
                    )
                state_ctx = raw_state_ctx if isinstance(raw_state_ctx, (dict, collections.abc.Mapping)) else {}

                # Validate watched_tickers & scout_categories if present
                raw_watched = ms.get("watched_tickers")
                if raw_watched is None and "watched_tickers" in ssot:
                    raw_watched = ssot.get("watched_tickers")
                if raw_watched is not None and (not isinstance(raw_watched, (list, collections.abc.Sequence)) or isinstance(raw_watched, (str, bytes))):
                    raise PersistenceValidationError(
                        f"Authoritative watched_tickers must be a list, got {type(raw_watched).__name__}"
                    )
                watched = list(raw_watched) if raw_watched is not None else []

                raw_scouts = ms.get("scout_categories")
                if raw_scouts is None and "scout_categories" in ssot:
                    raw_scouts = ssot.get("scout_categories")
                if raw_scouts is not None and (not isinstance(raw_scouts, (list, collections.abc.Sequence)) or isinstance(raw_scouts, (str, bytes))):
                    raise PersistenceValidationError(
                        f"Authoritative scout_categories must be a list, got {type(raw_scouts).__name__}"
                    )
                scouts = list(raw_scouts) if raw_scouts is not None else []
            except Exception as ssot_err:
                framework.log(f"[Security Alert] Authoritative SSoT structure validation failed: {ssot_err}")
                return {
                    "status": "error",
                    "code": "financial_state_degraded",
                    "message": "Authoritative financial state is currently unavailable or corrupted. Chat dispatch halted to prevent unauthorized or hallucinated mutations.",
                    "turn_id": turn_id,
                }

            # 3. Optional Enrichment & Non-Authoritative Telemetry Assembly
            try:
                # Slim tickers — optional market feed telemetry
                slim_tickers = assemble_slim_tickers(live_state.get("tickers"))

                # Load trade lessons via persistence service (optional enrichment)
                trade_lessons = live_state.get("trade_lessons", [])
                is_lesson_seq = isinstance(trade_lessons, collections.abc.Sequence) and not isinstance(trade_lessons, (str, bytes))
                if not trade_lessons or not is_lesson_seq:
                    try:
                        trade_lessons = get_persistence_service().get_trade_lessons()
                    except Exception as tle:
                        framework.log(f"[System Warning] Optional trade lessons retrieval failed: {tle}")
                        trade_lessons = []
                    is_lesson_seq = isinstance(trade_lessons, collections.abc.Sequence) and not isinstance(trade_lessons, (str, bytes))
                trade_lessons_list = list(trade_lessons) if is_lesson_seq else []

                # Load decision log via persistence service (optional enrichment)
                decision_log = []
                try:
                    decision_log = get_persistence_service().get_decision_log()
                except Exception as dle:
                    framework.log(f"[System Warning] Optional decision log retrieval failed: {dle}")
                    decision_log = []
                if not isinstance(decision_log, list):
                    decision_log = []

                raw_meta = live_state.get("_meta", {})
                fx_snapshot = fx_rates.fx_public(fx_rates.get_eurusd())
                rates_credit_stress = bond_stress.safe_council_summary(log=framework.log)
                held_for_rot, watched_for_rot = _current_held_and_watched_tickers(ssot_override=ssot)
                sector_rotation_summary = sector_rotation.safe_council_summary(
                    held_tickers=held_for_rot,
                    watchlist_tickers=watched_for_rot,
                    log=framework.log,
                )
                precomputed_analytics = None
                try:
                    precomputed_analytics = ANALYTICS_ENGINE.evaluate(
                        live_state,
                        ssot=ssot,
                        fx_info=fx_snapshot,
                        ny_dt=agent_framework.ny_now(),
                    )
                    precomputed_analytics = _with_portfolio_risk(precomputed_analytics)
                    precomputed_analytics = _with_event_reactions(precomputed_analytics, next_event_only=True)
                except Exception as ae:
                    framework.log(f"[System Warning] Optional precomputed analytics failed: {redact_secrets(str(ae))}")

                slim_ssot = strip_ssot_history(ssot)
                compact_decision_log = []
                for entry in decision_log[-5:]:
                    if isinstance(entry, collections.abc.Mapping):
                        compact_decision_log.append({
                            "id": entry.get("id"),
                            "ticker": entry.get("ticker"),
                            "action_proposed": entry.get("action_proposed"),
                            "decision_outcome": entry.get("decision_outcome"),
                            "timestamp_utc": entry.get("timestamp_utc") or entry.get("timestamp"),
                            "trigger_context": entry.get("trigger_context"),
                        })

                compact_tickers, compact_analytics, compact_lessons = _compact_data_packet_for_llm(
                    slim_tickers,
                    precomputed_analytics,
                    trade_lessons_list,
                )

                data_packet = {
                    "_meta": raw_meta if isinstance(raw_meta, (dict, collections.abc.Mapping)) else {},
                    "timestamp": live_state.get("timestamp", current_iso),
                    "market_status": live_state.get("status", "UNKNOWN"),
                    # Live EUR/USD (USD per EUR); available=false means no fresh quote
                    "fx": fx_snapshot,
                    # Advisory 10Y yield vs High Yield spread signal (FRED); UNAVAILABLE = unknown, not calm
                    "rates_credit_stress": rates_credit_stress,
                    # Advisory sector rotation strength & early warnings (SPY + 15 ETFs); UNAVAILABLE = unknown
                    "sector_rotation": sector_rotation_summary,
                    "tickers": compact_tickers,
                    "ssot": slim_ssot,
                    "precomputed_analytics": compact_analytics,
                    "trade_lessons": compact_lessons,
                    "decision_log": compact_decision_log,
                }
                if should_attach_charts(req):
                    try:
                        from fetch_stocks import build_compact_intraday_1m_summary
                        summary_syms = []
                        for p_item in portfolio:
                            t_sym = p_item.get("ticker") if isinstance(p_item, collections.abc.Mapping) else None
                            if t_sym and str(t_sym).strip().upper() not in summary_syms:
                                summary_syms.append(str(t_sym).strip().upper())
                        for w_sym in watched:
                            if w_sym and str(w_sym).strip().upper() not in summary_syms:
                                summary_syms.append(str(w_sym).strip().upper())
                        if not summary_syms:
                            summary_syms = ["SPY"]
                        intraday_summary = build_compact_intraday_1m_summary(summary_syms, max_symbols=6)
                        if intraday_summary:
                            data_packet["intraday_1m_structure"] = intraday_summary
                            framework.log(f"[Intraday] Attached compact 1m structure summary for {', '.join(intraday_summary.keys())}.")
                    except Exception as intraday_err:
                        framework.log(f"[Intraday] Optional 1m summary skipped: {intraday_err}")
                data_packet_json = json.dumps(_normalize_for_json(data_packet), separators=(",", ":"), default=str)
                try:  # S0 measurement: per-section DATA_PACKET bytes, largest first
                    sizes = agent_framework.describe_data_packet(json.loads(data_packet_json))
                    ranked = sorted(((k, v) for k, v in sizes.items() if k != "total"), key=lambda kv: -kv[1])
                    agent_framework.llm_logger.info(
                        "[DataPacket] total=%d %s", sizes.get("total", 0), " ".join(f"{k}={v}" for k, v in ranked[:14])
                    )
                except Exception:
                    pass
                auto_data_block = load_data_packet_injection_prompt(data_packet_json)
                snapshot_fp = agent_framework.build_snapshot_fingerprint(
                    slim_tickers, slim_ssot, live_state.get("status", "UNKNOWN")
                )
                prehydration_json = agent_framework.build_subagent_prehydration_json(
                    slim_tickers,
                    slim_ssot,
                    live_state.get("status", "UNKNOWN"),
                    fx_snapshot=fx_snapshot,
                    rates_credit_stress=rates_credit_stress,
                    sector_rotation=sector_rotation_summary,
                )
                framework.log(f"[System] DATA_PACKET injected: {len(slim_tickers)} tickers, {len(portfolio)} positions.")
            except Exception as enrichment_err:
                snapshot_fp = ""
                prehydration_json = ""
                auto_data_block = f"\n[SYSTEM NOTE: Live market telemetry partially unavailable — {enrichment_err}]\n"
                framework.log(f"[System] Non-authoritative DATA_PACKET enrichment failed: {enrichment_err}")
            # --- END AUTO DATA INJECTION ---

            # Abort cleanly if this turn was pre-cancelled or cancelled while queued behind an earlier turn
            if turn_event.is_set():
                framework.log(f"[System] Turn {turn_id} cancelled before execution started.")
                return {
                    "status": "success",
                    "response": "[OFFLINE] Session terminated by user interrupt.",
                    "cancelled": True,
                    "turn_id": turn_id,
                }

            # Deferred runtime reset and session initialisation: Only execute after authoritative financial validation succeeds
            with _turn_registry_lock:
                cancel_event.clear()
                _active_turn_id = turn_id
                _active_turn_event = turn_event
                activated = True
            agent_framework.drain_data_packet_shed_events()  # start this turn with a clean record
            agent_framework.drain_agy_tool_events()

            # Tag proposals staged by agent update_ssot tool calls during this turn
            PROPOSAL_STORE.current_turn_id = turn_id
            IMPROVEMENT_STORE.current_turn_id = turn_id
            framework.reset_turn_usage()

            def turn_cancel_check() -> bool:
                with _turn_registry_lock:
                    return bool(
                        turn_event.is_set()
                        or (_active_turn_id == turn_id and cancel_event.is_set())
                    )

            framework.cancel_check = turn_cancel_check

            if global_chat_session is None:
                global_chat_session = create_new_session()
            session = global_chat_session

            # HYDRATION: If server restarted but browser has history, re-prime the LLM
            prompt_prefix = auto_data_block  # Always prepend live data
            if req.history and not _session_hydrated:
                framework.log("[System] Server restart detected. Hydrating memory from browser session...")
                history_context = load_history_recovery_header_prompt()
                for msg in req.history: 
                    role = "USER" if msg["role"] == "user" else "COUNCIL"
                    content = msg.get("text", "").replace("\n", " ")[:500]
                    history_context += f"- {role}: {content}\n"
                prompt_prefix = auto_data_block + history_context + load_history_recovery_footer_prompt()
                _session_hydrated = True

            is_quick_mode = bool(getattr(req, "quick_mode", False))
            quick_mode_directive = ""
            if is_quick_mode:
                framework.log("[System] Quick Check mode active: deterministic engines + direct Orchestrator synthesis.")
                quick_mode_directive = (
                    "[EXECUTION_MODE: QUICK_CHECK — Answer directly in a single pass using the attached "
                    "LIVE_DATA_PACKET and precomputed_analytics (or refresh_analytics if needed). "
                    "Do NOT call ask_council or multi-agent debate tools.]\n"
                )

            active_model_str = f"[ACTIVE_MODEL]: {ORCHESTRATOR_MODEL}\n"
            current_message = f"{active_model_str}{quick_mode_directive}{prompt_prefix}[SYSTEM_TIME (NEW YORK / ET): {current_iso}] [USER_QUERY]: {req.message}"
            
            chart_parts, chart_symbols = get_chart_parts() if should_attach_charts(req) else ([], [])
            if chart_parts:
                framework.log(f"[Vision] Attaching {len(chart_parts)} fresh 1m chart screenshot(s) [{', '.join(chart_symbols)}] to Gemini multimodal prompt...")

            from tool_dispatcher import GLOBAL_TOOL_DISPATCHER
            payload_to_send = [*chart_parts, current_message] if chart_parts else current_message

            fallback_occurred = False
            council_ctx_token = agent_framework.set_active_council_context({
                "snapshot_fingerprint": snapshot_fp,
                "market_snapshot_json": prehydration_json,
                "council_mode": "quick" if is_quick_mode else "full",
            })
            try:
                dispatch_kwargs = {
                    "session": session,
                    "initial_message": payload_to_send,
                    "part_factory": agent_framework.types.Part,
                    "agent_role": "Terminal Orchestrator",
                    "cancel_check": turn_cancel_check,
                    "log_callback": framework.log,
                }
                if is_quick_mode:
                    dispatch_kwargs["allowed_tool_names"] = QUICK_MODE_ALLOWED_TOOLS
                    dispatch_kwargs["max_turns_override"] = 2
                dispatch_res = GLOBAL_TOOL_DISPATCHER.execute_multi_turn_session(**dispatch_kwargs)
            finally:
                agent_framework.reset_active_council_context(council_ctx_token)

            if dispatch_res.get("status") == "cancelled":
                return {
                    "status": "success",
                    "response": dispatch_res["response"],
                    "cancelled": True,
                    "turn_id": turn_id,
                }

            # Lockdown layer 3 check runs before anything from the turn is staged, logged or armed.
            tool_events = agent_framework.drain_agy_tool_events()
            if any(ev.get("completed") for ev in tool_events):
                return _discard_agy_violation_turn(turn_id, tool_events)

            full_response = agent_framework._strip_function_call_blocks(dispatch_res["response"])
            if not full_response:
                framework.log("[Orchestrator] WARNING: No text captured across all turns.")
                return {
                    "status": "success",
                    "response": "_[The model performed its internal reasoning and tools but did not emit a final text summary. Please try again or check system logs.]_",
                    "turn_id": turn_id,
                }
            
            # Intercept EXECUTION_PAYLOAD (purging it from user display). Model payloads are staged as
            # owner-approved proposals; nothing touches positions or cash until the owner applies it.
            full_response_original = full_response
            cleaned_response = full_response
            payload_result: Optional[Dict[str, Any]] = None
            raw_payload_json: Optional[str] = None

            # 1. Scan all fenced code blocks (```json ... ``` or ``` ... ```), tolerating a truncated closing fence
            fenced_matches = []
            search_pos = 0
            while search_pos < len(full_response):
                f_idx = full_response.find("```", search_pos)
                if f_idx == -1:
                    break
                close_idx = full_response.find("```", f_idx + 3)
                is_truncated = (close_idx == -1)
                block_end = len(full_response) if is_truncated else close_idx + 3
                block_content = full_response[f_idx:block_end]
                fenced_matches.append((f_idx, block_end, is_truncated, block_content))
                search_pos = block_end

            for f_idx, block_end, is_truncated, block_content in reversed(fenced_matches):
                if _looks_like_execution_payload(block_content):
                    inner_json = block_content
                    if inner_json.lower().startswith("```json"):
                        inner_json = inner_json[7:]
                    elif inner_json.startswith("```"):
                        inner_json = inner_json[3:]
                    if not is_truncated:
                        inner_json = inner_json[:-3]
                    inner_json = inner_json.strip()
                    raw_payload_json = inner_json

                    payload_result = _process_execution_payload(inner_json, turn_id)
                    # The payload is machine data for the proposal store: strip it from the reply entirely.
                    cleaned_response = full_response[:f_idx] + "\n\n" + full_response[block_end:]
                    break

            # 2. Fallback: balanced JSON object extraction (preferring the last valid EXECUTION_PAYLOAD object)
            if payload_result is None:
                decoder = json.JSONDecoder()
                candidates = []
                brace_pos = full_response.find("{")
                while brace_pos != -1:
                    try:
                        parsed_obj, end_pos = decoder.raw_decode(full_response, brace_pos)
                        if isinstance(parsed_obj, dict):
                            cand_str = full_response[brace_pos:end_pos]
                            if _looks_like_execution_payload(cand_str):
                                candidates.append((brace_pos, end_pos, cand_str))
                        brace_pos = full_response.find("{", end_pos)
                        continue
                    except Exception:
                        pass
                    brace_pos = full_response.find("{", brace_pos + 1)

                if candidates:
                    start_idx, end_idx, candidate = candidates[-1]
                    prefix = full_response[:start_idx].strip()
                    clean_start_idx = start_idx
                    if prefix.lower().endswith("```json"):
                        clean_start_idx = full_response[:start_idx].lower().rfind("```json")
                    elif prefix.endswith("```"):
                        clean_start_idx = full_response[:start_idx].rfind("```")

                    suffix = full_response[end_idx:].strip()
                    clean_end_idx = end_idx
                    if suffix.startswith("```"):
                        rel_idx = full_response[end_idx:].find("```")
                        if rel_idx != -1:
                            clean_end_idx = end_idx + rel_idx + 3

                    raw_payload_json = candidate
                    payload_result = _process_execution_payload(candidate, turn_id)
                    cleaned_response = full_response[:clean_start_idx] + "\n\n" + full_response[clean_end_idx:]

            if payload_result is not None:
                import re
                # Clean up the leading title/header text if present
                cleaned_response = re.sub(
                    r"^\s*(?:#+\s*|\*+\s*|⚖️\s*)*⚖️?\s*Execution\s*Payload\s*(?:\*+\s*)*$",
                    "",
                    cleaned_response,
                    flags=re.IGNORECASE | re.MULTILINE
                )
                # Remove redundant blank lines and double horizontal rules left after parsing
                cleaned_response = re.sub(r"\n{3,}", "\n\n", cleaned_response)
                cleaned_response = cleaned_response.strip()
                if cleaned_response.endswith("---"):
                    cleaned_response = cleaned_response[:-3].strip()

                fallback_text, badge = _payload_outcome_text(payload_result)
                if not cleaned_response:
                    cleaned_response = fallback_text
                cleaned_response += f"\n\n---\n\n{badge}"
                full_response = cleaned_response
            else:
                # Fallback to decision logging if no payload was parsed
                try:
                    tools.intercept_and_log_decision(full_response)
                except Exception as ie:
                    framework.log(f"[System Warning] Decision interception inside chat_endpoint failed: {redact_secrets(str(ie))}")

            known_tickers = _known_tickers()

            # Record each per-ticker recommendation as its own scorable decision_log row
            # (the payload path stores one SESSION-level blob the backtester cannot evaluate).
            reco_capture_stats: Dict[str, Any] = {}
            _log_chat_recommendations(
                full_response_original,
                turn_id,
                known_tickers,
                raw_payload_json=raw_payload_json,
                precomputed_analytics=precomputed_analytics,
                live_state=live_state,
                snapshot_fingerprint=snapshot_fp,
                capture_stats=reco_capture_stats,
            )

            # Reconcile active mandate alerts & auto-arm key-level triggers (never from halted/vetoed turns)
            if payload_result is None or payload_result.get("state") != "skipped":
                try:
                    hold_tickers = extract_hold_tickers_from_chat(
                        full_response_original,
                        raw_payload_json=raw_payload_json,
                        known_tickers=known_tickers or None,
                    )
                    if hold_tickers:
                        active_mandates_by_ticker: Dict[str, List[str]] = {}
                        try:
                            live_analytics = (
                                precomputed_analytics
                                if isinstance(precomputed_analytics, dict)
                                else ANALYTICS_ENGINE.evaluate(*_load_live_analytics_context())
                            )
                            for pos in live_analytics.get("positions", []) or []:
                                sym = str(pos.get("ticker") or "").strip().upper()
                                if sym:
                                    active_mandates_by_ticker[sym] = [
                                        str(m.get("rule_id") or "").strip()
                                        for m in (pos.get("triggered_mandates") or [])
                                        if isinstance(m, dict) and m.get("rule_id")
                                    ]
                        except Exception:
                            active_mandates_by_ticker = {}
                        hold_res = ALERT_MONITOR.reconcile_council_hold(
                            hold_tickers,
                            active_mandates_by_ticker=active_mandates_by_ticker,
                        )
                        if hold_res.get("acknowledged") or hold_res.get("suppressed"):
                            framework.log(
                                f"[AlertMonitor] Reconciled Council HOLD for {', '.join(hold_tickers)} "
                                f"(ack={hold_res.get('acknowledged', 0)}, suppressed={len(hold_res.get('suppressed', []))})."
                            )
                except Exception as hold_err:
                    framework.log(f"[System Warning] Council HOLD alert reconciliation skipped: {redact_secrets(str(hold_err))}")

                try:
                    spot_prices = _live_spot_prices()
                    held_tickers: Optional[set] = None
                    try:
                        basket_rows = (get_persistence_service().get_portfolio_basket() or {}).get("portfolio", []) or []
                        held_set = set()
                        for pos in basket_rows:
                            if not isinstance(pos, dict):
                                continue
                            psym = str(pos.get("ticker") or "").strip().upper()
                            try:
                                psh = float(pos.get("shares") or 0)
                            except (TypeError, ValueError):
                                psh = 0.0
                            if psym and psh > 0:
                                held_set.add(psym)
                        held_tickers = held_set
                    except Exception:
                        held_tickers = None
                    extracted_triggers = extract_triggers_from_chat(
                        full_response_original,
                        raw_payload_json=raw_payload_json,
                        known_tickers=known_tickers or None,
                        spot_prices=spot_prices or None,
                        held_tickers=held_tickers,
                    )
                    if extracted_triggers:
                        arm_res = ALERT_MONITOR.upsert_rules(
                            extracted_triggers,
                            source="council",
                            replace_source=False,
                        )
                        armed_list = arm_res.get("armed", [])
                        if armed_list:
                            summary_labels = ", ".join(r.get("label", r.get("ticker", "")) for r in armed_list[:4])
                            framework.log(f"[AlertMonitor] Auto-armed {len(armed_list)} trigger(s) from Council reply.")
                            full_response += f"\n\n*🔔 Auto-armed {len(armed_list)} key-level trigger(s): {summary_labels}*"
                except Exception as trig_err:
                    framework.log(f"[System Warning] Alert trigger extraction skipped: {redact_secrets(str(trig_err))}")
                
            import re
            full_response = re.sub(
                r"TEMPORAL_CHECK:\s*[^\n\)]*\)\s*", 
                "", 
                full_response, 
                flags=re.IGNORECASE
            )

            global active_model_warning
            active_model_warning = check_model_validity(ORCHESTRATOR_MODEL)
            turn_warning = _data_packet_shed_warning(agent_framework.drain_data_packet_shed_events(), active_model_warning)
            # Background runs during answer processing (none expected) are re-checked before the answer is returned.
            late_events = agent_framework.drain_agy_tool_events()
            if any(ev.get("completed") for ev in late_events):
                return _discard_agy_violation_turn(turn_id, late_events)
            turn_warning = _agy_tool_attempt_warning(tool_events + late_events, turn_warning)

            # Log diagnostics to console/queue
            usage_lock = getattr(framework, "_usage_lock", None)
            if usage_lock is not None:
                with usage_lock:
                    usage_snapshot = dict(framework.turn_usage)
            else:
                usage_snapshot = dict(framework.turn_usage)
            turn_cost = usage_snapshot.get('estimated_cost', 0.0)
            session_cost = framework.session_cost
            framework.log(f"[Diagnostics] Turn Cost: ${turn_cost:.4f} | Total Session Cost: ${session_cost:.4f}")

            pending_proposals = PROPOSAL_STORE.list(status="pending", turn_id=turn_id)
            pending_improvements = IMPROVEMENT_STORE.list(status="pending", turn_id=turn_id)
            recommendation_meta = _build_chat_recommendation_meta(
                response_text=full_response_original,
                raw_payload_json=raw_payload_json,
                capture_stats=reco_capture_stats,
                live_state=live_state,
                precomputed_analytics=precomputed_analytics,
                payload_result=payload_result,
                pending_proposals=pending_proposals,
                pending_improvements=pending_improvements,
            )

            return {
                "status": "success", 
                "response": full_response.strip(),
                "usage": usage_snapshot,
                "model": ORCHESTRATOR_MODEL,
                "active_model": ORCHESTRATOR_MODEL,
                "fallback_occurred": fallback_occurred,
                "warning": turn_warning,
                "turn_id": turn_id,
                "proposals": pending_proposals,
                "improvement_proposals": pending_improvements,
                "recommendation_meta": recommendation_meta,
            }
        except Exception as e:
            import traceback
            traceback.print_exc()
            error_msg = str(e)
            failed_events = agent_framework.drain_agy_tool_events()
            if isinstance(e, agent_framework.AgyToolViolation) or any(ev.get("completed") for ev in failed_events):
                return _discard_agy_violation_turn(turn_id, failed_events or [{"completed": True, "tools": []}])
            with _turn_registry_lock:
                turn_cancelled = bool(
                    turn_event.is_set()
                    or (_active_turn_id == turn_id and cancel_event.is_set())
                )
            if turn_cancelled or "cancelled" in error_msg.lower():
                return {
                    "status": "success",
                    "response": "[OFFLINE] Session terminated by user interrupt.",
                    "cancelled": True,
                    "turn_id": turn_id,
                }

            framework.log(f"[Error] Chat endpoint exception: {error_msg}")
            if "429" in error_msg or "quota" in error_msg.lower() or "resource_exhausted" in error_msg.lower():
                return {
                    "status": "error",
                    "code": "quota_exhausted",
                    "message": "Free tier quota exhausted. Upgrade to Paid Tier to continue.",
                    "turn_id": turn_id,
                }
            return {"status": "error", "message": error_msg, "turn_id": turn_id}
        finally:
            if activated:
                framework.cancel_check = orig_framework_cancel_check
                if PROPOSAL_STORE.current_turn_id == turn_id:
                    PROPOSAL_STORE.current_turn_id = None
                if IMPROVEMENT_STORE.current_turn_id == turn_id:
                    IMPROVEMENT_STORE.current_turn_id = None
            with _turn_registry_lock:
                if _active_turn_id == turn_id:
                    _active_turn_id = None
                    _active_turn_event = None
                _turn_events.pop(turn_id, None)
                _precancelled_turn_ids.pop(turn_id, None)
                if turn_id not in _completed_turn_ids:
                    _completed_turn_ids.append(turn_id)


def _refresh_live_portfolio_state() -> None:
    """Hot-reloads tracked tickers and the in-memory SSoT snapshot after an approved write."""
    try:
        import fetch_stocks
        service = get_persistence_service()
        fetch_stocks.TICKERS = fetch_stocks._load_ssot_tickers()
        fetch_stocks.MACRO_TICKERS = fetch_stocks._load_macro_tickers()
        fetch_stocks.ALL_TICKERS = list(dict.fromkeys(fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS))
        _trigger_force_refresh(fetch_stocks)
        if hasattr(fetch_stocks, "update_global_state_snapshot"):
            ssot_now = service.get_ssot_data()
            fetch_stocks.update_global_state_snapshot(lambda s: {**s, "local_storage_state": ssot_now})
    except Exception as se:
        framework.log(f"[Warning] Failed to refresh live portfolio state: {redact_secrets(str(se))}")


@app.get("/api/proposals")
def list_proposals():
    """Pending model-proposed portfolio changes awaiting owner approval."""
    return {"status": "success", "proposals": PROPOSAL_STORE.list(status="pending")}


@app.post("/api/proposals/{proposal_id}/apply")
def apply_proposal(proposal_id: str):
    """Owner approval: writes a proposal's position and cash changes after a staleness check."""
    if is_agent_caller():
        return JSONResponse(
            {"status": "error", "detail": "Agent callers cannot apply portfolio proposals; Owner approval is required."},
            status_code=403,
        )
    try:
        from tool_registry import execution_role_context
    except ImportError:
        from python.tool_registry import execution_role_context
    try:
        with execution_role_context("Owner"):
            applied = PROPOSAL_STORE.apply(proposal_id, approver_role="Owner")
    except ProposalNotFoundError:
        return JSONResponse({"status": "error", "detail": "Proposal not found (it may have expired after a server restart)."}, status_code=404)
    except (ProposalStateError, ProposalConflictError) as ce:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ce))}, status_code=409)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        framework.log(f"[Error] Applying proposal {proposal_id} failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to apply portfolio proposal"}, status_code=503)
    framework.log(f"[System] Owner applied portfolio proposal {proposal_id}: {applied['summary']}")
    _refresh_live_portfolio_state()
    try:
        ALERT_SENTINEL.sync_if_deterministic()
    except Exception:
        pass
    return {"status": "success", "proposal": applied}


@app.post("/api/proposals/{proposal_id}/discard")
def discard_proposal(proposal_id: str):
    try:
        discarded = PROPOSAL_STORE.discard(proposal_id)
    except ProposalNotFoundError:
        return JSONResponse({"status": "error", "detail": "Proposal not found (it may have expired after a server restart)."}, status_code=404)
    except ProposalStateError as se:
        return JSONResponse({"status": "error", "detail": str(se)}, status_code=409)
    framework.log(f"[System] Owner discarded portfolio proposal {proposal_id}.")
    return {"status": "success", "proposal": discarded}


class DecisionLogRequest(BaseModel):
    lesson: str
    ticker: str = ""
    outcome: str = ""

@app.post("/api/save_decision_log")
def save_decision_log(req: DecisionLogRequest):
    """Auto-write a new lesson entry to decision_log.json from the AI Council."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(
        operation_name="update_decision_log",
        target_resource="context/decision_log.json",
        payload=req.model_dump(),
    )
    try:
        entry = {
            "date": agent_framework.ny_now().strftime("%Y-%m-%d"),
            "ticker": req.ticker,
            "lesson": req.lesson,
            "outcome": req.outcome,
            "source": "AI_COUNCIL_AUTO"
        }
        service = get_persistence_service()
        service.append_decision_log(entry, prepend=True)
        framework.log(f"[System] Decision log saved: {req.ticker} — {req.lesson[:60]}...")
        return {"status": "success", "entry": entry}
    except PermissionError:
        raise
    except Exception as e:
        framework.log(f"[Error] Decision log save failed: {e}")
        return {"status": "error", "message": str(e)}

@app.post("/api/clear_decision_log")
def clear_decision_log():
    """Wipe decision_log.json — all entries removed."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(
        operation_name="update_decision_log",
        target_resource="context/decision_log.json",
        payload={"decision_log": []},
    )
    try:
        service = get_persistence_service()
        service.clear_decision_log()
        framework.log("[System] Decision log cleared.")
        return {"status": "success"}
    except PermissionError:
        raise
    except Exception as e:
        framework.log(f"[Error] Decision log clear failed: {e}")
        return {"status": "error", "message": str(e)}

# /api/tickers is served by fetch_stocks.get_tickers (live tickers + macro labels); this
# function only answers /api/get_settings (it used to also register a shadowed /api/tickers).
@app.get("/api/get_settings")
def get_settings():
    labels = {
        "^VIX": "VOLATILITY",
        "^VVIX": "^VVIX",
        "VIXY": "SHORT-TERM VIX",
        "IEF": "TREASURY BOND",
        "UUP": "US DOLLAR",
        "SPY": "S&P 500",
        "QQQ": "NASDAQ 100",
        "GDX": "GOLD MINERS"
    }
    if os.path.exists("context/user_config.json"):
        try:
            with open("context/user_config.json", "r") as f:
                data = json.load(f)
                if not data.get("macro"):
                    data["macro"] = [
                        "^VIX", "^VVIX", "VIXY", "IEF", "UUP", "SPY", "GDX"
                    ]
                data["macro_labels"] = labels
                return data
        except:
            pass
    return {
        "tickers": [], 
        "macro": ["^VIX", "^VVIX", "VIXY", "IEF", "UUP", "SPY", "GDX"],
        "macro_labels": labels
    }

class SettingsRequest(BaseModel):
    tickers: list
    macro: list

@app.post("/api/save_settings")
def save_settings(req: SettingsRequest):
    # Auto-uppercase and fix common index prefixes
    cleaned_macro = []
    for m in req.macro:
        m = m.strip().upper()
        if m in ['VIX', 'VVIX', 'SPX', 'NDX', 'RUT']:
            m = '^' + m
        if m:
            cleaned_macro.append(m)
            
    req.macro = cleaned_macro

    atomic_write_json("context/user_config.json", req.model_dump() if hasattr(req, "model_dump") else req.dict(), indent=2)
        
    try:
        import fetch_stocks
        fetch_stocks.MACRO_TICKERS = req.macro if req.macro else fetch_stocks.config.get("DEFAULT_MACRO_TICKERS", [])
        fetch_stocks.ALL_TICKERS = fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS
    except Exception as e:
        framework.log(f"[Error] Failed to hot-reload MACRO_TICKERS: {e}")
        
    framework.log("[System] User settings updated.")
    return {"status": "success"}

class MacroRequest(BaseModel):
    macro: list

@app.post("/api/macro")
def save_macro(req: MacroRequest):
    if is_agent_caller():
        return JSONResponse(
            {"status": "error", "detail": "Agent callers cannot modify macro ticker settings."},
            status_code=403,
        )
    # Auto-uppercase and fix common index prefixes
    cleaned_macro = []
    for m in req.macro:
        if not isinstance(m, str):
            continue
        m = m.strip().upper()
        if m in ['VIX', 'VVIX', 'SPX', 'NDX', 'RUT']:
            m = '^' + m
        if m:
            cleaned_macro.append(m)

    req.macro = list(dict.fromkeys(cleaned_macro))

    config_path = "context/user_config.json"
    from atomic_io import FileLock, atomic_update_json

    def _update_macro(current):
        updated = dict(current) if isinstance(current, dict) else {"tickers": [], "macro": []}
        updated["macro"] = req.macro
        return updated

    with FileLock(config_path + ".lock"):
        atomic_update_json(config_path, _update_macro, indent=2)

    try:
        import fetch_stocks
        fetch_stocks.MACRO_TICKERS = req.macro if req.macro else fetch_stocks.config.get("DEFAULT_MACRO_TICKERS", [])
        fetch_stocks.ALL_TICKERS = list(dict.fromkeys(fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS))
    except Exception as e:
        framework.log(f"[Error] Failed to hot-reload MACRO_TICKERS: {e}")

    framework.log(f"[System] Macro indices updated: {req.macro}")
    return {"status": "success", "macro": req.macro}

@app.get("/api/basket")
def get_basket():
    try:
        service = get_persistence_service()
        basket = service.get_portfolio_basket()
        return DecimalJSONResponse(basket)
    except Exception as e:
        framework.log(f"[Error] Portfolio Basket Retrieval Failed: {redact_secrets(str(e))}")
        return JSONResponse(
            {"status": "error", "detail": "Authoritative portfolio persistence unavailable"},
            status_code=503,
        )


@app.post("/api/basket")
async def save_basket(request: Request):
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(
        operation_name="update_ssot",
        target_resource="context/ssot.json",
    )
    try:
        raw_bytes = await request.body()

        def _work():
            try:
                raw_payload = json.loads(
                    raw_bytes.decode("utf-8"),
                    parse_float=Decimal,
                    parse_constant=_reject_non_finite_json_constant,
                )
            except PersistenceValidationError as pve:
                return JSONResponse({"status": "error", "detail": redact_secrets(str(pve))}, status_code=422)
            except Exception as parse_err:
                return JSONResponse(
                    {"status": "error", "detail": f"Invalid financial JSON payload: {redact_secrets(str(parse_err))}"},
                    status_code=422,
                )

            try:
                req = BasketSaveRequest.model_validate(raw_payload)
            except (ValidationError, PersistenceValidationError) as ve:
                return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)

            authorize_financial_mutation(
                operation_name="update_ssot",
                target_resource="context/ssot.json",
                payload=req.model_dump(),
            )

            # Validate portfolio symbols before saving (only active holdings with shares > 0)
            symbols = [item.ticker for item in req.portfolio if item.shares > Decimal("0")]
            invalid = check_invalid_tickers(symbols)
            if invalid:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid ticker symbol(s): {', '.join(invalid)}",
                )

            new_snapshot = [
                {"ticker": item.ticker, "shares": item.shares, "wac": item.wac}
                for item in req.portfolio if item.shares > Decimal("0")
            ]

            service = get_persistence_service()
            updated_basket = service.save_portfolio_basket(
                portfolio=new_snapshot,
                unallocated_cash_eur=req.unallocated_cash_eur,
                unallocated_cash_usd=req.unallocated_cash_usd,
            )
            framework.log(
                f"[System] SSoT Basket & Cash updated: {len(new_snapshot)} holding(s). "
                f"Cash: {req.unallocated_cash_eur} EUR | {updated_basket.get('unallocated_cash_usd')} USD"
            )

            _refresh_live_state_after_portfolio_change(
                service, {item["ticker"].upper() for item in new_snapshot}
            )

            return DecimalJSONResponse({
                "status": "success",
                "portfolio": updated_basket.get("portfolio", new_snapshot),
                "unallocated_cash_eur": updated_basket.get("unallocated_cash_eur", req.unallocated_cash_eur),
                "unallocated_cash_usd": updated_basket.get("unallocated_cash_usd", req.unallocated_cash_usd),
            })

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except HTTPException as he:
        raise he
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        framework.log(f"[Error] Basket Save Failed: {redact_secrets(str(e))}")
        return JSONResponse(
            {"status": "error", "detail": "Failed to persist portfolio basket"},
            status_code=503,
        )

def _refresh_live_state_after_portfolio_change(service: Any, held_set: set) -> None:
    """After holdings change: hot-reload daemon tickers, refresh GLOBAL_STATE, resync sentinel."""
    # Hot-reload TICKERS in fetch_stocks so the scanning daemon immediately registers changes
    try:
        import fetch_stocks
        fetch_stocks.TICKERS = fetch_stocks._load_ssot_tickers()
        fetch_stocks.MACRO_TICKERS = fetch_stocks._load_macro_tickers()
        fetch_stocks.ALL_TICKERS = list(dict.fromkeys(fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS))
        _trigger_force_refresh(fetch_stocks)

        # Immediately update in-memory GLOBAL_STATE so the next GET /api/data instantly reflects changes
        if hasattr(fetch_stocks, "update_global_state_snapshot"):
            def _update_basket_state(current):
                new_state = dict(current)
                new_state["local_storage_state"] = service.get_ssot_data()
                watched_set = set(service.get_watchlist())
                if "tickers" in new_state and isinstance(new_state["tickers"], list):
                    valid_active = set(held_set).union(watched_set)
                    new_state["tickers"] = [
                        t for t in new_state["tickers"]
                        if isinstance(t, dict) and (
                            t.get("_isScout")
                            or t.get("ticker", "").upper() in valid_active
                            or t.get("ticker", "").upper() in fetch_stocks.MACRO_TICKERS
                        )
                    ]
                return new_state
            fetch_stocks.update_global_state_snapshot(_update_basket_state)
        elif isinstance(getattr(fetch_stocks, "GLOBAL_STATE", None), dict):
            fetch_stocks.GLOBAL_STATE["local_storage_state"] = service.get_ssot_data()
    except Exception as se:
        framework.log(f"[Warning] Failed to hot-reload TICKERS: {redact_secrets(str(se))}")

    try:
        ALERT_SENTINEL.sync_if_deterministic()
    except Exception:
        pass


DEFAULT_DECISION_LOG_RETENTION_DAYS = 90
_DECISION_LOG_PRUNE_INTERVAL_SECONDS = 24 * 3600


def _decision_log_retention_days(env: Optional[Dict[str, str]] = None) -> int:
    """DECISION_LOG_RETENTION_DAYS (default 90). 0 disables; invalid values fall back to the default."""
    raw = ((env if env is not None else os.environ).get("DECISION_LOG_RETENTION_DAYS") or "").strip()
    if not raw:
        return DEFAULT_DECISION_LOG_RETENTION_DAYS
    try:
        days = int(raw)
    except ValueError:
        return DEFAULT_DECISION_LOG_RETENTION_DAYS
    return days if days >= 0 else DEFAULT_DECISION_LOG_RETENTION_DAYS


def _prune_decision_log_once(retention_days: int) -> int:
    deleted = get_persistence_service().prune_decision_log(older_than_days=retention_days)
    if deleted:
        framework.log(f"[System] Decision log retention: deleted {deleted} row(s) older than {retention_days} days.")
    return deleted


def _start_decision_log_retention(retention_days: int) -> threading.Thread:
    stop = threading.Event()

    def _loop() -> None:
        while not stop.is_set():
            try:
                _prune_decision_log_once(retention_days)
            except Exception as e:
                framework.log(f"[System Warning] Decision log retention failed: {redact_secrets(str(e))}")
            stop.wait(_DECISION_LOG_PRUNE_INTERVAL_SECONDS)

    t = threading.Thread(target=_loop, name="decision-log-retention", daemon=True)
    t.start()
    return t


def _market_quote_snapshot(ticker: str) -> Dict[str, Any]:
    """The quote the dashboard currently holds for `ticker`, stored with a recorded trade.

    Analysis metadata only (never used for trade math). The feed's float price is stored via its
    shortest repr as an exact Decimal; missing or non-positive prices are stored as None.
    """
    try:
        import fetch_stocks
        snap = fetch_stocks.get_global_state_snapshot() or {}
    except Exception:
        return {}
    out: Dict[str, Any] = {"session": snap.get("status")}
    for row in snap.get("tickers") or []:
        if not isinstance(row, dict) or str(row.get("ticker") or "").strip().upper() != ticker:
            continue
        price = row.get("price")
        if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0:
            out["price_usd"] = Decimal(repr(float(price)))
        obs = row.get("observation_time")
        out.update({
            "source": row.get("price_source"),
            "validity": row.get("price_validity"),
            "freshness": row.get("freshness"),
            "observed_at": obs.isoformat() if hasattr(obs, "isoformat") else obs,
        })
        break
    return out


@app.post("/api/trades")
async def record_trade_endpoint(request: Request):
    """Record an executed buy/sell; holdings, cash and the journal update in one transaction."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(operation_name="update_ssot", target_resource="trade_journal")
    try:
        raw_bytes = await request.body()

        def _work():
            try:
                raw_payload = json.loads(
                    raw_bytes.decode("utf-8"),
                    parse_float=Decimal,
                    parse_constant=_reject_non_finite_json_constant,
                )
                req = TradeRecordRequest.model_validate(raw_payload)
            except (ValidationError, PersistenceValidationError, ValueError) as ve:
                return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)

            ticker = req.ticker.strip().upper()
            if req.side.strip().upper() == "BUY":
                invalid = check_invalid_tickers([ticker])
                if invalid:
                    return JSONResponse({"status": "error", "detail": f"Invalid ticker symbol: {ticker}"}, status_code=400)

            trade = req.model_dump()
            trade["ticker"] = ticker
            service = get_persistence_service()
            result = service.record_trade(trade, market=_market_quote_snapshot(ticker))
            t = result.get("trade") or {}
            framework.log(
                f"[System] Trade recorded: {t.get('side')} {t.get('shares')} {ticker} @ ${t.get('price_usd')} "
                f"(market {t.get('market_price_usd') or 'n/a'})"
            )
            held = {str(p.get("ticker") or "").upper() for p in (service.get_portfolio_basket().get("portfolio") or [])}
            _refresh_live_state_after_portfolio_change(service, held)
            return DecimalJSONResponse(result)

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        framework.log(f"[Error] Trade record failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to record trade"}, status_code=503)


@app.post("/api/trades/{trade_id}/correct_cost")
async def correct_trade_cost_endpoint(trade_id: str, request: Request):
    """Correct the average cost a recorded sale was booked against; its realized P&L is recomputed."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(operation_name="update_ssot", target_resource="trade_journal")
    try:
        raw_bytes = await request.body()

        def _work():
            try:
                raw_payload = json.loads(
                    raw_bytes.decode("utf-8"),
                    parse_float=Decimal,
                    parse_constant=_reject_non_finite_json_constant,
                )
                req = TradeCostCorrectionRequest.model_validate(raw_payload)
            except (ValidationError, PersistenceValidationError, ValueError) as ve:
                return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)

            service = get_persistence_service()
            result = service.correct_trade_cost(trade_id, req.wac_eur, update_holding=req.update_holding)
            t = result.get("trade") or {}
            prev = result.get("previous") or {}
            framework.log(
                f"[System] Trade corrected: {t.get('side')} {t.get('shares')} {t.get('ticker')} average cost "
                f"EUR {prev.get('wac_eur_before')} -> {t.get('wac_eur_before')}, realized P&L "
                f"EUR {prev.get('realized_pnl_eur')} -> {t.get('realized_pnl_eur')}"
                f"{' (holding updated)' if result.get('holding_updated') else ''}"
            )
            if result.get("holding_updated"):
                held = {str(p.get("ticker") or "").upper() for p in (service.get_portfolio_basket().get("portfolio") or [])}
                _refresh_live_state_after_portfolio_change(service, held)
            return DecimalJSONResponse(result)

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except PersistenceIntegrityError as ie:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ie))}, status_code=409)
    except Exception as e:
        framework.log(f"[Error] Trade correction failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to correct trade"}, status_code=503)


@app.put("/api/trades/{trade_id}")
async def edit_trade_endpoint(trade_id: str, request: Request):
    """Edit a recorded BUY or SELL (shares, price, fee, FX rate, sale avg cost, note) and optionally reconcile holdings & cash."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(operation_name="update_ssot", target_resource="trade_journal")
    try:
        raw_bytes = await request.body()

        def _work():
            try:
                raw_payload = json.loads(
                    raw_bytes.decode("utf-8"),
                    parse_float=Decimal,
                    parse_constant=_reject_non_finite_json_constant,
                )
                req = TradeEditRequest.model_validate(raw_payload)
            except (ValidationError, PersistenceValidationError, ValueError) as ve:
                return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)

            patch = req.model_dump(exclude_unset=True, exclude={"apply_to_portfolio"})
            if not patch:
                return JSONResponse({"status": "error", "detail": "No editable fields provided"}, status_code=422)

            service = get_persistence_service()
            result = service.edit_trade(trade_id, patch, apply_to_portfolio=req.apply_to_portfolio)
            t = result.get("trade") or {}
            framework.log(
                f"[System] Trade edited: {t.get('side')} {t.get('shares')} {t.get('ticker')} @ ${t.get('price_usd')}"
                f" (cash delta EUR {result.get('cash_delta_eur')})"
                f"{' [holding updated]' if result.get('holding_updated') else ''}"
                f"{' [cash updated]' if result.get('cash_updated') else ''}"
            )
            if result.get("holding_updated") or result.get("cash_updated"):
                held = {str(p.get("ticker") or "").upper() for p in (service.get_portfolio_basket().get("portfolio") or [])}
                _refresh_live_state_after_portfolio_change(service, held)
            return DecimalJSONResponse(result)

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except PersistenceIntegrityError as ie:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ie))}, status_code=409)
    except Exception as e:
        framework.log(f"[Error] Trade edit failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to edit trade"}, status_code=503)


@app.delete("/api/trades/{trade_id}")
def delete_trade_endpoint(trade_id: str, reverse_portfolio: bool = True):
    """Delete a recorded BUY or SELL and optionally reverse its holdings & EUR/USD cash effect atomically."""
    from tool_registry import authorize_financial_mutation
    authorize_financial_mutation(operation_name="update_ssot", target_resource="trade_journal")
    try:
        service = get_persistence_service()
        result = service.delete_trade(trade_id, reverse_portfolio=bool(reverse_portfolio))
        t = result.get("deleted_trade") or {}
        framework.log(
            f"[System] Trade deleted: {t.get('side')} {t.get('shares')} {t.get('ticker')} @ ${t.get('price_usd')}"
            f" (cash delta EUR {result.get('cash_delta_eur')})"
            f"{' [holding reversed]' if result.get('holding_updated') else ''}"
            f"{' [cash reversed]' if result.get('cash_updated') else ''}"
        )
        if result.get("holding_updated") or result.get("cash_updated"):
            held = {str(p.get("ticker") or "").upper() for p in (service.get_portfolio_basket().get("portfolio") or [])}
            _refresh_live_state_after_portfolio_change(service, held)
        return DecimalJSONResponse(result)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except PersistenceIntegrityError as ie:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ie))}, status_code=409)
    except Exception as e:
        framework.log(f"[Error] Trade delete failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to delete trade"}, status_code=503)


@app.get("/api/trades")
def list_trades_endpoint(ticker: Optional[str] = None, limit: int = 200):
    """Recorded trades, newest first (read-only)."""
    try:
        trades = get_persistence_service().list_trades(ticker=(ticker or "").strip().upper() or None, limit=limit)
        return DecimalJSONResponse({"status": "success", "trades": trades})
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        framework.log(f"[Error] Trade journal read failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Trade journal unavailable"}, status_code=503)


@app.get("/api/watchlist")
def get_watch_list():
    try:
        service = get_persistence_service()
        return service.get_watchlist()
    except Exception as e:
        framework.log(f"[Error] Failed to get watchlist: {e}")
    return []

from fastapi import Request

@app.post("/api/watchlist")
async def save_watch_list(req: Request):
    from tool_registry import authorize_financial_mutation
    try:
        payload = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON watchlist payload"}, status_code=422)

    if isinstance(payload, dict):
        if "watchlist" not in payload or not isinstance(payload.get("watchlist"), list):
            return JSONResponse({"status": "error", "detail": "Payload 'watchlist' must be a list of ticker symbols"}, status_code=422)
        raw_list = payload["watchlist"]
    elif isinstance(payload, list):
        raw_list = payload
    else:
        return JSONResponse({"status": "error", "detail": "Watchlist payload must be a JSON array or object"}, status_code=422)

    try:
        def _work():
            authorize_financial_mutation(
                operation_name="update_ssot",
                target_resource="context/ssot.json",
                payload=payload,
            )

            # Clean and uppercase
            watch_list = [w.strip().upper() for w in raw_list if isinstance(w, str) and w.strip()]

            # Validate watchlist symbols before saving
            invalid = check_invalid_tickers(watch_list)
            if invalid:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid ticker symbol(s): {', '.join(invalid)}"
                )

            service = get_persistence_service()
            service.save_watchlist(watch_list)
            framework.log("[System] Watch list updated in ssot.json and config.json.")

            # FORCE HOT-RELOAD OF DAEMON TICKERS
            try:
                import fetch_stocks
                fetch_stocks.TICKERS = fetch_stocks._load_ssot_tickers()
                fetch_stocks.ALL_TICKERS = list(dict.fromkeys(fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS))
                _trigger_force_refresh(fetch_stocks)
                if hasattr(fetch_stocks, "update_global_state_snapshot"):
                    def _update_watchlist_state(current):
                        new_state = dict(current)
                        new_state["local_storage_state"] = service.get_ssot_data()
                        return new_state
                    fetch_stocks.update_global_state_snapshot(_update_watchlist_state)
                elif isinstance(getattr(fetch_stocks, "GLOBAL_STATE", None), dict):
                    fetch_stocks.GLOBAL_STATE["local_storage_state"] = service.get_ssot_data()
            except Exception as se:
                framework.log(f"[Warning] Failed to hot-reload TICKERS: {se}")

            try:
                ALERT_SENTINEL.sync_if_deterministic()
            except Exception:
                pass

            return {"status": "success"}

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except HTTPException as he:
        raise he
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        # Fail with a real error status (was HTTP 200 + {"status": "error"}), like /api/basket
        framework.log(f"[Error] Watch List Save Failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to persist watchlist"}, status_code=503)

@app.post("/api/ai_scout")
async def run_ai_scout(request: Request, background_tasks: BackgroundTasks):
    """
    Triggers an AI-powered scout scan in one of two modes:
      - mode='sectors': discovers new tickers from active scout sector categories
      - mode='watchlist': rescans current watchlist tickers with signal model
    Both modes reload the daemon tickers after finding candidates.
    """
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body"}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Request body must be a JSON object"}, status_code=422)

    mode = body.get("mode", "sectors")  # 'sectors' | 'watchlist'
    if mode not in ("sectors", "watchlist"):
        return JSONResponse({"status": "error", "detail": "mode must be 'sectors' or 'watchlist'"}, status_code=422)
    raw_limit = body.get("limit", 2)
    raw_max_rsi = body.get("max_rsi", 75)
    if isinstance(raw_limit, bool) or isinstance(raw_max_rsi, bool):
        return JSONResponse({"status": "error", "detail": "limit and max_rsi must be integers"}, status_code=422)
    try:
        limit = int(raw_limit)
        max_rsi = int(raw_max_rsi)
    except (TypeError, ValueError):
        return JSONResponse({"status": "error", "detail": "limit and max_rsi must be integers"}, status_code=422)
    if not (1 <= limit <= 5) or not (30 <= max_rsi <= 100):
        return JSONResponse({"status": "error", "detail": "limit must be 1..5 and max_rsi must be 30..100"}, status_code=422)

    try:
        def _work():
            import fetch_stocks

            # ── Mode: Watchlist rescan ───────────────────────────────────────────
            if mode == "watchlist":
                watchlist = []
                try:
                    watchlist = get_persistence_service().get_watchlist()
                except Exception:
                    pass

                if not watchlist:
                    return JSONResponse({"status": "error", "message": "No tickers in Watchlist. Add tickers to the Watchlist first."}), False

                # Force a refresh cycle so daemon re-evaluates them
                _trigger_force_refresh(fetch_stocks)
                return JSONResponse({
                    "status": "success",
                    "scouts": watchlist,
                    "message": f"Watchlist rescan triggered for {len(watchlist)} tickers."
                }), True

            # ── Mode: Sector discovery (unified through Colab Stock Finder when ready) ──
            categories = []
            try:
                scout_data = get_persistence_service().get_scout_categories()
                categories = list(scout_data.keys()) if isinstance(scout_data, dict) else list(scout_data)
            except Exception:
                pass

            if not categories:
                return JSONResponse({"status": "error", "message": "No Scout Sectors enabled. Toggle at least one sector to scan."}), False

            try:
                mgr = get_colab_job_manager()
                tr = mgr.get_status().get("transport", {})
                if tr.get("mode") != "offline" and tr.get("ready"):
                    try:
                        rec = mgr.submit_job(
                            "quant_scout",
                            options={
                                "sectors": categories,
                                "max_rsi": max_rsi,
                                "top_n": max(20, min(50, limit * 10)),
                            },
                        )
                    except ColabJobConflictError:
                        return JSONResponse({
                            "status": "error",
                            "message": "A Colab Stock Finder scan is already running. Wait for it to finish cleanly.",
                        }, status_code=409), False
                    framework.log(f"[Colab Scout] Queued sector job {rec['job_id']} for {categories} (max_rsi={max_rsi}).")
                    return JSONResponse({
                        "status": "success",
                        "engine": "colab",
                        "colab_job_id": rec["job_id"],
                        "sectors": categories,
                        "requested_limit": limit,
                        "scouts": [],
                        "message": f"Colab sector scan started for {', '.join(categories)} (max RSI {max_rsi})...",
                    }, status_code=202), False
            except Exception as colab_err:
                framework.log(f"[Warning] Colab sector scout unavailable, falling back to local: {redact_secrets(str(colab_err))}")

            # Fallback local dynamic scout ticker discovery when Colab is offline
            _trigger_force_refresh(fetch_stocks)
            return JSONResponse({
                "status": "success",
                "engine": "local",
                "scouts": [],
                "message": f"Local sector scout triggered for {len(categories)} sector(s): {', '.join(categories)}. New tickers will appear in the table shortly."
            }), True

        resp, schedule_reload = await asyncio.to_thread(_work)
        if schedule_reload:
            background_tasks.add_task(reload_scout_tickers_task)
        return resp

    except Exception as e:
        framework.log(f"[Error] AI Scout Failed: {e}")
        return JSONResponse({"status": "error", "message": str(e)})

@app.get("/api/scout_categories")
def get_scout_categories():
    try:
        scouts = get_persistence_service().get_scout_categories()
        return list(scouts.keys()) if isinstance(scouts, dict) else list(scouts)
    except: pass
    return []

@app.get("/api/scout_sectors")
def get_scout_sectors():
    try:
        if os.path.exists("context/config.json"):
            with open("context/config.json", "r") as f:
                cfg = json.load(f)
                scout_map = cfg.get("SCOUT_TICKER_MAP", {})
                if scout_map:
                    return list(scout_map.keys())
    except Exception as e:
        framework.log(f"[Error] Failed to read scout sectors: {e}")
    return []

def reload_scout_tickers_task():
    try:
        import fetch_stocks
        fetch_stocks.TICKERS = fetch_stocks._load_ssot_tickers()
        fetch_stocks.ALL_TICKERS = fetch_stocks.TICKERS + fetch_stocks.MACRO_TICKERS
        _trigger_force_refresh(fetch_stocks)
        print(f"[System] Tickers hot-reloaded and forced refresh triggered in background: {fetch_stocks.TICKERS}")
    except Exception as se:
        print(f"[Warning] Failed to hot-reload TICKERS in background: {se}")

@app.post("/api/scout_categories")
def save_scout_categories(categories: List[str], background_tasks: BackgroundTasks):
    try:
        from tool_registry import authorize_financial_mutation
        authorize_financial_mutation("update_ssot", "context/ssot.json", payload=categories)
        get_persistence_service().save_scout_categories(categories)
        framework.log("[System] Scout categories updated.")

        # Queue the heavy Dynamic Search yfinance reload logic in the background
        background_tasks.add_task(reload_scout_tickers_task)
        return {"status": "success", "categories": categories}
    except PermissionError:
        raise
    except Exception as e:
        framework.log(f"[Error] Scout Categories Save Failed: {redact_secrets(str(e))}")
        return JSONResponse(
            {"status": "error", "detail": "Failed to persist scout categories"},
            status_code=503,
        )

@app.post("/api/trade_lessons/add")
async def add_trade_lesson_endpoint(req: Request):
    """Owner-triggered endpoint saving an approved post-trade lesson to trade_lessons."""
    from tool_registry import authorize_financial_mutation
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON lesson payload"}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Lesson payload must be a JSON object"}, status_code=422)

    lesson_text = str(body.get("lesson") or "").strip()
    if not lesson_text or len(lesson_text) > 1000:
        return JSONResponse({"status": "error", "detail": "Lesson must be between 1 and 1000 characters"}, status_code=422)

    raw_ticker = str(body.get("ticker") or "").strip().upper()
    ticker_sym = raw_ticker if (raw_ticker and len(raw_ticker) <= 10) else "PORTFOLIO"

    try:
        def _work():
            authorize_financial_mutation(
                operation_name="update_trade_lessons",
                target_resource="context/trade_lessons.json",
                payload=body,
            )
            service = get_persistence_service()
            existing = service.get_trade_lessons()
            lessons_list = list(existing) if isinstance(existing, list) else []
            entry = {
                "date": agent_framework.ny_now().strftime("%Y-%m-%d"),
                "ticker": ticker_sym,
                "lesson": lesson_text,
                "source": str(body.get("source") or "OWNER_APPROVED_REVIEW").strip()[:64],
            }
            already = any(
                isinstance(x, dict) and str(x.get("lesson") or "").strip() == lesson_text
                for x in lessons_list
            )
            if not already:
                lessons_list.append(entry)
                service.save_trade_lessons(lessons_list)
            return {"status": "success", "total_lessons": len(lessons_list), "entry": entry, "duplicate": already}

        return await asyncio.to_thread(_work)
    except PermissionError:
        raise
    except PersistenceValidationError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as e:
        framework.log(f"[Error] Save Trade Lesson Failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to persist trade lesson"}, status_code=503)


@app.get("/api/improvements")
def list_improvement_proposals():
    """Pending agent-proposed lessons and rules.md amendments awaiting owner approval."""
    return {"status": "success", "proposals": IMPROVEMENT_STORE.list(status="pending")}


@app.post("/api/improvements/{proposal_id}/apply")
async def apply_improvement_proposal(proposal_id: str, req: Request):
    """Owner approval: writes the (optionally edited) lesson or rule amendment."""
    edited_text = None
    try:
        raw = await req.body()
        if raw:
            body = json.loads(raw)
            if isinstance(body, dict) and body.get("text") is not None:
                edited_text = str(body.get("text"))
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body"}, status_code=422)
    try:
        applied = await asyncio.to_thread(IMPROVEMENT_STORE.apply, proposal_id, edited_text=edited_text)
    except ImprovementNotFoundError:
        return JSONResponse({"status": "error", "detail": "Proposal not found."}, status_code=404)
    except ImprovementStateError as se:
        return JSONResponse({"status": "error", "detail": str(se)}, status_code=409)
    except (ImprovementValidationError, PersistenceValidationError) as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except PermissionError:
        raise
    except Exception as e:
        framework.log(f"[Error] Applying improvement {proposal_id} failed: {redact_secrets(str(e))}")
        return JSONResponse({"status": "error", "detail": "Failed to apply proposal. Nothing was marked applied."}, status_code=503)
    label = applied.get("amendment_id") or applied.get("kind")
    framework.log(f"[System] Owner applied improvement proposal {proposal_id} ({label}).")
    return {"status": "success", "proposal": applied}


@app.post("/api/improvements/{proposal_id}/discard")
def discard_improvement_proposal(proposal_id: str):
    try:
        discarded = IMPROVEMENT_STORE.discard(proposal_id)
    except ImprovementNotFoundError:
        return JSONResponse({"status": "error", "detail": "Proposal not found."}, status_code=404)
    except ImprovementStateError as se:
        return JSONResponse({"status": "error", "detail": str(se)}, status_code=409)
    framework.log(f"[System] Owner discarded improvement proposal {proposal_id}.")
    return {"status": "success", "proposal": discarded}


@app.get("/api/rule_changes")
def get_rule_changes():
    """Trading rule changes that are not on GitHub yet."""
    try:
        return rules_publisher.pending_changes()
    except rules_publisher.RulesPublishError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=503)


@app.post("/api/rule_changes/publish")
def publish_rule_changes(fingerprint: str = Body(..., embed=True)):
    """Owner approval: commits and pushes exactly the rule changes the Owner was shown."""
    try:
        commit = rules_publisher.publish(fingerprint)
    except rules_publisher.RulesPublishError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=409)
    framework.log(f"[System] Owner committed and pushed rule changes ({commit}).")
    return {"commit": commit}


@app.get("/api/alerts")
def get_alerts():
    payload = ALERT_MONITOR.get_dashboard_payload()
    payload["sentinel"] = ALERT_SENTINEL.get_status()
    payload["news_monitor"] = NEWS_ALERT_MONITOR.get_status()
    return payload


@app.post("/api/alerts")
async def create_alert_rule(req: Request):
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON alert rule payload"}, status_code=422)
    try:
        rule = ALERT_MONITOR.add_rule(body, source="manual")
        return {"status": "success", "rule": rule, "alerts": ALERT_MONITOR.get_dashboard_payload()}
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": str(ve)}, status_code=422)


@app.delete("/api/alerts/{rule_id}")
def delete_alert_rule(rule_id: str):
    if not ALERT_MONITOR.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail=f"Alert rule '{rule_id}' not found")
    return {"status": "success", "alerts": ALERT_MONITOR.get_dashboard_payload()}


@app.post("/api/alerts/{rule_id}/toggle")
def toggle_alert_rule(rule_id: str):
    updated = ALERT_MONITOR.toggle_rule(rule_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Alert rule '{rule_id}' not found")
    return {"status": "success", "rule": updated, "alerts": ALERT_MONITOR.get_dashboard_payload()}


@app.post("/api/alerts/events/{event_id}/ack")
def acknowledge_alert_event(event_id: str):
    if not ALERT_MONITOR.acknowledge_event(event_id):
        raise HTTPException(status_code=404, detail=f"Alert event '{event_id}' not found")
    return {"status": "success", "alerts": ALERT_MONITOR.get_dashboard_payload()}


@app.post("/api/alerts/events/clear")
def clear_alert_events():
    cleared = ALERT_MONITOR.clear_events()
    return {"status": "success", "cleared": cleared, "alerts": ALERT_MONITOR.get_dashboard_payload()}


@app.get("/api/alert_sentinel")
def get_alert_sentinel_status():
    return ALERT_SENTINEL.get_status()


@app.post("/api/alert_sentinel/config")
async def update_alert_sentinel_config(req: Request):
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid Sentinel config JSON"}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Sentinel config must be a JSON object"}, status_code=422)
    try:
        ALERT_SENTINEL.update_config(body, persist=True)
    except (ValueError, TypeError) as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    return {"status": "success", "sentinel": ALERT_SENTINEL.get_status()}


@app.post("/api/alert_sentinel/run")
def run_alert_sentinel_now():
    from fetch_stocks import get_global_state_snapshot
    snap = get_global_state_snapshot()
    outcome = ALERT_SENTINEL.run_once(snapshot=snap, force=True)
    return {
        "status": "success" if outcome.get("status") == "OK" else outcome.get("status", "DEGRADED"),
        "outcome": outcome,
        "sentinel": ALERT_SENTINEL.get_status(),
        "alerts": ALERT_MONITOR.get_dashboard_payload(),
    }


@app.get("/api/memory/search")
def search_trade_memory_endpoint(q: str = "", ticker: str = "", k: int = 5, include_decisions: bool = True):
    """Read-only local semantic search over trade lessons + decision log (loopback only, no egress)."""
    if not str(q or "").strip() and not str(ticker or "").strip():
        return JSONResponse({"status": "error", "detail": "Provide q and/or ticker."}, status_code=422)
    try:
        from lesson_memory import search_trade_memory as _search_memory
    except ImportError:
        from python.lesson_memory import search_trade_memory as _search_memory
    res = _search_memory(q, ticker=ticker or None, top_k=k, include_decisions=include_decisions)
    if res.get("status") != "ok":
        return JSONResponse({"status": "error", "detail": res.get("error") or "Memory search failed."}, status_code=503)
    return res


def _news_watch_context() -> Dict[str, Any]:
    """Local-only ticker context for the news monitor: symbols + public company names/CIKs.
    Never includes shares, WAC, or cash; this never leaves the process."""
    held: List[str] = []
    watch: List[str] = []
    try:
        service = get_persistence_service()
        for pos in (service.get_portfolio_basket() or {}).get("portfolio", []) or []:
            if isinstance(pos, dict):
                try:
                    if float(pos.get("shares") or 0) > 0:
                        held.append(str(pos.get("ticker") or "").strip().upper())
                except (TypeError, ValueError):
                    continue
        watch = [str(w or "").strip().upper() for w in (service.get_watchlist() or [])]
    except Exception:
        pass
    names: Dict[str, str] = {}
    ciks: Dict[str, str] = {}
    try:
        with open(os.path.join("cache", "sec_edgar_cache.json"), "r", encoding="utf-8") as _f:
            sec_cache = json.load(_f) or {}
        cik_map = sec_cache.get("cik_map") or {}
        cached = sec_cache.get("tickers") or {}
        for sym in set(held) | set(watch):
            if sym in cik_map:
                ciks[str(cik_map[sym])] = sym
            nm = ((cached.get(sym) or {}).get("result") or {}).get("company_name")
            if nm:
                names[sym] = str(nm)
    except Exception:
        pass
    return {"held": held, "watch": watch, "names": names, "ciks": ciks}


def _finnhub_key() -> Optional[str]:
    key = (os.environ.get("FINNHUB_API_KEY") or "").strip()
    if key:
        return key
    try:
        import fetch_stocks as _fs
        return (str(getattr(_fs, "FINNHUB_API_KEY", "") or "").strip()) or None
    except Exception:
        return None


NEWS_ALERT_MONITOR.set_watch_context_provider(_news_watch_context)
NEWS_ALERT_MONITOR.set_finnhub_key_loader(_finnhub_key)


@app.get("/api/news_alerts")
def get_news_alerts():
    """News monitor config, last poll status, and recent deduplicated news hits (read-only)."""
    return {"status": "success", "news_monitor": NEWS_ALERT_MONITOR.get_status()}


@app.post("/api/news_alerts/config")
async def update_news_alerts_config(req: Request):
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid news alert config JSON"}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Config must be a JSON object."}, status_code=422)
    try:
        status = NEWS_ALERT_MONITOR.update_config(body, persist=True)
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": str(ve)}, status_code=422)
    framework.log(f"[NewsMonitor] Config updated (enabled={status['config']['enabled']}, every {status['config']['interval_sec']}s).")
    return {"status": "success", "news_monitor": status}


@app.post("/api/news_alerts/run")
def run_news_alerts_now():
    """Manual on-demand poll (ignores the extended-hours window)."""
    outcome = NEWS_ALERT_MONITOR.run_once(force=True)
    return {
        "status": "success" if outcome.get("status") in ("OK", "DEGRADED") else outcome.get("status", "DEGRADED"),
        "outcome": outcome,
        "news_monitor": NEWS_ALERT_MONITOR.get_status(),
        "alerts": ALERT_MONITOR.get_dashboard_payload(),
    }


def _maybe_record_regime_hmm_alert(analytics_bundle: Dict[str, Any]) -> None:
    """Posts a deduped advisory alert when a fresh HMM regime run flags stress or correlation spike."""
    hmm = (analytics_bundle or {}).get("colab_regime_hmm")
    if not isinstance(hmm, dict) or not hmm.get("loaded") or not hmm.get("fresh") or not hmm.get("stress_early_warning"):
        return
    gen_at = str(hmm.get("generated_at_utc") or "").strip()
    state = str(hmm.get("current_state") or "UNKNOWN").strip()
    if not gen_at:
        return
    stress_5d = hmm.get("p_stress_or_crisis_5d_pct")
    corr_z = hmm.get("corr_zscore")
    corr_flag = " · Correlation spike" if hmm.get("correlation_spike_warning") else ""
    try:
        ALERT_MONITOR.record_external_event(
            source="regime_hmm",
            dedupe_key=f"{gen_at}:{state}",
            label="HMM Regime Warning",
            message=(
                f"Advisory HMM state {state}: 5d stress/crisis risk {stress_5d}% "
                f"(20d sector corr z={corr_z}{corr_flag})."
            ),
        )
    except Exception:
        pass


@app.get("/api/analytics")
def get_precomputed_analytics():
    """Read-only deterministic Regime, Veto, Mandate, and Trim Sizer analytics."""
    bundle = _with_event_reactions(_with_portfolio_risk(ANALYTICS_ENGINE.evaluate(*_load_live_analytics_context())))
    _maybe_record_regime_hmm_alert(bundle)
    return bundle


@app.get("/api/analytics/backtest")
def get_decision_backtest(limit: int = 25, notional_eur: Optional[float] = None):
    """Read-only deterministic forward-return & MAE backtest over decision_log."""
    if notional_eur is not None and (not math.isfinite(notional_eur) or notional_eur <= 0):
        raise HTTPException(status_code=422, detail="notional_eur must be a finite positive number")
    try:
        raw_log = get_persistence_service().get_decision_log()
    except Exception:
        raw_log = []
    if not isinstance(raw_log, list):
        raw_log = []
    capped = max(1, min(100, int(limit or 25)))
    bt_kwargs: Dict[str, Any] = {"max_entries": capped}
    if notional_eur is not None:
        bt_kwargs["notional_eur"] = notional_eur
    result = backtest_decision_log(raw_log, **bt_kwargs)
    result["alert_backtest"] = backtest_alert_log(raw_log, **bt_kwargs)
    return result


REVIEW_LOG_PROMPT_PATH = "prompts/review_log_prompt.txt"
_REVIEW_LOG_FALLBACK_PROMPT = (
    "SYSTEM DIRECTIVE: POST-TRADE REVIEW (MANDATE_26). Audit the Council's past recommendations using the "
    "REVIEW_EVIDENCE below. Open with ### 🚨 Alerts & Risk Warnings and ### 🎯 Actionable Recommendations "
    "(3-5 bullets prefixed [LESSON], [TRIGGER] or [RULE_PROPOSAL]). Do not emit an EXECUTION_PAYLOAD."
)


def _lesson_text(lesson: Any) -> str:
    if not isinstance(lesson, dict):
        return str(lesson)[:300]
    for key in ("rule", "lesson", "directive_text", "text"):
        val = lesson.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:300]
    return json.dumps(lesson, default=str)[:300]


def _build_review_evidence(limit: int = 25) -> Dict[str, Any]:
    """Deterministic evidence packet for the Review Engine: backtest, data-quality counts, recent lessons."""
    service = get_persistence_service()
    raw_log = service.get_decision_log()
    if not isinstance(raw_log, list):
        raw_log = []
    bt = backtest_decision_log(raw_log, max_entries=limit)
    alert_bt = backtest_alert_log(raw_log, max_entries=max(limit, 50))
    session_rows = sum(
        1 for e in raw_log
        if isinstance(e, dict)
        and not e.get("decisions")
        and str(e.get("ticker") or "SESSION").strip().upper() in {"SESSION", "PORTFOLIO", ""}
    )
    try:
        lessons = service.get_trade_lessons()
    except Exception:
        lessons = []
    lessons = list(lessons) if isinstance(lessons, list) else []
    rot_th_meta = sector_rotation.get_thresholds_metadata()
    gpu_backtest: Dict[str, Any] = {"loaded": False}
    try:
        bt_art = load_colab_artifact("backtest_evidence")
        if isinstance(bt_art, dict) and bt_art.get("baseline_metrics") and bt_art.get("candidate_metrics"):
            gpu_backtest = {
                "loaded": True,
                "generated_at_utc": bt_art.get("generated_at_utc"),
                "folds": bt_art.get("folds"),
                "universe_count": bt_art.get("universe_count"),
                "friction_hurdle_pct": bt_art.get("friction_hurdle_pct"),
                "baseline_metrics": bt_art.get("baseline_metrics"),
                "candidate_metrics": bt_art.get("candidate_metrics"),
                "modal_evaluation": bt_art.get("modal_evaluation"),
                "methodology": bt_art.get("methodology"),
                "proposal_gate": bt_art.get("proposal_gate"),
                "stability_score": bt_art.get("stability_score"),
                "statistical_validation": bt_art.get("statistical_validation"),
                "proposed_rule_deltas": bt_art.get("proposed_rule_deltas") or [],
            }
    except Exception:
        pass
    bt_recon = bt.get("reconciliation") if isinstance(bt.get("reconciliation"), dict) else {}
    bt_stats = bt.get("statistical_summary") if isinstance(bt.get("statistical_summary"), dict) else {}
    bt_cov = bt.get("evidence_coverage") if isinstance(bt.get("evidence_coverage"), dict) else {}
    bt_sa_strat = (
        bt.get("agreement_score_outcome_stratification")
        if isinstance(bt.get("agreement_score_outcome_stratification"), dict)
        else {}
    )
    return {
        "data_quality": {
            "decision_log_rows": len(raw_log),
            "session_level_rows_not_scorable": session_rows,
            "per_ticker_decisions": bt.get("total_logged", 0),
            "scored_against_price_history": bt.get("evaluated_count", 0),
            "pending_decisions": bt.get("pending_count", 0),
            "excluded_decisions": bt_recon.get("excluded_total", bt.get("excluded_count", 0)),
            "unexamined_due_to_limit": bt_recon.get("unexamined_due_to_limit", bt.get("unexamined_due_to_limit", 0)),
            "logged_missing_sa": bt_cov.get("logged_missing_sa", bt_recon.get("logged_missing_sa", 0)),
            "logged_invalid_sa": bt_cov.get("logged_invalid_sa", bt_recon.get("logged_invalid_sa", 0)),
            "evaluated_without_valid_sa": bt_cov.get("evaluated_without_valid_sa", bt_recon.get("evaluated_without_valid_sa", 0)),
            "agreement_stratification_sample_size": bt_cov.get(
                "agreement_stratification_sample_size",
                bt_sa_strat.get("stratified_count", 0),
            ),
            "agreement_score_interpretation": bt_sa_strat.get(
                "metric_meaning", "consensus_strength_not_probability_of_success"
            ),
            "market_context_snapshots": bt_cov.get("market_context_snapshots"),
            "alert_rows_isolated": bt_recon.get("alert_rows_isolated", 0),
            "eval_date_start": bt.get("eval_date_start"),
            "eval_date_end": bt.get("eval_date_end"),
            "effective_independent_count": bt_stats.get("effective_independent_count", 0),
            "hit_rate_ci95_pct": bt_stats.get("hit_rate_ci95_pct"),
            "hit_rate_ci95_spans_50": bt_stats.get("hit_rate_ci95_spans_50"),
            "evidence_coverage": bt_cov,
            "reconciliation": bt_recon,
            "logged_alert_events": alert_bt.get("total_logged", 0),
            "scored_alert_events": alert_bt.get("evaluated_count", 0),
        },
        "backtest_summary": {k: v for k, v in bt.items() if k != "entries"},
        "backtest_entries": (bt.get("entries") or [])[-limit:],
        "alert_backtest_summary": {k: v for k, v in alert_bt.items() if k != "entries"},
        "alert_backtest_entries": (alert_bt.get("entries") or [])[-limit:],
        "gpu_walk_forward_backtest": gpu_backtest,
        "sector_rotation_tuning": {
            "active_thresholds": rot_th_meta["active"],
            "custom_keys": rot_th_meta["custom_keys"],
            "parameter_bounds": sector_rotation.parameter_bounds_public(),
            "alert_performance": summarize_rotation_alert_backtest(
                raw_log, max_entries=max(limit, 50), alert_backtest=alert_bt
            ),
        },
        "trade_lessons_registry": {
            "count": len(lessons),
            "recent": [_lesson_text(x) for x in lessons[-15:]],
        },
    }


def _load_review_log_prompt() -> str:
    if os.path.exists(REVIEW_LOG_PROMPT_PATH):
        try:
            with open(REVIEW_LOG_PROMPT_PATH, "r", encoding="utf-8") as f:
                text = f.read().strip()
            if text:
                return text
        except Exception as e:
            framework.log(f"[System Warning] Review prompt load failed: {e}")
    return _REVIEW_LOG_FALLBACK_PROMPT


_ROT_PARAM_TO_BUCKET = {
    "held_outflow_min_strength": "held_outflow",
    "early_inflow_min_strength": "early_inflow",
    "early_inflow_min_rvol": "early_inflow",
    "defensive_shift_min_index": "defensive_shift",
}
_ROT_MIN_EVAL_SAMPLE = 5


def _stage_review_rule_proposals(
    review_text: str,
    turn_id: str,
    rot_perf: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Stages [RULE_PROPOSAL] and [ROTATION_TUNE] lines of a review as owner-approval proposals."""
    try:
        parsed_rot = extract_rotation_tune_proposals(review_text)
    except Exception as e:
        framework.log(f"[System Warning] Rotation tuning extraction failed: {redact_secrets(str(e))}")
        parsed_rot = []
    by_sig = (rot_perf.get("by_signal") or {}) if isinstance(rot_perf, dict) else None
    for item in parsed_rot:
        if by_sig is not None:
            under_sampled = [
                f"{k} ({_ROT_PARAM_TO_BUCKET[k]}={int((by_sig.get(_ROT_PARAM_TO_BUCKET[k]) or {}).get('evaluated') or 0)})"
                for k in (item.get("changes") or {})
                if k in _ROT_PARAM_TO_BUCKET
                and int((by_sig.get(_ROT_PARAM_TO_BUCKET[k]) or {}).get("evaluated") or 0) < _ROT_MIN_EVAL_SAMPLE
            ]
            if under_sampled:
                framework.log(
                    f"[System Warning] Skipped rotation tune proposal (need >= {_ROT_MIN_EVAL_SAMPLE} scored alerts): "
                    f"{', '.join(under_sampled)}"
                )
                continue
        try:
            IMPROVEMENT_STORE.stage_rotation_tuning(
                item["changes"],
                item["text"],
                justification=item.get("justification", ""),
                turn_id=turn_id,
            )
        except ImprovementValidationError as ve:
            framework.log(f"[System Warning] Skipped rotation tune proposal: {redact_secrets(str(ve))}")
        except Exception as e:
            framework.log(f"[System Warning] Could not stage rotation tune proposal: {redact_secrets(str(e))}")

    try:
        parsed = extract_rule_proposals(review_text)
    except Exception as e:
        framework.log(f"[System Warning] Rule proposal extraction failed: {redact_secrets(str(e))}")
        return IMPROVEMENT_STORE.list(status="pending", turn_id=turn_id)
    if not parsed:
        return IMPROVEMENT_STORE.list(status="pending", turn_id=turn_id)

    def draft(prompt: str) -> str:
        framework.log("[System] Review Log: writing the full text of the changed rules...")
        try:
            reply = framework.generate_response_with_fallback(prompt, "", "PRO", timeout=300)
            return getattr(reply, "text", "") or ""
        except Exception as e:
            if "cancelled" in str(e).lower():
                raise
            framework.log(f"[System Warning] Rule rewrite failed: {redact_secrets(str(e))}")
            return ""

    def steward_audit(prompt: str) -> str:
        framework.log("[System] Review Log: running Rules Steward integration audit...")
        try:
            reply = framework.generate_response_with_fallback(prompt, "", "PRO", timeout=180)
            return getattr(reply, "text", "") or ""
        except Exception as e:
            if "cancelled" in str(e).lower():
                raise
            framework.log(f"[System Warning] Rules Steward audit failed: {redact_secrets(str(e))}")
            return ""

    def on_held_back(rule_id: str, review: Optional[Dict[str, Any]]) -> None:
        verdict = (review or {}).get("verdict") or "UNAVAILABLE"
        summary = (review or {}).get("summary") or "did not clear Rules Steward review"
        framework.log(f"[System] Review Log held back {rule_id} ({verdict}): {redact_secrets(str(summary))}")

    try:
        staged = IMPROVEMENT_STORE.stage_rule_changes(
            parsed, draft, turn_id=turn_id, steward_audit=steward_audit, on_held_back=on_held_back
        )
        held = max(0, len(parsed) - len(staged))
        suffix = f" ({held} held back by Rules Steward)" if held else ""
        framework.log(f"[System] Review Log staged {len(staged)} Rules Steward-approved rule proposal(s) for owner approval{suffix}.")
    except Exception as e:
        if "cancelled" in str(e).lower():
            raise
        framework.log(f"[System Warning] Could not stage rule proposals: {redact_secrets(str(e))}")
    return IMPROVEMENT_STORE.list(status="pending", turn_id=turn_id)


def _execute_review_turn(turn_id: str) -> Dict[str, Any]:
    """Shared read-only Review Engine turn runner used by `/api/review` and the 16:30 ET daily scheduler."""
    global _active_turn_id, _active_turn_event

    with _registered_turn(turn_id) as turn_event, _chat_execution_lock:
        activated = False
        orig_framework_cancel_check = getattr(framework, "cancel_check", check_cancelled)
        cancelled_res = {
            "status": "success",
            "response": "[OFFLINE] Session terminated by user interrupt.",
            "cancelled": True,
            "turn_id": turn_id,
        }
        try:
            if turn_event.is_set():
                return cancelled_res
            with _turn_registry_lock:
                cancel_event.clear()
                _active_turn_id = turn_id
                _active_turn_event = turn_event
                activated = True

            def turn_cancel_check() -> bool:
                with _turn_registry_lock:
                    return bool(turn_event.is_set() or (_active_turn_id == turn_id and cancel_event.is_set()))

            framework.cancel_check = turn_cancel_check
            IMPROVEMENT_STORE.current_turn_id = turn_id
            framework.reset_turn_usage()

            framework.log("[System] Review Log: building decision-log evidence and backtest...")
            evidence = _build_review_evidence()
            dq = evidence["data_quality"]
            query = (
                f"{_load_review_log_prompt()}\n\n[REVIEW_EVIDENCE]:\n```json\n"
                f"{json.dumps(_normalize_for_json(evidence), indent=1, default=str)}\n```"
            )
            framework.log("[System] Review Log: delegating to Review Engine...")
            review_text = review_log_engine(query)
            if turn_cancel_check():
                return cancelled_res

            review_text = (review_text or "").strip() or (
                "_[The Review Engine returned no text. Please try again or check system logs.]_"
            )
            staged = _stage_review_rule_proposals(
                review_text,
                turn_id,
                rot_perf=(evidence.get("sector_rotation_tuning") or {}).get("alert_performance"),
            )
            extra_parts = []
            if dq.get("pending_decisions"):
                extra_parts.append(f"{dq['pending_decisions']} pending")
            if dq.get("excluded_decisions"):
                extra_parts.append(f"{dq['excluded_decisions']} excluded")
            if dq.get("unexamined_due_to_limit"):
                extra_parts.append(f"{dq['unexamined_due_to_limit']} unexamined (limit)")
            missing_sa_total = int(dq.get("logged_missing_sa") or 0) + int(dq.get("logged_invalid_sa") or 0)
            if missing_sa_total:
                extra_parts.append(f"{missing_sa_total} without valid S_A")
            strat_n = dq.get("agreement_stratification_sample_size")
            if strat_n is not None and dq.get("scored_against_price_history"):
                extra_parts.append(f"S_A consensus-strength stratification n={strat_n}")
            snaps = (dq.get("market_context_snapshots") or {}).get("evaluated")
            if isinstance(snaps, dict) and dq.get("scored_against_price_history"):
                extra_parts.append(
                    f"snapshots complete={snaps.get('complete', 0)}/partial={snaps.get('partial', 0)}/unavail={snaps.get('unavailable', 0)}"
                )
            if dq.get("eval_date_start") and dq.get("eval_date_end"):
                extra_parts.append(f"window {dq['eval_date_start']}..{dq['eval_date_end']}")
            ci95 = dq.get("hit_rate_ci95_pct")
            if isinstance(ci95, list) and len(ci95) == 2:
                qual = " (spans 50%, inconclusive)" if dq.get("hit_rate_ci95_spans_50") else ""
                extra_parts.append(f"95% CI [{ci95[0]}%, {ci95[1]}%]{qual}")
            extra_suffix = f" · {'; '.join(extra_parts)}" if extra_parts else ""
            subset_note = (
                "subset of logged recommendations"
                if int(dq.get("scored_against_price_history") or 0) < int(dq.get("per_ticker_decisions") or 0)
                else "full logged set"
            )
            evidence_line = (
                f"> 🧾 **Evidence base:** {dq['scored_against_price_history']} decision(s) scored against price history "
                f"({subset_note}; hypothetical 5D forward returns, not realized portfolio P&L), "
                f"from {dq['per_ticker_decisions']} per-ticker decision(s) in {dq['decision_log_rows']} log rows "
                f"({dq['session_level_rows_not_scorable']} session-level transcripts cannot be scored){extra_suffix}."
            )
            usage_lock = getattr(framework, "_usage_lock", None)
            if usage_lock is not None:
                with usage_lock:
                    usage_snapshot = dict(framework.turn_usage)
            else:
                usage_snapshot = dict(framework.turn_usage)
            return {
                "status": "success",
                "response": f"{review_text}\n\n---\n\n{evidence_line}",
                "usage": usage_snapshot,
                "turn_id": turn_id,
                "evidence": dq,
                "improvement_proposals": staged,
            }
        except Exception as e:
            error_msg = redact_secrets(str(e))
            if turn_event.is_set() or "cancelled" in error_msg.lower():
                return cancelled_res
            framework.log(f"[Error] Review endpoint exception: {error_msg}")
            if "429" in error_msg or "quota" in error_msg.lower() or "resource_exhausted" in error_msg.lower():
                return {
                    "status": "error",
                    "code": "quota_exhausted",
                    "message": "Free tier quota exhausted. Upgrade to Paid Tier to continue.",
                    "turn_id": turn_id,
                }
            return {"status": "error", "message": error_msg, "turn_id": turn_id}
        finally:
            if activated:
                framework.cancel_check = orig_framework_cancel_check
                if IMPROVEMENT_STORE.current_turn_id == turn_id:
                    IMPROVEMENT_STORE.current_turn_id = None
            with _turn_registry_lock:
                if _active_turn_id == turn_id:
                    _active_turn_id = None
                    _active_turn_event = None
                _precancelled_turn_ids.pop(turn_id, None)
                if turn_id not in _completed_turn_ids:
                    _completed_turn_ids.append(turn_id)


def _has_daily_review_evidence() -> bool:
    try:
        rows = get_persistence_service().get_decision_log()
        return isinstance(rows, list) and len(rows) > 0
    except Exception:
        return False


def _notify_daily_review_ready(record: Dict[str, Any]) -> None:
    ny_date = str(record.get("last_review_ny_date") or "").strip()
    if not ny_date:
        return
    prop_count = len(record.get("proposal_ids") or [])
    suffix = f" ({prop_count} proposal(s) awaiting your approval)." if prop_count else "."
    ALERT_MONITOR.record_external_event(
        source="daily_review",
        dedupe_key=ny_date,
        label="Daily Review Ready",
        message=f"Post-close review for {ny_date} is ready{suffix}",
    )


class DailyReviewRequest(BaseModel):
    force: bool = False


@app.post("/api/review")
def review_endpoint(req: ChatRequest):
    """Review Log chip: runs the read-only Review Engine over the decision log + deterministic backtest."""
    raw_tid = getattr(req, "turn_id", None)
    turn_id = (raw_tid.strip() if isinstance(raw_tid, str) and raw_tid.strip() else None) or f"turn-{uuid.uuid4().hex}"
    return _execute_review_turn(turn_id)


@app.get("/api/review/daily")
def get_daily_review_endpoint():
    """Returns the latest persisted post-close Daily Review digest and banner state."""
    return daily_review.get_daily_review_status(store=IMPROVEMENT_STORE)


@app.post("/api/review/daily")
def run_daily_review_endpoint(req: Optional[DailyReviewRequest] = None):
    """Triggers the post-close Daily Review (idempotent per NY trading session unless force=True)."""
    force = bool(getattr(req, "force", False)) if req is not None else False
    res = daily_review.run_daily_review(
        _execute_review_turn,
        source="manual",
        force=force,
        notify=_notify_daily_review_ready,
        log=framework.log,
    )
    status_view = daily_review.get_daily_review_status(store=IMPROVEMENT_STORE)
    return {**res, "daily_review": status_view}


@app.post("/api/review/daily/dismiss")
def dismiss_daily_review_endpoint():
    """Dismisses the 'Daily Review Ready' dashboard banner until the next trading session's review."""
    return daily_review.dismiss_daily_review()


@app.get("/api/analytics/sec/{ticker}")
def get_sec_filings_endpoint(ticker: str, limit: int = 8):
    """Read-only SEC EDGAR recent filings & 72h dilution warning lookup."""
    return fetch_recent_sec_filings(ticker=ticker, limit=max(1, min(20, int(limit or 8))))


@app.get("/api/analytics/execution")
def get_execution_plan_endpoint():
    """Read-only deterministic execution plan (trailing stops, Fib ladders, cash proof)."""
    return ANALYTICS_ENGINE.build_execution_plan(*_load_live_analytics_context())


@app.get("/api/analytics/calendar")
def get_macro_calendar_endpoint():
    """Read-only Tier-1 Macro Economic Calendar Shield status (ENH_47 / ENH_259)."""
    return get_macro_calendar_status(now_ny=agent_framework.ny_now())


@app.get("/api/chart_holdings")
def get_chart_holdings():
    """Read-only holdings (with break-even and stop), watchlist and Council fib levels for the local Quant Terminal."""
    context = _load_live_analytics_context()
    positions = ANALYTICS_ENGINE.evaluate(*context)["positions"]
    stop_audit = ANALYTICS_ENGINE.build_execution_plan(*context)["trailing_stop_audit"]
    return DecimalJSONResponse({
        "holdings": chart_terminal.holdings_for_charts(positions, stop_audit),
        "watchlist": chart_terminal.watchlist_for_charts(get_watch_list()),
        "fib": chart_terminal.fib_levels_for_charts(context[0].get("tickers") or []),
    })


class NordeaLevel(BaseModel):
    level: int = Field(ge=1, le=4)


@app.get("/api/target_check")
def get_target_check():
    return {"last_result": target_tuner.last_result()}


@app.get("/api/nordea_level")
def get_nordea_level():
    return {"level": broker_fees.get_level()}


@app.post("/api/nordea_level")
def set_nordea_level(req: NordeaLevel):
    broker_fees.set_level(req.level)
    return {"level": req.level}


@app.post("/api/chart_terminal/open")
def open_chart_terminal():
    """Starts the local Quant Terminal if needed and returns its address (static/open_charts.html)."""
    try:
        return {"url": chart_terminal.ensure_running()}
    except chart_terminal.ChartTerminalError as exc:
        framework.log(f"[System Warning] {exc}")
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)


@app.get("/api/analytics/bond_stress")
def get_bond_stress_endpoint():
    """Read-only Rates + Credit Stress signal (10Y yield vs High Yield spread, FRED). Informational only."""
    return bond_stress.get_status()


def _current_held_and_watched_tickers(ssot_override: Any = None):
    """Read-only extractor for active held (shares > 0) and watched ticker lists."""
    ssot_src = ssot_override
    if not isinstance(ssot_src, collections.abc.Mapping):
        try:
            ssot_src = get_persistence_service().get_ssot_data()
        except Exception:
            ssot_src = {}
    ms = ssot_src.get("mutable_state", ssot_src) if isinstance(ssot_src, collections.abc.Mapping) else {}
    if not isinstance(ms, collections.abc.Mapping):
        ms = {}
    held: List[str] = []
    for row in (ms.get("portfolio_snapshot") or []):
        if not isinstance(row, collections.abc.Mapping):
            continue
        sym = str(row.get("ticker") or "").strip().upper()
        if not sym:
            continue
        try:
            shares = Decimal(str(row.get("shares") or "0"))
        except Exception:
            continue
        if shares > Decimal("0") and sym not in held:
            held.append(sym)
    watched: List[str] = []
    for raw in (ms.get("watched_tickers") or []):
        sym = str(raw or "").strip().upper()
        if sym and sym not in watched and sym not in held:
            watched.append(sym)
    return held, watched


_rot_perf_cache_lock = threading.Lock()
_rot_perf_cache: Optional[tuple[int, str, Dict[str, Any]]] = None


def _enrich_sector_rotation_status(status: Dict[str, Any]) -> Dict[str, Any]:
    """Attach cached cache-only 5D alert performance breakdown and pending tuning cards."""
    global _rot_perf_cache
    try:
        raw_log = get_persistence_service().get_decision_log()
        decision_log = raw_log if isinstance(raw_log, list) else []
    except Exception:
        decision_log = []
    latest_ts = ""
    if decision_log:
        last_row = decision_log[-1] if isinstance(decision_log[-1], dict) else {}
        first_row = decision_log[0] if isinstance(decision_log[0], dict) else {}
        latest_ts = f"{first_row.get('timestamp') or first_row.get('date') or ''}|{last_row.get('timestamp') or last_row.get('date') or ''}"
    cache_key = (len(decision_log), latest_ts)
    perf: Optional[Dict[str, Any]] = None
    with _rot_perf_cache_lock:
        if _rot_perf_cache is not None and _rot_perf_cache[0] == cache_key[0] and _rot_perf_cache[1] == cache_key[1]:
            perf = _rot_perf_cache[2]
    if perf is None:
        try:
            perf = summarize_rotation_alert_backtest(decision_log, cache_only=True)
        except Exception:
            perf = {
                "total_logged": 0, "evaluated_count": 0, "pending_count": 0,
                "hit_rate_pct": None, "false_alarm_rate_pct": None, "avg_vs_spy_5d_pct": None,
                "by_signal": {}, "recent_entries": [],
            }
        with _rot_perf_cache_lock:
            _rot_perf_cache = (cache_key[0], cache_key[1], perf)
    try:
        pending_rot = [
            p for p in IMPROVEMENT_STORE.list(status="pending")
            if p.get("kind") == "rotation_tuning"
        ]
    except Exception:
        pending_rot = []
    return {
        **status,
        "alert_performance": perf,
        "pending_tuning_proposals": pending_rot,
    }


@app.get("/api/analytics/sector_rotation")
def get_sector_rotation_endpoint():
    """Read-only Sector Rotation strength & early-warning monitor (SPY + 11 GICS + 4 thematic ETFs)."""
    held, watched = _current_held_and_watched_tickers()
    return _enrich_sector_rotation_status(
        sector_rotation.get_status(held_tickers=held, watchlist_tickers=watched)
    )


@app.post("/api/analytics/sector_rotation/refresh")
def refresh_sector_rotation_endpoint():
    """On-demand sector rotation refresh (30s cooldown against spam). Advisory only."""
    held, watched = _current_held_and_watched_tickers()
    sector_rotation.refresh(
        force=False,
        held_tickers=held,
        watchlist_tickers=watched,
        alert_sink=ALERT_MONITOR.record_external_event,
        log=framework.log,
    )
    status = _enrich_sector_rotation_status(
        sector_rotation.get_status(held_tickers=held, watchlist_tickers=watched)
    )
    return {**status, "alerts": ALERT_MONITOR.get_dashboard_payload()}


@app.post("/api/analytics/sector_rotation/thresholds/reset")
def reset_sector_rotation_thresholds_endpoint():
    """Owner-triggered reset of sector-rotation alert thresholds back to factory defaults."""
    if is_agent_caller():
        raise PermissionError("Only the owner can reset sector rotation thresholds.")
    sector_rotation.reset_thresholds(source="owner_dashboard_reset")
    try:
        IMPROVEMENT_STORE.discard_pending_rotation_tuning(reason="superseded")
    except Exception as e:
        framework.log(f"[System Warning] Could not clear pending rotation tuning proposals: {redact_secrets(str(e))}")
    held, watched = _current_held_and_watched_tickers()
    enriched = _enrich_sector_rotation_status(
        sector_rotation.get_status(held_tickers=held, watchlist_tickers=watched)
    )
    framework.log("[System] Sector rotation thresholds reset to defaults by owner.")
    return {"status": "success", **enriched}


try:
    from broker_fees import DEFAULT_US_FRICTION_HURDLE_PCT as _DEFAULT_US_FRICTION_HURDLE_PCT
except ImportError:
    from python.broker_fees import DEFAULT_US_FRICTION_HURDLE_PCT as _DEFAULT_US_FRICTION_HURDLE_PCT


class QuantInvestigationRequest(BaseModel):
    study_type: str
    ticker: str
    lookback_days: int = 60
    friction_pct: float = _DEFAULT_US_FRICTION_HURDLE_PCT
    entry_time_et: str = "15:55"
    exit_cutoff_et: str = "10:30"
    stop_loss_pct: Optional[float] = None
    compute_target: str = "local"
    bootstrap_paths: int = 2000


@app.post("/api/analytics/investigate")
def run_quant_investigation_endpoint(req: QuantInvestigationRequest):
    """Read-only parameterized quantitative backtest/study (local or Colab offload)."""
    try:
        try:
            from quant_investigations import run_investigation
        except ImportError:
            from python.quant_investigations import run_investigation

        return run_investigation(
            study_type=req.study_type,
            ticker=req.ticker,
            lookback_days=req.lookback_days,
            friction_pct=req.friction_pct,
            entry_time_et=req.entry_time_et,
            exit_cutoff_et=req.exit_cutoff_et,
            stop_loss_pct=req.stop_loss_pct,
            compute_target=req.compute_target,
            bootstrap_paths=req.bootstrap_paths,
        )
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as exc:
        framework.log(f"[Error] Quantitative investigation failed: {redact_secrets(str(exc))}")
        return JSONResponse({"status": "error", "detail": "Failed to run quantitative investigation"}, status_code=500)


@app.get("/api/analytics/peak/{ticker}")
def get_daily_peak_prediction(ticker: str):
    """Read-only 60d empirical RTH peak timing & intraday exhaustion predictor."""
    sym = str(ticker or "").strip().upper()
    live_state, _ssot, _fx, ny_dt = _load_live_analytics_context()
    tickers = live_state.get("tickers", []) if isinstance(live_state, collections.abc.Mapping) else []
    live_row = next(
        (
            t for t in tickers
            if isinstance(t, collections.abc.Mapping) and str(t.get("ticker") or "").strip().upper() == sym
        ),
        None,
    )
    tracker = ANALYTICS_ENGINE._get_tracker_snapshot(sym)
    eff_market_status = str(live_state.get("status") or "").strip().upper() if isinstance(live_state, collections.abc.Mapping) else None
    return predict_daily_peak(sym, live_row=live_row, tracker=tracker, ny_dt=ny_dt, market_status=eff_market_status or None)


@app.get("/api/analytics/buyback/{ticker}")
def get_buyback_checklist(ticker: str):
    """Read-only checklist for buying a sold stock back later the same day."""
    try:
        return buyback_check.buyback_checklist(ticker)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/calibration/export")
def export_colab_calibration_endpoint():
    """Exports zero-secret quant telemetry and history bundle for offline Google Colab analysis."""
    bundle = export_colab_bundle(service=get_persistence_service())
    return JSONResponse(
        content=bundle,
        headers={"Content-Disposition": 'attachment; filename="gem_colab_export.json"'},
    )


@app.post("/api/calibration/import")
async def import_colab_calibration_endpoint(req: Request):
    """Fail-closed import of schema-validated Google Colab calibration JSON into cache/."""
    try:
        payload = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
    try:
        summary = import_colab_calibration(payload)
        framework.log(f"[Colab Calibration] Imported priors for {len(summary.get('tickers_calibrated', []))} ticker(s).")
        return summary
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as exc:
        framework.log(f"[Colab Calibration] Import failed: {redact_secrets(str(exc))}")
        return JSONResponse({"status": "error", "detail": "Failed to import calibration."}, status_code=500)


@app.get("/api/calibration/status")
def get_colab_calibration_status_endpoint():
    """Returns currently loaded offline Colab calibration metadata."""
    return get_calibration_status()


@app.get("/api/colab/status")
def get_colab_mcp_status_endpoint():
    """Returns Google Colab MCP transport readiness, active/recent jobs, and v2 artifact status."""
    status = get_colab_job_manager().get_status()
    status["vanna_auto_refresh"] = get_vanna_scheduler().status()
    return status


@app.post("/api/colab/jobs/run_all")
async def launch_all_colab_mcp_jobs_endpoint(req: Request):
    """Launches the sequential Colab MCP research pipeline across all workers with progress tracking."""
    raw_body = await req.body()
    if not raw_body or not raw_body.strip():
        body: Dict[str, Any] = {}
    else:
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
        if not isinstance(body, dict):
            return JSONResponse({"status": "error", "detail": "Request body must be a JSON object."}, status_code=422)

    unknown_keys = set(body.keys()) - {"only_stale", "job_types", "use_llm", "retry_failed_only"}
    if unknown_keys:
        return JSONResponse(
            {"status": "error", "detail": f"Unknown request key(s): {sorted(unknown_keys)}"},
            status_code=422,
        )

    only_stale = body.get("only_stale", False)
    if not isinstance(only_stale, bool):
        return JSONResponse({"status": "error", "detail": "only_stale must be a boolean."}, status_code=422)
    retry_failed_only = body.get("retry_failed_only", False)
    if not isinstance(retry_failed_only, bool):
        return JSONResponse({"status": "error", "detail": "retry_failed_only must be a boolean."}, status_code=422)
    job_types = body.get("job_types")
    if job_types is not None and not isinstance(job_types, list):
        return JSONResponse({"status": "error", "detail": "job_types must be a list of strings."}, status_code=422)
    use_llm = body.get("use_llm", True)
    if not isinstance(use_llm, bool):
        return JSONResponse({"status": "error", "detail": "use_llm must be a boolean."}, status_code=422)

    options_by_job = {"sec_nlp": {"use_llm": use_llm}}
    try:
        pipeline = await asyncio.to_thread(
            get_colab_job_manager().run_pipeline,
            job_types=job_types,
            only_stale=only_stale,
            retry_failed_only=retry_failed_only,
            trigger="manual",
            options_by_job=options_by_job,
        )
        framework.log(f"[Colab MCP] Pipeline state={pipeline.get('state')} ({pipeline.get('step_label')}).")
        return JSONResponse(content=pipeline, status_code=202)
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as exc:
        framework.log(f"[Colab MCP] Pipeline launch failed: {redact_secrets(str(exc))}")
        return JSONResponse({"status": "error", "detail": "Failed to launch Colab pipeline."}, status_code=500)


@app.post("/api/colab/schedule")
async def update_colab_schedule_endpoint(req: Request):
    """Updates and persists the Owner's Mon-Fri ET intraday Colab auto-refresh schedule."""
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Request body must be a JSON object."}, status_code=422)
    unknown = set(body.keys()) - {"enabled", "jobs"}
    if unknown:
        return JSONResponse({"status": "error", "detail": f"Unknown key(s): {sorted(unknown)}"}, status_code=422)
    try:
        sched = get_colab_job_manager().update_schedule(
            enabled=body.get("enabled"),
            jobs=body.get("jobs"),
        )
        framework.log(
            f"[Colab Schedule] Updated: enabled={sched.get('enabled')}, jobs={sched.get('jobs')} "
            f"(next: {sched.get('next_slot_et')})."
        )
        return {"status": "success", "schedule": sched}
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)


@app.post("/api/colab/jobs/{job_type}")
async def launch_colab_mcp_job_endpoint(job_type: str, req: Request):
    """Launches a single-flight background Google Colab MCP quant job."""
    raw_body = await req.body()
    if not raw_body or not raw_body.strip():
        body: Dict[str, Any] = {}
    else:
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
        if not isinstance(body, dict):
            return JSONResponse({"status": "error", "detail": "Request body must be a JSON object."}, status_code=422)

    unknown_keys = set(body.keys()) - {"options", "mode"}
    if unknown_keys:
        return JSONResponse(
            {"status": "error", "detail": f"Unknown request key(s): {sorted(unknown_keys)}"},
            status_code=422,
        )

    norm_type = str(job_type or "").strip().lower()
    try:
        record = await asyncio.to_thread(
            get_colab_job_manager().submit_job,
            norm_type,
            options=body.get("options"),
            mode=body.get("mode"),
        )
        framework.log(f"[Colab MCP] Queued {norm_type} job {record['job_id']} (mode={record['mode']}).")
        return JSONResponse(content=record, status_code=202)
    except ColabJobConflictError as ce:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ce))}, status_code=409)
    except ValueError as ve:
        status_code = 400 if "Unknown Colab job_type" in str(ve) else 422
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=status_code)
    except Exception as exc:
        framework.log(f"[Colab MCP] Job launch failed: {redact_secrets(str(exc))}")
        return JSONResponse({"status": "error", "detail": "Failed to launch Colab job."}, status_code=500)


@app.get("/api/colab/jobs/{job_id}")
def get_colab_mcp_job_endpoint(job_id: str):
    """Returns status and progress of a previously queued Colab MCP job."""
    record = get_colab_job_manager().get_job(job_id)
    if record is None:
        return JSONResponse({"status": "error", "detail": f"Unknown Colab job_id: {job_id}"}, status_code=404)
    return record


@app.get("/api/colab/artifacts/{artifact_type}")
def get_colab_mcp_artifact_endpoint(artifact_type: str):
    """Returns read-only Schema v2.0 cached Colab quant artifact and freshness metadata."""
    norm_type = str(artifact_type or "").strip().lower()
    if norm_type not in ARTIFACT_REGISTRY:
        return JSONResponse({"status": "error", "detail": f"Unknown Colab artifact type: {artifact_type}"}, status_code=404)
    status = get_artifact_status(norm_type)
    data = load_colab_artifact(norm_type)
    return {
        "artifact_type": norm_type,
        "loaded": bool(data),
        "freshness": status["freshness"],
        "data": data,
    }


@app.post("/api/colab/artifacts/{artifact_type}/import")
async def import_colab_mcp_artifact_endpoint(artifact_type: str, req: Request):
    """Fail-closed offline JSON import fallback for Schema v2.0 Colab artifacts."""
    norm_type = str(artifact_type or "").strip().lower()
    if norm_type not in ARTIFACT_REGISTRY:
        return JSONResponse({"status": "error", "detail": f"Unknown Colab artifact type: {artifact_type}"}, status_code=404)
    try:
        payload = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
    try:
        summary = import_colab_artifact(norm_type, payload)
        framework.log(f"[Colab MCP] Imported offline {norm_type} artifact ({summary['item_count']} item(s)).")
        return summary
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": redact_secrets(str(ve))}, status_code=422)
    except Exception as exc:
        framework.log(f"[Colab MCP] Artifact import failed: {redact_secrets(str(exc))}")
        return JSONResponse({"status": "error", "detail": "Failed to import Colab artifact."}, status_code=500)


@app.post("/api/sec_risk/{ticker}/dismiss")
async def dismiss_sec_filing_risk(ticker: str, req: Request):
    """Owner dismissal of an out-of-context filing-risk flag. Annotation only: the raw score is kept."""
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body."}, status_code=422)
    try:
        sym = sec_risk_overrides.normalize_ticker(ticker)
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": str(ve)}, status_code=422)
    data = load_colab_artifact("sec_nlp")
    tickers = data.get("tickers") if isinstance(data, dict) else None
    if not isinstance(tickers, dict) or sym not in tickers:
        return JSONResponse({"status": "error", "detail": f"No filing risk is loaded for {sym}."}, status_code=404)
    try:
        entry = tickers.get(sym) if isinstance(tickers.get(sym), dict) else {}
        record = sec_risk_overrides.dismiss(
            sym,
            (body or {}).get("reason") if isinstance(body, dict) else None,
            data.get("generated_at_utc"),
            filing_ids=entry.get("filing_ids"),
        )
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": str(ve)}, status_code=422)
    framework.log(f"[SEC Risk] Owner dismissed {sym} filing risk: {record['reason']}")
    return {"status": "success", "dismissal": record}


@app.delete("/api/sec_risk/{ticker}/dismiss")
def restore_sec_filing_risk(ticker: str):
    try:
        removed = sec_risk_overrides.restore(ticker)
    except ValueError as ve:
        return JSONResponse({"status": "error", "detail": str(ve)}, status_code=422)
    if not removed:
        return JSONResponse({"status": "error", "detail": "No dismissal found for this ticker."}, status_code=404)
    framework.log(f"[SEC Risk] Owner restored {str(ticker).strip().upper()} filing risk.")
    return {"status": "success"}


@app.get("/api/system_logs")
async def system_logs_endpoint():
    """SSE endpoint to stream system logs to each connected dashboard tab independently."""
    global main_loop
    main_loop = asyncio.get_running_loop()
    queue = subscribe_log_queue()

    async def event_generator():
        try:
            while True:
                log_msg = await queue.get()
                lines = str(log_msg).splitlines() or [""]
                yield "".join(f"data: {ln}\n" for ln in lines) + "\n"
        finally:
            unsubscribe_log_queue(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@app.middleware("http")
async def set_static_html_no_cache(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith(".html"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif "v" in request.query_params and path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "public, max-age=86400"
    return response


# --- MOUNT STATIC AND RUN ---
def _render_static_html_with_session_token(filename: str) -> HTMLResponse:
    """Serve a dashboard HTML page with the per-process local session token meta tag injected."""
    import fetch_stocks

    static_dir = os.path.abspath(os.path.join(_REPO_ROOT, "static"))
    target = os.path.abspath(os.path.join(static_dir, filename))
    if not target.startswith(static_dir + os.sep) or not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="Not found")
    with open(target, "r", encoding="utf-8") as fh:
        raw_html = fh.read()
    token_attr = html.escape(fetch_stocks.get_local_session_token(), quote=True)
    meta_tag = f'<meta name="gem-session-token" content="{token_attr}">'
    injected, count = re.subn(
        r"<head\b[^>]*>",
        lambda m: f"{m.group(0)}\n    {meta_tag}",
        raw_html,
        count=1,
        flags=re.IGNORECASE,
    )
    if count == 0:
        injected = f"{meta_tag}\n{raw_html}"
    return HTMLResponse(content=injected, headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def serve_dashboard_index() -> HTMLResponse:
    return _render_static_html_with_session_token("index.html")


@app.get("/open_charts.html", include_in_schema=False)
def serve_open_charts_html() -> HTMLResponse:
    return _render_static_html_with_session_token("open_charts.html")


def main() -> int:
    agent_framework.enable_handshake_file_logging()
    if not os.path.exists("static"):
        os.makedirs("static")
    app.mount("/", StaticFiles(directory="static", html=True), name="static")
    
    # Prioritize Antigravity sidecar port if provided, otherwise auto-select starting from 8000
    import socket
    sidecar_port_env = os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT")
    if sidecar_port_env:
        try:
            port = int(sidecar_port_env)
        except ValueError:
            port = 8000
    else:
        port = 8000
        while True:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                    break  # Port is available
                except OSError:
                    port += 1

    import fetch_stocks
    fetch_stocks.register_bound_local_port(port)
    print(f"Starting Web Server on http://localhost:{port}")
    
    # Start the background data daemon once
    tools.start_market_daemon(suppress_daemon_stdout=False)

    # Live EUR/USD rate (refreshes every 5 minutes; replaces the former hardcoded 1.08)
    fx_rates.start_background_refresher(log=framework.log)

    # Rates + Credit Stress (FRED 10Y yield vs HY spread; refreshes every 6 hours, dashboard-only)
    bond_stress.start_background_refresher(log=framework.log)

    # Register alert event logger BEFORE starting background feeds that emit alerts.
    ALERT_MONITOR.set_event_logger(_log_alert_event)

    # Sector Rotation & Early Warning (Yahoo daily ETF bars; refreshes every 15 min OPEN / 2h CLOSED, advisory-only)
    sector_rotation.start_background_refresher(
        portfolio_provider=_current_held_and_watched_tickers,
        alert_sink=ALERT_MONITOR.record_external_event,
        log=framework.log,
    )

    # Alerts that fire in Quant Terminal join the dashboard's alert feed.
    chart_terminal.start_alert_feed(ALERT_MONITOR.record_external_event, log=framework.log)

    # Daily record of stock borrowing costs, kept for testing squeeze signals later.
    borrow_fees.start(log=framework.log)

    # After each close: check the peak targets and suggest better ones for the Owner to approve.
    target_tuner.start(
        lambda: [p["ticker"] for p in ANALYTICS_ENGINE.evaluate(*_load_live_analytics_context())["positions"]],
        IMPROVEMENT_STORE,
        lambda tickers, day: ALERT_MONITOR.record_external_event(
            source="target_tuner", dedupe_key=day.isoformat(), label="Target check",
            message=f"New peak target suggestions for {', '.join(tickers)}. Open Ask AI Council to approve or discard them.",
        ),
        log=framework.log,
    )

    # Post-close (16:30 ET Mon-Fri) automated Daily Review: stages proposals for Owner approval only.
    daily_review.start(
        _execute_review_turn,
        has_evidence_fn=_has_daily_review_evidence,
        notify=_notify_daily_review_ready,
        log=framework.log,
    )

    try:
        import fetch_stocks
        ALERT_SENTINEL.set_snapshot_provider(fetch_stocks.get_global_state_snapshot)
        ALERT_SENTINEL.set_log_callback(framework.log)
        ALERT_SENTINEL.start()
        # Opt-in news poller: the thread idles until enabled from the Alerts view.
        NEWS_ALERT_MONITOR.set_log_callback(framework.log)
        NEWS_ALERT_MONITOR.start()
        # Cloud sync daemon removed — GDrive Decoupling Guardrail (ANTIGRAVITY v11.03)
    except Exception as e:
        print(f"Failed to start alert monitors: {e}")

    try:
        mgr = get_colab_job_manager()
        pipe = mgr.maybe_start_startup_pipeline()
        framework.log(f"[Colab MCP] Startup pipeline: {pipe.get('state')} — {pipe.get('step_label')}")
        mgr.start_session_scheduler(log=framework.log)
    except Exception as e:
        framework.log(f"[Colab MCP] Startup pipeline skipped: {redact_secrets(str(e))}")

    # Rolling delete: decision_log rows older than DECISION_LOG_RETENTION_DAYS (default 90; 0 disables),
    # pruned at startup and then every 24 h.
    try:
        retention_days = _decision_log_retention_days()
        if retention_days > 0:
            _start_decision_log_retention(retention_days)
            framework.log(f"[System] Decision log retention: rows older than {retention_days} days are deleted daily.")
        else:
            framework.log("[System] Decision log retention disabled (DECISION_LOG_RETENTION_DAYS=0).")
    except Exception as e:
        framework.log(f"[System Warning] Decision log retention not started: {redact_secrets(str(e))}")

    # Local vanna / vol-surface: chains every 15 min + live-spot recompute every 60 s while open (VANNA_AUTO_REFRESH=0 disables).
    try:
        if auto_refresh_enabled():
            get_vanna_scheduler(log=framework.log).start()
            framework.log("[Vanna] Auto-refresh started: option chains every 15 min, live recompute every 60 s during market hours.")
    except Exception as e:
        framework.log(f"[Vanna] Auto-refresh scheduler not started: {redact_secrets(str(e))}")

    # Conversations left by a stopped or crashed GEM process hold portfolio data: delete them now.
    left = agent_framework.AGY_CONVERSATION_JANITOR.sweep_leftovers(getattr(framework.antigravity_runner, "agy_path", None))
    if left:
        framework.log(f"[System] Deleting {left} leftover AI conversation(s) from an earlier run.")

    try:
        uvicorn.run(app, host="127.0.0.1", port=port)
        return 0
    except Exception as e:
        print(f"CRITICAL: Web Server exited with error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
