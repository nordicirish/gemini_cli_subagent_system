# GEM Agent Operating Rules (Antigravity + Claude Code)

Stable, always-loaded repository invariants. Keep this file under 200 lines and free of session state: active work lives in gitignored `HANDOFF.md` (updated via the `handover` skill), project architecture lives in `docs/governance/project-state.md`, and path-scoped lessons live in generated rules (`.agents/rules/`, `.claude/rules/`).

## 1. Authority & Roles
- **Human Owner** holds exclusive authority over stage scope, Protected Financial Assets (Protocol 06), trading/risk mandates, releases, and every Git write.
- **Architect / Reviewer** (high-reasoning model): read-only inspection (`git rev-parse HEAD`, `git status --short`, `git diff`), defines bounded delta-only stages (baseline HEAD, objective, authorised files, requirements, verification commands), and audits the Implementer's diff and test evidence.
- **Implementer** (bounded worker): edits ONLY authorised files, writes tests alongside changes, runs scope-proportional tests, never expands scope, never self-approves.
- **Two-Pass Acceptance Cap:** one independent review per stage; only concrete runtime, security, or data-integrity defects trigger a single `.1` remediation pass. Verdicts: `ACCEPTED`, `ACCEPTED WITH LIMITATIONS`, `REMEDIATION REQUIRED`, `INCOMPLETE`, `BLOCKED`.
- An agent never acts as Implementer and Reviewer on the same increment, and never auto-advances to the next stage.
- **Instruction precedence (fail-closed):** `.agents/protocols/03-security-policy.md` and `06-financial-boundaries.md` > this file and Protocols 01, 02, 04, 05 > role docs (`docs/agents/*.md`) > `docs/governance/project-state.md` > session prompts and `HANDOFF.md`.

