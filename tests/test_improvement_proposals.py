"""Owner-approved self-improvement proposals (lessons & trading rule changes) and decision-log backfill."""

import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

import improvement_proposals as ip  # noqa: E402
from tool_registry import execution_role_context  # noqa: E402


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


class FakeLessonService:
    def __init__(self, lessons=None):
        self.lessons = list(lessons or [])
        self.saves = 0

    def get_trade_lessons(self):
        return list(self.lessons)

    def save_trade_lessons(self, items):
        self.saves += 1
        self.lessons = list(items)


class TestImprovementStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rules_path = os.path.join(self.tmp.name, "rules.md")
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write("# Rules\n\n## Mandate Registry\n- MANDATE_52: trailing stop.\n")
        self.svc = FakeLessonService([{"lesson": "Existing"}])
        self.written = []

        def writer(name, content):
            self.written.append(content)
            with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8") as f:
                f.write(content)

        self.store = ip.ImprovementProposalStore(
            store_path=os.path.join(self.tmp.name, "improvements.json"),
            rules_path=self.rules_path,
            service_factory=lambda: self.svc,
            rules_writer=writer,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_staging_dedupes_pending_and_persists(self):
        a = self.store.stage_lesson("Tighten stops pre-PCE", "umac", source="Terminal Orchestrator")
        b = self.store.stage_lesson("  tighten   stops pre-pce ", "UMAC")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["ticker"], "UMAC")
        reloaded = ip.ImprovementProposalStore(store_path=self.store.store_path)
        self.assertEqual(len(reloaded.list()), 1)

    def test_apply_lesson_uses_edited_text_and_marks_applied(self):
        p = self.store.stage_lesson("Draft lesson", "UMAC")
        applied = self.store.apply(p["id"], edited_text="Final lesson text")
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(self.svc.lessons[-1]["lesson"], "Final lesson text")
        self.assertEqual(self.store.list(), [])
        with self.assertRaises(ip.ImprovementStateError):
            self.store.apply(p["id"])

    def _read(self, name):
        with open(os.path.join(self.tmp.name, name), encoding="utf-8") as f:
            return f.read()

    CORE = '# R\n\n## Risk\n<a name="mandate_48"></a>\n### [MANDATE_48] LOCK\n- **Content:** Wait 5 minutes.\n- **Cap:** 25%\n\n---\n\n## Later\nbody\n'
    REFERENCE = (
        '<a name="enh_47"></a>\n<a name="enh_47_shield"></a>\n- **[ENH_47 - Shield]**\n  - **Status:** ACTIVE\n- **Neighbour:** keep\n'
        '<a name="enh_245"></a>\n### [ENH_245] OLD\n- **Status:** CONSOLIDATED -> See [#mandate_48](rules.md#mandate_48) (x).\n'
    )

    def _stage_changes(self, reply, *changes):
        for name, text in (("rules.md", self.CORE), ("rules_reference.md", self.REFERENCE)):
            with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8") as f:
                f.write(text)
        prompts = []
        proposals = [{"rule_id": r, "text": c, "action": "MODIFY", "justification": ""} for r, c in changes]
        self.store.stage_rule_changes(proposals, lambda prompt: prompts.append(prompt) or reply, turn_id="t1")
        return self.store.list(turn_id="t1"), prompts

    def test_changes_to_one_rule_become_one_full_rewrite(self):
        new = "### [MANDATE_48] LOCK\n- **Content:** Wait 9 minutes.\n- **Cap:** 25%"
        # ENH_245 was consolidated into MANDATE_48, so both changes belong to the same rule.
        cards, prompts = self._stage_changes(f'<rule id="1">\n{new}\n</rule>', ("MANDATE_48", "Wait 9 minutes."), ("ENH_245", "Keep the cap."))
        self.assertEqual([(c["text"], c["change"]) for c in cards], [(new, "MODIFY: Wait 9 minutes.\nMODIFY: Keep the cap.")])
        self.assertEqual(len(prompts), 1)
        self.assertIn(cards[0]["current_text"], prompts[0])
        self.store.apply(cards[0]["id"], edited_text=new.replace("9", "10"))
        self.assertEqual(self._read("rules.md"), self.CORE.replace("Wait 5", "Wait 10"))
        self.assertEqual(self._read("rules_reference.md"), self.REFERENCE)

    def test_unusable_draft_leaves_the_current_text_for_the_owner_to_edit(self):
        for reply in ("", '<rule id="1">\n- **[ENH_47 - Renamed]**\n  - x\n</rule>', '<rule id="1">\n- **[ENH_47 - Shield]**\n- **Spill:** x\n</rule>'):
            with self.subTest(reply=reply):
                cards, _ = self._stage_changes(reply, ("ENH_47", f"Change {len(reply)}"))
                card = cards[-1]
                self.assertEqual(card["text"], "- **[ENH_47 - Shield]**\n  - **Status:** ACTIVE")
                for text in (None, card["text"] + "\n## New section", card["text"] + '\n<a name="x"></a>', "Only a sentence."):
                    with self.assertRaises(ip.ImprovementValidationError):
                        self.store.apply(card["id"], edited_text=text)
        self.assertEqual(self.written, [])

    def test_stage_rule_changes_runs_rules_steward_audit_on_new_and_modified_rules(self):
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write(self.CORE)
        with open(os.path.join(self.tmp.name, "rules_reference.md"), "w", encoding="utf-8") as f:
            f.write(self.REFERENCE)
        new_m48 = "### [MANDATE_48] LOCK\n- **Content:** Wait 9 minutes.\n- **Cap:** 25%"
        steward_prompts = []
        steward_reply = (
            '```json\n'
            '{"reviews": ['
            '{"id": "1", "verdict": "FINDINGS", "change_class": "B", '
            '"summary": "Near-duplicate of existing ENH_47 shield.", '
            '"findings": ["Overlaps ENH_47; consider modifying ENH_47 instead."]}, '
            '{"id": "2", "verdict": "CLEAN", "change_class": "B", '
            '"summary": "No contradictions with active rules.", "findings": []}'
            ']}\n```'
        )
        reaudit_reply = (
            '{"reviews": [{"id": "1", "verdict": "CLEAN", "change_class": "B", '
            '"summary": "Harmonized with ENH_47.", "findings": []}]}'
        )
        proposals = [
            {"rule_id": "NEW_RULE", "text": "Halve size before PCE.", "action": "ADD", "justification": "Row 3"},
            {"rule_id": "MANDATE_48", "text": "Wait 9 minutes.", "action": "MODIFY", "justification": "Row 4"},
        ]
        gen_prompts = []

        def fake_generate(prompt):
            gen_prompts.append(prompt)
            if "\n<steward_feedback>\n" in prompt:
                return '<rule id="1">\nHalve size before PCE (harmonized with ENH_47).\n</rule>'
            return f'<rule id="1">\n{new_m48}\n</rule>'

        def fake_steward(prompt):
            steward_prompts.append(prompt)
            return steward_reply if len(steward_prompts) == 1 else reaudit_reply

        self.store.stage_rule_changes(
            proposals,
            fake_generate,
            turn_id="t-steward",
            steward_audit=fake_steward,
        )
        # First audit reviews both items; second audit re-checks only the revised NEW_RULE.
        self.assertEqual(len(steward_prompts), 2)
        self.assertIn("MANDATE_48", steward_prompts[0])
        self.assertIn("Halve size before PCE.", steward_prompts[0])
        self.assertIn("harmonized with ENH_47", steward_prompts[1])
        proposed_section = steward_prompts[1].split("<proposed_rules>", 1)[1].split("</proposed_rules>", 1)[0]
        self.assertNotIn("MANDATE_48", proposed_section)
        # Second generate call incorporates findings for NEW_RULE only (MANDATE_48 was CLEAN).
        self.assertEqual(len(gen_prompts), 2)
        self.assertIn("\n<steward_feedback>\n", gen_prompts[1])
        self.assertIn("Overlaps ENH_47; consider modifying ENH_47 instead.", gen_prompts[1])
        self.assertNotIn("MANDATE_48", gen_prompts[1])
        cards = self.store.list(turn_id="t-steward")
        self.assertEqual(len(cards), 2)
        by_id = {c["rule_id"]: c for c in cards}
        self.assertEqual(by_id["NEW_RULE"]["text"], "Halve size before PCE (harmonized with ENH_47).")
        self.assertEqual(by_id["NEW_RULE"]["steward_review"]["verdict"], "CLEAN")
        self.assertEqual(by_id["NEW_RULE"]["steward_review"]["change_class"], "B")
        self.assertIs(by_id["NEW_RULE"]["steward_review"]["incorporated"], True)
        self.assertEqual(by_id["NEW_RULE"]["steward_review"]["findings"], [])
        self.assertEqual(by_id["MANDATE_48"]["text"], new_m48)
        self.assertEqual(by_id["MANDATE_48"]["steward_review"]["verdict"], "CLEAN")
        self.assertEqual(by_id["MANDATE_48"]["steward_review"]["findings"], [])
        self.assertNotIn("incorporated", by_id["MANDATE_48"]["steward_review"])

    def test_incorporate_steward_findings_updates_modified_rule_and_holds_back_non_clean(self):
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write(self.CORE)
        draft_m48 = "### [MANDATE_48] LOCK\n- **Content:** Wait 9 minutes.\n- **Cap:** 25%"
        revised_m48 = "### [MANDATE_48] LOCK\n- **Content:** Wait 9 minutes (retrospective).\n- **Cap:** 25%"
        long_finding = "Scope boundary: " + ("clarify ordering " * 30).strip()
        steward_findings = json.dumps({
            "reviews": [{
                "id": "1",
                "verdict": "FINDINGS",
                "change_class": "B",
                "summary": "Clarify scope boundary.",
                "findings": [long_finding],
            }]
        })
        steward_clean = json.dumps({
            "reviews": [{
                "id": "1",
                "verdict": "CLEAN",
                "change_class": "B",
                "summary": "Resolved scope boundary.",
                "findings": [],
            }]
        })
        proposals = [{"rule_id": "MANDATE_48", "text": "Wait 9 minutes.", "action": "MODIFY", "justification": "Obs"}]
        # Valid revision clears as CLEAN on re-audit and is staged.
        def gen_ok(p):
            return f'<rule id="1">\n{revised_m48 if "\n<steward_feedback>\n" in p else draft_m48}\n</rule>'

        calls = []

        def steward_ok(_p):
            calls.append(1)
            return steward_findings if len(calls) == 1 else steward_clean

        self.store.stage_rule_changes(
            proposals,
            gen_ok,
            turn_id="t-steward-mod-ok",
            steward_audit=steward_ok,
        )
        ok_card = self.store.list(turn_id="t-steward-mod-ok")[0]
        self.assertEqual(ok_card["text"], revised_m48)
        self.assertEqual(ok_card["steward_review"]["verdict"], "CLEAN")
        self.assertIs(ok_card["steward_review"]["incorporated"], True)

        # Invalid revision (renames first line) stays non-CLEAN and is held back.
        bad_m48 = "### [MANDATE_48] RENAMED\n- **Content:** Wait 9 minutes.\n- **Cap:** 25%"

        def gen_bad(p):
            return f'<rule id="1">\n{bad_m48 if "\n<steward_feedback>\n" in p else draft_m48}\n</rule>'

        held = []
        staged = self.store.stage_rule_changes(
            proposals,
            gen_bad,
            turn_id="t-steward-mod-bad",
            steward_audit=lambda _p: steward_findings,
            on_held_back=lambda rid, rev: held.append((rid, rev)),
        )
        self.assertEqual(staged, [])
        self.assertEqual(self.store.list(turn_id="t-steward-mod-bad"), [])
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0][0], "MANDATE_48")
        self.assertEqual(held[0][1]["verdict"], "FINDINGS")
        self.assertEqual(held[0][1]["findings"][0], long_finding)
        self.assertIs(held[0][1]["incorporated"], False)

    def test_stage_rule_changes_holds_back_unparseable_steward_reply(self):
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write(self.CORE)
        proposals = [{"rule_id": "NEW_RULE", "text": "Tighten stop.", "action": "ADD", "justification": "Row 1"}]
        held = []
        staged = self.store.stage_rule_changes(
            proposals,
            lambda _p: "",
            turn_id="t-steward-bad",
            steward_audit=lambda _p: "not valid json",
            on_held_back=lambda rid, rev: held.append((rid, rev)),
        )
        self.assertEqual(staged, [])
        self.assertEqual(self.store.list(turn_id="t-steward-bad"), [])
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0][0], "NEW_RULE")
        self.assertEqual(held[0][1]["verdict"], "UNAVAILABLE")
        self.assertEqual(held[0][1]["findings"], [])

    def test_apply_is_refused_when_the_change_would_break_the_rule_files(self):
        cards, _ = self._stage_changes('<rule id="1">\n### [MANDATE_48] LOCK\n- new\n</rule>', ("MANDATE_48", "x"))
        broken = "### [MANDATE_48] LOCK\n- **Content:** Wait 5 minutes per ENH_999.\n- **Cap:** 25%"
        with self.assertRaises(ip.ImprovementValidationError) as ctx:
            self.store.apply(cards[0]["id"], edited_text=broken)
        self.assertIn("ENH_999 is cited but defined nowhere", str(ctx.exception))
        self.assertEqual(self.written, [])
        self.assertEqual(self.store.list(turn_id="t1")[0]["status"], "pending")

    def test_apply_is_refused_when_the_rule_changed_since_the_proposal(self):
        cards, _ = self._stage_changes('<rule id="1">\n### [MANDATE_48] LOCK\n- new\n</rule>', ("MANDATE_48", "x"))
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write(self.CORE.replace("25%", "30%"))
        with self.assertRaises(ip.ImprovementStateError):
            self.store.apply(cards[0]["id"])
        self.assertEqual(self.written, [])

    def test_apply_adds_a_registered_rule_when_none_exists(self):
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write("# R\n\n## Mandate Registry\n- [A-3](#amendment_a_3): GATE\n\n## Execution Protocols\nold\n\n## Later\nbody\n")
        applied = self.store.apply(self.store.stage_rule("NEW_RULE", "x" * 120, justification="UMAC -7%")["id"])
        rules = self._read("rules.md")
        self.assertEqual(applied["amendment_id"], "A-4")
        self.assertIn("): GATE\n- [A-4](#amendment_a_4): " + "x" * 90 + "…\n\n## Execution Protocols", rules)
        self.assertIn('old\n\n<a name="amendment_a_4"></a>\n### [A-4] ', rules)
        self.assertIn("- **Justification:** UMAC -7%\n\n## Later\nbody\n", rules)

    def test_every_real_rule_can_be_rewritten_without_touching_its_neighbours(self):
        texts = ip.ImprovementProposalStore()._read_rules()
        ids = set(re.findall(r"^- \[((?:ENH|MANDATE|L|A)[-_][^\]]+)\]\(", texts["rules.md"], re.MULTILINE))
        self.assertGreater(len(ids), 150)
        for rule_id in sorted(ids):
            with self.subTest(rule=rule_id):
                name, start, current = ip.find_rule(texts, rule_id)
                self.assertLess(len(current), ip.MAX_RULE_CHARS)
                new = current + "\n  - probe"
                rec = {"id": "imp-1", "rule_id": rule_id, "current_text": current}
                _, content, _ = ip.merge_rule_change(texts, rec, new, "2026-12-04T00:00:00Z")
                self.assertEqual(content, texts[name][:start] + new + texts[name][start + len(current):])

    def test_agents_cannot_apply_and_discard_writes_nothing(self):
        p = self.store.stage_rule("ENH_9", "Rule text")
        with execution_role_context("Review Engine"):
            with self.assertRaises(PermissionError):
                self.store.apply(p["id"])
        self.assertEqual(self.store.discard(p["id"])["status"], "discarded")
        self.assertEqual(self.written, [])
        with self.assertRaises(ip.ImprovementNotFoundError):
            self.store.discard("imp-missing")

    def test_both_rule_files_go_through_the_owner_approval_guard(self):
        # Real guard, fake disk write: each approval covers one write of exactly that file and content.
        import tools

        store = ip.ImprovementProposalStore(store_path=os.path.join(self.tmp.name, "i2.json"))
        for rule_id, name in (("MANDATE_48", "rules.md"), ("ENH_117", "rules_reference.md")):
            with self.subTest(file=name), patch.object(tools, "atomic_write_text") as write:
                current = ip.find_rule(store._read_rules(), rule_id)[2]
                new = f"{current}\n  - Guarded change to {rule_id}"
                store.apply(store.stage_rule(rule_id, new, current_text=current)["id"])
                path, content = write.call_args.args
                self.assertEqual(path, os.path.join("gem_trading_rules", name))
                self.assertIn(f"Guarded change to {rule_id}", content)
                with self.assertRaises(PermissionError):
                    tools.write_rule_file(name, content)
                write.assert_called_once()
        with self.assertRaises(ValueError):
            tools.write_rule_file("../config.json", "x")


