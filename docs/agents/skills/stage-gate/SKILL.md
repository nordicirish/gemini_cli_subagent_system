# Stage-Gate Verification (`/stage-gate`)

Run before any stage completion report or Reviewer acceptance verdict, or when invoked via `/stage-gate`. Run it once, after all edits are finished.

## Automated Runner
```powershell
.\.venv\Scripts\python.exe scripts/stage_gate.py --scoped
```
Use `--all` for milestone closeout and `--json` for machine-readable output. Also run `.\.venv\Scripts\python.exe scripts/audit_security.py` when touching security-sensitive files in `python/` or `static/index.html`.

`scripts/stage_gate.py` enforces:
1. **Git & scope inspection:** `git branch --show-current`, `git rev-parse HEAD`, `git status --porcelain -uall`.
2. **Protocol 06 invariance:** `git diff --exit-code` across `engine_instructions/` and the protected `context/*.json` files (`gem_trading_rules/rules.md` is not protected; review its diff manually).
3. **Hygiene, manifest parity & size ceilings:** rejects tracked `.db`/`.lock`/secret files and unauthorised `docs/engineering/STAGE_*.md`; validates `docs/agents/roles.json` parity via `scripts/sync_agent_manifests.py`; verifies < 23,500-byte directives and < 150-line `project-state.md`.
4. **Scope-proportional tests (Protocol 05):**
   - `python/` edits → fast core gate plus module-matched suites.
   - `static/` or `tests/js/` edits → `test_dashboard_scripts`, `test_chat_sanitizer`, and the Node `tests/js/*.test.js` suites when `node_modules` is present.
   - Governance edits (`AGENTS.md`, `CLAUDE.md`, `.agents/`, `.claude/`, `docs/agents/`, `docs/governance/`, `scripts/`) → `tests.test_agentic_governance`.
   - `compileall` and `pip check`.

## Report (chat only, ≤ 30 lines)
1. Branch and HEAD SHA
2. Scope & Protocol 06 check: `PASS` / `FAIL` (exact files)
3. Hygiene & manifest parity: `PASS` / `FAIL`
4. Tests: exact commands, counts, duration, exit codes (failing output trimmed to the relevant traceback)
5. Verdict: `ACCEPTED`, `ACCEPTED WITH LIMITATIONS`, or `REMEDIATION REQUIRED`
6. Owner Git commands: exact `git add <paths>` and `git commit -m "..."` for the Human Owner to run (never run them yourself)
