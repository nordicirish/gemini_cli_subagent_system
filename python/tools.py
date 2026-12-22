import os
import sys
import json
import asyncio
import threading
import time
from decimal import Decimal
from typing import Any, Dict, Optional

from audit_logger import redact_secrets

from atomic_io import (
    atomic_write_json,
    atomic_read_json,
    atomic_update_json,
    atomic_write_text,
)
from tool_registry import (
    GLOBAL_TOOL_REGISTRY,
    ALL_VALID_ROLES,
    TRUSTED_SYSTEM_ROLES,
    authorize_financial_mutation,
    get_active_caller_role,
)
from portfolio_proposals import PROPOSAL_STORE
from improvement_proposals import IMPROVEMENT_STORE, is_agent_caller, lesson_items_from_payload

try:
    from persistence import get_persistence_service, PersistenceError, PersistenceValidationError, strip_ssot_history
    from colab_calibration import (
        ARTIFACT_REGISTRY,
        get_all_colab_artifacts_status,
        get_artifact_status,
        load_colab_artifact,
    )
    from sec_risk_overrides import annotate_sec_nlp_tickers
    from broker_fees import DEFAULT_US_FRICTION_HURDLE_PCT
except ImportError:
    from python.persistence import get_persistence_service, PersistenceError, PersistenceValidationError, strip_ssot_history
    from python.colab_calibration import (
        ARTIFACT_REGISTRY,
        get_all_colab_artifacts_status,
        get_artifact_status,
        load_colab_artifact,
    )
    from python.sec_risk_overrides import annotate_sec_nlp_tickers
    from python.broker_fees import DEFAULT_US_FRICTION_HURDLE_PCT

# We import from the existing fetch_stocks to leverage its battle-tested logic
from fetch_stocks import handle_paste, run_daemon
import fetch_stocks


# Suppress stdout specifically for the daemon thread
class ThreadAwareStdout:
    def __init__(self, original_stdout):
        self.original_stdout = original_stdout
        self.daemon_thread_id = None

    def write(self, data):
        if self.daemon_thread_id and threading.get_ident() == self.daemon_thread_id:
            return len(data)  # suppress
        try:
            return self.original_stdout.write(data)
        except UnicodeEncodeError:
            # Fallback for Windows terminals that don't support emojis
            return self.original_stdout.write(
                data.encode("ascii", "replace").decode("ascii")
            )

    def flush(self):
        if self.daemon_thread_id and threading.get_ident() == self.daemon_thread_id:
            return
        self.original_stdout.flush()

    def __getattr__(self, name):
        return getattr(self.original_stdout, name)


_daemon_start_lock = threading.Lock()
daemon_thread = None


def start_market_daemon(suppress_daemon_stdout: bool = False):
    """Idempotently starts the background market data daemon thread once per process."""
    global daemon_thread
    with _daemon_start_lock:
        if daemon_thread is not None and daemon_thread.is_alive():
            return daemon_thread
        if suppress_daemon_stdout and not isinstance(sys.stdout, ThreadAwareStdout):
            sys.stdout = ThreadAwareStdout(sys.stdout)
        daemon_thread = threading.Thread(target=run_daemon, daemon=True, name="MarketDataDaemon")
        daemon_thread.start()
        if isinstance(sys.stdout, ThreadAwareStdout):
            sys.stdout.daemon_thread_id = daemon_thread.ident
        return daemon_thread


# A mock request to satisfy FastAPI's Request object in handle_paste
class MockRequest:
    def __init__(self, json_data):
        self._json_data = json_data

    async def json(self):
        return self._json_data


def read_ssot() -> str:
    """Reads the current Single Source of Truth (SSoT) state (excluding bulky decision_log/trade_lessons history)."""
    try:
        service = get_persistence_service()
        data = strip_ssot_history(service.get_ssot_data())
        return json.dumps(data, separators=(",", ":"), default=str)
    except Exception as e:
        return f"Error reading SSoT: {str(e)}"