class TestRuleProposalParsing(unittest.TestCase):
    def test_parses_id_action_text_and_justification(self):
        line = "- **[RULE_PROPOSAL] MANDATE_52** — MODIFY: Tighten trailing stop to 1.0% before Tier-1 data. Justification: UMAC rows 2026-11-24."
        p = ip.parse_rule_proposal_line(line)
        self.assertEqual(p["rule_id"], "MANDATE_52")
        self.assertEqual(p["action"], "MODIFY")
        self.assertEqual(p["text"], "Tighten trailing stop to 1.0% before Tier-1 data")
        self.assertEqual(p["justification"], "UMAC rows 2026-11-24.")

    def test_defaults_and_extraction(self):
        p = ip.parse_rule_proposal_line("* [RULE_PROPOSAL] Always log per-ticker decisions.")
        self.assertEqual((p["rule_id"], p["action"]), ("NEW_RULE", "ADD"))
        reply = "### 🎯 Actionable Recommendations\n- [LESSON] X — y\n- [RULE_PROPOSAL] ENH_259 — ADD: Rule one.\n- [RULE_PROPOSAL] ENH_260 — ADD: Rule two."
        self.assertEqual([x["rule_id"] for x in ip.extract_rule_proposals(reply)], ["ENH_259", "ENH_260"])
        self.assertIsNone(ip.parse_rule_proposal_line("[RULE_PROPOSAL]"))

    def test_lesson_items_from_payload_shapes(self):
        self.assertEqual(ip.lesson_items_from_payload("plain"), [{"text": "plain", "ticker": "PORTFOLIO"}])
        items = ip.lesson_items_from_payload({"new_trade_lessons": [{"rule": "L-1: a", "ticker": "UMAC"}, {"x": 1}]})
        self.assertEqual(items, [{"text": "L-1: a", "ticker": "UMAC"}])


