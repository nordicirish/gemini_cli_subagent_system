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
RULES = "## Risk & Liquidity Parameters\n- A-3 rule\n" + "\n".join(f"## Section {i}\n" + "x" * 400 for i in range(40))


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


class TestS3CoreRulesReservation(unittest.TestCase):
    """S3: 175 KB cap (agy verified intact to 190,039 bytes) and a reserved slot for the core rules.md."""

    @classmethod
    def setUpClass(cls):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, "engine_instructions", "terminal.md"), encoding="utf-8") as f:
            terminal = f.read()
        with open(os.path.join(root, "gem_trading_rules", "rules.md"), encoding="utf-8") as f:
            cls.core_rules = f.read()
        cls.si = f"{terminal}\n\n{af._KB_MARKER}\n{cls.core_rules}\n\nAvailable Tools:\n- lookup_rule"

    def test_cap_stays_safely_below_verified_agy_limit(self):
        self.assertEqual(af.MAX_AGY_STDIN_BYTES, 175_000)
        self.assertLessEqual(af.MAX_AGY_STDIN_BYTES, int(af.AGY_STDIN_LIMIT_VERIFIED_BYTES * 0.93))
        self.assertLessEqual(len(self.core_rules.encode("utf-8")), af.RULES_CORE_RESERVED_BYTES)

    def test_typical_turn_carries_full_core_rules(self):
        prompt = "[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]\n" + "D" * 68_000 + "\n[USER_QUERY]: review my portfolio"
        final = af._build_bounded_prompt_unlogged(AOI, self.si, prompt)
        b = af.describe_prompt_budget(self.si, prompt, final, af.MAX_AGY_STDIN_BYTES)
        self.assertEqual(b["rules_mode"], "full")
        self.assertIn("RATES_CREDIT_STRESS_GATE", final)
        self.assertTrue(final.rstrip().endswith("[USER_QUERY]: review my portfolio"))

    def test_oversized_prompt_is_clipped_not_the_core_rules(self):
        prompt = "[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]\n" + "D" * 150_000 + "\n[USER_QUERY]: what now?"
        with patch.object(af.llm_logger, "error") as err:
            final = af._build_bounded_prompt_unlogged(AOI, self.si, prompt)
        self.assertLessEqual(len(final.encode("utf-8")), af.MAX_AGY_STDIN_BYTES)
        self.assertIn(self.core_rules.strip()[:2000], final)        # core rules intact, not compacted
        self.assertIn("RATES_CREDIT_STRESS_GATE", final)
        self.assertIn("[TRUNCATED TO FIT CLI STDIN BUDGET]", final)
        self.assertTrue(final.rstrip().endswith("[USER_QUERY]: what now?"))
        self.assertTrue(final.split("Task / User Prompt:\n", 1)[1].startswith("[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]"))
        self.assertIn("Dynamic prompt clipped", err.call_args[0][0])

    def test_tiny_budget_still_fits_partial_rules(self):
        b, _ = TestDescribePromptBudget._mode(self, _sys_instruction(), "question", 8_000)
        self.assertEqual(b["rules_mode"], "compacted")

    def test_rules_first_layout_preserves_shared_prefix_and_budgeting(self):
        fw = af.AgentFramework.__new__(af.AgentFramework)
        fw.log = lambda *_a, **_kw: None
        si_a = fw._get_sys_instruction("PERSONA A") + "\n\nAvailable Tools:\n- lookup_rule(rule_id): Rule"
        si_b = fw._get_sys_instruction("PERSONA B") + "\n\nAvailable Tools:\n- lookup_rule(rule_id): Rule"
        self.assertTrue(si_a.startswith(af._KB_MARKER))
        self.assertIn(af._PERSONA_MARKER, si_a)
        # Shared rules prefix is byte-identical across personas.
        prefix_a = si_a.split(af._PERSONA_MARKER, 1)[0]
        prefix_b = si_b.split(af._PERSONA_MARKER, 1)[0]
        self.assertEqual(prefix_a, prefix_b)
        self.assertGreater(len(prefix_a.encode("utf-8")), 10_000)

        # Budgeting keeps rules.md first and intact under oversized dynamic prompt.
        prompt = "[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]\n" + "D" * 150_000 + "\n[USER_QUERY]: check"
        with patch.object(af.llm_logger, "error"):
            final = af._build_bounded_prompt_unlogged(AOI, si_a, prompt)
        b = af.describe_prompt_budget(si_a, prompt, final, af.MAX_AGY_STDIN_BYTES)
        self.assertEqual(b["rules_mode"], "full")
        self.assertLess(final.index(af._KB_MARKER), final.index(af._PERSONA_MARKER))
        self.assertIn("PERSONA A", final)
        self.assertTrue(final.rstrip().endswith("[USER_QUERY]: check"))