def update_ssot(payload_json: str) -> str:
    """
    Proposes an EXECUTION_PAYLOAD (JSON string) as a portfolio change. Position and cash
    changes are staged for owner approval and are NOT written until the owner applies them;
    tickers you omit are left unchanged, and a position closes only if you set its shares to 0.
    """
    authorize_financial_mutation(
        operation_name="update_ssot",
        target_resource="context/ssot.json",
        payload=payload_json,
    )

    # Agent-originated payloads are staged as owner-approved proposals, never written directly.
    caller_role = get_active_caller_role()
    if caller_role not in TRUSTED_SYSTEM_ROLES:
        outcome = PROPOSAL_STORE.submit(payload_json, source_role=caller_role)
        if outcome.get("status") == "pending":
            proposal = outcome["proposal"]
            return (
                f"Portfolio change proposal {proposal['proposal_id']} staged for owner approval "
                f"({proposal['summary']}). It has NOT been applied; the owner reviews and applies it in the dashboard."
            )
        return "Payload recorded. It contained no portfolio or cash changes."

    if isinstance(payload_json, str):
        try:
            payload_data = json.loads(payload_json, parse_float=Decimal)
        except json.JSONDecodeError as jde:
            raise PersistenceValidationError(
                f"Invalid JSON format provided to update_ssot: {jde}"
            ) from jde
        if not isinstance(payload_data, dict):
            raise PersistenceValidationError("payload_json must resolve to a JSON object.")
    elif isinstance(payload_json, dict):
        payload_data = payload_json
    else:
        raise PersistenceValidationError("payload_json must be a JSON string or dict.")

    service = get_persistence_service()
    res = service.update_ssot_payload(payload_data)

    if not isinstance(res, dict) or res.get("status") != "success":
        msg = res.get("message", "Update failed") if isinstance(res, dict) else "Update failed"
        raise PersistenceError(f"Error updating SSoT: {msg}")

    return "SSoT updated successfully."


def read_trade_lessons() -> str:
    """Reads the historical trade lessons."""
    try:
        service = get_persistence_service()
        data = service.get_trade_lessons()
        return json.dumps(data, indent=2)
    except Exception as e:
        return f"Error reading trade lessons: {str(e)}"


def update_trade_lessons(lessons_json: str) -> str:
    """
    Appends or updates the trade_lessons.json file with new insights.
    Enforces financial-state mutation authorization (R3) and full read-modify-write locking (R6).
    """
    authorize_financial_mutation(
        operation_name="update_trade_lessons",
        target_resource="context/trade_lessons.json",
        payload=lessons_json,
    )

    if isinstance(lessons_json, str):
        try:
            parsed_lessons = json.loads(lessons_json, parse_float=Decimal)
        except json.JSONDecodeError as jde:
            raise PersistenceValidationError(f"Invalid trade lessons JSON: {jde}") from jde
        if not isinstance(parsed_lessons, (list, dict)):
            raise PersistenceValidationError("lessons_json must resolve to a JSON list or object.")
    else:
        parsed_lessons = lessons_json

    if is_agent_caller():
        # Agents propose; the owner approves. Nothing reaches trade_lessons until Apply is clicked.
        items = lesson_items_from_payload(parsed_lessons)
        if not items:
            raise PersistenceValidationError("lessons_json contained no lesson text to propose.")
        role = get_active_caller_role()
        staged = [IMPROVEMENT_STORE.stage_lesson(i["text"], i["ticker"], source=role) for i in items]
        ids = ", ".join(s["id"] for s in staged)
        return (
            f"Staged {len(staged)} trade lesson(s) for owner approval ({ids}). "
            "They are NOT saved yet; the owner applies or discards them in the dashboard."
        )

    service = get_persistence_service()
    service.save_trade_lessons(parsed_lessons)
    return "Trade lessons updated successfully."


def read_decision_log(limit: int = 10) -> str:
    """Reads the recent ledger of Council decisions (defaults to the latest 10 entries; limit<=0 returns all)."""
    try:
        service = get_persistence_service()
        data = service.get_decision_log()
        if isinstance(data, list) and isinstance(limit, int) and limit > 0:
            data = data[-limit:]
        return json.dumps(data, separators=(",", ":"), default=str)
    except Exception as e:
        return f"Error reading decision log: {str(e)}"


def search_trade_memory(query: str, ticker: str = "", top_k: int = 5) -> str:
    """
    Local semantic search over trade lessons and past Council decisions (e.g. "last time NVDA was
    overheated near HOD"). Returns at most ~3,000 chars of the best-matching lessons/decisions with
    rule codes, dates and tickers. A past decision's `outcome` says whether it was right against SPY
    over the next five sessions. Strictly read-only and 100% local (nothing leaves this machine).
    """
    try:
        try:
            from lesson_memory import search_trade_memory as _search
        except ImportError:
            from python.lesson_memory import search_trade_memory as _search
        res = _search(str(query or ""), ticker=(str(ticker).strip() or None) if ticker else None, top_k=top_k)
        return json.dumps(res, separators=(",", ":"), ensure_ascii=False, default=str)
    except Exception as e:
        return json.dumps({"status": "error", "error": f"Error searching trade memory: {str(e)[:200]}", "results": []})


