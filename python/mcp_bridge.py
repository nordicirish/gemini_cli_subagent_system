"""
In-app side of the read-only MCP server (Owner decision 2026-12-21).

mcp_readonly_server.py (started by agy) forwards tool calls here over loopback. The bridge runs them inside the
app process, so they see the live app state and pass through the same ToolDispatcher as text-requested tools:
role permissions, argument checks, cancel checks and the audit log. Controls added here:
- a random token per agy run, valid only while that run lasts (open_run / close_run);
- only tools that are in the server's list, in the run's toolset, and registered READ with no financial effect;
- a call limit per run and a result size limit (agy saves larger results to a file the locked agent cannot read).
"""

import contextvars
import hmac
import json
import logging
import secrets
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, Optional

try:
    from mcp_readonly_server import TOKEN_ENV, TOKEN_HEADER, TOOLS, URL_ENV
    from tool_registry import INVESTMENT_ROLES, READ_ONLY_HTTP_ROLE, get_active_caller_role
except ImportError:
    from python.mcp_readonly_server import TOKEN_ENV, TOKEN_HEADER, TOOLS, URL_ENV
    from python.tool_registry import INVESTMENT_ROLES, READ_ONLY_HTTP_ROLE, get_active_caller_role

logger = logging.getLogger("gem.mcp_bridge")

# agy returned 8,000 bytes inline but wrote 11,000 bytes to a file instead (probe 2026-12-21).
MAX_RESULT_BYTES = 7_500
MAX_CALLS_PER_RUN = 20
MAX_REQUEST_BYTES = 16_384
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
_TYPES = {"string": str, "integer": int}


@dataclass
class _Run:
    context: contextvars.Context
    role: str
    allowed: frozenset
    cancel_check: Optional[Callable[[], bool]]
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)


def _argument_error(name: str, args: Any) -> Optional[str]:
    if not isinstance(args, dict):
        return "Arguments must be an object."
    schema = _SCHEMAS[name]
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        return f"Missing argument(s): {', '.join(missing)}."
    for key, value in args.items():
        spec = schema["properties"].get(key)
        if spec is None:
            return "Unknown argument."
        if not isinstance(value, _TYPES[spec["type"]]) or isinstance(value, bool):
            return f"Argument '{key}' must be of type {spec['type']}."
        if "enum" in spec and value not in spec["enum"]:
            return f"Argument '{key}' must be one of: {', '.join(spec['enum'])}."
        if spec["type"] == "integer" and not spec["minimum"] <= value <= spec["maximum"]:
            return f"Argument '{key}' must be from {spec['minimum']} to {spec['maximum']}."
    return None


