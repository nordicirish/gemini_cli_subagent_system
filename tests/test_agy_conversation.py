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
import shutil
import subprocess
import sys
import tempfile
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

    def _agy_store(self):
        root = tempfile.mkdtemp(prefix="gem_agy_data_")
        self.addCleanup(shutil.rmtree, root, True)
        os.makedirs(os.path.join(root, "conversations"))
        for conv in (CONV_A, CONV_B):
            os.makedirs(os.path.join(root, "brain", conv, ".system_generated", "logs"))
            with open(os.path.join(root, "brain", conv, ".system_generated", "logs", "transcript.jsonl"), "w") as f:
                f.write("{}")
        target = patch.object(af, "agy_data_dir", return_value=root)
        target.start()
        self.addCleanup(target.stop)
        return root

    def _clean(self, returncode, ids):
        janitor = af.AgyConversationJanitor()
        janitor.agy_path = "agy.exe"
        done = SimpleNamespace(returncode=returncode, stdout="", stderr="not found")
        with patch("agent_framework.subprocess.run", return_value=done), patch.object(af.llm_logger, "warning"):
            return janitor.delete_now(ids)

    def test_transcript_folder_is_removed_with_its_conversation_only(self):
        root = self._agy_store()
        self.assertTrue(self._clean(0, [CONV_A, "..", "bogus"]))
        self.assertEqual(os.listdir(os.path.join(root, "brain")), [CONV_B])   # nobody else's folder is touched

    def test_failed_clean_keeps_the_folder_of_a_live_conversation(self):
        root = self._agy_store()
        with open(os.path.join(root, "conversations", f"{CONV_A}.db"), "w") as f:
            f.write("live")
        self.assertFalse(self._clean(1, [CONV_A, CONV_B]))
        self.assertEqual(os.listdir(os.path.join(root, "brain")), [CONV_A])   # B was already gone from agy

    def test_one_unknown_id_does_not_keep_the_others(self):
        root = self._agy_store()
        janitor = af.AgyConversationJanitor()
        janitor.agy_path = "agy.exe"

        def clean(cmd, **_kwargs):
            return SimpleNamespace(returncode=0 if cmd[4:] == [CONV_A] else 1, stdout="", stderr="not found")

        with patch("agent_framework.subprocess.run", side_effect=clean), patch.object(af.llm_logger, "warning"):
            self.assertFalse(janitor.delete_now([CONV_A, CONV_B]))
        self.assertEqual(janitor.deleted, 1)
        self.assertEqual(os.listdir(os.path.join(root, "brain")), [])

    def _workspace(self):
        ws = os.path.join(tempfile.mkdtemp(prefix="gem_agy_ws_"), "ws")
        self.addCleanup(shutil.rmtree, os.path.dirname(ws), True)
        target = patch.object(af, "agy_workspace_dir", return_value=ws)
        target.start()
        self.addCleanup(target.stop)
        return ws + "_open"

    def test_leftovers_of_a_stopped_process_are_deleted_at_the_next_start(self):
        root, markers = self._agy_store(), self._workspace()
        dead = subprocess.Popen([sys.executable, "-c", ""])
        dead.wait()
        janitor = af.AgyConversationJanitor()
        with patch.object(af.os, "getpid", return_value=dead.pid):
            janitor.track(CONV_A)
        janitor.track(CONV_B)                                             # this running process
        janitor.track("../escape")
        self.assertEqual(sorted(os.listdir(markers)), [CONV_A, CONV_B])
        with patch.object(janitor, "delete_later") as delete_later:
            self.assertEqual(janitor.sweep_leftovers("agy.exe"), 1)
        delete_later.assert_called_once_with(CONV_A, agy_path="agy.exe")
        self.assertIn(CONV_A, os.listdir(markers))                         # noted until really gone
        self.assertTrue(self._clean(0, [CONV_A]))
        self.assertEqual(os.listdir(markers), [CONV_B])
        self.assertEqual(os.listdir(os.path.join(root, "brain")), [CONV_B])

    def test_sweep_ignores_unnoted_conversations_and_drops_stale_notes(self):
        self._agy_store()                                                 # A and B exist in agy, neither noted
        markers = self._workspace()
        janitor = af.AgyConversationJanitor()
        gone = "99999999-2222-3333-4444-555555555555"
        with patch.object(af.os, "getpid", return_value=0):
            janitor.track(gone)
        with patch.object(janitor, "delete_later") as delete_later:
            self.assertEqual(janitor.sweep_leftovers("agy.exe"), 0)
        delete_later.assert_not_called()
        self.assertEqual(os.listdir(markers), [])

    def test_failed_folder_removal_is_retried_next_start(self):
        self._agy_store()
        markers = self._workspace()
        af.AgyConversationJanitor().track(CONV_A)
        with patch.object(af.shutil, "rmtree", side_effect=OSError("locked")):
            self._clean(0, [CONV_A])
        self.assertEqual(os.listdir(markers), [CONV_A])

    def test_running_process_check(self):
        self.assertTrue(af._process_is_running(os.getpid()))
        self.assertFalse(af._process_is_running(0))

    def test_cancelled_and_timed_out_runs_delete_their_conversation(self):
        script = ("import json,time,sys\n"
                  f"print(json.dumps({{'event':'init','conversation_id':'{CONV_A}','init':{{'agent':'gem-council'}}}}),flush=True)\n"
                  "time.sleep(60)\n")
        markers = self._workspace()
        real_popen = subprocess.Popen

        def fake_agy(_cmd, **kwargs):
            kwargs.pop("cwd")
            return real_popen([sys.executable, "-c", script], **kwargs)

        for streaming in (True, False):
            for resumed in (None, CONV_A):
                for stop in ("timeout", "cancel"):
                    started = time.monotonic()
                    kwargs = {"timeout": 1.5} if stop == "timeout" else {"cancel_check": lambda t=started: time.monotonic() - t > 1.5}
                    if streaming:
                        kwargs["on_text_delta"] = lambda _t: None
                    with patch("agent_framework.subprocess.Popen", side_effect=fake_agy), \
                         patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later") as delete_later:
                        with self.assertRaises((TimeoutError, RuntimeError)):
                            af.AntigravityAgentRunner(agy_path="agy.exe").run_prompt(
                                "Q", conversation_id=resumed, keep_conversation=True, **kwargs)
                    label = (streaming, resumed, stop)
                    if resumed:
                        delete_later.assert_not_called()                   # its session still owns it
                    else:
                        self.assertEqual([c.args[0] for c in delete_later.call_args_list], [CONV_A], label)
        self.assertEqual(os.listdir(markers), [CONV_A])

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
        self.assertEqual(cmd[-2:], ["--output-format", "stream-json"])  # single-JSON output still parsed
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


