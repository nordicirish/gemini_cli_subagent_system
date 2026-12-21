"""
Shared Multi-Turn Tool Dispatcher Service
Governed by Stage 1 Section 6.2, Section 3.4, and Protocol 03.
Provides unified tool dispatching with loop bounds, cycle detection,
role authorization, and structured audit logging for CLI, Web, and Subagents.
"""

import concurrent.futures
import contextvars
import time
import json
import hashlib
from typing import Dict, Any, List, Optional, Callable, Set
from dataclasses import dataclass

from tool_registry import ToolRegistry, GLOBAL_TOOL_REGISTRY, execution_role_context
from audit_logger import AuditLogger, AuditEvent, GLOBAL_AUDIT_LOGGER

MAX_TOOL_TURNS = 5
_active_tool_cancel_check: contextvars.ContextVar[Optional[Callable[[], bool]]] = contextvars.ContextVar(
    "active_tool_cancel_check", default=None
)


_active_allowed_tools: contextvars.ContextVar[Optional[Set[str]]] = contextvars.ContextVar(
    "active_allowed_tools", default=None
)


def get_active_allowed_tools() -> Optional[Set[str]]:
    """Returns the running turn's tool allowlist, or None if the turn has no extra limit."""
    return _active_allowed_tools.get()


def get_active_tool_cancel_check() -> Optional[Callable[[], bool]]:
    """Returns the active turn's cancel_check callback inside dispatched tool execution."""
    return _active_tool_cancel_check.get()


@dataclass
class ToolExecutionResult:
    tool_name: str
    args: Dict[str, Any]
    success: bool
    result: Any = None
    error: Optional[str] = None


