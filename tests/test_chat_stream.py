"""
S5a live Council draft: agy stream-json parsing, the streaming subprocess reader, run_prompt's
streaming mode (final text identical to agy's result), the per-turn hub, orchestrator-only sinks,
and the GET /api/chat/stream/{turn_id} SSE endpoint. The stream is display-only; POST /api/chat
remains the authoritative answer.
"""

import asyncio
import io
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import agent_framework as af  # noqa: E402
from chat_stream import ChatStreamHub, valid_turn_id  # noqa: E402


def _line(obj):
    return json.dumps(obj) + "\n"


def _delta(text, state="ACTIVE", step_type="agent_response"):
    return _line({"event": "step_update", "step_update": {"step_type": step_type, "state": state, "text_delta": text}})


def _result(response, status="SUCCESS", error=None):
    return _line({"event": "result", "result": {"status": status, "response": response, "error": error,
                                                "usage": {"input_tokens": 100, "cache_read_tokens": 40}}})


class _FakeProc:
    """Minimal Popen stand-in for the streaming reader: stdin sink, line-iterable stdout, readable stderr."""

    def __init__(self, stdout_lines, stderr_text="", returncode=0):
        self.stdin = io.StringIO()
        self._stdin_value = None
        orig_close = self.stdin.close

        def _close():
            self._stdin_value = self.stdin.getvalue()
            orig_close()

        self.stdin.close = _close
        self.stdout = iter(stdout_lines)
        self.stderr = io.StringIO(stderr_text)
        self.returncode = returncode
        self.pid = 4242

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


class TestParseAgyStreamLine(unittest.TestCase):
    def test_delta_result_and_ignored_lines(self):
        self.assertEqual(af.parse_agy_stream_line(_delta("Hel")), {"delta": "Hel"})
        self.assertEqual(af.parse_agy_stream_line(_result("Hello"))["result"]["response"], "Hello")
        self.assertIsNone(af.parse_agy_stream_line(_delta("x", step_type="user_input")))
        self.assertEqual(af.parse_agy_stream_line(_line({"event": "init", "conversation_id": "c"})), {"init": "c"})
        self.assertIsNone(af.parse_agy_stream_line(_line({"event": "init"})))
        self.assertIsNone(af.parse_agy_stream_line("plain text, not json"))
        self.assertIsNone(af.parse_agy_stream_line(_delta("")))


class TestStreamAgyProcess(unittest.TestCase):
    def test_forwards_deltas_and_returns_result_text(self):
        seen = []
        proc = _FakeProc([_line({"event": "init"}), _delta("Bond "), _delta("yields."), _result("Bond yields.\n")], "warn")
        raw, err, final = af._stream_agy_process(proc, "PROMPT", seen.append)
        self.assertEqual(seen, ["Bond ", "yields."])
        self.assertEqual(final["text"], "Bond yields.\n")
        self.assertEqual(final["status"], "SUCCESS")
        self.assertEqual(final["usage"]["cache_read_tokens"], 40)
        self.assertEqual(proc._stdin_value, "PROMPT")
        self.assertEqual(err, "warn")
        self.assertIn('"event": "result"', raw)

    def test_without_result_uses_joined_deltas_and_non_json_uses_raw(self):
        _, _, final = af._stream_agy_process(_FakeProc([_delta("a"), _delta("b")]), "P", lambda t: None)
        self.assertEqual((final["text"], final["status"]), ("ab", None))
        _, _, plain = af._stream_agy_process(_FakeProc(["legacy text output\n"]), "P", lambda t: None)
        self.assertEqual(plain["text"], "legacy text output\n")

    def test_sink_errors_never_break_the_turn(self):
        def bad_sink(_):
            raise RuntimeError("display failed")
        _, _, final = af._stream_agy_process(_FakeProc([_delta("x"), _result("x")]), "P", bad_sink)
        self.assertEqual(final["text"], "x")