class TestSplitFirstTurn(unittest.TestCase):
    """A new conversation whose single first message would pass the cap goes as setup + request (2026-12-20)."""

    PACKET = {"tickers": [{"ticker": f"T{i}", "price": 100 + i} for i in range(60)], "ssot": {"cash": "1000.00"}}

    def setUp(self):
        self.calls, self.replies, self.streamed = [], [], []

        def generate(prompt, system, mode, **extra):
            self.calls.append({"prompt": prompt, "system": system, "extra": extra})
            reply = self.replies.pop(0) if self.replies else {}
            if isinstance(reply, Exception):
                raise reply
            resp = af.AntigravityResponse(reply.get("text", "answer"))
            resp.agy_conversation_id = reply.get("conv", CONV_A)
            resp.agy_usage = {"input_tokens": 50_000}
            return resp

        self.session = af.AntigravityChatSession(MagicMock(agy_path="agy.exe"), "SYSTEM RULES v1 " + "R" * 1_500, [],
                                                 generate_fn=generate)
        self.session.conversation_mode = True
        self.session.stream_sink = self.streamed.append
        self.message = ("[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]\n```json\n" + json.dumps(self.PACKET, separators=(",", ":"))
                        + "\n```\n[END_DATA_PACKET]\n[USER_QUERY]: review my portfolio")
        for target in (patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later"), patch.object(af, "MAX_AGY_STDIN_BYTES", 3_000)):
            mock = target.start()
            self.addCleanup(target.stop)
            if not isinstance(mock, int):
                self.delete_later = mock

    def _send(self, message=None):
        with patch.object(af.llm_logger, "info") as info, patch.object(af.llm_logger, "warning") as warn:
            resp = self.session.send_message(message or self.message)
        return resp, info, warn

    def test_under_the_cap_sends_one_message(self):
        with patch.object(af, "MAX_AGY_STDIN_BYTES", 10**9):
            self._send()
        self.assertEqual(len(self.calls), 1)
        self.assertNotEqual(self.calls[0]["prompt"], af.SPLIT_SETUP_PROMPT)

    def test_over_the_cap_sends_setup_then_whole_request(self):
        self.replies = [{"text": "READY"}, {"text": "analysis"}]
        resp, info, _ = self._send()
        setup, request = self.calls
        self.assertEqual(setup["prompt"], af.SPLIT_SETUP_PROMPT)
        self.assertIn("SYSTEM RULES v1", setup["system"])
        self.assertIn("function_calls", setup["system"])                 # tools travel with the setup
        self.assertEqual(setup["extra"], {"keep_conversation": True,       # not streamed, new conversation,
                                          "timeout": af.SPLIT_SETUP_TIMEOUT_SECONDS})  # short wait for READY
        self.assertNotIn("timeout", request["extra"])                      # request keeps the turn timeout
        self.assertEqual(request["system"], "")
        self.assertEqual(request["extra"]["conversation_id"], CONV_A)
        self.assertTrue(request["extra"]["keep_conversation"])
        self.assertIn("on_text_delta", request["extra"])
        self.assertTrue(request["prompt"].startswith(af.SPLIT_REQUEST_HEADER))
        body = request["prompt"]
        packet = json.loads(body[body.index("```json\n") + 8:body.index("\n```\n[END_DATA_PACKET]")])
        self.assertEqual(packet, self.PACKET)                             # whole, nothing shed
        self.assertIn("[USER_QUERY]: review my portfolio", body)
        self.assertIn("EXECUTION_PAYLOAD", body)                           # format reminder
        self.assertEqual(resp.text, "analysis")
        self.assertEqual([h.parts[0].text for h in self.session.history], ["analysis"])  # setup not in history
        self.assertIn("split first turn", info.call_args_list[-1][0][0])
        self.assertEqual(self.session.agy_conversation_id, CONV_A)
        self.delete_later.assert_not_called()

    def test_next_turn_resumes_with_only_new_material(self):
        self.replies = [{"text": "READY"}, {"text": "analysis"}, {"text": "more"}]
        self._send()
        self._send("[DATA_PACKET 2] [USER_QUERY]: and AMD?")
        third = self.calls[2]
        self.assertEqual(third["extra"]["conversation_id"], CONV_A)
        self.assertEqual(third["system"], "")
        self.assertTrue(third["prompt"].startswith("[DATA_PACKET 2] [USER_QUERY]: and AMD?"))

    def test_setup_failure_falls_back_to_one_bounded_message(self):
        for setup_reply in (RuntimeError("agy crashed"), TimeoutError("slow"), {"text": "Sure, what next?"}, {"text": "READY", "conv": None}):
            self.calls.clear()
            self.delete_later.reset_mock()
            self.session.agy_conversation_id = None
            self.replies = [setup_reply, {"text": "single", "conv": CONV_B}]
            resp, _, warn = self._send()
            self.assertEqual(len(self.calls), 2, setup_reply)
            fallback = self.calls[1]
            self.assertIn("SYSTEM RULES v1", fallback["system"])
            self.assertNotIn("conversation_id", fallback["extra"])
            self.assertIn("[SYSTEM AUTO-INJECT", fallback["prompt"])       # later rounds carry an earlier-exchange recap
            self.assertNotIn(af.SPLIT_REQUEST_HEADER, fallback["prompt"])
            self.assertEqual(resp.text, "single")
            self.assertEqual(self.session.agy_conversation_id, CONV_B)
            self.assertIn("split setup", warn.call_args[0][0])
            if isinstance(setup_reply, dict) and setup_reply.get("conv", CONV_A):
                self.delete_later.assert_called_once_with(CONV_A, agy_path="agy.exe")  # no-READY conversation removed

    def test_request_failure_retires_and_falls_back(self):
        self.replies = [{"text": "READY"}, RuntimeError("conversation not found"), {"text": "single", "conv": CONV_B}]
        resp, _, warn = self._send()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(resp.text, "single")
        self.delete_later.assert_called_once_with(CONV_A, agy_path="agy.exe")
        self.assertIn("split request failed", warn.call_args[0][0])
        self.assertEqual(self.session.agy_conversation_id, CONV_B)

    def test_cancellation_is_never_retried(self):
        for replies, n_calls in (([RuntimeError("Operation cancelled by user.")], 1),
                                 ([{"text": "READY"}, RuntimeError("Operation cancelled by user.")], 2),
                                 ([{"text": "READY"}, TimeoutError("timed out")], 2)):
            self.calls.clear()
            self.session.agy_conversation_id = None
            self.replies = list(replies)
            with self.assertRaises(type(replies[-1])):
                self._send()
            self.assertEqual(len(self.calls), n_calls)

    def test_subagents_never_split(self):
        calls = []
        gen = lambda p, s, m, **extra: calls.append((p, extra)) or af.AntigravityResponse("x")  # noqa: E731
        sub = af.AntigravityChatSession(MagicMock(), "SYS " + "R" * 5_000, [], generate_fn=gen, is_subagent=True)
        sub.conversation_mode = True
        sub.send_message(self.message)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], {})

    def test_turn_usage_counts_both_calls(self):
        fw = af.AgentFramework.__new__(af.AgentFramework)
        fw.antigravity_runner = MagicMock(agy_path="agy.exe")
        fw.log = lambda *a, **k: None
        fw._log_handshake = lambda *a, **k: None
        fw.cancel_check = None
        fw.turn_usage = {"prompt_tokens": 0, "candidates_tokens": 0}
        texts = iter(["READY", "analysis"])

        def run_prompt(prompt, **kwargs):
            resp = af.AntigravityResponse(next(texts))
            resp.agy_conversation_id = CONV_A
            resp.agy_usage = {"input_tokens": 1}
            resp.usage_metadata = SimpleNamespace(prompt_token_count=1_000, candidates_token_count=5, is_estimated=False)
            return resp

        fw.antigravity_runner.run_prompt.side_effect = run_prompt
        session = af.AgentFramework.create_chat_session(fw, "SYSTEM RULES v1 " + "R" * 1_500, [])
        with patch.object(af.llm_logger, "info"):
            session.send_message(self.message)
        self.assertEqual(fw.antigravity_runner.run_prompt.call_count, 2)
        setup_kw, request_kw = (c.kwargs for c in fw.antigravity_runner.run_prompt.call_args_list)
        self.assertEqual(setup_kw["timeout"], af.SPLIT_SETUP_TIMEOUT_SECONDS)
        self.assertEqual(request_kw["timeout"], session.turn_timeout)
        self.assertEqual(fw.turn_usage["prompt_tokens"], 2_000)
        self.assertEqual(fw.turn_usage["candidates_tokens"], 10)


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