class TestImprovementEndpoints(unittest.TestCase):
    def setUp(self):
        import web_server
        self.ws = web_server
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = FakeLessonService()
        self.store = ip.ImprovementProposalStore(
            store_path=os.path.join(self.tmp.name, "imp.json"),
            rules_path=os.path.join(self.tmp.name, "rules.md"),
            service_factory=lambda: self.svc,
            rules_writer=lambda c: None,
        )
        self.patch = patch.object(web_server, "IMPROVEMENT_STORE", self.store)
        self.patch.start()
        self.client = TestClient(web_server.app, headers=_gem_session_headers())

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_list_apply_discard_flow(self):
        p = self.store.stage_lesson("Lesson A")
        q = self.store.stage_lesson("Lesson B")
        self.assertEqual(len(self.client.get("/api/improvements").json()["proposals"]), 2)
        r = self.client.post(f"/api/improvements/{p['id']}/apply", json={"text": "Lesson A edited"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.svc.lessons[-1]["lesson"], "Lesson A edited")
        self.assertEqual(self.client.post(f"/api/improvements/{p['id']}/apply").status_code, 409)
        self.assertEqual(self.client.post(f"/api/improvements/{q['id']}/discard").status_code, 200)
        self.assertEqual(self.client.post("/api/improvements/imp-nope/apply").status_code, 404)
        self.assertEqual(self.client.post(f"/api/improvements/{q['id']}/apply", content=b"{bad").status_code, 422)

    def test_review_endpoint_stages_rule_proposals_for_its_turn(self):
        class Svc:
            def get_decision_log(self):
                return []

            def get_trade_lessons(self):
                return []

        reply = "### 🎯 Actionable Recommendations\n- [RULE_PROPOSAL] ENH_259 — ADD: Halve size before PCE. Justification: row 3."
        with patch.object(self.ws, "get_persistence_service", return_value=Svc()), \
                patch.object(self.ws, "review_log_engine", return_value=reply):
            body = self.client.post("/api/review", json={"message": "Review Log", "turn_id": "turn-imp-1"}).json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(len(body["improvement_proposals"]), 1)
        staged = body["improvement_proposals"][0]
        self.assertEqual((staged["kind"], staged["rule_id"], staged["turn_id"]), ("rule", "ENH_259", "turn-imp-1"))
        self.assertIsNone(self.store.current_turn_id)

    def test_review_endpoint_invokes_rules_steward_when_rules_file_exists(self):
        class Svc:
            def get_decision_log(self):
                return []

            def get_trade_lessons(self):
                return []

        with open(os.path.join(self.tmp.name, "rules.md"), "w", encoding="utf-8") as f:
            f.write("# Core\n\n## Mandate Registry\n- [ENH_47](#enh_47): Shield\n")

        class FakeReply:
            def __init__(self, text):
                self.text = text

        audit_calls = []

        def fake_gen(prompt, *_args, **_kwargs):
            if "\n<steward_feedback>\n" in prompt:
                return FakeReply('<rule id="1">\nHalve size before PCE (harmonized with ENH_47).\n</rule>')
            audit_calls.append(prompt)
            if len(audit_calls) == 1:
                return FakeReply(
                    '{"reviews": [{"id": "1", "verdict": "FINDINGS", "change_class": "B", '
                    '"summary": "Overlaps ENH_47.", "findings": ["Near-duplicate of ENH_47."]}]}'
                )
            return FakeReply(
                '{"reviews": [{"id": "1", "verdict": "CLEAN", "change_class": "B", '
                '"summary": "Harmonized with ENH_47.", "findings": []}]}'
            )

        reply = "### 🎯 Actionable Recommendations\n- [RULE_PROPOSAL] ENH_259 — ADD: Halve size before PCE. Justification: row 3."
        with patch.object(self.ws, "get_persistence_service", return_value=Svc()), \
                patch.object(self.ws, "review_log_engine", return_value=reply), \
                patch.object(self.ws.framework, "generate_response_with_fallback", side_effect=fake_gen) as mock_gen:
            body = self.client.post("/api/review", json={"message": "Review Log", "turn_id": "turn-steward-1"}).json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(mock_gen.call_count, 3)
        staged = body["improvement_proposals"][0]
        self.assertEqual(staged["text"], "Halve size before PCE (harmonized with ENH_47).")
        self.assertEqual(staged["steward_review"]["verdict"], "CLEAN")
        self.assertEqual(staged["steward_review"]["change_class"], "B")
        self.assertIs(staged["steward_review"]["incorporated"], True)
        self.assertEqual(staged["steward_review"]["findings"], [])

    def test_stage_modify_supersedes_older_pending_for_same_rule(self):
        first = self.store.stage_rule(
            "MANDATE_26", "First rewrite text.", action="MODIFY",
            current_text="Original.", change="Draft 1",
        )
        other = self.store.stage_rule(
            "MANDATE_52", "Other rule text.", action="MODIFY",
            current_text="Other orig.", change="Other draft",
        )
        second = self.store.stage_rule(
            "MANDATE_26", "Second rewrite text.", action="MODIFY",
            current_text="Original.", change="Draft 2",
        )
        pending_ids = {p["id"] for p in self.store.list(status="pending")}
        self.assertEqual(pending_ids, {second["id"], other["id"]})
        old_rec = self.store.get(first["id"])
        self.assertEqual(old_rec["status"], ip.STATUS_SUPERSEDED)
        self.assertEqual(old_rec["superseded_by"], second["id"])

    def test_apply_modify_supersedes_other_pending_for_same_rule(self):
        rule_block = "### [ENH_104] STOP_TELEMETRY\n- **Status:** ACTIVE\n- Original body."
        new_block = "### [ENH_104] STOP_TELEMETRY\n- **Status:** ACTIVE\n- Updated body."
        rules_file = os.path.join(self.tmp.name, "rules.md")
        with open(rules_file, "w", encoding="utf-8") as f:
            f.write(f'# Rules\n\n<a name="enh_104"></a>\n{rule_block}\n')
        written = {}
        store = ip.ImprovementProposalStore(
            store_path=os.path.join(self.tmp.name, "imp_apply_sup.json"),
            rules_path=rules_file,
            service_factory=lambda: self.svc,
            rules_writer=lambda name, content: written.__setitem__(name, content),
        )
        p_a = store.stage_rule("ENH_104", new_block, action="MODIFY", current_text=rule_block, change="A")
        p_b = store.stage_rule("ENH_104", new_block, action="MODIFY", current_text=rule_block, change="B")
        p_other = store.stage_rule("MANDATE_52", "Other body.", action="MODIFY", current_text="Other.", change="C")
        # Simulate legacy store containing both pending ENH_104 drafts before applying p_b
        items = store._read_all()
        for it in items:
            if it["id"] == p_a["id"]:
                it["status"] = ip.STATUS_PENDING
                it.pop("superseded_by", None)
        with open(store.store_path, "w", encoding="utf-8") as f:
            json.dump({"proposals": items}, f)

        store.apply(p_b["id"], edited_text=new_block)
        self.assertEqual(store.get(p_b["id"])["status"], ip.STATUS_APPLIED)
        self.assertEqual(store.get(p_a["id"])["status"], ip.STATUS_SUPERSEDED)
        self.assertEqual(store.get(p_a["id"])["superseded_by"], p_b["id"])
        self.assertEqual(store.get(p_other["id"])["status"], ip.STATUS_PENDING)
        self.assertIn("Updated body.", written.get("rules.md", ""))


class TestDecisionLogBackfill(unittest.TestCase):
    def test_build_backfill_collapses_per_day_and_is_idempotent(self):
        import backfill_decision_log as bf

        def payload(directive, trade_state, price, sa):
            return json.dumps({
                "EXECUTION_PAYLOAD": {
                    "state_context": {"directive": directive},
                    "runtime_flags": {"trade_state": trade_state},
                    "risk_metrics": {"agreement_score_sa": sa},
                    "forensic_intelligence": {"trailing_stop_audit": [{"ticker": "UMAC", "current_price": price}]},
                },
                "mutable_state": {"portfolio_snapshot": [{"ticker": "UMAC", "shares": "1860"}]},
            })

        rows = [
            {"session_id": "s1", "ticker": "SESSION", "timestamp": "2026-11-24T15:00:00+00:00", "transcript_text": payload("HOLD", "NO_TRADE", "8.90", "0.93")},
            {"session_id": "s2", "ticker": "SESSION", "timestamp": "2026-11-24T18:00:00+00:00", "transcript_text": payload("REJECT", "NO_TRADE", "8.82", "0.92")},
            {"session_id": "s3", "ticker": "SESSION", "timestamp": "2026-11-24T16:00:00+00:00", "transcript_text": payload("EXECUTE", "TRIM", "8.74", "0.91")},
            {"session_id": "s4", "ticker": "SESSION", "timestamp": "2026-11-25T15:00:00+00:00",
             "transcript_text": "### 🎯 Actionable Recommendations\n* **[TRIM] UMAC** — sell 465 at limit $8.67"},
            {"session_id": "s5", "ticker": "UMAC", "timestamp": "2026-09-22T15:00:00+00:00", "transcript_text": "already scorable"},
        ]
        plan = bf.build_backfill(rows, {"UMAC"})
        got = [(d["day"], d["action"], d["ticker"], d["price"], d["agreement_score_sa"], d["sources"]) for d in plan]
        self.assertEqual(got, [
            ("2026-11-24", "HOLD", "UMAC", 8.82, 0.92, ["s1", "s2"]),
            ("2026-11-24", "TRIM", "UMAC", 8.74, 0.91, ["s3"]),
            ("2026-11-25", "TRIM", "UMAC", None, None, ["s4"]),
        ])
        done = rows + [{"session_id": "backfill-s2", "ticker": "UMAC", "timestamp": "2026-11-24T18:00:00+00:00",
                        "votes": {"source": bf.BACKFILL_SOURCE, "backfilled_from": "s2", "collapsed_sources": ["s1", "s2"]}}]
        self.assertEqual([d["sources"] for d in bf.build_backfill(done, {"UMAC"})], [["s3"], ["s4"]])


if __name__ == "__main__":
    unittest.main()
