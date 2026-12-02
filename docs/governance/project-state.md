# GEM Project State Brief (Shared Context)

Read this before acting. It records the current architecture, settled decisions, open items, and per-role notes so fresh sessions or subagents do not re-propose settled work or hit known traps.

**Rules for this file**
- Only the Architect / Reviewer or the Human Owner edits this file. Read-only subagents propose updates via a `notesProposed` list at the end of their report.
- Keep strictly under **150 lines** (verified by `tests/test_agentic_governance.py`). Delete lines that stop being true; the code wins over this file.
- Zero secrets, API keys, or personal financial balances (file is committed).

## Architecture & Runtime
- **Scope:** Local, single-user, human-supervised analytical trading co-pilot bound to loopback `127.0.0.1:8000` (`python/web_server.py` + `python/fetch_stocks.py` FastAPI app + vanilla HTML/CSS/JS in `static/`).
- **Protected Financial Assets (`Protocol 06`, strictly read-only to engineering agents):** `engine_instructions/*.md`, `context/ssot.json`, `context/trade_lessons.json`, `context/decision_log.json`, `context/config.json`. (Consolidated under Class A/B Owner sign-off in `1f7d48c`.) `gem_trading_rules/rules.md` was removed from Protocol 06 by Owner decision on 2026-12-02: agents edit it on Owner request and keep its registries in sync.
- **Entrypoints (`script-mode` safe):** `python/web_server.py`, `python/main.py`, and `python/fetch_stocks.py` all insert `_REPO_ROOT` at `sys.path.insert(1, _REPO_ROOT)` so `python <script>.py` resolves `python.database.*` without `PYTHONPATH` (`tests/test_entrypoints.py`).
- **Persistence:** SQLite + `PersistenceService` (`python/persistence/`, `python/database/`) using `Decimal` contracts (28 total integer+exponent digits via `validate_financial_decimal` and `localcontext()` formatting). Portfolio `shares > 0, wac == 0` returns HTTP 422 (`PersistenceValidationError`), not 503.
- **Market Data & Deterministic Quant Engines:** Live quotes/VWAP run on `MARKET_DATA_COORDINATOR`; historical OHLCV/technicals and options/GEX run on `HEAVY_MARKET_DATA_COORDINATOR`. In-process deterministic modules (`analytics_engine.py`, `peak_predictor.py`, `sec_edgar.py`, `macro_calendar.py`, `merton_optimizer.py`, `decision_backtester.py`, `alert_monitor.py`, `news_alert_monitor.py`) enrich `/api/data`, `/api/analytics/*`, and `/api/news_alerts` without blocking on LLM latency.
- **Dashboard Frontend:** Pure vanilla JS (`static/portfolio.js`, `static/app.js`, `static/modern_ui.js`) + pinned CDN `marked@15.0.12` and `dompurify/3.2.6` synced with `package.json` (`tests/test_chat_sanitizer.py`, `tests/test_dashboard_scripts.py`). `#data-table` has 14 columns including `rVol` and opens a live Stock Inspector strip inside the Chart modal. Top-level workspace navigation exposes 5 views (`Today`, `Portfolio`, `Opportunities`, `Alerts`, `Research` with `#hash` deep links and `1`–`5` shortcuts), a stationary top-2 alert strip, a read-only Positions table, and a non-modal 560px docked AI Council co-pilot panel.
- **Google Colab MCP Integration (Stages M1–M4 + Phase 1/Stage 3 NLP, `895e253`–`7b7042c`):** Dual-mode `mcp==2.3.0` client (`python/colab_mcp_client.py`: stdio `uvx googlecolab/colab-mcp` & hosted HTTP + offline JSON fallback), single-flight async job runner (`python/colab_jobs.py`), Schema v2.0 validation (`python/colab_calibration.py`), and 5 workers (`vol_surface_greeks.py`, `quant_scout_screener.py`, `sec_nlp_worker.py` with advisory `Qwen2.5-7B-Instruct` filing review, `walk_forward_backtester.py`, and `news_digest_worker.py` with 500+ ticker FinBERT + 4-bit LLM catalyst digest). Zero-secret outbound bundles only; Council consumes signals read-only via `read_colab_quant_signals()` (`news_digest` projected to `<= 25` focus tickers).
- **Agent Runtime, Trade Memory & Council:** Calls local `agy.exe` (`python/agent_framework.py`) with `MAX_AGY_STDIN_BYTES = 175_000` bounded prompts (agy silently truncates stdin above ~190 KB) and a reserved slot for the core `rules.md` (full rule text in `rules_reference.md` via `lookup_rule`), default Hydrogen tier routing (`PRO`/`THINKING`/Orchestrator -> `gemini-4-hydrogen-high`, `FAST`/`FLASH`/`GEMMA` -> `gemini-4-hydrogen-low`, normalizing legacy Flash IDs), parallel read tool dispatch (`python/agent_factory.py`, `python/tool_dispatcher.py`), SSoT halt-veto guards (`_is_halted_execution_payload`), and 100% local semantic trade memory (`python/lesson_memory.py` via `search_trade_memory`: `fastembed==0.9.1` cached in `cache/fastembed_models` + deterministic TF-IDF fallback, balance-redacted, `< 3,000` chars).

