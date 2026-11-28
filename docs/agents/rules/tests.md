# Test Suite Invariants (`tests/**`)

- Stdlib `unittest` only; never introduce `pytest` or new test dependencies.
- Never delete, skip, or weaken a failing assertion to make a gate pass; fix the code or report the failure.
- `test_database_backup_concurrency`, `test_database_migration`, and `test_database_projections` run only under `RUN_EXTENDED_TESTS=1`.
- Keep `tests.test_background_intelligence.TestSubprocessLifecycleAndHardening.test_run_prompt_timeout_triggers_cleanup_and_preserves_exception` classified as *Intermittent Contention / Timing* without weakening or deleting it.
- Synthetic keys in `tests/test_api_routes.py` are intentional fixtures for the security auditor.
- Governance edits (`AGENTS.md`, `CLAUDE.md`, `.agents/`, `.claude/`, `docs/agents/`, `docs/governance/`, `scripts/`) route `tests.test_agentic_governance`.
