"""
MANDATE_13 consensus bands: the Council applies them from the rule text, so this reads the rule
(rules_reference.md via lookup_rule) and checks the band edges give exactly one action each:

  S_A <  caution (0.50)                -> RULE_02 route to DEEP_RESEARCH_ROUTER
  caution <= S_A < execution (0.75)    -> RULE_07 HOLD_FOR_RESEARCH
  0.65 <= S_A < 0.75                   -> also the RULE_06 tie-break
  S_A >= execution                     -> EXECUTE, never a tie-break

and that rules.md's Consensus Tie-Break Threshold is RULE_06's lower bound. A tie-break inside the
RULE_06 band never executes below the execution threshold: it re-scores S_A, and the ENH_40
Consensus Gate in rules.md blocks every S_A below the same threshold.
"""

import re
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import rule_lookup  # noqa: E402
import rules_integrity  # noqa: E402


def _bands():
    text = rule_lookup.lookup_rule("MANDATE_13")
    execution = Decimal(re.search(r"\*\*Execution Threshold:\*\*\s*([\d.]+)", text).group(1))
    caution = Decimal(re.search(r"\*\*Caution Threshold:\*\*\s*([\d.]+)", text).group(1))
    m = re.search(r"RULE_06: IF ([\d.]+) (<=|<) S_A (<=|<) ([\d.]+)", text)
    tie_low, low_op, high_op, tie_high = Decimal(m.group(1)), m.group(2), m.group(3), Decimal(m.group(4))
    return text, execution, caution, (tie_low, low_op, high_op, tie_high)


def _classify(s_a: Decimal, execution: Decimal, caution: Decimal, tie):
    """Action and tie-break flag the MANDATE_13 text gives for one score."""
    tie_low, low_op, high_op, tie_high = tie
    above = s_a >= tie_low if low_op == "<=" else s_a > tie_low
    below = s_a <= tie_high if high_op == "<=" else s_a < tie_high
    tie_break = above and below
    if s_a >= execution:
        action = "EXECUTE"
    elif s_a >= caution:
        action = "HOLD_FOR_RESEARCH"
    else:
        action = "DEEP_RESEARCH_ROUTER"
    return action, tie_break


class TestMandate13Bands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text, cls.execution, cls.caution, cls.tie = _bands()

    def test_rule_states_every_band(self):
        self.assertIn("RULE_02: IF S_A < caution_threshold THEN ROUTE_TO: DEEP_RESEARCH_ROUTER", self.text)
        self.assertIn("THEN action = 'HOLD_FOR_RESEARCH'", self.text)
        self.assertIn("IF S_A >= execution_threshold THEN action = 'EXECUTE'", self.text)
        self.assertEqual((self.execution, self.caution), (Decimal("0.75"), Decimal("0.5")))

    def test_band_edges(self):
        cases = {
            "0.4999": ("DEEP_RESEARCH_ROUTER", False),
            "0.50": ("HOLD_FOR_RESEARCH", False),
            "0.6499": ("HOLD_FOR_RESEARCH", False),
            "0.65": ("HOLD_FOR_RESEARCH", True),
            "0.7499": ("HOLD_FOR_RESEARCH", True),
            "0.75": ("EXECUTE", False),
            "1.0": ("EXECUTE", False),
        }
        for score, expected in cases.items():
            with self.subTest(s_a=score):
                self.assertEqual(_classify(Decimal(score), self.execution, self.caution, self.tie), expected)

    def test_tie_break_band_sits_inside_the_hold_band(self):
        tie_low, _, high_op, tie_high = self.tie
        self.assertGreaterEqual(tie_low, self.caution)
        self.assertEqual(tie_high, self.execution)
        self.assertEqual(high_op, "<", "RULE_06 must exclude the execution threshold, or 0.75 is both EXECUTE and a tie-break")

    def test_consensus_tie_break_threshold_is_rule_06_lower_bound(self):
        core = (ROOT / "gem_trading_rules" / "rules.md").read_text(encoding="utf-8")
        value = rules_integrity.system_threshold_values(core, "Consensus Tie-Break Threshold")["value"]
        self.assertEqual(Decimal(value), self.tie[0])

    def test_tie_break_cannot_execute_below_the_consensus_gate(self):
        self.assertIn("the trade executes only if the re-scored S_A reaches execution_threshold", self.text)
        core = (ROOT / "gem_trading_rules" / "rules.md").read_text(encoding="utf-8")
        gate = re.search(r"\*\*Field:\*\* S_A\s*\n\s*- \*\*Operator:\*\* <\s*\n\s*- \*\*Value:\*\* ([\d.]+)\s*\n\s*- \*\*Emit:\*\*\s*\n\s*- \*\*Action:\*\* BLOCK_EXECUTION", core)
        self.assertIsNotNone(gate, "ENH_40 Consensus Gate (S_A < threshold -> BLOCK_EXECUTION) not found in rules.md")
        self.assertEqual(Decimal(gate.group(1)), self.execution)


if __name__ == "__main__":
    unittest.main()
