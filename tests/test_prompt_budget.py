"""
S0 prompt-budget measurement: describe_prompt_budget() classifies how rules.md fared in each bounded
prompt (full / compacted / omitted / none), describe_data_packet() sizes each DATA_PACKET section, and
_build_bounded_prompt() logs one [PromptBudget] line without changing the prompt it returns.
"""

import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import agent_framework as af  # noqa: E402

AOI = "ANALYTICAL OUTPUT INSTRUCTION"
RULES = "## Owner-Approved Amendments\n- A-1 rule\n" + "\n".join(f"## Section {i}\n" + "x" * 400 for i in range(40))


def _sys_instruction(rules: str = RULES) -> str:
    return f"TERMINAL BASE\n\n{af._KB_MARKER}\n{rules}\n\nAvailable Tools:\n- tool_a"


class TestDescribePromptBudget(unittest.TestCase):
    def _mode(self, si, prompt, max_bytes):
        final = af._build_bounded_prompt_unlogged(AOI, si, prompt, max_bytes)
        return af.describe_prompt_budget(si, prompt, final, max_bytes), final

    def test_full_when_everything_fits(self):
        b, final = self._mode(_sys_instruction(), "question", 90_000)
        self.assertEqual(b["rules_mode"], "full")
        self.assertEqual(b["final_bytes"], len(final.encode("utf-8")))
        self.assertGreater(b["rules_bytes"], 16_000)
        self.assertEqual(b["prompt_bytes"], len("question"))

    def test_compacted_when_rules_partly_fit(self):
        b, _ = self._mode(_sys_instruction(), "question", 8_000)
        self.assertEqual(b["rules_mode"], "compacted")

    def test_omitted_when_prompt_leaves_no_room(self):
        b, _ = self._mode(_sys_instruction(), "P" * 7_500, 8_000)
        self.assertIn(b["rules_mode"], ("omitted", "dropped"))

    def test_none_without_knowledge_base(self):
        b, _ = self._mode("SUBAGENT INSTRUCTION ONLY", "q", 90_000)
        self.assertEqual((b["rules_mode"], b["rules_bytes"]), ("none", 0))

    def test_logging_wrapper_returns_identical_prompt(self):
        si, prompt = _sys_instruction(), "P" * 5_000
        with patch.object(af.llm_logger, "info") as info:
            logged = af._build_bounded_prompt(AOI, si, prompt, 9_000)
        self.assertEqual(logged, af._build_bounded_prompt_unlogged(AOI, si, prompt, 9_000))
        line = info.call_args[0][0] % info.call_args[0][1:]
        self.assertTrue(line.startswith("[PromptBudget] final="), line)
        self.assertIn("rules_mode=", line)

    def test_logging_failure_never_breaks_the_turn(self):
        with patch.object(af, "describe_prompt_budget", side_effect=RuntimeError("boom")):
            out = af._build_bounded_prompt(AOI, _sys_instruction(), "q", 90_000)
        self.assertIn("q", out)


class TestDescribeDataPacket(unittest.TestCase):
    def test_sizes_sections_and_analytics_subkeys(self):
        packet = {"tickers": [{"ticker": "SPY", "price": 600.5}], "precomputed_analytics": {"positions": [{"t": "A"}], "regime": {}}}
        sizes = af.describe_data_packet(packet)
        self.assertEqual(sizes["total"], len(json.dumps(packet, separators=(",", ":"))))
        self.assertEqual(sizes["tickers"], len(json.dumps(packet["tickers"], separators=(",", ":"))))
        self.assertEqual(sizes["precomputed_analytics.positions"], len('[{"t":"A"}]'))
        self.assertEqual(sizes["precomputed_analytics.regime"], 2)
        self.assertEqual(af.describe_data_packet("not a dict"), {})


if __name__ == "__main__":
    unittest.main()