class TestRunPromptStreaming(unittest.TestCase):
    def _run(self, lines, **kwargs):
        captured = {}

        def fake_popen(cmd, **popen_kwargs):
            captured["cmd"] = list(cmd)
            return _FakeProc(lines)

        runner = af.AntigravityAgentRunner(agy_path="mock_agy.exe")
        with patch("agent_framework.subprocess.Popen", side_effect=fake_popen), \
             patch("agent_framework._cleanup_subprocess"), \
             patch.object(af.llm_logger, "info"):
            resp = runner.run_prompt("Analyze SPY", system_instruction="SYS", mode="FAST", **kwargs)
        return resp, captured["cmd"]

    def test_streaming_returns_final_result_text_and_uses_stream_json(self):
        seen = []
        resp, cmd = self._run([_delta("Draft "), _delta("text"), _result("Final authoritative text")], on_text_delta=seen.append)
        self.assertEqual(resp.text, "Final authoritative text")
        self.assertEqual(seen, ["Draft ", "text"])
        self.assertEqual(cmd[-2:], ["--output-format", "stream-json"])
        self.assertIn("--sandbox", cmd)

    def test_stream_error_result_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._run([_result("", status="ERROR", error="model overloaded")], on_text_delta=lambda t: None)
        self.assertIn("model overloaded", str(ctx.exception))

    def test_non_streaming_uses_json_output_and_keeps_plain_text_fallback(self):
        mock_proc = MagicMock()
        mock_proc.pid, mock_proc.returncode = 1, 0
        mock_proc.poll.return_value = 0
        mock_proc.communicate.return_value = ("plain reply", "")
        captured = {}

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = list(cmd)
            return mock_proc

        runner = af.AntigravityAgentRunner(agy_path="mock_agy.exe")
        with patch("agent_framework.subprocess.Popen", side_effect=fake_popen), patch("agent_framework._cleanup_subprocess"):
            resp = runner.run_prompt("Q", system_instruction="SYS")
        self.assertEqual(resp.text, "plain reply")          # non-JSON output used verbatim
        self.assertEqual(captured["cmd"][-2:], ["--output-format", "json"])
        self.assertIsNone(resp.agy_conversation_id)


