"""
gem_trading_rules registry and split integrity.

rules.md is the always-loaded core (registries, Global Logic Gates, System Thresholds, Risk & Liquidity
Parameters, Owner-Approved Amendments); rules_reference.md holds the full text of every other rule.
Every registry link must resolve to an anchor in the file it names, every owner-approved amendment
must be registered, and no section or anchor may exist in both files. Fails when a rule is added,
renamed, moved or retired without updating the registries (AGENTS.md section 3).
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = ROOT / "gem_trading_rules"
CORE = RULES_DIR / "rules.md"
REFERENCE = RULES_DIR / "rules_reference.md"

CORE_SECTIONS = (
    "## Enh Xx Registry",
    "## Mandate Registry",
    "## Amendment Registry",
    "## Engine Registry",
    "## Tool Supremacy Hierarchy",
    "## Anti Hallucination Core",
    "## Global Logic Gates",
    "## Context Write Protocol",
    "## Score Protocol (ENH_251 Unified Gradient)",
    "## Signal Consistency Thresholds",
    "## System Thresholds",
    "## Risk & Liquidity Parameters",
    "## Execution Protocols",
    "## Owner-Approved Amendments",
)
ANCHOR_RE = re.compile(r'<a name="([^"]+)"></a>')
LINK_RE = re.compile(r"\]\(((?:rules_reference\.md|rules\.md)?)#([^)\s]+)\)")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _sections(text: str):
    return [line for line in text.split("\n") if line.startswith("## ")]


class TestRulesSplit(unittest.TestCase):
    def test_core_holds_exactly_the_core_sections(self):
        self.assertEqual(tuple(_sections(_read(CORE))), CORE_SECTIONS)

    def test_no_section_or_anchor_in_both_files(self):
        core, ref = _read(CORE), _read(REFERENCE)
        self.assertEqual(set(_sections(core)) & set(_sections(ref)), set())
        self.assertEqual(set(ANCHOR_RE.findall(core)) & set(ANCHOR_RE.findall(ref)), set())
        self.assertGreater(len(_sections(ref)), 20)

    def test_core_stays_small_enough_to_always_load(self):
        # Core must fit the reserved prompt slot (S3); grow it deliberately, not by accident.
        self.assertLess(len(CORE.read_bytes()), 52_000)


def _heading_slugs(text: str) -> set:
    """GitHub auto-anchors for markdown headings (lowercase, punctuation dropped, spaces -> hyphens)."""
    slugs = set()
    for line in text.split("\n"):
        m = re.match(r"^#{1,6} (.+)$", line)
        if m:
            slugs.add(re.sub(r"[^\w\- ]", "", m.group(1).strip().lower()).replace(" ", "-"))
    return slugs


class TestRulesRegistry(unittest.TestCase):
    def _anchors(self):
        core, ref = _read(CORE), _read(REFERENCE)
        return {
            "rules.md": set(ANCHOR_RE.findall(core)) | _heading_slugs(core),
            "rules_reference.md": set(ANCHOR_RE.findall(ref)) | _heading_slugs(ref),
        }

    def test_every_link_in_both_files_resolves(self):
        anchors = self._anchors()
        broken = []
        for own, path in (("rules.md", CORE), ("rules_reference.md", REFERENCE)):
            for target_file, anchor in LINK_RE.findall(_read(path)):
                target = target_file or own
                if anchor not in anchors[target]:
                    broken.append(f"{own} -> {target}#{anchor}")
        self.assertEqual(broken, [])

    def test_registries_index_rules_in_both_files(self):
        core = _read(CORE)
        registry = core[core.index("## Enh Xx Registry"):core.index("## Engine Registry")]
        links = LINK_RE.findall(registry)
        self.assertGreater(len(links), 150)
        self.assertTrue(any(f == "rules_reference.md" for f, _ in links))

    def test_every_amendment_is_registered_and_anchored(self):
        core = _read(CORE)
        registry = core[core.index("## Amendment Registry"):core.index("## Engine Registry")]
        amendments = re.findall(r"^### \[AMENDMENT (A-\d+)\]", core, re.MULTILINE)
        self.assertGreaterEqual(len(amendments), 3)
        section = core[core.index("\n## Owner-Approved Amendments\n"):]
        for aid in amendments:
            n = aid[2:]
            with self.subTest(amendment=aid):
                self.assertIn(f"- [{aid}](#amendment_a_{n}):", registry)
                self.assertIn(f'<a name="amendment_a_{n}"></a>\n### [AMENDMENT {aid}]', section)

    def test_registry_ids_are_unique(self):
        core = _read(CORE)
        registry = core[core.index("## Enh Xx Registry"):core.index("## Engine Registry")]
        ids = re.findall(r"^- \[([^\]]+)\]\(", registry, re.MULTILINE)
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        # MANDATE_11/12 are listed in both the ENH registry (migrated from ENH_23/33) and the Mandate Registry.
        self.assertTrue(set(dupes) <= {"MANDATE_11", "MANDATE_12"}, dupes)


if __name__ == "__main__":
    unittest.main()
