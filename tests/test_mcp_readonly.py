"""
Read-only MCP server for the main Council chat (Owner decision 2026-12-21).

mcp_readonly_server.py (stdio, started by agy) relays to mcp_bridge.ReadonlyToolBridge inside the app. Checked:
only plain READ tools are offered, a call needs a live per-run token, the dispatcher's controls still apply,
only the orchestrator gets the MCP agent, and any other server, tool or built-in discards the answer.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import agent_framework as af  # noqa: E402
import mcp_bridge  # noqa: E402
import mcp_readonly_server as server  # noqa: E402
import tools  # noqa: E402,F401 (registers the app's tools)
from tool_dispatcher import ToolDispatcher  # noqa: E402
from tool_registry import GLOBAL_TOOL_REGISTRY, READ_ONLY_HTTP_ROLE, ToolRegistry, execution_role_context, get_active_caller_role  # noqa: E402

CONV = "11111111-2222-3333-4444-555555555555"
SERVER_PY = os.path.join(os.path.dirname(__file__), "..", "python", "mcp_readonly_server.py")


def _registry(**funcs):
    registry = ToolRegistry()
    for name, func in funcs.items():
        real = GLOBAL_TOOL_REGISTRY.get(name)
        registry.register(name=name, func=func, description=name, classification=real.classification,
                          required_permission=real.required_permission, requires_human_approval=real.requires_human_approval,
                          allowed_roles=real.allowed_roles, affects_financial_state=real.affects_financial_state)
    return registry


class TestToolList(unittest.TestCase):
    def test_only_plain_read_tools_are_offered(self):
        expected = {
            "lookup_rule",
            "read_ssot",
            "read_decision_log",
            "search_trade_memory",
            "fetch_sec_filings",
            "read_colab_quant_signals",
            "run_decision_backtest",
            "get_prediction_odds",
            "perform_web_forensic_search",
        }
        self.assertEqual(server.TOOL_NAMES, expected)
        self.assertGreaterEqual(server.CALL_TIMEOUT_SECONDS, 75)
        open_world_tools = {"fetch_sec_filings", "get_prediction_odds", "perform_web_forensic_search"}
        for spec in server.TOOLS:
            name = spec["name"]
            tool = GLOBAL_TOOL_REGISTRY.get(name)
            self.assertEqual(tool.classification, "READ", name)
            self.assertFalse(tool.affects_financial_state or tool.requires_human_approval, name)
            self.assertEqual(spec["annotations"]["openWorldHint"], name in open_world_tools, name)

    def test_settings_allow_exactly_those_tools(self):
        args = af.agy_lockdown_args(af.MCP_AGENT_NAME)
        self.assertEqual(args[:2], ["--agent", af.MCP_AGENT_NAME])
        settings = json.loads(args[3])
        self.assertEqual(settings["agentMode"], "")
        self.assertEqual(settings["permissions"]["allow"], sorted(f"mcp(gem_readonly/{t})" for t in server.TOOL_NAMES))
        self.assertEqual(settings["permissions"]["deny"], ["read_file(*)", "write_file(*)", "command(*)"])
        for agent in (af.COUNCIL_AGENT_NAME, af.NEWS_AGENT_NAME):       # every other run keeps the full MCP block
            other = json.loads(af.agy_lockdown_args(agent)[3])["permissions"]
            self.assertIn("mcp(*)", other["deny"])
            self.assertNotIn("allow", other)
        self.assertIn("excludeDefaultComponents: true\ntools: []\n", af.MCP_AGENT_MD)


class TestBridge(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def lookup_rule(rule_id):
            self.seen.append((rule_id, get_active_caller_role(), af.get_active_council_context()))
            return "RULE " + rule_id

        self.audit = MagicMock()
        self.registry = _registry(lookup_rule=lookup_rule, read_ssot=lambda: "x" * (mcp_bridge.MAX_RESULT_BYTES + 1),
                                  update_ssot=lambda payload_json: self.seen.append("WRITE"))
        self.bridge = mcp_bridge.ReadonlyToolBridge(ToolDispatcher(self.registry, self.audit))
        self.addCleanup(self.bridge.shutdown)

    def _open(self, allowed=("lookup_rule", "read_ssot", "update_ssot"), **kwargs):
        env = self.bridge.open_run(allowed, **kwargs)
        self.addCleanup(self.bridge.close_run, env)
        return env

    def _call(self, env, name, args):
        with patch.dict(os.environ, env):
            result = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": name, "arguments": args}})["result"]
        return result["isError"], result["content"][0]["text"]

    def test_call_runs_through_the_dispatcher_with_the_turns_role_and_context(self):
        token = af.set_active_council_context({"turn": 1})
        try:
            with execution_role_context("Terminal Orchestrator"):
                env = self._open()
        finally:
            af.reset_active_council_context(token)
        self.assertEqual(self._call(env, "lookup_rule", {"rule_id": "A-3"}), (False, "RULE A-3"))
        self.assertEqual(self.seen, [("A-3", "Terminal Orchestrator", {"turn": 1})])
        events = [c.args[0] for c in self.audit.log_event.call_args_list]
        self.assertEqual([(e.status, e.task_id) for e in events][0], ("ATTEMPTED", "agy-mcp"))
        self.assertTrue(env[server.URL_ENV].startswith("http://127.0.0.1:"))

    def test_owner_or_system_role_is_never_lent_to_the_model(self):
        env = self._open()                                                # default active role is "System"
        self._call(env, "lookup_rule", {"rule_id": "A-3"})
        self.assertEqual(self.seen[0][1], READ_ONLY_HTTP_ROLE)

    def test_write_tools_are_refused_even_if_listed(self):
        with patch.object(server, "TOOL_NAMES", server.TOOL_NAMES | {"update_ssot"}), \
             patch.dict(mcp_bridge._SCHEMAS, {"update_ssot": {"properties": {"payload_json": {"type": "string"}}, "required": []}}), \
             patch.object(mcp_bridge.logger, "error"):
            env = self._open()
            self.assertTrue(self._call(env, "update_ssot", {"payload_json": "{}"})[0])
        self.assertEqual(self.seen, [])

    def test_tool_outside_the_runs_toolset_is_refused(self):
        env = self._open(allowed=("read_ssot",))
        self.assertTrue(self._call(env, "lookup_rule", {"rule_id": "A-3"})[0])
        self.assertEqual(self.seen, [])

    def test_token_is_required_and_dies_with_the_run(self):
        env = self._open()
        for token in ("", "wrong", "\u00e9"):
            request = urllib.request.Request(env[server.URL_ENV], data=b'{"tool":"lookup_rule","args":{"rule_id":"A-3"}}',
                                             headers={server.TOKEN_HEADER: token.encode("latin-1").decode("latin-1")}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(caught.exception.code, 403)
            caught.exception.close()
        self.bridge.close_run(env)
        is_error, text = self._call(env, "lookup_rule", {"rule_id": "A-3"})
        self.assertTrue(is_error)
        self.assertIn("403", text)
        self.assertEqual(self.seen, [])

    def test_bad_arguments_never_reach_the_tool(self):
        env = self._open()
        for body in (b"[" * 9000, b"{", b"[]", b'{"tool":"lookup_rule"}'):
            request = urllib.request.Request(env[server.URL_ENV], data=body, headers={server.TOKEN_HEADER: env[server.TOKEN_ENV]}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()
        for args in ({}, {"rule_id": 5}, {"rule_id": "A-3", "path": "x"}):
            self.assertTrue(self._call(env, "lookup_rule", args)[0], args)
        self.assertEqual(self.seen, [])
        for limit in (0, 51, True, "5"):
            self.assertIsNotNone(mcp_bridge._argument_error("read_decision_log", {"limit": limit}), limit)
        self.assertIsNone(mcp_bridge._argument_error("read_decision_log", {"limit": 5}))
        self.assertIsNone(mcp_bridge._argument_error("read_colab_quant_signals", {"artifact_type": "vol_surface", "ticker": "UMAC"}))
        self.assertIsNotNone(mcp_bridge._argument_error("read_colab_quant_signals", {"artifact_type": "all", "ticker": "UMAC"}))
        self.assertIsNotNone(mcp_bridge._argument_error("read_colab_quant_signals", {"artifact_type": "vol_surface"}))
        self.assertIsNone(mcp_bridge._argument_error("fetch_sec_filings", {"ticker": "UMAC", "limit": 6}))
        self.assertIsNotNone(mcp_bridge._argument_error("fetch_sec_filings", {"ticker": "UMAC", "limit": 21}))
        self.assertIsNone(mcp_bridge._argument_error("run_decision_backtest", {"limit": 25}))
        self.assertIsNone(mcp_bridge._argument_error("get_prediction_odds", {"topic": "Fed rate cut"}))
        self.assertIsNone(mcp_bridge._argument_error("perform_web_forensic_search", {"query": "NVDA earnings"}))

    def test_oversized_result_points_to_the_text_route(self):
        is_error, text = self._call(self._open(), "read_ssot", {})
        self.assertTrue(is_error)
        self.assertIn("function_calls", text)
        self.assertLess(len(text), 300)

    def test_call_limit_and_cancellation(self):
        env = self._open()
        for _ in range(mcp_bridge.MAX_CALLS_PER_RUN):
            self.assertFalse(self._call(env, "lookup_rule", {"rule_id": "A-3"})[0])
        self.assertTrue(self._call(env, "lookup_rule", {"rule_id": "A-3"})[0])
        self.assertEqual(len(self.seen), mcp_bridge.MAX_CALLS_PER_RUN)
        cancelled = self._open(cancel_check=lambda: True)
        self.assertIn("cancelled", self._call(cancelled, "lookup_rule", {"rule_id": "A-3"})[1])
        self.assertEqual(len(self.seen), mcp_bridge.MAX_CALLS_PER_RUN)

    def test_stdio_server_process_end_to_end(self):
        env = self._open()
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "lookup_rule", "arguments": {"rule_id": "A-3"}}},
                 {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "update_ssot", "arguments": {}}}]
        proc = subprocess.run([sys.executable, "-I", SERVER_PY], input="".join(json.dumps(m) + "\n" for m in lines) + "not json\n",
                              env={**os.environ, **env}, capture_output=True, text=True, encoding="utf-8", timeout=60)
        replies = {r["id"]: r for r in map(json.loads, proc.stdout.splitlines())}
        self.assertEqual(proc.stderr, "")
        self.assertEqual(replies[1]["error"]["code"], -32601)
        self.assertEqual(replies[2]["result"]["serverInfo"]["name"], "gem_readonly")
        self.assertEqual({t["name"] for t in replies[3]["result"]["tools"]}, server.TOOL_NAMES)
        self.assertEqual(replies[4]["result"]["content"][0]["text"], "RULE A-3")
        self.assertIn("error", replies[5])
        self.assertEqual(replies[None]["error"]["code"], -32700)

    def test_server_without_an_app_run_refuses(self):
        with patch.dict(os.environ):
            os.environ.pop(server.TOKEN_ENV, None)
            self.assertTrue(server.call_bridge("read_ssot", {})["isError"])
            os.environ.update({server.TOKEN_ENV: "t", server.URL_ENV: "http://example.com/call"})
            with patch.object(urllib.request, "build_opener") as opener:
                self.assertTrue(server.call_bridge("read_ssot", {})["isError"])
            opener.assert_not_called()


def _line(obj):
    return json.dumps(obj) + "\n"


def _mcp_step(server_name, tool, state="DONE"):
    return _line({"event": "step_update", "step_update": {"step_type": "tool", "step_index": 4, "state": state, "tool_name": "call_mcp_tool",
                  "tool_info": {"name": "call_mcp_tool", "parameters": {"ServerName": server_name, "ToolName": tool, "Arguments": {}}}}})


class TestRuns(unittest.TestCase):
    def setUp(self):
        base = tempfile.mkdtemp(prefix="gem_agy_ws_")
        self.addCleanup(shutil.rmtree, base, True)
        self.ws = os.path.join(base, "ws")
        os.makedirs(self.ws)
        target = patch.object(af, "agy_workspace_dir", return_value=self.ws)
        target.start()
        self.addCleanup(target.stop)
        af.drain_agy_tool_events()
        self.addCleanup(af.drain_agy_tool_events)

    def _run(self, steps, agent=None, **kwargs):
        captured = {}
        out = (_line({"event": "init", "conversation_id": CONV, "init": {"agent": agent or af.MCP_AGENT_NAME}}) + "".join(steps)
               + _line({"event": "result", "result": {"conversation_id": CONV, "status": "SUCCESS", "response": "answer"}}))

        def fake_popen(cmd, **popen_kwargs):
            captured.update(popen_kwargs, cmd=cmd)
            captured["live"] = af.READONLY_TOOL_BRIDGE._find_run((popen_kwargs.get("env") or {}).get(server.TOKEN_ENV, ""))
            proc = MagicMock(pid=7, returncode=0)
            proc.poll.return_value = 0
            proc.communicate.return_value = (out, "")
            return proc

        with patch("agent_framework.subprocess.Popen", side_effect=fake_popen), patch("agent_framework._cleanup_subprocess"), \
             patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later") as captured["delete_later"], \
             patch.object(af.llm_logger, "error"), patch.object(af.llm_logger, "warning"):
            try:
                result = af.AntigravityAgentRunner(agy_path="mock_agy.exe").run_prompt("Q", **kwargs)
            except Exception as exc:  # returned for assertions
                result = exc
        return result, captured

    def test_mcp_run_uses_its_own_agent_folder_and_token(self):
        self.addCleanup(af.READONLY_TOOL_BRIDGE.shutdown)
        listing = _line({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "list_resources"}})
        resp, cap = self._run([listing, _mcp_step("gem_readonly", "lookup_rule")], mcp_tools={"lookup_rule"})
        self.assertEqual(resp.text, "answer")
        self.assertEqual(af.drain_agy_tool_events(), [])
        self.assertEqual(cap["cwd"], self.ws + "_mcp")
        start = cap["cmd"].index("--agent")
        self.assertEqual(cap["cmd"][start:start + 4], af.agy_lockdown_args(af.MCP_AGENT_NAME))
        with open(os.path.join(cap["cwd"], ".agents", "mcp_config.json"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(list(json.loads(text)["mcpServers"]), ["gem_readonly"])
        token = cap["env"][server.TOKEN_ENV]
        self.assertNotIn(token, text + " ".join(cap["cmd"]))
        self.assertEqual(cap["live"].allowed, {"lookup_rule"})
        self.assertIsNone(af.READONLY_TOOL_BRIDGE._find_run(token))       # revoked once the run ends

    def test_any_other_completed_tool_discards_the_answer(self):
        self.addCleanup(af.READONLY_TOOL_BRIDGE.shutdown)
        builtin = _line({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "read_file"}})
        unnamed = _line({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "call_mcp_tool"}})
        for step in (_mcp_step("other_srv", "lookup_rule"), _mcp_step("gem_readonly", "update_ssot"), builtin, unnamed):
            err, cap = self._run([step], mcp_tools={"lookup_rule"})
            self.assertIsInstance(err, af.AgyToolViolation, step)
            cap["delete_later"].assert_called_once()
        err, _ = self._run([], agent=af.COUNCIL_AGENT_NAME, mcp_tools={"lookup_rule"})
        self.assertIsInstance(err, af.AgyToolViolation)

    def test_flat_name_of_a_gem_tool_is_silent_even_when_completed_but_other_servers_are_not(self):
        self.addCleanup(af.READONLY_TOOL_BRIDGE.shutdown)

        def flat(state, name="mcp_gem_readonly_read_ssot"):
            return _line({"event": "step_update", "step_update": {"step_type": "tool", "state": state, "tool_name": name}})

        resp, _ = self._run([flat("ERROR")], mcp_tools={"read_ssot"})
        self.assertEqual((resp.text, af.drain_agy_tool_events()), ("answer", []))
        resp, _ = self._run([flat("DONE")], mcp_tools={"read_ssot"})
        self.assertEqual((resp.text, af.drain_agy_tool_events()), ("answer", []))
        self._run([flat("ERROR", "mcp_other_read_ssot")], mcp_tools={"read_ssot"})
        self.assertEqual(af.drain_agy_tool_events()[0]["completed"], False)
        self.assertIsInstance(self._run([flat("DONE", "mcp_other_read_ssot")], mcp_tools={"read_ssot"})[0], af.AgyToolViolation)

    def test_other_runs_have_no_mcp_access(self):
        err, cap = self._run([_mcp_step("gem_readonly", "lookup_rule")], agent=af.COUNCIL_AGENT_NAME)
        self.assertIsInstance(err, af.AgyToolViolation)
        self.assertEqual(cap["cwd"], self.ws)
        self.assertNotIn("env", cap)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".agents", "mcp_config.json")))
        for kwargs in ({"mcp_tools": {"update_ssot"}}, {"mcp_tools": {"lookup_rule"}, "web_search": True}):
            self.assertIsInstance(self._run([], **kwargs)[0], ValueError)

    def test_bridge_failure_falls_back_to_the_tool_free_agent(self):
        with patch.object(af.READONLY_TOOL_BRIDGE, "open_run", side_effect=[OSError("no port"), RuntimeError("no thread")]):
            for _ in range(2):
                resp, cap = self._run([], agent=af.COUNCIL_AGENT_NAME, mcp_tools={"lookup_rule"})
                self.assertEqual(resp.text, "answer")
                self.assertEqual(cap["cwd"], self.ws)

    def test_a_turns_own_allowlist_limits_the_lookups(self):
        import web_server

        def names(allowed):
            calls = []
            session = af.AntigravityChatSession(MagicMock(), "SYS", [], generate_fn=lambda p, i, m, **extra: (
                calls.append(extra) or af.AntigravityResponse("done")))
            session.mcp_tools = set(server.TOOL_NAMES)
            ToolDispatcher(ToolRegistry(), MagicMock()).execute_multi_turn_session(
                session=session, initial_message="q", part_factory=MagicMock(), agent_role="Terminal Orchestrator",
                allowed_tool_names=allowed)
            return calls[0].get("mcp_tools")

        self.assertEqual(names(None), server.TOOL_NAMES)
        self.assertEqual(names(web_server.QUICK_MODE_ALLOWED_TOOLS), server.TOOL_NAMES & web_server.QUICK_MODE_ALLOWED_TOOLS)
        self.assertIsNone(names({"get_market_data"}))

    def test_orchestrator_and_subagent_sessions_pass_mcp_tools_and_render_guidance(self):
        def lookup_rule(rule_id):
            """Rule text."""

        def perform_web_forensic_search(query):
            """Web search."""

        def update_ssot(payload_json):
            """Write."""

        fw = af.AgentFramework.__new__(af.AgentFramework)
        fw.antigravity_runner = MagicMock()
        session = fw.create_chat_session("SYS", [lookup_rule, update_ssot])
        self.assertEqual(session.mcp_tools, {"lookup_rule"})

        for is_subagent in (False, True):
            calls = []
            s = af.AntigravityChatSession(
                MagicMock(),
                "SYS",
                [lookup_rule, perform_web_forensic_search],
                is_subagent=is_subagent,
                generate_fn=lambda p, i, m, **extra: calls.append((p, i, extra)) or af.AntigravityResponse("x"),
            )
            s.mcp_tools = {"lookup_rule"}
            s.send_message("a")
            prompt_sent, sys_sent, extra = calls[0]
            self.assertEqual(extra.get("mcp_tools"), {"lookup_rule"})
            # Parameter signatures and direct MCP guidance are present; Available Tools marker preserved.
            self.assertIn("\n\nAvailable Tools:\n", sys_sent)
            self.assertIn("- lookup_rule(rule_id): Rule text.", sys_sent)
            self.assertIn("- perform_web_forensic_search(query): Web search.", sys_sent)
            self.assertIn("call the `gem_readonly` MCP tools directly", sys_sent)
            self.assertNotIn('"args": {"query": "..."}', sys_sent)

    def test_create_agent_tool_enables_readonly_mcp_tools_for_subagents(self):
        def lookup_rule(rule_id):
            """Rule text."""

        def perform_web_forensic_search(query):
            """Web search."""

        def run_quant_investigation(study_type, ticker):
            """Heavy study."""

        fw = af.AgentFramework.__new__(af.AgentFramework)
        fw.antigravity_runner = MagicMock()
        fw.log = MagicMock()
        fw.cancel_check = lambda: False
        fw.load_system_instruction = lambda _path: "Base prompt"
        fw.load_temporal_anchor_prompt = lambda *_a, **_kw: ""
        fw._get_cached_subagent_response = lambda _k: None
        fw._set_cached_subagent_response = lambda _k, _v: None
        captured_kwargs = []

        def fake_gen(prompt, instruction, mode="FAST", tools=None, timeout=None, mcp_tools=None):
            captured_kwargs.append({"mcp_tools": mcp_tools, "instruction": instruction})
            return af.AntigravityResponse("Subagent analysis complete.")

        fw.generate_response_with_fallback = fake_gen
        sub_tool = fw.create_agent_tool(
            name="Bullish Advocate",
            file_path="engine_instructions/bullish_gem.md",
            agent_tools=[lookup_rule, perform_web_forensic_search, run_quant_investigation],
        )
        out = sub_tool("Check ENH_86 on NVDA")
        self.assertIn("Subagent analysis complete.", out)
        self.assertEqual(len(captured_kwargs), 1)
        self.assertEqual(captured_kwargs[0]["mcp_tools"], {"lookup_rule", "perform_web_forensic_search"})
        self.assertIn("- lookup_rule(rule_id):", captured_kwargs[0]["instruction"])
        self.assertIn("- run_quant_investigation(study_type, ticker):", captured_kwargs[0]["instruction"])


if __name__ == "__main__":
    unittest.main()