class ToolDispatcher:
    """Unified service for dispatching tools with security enforcement and multi-turn loops."""

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        audit_logger: Optional[AuditLogger] = None,
        max_turns: int = MAX_TOOL_TURNS,
    ):
        self.registry = registry or GLOBAL_TOOL_REGISTRY
        self.audit_logger = audit_logger or GLOBAL_AUDIT_LOGGER
        self.max_turns = max_turns

    def dispatch_single_tool(
        self,
        tool_name: str,
        args: Dict[str, Any],
        agent_role: str,
        task_id: str = "default-task",
        agent_id: str = "default-agent",
        cancel_check: Optional[Callable[[], bool]] = None,
        allowed_tool_names: Optional[Set[str]] = None,
    ) -> ToolExecutionResult:
        """Validates and executes a single tool call with audit logging."""
        if cancel_check and cancel_check():
            return ToolExecutionResult(
                tool_name=tool_name,
                args=args,
                success=False,
                error="Operation cancelled by user.",
            )

        # 0. Optional session/subagent-scoped tool allowlist check
        if allowed_tool_names is not None and tool_name not in allowed_tool_names:
            reason = f"Tool '{tool_name}' is not in the assigned toolset for agent '{agent_role}'."
            self.audit_logger.log_event(
                AuditEvent(
                    action_category="TOOL_CALL",
                    status="DENIED",
                    agent_role=agent_role,
                    agent_id=agent_id,
                    task_id=task_id,
                    tool_name=tool_name,
                    permission_decision="DENIED",
                    approval_status="NOT_REQUIRED",
                    error_classification="PERMISSION_DENIED",
                    details={"args": args, "rejection_reason": reason},
                )
            )
            return ToolExecutionResult(
                tool_name=tool_name,
                args=args,
                success=False,
                error=reason,
            )

        # 1. Validation & Permission Check
        is_valid, reason = self.registry.validate_call(
            tool_name=tool_name,
            agent_role=agent_role,
            args=args,
        )

        tool_def = self.registry.get(tool_name)
        action_cat = "FINANCIAL_WRITE" if (tool_def and tool_def.affects_financial_state) else "TOOL_CALL"

        if not is_valid:
            # Log denied event
            self.audit_logger.log_event(
                AuditEvent(
                    action_category=action_cat,
                    status="DENIED",
                    agent_role=agent_role,
                    agent_id=agent_id,
                    task_id=task_id,
                    tool_name=tool_name,
                    permission_decision="DENIED",
                    approval_status="UNAPPROVED" if "confirmation" in (reason or "").lower() or "approval" in (reason or "").lower() else "NOT_REQUIRED",
                    error_classification="PERMISSION_DENIED",
                    details={"args": args, "rejection_reason": reason},
                )
            )
            return ToolExecutionResult(
                tool_name=tool_name,
                args=args,
                success=False,
                error=reason,
            )

        token = _active_tool_cancel_check.set(cancel_check)
        try:
            # 2. Execution under audit trail
            self.audit_logger.log_event(
                AuditEvent(
                    action_category=action_cat,
                    status="ATTEMPTED",
                    agent_role=agent_role,
                    agent_id=agent_id,
                    task_id=task_id,
                    tool_name=tool_name,
                    permission_decision="GRANTED",
                    approval_status="APPROVED" if (tool_def and tool_def.requires_human_approval) else "NOT_REQUIRED",
                    details={"args": args},
                )
            )

            try:
                start_time = time.time()
                result = self.registry.execute(
                    tool_name=tool_name,
                    agent_role=agent_role,
                    args=args,
                )
                elapsed = time.time() - start_time

                self.audit_logger.log_event(
                    AuditEvent(
                        action_category=action_cat,
                        status="SUCCESS",
                        agent_role=agent_role,
                        agent_id=agent_id,
                        task_id=task_id,
                        tool_name=tool_name,
                        permission_decision="GRANTED",
                        details={"latency_seconds": round(elapsed, 4)},
                    )
                )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    args=args,
                    success=True,
                    result=result,
                )
            except Exception as e:
                self.audit_logger.log_event(
                    AuditEvent(
                        action_category=action_cat,
                        status="FAILED",
                        agent_role=agent_role,
                        agent_id=agent_id,
                        task_id=task_id,
                        tool_name=tool_name,
                        error_classification=type(e).__name__,
                        details={"error_message": str(e)},
                    )
                )
                return ToolExecutionResult(
                    tool_name=tool_name,
                    args=args,
                    success=False,
                    error=str(e),
                )
        finally:
            _active_tool_cancel_check.reset(token)

    def execute_multi_turn_session(
        self,
        session: Any,
        initial_message: Any,
        part_factory: Any,
        agent_role: str = "Terminal Orchestrator",
        cancel_check: Optional[Callable[[], bool]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        allowed_tool_names: Optional[Set[str]] = None,
        max_turns_override: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Executes a multi-turn conversation turn with cycle detection,
        bounded loop limits (MAX_TOOL_TURNS or max_turns_override), cancellation checks,
        and unified tool dispatching.
        """
        def log(msg: str):
            if log_callback:
                try:
                    log_callback(msg)
                except Exception:
                    pass

        effective_max_turns = max_turns_override if max_turns_override is not None else self.max_turns
        current_message = initial_message
        all_text: List[str] = []
        turn_count = 0
        call_history_hashes: List[str] = []

        while True:
            if cancel_check and cancel_check():
                log("[ToolDispatcher] Operation cancelled by user.")
                return {
                    "status": "cancelled",
                    "response": "[OFFLINE] Session terminated by user interrupt.",
                    "turn_count": turn_count,
                }

            turn_count += 1
            if turn_count > effective_max_turns:
                log(f"[ToolDispatcher] Warning: Maximum tool turns reached ({effective_max_turns}). Halting loop.")
                break

            log(f"[ToolDispatcher] Starting turn {turn_count}/{effective_max_turns}...")
            allowed_token = _active_allowed_tools.set(allowed_tool_names)
            try:
                with execution_role_context(agent_role):
                    response = session.send_message(current_message)
            finally:
                _active_allowed_tools.reset(allowed_token)

            # Capture text content
            turn_texts: List[str] = []
            if hasattr(response, "text") and response.text:
                txt = response.text.strip()
                if txt:
                    all_text.append(txt)
                    turn_texts.append(txt)
            elif getattr(response, "candidates", None):
                try:
                    for part in response.candidates[0].content.parts:
                        if getattr(part, "text", None):
                            t = part.text.strip()
                            if t:
                                all_text.append(t)
                                turn_texts.append(t)
                except Exception:
                    pass

            # Check if function calls were requested
            function_calls = getattr(response, "function_calls", [])
            if not function_calls:
                # No more tools requested; conversation complete
                break

            log(f"[ToolDispatcher] Turn {turn_count} requested {len(function_calls)} tool(s).")
            tool_responses = []

            # Cycle detection fingerprint
            turn_sig = json.dumps(
                [{"name": fc.name, "args": getattr(fc, "args", {})} for fc in function_calls],
                sort_keys=True,
            )
            sig_hash = hashlib.md5(turn_sig.encode("utf-8")).hexdigest()
            if call_history_hashes.count(sig_hash) >= 2:
                log("[ToolDispatcher] Cycle detected: identical tool calls repeated 3 times. Breaking loop.")
                tool_responses.append(
                    part_factory.from_function_response(
                        name="cycle_guard",
                        response={"error": "Tool call cycle detected. Halting further calls."},
                    )
                )
                current_message = tool_responses
                break

            call_history_hashes.append(sig_hash)

            all_readonly = len(function_calls) > 1 and all(
                (td := self.registry.get(fc.name)) is not None
                and td.classification == "READ"
                and not td.affects_financial_state
                for fc in function_calls
            )

            if all_readonly:
                def _run_call(fc):
                    cname = fc.name
                    cargs = getattr(fc, "args", {}) or {}
                    log(f"[ToolDispatcher] Executing READ tool concurrently: '{cname}' (Role: {agent_role})")
                    return self.dispatch_single_tool(
                        tool_name=cname,
                        args=cargs,
                        agent_role=agent_role,
                        cancel_check=cancel_check,
                        allowed_tool_names=allowed_tool_names,
                    )

                with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(function_calls), 6)) as pool:
                    futures = [
                        pool.submit(contextvars.copy_context().run, _run_call, call)
                        for call in function_calls
                    ]
                    exec_results = [f.result() for f in futures]
            else:
                exec_results = []
                for call in function_calls:
                    name = call.name
                    args = getattr(call, "args", {}) or {}
                    log(f"[ToolDispatcher] Executing tool: '{name}' (Role: {agent_role})")
                    exec_results.append(
                        self.dispatch_single_tool(
                            tool_name=name,
                            args=args,
                            agent_role=agent_role,
                            cancel_check=cancel_check,
                            allowed_tool_names=allowed_tool_names,
                        )
                    )

            for call, exec_result in zip(function_calls, exec_results):
                name = call.name
                if exec_result.success:
                    tool_responses.append(
                        part_factory.from_function_response(
                            name=name,
                            response={"result": exec_result.result},
                        )
                    )
                else:
                    tool_responses.append(
                        part_factory.from_function_response(
                            name=name,
                            response={"error": exec_result.error},
                        )
                    )

            current_message = tool_responses

        try:
            from agent_framework import _strip_function_call_blocks
        except ImportError:
            from python.agent_framework import _strip_function_call_blocks

        stripped_parts = []
        for t in all_text:
            cleaned = _strip_function_call_blocks(t)
            if cleaned:
                stripped_parts.append(cleaned)
        final_response_text = "\n\n---\n\n".join(stripped_parts if stripped_parts else all_text)
        return {
            "status": "success",
            "response": final_response_text,
            "turn_count": turn_count,
            "captured_text": all_text,
        }


# Canonical global tool dispatcher instance
GLOBAL_TOOL_DISPATCHER = ToolDispatcher()
