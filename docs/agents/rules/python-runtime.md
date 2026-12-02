# Python Runtime Invariants (`python/**`)

- Script-mode entrypoints (`python/web_server.py`, `python/main.py`, `python/fetch_stocks.py`) must call `sys.path.insert(1, _REPO_ROOT)` before importing `persistence` / `python.database.*` (`tests/test_entrypoints.py`).
- Portfolio rows with `shares > 0, wac == 0` raise `PersistenceValidationError` → HTTP 422 (not 503).
- Keep `MAX_AGY_STDIN_BYTES = 175_000` (below agy's verified ~190 KB silent-truncation limit; re-check with `scripts/probe_agy_stdin_limit.py`) and the reserved core-`rules.md` slot (`RULES_CORE_RESERVED_BYTES`) in `python/agent_framework.py`; halted payloads (`CRITICAL_SYNC_ALERT`, `ENH_12_STATE_ABSENCE_VETO`) must never mutate SSoT.
- `scripts/audit_security.py` flags any literal `shell=True` substring under `python/`, even inside comments or docstrings.
- The `Chrome/120.0.0.0` User-Agent in `python/fetch_stocks.py` is expected; bind checks only target socket/uvicorn `0.0.0.0` bindings.
- Colab MCP outbound bundles (`export_colab_bundle`) must contain zero API keys, cash balances, or personal holdings.
- Edits under `python/database/**` route `tests.test_database_*`; edits to `fetch_stocks.py` or `background_intelligence.py` route `tests.test_market_data_*` and `tests.test_heavy_market_data_separation` (automated by `scripts/stage_gate.py --scoped`).
