"""
Handshake log isolation and orchestrator report style.

- Importing agent_framework attaches no file handler: unit tests that import the framework (or web_server)
  never write to the real logs/gem_handshakes.log. Runtime entry points enable the rolling file at startup.
- The orchestrator is told to keep internal rule IDs out of the user-facing Markdown report (they stay in the
  EXECUTION_PAYLOAD); subagents are unaffected.
"""

import inspect
import logging
import os
import sys
import tempfile
import unittest
from logging.handlers import TimedRotatingFileHandler
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import agent_framework as af  # noqa: E402

REAL_LOG = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logs", "gem_handshakes.log"))


def _file_handlers():
    return [h for h in af.llm_logger.handlers if isinstance(h, logging.FileHandler)]


class TestHandshakeLogIsolation(unittest.TestCase):
    def test_import_does_not_attach_the_real_log_file(self):
        import web_server  # noqa: F401  (importing the app must not enable the file either)

        real = [h for h in _file_handlers() if os.path.abspath(h.baseFilename) == REAL_LOG]
        self.assertEqual(real, [], "tests must not write to logs/gem_handshakes.log")
        self.assertFalse(af.llm_logger.propagate)

    def test_enable_attaches_rolling_file_once_and_writes(self):
        saved = list(af.llm_logger.handlers)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "sub", "handshakes.log")
        try:
            h1 = af.enable_handshake_file_logging(path)
            h2 = af.enable_handshake_file_logging(path)
            self.assertIs(h1, h2)
            self.assertIsInstance(h1, TimedRotatingFileHandler)
            self.assertEqual(sum(isinstance(h, logging.NullHandler) for h in af.llm_logger.handlers), 0)
            af.llm_logger.info("[PromptBudget] isolation check")
            h1.flush()
            with open(path, encoding="utf-8") as f:
                self.assertIn("[PromptBudget] isolation check", f.read())
        finally:
            for h in list(af.llm_logger.handlers):
                if h not in saved:
                    af.llm_logger.removeHandler(h)
                    h.close()
            for h in saved:
                if h not in af.llm_logger.handlers:
                    af.llm_logger.addHandler(h)

    def test_runtime_entry_points_enable_the_log(self):
        import main as cli_main
        import web_server

        self.assertIn("enable_handshake_file_logging()", inspect.getsource(web_server.main))
        self.assertIn("enable_handshake_file_logging()", inspect.getsource(cli_main.main))
        with open(os.path.join(os.path.dirname(__file__), "..", "python", "fetch_stocks.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("enable_handshake_file_logging()", src[src.index('if __name__ == "__main__":'):])


class TestOrchestratorReportStyle(unittest.TestCase):
    def _capture(self, is_subagent, conversation_mode=False):
        calls = []

        def gen(prompt, system, mode, **extra):
            calls.append({"prompt": prompt, "system": system})
            resp = af.AntigravityResponse("ok")
            resp.agy_conversation_id = "11111111-2222-3333-4444-555555555555"
            resp.agy_usage = {"input_tokens": 10}
            return resp

        s = af.AntigravityChatSession(MagicMock(agy_path="agy.exe"), "SYS", [], generate_fn=gen, is_subagent=is_subagent)
        s.conversation_mode = conversation_mode
        return s, calls

    def test_orchestrator_framing_and_resume_reminder_carry_the_instruction(self):
        s, calls = self._capture(is_subagent=False, conversation_mode=True)
        with unittest.mock.patch.object(af.AGY_CONVERSATION_JANITOR, "delete_later"):
            s.send_message("first")
            s.send_message("second")
        self.assertIn(af.USER_FACING_RULE_ID_INSTRUCTION, calls[0]["system"])
        self.assertEqual(calls[1]["system"], "")
        self.assertIn(af.USER_FACING_RULE_ID_INSTRUCTION, calls[1]["prompt"])
        self.assertIn("EXECUTION_PAYLOAD", af.USER_FACING_RULE_ID_INSTRUCTION)
        self.assertIn(af.AGREEMENT_SCORE_INSTRUCTION, calls[0]["system"])
        self.assertIn(af.AGREEMENT_SCORE_INSTRUCTION, calls[1]["prompt"])
        self.assertIn("risk_metrics.agreement_score_sa", af.AGREEMENT_SCORE_INSTRUCTION)

    def test_subagents_do_not_get_the_report_instruction(self):
        s, calls = self._capture(is_subagent=True)
        s.send_message("task")
        self.assertNotIn(af.USER_FACING_RULE_ID_INSTRUCTION, calls[0]["system"])
        self.assertNotIn(af.AGREEMENT_SCORE_INSTRUCTION, calls[0]["system"])


if __name__ == "__main__":
    unittest.main()
