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
        rules = ROOT / "gem_trading_rules"
        cls.core = (rules / "rules.md").read_text(encoding="utf-8")
        # System Thresholds live in rules.md; Rule Check Thresholds in rules_reference.md.
        cls.both = cls.core + "\n" + (rules / "rules_reference.md").read_text(encoding="utf-8")

    def test_every_constant_names_its_rules_entry(self):
        constants = {n for n in vars(thresholds) if n.isupper() and n != "RULES_SOURCE"}
        self.assertEqual(constants, set(thresholds.RULES_SOURCE))

    def test_every_constant_matches_rules_md(self):
        for name, (label, key) in thresholds.RULES_SOURCE.items():
            with self.subTest(constant=name):
                values = rules_integrity.system_threshold_values(self.both, label)
                self.assertIn(key, values, f"rules.md System Thresholds has no '{label}' > {key}")
                self.assertEqual(float(values[key]), float(getattr(thresholds, name)))

    def test_a_changed_rule_value_is_caught(self):
        changed = self.core.replace("- **Risk Free Rate:**\n  - **Value:** 0.045", "- **Risk Free Rate:**\n  - **Value:** 0.05")
        self.assertNotEqual(changed, self.core)
        values = rules_integrity.system_threshold_values(changed, "Risk Free Rate")
        self.assertNotEqual(float(values["value"]), thresholds.RISK_FREE_RATE)

    def test_code_derived_factors_match_the_rule_values(self):
        import analytics_engine
        import broker_fees
        import macro_calendar
        from python.colab_workers import vol_surface_worker

        self.assertAlmostEqual(analytics_engine.DOUBLE_TOP_RETEST_FLOOR, 0.995)  # ENH_258: within 0.5%
        self.assertEqual(thresholds.MANDATE_38_HOURS * 60.0, 240.0)  # MANDATE_38: 4-hour timer
        self.assertEqual(macro_calendar.MACRO_CALENDAR_TIER1_HOURS, thresholds.MACRO_CALENDAR_TIER1_HOURS)
        self.assertEqual(vol_surface_worker.DEFAULT_RISK_FREE_RATE, thresholds.RISK_FREE_RATE)
        self.assertEqual(broker_fees.DEFAULT_US_FRICTION_HURDLE_PCT, 0.85)
        self.assertEqual(broker_fees.EUR_OMXH_ROUND_TRIP_PCT, 0.25)


if __name__ == "__main__":
    unittest.main()