class TestAgyWorkspaceIsolation(unittest.TestCase):
    """agy must never run inside the repo: it would load the engineering .agents/ Stop hook (stage gate
    after every Council answer, ~24 s) and engineering rules (~3,200 tokens)."""

    def test_workspace_is_outside_repo_and_has_no_agent_hooks_above_it(self):
        repo = os.path.normcase(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
        ws = os.path.normcase(os.path.abspath(af.agy_workspace_dir()))
        self.assertTrue(os.path.isdir(ws))
        self.assertFalse(ws == repo or ws.startswith(repo + os.sep), ws)
        # A user-level ~/.agents (skills only) is loaded by agy from any cwd; what must never sit above the
        # Council workspace is an Antigravity hooks file such as the repo's Stop-hook stage gate.
        probe = ws
        while True:
            self.assertFalse(os.path.isfile(os.path.join(probe, ".agents", "hooks.json")), f".agents/hooks.json above agy workspace at {probe}")
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent

    def test_run_prompt_launches_agy_in_the_isolated_workspace(self):
        captured = {}

        def fake_popen(cmd, **kwargs):
            captured.update(kwargs)
            return _FakeProc([_result("ok")])

        with patch("agent_framework.subprocess.Popen", side_effect=fake_popen), patch("agent_framework._cleanup_subprocess"):
            af.AntigravityAgentRunner(agy_path="mock_agy.exe").run_prompt("Q", on_text_delta=lambda t: None)
        self.assertEqual(captured["cwd"], af.agy_workspace_dir())


class TestSessionStreamSink(unittest.TestCase):
    def _session(self, is_subagent):
        runner = MagicMock()
        runner.run_prompt.side_effect = lambda prompt, **kw: (kw.get("on_text_delta") and kw["on_text_delta"]("Hi")) or af.AntigravityResponse("Final")
        s = af.AntigravityChatSession(runner, "SYS", [], is_subagent=is_subagent)
        events = []
        s.stream_sink = events.append
        return s, runner, events

    def test_orchestrator_streams_rounds_and_deltas(self):
        s, runner, events = self._session(is_subagent=False)
        s.send_message("first")
        s.send_message("second")
        self.assertEqual(events, [{"type": "round", "round": 1}, {"type": "delta", "text": "Hi"},
                                  {"type": "round", "round": 2}, {"type": "delta", "text": "Hi"}])
        self.assertIn("on_text_delta", runner.run_prompt.call_args.kwargs)

    def test_subagents_never_stream(self):
        s, runner, events = self._session(is_subagent=True)
        s.send_message("task")
        self.assertEqual(events, [])
        self.assertNotIn("on_text_delta", runner.run_prompt.call_args.kwargs)

    def test_no_sink_means_no_streaming(self):
        s, runner, _ = self._session(is_subagent=False)
        s.stream_sink = None
        s.send_message("task")
        self.assertNotIn("on_text_delta", runner.run_prompt.call_args.kwargs)


class TestChatStreamHub(unittest.TestCase):
    def test_turn_id_validation(self):
        self.assertTrue(valid_turn_id("turn-1764700000000-3-ab12cd"))
        for bad in ("", "../etc", "a b", "x" * 101, None, 5):
            self.assertFalse(valid_turn_id(bad), bad)

    def test_backlog_live_events_and_done(self):
        hub = ChatStreamHub()

        async def scenario():
            hub.publish("t1", {"type": "round", "round": 1})
            hub.publish("t1", {"type": "delta", "text": "early"})
            queue, backlog = hub.subscribe("t1")
            hub.publish("t1", {"type": "delta", "text": "late"})
            hub.finish("t1")
            live = [await asyncio.wait_for(queue.get(), 1), await asyncio.wait_for(queue.get(), 1)]
            return backlog, live

        backlog, live = asyncio.run(scenario())
        self.assertEqual([e.get("text") for e in backlog], [None, "early"])
        self.assertEqual(live, [{"type": "delta", "text": "late"}, {"type": "done"}])
        hub.publish("t1", {"type": "delta", "text": "after done"})
        self.assertEqual(hub.snapshot("t1")[-1], {"type": "done"})

    def test_ignores_invalid_ids_and_empty_deltas_and_evicts_old_turns(self):
        hub = ChatStreamHub(max_turns=2)
        hub.publish("bad id", {"type": "delta", "text": "x"})
        self.assertIsNone(hub.snapshot("bad id"))
        hub.publish("a", {"type": "delta", "text": ""})
        self.assertEqual(hub.snapshot("a"), [])
        hub.publish("b", {"type": "delta", "text": "b"})
        hub.publish("c", {"type": "delta", "text": "c"})
        self.assertIsNone(hub.snapshot("a"))


class TestChatStreamEndpoint(unittest.TestCase):
    def test_sse_replays_finished_turn_and_rejects_bad_ids(self):
        from fastapi.testclient import TestClient
        import web_server

        tid = "turn-test-sse-1"
        web_server.CHAT_STREAM_HUB.publish(tid, {"type": "round", "round": 1})
        web_server.CHAT_STREAM_HUB.publish(tid, {"type": "delta", "text": "Draft <b>text</b>"})
        web_server.CHAT_STREAM_HUB.finish(tid)
        client = TestClient(web_server.app)
        res = client.get(f"/api/chat/stream/{tid}")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.headers["content-type"].startswith("text/event-stream"))
        events = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]
        self.assertEqual(events, [{"type": "round", "round": 1}, {"type": "delta", "text": "Draft <b>text</b>"}, {"type": "done"}])
        self.assertEqual(client.get("/api/chat/stream/bad%20id").status_code, 422)


if __name__ == "__main__":
    unittest.main()