class ReadonlyToolBridge:
    """Loopback endpoint (random port, started on first use) for the runs that may use the MCP server."""

    def __init__(self, dispatcher: Any = None) -> None:
        self._dispatcher = dispatcher
        self._lock = threading.Lock()
        self._runs: Dict[str, _Run] = {}
        self._server: Optional[ThreadingHTTPServer] = None

    def _get_dispatcher(self) -> Any:
        if self._dispatcher is None:
            try:
                from tool_dispatcher import GLOBAL_TOOL_DISPATCHER
            except ImportError:
                from python.tool_dispatcher import GLOBAL_TOOL_DISPATCHER
            self._dispatcher = GLOBAL_TOOL_DISPATCHER
        return self._dispatcher

    def open_run(self, allowed: Iterable[str], cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, str]:
        """Registers one agy run; returns the environment variables its MCP server needs."""
        role = get_active_caller_role()
        run = _Run(context=contextvars.copy_context(), role=role if role in INVESTMENT_ROLES else READ_ONLY_HTTP_ROLE,
                   allowed=frozenset(allowed) & frozenset(_SCHEMAS), cancel_check=cancel_check)
        token = secrets.token_urlsafe(32)
        with self._lock:
            if self._server is None:
                server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
                server.daemon_threads = True
                try:
                    threading.Thread(target=server.serve_forever, name="gem-mcp-bridge", daemon=True).start()
                except RuntimeError:
                    server.server_close()
                    raise
                self._server = server
            self._runs[token] = run
            port = self._server.server_address[1]
        return {URL_ENV: f"http://127.0.0.1:{port}/call", TOKEN_ENV: token}

    def close_run(self, env: Dict[str, str]) -> None:
        with self._lock:
            self._runs.pop(env.get(TOKEN_ENV, ""), None)

    def shutdown(self) -> None:
        with self._lock:
            server, self._server = self._server, None
            self._runs.clear()
        if server is not None:
            server.shutdown()
            server.server_close()

    def _find_run(self, token: str) -> Optional[_Run]:
        supplied = token.encode("utf-8", "replace")
        found = None
        with self._lock:
            for known, run in self._runs.items():
                if hmac.compare_digest(known.encode("utf-8"), supplied):
                    found = run
        return found

    def call(self, run: _Run, name: Any, args: Any) -> Dict[str, Any]:
        """Runs one tool call for a registered run: {"ok": bool, "text": str}."""
        def refuse(text: str) -> Dict[str, Any]:
            return {"ok": False, "text": text}

        dispatcher = self._get_dispatcher()
        if not isinstance(name, str) or name not in run.allowed:
            return refuse("That tool is not available here.")
        tool = dispatcher.registry.get(name)
        if tool is None or tool.classification != "READ" or tool.affects_financial_state or tool.requires_human_approval:
            logger.error("[McpBridge] %s is not registered as a plain READ tool: refused.", name)
            return refuse("That tool is not available here.")
        problem = _argument_error(name, args)
        if problem:
            return refuse(problem)
        with run.lock:
            if run.calls >= MAX_CALLS_PER_RUN:
                return refuse(f"This reply has used its {MAX_CALLS_PER_RUN} direct lookups. Answer with what you have, "
                              "or request the tool in a function_calls JSON block.")
            run.calls += 1
        # A Context cannot be entered twice at once, so each call gets its own copy of the turn's context.
        result = run.context.copy().run(
            dispatcher.dispatch_single_tool, tool_name=name, args=args, agent_role=run.role, task_id="agy-mcp",
            agent_id="gem_readonly", cancel_check=run.cancel_check, allowed_tool_names=set(run.allowed))
        if not result.success:
            return refuse(str(result.error or "The tool failed.")[:500])
        text = str(result.result)
        size = len(text.encode("utf-8"))
        if size > MAX_RESULT_BYTES:
            return refuse(f"The result is {size} bytes, too large for a direct lookup. Request {name} in a "
                          "function_calls JSON block instead, or ask for less.")
        return {"ok": True, "text": text}

    def _handler(self) -> type:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def _send(self, status: int, body: Dict[str, Any]) -> None:
                data = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802 (http.server naming)
                run = bridge._find_run(self.headers.get(TOKEN_HEADER) or "")
                if run is None or self.path != "/call":
                    try:
                        raw_len = int(self.headers.get("Content-Length") or "0")
                        if 0 < raw_len <= MAX_REQUEST_BYTES:
                            self.rfile.read(raw_len)
                    except (ValueError, OSError):
                        pass
                    self._send(403, {"error": "forbidden"})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or "")
                    if not 0 < length <= MAX_REQUEST_BYTES:
                        raise ValueError("bad length")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    name, args = body["tool"], body["args"]
                except (ValueError, KeyError, TypeError, RecursionError):
                    self._send(400, {"error": "bad request"})
                    return
                try:
                    reply = bridge.call(run, name, args)
                except Exception as exc:
                    logger.error("[McpBridge] call failed: %s", type(exc).__name__)
                    reply = {"ok": False, "text": "The tool failed."}
                self._send(200, reply)

            def log_message(self, *_args: Any) -> None:  # calls are in the audit log; never log headers
                pass

        return Handler


READONLY_TOOL_BRIDGE = ReadonlyToolBridge()
