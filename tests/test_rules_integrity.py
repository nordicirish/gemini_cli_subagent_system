"""
rules_integrity: deterministic checks on gem_trading_rules/rules.md + rules_reference.md.

The real files must pass; each synthetic case breaks one thing and must be reported; new_problems only
reports what an edit adds.
"""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import rules_integrity as ri  # noqa: E402

CORE = (
    "# R\n\n## Mandate Registry\n"
    "- [MANDATE_01](rules_reference.md#mandate_01): GATE\n"
    "- [ENH_02](rules_reference.md#enh_02): SECOND\n\n"
    "## Execution Protocols\n"
)
REFERENCE = (
    '<a name="mandate_01"></a>\n## [MANDATE_01] GATE\n- **Status:** ACTIVE\n- **Content:** Block entries below VWAP.\n\n'
    '<a name="enh_02"></a>\n## [ENH_02] SECOND\n- **Status:** ACTIVE\n- **Content:** See MANDATE_01.\n'
)


def _files(core=CORE, reference=REFERENCE):
    return {"rules.md": core, "rules_reference.md": reference}


class TestRulesIntegrity(unittest.TestCase):
    def test_real_rule_files_are_sound(self):
        texts = {n: (ROOT / "gem_trading_rules" / n).read_text(encoding="utf-8") for n in ("rules.md", "rules_reference.md")}
        self.assertEqual(ri.check_rules(texts), [])

    def test_clean_synthetic_files_pass(self):
        self.assertEqual(ri.check_rules(_files()), [])

    def test_each_defect_is_reported(self):
        long_rule = REFERENCE.replace("See MANDATE_01.", "x" * 4100)
        same = "Trim 25% when price closes below VWAP on rising volume during SHORT_GAMMA. " * 4
        cases = {
            "cuts it off": _files(reference=long_rule),
            "defined nowhere": _files(reference=REFERENCE.replace("See MANDATE_01.", "See ENH_17_C.")),
            "not an anchor": _files(reference=REFERENCE + "\nSee [here](#enh-02-second).\n"),
            "more than once": _files(reference=REFERENCE + '\n<a name="enh_02"></a>\n## [ENH_02] AGAIN\n- **Status:** ACTIVE\n'),
            "does not exist": _files(core=CORE.replace("#enh_02", "#enh_03")),
            "same text": _files(reference=REFERENCE.replace("Block entries below VWAP.", same).replace("See MANDATE_01.", same)),
            "'## [ID] Title' heading": _files(reference=REFERENCE.replace("## [ENH_02] SECOND", "- **[ENH_02 - SECOND]**")),
            "always-loaded core": _files(core=CORE + "x" * ri.CORE_MAX_BYTES),
        }
        for needle, texts in cases.items():
            with self.subTest(defect=needle):
                problems = ri.check_rules(texts)
                self.assertTrue(any(needle in p for p in problems), problems)

    def test_consolidated_stub_is_not_a_duplicate(self):
        stub = REFERENCE.replace("- **Status:** ACTIVE\n- **Content:** See MANDATE_01.", "- **Status:** CONSOLIDATED -> See [#mandate_01](#mandate_01)")
        self.assertEqual(ri.check_rules(_files(reference=stub)), [])

    def test_descriptive_suffixes_gate_ids_and_migrated_ids_count_as_defined(self):
        ok = REFERENCE.replace(
            "See MANDATE_01.",
            "See MANDATE_01_GATEKEEPER, ENH_02-S and ENH_23.\n- **Gate Id:** x\n  - **Id:** ENH_FIN_01\n- **Note:** [MIGRATED FROM ENH_23] uses ENH_FIN_01.",
        )
        self.assertEqual(ri.check_rules(_files(reference=ok)), [])

    def test_new_problems_ignores_what_was_already_there(self):
        before = _files(reference=REFERENCE.replace("See MANDATE_01.", "See ENH_17_C."))
        after = _files(reference=before["rules_reference.md"].replace("Block entries", "Block ENH_404 entries"))
        self.assertEqual(ri.new_problems(before, after), ["ENH_404 is cited but defined nowhere in the rule files."])
        self.assertEqual(ri.new_problems(before, before), [])

    def test_crlf_files_are_handled(self):
        crlf = {k: v.replace("\n", "\r\n") for k, v in _files().items()}
        self.assertEqual(ri.check_rules(crlf), [])


if __name__ == "__main__":
    unittest.main()
