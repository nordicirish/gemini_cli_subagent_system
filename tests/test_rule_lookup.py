"""
S2 lookup_rule: verbatim rule text by registry ID across rules.md (core) and rules_reference.md.
Every registry ID must resolve to non-empty text, IDs are matched flexibly (MANDATE_48, mandate 1,
enh-16-b, L-251, A-3), registry-only and unknown IDs get clear messages, output is bounded, the index
refreshes when a file changes, and the tool is registered read-only for every role.
"""

import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from rule_lookup import lookup_rule  # noqa: E402

REPO = str(ROOT)


class TestLookupRuleOnRealFiles(unittest.TestCase):
    def test_every_registry_id_resolves_to_rule_text(self):
        core = (ROOT / "gem_trading_rules" / "rules.md").read_text(encoding="utf-8")
        registry = core[core.index("## Enh Xx Registry"):core.index("## Engine Registry")]
        ids = re.findall(r"^- \[([^\]]+)\]\(", registry, re.MULTILINE)
        self.assertGreater(len(ids), 150)
        failures = []
        for rid in ids:
            out = lookup_rule(rid, base_dir=REPO)
            body = out.split("\n", 1)[1] if "\n" in out else ""
            if out.startswith("[lookup_rule]") or len(body.strip()) < 20:
                failures.append(rid)
        self.assertEqual(failures, [])

    def test_core_and_reference_sources_and_header(self):
        core_rule = lookup_rule("MANDATE_48", base_dir=REPO)
        self.assertTrue(core_rule.startswith("RULE MANDATE_48: INDEX_SHORT_GAMMA_LOCK — source: gem_trading_rules/rules.md"))
        self.assertIn("### [MANDATE_48]", core_rule)
        ref_rule = lookup_rule("ENH_117", base_dir=REPO)
        self.assertIn("source: gem_trading_rules/rules_reference.md", ref_rule)
        self.assertIn("DILUTION_RESISTANCE_WALL", ref_rule)
        self.assertNotIn("<a name=", ref_rule.split("\n", 1)[1])

    def test_flexible_ids(self):
        self.assertIn("## [MANDATE_01] GATEKEEPER", lookup_rule("mandate 1", base_dir=REPO))
        self.assertIn("ENH_16_B", lookup_rule("enh-16-b", base_dir=REPO))
        self.assertIn("SHORT_GAMMA_RTH_LIQUIDATION_EXPEDITER", lookup_rule("L-251", base_dir=REPO))
        a3 = lookup_rule("A-3", base_dir=REPO)
        self.assertIn("RATES_CREDIT_STRESS_GATE", a3)
        self.assertEqual(a3, lookup_rule("amendment a-3", base_dir=REPO))

    def test_heading_anchored_rule_keeps_its_body(self):
        out = lookup_rule("ENH_79", base_dir=REPO)
        self.assertIn("## [ENH_79] Lesson Feedback Loop", out)
        self.assertIn("- **Id:** ENH_79", out)
        self.assertNotIn("## [ENH_80]", out)

    def test_registry_only_and_unknown_ids(self):
        self.assertIn("declare the active Antigravity Engine model tier", lookup_rule("MANDATE_07", base_dir=REPO))
        with tempfile.TemporaryDirectory() as tmp:
            rules_dir = Path(tmp) / "gem_trading_rules"
            rules_dir.mkdir()
            (rules_dir / "rules.md").write_text("## Mandate Registry\n- MANDATE_98: PLACEHOLDER\n", encoding="utf-8")
            self.assertIn("listed in the registry", lookup_rule("MANDATE_98", base_dir=tmp))
        unknown = lookup_rule("MANDATE_99", base_dir=REPO)
        self.assertTrue(unknown.startswith("[lookup_rule] No rule with ID 'MANDATE_99'"))
        self.assertIn("Closest IDs:", unknown)

    def test_output_is_bounded(self):
        out = lookup_rule("ENH_36", base_dir=REPO, max_chars=200)
        self.assertIn("…[truncated:", out)
        self.assertLess(len(out), 600)


class TestLookupRuleIndexing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name) / "gem_trading_rules"
        d.mkdir()
        self.core = d / "rules.md"
        self.core.write_text('## Mandate Registry\n- [MANDATE_01](#mandate_01): GATE\n\n## Body\n<a name="mandate_01"></a>\n- rule one v1\n', encoding="utf-8")

    def test_missing_files_and_refresh_on_change(self):
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        self.assertIn("unavailable", lookup_rule("MANDATE_01", base_dir=empty.name))

        self.assertIn("rule one v1", lookup_rule("MANDATE_01", base_dir=self.tmp.name))
        time.sleep(0.02)
        self.core.write_text(self.core.read_text(encoding="utf-8").replace("v1", "v2 (longer)"), encoding="utf-8")
        self.assertIn("rule one v2 (longer)", lookup_rule("MANDATE_01", base_dir=self.tmp.name))


class TestLookupRuleTool(unittest.TestCase):
    def test_registered_read_only_for_every_role(self):
        import tools  # noqa: F401  (registers tools)
        from tool_registry import ALL_VALID_ROLES, GLOBAL_TOOL_REGISTRY, READ_ONLY_PERMISSIONS

        meta = GLOBAL_TOOL_REGISTRY.get("lookup_rule")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.classification, "READ")
        self.assertFalse(meta.affects_financial_state)
        self.assertFalse(meta.requires_human_approval)
        self.assertEqual(set(meta.allowed_roles), set(ALL_VALID_ROLES))
        self.assertEqual(meta.required_permission, "read_rules")
        self.assertIn("read_rules", READ_ONLY_PERMISSIONS)

    def test_tool_wrapper_returns_rule_text(self):
        import tools

        cwd = os.getcwd()
        os.chdir(REPO)
        try:
            self.assertIn("INDEX_SHORT_GAMMA_LOCK", tools.lookup_rule("MANDATE_48"))
        finally:
            os.chdir(cwd)

    def test_every_llm_council_role_gets_the_tool(self):
        src = (ROOT / "python" / "agent_factory.py").read_text(encoding="utf-8")
        self.assertEqual(src.count("agent_tools=["), src.count("agent_tools=[tools.lookup_rule") + src.count("agent_tools=[\n            tools.lookup_rule"))
        terminal = src[src.index("terminal_tools = ["):]
        self.assertIn("tools.lookup_rule,", terminal[:terminal.index("]")])


if __name__ == "__main__":
    unittest.main()