## Decided — Don't Re-Propose
- **Local Security Model:** Loopback `127.0.0.1` + explicit `TRUSTED_LOCAL_ORIGINS` CORS + `allow_credentials=False` + `authorize_financial_mutation()`. Do NOT add session cookies, CSRF middleware, or full auth dependencies for single-user local operation.
- **Test Runner & Tiers:** Python stdlib `unittest` (never introduce `pytest`). Heavy stress suites stay opt-in under `RUN_EXTENDED_TESTS=1`. Keep `test_run_prompt_timeout_triggers_cleanup_and_preserves_exception` classified as *Intermittent Contention / Timing* without weakening it.
- **Role Manifests:** `docs/agents/roles.json` is the single source of truth; `.agents/agents/<role>/agent.md`, `.claude/agents/<role>.md`, scoped rules (`.agents/rules/`, `.claude/rules/`), and skills (`.agents/skills/`, `.claude/skills/`) are generated by `python scripts/sync_agent_manifests.py` — never hand-edit generated files.
- **Report Delivery & Changelog:** Deliver stage handovers and Reviewer verdicts in chat only (`handover` skill; session state in gitignored `HANDOFF.md`); never write `docs/engineering/STAGE_*.md` reports without explicit Owner authorization. Record release history in standalone `CHANGELOG.md` (not inside `README.md`).

## Open Items
- **Design / UI Enhancements:** Handled strictly on-demand via `design-subagent` (`docs/agents/design-agent.md`) with mockup + explicit Owner approval gate.
- **Planned — Automated Daily Trade-Lesson & Decision-Log Review:** Add a once-per-trading-day post-close (16:30 ET Mon–Fri, with startup catch-up and `last_review_ny_date` idempotency) trigger over `_build_review_evidence()` + Review Engine (`POST /api/review/daily`), persist the latest digest and pending `IMPROVEMENT_STORE` cards atomically to `cache/daily_review_latest.json` (plus optional `cache/daily_reviews/YYYY-MM-DD.md`), and surface a dashboard "Daily Review Ready" banner for explicit Human Owner approval (`Save Lesson`, `Apply to rules.md`, `Arm Trigger`, `Discard`) with zero autonomous Protocol 06 writes.

## Role Notes
### independent-reviewer-subagent
- Enforce consolidated single-stage audits (outputting the Delta-Only implementation prompt in the same response per `AI_DEVELOPMENT_MANAGEMENT.md`) and Two-Pass Acceptance Cap.
- Run `.\.venv\Scripts\python.exe scripts/stage_gate.py --scoped` and `.\.venv\Scripts\python.exe scripts/sync_agent_manifests.py --check` before issuing an acceptance verdict.
### security-subagent
- Run `.\.venv\Scripts\python.exe scripts/audit_security.py [--dev]`; ignore intentional test fixtures (`tests/test_api_routes.py` synthetic keys) and `Chrome/120.0.0.0` HTTP User-Agent strings.
### browser-subagent
- Always declare `Live Browser Mode`, `Screenshot Mode` (`node scripts/verify_dashboard_ui.js --url http://127.0.0.1:8000`), or `Static Fallback Mode` (`npm run test:dashboard` + `npm run test:sanitizer`).
### design-subagent
- Benchmark TradingView, Yahoo Finance, Finviz, Koyfin, and Linear; convert concepts into zero-dependency vanilla JS + CSS tokens without touching Protocol 06 trading logic.
### rules-steward-subagent
- ON-DEMAND, strictly read-only: audit `gem_trading_rules/rules.md` and `engine_instructions/*.md` against `MAX_AGY_STDIN_BYTES` (175 KB) and the core-rules slot, `DATA_PACKET` schema parity, and top-loaded Alerts/Recommendations structure; return Class A / Class B proposals for explicit Owner approval.