def lookup_rule(rule_id: str) -> str:
    """
    Returns the verbatim text of one trading rule by its registry ID (e.g. MANDATE_48, ENH_117,
    L-251, A-3). The prompt carries only the core rules; use this to read any rule listed in the
    registries at the top of rules.md whose full text lives in rules_reference.md. Read-only, local,
    bounded to ~4,000 characters.
    """
    try:
        try:
            from rule_lookup import lookup_rule as _lookup
        except ImportError:
            from python.rule_lookup import lookup_rule as _lookup
        return _lookup(str(rule_id or ""))
    except Exception as e:
        return f"[lookup_rule] Error reading rules: {str(e)[:200]}"


def intercept_and_log_decision(data_input) -> None:
    """
    Parses and intercepts decisions and council debates from incoming data
    and appends them to decision_log.json under an atomic read-modify-write lock (R3 & R6).
    """
    authorize_financial_mutation(
        operation_name="update_decision_log",
        target_resource="context/decision_log.json",
        payload=data_input,
    )

    import re
    import datetime

    parsed_payloads = []

    if isinstance(data_input, dict):
        parsed_payloads.append(data_input)
    elif isinstance(data_input, str):
        json_blocks = re.findall(
            r"```json\s*(.*?)\s*```", data_input, re.DOTALL | re.IGNORECASE
        )
        if not json_blocks:
            json_blocks = re.findall(
                r"```\s*(.*?)\s*```", data_input, re.DOTALL | re.IGNORECASE
            )

        for block in json_blocks:
            try:
                block_clean = block.strip()
                if block_clean.startswith("{") or block_clean.startswith("["):
                    parsed_payloads.append(json.loads(block_clean, parse_float=Decimal))
            except Exception:
                pass

        if not parsed_payloads:
            try:
                start_idx = data_input.find("{")
                end_idx = data_input.rfind("}")
                if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                    parsed_payloads.append(
                        json.loads(data_input[start_idx : end_idx + 1], parse_float=Decimal)
                    )
            except Exception:
                pass
    else:
        return

    if not parsed_payloads:
        return

    def find_key_recursive(data, target_key):
        if not isinstance(data, dict):
            if isinstance(data, list):
                for item in data:
                    res = find_key_recursive(item, target_key)
                    if res is not None:
                        return res
            return None
        if target_key in data:
            return data[target_key]
        for k in (
            "EXECUTION_PAYLOAD",
            "mutable_state",
            "state_context",
            "payload",
            "post_execution_state",
        ):
            if k in data:
                res = find_key_recursive(data[k], target_key)
                if res is not None:
                    return res
        for val in data.values():
            if isinstance(val, (dict, list)):
                res = find_key_recursive(val, target_key)
                if res is not None:
                    return res
        return None

    for payload in parsed_payloads:
        incoming_portfolio = find_key_recursive(payload, "portfolio_snapshot")
        if incoming_portfolio and isinstance(incoming_portfolio, list):
            ts = (
                find_key_recursive(payload, "timestamp")
                or datetime.datetime.now(datetime.timezone.utc).isoformat()
            )
            trigger = (
                find_key_recursive(payload, "trigger_context") or "ROUTINE_OUTPUT"
            )

            market_context = {
                "regime": find_key_recursive(payload, "regime")
                or find_key_recursive(payload, "risk_regime"),
                "vix_guard": find_key_recursive(payload, "vix_guard"),
                "portfolio_value_eur": find_key_recursive(
                    payload, "portfolio_total_value_eur"
                )
                or find_key_recursive(payload, "total_liquidity_eur"),
                "unallocated_cash_eur": find_key_recursive(
                    payload, "unallocated_cash_eur"
                )
                or find_key_recursive(payload, "remaining_cash_eur"),
            }

            council_debate = find_key_recursive(payload, "council_debate")

            turn_log = {
                "timestamp": ts,
                "trigger_context": trigger,
                "market_context": market_context,
                "council_debate": council_debate,
                "decisions": [],
            }

            for item in incoming_portfolio:
                if isinstance(item, dict):
                    ticker = item.get("ticker")
                    trade_state = item.get("trade_state", item.get("action"))
                    scrutiny_audit = item.get("scrutiny_audit")
                    price = (
                        item.get("price")
                        or item.get("current_price")
                        or item.get("price_at_eval")
                    )

                    if ticker and (trade_state or scrutiny_audit):
                        turn_log["decisions"].append(
                            {
                                "ticker": ticker,
                                "timestamp": ts,
                                "trigger_context": trigger,
                                "price_at_eval": price,
                                "trade_state": trade_state,
                                "scrutiny_audit": scrutiny_audit,
                            }
                        )

            if turn_log["decisions"]:
                service = get_persistence_service()
                service.append_decision_log(turn_log)
                print(
                    f"[System] Decision Log Appended: {len(turn_log['decisions'])} decisions."
                )
                break


