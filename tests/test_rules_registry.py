"""
gem_trading_rules/rules.md registry integrity: every link in the Enh / Mandate / Amendment registries
at the top of the file must resolve to an anchor in the rule body, and every owner-approved amendment
must be listed in the Amendment Registry. Fails when a rule is added, renamed or retired without
updating the registries (AGENTS.md section 3).
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "gem_trading_rules" / "rules.md"


def _load():
    text = RULES.read_text(encoding="utf-8").replace("\r\n", "\n")
    reg_start = text.index("## Enh Xx Registry")
    reg_end = text.index("## Engine Registry")
    return text, text[reg_start:reg_end], text[reg_end:]


class TestRulesRegistry(unittest.TestCase):
    def test_every_registry_link_resolves_to_an_anchor(self):
        _, registry, body = _load()
        anchors = set(re.findall(r'<a name="([^"]+)"></a>', body))
        links = re.findall(r"\]\(#([^)]+)\)", registry)
        self.assertGreater(len(links), 150)
        broken = sorted({a for a in links if a not in anchors})
        self.assertEqual(broken, [], f"registry links with no matching <a name> in the rule body: {broken}")

    def test_every_amendment_is_registered_and_anchored(self):
        text, registry, _ = _load()
        amendments = re.findall(r"^### \[AMENDMENT (A-\d+)\]", text, re.MULTILINE)
        self.assertGreaterEqual(len(amendments), 3)
        for aid in amendments:
            n = aid[2:]
            with self.subTest(amendment=aid):
                self.assertIn(f"- [{aid}](#amendment_a_{n}):", registry)
                self.assertIn(f'<a name="amendment_a_{n}"></a>\n### [AMENDMENT {aid}]', text)

    def test_registry_ids_are_unique(self):
        _, registry, _ = _load()
        ids = re.findall(r"^- \[([^\]]+)\]\(#", registry, re.MULTILINE)
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        # MANDATE_11/12 are listed in both the ENH registry (migrated from ENH_23/33) and the Mandate Registry.
        self.assertTrue(set(dupes) <= {"MANDATE_11", "MANDATE_12"}, dupes)


if __name__ == "__main__":
    unittest.main()
