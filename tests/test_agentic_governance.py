"""
Agentic Governance, Manifest Parity, Directive Size-Ceiling, Stage-Gate, Stop Hook & Security Audit Tests.

Verifies code-enforced governance adapted from tk-site-new:
  1. Single-source role registry parity (.agents/agents/<role>/agent.md & .claude/agents/<role>.md).
  2. Strict directive size ceiling (< 23,500 bytes) and Project State Brief (< 150 lines).
  3. Stage-gate orchestrator Protocol 05 routing, Protocol 06 enforcement, and hygiene detection.
  4. Dual-runtime Stop hook contract & infinite-loop guard.
  5. Security auditor clean baseline & negative detection on injected secret/CORS/bind/subprocess flaws.
  6. Headless dashboard UI verifier CLI & metric evaluator contracts.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit_security  # noqa: E402
import hook_stop_verify  # noqa: E402
import stage_gate  # noqa: E402
import sync_agent_manifests  # noqa: E402


class TestAgenticManifestsAndCeilings(unittest.TestCase):
    def test_role_registry_and_manifests_have_zero_drift_or_policy_errors(self):
        res = sync_agent_manifests.sync_agent_manifests(repo_root=ROOT, write=False)
        self.assertEqual(res["problems"], [], f"Role policy problems: {res['problems']}")
        self.assertEqual(res["drift"], [], f"Manifest drift detected: {res['drift']}")
        self.assertTrue(res["ok"])

    def test_no_authoring_roles_expose_zero_write_tools_in_both_runtimes(self):
        registry = sync_agent_manifests.load_registry(ROOT)
        by_name = {r["name"]: r for r in registry["roles"]}
        for ro_role in (
            "architecture-subagent",
            "security-subagent",
            "independent-reviewer-subagent",
            "browser-subagent",
            "rules-steward-subagent",
        ):
            self.assertIn(ro_role, by_name)
            self.assertTrue(by_name[ro_role]["noAuthoring"])
            for rt, forbidden in sync_agent_manifests.AUTHORING_TOOLS.items():
                tools = set(by_name[ro_role][rt]["tools"])
                self.assertEqual(tools & forbidden, set(), f"{ro_role} leaked write tools in {rt}")

    def test_design_subagent_is_strictly_on_demand_in_both_runtimes(self):
        registry = sync_agent_manifests.load_registry(ROOT)
        by_name = {r["name"]: r for r in registry["roles"]}
        design = by_name["design-subagent"]
        self.assertTrue(design["onDemand"])
        self.assertIn("ON-DEMAND", design["antigravity"]["description"])
        self.assertIn("ON-DEMAND", design["claude"]["description"])

    def test_rules_steward_subagent_is_read_only_and_on_demand(self):
        registry = sync_agent_manifests.load_registry(ROOT)
        by_name = {r["name"]: r for r in registry["roles"]}
        steward = by_name["rules-steward-subagent"]
        self.assertTrue(steward["noAuthoring"])
        self.assertTrue(steward["onDemand"])
        self.assertIn("ON-DEMAND", steward["antigravity"]["description"])
        self.assertIn("ON-DEMAND", steward["claude"]["description"])
        # Required before an agent commits rule or engine-instruction changes (Owner decision 2026-12-22).
        for text in (steward["claude"]["description"], steward["antigravity"]["trigger"]):
            self.assertIn("gem_trading_rules/", text)
            self.assertIn("engine_instructions/", text)
        agents_md = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("an agent MUST run `rules-steward-subagent` on the diff", agents_md)
        ag_manifest = (ROOT / ".agents" / "agents" / "rules-steward-subagent" / "agent.md").read_text(encoding="utf-8")
        cl_manifest = (ROOT / ".claude" / "agents" / "rules-steward-subagent.md").read_text(encoding="utf-8")
        for forbidden in ("write_file", "edit_file", "notebook_edit", "Edit", "Write", "NotebookEdit"):
            self.assertNotIn(f"- {forbidden}", ag_manifest)
        self.assertNotIn("Edit", cl_manifest.split("---")[1])
        self.assertNotIn("Write", cl_manifest.split("---")[1])

    def test_directive_byte_ceilings_and_project_state_line_limit(self):
        files = stage_gate.directive_files_to_check(ROOT)
        self.assertGreaterEqual(len(files), 15)
        for fpath in files:
            size = fpath.stat().st_size
            self.assertLess(
                size,
                stage_gate.DIRECTIVE_MAX_BYTES,
                f"{fpath.relative_to(ROOT).as_posix()} is {size} bytes (limit < {stage_gate.DIRECTIVE_MAX_BYTES})",
            )
        state_path = ROOT / "docs" / "governance" / "project-state.md"
        lines = len(state_path.read_text(encoding="utf-8").splitlines())
        self.assertLess(
            lines,
            stage_gate.PROJECT_STATE_MAX_LINES,
            f"project-state.md has {lines} lines (limit < {stage_gate.PROJECT_STATE_MAX_LINES})",
        )


    def test_static_prefix_is_lean_and_cross_tool(self):
        agents_md = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLess(len(agents_md.splitlines()), 200, "root AGENTS.md must stay under 200 lines")
        self.assertEqual((ROOT / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")
        self.assertFalse((ROOT / ".agents" / "AGENTS.md").exists(), "legacy .agents/AGENTS.md must not return")
        for line in agents_md.splitlines():
            for token in line.split():
                if token.startswith("@") and not token.startswith("@'"):
                    self.fail(f"root AGENTS.md must not contain bare @imports: {line!r}")

    def test_no_always_on_rules_and_handoff_is_gitignored(self):
        for rule in sorted((ROOT / ".agents" / "rules").glob("*.md")):
            self.assertNotIn("trigger: always_on", rule.read_text(encoding="utf-8"), rule.name)
        proc = subprocess.run(["git", "check-ignore", "-q", "HANDOFF.md"], cwd=ROOT)
        self.assertEqual(proc.returncode, 0, "HANDOFF.md must be gitignored")
        self.assertTrue(hook_stop_verify.is_ignored_path("HANDOFF.md"))
        template = ROOT / "docs" / "agents" / "skills" / "handover" / "HANDOFF.template.md"
        self.assertLess(template.stat().st_size, 12_000, "HANDOFF template must leave room under the 3,000-token cap")

    def test_rules_and_skills_are_mirrored_for_both_runtimes(self):
        registry = sync_agent_manifests.load_registry(ROOT)
        for skill in registry["skills"]:
            for rel_dir in sync_agent_manifests.SKILL_DIRS.values():
                text = (ROOT / rel_dir / skill["name"] / "SKILL.md").read_text(encoding="utf-8")
                self.assertTrue(text.startswith(f"---\nname: {skill['name']}\ndescription: "), rel_dir)
        for rule in registry["rules"]:
            for runtime in sync_agent_manifests.rule_runtimes(rule):
                path = ROOT / sync_agent_manifests.RULE_DIRS[runtime] / f"{rule['name']}.md"
                self.assertTrue(path.is_file(), path)
        for role in registry["roles"]:
            self.assertIn(role["claude"].get("effort"), sync_agent_manifests.VALID_EFFORTS, role["name"])
            self.assertNotIn("model", role["antigravity"], role["name"])

    def test_generated_frontmatter_is_valid_yaml(self):
        try:
            import yaml  # transitive dependency; not required for the app
        except ImportError:
            self.skipTest("PyYAML not installed")
        registry = sync_agent_manifests.load_registry(ROOT)
        for rel_path, content in sync_agent_manifests.generated_targets(registry, ROOT):
            if not content.startswith("---\n"):
                continue
            front = yaml.safe_load(content.split("---\n")[1])
            self.assertIsInstance(front, dict, rel_path)
            if "description" in front:
                self.assertIsInstance(front["description"], str, rel_path)


class TestStageGateAndStopHook(unittest.TestCase):
    def test_protocol_05_test_routing(self):
        mods_py, js_py = stage_gate.select_test_targets(["python/tools.py"], mode="scoped")
        self.assertIn("tests.test_investment_regression", mods_py)
        self.assertIn("tests.test_permissions", mods_py)
        self.assertIn("tests.test_tool_dispatch", mods_py)
        self.assertIn("tests.test_agent_framework", mods_py)
        self.assertEqual(js_py, [])

        mods_db, _ = stage_gate.select_test_targets(["python/persistence/contracts.py"], mode="scoped")
        self.assertIn("tests.test_persistence_service", mods_db)
        self.assertNotIn("tests.test_heavy_market_data_separation", mods_db)

        mods_ui, js_ui = stage_gate.select_test_targets(["static/app.js"], mode="scoped")
        self.assertIn("tests.test_dashboard_scripts", mods_ui)
        self.assertIn("tests.test_chat_sanitizer", mods_ui)
        self.assertEqual(js_ui, ["tests/js/dashboard_load.test.js", "tests/js/sanitize_chat_html.test.js"])

        mods_gov, _ = stage_gate.select_test_targets(["AGENTS.md", "scripts/stage_gate.py"], mode="scoped")
        self.assertIn("tests.test_agentic_governance", mods_gov)
        mods_claude, _ = stage_gate.select_test_targets(["CLAUDE.md"], mode="scoped")
        self.assertIn("tests.test_agentic_governance", mods_claude)

    def test_quant_terminal_checks_and_saved_data_guard(self):
        changed = ["quant-terminal/server.js"]
        commands = stage_gate.terminal_check_commands(ROOT, changed, "scoped", "node")
        self.assertIn(str(ROOT / "quant-terminal" / "test" / "server.test.js"), commands["quant-terminal tests"])
        self.assertFalse([c for c in commands["quant-terminal tests"] if c.endswith("live.test.js")])
        self.assertEqual(stage_gate.terminal_check_commands(ROOT, changed, "fast", "node"), {})
        self.assertEqual(stage_gate.terminal_check_commands(ROOT, ["README.md"], "scoped", "node"), {})
        for path, expected in (("data/state.json", "deny"), ("public/vendor/x.js", "deny"), ("server.js", "allow")):
            decision, _ = hook_pre_tool_guard.check_file_write_target(f"quant-terminal/{path}", ROOT, ROOT)
            self.assertEqual(decision, expected, path)

    def test_user_docs_parity_check_passes_clean_and_flags_stale_refs(self):
        clean = stage_gate.check_user_docs_parity(ROOT, ["README.md"])
        self.assertTrue(clean["ok"], f"Unexpected user doc parity issues: {clean}")
        self.assertEqual(clean["reminders"], [])

        advisory = stage_gate.check_user_docs_parity(ROOT, ["static/index.html"])
        self.assertTrue(advisory["ok"])
        self.assertEqual(len(advisory["reminders"]), 1)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "docs").mkdir()
            (tmp_root / "README.md").write_text("Uses gemini-3.8 legacy model.\n", encoding="utf-8")
            (tmp_root / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
            (tmp_root / "docs" / "USER_GUIDE.md").write_text("# Guide\n", encoding="utf-8")
            dirty = stage_gate.check_user_docs_parity(tmp_root, ["README.md"])
            self.assertFalse(dirty["ok"])
            self.assertEqual(dirty["stale_hits"], [{"file": "README.md", "pattern": "gemini-3.8"}])

        doc_ag = (ROOT / ".agents" / "agents" / "documentation-subagent" / "agent.md").read_text(encoding="utf-8")
        self.assertIn("USER_GUIDE.md", doc_ag)
        self.assertIn("CHANGELOG.md", doc_ag)

    def test_hygiene_flags_unauthorized_stage_report_and_unignored_db(self):
        hygiene = stage_gate.check_artifact_hygiene(
            ROOT,
            ["docs/engineering/STAGE_99_UNSOLICITED_REPORT.md", "context/rogue.db", "scripts/stage_gate.py"],
        )
        self.assertFalse(hygiene["ok"])
        self.assertEqual(hygiene["unauthorized_stage_reports"], ["docs/engineering/STAGE_99_UNSOLICITED_REPORT.md"])
        self.assertEqual(hygiene["untracked_forbidden"], ["context/rogue.db"])

    def test_protected_asset_check_passes_on_clean_repo_and_flags_touched_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "engine_instructions").mkdir()
            (tmp_root / "scripts").mkdir()
            (tmp_root / "engine_instructions" / "terminal.md").write_text("# clean\n", encoding="utf-8")
            (tmp_root / "scripts" / "stage_gate.py").write_text("# clean\n", encoding="utf-8")
            for args in (
                ["git", "init"],
                ["git", "config", "user.email", "test@example.com"],
                ["git", "config", "user.name", "Test"],
                ["git", "add", "."],
                ["git", "commit", "-m", "init"],
            ):
                subprocess.run(args, cwd=str(tmp_root), check=True, capture_output=True, text=True)

            clean = stage_gate.check_protected_assets(tmp_root, ["scripts/stage_gate.py"])
            self.assertTrue(clean["ok"])

            # Explicit path argument triggers Protocol 06 block
            dirty_arg = stage_gate.check_protected_assets(tmp_root, ["engine_instructions/terminal.md"])
            self.assertFalse(dirty_arg["ok"])
            self.assertEqual(dirty_arg["touched"], ["engine_instructions/terminal.md"])

            # Live git diff modification on protected asset also fails closed
            (tmp_root / "engine_instructions" / "terminal.md").write_text("# modified\n", encoding="utf-8")
            dirty_diff = stage_gate.check_protected_assets(tmp_root, [])
            self.assertFalse(dirty_diff["ok"])

    def test_rules_md_is_editable_but_other_protected_assets_still_block(self):
        """Owner decision 2026-12-02: rules.md is no longer a Protocol 06 protected asset."""
        self.assertNotIn("gem_trading_rules/rules.md", stage_gate.PROTECTED_FINANCIAL_ASSETS)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "gem_trading_rules").mkdir()
            (tmp_root / "engine_instructions").mkdir()
            rules = tmp_root / "gem_trading_rules" / "rules.md"
            rules.write_text("# Rules\n- Existing rule.\n", encoding="utf-8")
            (tmp_root / "engine_instructions" / "x.md").write_text("# x\n", encoding="utf-8")
            for args in (
                ["git", "init"],
                ["git", "config", "user.email", "test@example.com"],
                ["git", "config", "user.name", "Test"],
                ["git", "config", "core.autocrlf", "false"],
                ["git", "add", "."],
                ["git", "commit", "-m", "init"],
            ):
                subprocess.run(args, cwd=str(tmp_root), check=True, capture_output=True, text=True)

            rules.write_text("# Rules\n- Existing rule, edited by an agent.\n", encoding="utf-8")
            edited = stage_gate.check_protected_assets(tmp_root, ["gem_trading_rules/rules.md"])
            self.assertTrue(edited["ok"], edited)
            self.assertEqual(edited["touched"], [])

            (tmp_root / "engine_instructions" / "x.md").write_text("# changed\n", encoding="utf-8")
            other = stage_gate.check_protected_assets(tmp_root, ["gem_trading_rules/rules.md", "engine_instructions/x.md"])
            self.assertFalse(other["ok"])
            self.assertEqual(other["touched"], ["engine_instructions/x.md"])

    def test_stop_hook_contracts_and_loop_guards(self):
        self.assertEqual(
            hook_stop_verify.format_decision(is_claude=False, allow=True),
            {"decision": "allow"},
        )
        self.assertEqual(
            hook_stop_verify.format_decision(is_claude=False, allow=False, reason="failed"),
            {"decision": "continue", "reason": "failed"},
        )
        self.assertEqual(
            hook_stop_verify.format_decision(is_claude=True, allow=True),
            {},
        )
        self.assertEqual(
            hook_stop_verify.format_decision(is_claude=True, allow=False, reason="failed"),
            {"decision": "block", "reason": "failed"},
        )

        # Env recursion guard
        res_env = hook_stop_verify.evaluate_stop_hook(
            raw_stdin=json.dumps({"hook_event_name": "Stop"}),
            repo_root=ROOT,
            env={"GEM_STOP_HOOK_VERIFYING": "1"},
        )
        self.assertEqual(res_env, {})

        # Claude stop_hook_active infinite-loop guard
        res_claude_loop = hook_stop_verify.evaluate_stop_hook(
            raw_stdin=json.dumps({"hook_event_name": "Stop", "stop_hook_active": True}),
            repo_root=ROOT,
            env={},
        )
        self.assertIn("systemMessage", res_claude_loop)

        # Ignored artifact path filtering
        self.assertTrue(hook_stop_verify.is_ignored_path(".agents/state/last-verification.json"))
        self.assertTrue(hook_stop_verify.is_ignored_path(".agents/logs/agent-events.jsonl"))
        self.assertFalse(hook_stop_verify.is_ignored_path("python/web_server.py"))

    def test_antigravity_stop_hook_guards_and_hooks_json_cwd_resolution(self):
        res_cont = hook_stop_verify.evaluate_stop_hook(
            raw_stdin=json.dumps({"hookEventName": "Stop", "continuationActive": True}),
            repo_root=ROOT,
            env={},
        )
        self.assertEqual(res_cont, {"decision": "allow"})

        res_cancel = hook_stop_verify.evaluate_stop_hook(
            raw_stdin=json.dumps({"hookEventName": "Stop", "terminationReason": "USER_CANCELED"}),
            repo_root=ROOT,
            env={},
        )
        self.assertEqual(res_cancel, {"decision": "allow"})

        res_exec = hook_stop_verify.evaluate_stop_hook(
            raw_stdin=json.dumps({"hookEventName": "Stop", "executionNum": 1}),
            repo_root=ROOT,
            env={},
        )
        self.assertEqual(res_exec, {"decision": "allow"})

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "scripts").mkdir()
            (tmp_root / "scripts" / "stage_gate.py").write_text("import sys; print('BLOCK'); sys.exit(1)\n", encoding="utf-8")
            (tmp_root / "scripts" / "demo.py").write_text("# changed\n", encoding="utf-8")
            for args in (
                ["git", "init"],
                ["git", "config", "user.email", "test@example.com"],
                ["git", "config", "user.name", "Test"],
                ["git", "add", "scripts/stage_gate.py"],
                ["git", "commit", "-m", "init"],
            ):
                subprocess.run(args, cwd=str(tmp_root), check=True, capture_output=True, text=True)

            stdin_payload = json.dumps({"hookEventName": "Stop", "conversationId": "conv-dedupe-1"})
            first = hook_stop_verify.evaluate_stop_hook(raw_stdin=stdin_payload, repo_root=tmp_root, env={})
            self.assertEqual(first["decision"], "continue")
            second = hook_stop_verify.evaluate_stop_hook(raw_stdin=stdin_payload, repo_root=tmp_root, env={})
            self.assertEqual(second, {"decision": "allow"})

        hooks_data = json.loads((ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        cmd = hooks_data["verify-on-stop"]["Stop"][0]["command"]
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(ROOT / ".agents"),
            input=json.dumps({"hookEventName": "Stop", "continuationActive": True}),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})


class TestSecurityAuditor(unittest.TestCase):
    def test_live_repo_security_audit_has_zero_blocking_findings(self):
        report = audit_security.run_security_audit(repo_root=ROOT)
        blocking = [f for f in report["findings"] if f["severity"] in ("CRITICAL", "HIGH")]
        self.assertEqual(blocking, [], f"Unexpected security findings: {blocking}")
        self.assertTrue(report["ok"])

    def test_security_auditor_catches_injected_secret_cors_bind_and_subprocess_flaws(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "python").mkdir()
            (tmp_root / "static").mkdir()
            (tmp_root / "python" / "bad.py").write_text(
                "\n".join(
                    [
                        "import subprocess",
                        'SECRET = "AIzaSyD12345678901234567890123456789012"',
                        'allow_origins=["*"]',
                        'uvicorn.run(app, host="0.0.0.0", port=8000)',
                        'subprocess.run(["agy", "--dangerously-skip-permissions"], shell=True)',
                    ]
                ),
                encoding="utf-8",
            )
            (tmp_root / "static" / "index.html").write_text(
                '<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>',
                encoding="utf-8",
            )
            (tmp_root / "package.json").write_text('{"devDependencies":{"marked":"15.0.12","dompurify":"3.2.6"}}', encoding="utf-8")

            report = audit_security.run_security_audit(repo_root=tmp_root)
            self.assertFalse(report["ok"])
            rules = {f["rule"] for f in report["findings"]}
            self.assertTrue(
                {
                    "SECRET_LEAKAGE",
                    "WILDCARD_CORS",
                    "NON_LOOPBACK_BIND",
                    "UNSAFE_SUBPROCESS_FLAG",
                    "SUBPROCESS_SHELL_TRUE",
                    "UNPINNED_CDN_SCRIPT",
                }.issubset(rules),
                f"Missing expected rules in {rules}",
            )


class TestDashboardUiVerifier(unittest.TestCase):
    def test_verify_dashboard_ui_syntax_and_pure_helpers(self):
        node_bin = shutil.which("node")
        if node_bin is None:
            self.skipTest("node not found on PATH")

        syntax = subprocess.run(
            [node_bin, "--check", str(ROOT / "scripts" / "verify_dashboard_ui.js")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        js_probe = (
            "const v = require('./scripts/verify_dashboard_ui.js');"
            "const opts = v.parseArgs(['--url', 'http://127.0.0.1:8000', '--widths', '1280', '--allow-fallback']);"
            "if (opts.widths[0] !== 1280 || !opts.allowFallback) process.exit(2);"
            "const pass = v.evaluatePageMetrics({httpStatus:200, scrollWidth:1280, innerWidth:1280, brokenImages:0, consoleErrors:[], failedSameOriginRequests:[]});"
            "const fail = v.evaluatePageMetrics({httpStatus:500, scrollWidth:1400, innerWidth:1280, brokenImages:1, consoleErrors:['boom'], failedSameOriginRequests:['500 /api/data']});"
            "if (!pass.ok || fail.ok || fail.issues.length !== 5) process.exit(3);"
            "console.log('UI_HELPER_OK');"
        )
        proc = subprocess.run(
            [node_bin, "-e", js_probe],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        self.assertIn("UI_HELPER_OK", proc.stdout)


import hook_pre_tool_guard  # noqa: E402


class TestPreToolGuardHook(unittest.TestCase):
    """PreToolUse guard: Protocol 06 / secret / generated-file denies, destructive-git denies, approval asks."""

    def _ag(self, name, args):
        payload = {"hookEventName": "PreToolUse", "cwd": str(ROOT), "toolCall": {"name": name, "args": args}}
        return hook_pre_tool_guard.evaluate_pre_tool_guard(json.dumps(payload), repo_root=ROOT)

    def test_file_writes_deny_protected_and_allow_lane_files(self):
        for rel in (
            "context/ssot.json",
            ".env",
            "context/gem.db",
            ".agents/agents/browser-subagent/agent.md",
            "docs/engineering/STAGE_99.md",
        ):
            for tool in ("edit_file", "write_file"):
                self.assertEqual(self._ag(tool, {"Path": str(ROOT / rel)})["decision"], "deny", (tool, rel))
        self.assertEqual(self._ag("edit_file", {"Path": "context/config.json"})["decision"], "deny")
        for tool in ("edit_file", "write_file"):  # Council instructions: consent prompt, never silent
            self.assertEqual(self._ag(tool, {"Path": str(ROOT / "engine_instructions" / "terminal.md")})["decision"], "ask")
        for rel in ("python/web_server.py", "static/app.js", "AGENTS.md", ".agents/hooks.json",
                    "gem_trading_rules/rules.md"):  # rules.md unprotected by Owner decision 2026-12-02
            self.assertEqual(self._ag("edit_file", {"Path": str(ROOT / rel)}), {"decision": "allow"}, rel)
        self.assertEqual(self._ag("run_command", {"CommandLine": "Set-Content gem_trading_rules/rules.md x"}),
                         {"decision": "allow"})
        self.assertEqual(self._ag("run_command", {"CommandLine": "Set-Content engine_instructions/terminal.md x"})["decision"],
                         "deny")

    def test_shell_writes_to_council_instructions_are_refused(self):
        target = "engine_instructions/terminal.md"

        def decide(tool, cmd):
            out = hook_pre_tool_guard.evaluate_pre_tool_guard(json.dumps({
                "hook_event_name": "PreToolUse", "cwd": str(ROOT), "tool_name": tool, "tool_input": {"command": cmd},
            }), repo_root=ROOT)
            return out.get("hookSpecificOutput", {}).get("permissionDecision", "allow")

        for cmd in (f"Set-Content {target} x", f"'x' | Out-File {target}", f"echo x >> {target}", f"sed -i 's/a/b/' {target}",
                    f"cp other.md {target}", f"$p='{target}'; Set-Content $p x", f"git checkout -- {target}",
                    f"python -c \"open('{target}', 'w').write('x')\"",
                    f"@'\nfrom pathlib import Path\nPath('{target}').write_text('x')\n'@ | python -"):
            for tool in ("Bash", "PowerShell"):
                self.assertEqual(decide(tool, cmd), "deny", (tool, cmd))
        for cmd in (f"sed -n 1,20p {target}", f"git diff -U0 {target}", f"Get-Content {target}", f"grep -n Math {target}",
                    f"git add {target}", f"git commit -m @'\nSet-Content note about {target}\n'@", "Set-Content notes.txt x"):
            self.assertEqual(decide("PowerShell", cmd), "allow", cmd)
        self.assertEqual(decide("PowerShell", "git push origin main"), "allow")

    def test_claude_settings_route_powershell_through_the_guard(self):
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("PowerShell", settings["hooks"]["PreToolUse"][0]["matcher"].split("|"))

    def test_shell_commands_deny_destructive_ask_writes_allow_reads(self):
        for cmd in ("git push --force origin main", "git reset --hard HEAD", "git commit --amend",
                    "git -C C:\\repo push -f origin main", "git clean -fd"):
            self.assertEqual(self._ag("run_command", {"CommandLine": cmd})["decision"], "deny", cmd)
        for cmd in ('git push origin main', 'git commit -m "feat: add x"', "pip install requests",
                    "npm install left-pad", "git -C C:\\repo merge --ff-only work"):
            self.assertEqual(self._ag("run_command", {"CommandLine": cmd})["decision"], "ask", cmd)
        for cmd in ("git status --short", "pip check", "npm run test:dashboard",
                    "@'\nprint('git push --force')\n'@ | python -",
                    'git log -n 5 --oneline'):
            self.assertEqual(self._ag("run_command", {"CommandLine": cmd}), {"decision": "allow"}, cmd)
        # Commit message text never triggers the amend deny.
        self.assertEqual(self._ag("run_command", {"CommandLine": 'git commit -m "docs: no --amend here"'})["decision"], "ask")

    def test_claude_code_payload_contract(self):
        blocked = hook_pre_tool_guard.evaluate_pre_tool_guard(json.dumps({
            "hook_event_name": "PreToolUse", "cwd": str(ROOT),
            "tool_name": "Edit", "tool_input": {"file_path": str(ROOT / "context" / "ssot.json")},
        }), repo_root=ROOT)
        self.assertEqual(blocked["hookSpecificOutput"]["permissionDecision"], "deny")
        consent = hook_pre_tool_guard.evaluate_pre_tool_guard(json.dumps({
            "hook_event_name": "PreToolUse", "cwd": str(ROOT),
            "tool_name": "Edit", "tool_input": {"file_path": str(ROOT / "engine_instructions" / "terminal.md")},
        }), repo_root=ROOT)
        self.assertEqual(consent["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertEqual(blocked["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        allowed = hook_pre_tool_guard.evaluate_pre_tool_guard(json.dumps({
            "hook_event_name": "PreToolUse", "cwd": str(ROOT),
            "tool_name": "Write", "tool_input": {"file_path": str(ROOT / "python" / "tools.py")},
        }), repo_root=ROOT)
        self.assertEqual(allowed, {})

    def test_hooks_json_pretooluse_command_runs_end_to_end(self):
        hooks_data = json.loads((ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        cmd = hooks_data["protocol-06-and-command-guard"]["PreToolUse"][0]["hooks"][0]["command"]
        payload = {"hookEventName": "PreToolUse", "cwd": str(ROOT),
                   "toolCall": {"name": "edit_file", "args": {"Path": str(ROOT / "context" / "ssot.json")}}}
        proc = subprocess.run(cmd, shell=True, cwd=str(ROOT / ".agents"), input=json.dumps(payload),
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip())["decision"], "deny")


if __name__ == "__main__":
    unittest.main()