def update_rules(rules_md_content: str) -> str:
    """
    Updates the canonical gem_trading_rules/rules.md file.
    MANDATORY: Requires explicit human owner confirmation bound to this operation and content (Stage 1.1 R2 & R3).
    Agents cannot supply an approval token to self-authorize this call.
    """
    write_rule_file("rules.md", rules_md_content)
    return "Rules.md updated successfully."


def write_rule_file(file_name: str, content: str) -> None:
    """Writes one trading rules file; needs owner approval bound to that file and content. Not an agent tool."""
    if file_name not in ("rules.md", "rules_reference.md"):
        raise ValueError(f"Not a trading rules file: {file_name}")
    target_path = os.path.join("gem_trading_rules", file_name)
    authorize_financial_mutation(
        operation_name="update_rules",
        target_resource=target_path,
        payload=content,
        requires_owner_approval=True,
    )
    atomic_write_text(target_path, content)


def get_market_data() -> str:
    """
    Returns the latest live market data for all tickers and macro benchmarks.
    This fetches from the background daemon that continuously updates.
    Integrates authoritative persistence context, surfacing degradation status
    and SSoT state for parity with /api/data and /api/chat.
    """
    retries = 0
    while not fetch_stocks.GLOBAL_STATE and retries < 15:
        time.sleep(1)
        retries += 1

    state = getattr(fetch_stocks, "get_global_state_snapshot", lambda: fetch_stocks.GLOBAL_STATE)()
    if not state:
        return json.dumps(
            {"error": "Market data daemon is still initializing or failed."}
        )

    data_to_return = {
        "status": state.get("status"),
        "timestamp": state.get("timestamp"),
        "financial_state_valid": state.get("financial_state_valid", True),
        "tickers": state.get("tickers"),
    }
    if state.get("persistence_error"):
        data_to_return["persistence_error"] = state.get("persistence_error")
    if state.get("local_storage_state") is not None:
        data_to_return["ssot"] = strip_ssot_history(state.get("local_storage_state"))

    sanitizer = getattr(fetch_stocks, "sanitize_json_payload", None)
    if callable(sanitizer):
        payload = sanitizer(data_to_return)
    else:
        payload = data_to_return

    return json.dumps(payload, separators=(",", ":"), default=str)


def load_forensic_search_prompt(query: str) -> str:
    """Loads the forensic search prompt from prompts/forensic_search_prompt.txt and replaces the query placeholder."""
    prompt_path = "prompts/forensic_search_prompt.txt"
    template = ""
    if os.path.exists(prompt_path):
        try:
            with open(prompt_path, "r", encoding="utf-8") as f:
                template = f.read().strip()
        except Exception:
            pass
    if not template:
        template = "Search and summarize the following for financial forensic audit: {query}"
    return template.format(query=query)


_WEB_SEARCH_CACHE_TTL_SECONDS = 120.0
_WEB_SEARCH_CACHE_MAX_ENTRIES = 128
# The query is written by the model: capped so a search can carry a question, not a block of portfolio data.
WEB_SEARCH_QUERY_MAX_CHARS = 300
# Search results are untrusted web text handed back to the Council: capped to keep them a summary.
WEB_SEARCH_RESULT_MAX_CHARS = 8000
# New (uncached) searches one Council turn may start, so a misled model cannot leak small facts over many queries.
WEB_SEARCH_MAX_PER_TURN = 20  # a full News Scan needs ~13-15 (live run 2026-12-21)
_WEB_SEARCH_TURN_KEY = "_web_searches_started"


def _take_web_search_slot() -> bool:
    """Counts a new search against the active Council turn (set per chat turn by web_server and passed to
    worker threads with contextvars.copy_context); False once the turn's limit is used up. Called under
    _WEB_SEARCH_CACHE_LOCK. Searches outside a Council turn are not counted."""
    try:
        from agent_framework import get_active_council_context
    except ImportError:
        from python.agent_framework import get_active_council_context
    ctx = get_active_council_context()
    if not isinstance(ctx, dict):
        return True
    used = int(ctx.get(_WEB_SEARCH_TURN_KEY) or 0)
    if used >= WEB_SEARCH_MAX_PER_TURN:
        return False
    ctx[_WEB_SEARCH_TURN_KEY] = used + 1
    return True
_WEB_SEARCH_CACHE_LOCK = threading.Lock()
_WEB_SEARCH_CACHE: Dict[str, tuple] = {}
_WEB_SEARCH_INFLIGHT: Dict[str, threading.Event] = {}


