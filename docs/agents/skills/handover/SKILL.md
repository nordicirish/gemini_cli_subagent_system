# Milestone Handover (`/handover`)

Use only at a milestone boundary: a stage is accepted or blocked, context is getting long, or work moves to a fresh thread or another model. Never update `HANDOFF.md` on routine turns.

## 1. Update `HANDOFF.md` (repo root, gitignored)
- If it does not exist, copy `HANDOFF.template.md` from this skill's folder to the repo root as `HANDOFF.md`.
- Rewrite it in place; do not append history. Hard cap: 3,000 tokens (~12 KB). Drop anything a fresh agent can rediscover from the code or `git diff`.
- Facts only: active milestone, locked decisions, touched file paths, current failing test output (trimmed to the relevant traceback), and the next 2–3 concrete steps.
- Zero secrets, API keys, account balances, or personal holdings.
- Promote durable decisions to `docs/governance/project-state.md` (Architect/Owner only) and delete them from `HANDOFF.md`.

## 2. Post the chat handover
```markdown
GEM — Implementation Handover

Branch: [current] · Baseline HEAD: [sha] · Ending HEAD: [sha]
Working tree: Clean / Modified ([files])

1. Implementation — Objective: [one sentence] · Changes: [summary] · Files: [paths] · Deviations/blockers: None / [details]
2. Tests — [suite]: Passed / Failed / Skipped (one line each) · Compilation: [result] · Dependency check: [result]
3. Integrity — Protected assets: Unchanged / Not verified · Production DB operations: None / [details] · Git writes: None
4. Outstanding issues — None / [list]
5. Proposed commit message — [conventional-commit subject + body for the Owner]

Awaiting independent review.
```

## 3. Resuming from a handover
A fresh thread reads `HANDOFF.md` once, confirms `git rev-parse HEAD` and `git status --short` match it, and then continues with the listed next steps.
