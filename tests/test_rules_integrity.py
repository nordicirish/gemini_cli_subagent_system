"""
rules_integrity: deterministic checks on gem_trading_rules/rules.md + rules_reference.md.

The real files must pass; each synthetic case breaks one thing and must be reported; new_problems only
reports what an edit adds.
"""

import os
import re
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

    def test_inline_threshold_must_match_system_thresholds(self):
        core = CORE + "\n## System Thresholds\n- **Protective Exit Session Drop:**\n  - **Value:**\n    - **Normal:** -2.0\n    - **Stressed:** -1.0\n"
        inline = REFERENCE.replace("See MANDATE_01.", "Threshold: PROTECTIVE_EXIT_SESSION_DROP (Dynamic: -2.0% Normal | {}% Stressed)")
        self.assertEqual(ri.check_rules(_files(core=core, reference=inline.format("-1.0"))), [])
        problems = ri.check_rules(_files(core=core, reference=inline.format("-1.5")))
        self.assertEqual(problems, ["PROTECTIVE_EXIT_SESSION_DROP Stressed is -1.5% where it is restated inline, but System Thresholds says -1.0."])
        stray_dot = REFERENCE.replace("See MANDATE_01.", "Threshold: PROTECTIVE_EXIT_SESSION_DROP (Dynamic: see . Stressed)")
        self.assertEqual(ri.check_rules(_files(core=core, reference=stray_dot)), [])

    def test_stub_summary_must_not_claim_more_than_its_target(self):
        core = CORE.replace("\n\n## Execution", "\n- [MANDATE_40](rules_reference.md#mandate_40): THIRD\n\n## Execution")
        third = '\n<a name="mandate_40"></a>\n## [MANDATE_40] THIRD\n- **Status:** ACTIVE\n- **Content:** Trim parabolic moves.\n'
        stub = REFERENCE.replace(
            "- **Status:** ACTIVE\n- **Content:** See MANDATE_01.",
            "- **Status:** CONSOLIDATED -> See [#mandate_01](#mandate_01) (ENH_02 overrides of {} trims)",
        ) + third
        covered = stub.format("MANDATE_40").replace("Block entries below VWAP.", "Block entries below VWAP or a MANDATE_40 trim.")
        self.assertEqual(ri.check_rules(_files(core=core, reference=covered)), [])
        self.assertEqual(
            ri.check_rules(_files(core=core, reference=stub.format("MANDATE_40"))),
            ["ENH_02 says MANDATE_01 covers MANDATE_40, but MANDATE_01 does not mention it."],
        )
        prefix_only = stub.format("MANDATE_4").replace("Block entries below VWAP.", "Block entries below VWAP or a MANDATE_40 trim.")
        prefix_only = prefix_only.replace("Trim parabolic moves.", "Trim parabolic moves.\n\n" + '<a name="mandate_4"></a>\n## [MANDATE_4] FOURTH\n- **Status:** ACTIVE\n- **Content:** Gate.\n')
        core4 = core.replace("\n\n## Execution", "\n- [MANDATE_4](rules_reference.md#mandate_4): FOURTH\n\n## Execution")
        self.assertEqual(
            ri.check_rules(_files(core=core4, reference=prefix_only)),
            ["ENH_02 says MANDATE_01 covers MANDATE_4, but MANDATE_01 does not mention it."],
        )

    def test_rule_check_values_must_appear_in_their_rule(self):
        ref = REFERENCE.replace("Block entries below VWAP.", "Block entries below VWAP before 10:30 when rVol < 0.80.")
        section = (
            "\n## Rule Check Thresholds\n- **Check Mandate 01:**\n  - **Rule:** MANDATE_01\n"
            "  - **end_hhmm:** 1030\n  - **rvol:** {rvol}\n"
        )
        self.assertEqual(ri.check_rules(_files(reference=ref + section.format(rvol="0.80"))), [])
        self.assertEqual(
            ri.check_rules(_files(reference=ref + section.format(rvol="0.75"))),
            ["Rule Check Thresholds > Check Mandate 01 > rvol is 0.75, which MANDATE_01's text does not state."],
        )
        missing = ref + section.format(rvol="0.80").replace("MANDATE_01\n", "MANDATE_99\n")
        self.assertIn(
            "Rule Check Thresholds > Check Mandate 01 names MANDATE_99, which has no rule text.",
            ri.check_rules(_files(reference=missing)),
        )

    def test_real_engine_files_cite_only_defined_rules(self):
        texts = {n: (ROOT / "gem_trading_rules" / n).read_text(encoding="utf-8") for n in ("rules.md", "rules_reference.md")}
        engine = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "engine_instructions").glob("*.md")}
        self.assertEqual(ri.check_engine_files(texts, engine), [])

    def test_engine_file_numbers_must_come_from_the_cited_rule(self):
        ref = REFERENCE.replace("Block entries below VWAP.", "Block entries below VWAP before 10:30 when rVol < 0.80 for two turns.")
        clean = {
            "engine.md": (
                "## Gates\n"
                "- **MANDATE_01 Gate:** block entries as MANDATE_01 sets.\n"
                "- **MANDATE_01 Detail:**\n  - **Directive:** before 10:30 with rVol < 0.80 for 2 turns.\n"
                "  1. Step one cites MANDATE_01 (8-K, 144 and item (1) are names).\n"
            )
        }
        self.assertEqual(ri.check_engine_files(_files(reference=ref), clean), [])
        drifted = {"engine.md": "## Gates\n- **MANDATE_01 Gate:**\n  - **Directive:** block when rVol < 0.75.\n"}
        self.assertEqual(
            ri.check_engine_files(_files(reference=ref), drifted),
            ["engine.md:3 states 0.75, which MANDATE_01 do not; leave the number to the rule text."],
        )
        undefined = {"engine.md": "- Apply ENH_99 here.\n"}
        self.assertEqual(
            ri.check_engine_files(_files(reference=ref), undefined),
            ["engine.md cites ENH_99, which the rule files do not define."],
        )

    def test_engine_file_bullets_start_their_own_line(self):
        # A '- **Label:**' bullet glued onto the previous line (e.g. 'multipliers).- **Inputs:**' after
        # an edit removed a line break) silently re-parents the bullet and its sub-items.
        joined = (
            re.compile(r"\S- \*\*[^*\n]+:\*\*"),  # 'text).- **Inputs:**'
            re.compile(r"[.)]\s+- \*\*[^*\n]+:\*\*"),  # 'text). - **Inputs:**'
        )
        sample = "- **Formula:** the ENH_41 Final Size Formula (... Structural multipliers).- **Inputs:**"
        self.assertTrue(all(p.search(sample) for p in joined[:1]), "the check must catch the known join")
        self.assertTrue(joined[1].search(sample.replace(").-", "). -")))
        bad = []
        for path in sorted((ROOT / "engine_instructions").glob("*.md")):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if any(p.search(line) for p in joined):
                    bad.append(f"{path.name}:{lineno}")
        self.assertEqual(bad, [], "bullets joined onto the previous line")

    def test_crlf_files_are_handled(self):
        crlf = {k: v.replace("\n", "\r\n") for k, v in _files().items()}
        self.assertEqual(ri.check_rules(crlf), [])


if __name__ == "__main__":
    unittest.main()