def perform_web_forensic_search(query: str) -> str:
    """
    Performs a live web search to fetch current market filings (424B, S-3),
    news catalysts, or structural data. Deduplicates identical concurrent/recent
    queries within a 120s TTL and respects active turn cancellation.

    Runs on agy's gem-news agent (web search only, no files, commands, browser or MCP). The query is capped at
    WEB_SEARCH_QUERY_MAX_CHARS and the result at WEB_SEARCH_RESULT_MAX_CHARS.
    """
    query_text = " ".join(str(query or "").split())
    if not query_text:
        return "Error performing web search: the query is empty."
    if len(query_text) > WEB_SEARCH_QUERY_MAX_CHARS:
        return (f"Error performing web search: the query is {len(query_text)} characters; the limit is "
                f"{WEB_SEARCH_QUERY_MAX_CHARS}. Send a shorter query (no portfolio data).")
    query = query_text
    norm_key = " ".join(str(query or "").strip().lower().split())
    cancel_check = None
    try:
        from tool_dispatcher import get_active_tool_cancel_check
        cancel_check = get_active_tool_cancel_check()
    except Exception:
        try:
            from python.tool_dispatcher import get_active_tool_cancel_check
            cancel_check = get_active_tool_cancel_check()
        except Exception:
            cancel_check = None

    if cancel_check and cancel_check():
        return "Error performing web search: Operation cancelled by user."

    now_mono = time.monotonic()
    is_owner = False
    wait_evt: Optional[threading.Event] = None

    if norm_key:
        while True:
            with _WEB_SEARCH_CACHE_LOCK:
                cached = _WEB_SEARCH_CACHE.get(norm_key)
                if cached is not None:
                    ts_cached, cached_val = cached
                    if (now_mono - ts_cached) < _WEB_SEARCH_CACHE_TTL_SECONDS:
                        return cached_val
                    _WEB_SEARCH_CACHE.pop(norm_key, None)

                existing_evt = _WEB_SEARCH_INFLIGHT.get(norm_key)
                if existing_evt is not None:
                    wait_evt = existing_evt
                else:
                    if not _take_web_search_slot():
                        return (f"Error performing web search: this turn has used its {WEB_SEARCH_MAX_PER_TURN} web "
                                "searches. Answer from the results you already have.")
                    wait_evt = threading.Event()
                    _WEB_SEARCH_INFLIGHT[norm_key] = wait_evt
                    is_owner = True
                    break
            if wait_evt is not None:
                wait_evt.wait(timeout=30.0)
                now_mono = time.monotonic()
                if cancel_check and cancel_check():
                    return "Error performing web search: Operation cancelled by user."
    else:
        is_owner = True

    try:
        from agent_framework import AntigravityAgentRunner

        runner = AntigravityAgentRunner(cancel_check=cancel_check)
        prompt = load_forensic_search_prompt(query)
        response = runner.run_prompt(prompt, mode="FAST", cancel_check=cancel_check, web_search=True)
        result_text = (getattr(response, "text", None) or "").strip()
        if len(result_text) > WEB_SEARCH_RESULT_MAX_CHARS:
            result_text = result_text[:WEB_SEARCH_RESULT_MAX_CHARS].rstrip() + "\n[web search result truncated]"
        if norm_key and is_owner and result_text and not result_text.startswith("Error "):
            with _WEB_SEARCH_CACHE_LOCK:
                if len(_WEB_SEARCH_CACHE) >= _WEB_SEARCH_CACHE_MAX_ENTRIES:
                    oldest_key = min(_WEB_SEARCH_CACHE.items(), key=lambda kv: kv[1][0])[0]
                    _WEB_SEARCH_CACHE.pop(oldest_key, None)
                _WEB_SEARCH_CACHE[norm_key] = (time.monotonic(), result_text)
        return result_text
    except Exception as e:
        return f"Error performing web search: {str(e)}"
    finally:
        if norm_key and is_owner and wait_evt is not None:
            with _WEB_SEARCH_CACHE_LOCK:
                _WEB_SEARCH_INFLIGHT.pop(norm_key, None)
            wait_evt.set()