def _packet_prompt(packet, query="[USER_QUERY]: review my portfolio"):
    return ("\n[SYSTEM AUTO-INJECT: LIVE_DATA_PACKET]\n```json\n" + json.dumps(packet, separators=(",", ":"))
            + "\n```\n[END_DATA_PACKET]\n" + query)


def _packet_of(prompt):
    end = prompt.rfind("\n```\n[END_DATA_PACKET]")
    start = prompt.rfind("```json\n", 0, end)
    return json.loads(prompt[start + len("```json\n"):end])


class TestDataPacketShedding(unittest.TestCase):
    """Over the stdin cap, whole optional DATA_PACKET sections go (in a fixed order) before any mid-JSON clip."""

    def setUp(self):
        af.drain_data_packet_shed_events()
        self.si = _sys_instruction()
        self.packet = {
            "market_status": "OPEN",
            "tickers": [{"ticker": f"T{i}", "price": 100.25 + i, "rsi": 51.5} for i in range(40)],
            "ssot": {"cash": "1000.00"},
            "precomputed_analytics": {
                "positions": [{"ticker": f"T{i}", "risk": "ok"} for i in range(10)],
                "colab_sec_nlp": {"blob": "S" * 3_000},
                "colab_vol_surface": {"blob": "V" * 2_000},
                "regime": {"label": "RISK_ON"},
            },
            "trade_lessons": [{"id": i, "lesson": "L" * 400} for i in range(5)],
            "decision_log": [{"id": 1}],
        }
        self.prompt = _packet_prompt(self.packet)
        self.full = len(af._build_bounded_prompt_unlogged(AOI, self.si, self.prompt, 10**9).encode("utf-8"))

    def _build(self, max_bytes):
        with patch.object(af.llm_logger, "error") as err:
            final = af._build_bounded_prompt_unlogged(AOI, self.si, self.prompt, max_bytes)
        return final, err

    def test_fits_untouched_when_under_cap(self):
        final, err = self._build(self.full)
        self.assertNotIn("_omitted_sections", final)
        self.assertEqual(af.drain_data_packet_shed_events(), [])
        err.assert_not_called()

    def test_drops_first_section_whole_and_says_so(self):
        final, err = self._build(self.full - 1_000)
        self.assertLessEqual(len(final.encode("utf-8")), self.full - 1_000)
        packet = _packet_of(final)  # still valid JSON: nothing cut mid-packet
        self.assertEqual(packet["_omitted_sections"]["sections"], ["precomputed_analytics.colab_sec_nlp"])
        self.assertIn("absent", packet["_omitted_sections"]["note"])
        self.assertEqual(list(packet)[0], "_omitted_sections")
        self.assertNotIn("colab_sec_nlp", packet["precomputed_analytics"])
        for key in ("tickers", "ssot", "decision_log", "trade_lessons", "market_status"):
            self.assertEqual(packet[key], self.packet[key])
        self.assertEqual(packet["precomputed_analytics"]["colab_vol_surface"], self.packet["precomputed_analytics"]["colab_vol_surface"])
        self.assertNotIn("TRUNCATED", final)
        self.assertIn(self.si.split(af._KB_MARKER)[1].strip()[:3000], final)  # rules kept whole
        self.assertTrue(final.rstrip().endswith("[USER_QUERY]: review my portfolio"))
        self.assertEqual(af.drain_data_packet_shed_events(),
                         [{"omitted_sections": ["precomputed_analytics.colab_sec_nlp"], "fitted": True}])
        self.assertIn("omitted whole sections", err.call_args[0][0])

    def test_sheds_in_order_and_drops_oldest_lessons_first(self):
        final, _ = self._build(self.full - 6_000)
        packet = _packet_of(final)
        sections = packet["_omitted_sections"]["sections"]
        self.assertEqual(sections[:2], ["precomputed_analytics.colab_sec_nlp", "precomputed_analytics.colab_vol_surface"])
        self.assertRegex(sections[2], r"^trade_lessons \(oldest \d of 5\)$")
        kept = [x["id"] for x in packet["trade_lessons"]]
        self.assertTrue(kept and kept == list(range(5 - len(kept), 5)), kept)  # newest kept
        self.assertEqual(packet["tickers"], self.packet["tickers"])
        self.assertEqual(packet["precomputed_analytics"]["positions"], self.packet["precomputed_analytics"]["positions"])

    def test_clipping_remains_last_resort_and_is_flagged(self):
        final, _ = self._build(self.full - 20_000)
        self.assertLessEqual(len(final.encode("utf-8")), self.full - 20_000)
        events = af.drain_data_packet_shed_events()
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["fitted"])
        self.assertEqual(events[0]["omitted_sections"],
                         ["precomputed_analytics.colab_sec_nlp", "precomputed_analytics.colab_vol_surface",
                          "trade_lessons (oldest 5 of 5)"])
        self.assertTrue(final.rstrip().endswith("[USER_QUERY]: review my portfolio"))

    def test_prompt_without_packet_is_left_to_clipping(self):
        prompt = "no packet here " * 50
        self.assertEqual(af._shed_data_packet_sections(prompt, lambda p: False), (prompt, []))
        bad = "```json\n{not json\n```\n[END_DATA_PACKET]\nq"
        self.assertEqual(af._shed_data_packet_sections(bad, lambda p: False), (bad, []))

    def test_only_the_current_packet_is_shed(self):
        old_block = "earlier ```json\n{\"x\":1}\n``` text\n"
        prompt = old_block + _packet_prompt(self.packet)
        out, omitted = af._shed_data_packet_sections(prompt, lambda p: '"colab_sec_nlp":{' not in p)
        self.assertTrue(out.startswith(old_block))
        self.assertEqual(omitted, ["precomputed_analytics.colab_sec_nlp"])


