"""
S5b: resumable agy conversation for the Council orchestrator and cleanup of agy's saved conversations.

- run_prompt asks agy for JSON output, returns the same final text (plain text still used verbatim),
  reports conversation id + real token usage, resumes with --conversation, and schedules deletion of
  every conversation it creates unless asked to keep it.
- The janitor deletes only validated conversation IDs (never a blanket clean).
- The orchestrator session sends the full prompt once, then only new material on the same conversation;
  it restarts on instruction/rule changes, size or age limits, and resume failures (one retry), but
  never retries cancellations. Subagents stay stateless.
"""

import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import agent_framework as af  # noqa: E402

CONV_A = "11111111-2222-3333-4444-555555555555"
CONV_B = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _json_out(response, conv=CONV_A, status="SUCCESS", input_tokens=50_000, cache=40_000, error=None):
    return json.dumps({"conversation_id": conv, "status": status, "response": response, "error": error,
                       "usage": {"input_tokens": input_tokens, "cache_read_tokens": cache, "output_tokens": 10}})


def _mock_proc(stdout, rc=0):
    proc = MagicMock()
    proc.pid, proc.returncode = 7, rc
    proc.poll.return_value = rc
    proc.communicate.return_value = (stdout, "")
    return proc


class TestJanitor(unittest.TestCase):
    def test_validates_ids_and_deletes_by_id_only(self):
        janitor = af.AgyConversationJanitor()
        self.assertFalse(janitor.delete_later("not-a-uuid --older-than 0d", agy_path="agy.exe"))
        self.assertFalse(janitor.delete_later(None))
        janitor.agy_path = "agy.exe"
        with patch("agent_framework.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run:
            self.assertTrue(janitor.delete_now([CONV_A, "bogus", CONV_B]))
        args = run.call_args[0][0]
        self.assertEqual(args, ["agy.exe", "conversations", "clean", "--yes", CONV_A, CONV_B])
        self.assertEqual(run.call_args.kwargs["cwd"], af.agy_workspace_dir())
        self.assertEqual(janitor.deleted, 2)

    def test_failures_are_logged_not_raised(self):
        janitor = af.AgyConversationJanitor()
        janitor.agy_path = "agy.exe"
        with patch("agent_framework.subprocess.run", side_effect=OSError("agy gone")), patch.object(af.llm_logger, "warning") as warn:
            self.assertFalse(janitor.delete_now([CONV_A]))
        self.assertIn("could not delete", warn.call_args[0][0])
        self.assertFalse(af.AgyConversationJanitor().delete_now([CONV_A]))  # no agy path known yet

    def test_background_batching(self):
        janitor = af.AgyConversationJanitor()
        janitor.BATCH_DELAY_SECONDS = 0.01
        with patch.object(janitor, "delete_now", return_value=True) as delete_now:
            janitor.delete_later(CONV_A, agy_path="agy.exe")
            janitor.delete_later(CONV_A, agy_path="agy.exe")  # de-duplicated
            janitor.delete_later(CONV_B, agy_path="agy.exe")
            for _ in range(200):
                if delete_now.called:
                    break
                time.sleep(0.01)
        self.assertEqual(delete_now.call_args[0][0], [CONV_A, CONV_B])


class TestParseJsonOutput(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(af.parse_agy_json_output(_json_out("hi"))["response"], "hi")
        self.assertEqual(af.parse_agy_json_output(json.dumps({"result": json.loads(_json_out("x"))}))["response"], "x")
        self.assertIsNone(af.parse_agy_json_output("plain text reply"))
        self.assertIsNone(af.parse_agy_json_output('{"not": "a result"}'))
        self.assertIsNone(af.parse_agy_json_output("{broken"))


class TestRunPromptConversation(unittest.TestCase):
    def _run(self, stdout, rc=0, **kwargs):
        captured = {}

        def fake_popen(cmd, **popen_kwargs):
            captured["cmd"] = list(cmd)
            return _mock_proc(stdout, rc)

        runner = af.AntigravityAgentRunner(agy_path="mock_agy.exe")
        with patch("agent_framework.subprocess.Popen", side_effect=fake_popen), \
             patch("agent_framework._cleanup_subprocess"), \
             patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later") as delete_later:
            try:
                resp = runner.run_prompt("Q", system_instruction="SYS", **kwargs)
            except Exception as exc:  # returned for assertions
                resp = exc
        return resp, captured["cmd"], delete_later

    def test_json_result_text_usage_and_cleanup(self):
        resp, cmd, delete_later = self._run(_json_out("Final answer\n"))
        self.assertEqual(resp.text, "Final answer")
        self.assertEqual(resp.agy_conversation_id, CONV_A)
        self.assertEqual(resp.agy_usage["cache_read_tokens"], 40_000)
        self.assertEqual(cmd[-2:], ["--output-format", "json"])
        self.assertNotIn("--conversation", cmd)
        delete_later.assert_called_once()
        self.assertEqual(delete_later.call_args[0][0], CONV_A)

    def test_keep_and_resume(self):
        resp, cmd, delete_later = self._run(_json_out("ok", conv=CONV_B), conversation_id=CONV_B, keep_conversation=True)
        self.assertEqual(cmd[cmd.index("--conversation") + 1], CONV_B)
        delete_later.assert_not_called()
        self.assertEqual(resp.agy_conversation_id, CONV_B)

    def test_invalid_conversation_id_is_rejected_before_launch(self):
        runner = af.AntigravityAgentRunner(agy_path="mock_agy.exe")
        with patch("agent_framework.subprocess.Popen") as popen:
            with self.assertRaises(ValueError):
                runner.run_prompt("Q", conversation_id="x; rm -rf /")
        popen.assert_not_called()

    def test_error_result_raises_but_still_cleans_up(self):
        err, _, delete_later = self._run(_json_out("", status="ERROR", error="quota exhausted"))
        self.assertIsInstance(err, RuntimeError)
        self.assertIn("quota exhausted", str(err))
        delete_later.assert_called_once()
        self.assertEqual(delete_later.call_args[0][0], CONV_A)


def _tool_result_message():
    return [SimpleNamespace(function_response=SimpleNamespace(name="lookup_rule", response={"text": "MANDATE_48 ..."}))]


class TestOrchestratorConversation(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.replies = []

        def generate(prompt, system, mode, **extra):
            self.calls.append({"prompt": prompt, "system": system, "extra": extra})
            reply = self.replies.pop(0) if self.replies else {}
            if isinstance(reply, Exception):
                raise reply
            resp = af.AntigravityResponse(reply.get("text", "answer"))
            resp.agy_conversation_id = reply.get("conv", CONV_A)
            resp.agy_usage = {"input_tokens": reply.get("tokens", 50_000)}
            return resp

        self.session = af.AntigravityChatSession(MagicMock(agy_path="agy.exe"), "SYSTEM RULES v1", [], generate_fn=generate)
        self.session.conversation_mode = True
        self.janitor = patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later")
        self.delete_later = self.janitor.start()
        self.addCleanup(self.janitor.stop)

    def test_full_prompt_once_then_only_new_material(self):
        self.session.send_message("[DATA_PACKET 1] [USER_QUERY]: review NVDA")
        self.session.send_message(_tool_result_message())
        self.session.send_message("[DATA_PACKET 2] [USER_QUERY]: and AMD?")
        first, second, third = self.calls
        self.assertIn("SYSTEM RULES v1", first["system"])
        self.assertEqual(first["extra"], {"keep_conversation": True})
        self.assertEqual(second["system"], "")
        self.assertEqual(second["extra"]["conversation_id"], CONV_A)
        self.assertTrue(second["prompt"].startswith("Tool execution results:"))
        self.assertNotIn("DATA_PACKET 1", second["prompt"])        # no replay on resume
        self.assertTrue(third["prompt"].startswith("[DATA_PACKET 2] [USER_QUERY]: and AMD?"))
        self.assertIn("EXECUTION_PAYLOAD", third["prompt"])          # format reminder
        self.assertEqual(self.session.agy_conversation_id, CONV_A)
        self.delete_later.assert_not_called()

    def test_rule_change_starts_a_fresh_conversation_and_retires_the_old(self):
        self.session.send_message("q1")
        self.session.sys_instruction = "SYSTEM RULES v2"
        self.replies = [{"conv": CONV_B}]
        self.session.send_message("q2")
        self.assertIn("SYSTEM RULES v2", self.calls[1]["system"])
        self.assertNotIn("conversation_id", self.calls[1]["extra"])
        self.delete_later.assert_called_once_with(CONV_A, agy_path="agy.exe")
        self.assertEqual(self.session.agy_conversation_id, CONV_B)

    def test_size_and_age_limits(self):
        self.replies = [{"tokens": af.CONVERSATION_MAX_INPUT_TOKENS + 1}, {"conv": CONV_B}]
        self.session.send_message("q1")
        self.session.send_message("q2")
        self.assertNotIn("conversation_id", self.calls[1]["extra"])
        self.session._conv_started_at -= af.CONVERSATION_MAX_AGE_SECONDS + 1
        self.session.send_message("q3")
        self.assertNotIn("conversation_id", self.calls[2]["extra"])

    def test_resume_failure_retries_once_fresh(self):
        self.session.send_message("q1")
        self.replies = [RuntimeError("conversation not found"), {"conv": CONV_B}]
        with patch.object(af.llm_logger, "warning"):
            resp = self.session.send_message("q2")
        self.assertEqual(resp.text, "answer")
        self.assertEqual(self.calls[1]["extra"]["conversation_id"], CONV_A)
        self.assertNotIn("conversation_id", self.calls[2]["extra"])
        self.assertIn("SYSTEM RULES v1", self.calls[2]["system"])
        self.assertEqual(self.session.agy_conversation_id, CONV_B)

    def test_cancellation_and_timeouts_are_not_retried(self):
        self.session.send_message("q1")
        for exc in (RuntimeError("Operation cancelled by user."), TimeoutError("timed out")):
            self.replies = [exc]
            before = len(self.calls)
            with self.assertRaises(type(exc)):
                self.session.send_message("q")
            self.assertEqual(len(self.calls), before + 1)

    def test_retire_conversation_deletes_it(self):
        self.session.send_message("q1")
        self.session.retire_conversation("chat reset")
        self.assertIsNone(self.session.agy_conversation_id)
        self.delete_later.assert_called_once_with(CONV_A, agy_path="agy.exe")

    def test_subagents_and_non_conversation_sessions_stay_stateless(self):
        for is_subagent, mode in ((True, True), (False, False)):
            calls = []
            gen = lambda p, s, m, **extra: calls.append(extra) or af.AntigravityResponse("x")  # noqa: E731
            s = af.AntigravityChatSession(MagicMock(), "SYS", [], generate_fn=gen, is_subagent=is_subagent)
            s.conversation_mode = mode
            s.send_message("a")
            s.send_message("b")
            self.assertEqual(calls, [{}, {}])

    def test_create_chat_session_enables_conversation_mode_for_the_orchestrator(self):
        fw = af.AgentFramework.__new__(af.AgentFramework)
        fw.antigravity_runner = MagicMock()
        session = af.AgentFramework.create_chat_session(fw, "SYS", [])
        self.assertTrue(session.conversation_mode)
        self.assertFalse(session.is_subagent)


class TestWebServerRetiresConversations(unittest.TestCase):
    def test_reset_chat_retires_the_previous_conversation(self):
        import web_server

        old = web_server.global_chat_session
        spy = MagicMock()
        web_server.global_chat_session = spy
        try:
            web_server.reset_chat()
        finally:
            web_server.global_chat_session = old
        spy.retire_conversation.assert_called_once_with("chat reset")


if __name__ == "__main__":
    unittest.main()