# ---------------------------------------------------------------------------
# Central Tool Registration with GLOBAL_TOOL_REGISTRY
# Enforcing Protocol 03, Protocol 06, and Stage 1.1 R2/R3/R4 runtime permissions
# ---------------------------------------------------------------------------
GLOBAL_TOOL_REGISTRY.register(
    name="read_ssot",
    func=read_ssot,
    description="Reads the current Single Source of Truth (SSoT) portfolio state.",
    classification="READ",
    required_permission="read_portfolio",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    target_resource="context/ssot.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="update_ssot",
    func=update_ssot,
    description="Proposes an EXECUTION_PAYLOAD JSON string as a portfolio change for owner approval.",
    classification="WRITE",
    required_permission="write_portfolio",
    requires_human_approval=False,
    allowed_roles={"Terminal Orchestrator", "State Validation Router", "Context Engine", "Human", "Owner", "System"},
    is_reversible=False,
    affects_financial_state=True,
    parameters={"payload_json": str},
    target_resource="context/ssot.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="read_trade_lessons",
    func=read_trade_lessons,
    description="Reads historical trade lessons from context/trade_lessons.json.",
    classification="READ",
    required_permission="read_lessons",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    target_resource="context/trade_lessons.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="update_trade_lessons",
    func=update_trade_lessons,
    description="Proposes trade lessons. Agent calls are staged for owner approval in the dashboard and are not saved until the owner applies them.",
    classification="WRITE",
    required_permission="write_lessons",
    requires_human_approval=False,
    allowed_roles={"Terminal Orchestrator", "Context Engine", "Review Engine", "Post-Trade Review Engine", "Human", "Owner", "System"},
    is_reversible=False,
    affects_financial_state=True,
    parameters={"lessons_json": str},
    target_resource="context/trade_lessons.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="read_decision_log",
    func=read_decision_log,
    description="Reads recent entries from the Council decision ledger (defaults to last 10).",
    classification="READ",
    required_permission="read_decision_log",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"limit": int},
    target_resource="context/decision_log.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="search_trade_memory",
    func=search_trade_memory,
    description="Local semantic search over trade lessons and past Council decisions (read-only, bounded ~3,000 chars).",
    classification="READ",
    required_permission="read_lessons",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"query": str, "ticker": str, "top_k": int},
    target_resource="cache/lesson_memory_index.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="lookup_rule",
    func=lookup_rule,
    description="Verbatim text of one trading rule by registry ID (MANDATE_48, ENH_117, L-251, A-3) from rules.md / rules_reference.md (read-only, ~4,000 chars).",
    classification="READ",
    required_permission="read_rules",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"rule_id": str},
    target_resource="gem_trading_rules/rules_reference.md",
)

GLOBAL_TOOL_REGISTRY.register(
    name="update_rules",
    func=update_rules,
    description="Updates canonical rules.md. Requires explicit local owner confirmation.",
    classification="WRITE",
    required_permission="write_rules",
    requires_human_approval=True,
    allowed_roles={"Human", "Owner", "System", "Context Engine"},
    is_reversible=False,
    affects_financial_state=True,
    parameters={"rules_md_content": str},
    target_resource=os.path.join("gem_trading_rules", "rules.md"),
)

GLOBAL_TOOL_REGISTRY.register(
    name="get_market_data",
    func=get_market_data,
    description="Returns live market data for all tickers and macro benchmarks from background daemon.",
    classification="READ",
    required_permission="read_market",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    target_resource="GLOBAL_STATE",
)

GLOBAL_TOOL_REGISTRY.register(
    name="perform_web_forensic_search",
    func=perform_web_forensic_search,
    description="Performs a web search to fetch market filings, catalysts, or news for forensic verification.",
    classification="READ",
    required_permission="search_web",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"query": str},
    target_resource="web_search",
)


def run_decision_backtest(limit: int = 25) -> str:
    """Runs deterministic forward-return & MAE backtesting across decision_log entries."""
    try:
        from decision_backtester import backtest_decision_log
    except ImportError:
        from python.decision_backtester import backtest_decision_log

    try:
        raw_log = get_persistence_service().get_decision_log()
    except Exception:
        raw_log = []
    if not isinstance(raw_log, list):
        raw_log = []
    res = backtest_decision_log(raw_log, max_entries=max(1, min(100, int(limit or 25))))
    return json.dumps(res, indent=2, default=str)


def fetch_sec_filings(ticker: str, limit: int = 6) -> str:
    """Fetches verified SEC EDGAR recent filings & 72h dilution flags for a ticker."""
    try:
        from sec_edgar import fetch_recent_sec_filings
    except ImportError:
        from python.sec_edgar import fetch_recent_sec_filings

    res = fetch_recent_sec_filings(ticker=ticker, limit=max(1, min(20, int(limit or 6))))
    return json.dumps(res, indent=2, default=str)


def get_prediction_odds(topic: str) -> str:
    """
    Live Polymarket odds for a scheduled or possible event, e.g. "Fed decision December" or "US recession".
    Best for macro, policy and geopolitical events; most single stocks have no market. Odds are what
    traders are pricing, not a forecast to treat as certain, and thin volume makes them unreliable.
    Send only the event: never holdings, share counts or cash.
    """
    try:
        from prediction_markets import fetch_prediction_odds
    except ImportError:
        from python.prediction_markets import fetch_prediction_odds
    return json.dumps(fetch_prediction_odds(topic), separators=(",", ":"))


