"""
GEM read-only MCP server: the stdio relay agy starts for the main Council chat (Owner decision 2026-12-21).

agy launches this file with `python -I` and speaks MCP (newline-delimited JSON-RPC) on stdin/stdout. It holds no
data and imports nothing from the app: each tools/call is forwarded over loopback to the running app
(mcp_bridge.ReadonlyToolBridge), which checks the per-run token, the read-only tool list, role permissions and
the audit log. Without a valid token (any process other than an app run) every call is refused.

Standard library only, so it starts quickly and cannot load anything from the working folder.
"""

import json
import os
import sys
import urllib.error
import urllib.request

SERVER_NAME = "gem_readonly"
URL_ENV = "GEM_MCP_BRIDGE_URL"
TOKEN_ENV = "GEM_MCP_BRIDGE_TOKEN"
TOKEN_HEADER = "X-GEM-MCP-Token"
CALL_TIMEOUT_SECONDS = 75
PROTOCOL_VERSION = "2025-11-25"


def _tool(name, description, properties, required=(), open_world=False):
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                        "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": bool(open_world)},
    }


# Single source of truth for what the server offers. Every entry must be a READ tool in tools.py.
TOOLS = [
    _tool("lookup_rule", "Verbatim text of one trading rule by registry ID (e.g. MANDATE_48, ENH_117, L-251, A-3).",
          {"rule_id": {"type": "string"}}, ("rule_id",)),
    _tool("read_ssot", "The current portfolio state (Single Source of Truth), without the history sections.", {}),
    _tool("read_decision_log", "The most recent Council decisions (default 10).",
          {"limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
    _tool("search_trade_memory", "Searches past trade lessons and Council decisions; returns the best matches.",
          {"query": {"type": "string"}, "ticker": {"type": "string"},
           "top_k": {"type": "integer", "minimum": 1, "maximum": 10}}, ("query",)),
    _tool("fetch_sec_filings", "Recent SEC EDGAR filings and 72h dilution flags for one ticker (default limit 6).",
          {"ticker": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}},
          ("ticker",), open_world=True),
    _tool("read_colab_quant_signals",
          "Cached read-only Google Colab quant artifact for one ticker (use function_calls for unfiltered 'all').",
          {"artifact_type": {"type": "string",
                             "enum": ["vol_surface", "sec_nlp", "quant_scout", "backtest_evidence", "news_digest", "tail_risk", "regime_hmm"]},
           "ticker": {"type": "string"}},
          ("artifact_type", "ticker")),
    _tool("run_decision_backtest", "Deterministic forward-return and MAE backtest across recent decision_log entries.",
          {"limit": {"type": "integer", "minimum": 1, "maximum": 100}}),
    _tool("get_prediction_odds", "Live Polymarket event odds for a macro/policy topic (never send holdings or cash).",
          {"topic": {"type": "string"}}, ("topic",), open_world=True),
    _tool("perform_web_forensic_search",
          "Live web search via isolated gem-news agent for current filings, news catalysts, or disconfirming evidence.",
          {"query": {"type": "string"}}, ("query",), open_world=True),
]
TOOL_NAMES = frozenset(t["name"] for t in TOOLS)


def _text_result(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def call_bridge(name, arguments):
    """Forwards one tool call to the app; any failure becomes an MCP tool error, never an exception."""
    url, token = os.environ.get(URL_ENV, ""), os.environ.get(TOKEN_ENV, "")
    if not token or not url.startswith("http://127.0.0.1:"):
        return _text_result("GEM tools are available only during a GEM Council turn.", True)
    request = urllib.request.Request(
        url, data=json.dumps({"tool": name, "args": arguments}).encode("utf-8"),
        headers={"Content-Type": "application/json", TOKEN_HEADER: token}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never through a proxy
    try:
        with opener.open(request, timeout=CALL_TIMEOUT_SECONDS) as response:
            reply = json.loads(response.read().decode("utf-8"))
        return _text_result(str(reply["text"]), not reply["ok"])
    except urllib.error.HTTPError as exc:
        return _text_result(f"GEM refused the call (HTTP {exc.code}).", True)
    except Exception as exc:
        return _text_result(f"GEM did not answer ({type(exc).__name__}).", True)


def handle(message):
    """One JSON-RPC message -> its reply, or None for notifications."""
    if not isinstance(message, dict) or "id" not in message:
        return None
    method, params = message.get("method"), message.get("params")
    params = params if isinstance(params, dict) else {}
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        reply["result"] = {"protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                           "capabilities": {"tools": {}}, "serverInfo": {"name": SERVER_NAME, "version": "1.0.0"}}
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": TOOLS}
    elif method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments")
        arguments = {} if arguments is None else arguments
        if name not in TOOL_NAMES:
            reply["error"] = {"code": -32602, "message": "Unknown tool"}
        elif not isinstance(arguments, dict):
            reply["error"] = {"code": -32602, "message": "Arguments must be an object"}
        else:
            reply["result"] = call_bridge(name, arguments)
    else:
        reply["error"] = {"code": -32601, "message": "Method not found"}
    return reply


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
