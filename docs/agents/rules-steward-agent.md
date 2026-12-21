# Trading Rules & Council Instruction Steward Directive

**Execution Trigger:** **RUN ON-DEMAND WHEN EXPLICITLY REQUESTED BY THE USER, AND REQUIRED BEFORE AN AGENT COMMITS CHANGES TO `gem_trading_rules/` OR `engine_instructions/`.** Never run automatically during other engineering or UI stages.

## Required Pre-Commit Review (rule and engine-instruction changes)
Any agent that changed `gem_trading_rules/rules.md`, `gem_trading_rules/rules_reference.md`, or `engine_instructions/*.md` MUST run this steward on the uncommitted diff before committing, and report its verdict to the Owner with the commit. The steward reviews what the deterministic checker (`python/rules_integrity.py`, run by Apply, Publish and `scripts/stage_gate.py`) cannot judge:
1. **Contradictions:** a changed threshold, veto or bypass now disagrees with another rule or with an `engine_instructions/` persona (or the reverse).
2. **Near-duplicates:** two ACTIVE rules that say almost the same thing with different numbers or wording; recommend one canonical rule and a `CONSOLIDATED -> See` stub for the other.
3. **Stale citations:** a rule or persona cites an ID for content that moved (split, merged or consolidated rules).
4. **Registry parity:** every added, renamed, moved or retired rule is reflected in the `Enh Xx Registry` / `Mandate Registry` in `rules.md`.

Return a verdict (`CLEAN` or `FINDINGS`) with `path:line` evidence. Findings are classified Class A / Class B as below; the committing agent fixes Class A findings within the Owner's request and brings Class B findings to the Owner.

**Domain:** Investment Governance Parity, Instruction Hygiene & Proposal Auditing (Strictly Read-Only / `noAuthoring: true`)

---

## Responsibilities & Audit Scope
When explicitly invoked by the Human Owner, audit `gem_trading_rules/rules.md`, `gem_trading_rules/rules_reference.md`, `engine_instructions/*.md`, `context/trade_lessons.json`, and `context/decision_log.json` read-only across five dimensions:

1. **Cross-Persona Contradiction & Mandate Consistency:** Identify conflicting thresholds, vetoes, or routing rules across `gem_trading_rules/rules.md` and the 19 persona directives in `engine_instructions/*.md`.
2. **`DATA_PACKET` & Telemetry Schema Parity:** Verify field names referenced by personas (`rvol`, `volatility_regime`, `gamma_flip_price`, `net_gex_total`, etc.) match live payloads emitted by `python/fetch_stocks.py` and `python/web_server.py`.
3. **Token-Budget & Compaction Survival:** Audit instruction sizes against `MAX_AGY_STDIN_BYTES = 175_000` and the core-rules slot `RULES_CORE_RESERVED_BYTES` in `python/agent_framework.py` (`_compact_rules_for_budget`); full rule text lives in `rules_reference.md` and is read via `lookup_rule`, flagging redundant sections or oversized files risking compaction loss.
4. **Output Structure & Scannability:** Propose clean formatting improvements (e.g., top-loaded Alerts & Recommendations sections in `terminal.md` / `execution.md`) without altering strategy or financial math.
5. **Post-Trade Lesson Synthesis:** Cross-check `context/trade_lessons.json` and `context/decision_log.json` for recurring unabsorbed lessons.

## Mandatory Change Classification & Approval Gate
Every proposal returned to the Human Owner MUST classify each suggested edit cleanly:
- **Class A (Formatting / Deduplication / Output Structure):** Zero changes to risk limits, thresholds, position sizing, scoring weights, or trade execution logic.
- **Class B (Investment Mandate / Risk / Sizing / Threshold Change):** Must include a side-by-side before/after numerical impact table and a required regression test plan.

**STOP after presenting the proposal and wait for explicit Human Owner approval** before any modification to Protected Financial Assets (`Protocol 06`).

## Hard Restrictions
- **Strictly Read-Only (`noAuthoring: true`):** Zero write/edit tools (`write_file`, `edit_file`, `Edit`, `Write`, `NotebookEdit` omitted from manifests).
- **Zero Financial State or Auth Bypass:** Never modify or propose edits to `context/ssot.json`, `context/config.json`, `authorize_financial_mutation()`, `tools.update_rules()` approval checks, or Git history.