GLOBAL_TOOL_REGISTRY.register(
    name="get_prediction_odds",
    func=get_prediction_odds,
    description="Live Polymarket odds for macro, policy and geopolitical events (read-only).",
    classification="READ",
    required_permission="search_web",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"topic": str},
    target_resource="polymarket",
)

GLOBAL_TOOL_REGISTRY.register(
    name="run_decision_backtest",
    func=run_decision_backtest,
    description="Deterministically evaluates historical decision_log entries against OHLCV forward returns and MAE.",
    classification="READ",
    required_permission="read_decision_log",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"limit": int},
    target_resource="context/decision_log.json",
)

GLOBAL_TOOL_REGISTRY.register(
    name="fetch_sec_filings",
    func=fetch_sec_filings,
    description="Retrieves verified SEC EDGAR recent filings (8-K, S-3, 424B5, 10-Q/K) and 72h dilution warnings.",
    classification="READ",
    required_permission="read_market",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"ticker": str, "limit": int},
    target_resource="sec_edgar",
)


NEWS_DIGEST_COUNCIL_MAX = 25
_NEWS_DIGEST_COUNCIL_FIELDS = ("one_line_summary", "sentiment_score", "catalyst_type", "earnings_call_tone", "llm_reviewed")


def _council_focus_tickers(cache_dir: Optional[str] = None) -> list:
    """Held + watchlist + top Stock Finder tickers (symbols only), in priority order."""
    syms: list = []
    try:
        service = get_persistence_service()
        for pos in (service.get_portfolio_basket() or {}).get("portfolio", []) or []:
            if isinstance(pos, dict) and float(pos.get("shares") or 0) > 0:
                syms.append(str(pos.get("ticker") or "").strip().upper())
        syms.extend(str(w or "").strip().upper() for w in (service.get_watchlist() or []))
    except Exception:
        pass
    try:
        scout = load_colab_artifact("quant_scout", cache_dir=cache_dir) or {}
        syms.extend(str(c.get("ticker") or "").upper() for c in (scout.get("candidates") or [])[:15] if isinstance(c, dict))
    except Exception:
        pass
    return [s for s in dict.fromkeys(syms) if s]


def _compact_news_digest(data: Dict[str, Any], sym: str, cache_dir: Optional[str]) -> Dict[str, Any]:
    """Read-only Council projection of the 500+ ticker digest: focus names (or one ticker) only."""
    tickers = data.get("tickers") if isinstance(data.get("tickers"), dict) else {}
    focus = [sym] if sym else _council_focus_tickers(cache_dir)
    if not sym:
        # Add the strongest LLM-reviewed universe movers after the focus names.
        movers = sorted(
            (t for t, e in tickers.items() if isinstance(e, dict) and e.get("llm_reviewed") and t not in focus),
            key=lambda t: (-abs(float(tickers[t].get("sentiment_score") or 0.0)), t),
        )
        focus = focus + movers[:10]
    projected: Dict[str, Any] = {}
    for t in focus:
        e = tickers.get(t)
        if not isinstance(e, dict):
            continue
        row = {k: e[k] for k in _NEWS_DIGEST_COUNCIL_FIELDS if k in e}
        row.setdefault("one_line_summary", e.get("top_headline"))
        row.setdefault("sentiment_score", e.get("finbert_sentiment"))
        row["headline_count"] = e.get("headline_count")
        projected[t] = row
        if len(projected) >= NEWS_DIGEST_COUNCIL_MAX:
            break
    return {
        "schema_version": data.get("schema_version"),
        "generated_at_utc": data.get("generated_at_utc"),
        "model_used": data.get("model_used"),
        "universe_size": data.get("universe_size"),
        "tickers_total": len(tickers),
        "tickers": projected,
    }


