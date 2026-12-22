"""python/thresholds.py must agree with gem_trading_rules/rules.md > System Thresholds."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, os.path.join(str(ROOT), "python"))

import rules_integrity  # noqa: E402
import thresholds  # noqa: E402


class TestSharedThresholds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = (ROOT / "gem_trading_rules" / "rules.md").read_text(encoding="utf-8")

    def test_every_constant_names_its_rules_entry(self):
        constants = {n for n in vars(thresholds) if n.isupper() and n != "RULES_SOURCE"}
        self.assertEqual(constants, set(thresholds.RULES_SOURCE))

    def test_every_constant_matches_rules_md(self):
        for name, (label, key) in thresholds.RULES_SOURCE.items():
            with self.subTest(constant=name):
                values = rules_integrity.system_threshold_values(self.core, label)
                self.assertIn(key, values, f"rules.md System Thresholds has no '{label}' > {key}")
                self.assertEqual(float(values[key]), float(getattr(thresholds, name)))

    def test_a_changed_rule_value_is_caught(self):
        changed = self.core.replace("- **Risk Free Rate:**\n  - **Value:** 0.045", "- **Risk Free Rate:**\n  - **Value:** 0.05")
        self.assertNotEqual(changed, self.core)
        values = rules_integrity.system_threshold_values(changed, "Risk Free Rate")
        self.assertNotEqual(float(values["value"]), thresholds.RISK_FREE_RATE)


if __name__ == "__main__":
    unittest.main()