**Working method** (adapted from Google's Gemini agent guidance):
- **Ask or act:** run low-risk read-only steps (search, read, tests) with the information you have. Ask the Owner only when the answer changes scope, risk, or a step that is hard to undo.
- **Failures:** test the most likely cause first, then the alternatives. Retry a transient error at most twice. For any other error change the approach; never repeat the same failed call.
- **Finish:** check every stated requirement before reporting, and support each claim with `path:line` or command output.

## 2. Git Policy
- **Allowed (read-only):** `git status --short`, `git rev-parse HEAD`, `git branch --show-current`, `git diff`, `git log`.
- **Only on explicit Human Owner request:** `git add`, `git commit`, `git merge` (into `main`), `git push` (never `--force`, never staging gitignored runtime or secret files). When working in a feature branch/worktree and the Owner asks to commit and push, fast-forward merging into `main` and pushing `origin/main` is implicit.
- **Never run autonomously:** `branch`, `checkout`, `switch`, `fetch`, `pull`, `reset`, `rebase`, `cherry-pick`, `amend`, `rm`, worktree creation. Leave the diff in the working tree and supply a commit message.
- **Other repository:** never edit files or run Git writes in the separate `gem_trading_agent_system` repo unless the Owner asks.
- **Branch lifecycle:** delete branches (and remove their worktrees, if any) once merged into `main` — include cleanup commands in merge closeout instructions or execute on explicit Human Owner request.

## 3. Protected Financial Assets (Protocol 06) — read-only to engineering agents
- `engine_instructions/*.md` (exception: the main agent may make an edit the Owner asked for in chat; use the file edit tools so the hook prompts for consent each time, never a shell command)
- `context/ssot.json`, `context/trade_lessons.json`, `context/decision_log.json`, `context/config.json`

`gem_trading_rules/rules.md` (the always-loaded core: registries, guardrail and threshold sections, Risk & Liquidity, Execution Protocols) and `gem_trading_rules/rules_reference.md` (full text of every other rule, read by the Council through `lookup_rule`) are **not** protected (Owner decision 2026-12-02). Agents may edit them only when the Human Owner asks in chat. When adding, renaming, moving or retiring a rule, keep its entry in the `Enh Xx Registry` / `Mandate Registry` in `rules.md` in sync, linking `rules_reference.md#id` for rules that live there. `tests/test_rules_registry.py` enforces this. `python/rules_integrity.py` (broken links, cut-off rules, undefined IDs, duplicate ACTIVE rules, heading format) runs on dashboard Apply and Publish and in `stage_gate.py`. Before committing any change to `gem_trading_rules/` or `engine_instructions/`, an agent MUST run `rules-steward-subagent` on the diff and report its verdict. The Owner reviews every rule change in the git diff.

Outside an Owner-requested `rules.md` edit, never modify trading mandates, risk thresholds, indicator formulas, or position sizing, and never run global version-string replacements across protected files. Runtime artifacts (`context/*.db`, `cache/*.db`, `*.lock`, `*.restore_lock`, `*.cutover_lock`) must never be tracked or mutated outside authorised tests.

Engineering agents (code, tests, docs, security, UI) and the Investment Council (`engine_instructions/`, run via `agy.exe`) are strictly separated: engineering cannot alter financial logic; the Council cannot run shell commands or change code.

## 4. Non-Negotiable Code Invariants
1. **Cleanup atomicity:** roll back incomplete transactions and release locks, connections, cursors, files, subprocesses, and tokens in `try...finally` on every exit path without masking the primary exception.
2. **Financial types:** `Decimal` for all financial values; reject `float` at financial boundaries; never coerce malformed values or substitute zero/defaults.
3. **Timestamps:** strict UTC ISO-8601 (`Z` or `+00:00`) or validated `America/New_York` session times; reject naive, ambiguous, or `-00:00` values.
4. **Capability checks:** call `authorize_financial_mutation()` before any financial state mutation; fail closed when uncertain.
5. **No production test seams:** no test-only flags, mock hooks, env switches, or bypass parameters in `python/` or `static/`.
6. **Chat-only reports:** stage plans, completion reports, and review verdicts go in chat. Never create `docs/engineering/STAGE_*.md` without explicit Owner authorisation.
7. **Test runner:** stdlib `unittest` only (never `pytest`); Node tests live in `tests/js/`.

## 5. Commands (Windows, PowerShell 5.1 — no `&&`; chain with `; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }`)
| Purpose | Command |
|---|---|
| Fast core gate | `.\.venv\Scripts\python.exe -m unittest tests.test_investment_regression tests.test_permissions tests.test_tool_dispatch` |
| Scoped stage gate (run once, after all edits) | `.\.venv\Scripts\python.exe scripts/stage_gate.py --scoped` |
| Milestone closeout | `.\.venv\Scripts\python.exe scripts/stage_gate.py --all` (adds `unittest discover tests`, `compileall`, `pip check`) |
| Security audit | `.\.venv\Scripts\python.exe scripts/audit_security.py` |
| Regenerate agent manifests, rules, skills | `.\.venv\Scripts\python.exe scripts/sync_agent_manifests.py` (`--check` to verify) |
| Dashboard JS tests | `npm run test:dashboard` ; `npm run test:sanitizer` |
| Run the app | All requests to boot/start the server must run in the `main` branch checkout (`C:\github\gemini_cli_subagent_system`, where `context/gem.db`, `cache/`, and `.venv` live) — never create or boot from a feature branch/worktree (if currently in one, `Set-Location C:\github\gemini_cli_subagent_system` first): `.\.venv\Scripts\python.exe web_server.py` → `http://127.0.0.1:8000` (loopback only) |

Scope-proportional routing (Protocol 05) is automated by `stage_gate.py`; heavy suites stay opt-in via `RUN_EXTENDED_TESTS=1`.

## 6. Directory Map
| Path | Contents |
|---|---|
| `python/` | FastAPI app (`web_server.py`, `fetch_stocks.py`), agent runtime (`agent_framework.py`), persistence (`persistence/`, `database/`) |
| `static/` | Vanilla HTML/CSS/JS dashboard (no frameworks) |
| `quant-terminal/` | Charting app (Node, port 3777; fork of an MIT project). `data/` holds the Owner's saved charts and keys: off limits |
| `tests/`, `tests/js/` | `unittest` suites and Node dashboard tests |
| `scripts/` | Stage gate, security audit, manifest sync, Stop hook, UI verifier |
| `engine_instructions/`, `context/` | Protocol 06 assets and runtime state |
| `gem_trading_rules/` | Council trading rules: `rules.md` core (always loaded) + `rules_reference.md` full text; editable on Owner request, keep the registries in sync |
| `prompts/` | Runtime Council prompt templates |
| `.agents/protocols/` | Protocols 01–06 (open only when touching that area) |
| `docs/agents/` | Canonical role docs, `roles.json` registry, rule and skill sources |
| `.agents/`, `.claude/` | GENERATED agent manifests, rules, and skills — never hand-edit |

## 7. Specialist Roles
Canonical rules live in `docs/agents/`; runtime metadata in `docs/agents/roles.json`.
- `architecture-subagent` — `docs/agents/architecture-agent.md` (read-only)
- `python-engineer-subagent` — `docs/agents/python-engineer.md`
- `security-subagent` — `docs/agents/security-agent.md` (read-only)
- `testing-subagent` — `docs/agents/testing-agent.md`
- `documentation-subagent` — `docs/agents/documentation-agent.md`
- `independent-reviewer-subagent` — `docs/agents/independent-reviewer.md` (read-only)
- `browser-subagent` — `docs/agents/browser-agent.md` (read-only)
- `design-subagent` — `docs/agents/design-agent.md` (ON-DEMAND ONLY)
- `rules-steward-subagent` — `docs/agents/rules-steward-agent.md` (ON-DEMAND, plus required before committing rule/engine-instruction changes; read-only)

**Delegation:** subagents never spawn further subagents. Read-only subagents may run in parallel; writing subagents (`python-engineer`, `testing`, `documentation`) run one at a time in the shared working tree. Subagents return structured summaries (verdict, `file:line` findings, commands with exit codes, ≤20 log lines), never raw logs or whole files.

## 8. Context Hygiene
- Do not re-read this file or generated rules; they are already loaded.
- Read `docs/governance/project-state.md` only for architecture/planning work, and `HANDOFF.md` when resuming a thread or switching models.
- **CodeGraph (optional, read-only):** if `.codegraph/` exists, answer "how does X work" or "what would changing X break" with one call before searching: the `codegraph_explore` tool if you have it, otherwise `codegraph explore "<symbols or question>"` in the terminal. Skip it for small edits to known files; if it is missing or fails, search as usual. Never add it to `~/.gemini/config/mcp_config.json`: the Council's `agy` runs read that file.
- Map large files (`python/fetch_stocks.py`, `python/web_server.py`, `static/app.js`, `static/styles.css`) with one search before reading targeted ranges; never re-read unchanged ranges.
- Directive files stay under 23,500 bytes and `project-state.md` under 150 lines (enforced by `tests/test_agentic_governance.py`).

## 9. Multi-Agent Lanes (`/swarm`) & Done Criteria
Use a single Orchestrator for 1–4 coupled files, `/boost` for one hard bug, and `/swarm` only when work splits into 2+ non-overlapping lanes after the coordinator freezes shared API contracts. `scripts/hook_pre_tool_guard.py` (PreToolUse) hard-blocks Protocol 06, secret, DB/lock, and generated-manifest writes plus destructive git; git writes and package installs prompt for approval.

| Lane | Model & workspace | Owns | Must not touch |
|---|---|---|---|
| `@coordinator` | Neon High / Carbon High (`inherit`) | Contract freeze, briefs, landing `share` copies | Code edits |
| `@backend` | Hydrogen High (`share`) | `python/**`, `prompts/**`, `tests/test_*.py` | `static/**`, `docs/**`, Protocol 06 |
| `@ui` | Hydrogen High (`share`) | `static/**`, `tests/js/**` (bump `?v=` in `index.html`) | `python/**`, Protocol 06 |
| `@docs` | Hydrogen Low (`share`) | `README.md`, `CHANGELOG.md`, `docs/USER_GUIDE.md`, `docs/governance/project-state.md` | `python/**`, `static/**`, Protocol 06 |
| `@verifier` | Carbon High or Sonnet (`inherit`, read-only) | Cross-model `path:line` + command-output audit | All file writes |

- **Gemini thinking level:** High is the default for Neon and Hydrogen. Use Low for mechanical edits, and XHigh (Neon and Hydrogen only) when High has fallen short. Do not ask Gemini to write out its reasoning; it already thinks internally.
- **Briefs:** every worker brief states `OWNS`, `MUST NOT TOUCH`, `DONE MEANS`, `REPORT`, `BLOCKED?`. Board posts are `[started]`, `[blocked]`, `[done]`, `[approved]` only; no private worker DMs; `@all` only for plan or `AGENTS.md` changes.
- **Verifier:** opens every cited `path:line`, reruns the lane command, rejects claims without output or with skipped tests / weakened assertions, posts verdicts publicly, escalates to the coordinator after 2 rejects on one lane.
- **Done means:** `scripts/stage_gate.py --scoped`, `scripts/audit_security.py`, and `scripts/sync_agent_manifests.py --check` exit `0`, evidence is `path:line` + ≤20 output lines, and the diff stays uncommitted for Human Owner sign-off.