def read_colab_quant_signals(
    artifact_type: str = "all",
    ticker: str = "",
    cache_dir: Optional[str] = None,
) -> str:
    """
    Strictly read-only (<1ms) lookup of cached Google Colab quant artifacts
    (`vol_surface`, `quant_scout`, `sec_nlp`, `backtest_evidence`, `news_digest`, `tail_risk`, `regime_hmm`) with TTL freshness.
    `news_digest` is projected to held / watchlist / top-ranked names (<= 25) so 500+ tickers never flood the prompt.
    Never triggers remote Colab execution and never mutates context/rules.
    """
    norm_type = str(artifact_type or "all").strip().lower()
    sym = str(ticker or "").strip().upper()
    if norm_type != "all" and norm_type not in ARTIFACT_REGISTRY:
        return json.dumps(
            {
                "status": "error",
                "error": f"Unknown Colab artifact_type {artifact_type!r}; expected 'all' or {sorted(ARTIFACT_REGISTRY.keys())}",
            },
            indent=2,
        )

    targets = tuple(ARTIFACT_REGISTRY.keys()) if norm_type == "all" else (norm_type,)
    artifacts_out: Dict[str, Any] = {}
    for atype in targets:
        st = get_artifact_status(atype, cache_dir=cache_dir)
        data = load_colab_artifact(atype, cache_dir=cache_dir)
        if atype == "sec_nlp" and isinstance(data, dict) and isinstance(data.get("tickers"), dict):
            # Owner dismissals are annotations only: the raw dilution_risk_score is never changed.
            data = {**data, "tickers": annotate_sec_nlp_tickers(data["tickers"], data.get("generated_at_utc"))}
        filtered = data
        if atype == "news_digest" and isinstance(data, dict):
            filtered = _compact_news_digest(data, sym, cache_dir)
        elif isinstance(data, dict) and sym:
            if "tickers" in data and isinstance(data["tickers"], dict):
                filtered = {**data, "tickers": ({sym: data["tickers"][sym]} if sym in data["tickers"] else {})}
            elif "candidates" in data and isinstance(data["candidates"], list):
                filtered = {
                    **data,
                    "candidates": [c for c in data["candidates"] if isinstance(c, dict) and str(c.get("ticker") or "").upper() == sym],
                }
        artifacts_out[atype] = {
            "loaded": bool(st.get("loaded")),
            "freshness": st.get("freshness"),
            "generated_at_utc": st.get("generated_at_utc"),
            "data": filtered,
        }

    return json.dumps(
        {
            "source": "colab_cache_read_only",
            "artifact_type": norm_type,
            "ticker_filter": sym or None,
            "status_overview": get_all_colab_artifacts_status(cache_dir=cache_dir),
            "artifacts": artifacts_out,
        },
        indent=2,
        default=str,
    )


GLOBAL_TOOL_REGISTRY.register(
    name="read_colab_quant_signals",
    func=read_colab_quant_signals,
    description="Reads cached Google Colab quant artifacts (vol_surface, quant_scout, sec_nlp, backtest_evidence, news_digest, tail_risk, regime_hmm) strictly read-only (<1ms).",
    classification="READ",
    required_permission="read_market",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={"artifact_type": str, "ticker": str},
    target_resource="cache/colab_*.json",
)


def run_quant_investigation(
    study_type: str,
    ticker: str,
    lookback_days: int = 60,
    friction_pct: float = DEFAULT_US_FRICTION_HURDLE_PCT,
    entry_time_et: str = "15:55",
    exit_cutoff_et: str = "10:30",
    stop_loss_pct: Optional[float] = None,
    compute_target: str = "local",
    bootstrap_paths: int = 2000,
) -> str:
    """
    Runs a strictly read-only, zero-lookahead historical backtest or statistical study
    (`overnight_to_morning_peak`, `gap_behavior`, `vwap_reversion`, `regime_forward_returns`)
    locally (<2s) or on Google Colab (zero-secret offload with fallback to local).
    """
    try:
        try:
            from quant_investigations import run_investigation
        except ImportError:
            from python.quant_investigations import run_investigation

        result = run_investigation(
            study_type=study_type,
            ticker=ticker,
            lookback_days=lookback_days,
            friction_pct=friction_pct,
            entry_time_et=entry_time_et,
            exit_cutoff_et=exit_cutoff_et,
            stop_loss_pct=stop_loss_pct,
            compute_target=compute_target,
            bootstrap_paths=bootstrap_paths,
        )
        return json.dumps(result, indent=2, default=str)
    except Exception as exc:
        return json.dumps({"status": "error", "error": redact_secrets(str(exc))}, indent=2)


GLOBAL_TOOL_REGISTRY.register(
    name="run_quant_investigation",
    func=run_quant_investigation,
    description=(
        "Runs read-only quantitative backtests/studies (`overnight_to_morning_peak`, `gap_behavior`, "
        "`vwap_reversion`, `regime_forward_returns`) locally (<2s) or on Google Colab with friction hurdles."
    ),
    classification="READ",
    required_permission="read_market",
    requires_human_approval=False,
    allowed_roles=ALL_VALID_ROLES,
    affects_financial_state=False,
    parameters={
        "study_type": str,
        "ticker": str,
        "lookback_days": int,
        "friction_pct": float,
        "entry_time_et": str,
        "exit_cutoff_et": str,
        "stop_loss_pct": float,
        "compute_target": str,
        "bootstrap_paths": int,
    },
    target_resource="market_history_read_only",
)
