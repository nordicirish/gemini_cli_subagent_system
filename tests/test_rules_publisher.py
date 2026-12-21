"""Owner-approved commit and push of rule changes, run against throwaway git repositories."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(1, str(ROOT))

import rules_publisher as rp
from tool_registry import execution_role_context


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


class TestRulesPublisher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.remote = Path(tmp.name) / "remote.git"
        self.root = Path(tmp.name) / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git("config", key, value)
        (self.root / "gem_trading_rules").mkdir()
        for path in rp.RULE_FILES:
            (self.root / path).write_text("old\n", encoding="utf-8")
        (self.root / "other.txt").write_text("old\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "start")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "-u", "origin", "main")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def amend_rules(self, text="old\n### [AMENDMENT A-9] X\n"):
        (self.root / rp.RULE_FILES[0]).write_text(text, encoding="utf-8")

    def test_publishes_only_the_rule_files(self):
        self.amend_rules()
        (self.root / "other.txt").write_text("staged work\n", encoding="utf-8")
        self.git("add", "other.txt")
        changes = rp.pending_changes(self.root)
        self.assertIn("+### [AMENDMENT A-9]", changes["diff"])
        rp.publish(changes["fingerprint"], self.root)
        self.assertEqual(self.git("rev-parse", "origin/main"), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("show", "--name-only", "--format=%s", "HEAD").split("\n\n"), ["rules: owner-approved rule changes", rp.RULE_FILES[0]])
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "other.txt")
        self.assertEqual(rp.pending_changes(self.root)["diff"], "")

    def test_refuses_a_diff_the_owner_did_not_see(self):
        self.amend_rules()
        seen = rp.pending_changes(self.root)["fingerprint"]
        self.amend_rules("something else\n")
        head = self.git("rev-parse", "HEAD")
        with self.assertRaises(rp.RulesPublishError):
            rp.publish(seen, self.root)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_refuses_changes_that_break_the_rule_files(self):
        self.amend_rules("old\nTrim per ENH_999.\n")
        changes = rp.pending_changes(self.root)
        self.assertIn("ENH_999 is cited but defined nowhere", changes["blocked"])
        head = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(rp.RulesPublishError, "would break the rule files"):
            rp.publish(changes["fingerprint"], self.root)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_refuses_when_other_work_would_be_pushed_or_on_another_branch(self):
        (self.root / "other.txt").write_text("new\n", encoding="utf-8")
        self.git("commit", "-qam", "unrelated")
        self.amend_rules()
        with self.assertRaisesRegex(rp.RulesPublishError, "Other commits"):
            rp.publish(rp.pending_changes(self.root)["fingerprint"], self.root)
        self.git("checkout", "-q", "-b", "feature")
        with self.assertRaisesRegex(rp.RulesPublishError, "main branch"):
            rp.publish(rp.pending_changes(self.root)["fingerprint"], self.root)

    def test_failed_push_can_be_retried(self):
        self.amend_rules()
        self.git("remote", "set-url", "origin", str(self.remote) + "-missing")
        with self.assertRaisesRegex(rp.RulesPublishError, "push to GitHub failed"):
            rp.publish(rp.pending_changes(self.root)["fingerprint"], self.root)
        self.git("remote", "set-url", "origin", str(self.remote))
        changes = rp.pending_changes(self.root)
        self.assertFalse(changes["uncommitted"])
        rp.publish(changes["fingerprint"], self.root)
        self.assertEqual(self.git("rev-parse", "origin/main"), self.git("rev-parse", "HEAD"))

    def test_agents_cannot_publish(self):
        with execution_role_context("Review Engine"), self.assertRaises(PermissionError):
            rp.publish("anything", self.root)

    def test_endpoints(self):
        from fastapi.testclient import TestClient
        import web_server

        client = TestClient(web_server.app, headers=_gem_session_headers())
        with patch.object(web_server.rules_publisher, "publish", return_value="abc1234") as publish:
            res = client.post("/api/rule_changes/publish", json={"fingerprint": "f1"})
            self.assertEqual((res.status_code, res.json()["commit"]), (200, "abc1234"))
            publish.assert_called_once_with("f1")
            self.assertEqual(client.post("/api/rule_changes/publish").status_code, 422)
            publish.side_effect = rp.RulesPublishError("The push failed.")
            res = client.post("/api/rule_changes/publish", json={"fingerprint": "f1"})
            self.assertEqual((res.status_code, res.json()["detail"]), (409, "The push failed."))


if __name__ == "__main__":
    unittest.main()