class TestSingleMessageBytes(unittest.TestCase):
    def test_matches_the_message_run_prompt_builds(self):
        for si, prompt in ((_sys_instruction(), "question é"), ("", "only a prompt")):
            built = af._build_bounded_prompt_unlogged(af.AGY_ANALYTICAL_OUTPUT_INSTRUCTION, si, prompt, 10**9)
            self.assertEqual(af.single_message_bytes(si, prompt), len(built.encode("utf-8")))


class TestShedChatWarning(unittest.TestCase):
    def test_warning_names_sections_and_keeps_model_warning(self):
        import web_server
        self.assertIsNone(web_server._data_packet_shed_warning([], None))
        self.assertEqual(web_server._data_packet_shed_warning([], "model note"), "model note")
        msg = web_server._data_packet_shed_warning(
            [{"omitted_sections": ["precomputed_analytics.colab_sec_nlp"], "fitted": True},
             {"omitted_sections": ["precomputed_analytics.colab_sec_nlp", "trade_lessons (oldest 2 of 10)"], "fitted": False}],
            "model note",
        )
        self.assertIn("precomputed_analytics.colab_sec_nlp, trade_lessons (oldest 2 of 10)", msg)
        self.assertEqual(msg.count("colab_sec_nlp"), 1)
        self.assertIn("part of the remaining data was also cut", msg)
        self.assertTrue(msg.endswith("model note"))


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
