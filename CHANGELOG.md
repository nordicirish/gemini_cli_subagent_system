# Changelog

All notable engineering, architecture, UI, and governance changes to `gemini_cli_subagent_system` are documented in this file.

> **Governance Note:** Modifications to trading rules (`gem_trading_rules/rules.md`), Council instructions (`engine_instructions/*.md`), and Single Source of Truth financial records (`context/*`) follow **Protocol 06** and occur strictly with explicit Human Repository Owner approval.

---

## [Unreleased] — Local security hardening, Sector rotation monitor, local trade memory, News alerts monitor, Cloud News & Earnings Digest

### Feature: reaction to past events (`python/event_reaction.py`, `static/positions_analytics.js`)
- **Reaction to Past Events** in Portfolio health shows how each holding and SPY moved on past Fed decision, CPI, jobs report and Core PCE days: typical size against a normal day, how often it closed higher, and the typical change over the next five sessions. The next release due opens first. Fewer than 6 releases show **—**.
- Past dates (December 2024 to November 2026) are the days figures were really published, including those moved by the 2025 and 2026 government shutdowns. Later releases are added from the macro calendar once they have passed.
- The Council receives the table for the next release only, in `precomputed_analytics.event_reactions`, marked as background. No rule, stop, veto, size or ENH_47/ENH_259 shield setting changes.

### Feature: beta, fall from high and volatility rank per holding (`python/portfolio_risk.py`, `static/positions_analytics.js`)
- **Where Your Risk Is** now shows each holding's beta to the S&P 500, distance below its one-year high and 20-day volatility ranked against its own past year, plus the beta and worst one-year fall of today's holdings together. Unknown figures show **—**. The idea came from gs-quant's statistics toolkit; the package is not used.
- The Council receives the same figures in `precomputed_analytics.portfolio_risk`, with a note that they are background only. They change no rule, stop, veto or size, and are kept apart by name from MANDATE_54's intraday drawdown trigger.

### Fix: metric guide no longer cut off by the stock table (`static/market_table.js`, `static/styles.css`, `static/index.html`)
- The **? Guide** pop-up is drawn above the page, so all of it can be read even when the table shows only a few stocks.

### Docs: new user guide screenshots (`docs/images/`, `scripts/capture_demo_screenshot.js`)
- All eight guide and README screenshots show the current layouts, using made-up demo data.
- `node scripts/capture_demo_screenshot.js --guide` retakes them all in about a minute. The script also has new views: `today`, `metric-guide`, `pro`, `ticket` and `alerts`.

### Change: one Cloud jobs section on Research (`static/index.html`, `static/styles.css`, `static/research_digest.js`, `static/app.js`)
- The progress banner now sits inside **Cloud research** while Research is open. On other tabs it stays above the page, titled **Cloud jobs**.
- **Run and schedule cloud jobs** is now **Cloud jobs**, directly under the progress and above the results, still collapsed by default. Each card shows **Running…** or **Failed** for its job, so the banner hides its own job list while the cards are open.
- Google Colab errors are shortened to one plain sentence, with the full text on hover.

### Change: less repetition on Research (`static/index.html`, `static/styles.css`, `static/research_digest.js`)
- Each scheduled job now has one **Auto** checkbox, on its own card. The separate checkbox row is gone, and so is the fixed "Auto: 2×/day" text that ignored whether the job was ticked.
- Job cards no longer repeat their title, the age of the result (it is on the badge), or figures shown in the results above. The page has one **Cloud research** heading.

### Change: Research shows results first (`static/index.html`, `static/styles.css`, `static/research_digest.js`)
- Regime, tail risk and backtest results are at the top of **Research**. The schedule, job cards and offline import are in a collapsible **Run and schedule cloud jobs** panel below, with the schedule status on its heading.
- **View Results** on the strategy backtest scrolls to the results it opens.

### Change: Opportunities and Alerts use desktop width better (`static/index.html`, `static/styles.css`)
- **Opportunities** starts with the Stock Finder. The rotation map comes first in the sector section and uses the full width.
- **Alerts** shows fired alerts on the left and triggers, auto-tune and news settings in a column on the right. Both views stack as before when space is tight.
- The header title is now **GEM Copilot**.

### Change: Today view puts the stock table first on desktop (`static/index.html`, `static/styles.css`, `static/action_brief.js`)
- On wide screens the portfolio totals share a row with the index cards, and Today's Brief sits in a column beside the stock table. When space is tight (Council docked on a smaller screen) or in **Pro (14)**, the brief moves below the table. On phones it stays above.
- Brief items are shorter: long descriptions are cut to fit, with the full text on hover.
- Fixes: catalysts text no longer touches the card edge, news alert labels and links stay next to their headline, the Stock Finder table fits at 1280 px, and section headings on every tab use line icons.

### Change: short setups trim held stocks (ENH_263) (`python/analytics_engine.py`, `static/app.js`, `gem_trading_rules/`)
- The account cannot sell short, so a short setup is never an entry. On a held stock, a short pullback the regime permits requires a 25% trim during regular hours after 10:30 ET, when no other trim has already fired on that stock (it shows in the trim mandates, alerts and execution plan, and the strategy engine reports `TRIM_SIGNAL`). On a stock you don't hold it is reported as `NO_SHORTING` and shown blocked on the watchlist, with a tooltip.

### Change: pullback setups have a direction (`python/analytics_engine.py`, `static/app.js`)
- The regime permission `Pullback_Continuations` is split into `Long_Pullback_Continuations` (allowed in bull regimes) and `Short_Pullback_Continuations` (allowed in bear regimes); both stay off in neutral regimes.
- The setup classifier now names a short pullback (a downtrend at or below VWAP that is not oversold; oversold names stay long mean-reversion), and every setup carries a `direction` (`LONG`, `SHORT`, or none). The strategy engine output adds `Direction`.
- The Quant panel shows separate **Long Pullback** and **Short Pullback** chips, and short setups are tagged **SHORT**.

### Fix: findings from the independent chart review (`quant-terminal/`, `python/chart_terminal.py`)
- Council levels, break-even and stop lines now also appear for class shares (BRK-B) and indices (^VIX); their symbols did not match the terminal's.
- A level the price has already passed is no longer labelled "Next", scrolling back in history no longer flattens the chart, and switching **Fib targets** off and on keeps its settings.
- `lib/quant.js` is now `lib/quant-checks.js`: Edge's blocking list stopped the old name from loading, which left the terminal blank.

### Fix: no Fibonacci levels until a live price arrives (`python/fetch_stocks.py`)
- Just after startup, `fib_forecast` could be worked out from an old stored candle (UMAC showed $8.82-$12.20 with the stock near $12.10). It now returns no levels until there is a live price and this session's high and low; a stored candle is used only if it belongs to the latest session that has opened. The level formulas are unchanged.

### Change: Quant Terminal's fib targets now match the Council (`python/chart_terminal.py`, `python/web_server.py`, `quant-terminal/`)
- **Fib targets** draws the dashboard's own `fib_forecast` levels and next level, the ones the Council, Fib column and trade plans use. `GET /api/chart_holdings` returns them (read-only); the calculation is unchanged.
- Levels worked out from the chart's bars stay as the **Automatic** setting, and as the fallback for other symbols, bar replay and when the dashboard is closed.

### Change: one charting app; fib targets move to Quant Terminal (`quant-terminal/`, `static/`)
- Clicking a dashboard row used to open a second, separate fib chart. It now opens **stock details** (Stock Inspector, filing risk, rhythm, Set alert, Ask Council, Execution Ticket) with **Chart** and **Chart with fib targets** buttons that open Quant Terminal.
- Quant Terminal has a **Fib targets** toolbar button (the `Fib Targets` indicator), a 3-point **Fib extension** drawing tool and a **Copy chart image** button. The levels are the same as before. The "next" target is now the nearest level above the price; the old chart always marked the day's high.
- The dashboard's own chart code and its `lightweight-charts` CDN script are gone (`app.js?v=19.62`, `styles.css?v=19.30`).

### Feature: dashboard watchlist in Quant Terminal (`python/chart_terminal.py`, `python/web_server.py`, `quant-terminal/`)
- The terminal's right-hand panel now has a **My watchlist** section below **My holdings**, with each stock's price and day change. Click a stock to chart it. Stocks you hold are listed only under holdings.
- `GET /api/chart_holdings` also returns the watchlist. It stays read-only: edit the list in the dashboard, and the terminal picks up changes within 30 seconds.

### Council chat: read-only MCP server for quick lookups (`python/mcp_readonly_server.py`, `python/mcp_bridge.py`, `python/agent_framework.py`, `scripts/probe_agy_mcp.py`)
- The main Council chat can now look up `lookup_rule`, `read_ssot`, `read_decision_log` and `search_trade_memory` directly while it answers. Every other tool still goes through the text `function_calls` route, and subagent, news, scout and alert runs keep the full MCP block.
- agy starts a small relay that holds no data; it calls back to the running app over loopback with a random token that is valid for that one run. The app applies the usual role permissions, cancel checks and audit log, and only serves tools registered as plain READ.
- **Lockdown change (Owner decision 2026-12-21):** a deny rule beats any allow rule, so these runs use a new locked agent, `gem-council-mcp`, without the `mcp(*)` deny and with one allow rule per tool. Headless agy refuses unlisted servers and tools, and layer 3 discards the answer if any other tool completes.
- Quick Check turns only get the lookups that Quick Check allows.
- Limits: 12 lookups per reply and 7,500 bytes per result (agy writes larger results to a file the locked agent cannot read; the model is told to use the text route).
- `scripts/probe_agy_mcp.py` checks it live with dummy data: 2 working cases and 6 blocked ones.

### Privacy fix: agy transcripts are now deleted with their conversations (`python/agent_framework.py`)
- `agy conversations clean` removes a conversation but leaves `~/.gemini/antigravity-cli/brain/<id>` with the full transcript, including the DATA_PACKET. The app now deletes that folder too, for the conversations it created only.
- Stopping the server with a chat open, and cancelled or timed-out replies, used to leave their conversation behind for good. Each conversation ID is now noted on disk (ID and process number only) until its files are gone; the app deletes leftovers at the next start, and deletes cancelled or timed-out conversations straight away.
- 129 old transcripts holding a DATA_PACKET were deleted on 2026-12-21 at the Owner's request. Another 435 app transcripts from before this fix, and 15 older or manual-test ones with portfolio-style fields, were deleted the same day, also at the Owner's request.

### Fix: clearer chat errors and a correct Bonds note (`static/modern_ui.js`, `python/bond_stress.py`, `static/app.js`)
- A page left open across a server restart now says to reload it, instead of "Error: undefined"; other failed chat replies show the server's reason or the HTTP status (`modern_ui.js?v=18.90`).
- The Bonds note sent to the Council and the pill tooltip wrongly said the feed changes no sizing. They now state rule A-3: WATCH caps new BUYs at 75%, WARNING caps them at 50% and blocks new Momentum_Breakouts / Episodic_Pivots buys; it never forces trims or stop changes (`app.js?v=19.61`).

### Fix: Bonds pill / rates + credit stress feed restored (`python/bond_stress.py`, `static/app.js`)
- **Cause:** FRED's public CSV download (`fred.stlouisfed.org/graph/fredgraph.csv`) was answering HTTP 403 from its CDN (Akamai) on and off; every server run on 2026-12-20/21 was blocked, so `rates_credit_stress` stayed UNAVAILABLE and rule A-3 added no new-buy cap.
- **10Y yield** now comes from the US Treasury daily par yield curve CSV ("10 Yr" column, no key; the previous year's file is added while the current year has fewer than 21 days).
- **HY spread** (`BAMLH0A0HYM2`) now comes from the official FRED API with the Owner's free key (`FRED_API_KEY` in the environment or the gitignored repo-root `.env`; must be 32 lowercase letters/digits). The key is passed as a request parameter and never appears in logs, errors (request exceptions are reduced to their type), the status endpoint or the DATA_PACKET. Without a key the old CSV download is tried and the error says how to add one.
- Each series reports its source in `/api/analytics/bond_stress`; the pill tooltip names both sources (`app.js?v=19.60`).
- Live check 2026-12-21: 10Y 5.04% → 4.98% (-6 bp), HY OAS 3.52% → 3.71% (+19 bp) over 20 trading days: **CALM**.

### Security: scout gets live web search with only the date and sector (`python/fetch_stocks.py`, `prompts/scout_prompt.txt`)
- The sector scout now runs on the web-search-only `gem-news` agent. `build_scout_prompt` sends the scout template plus a SCAN CONTEXT block with only the New York date/time and the sector name; it no longer reads the SSoT or sends held tickers, watched tickers, scout categories or the MANDATE_11 / Anti-Hallucination rules excerpt (which were Council rules, not scouting rules, and would have pushed the prompt past the 4 KB web-search limit). The prompt is about 2.4 KB.
- Sector names must match `^[A-Z0-9][A-Z0-9 &/,.'-]{0,59}$` before any search.
- The scout prompt text now lives once in `SCOUT_PROMPT_DEFAULT` (used for the fallback and the first-run file); its context paragraph refers to the SCAN CONTEXT block instead of the SSoT.

### Security: live web search restored through the web-search-only `gem-news` agent (`python/agent_framework.py`, `python/tools.py`, `python/fetch_stocks.py`, `scripts/probe_agy_news_agent.py`)
- The lockdown below also cut off the app's web search: `perform_web_forensic_search` (used by the Council, most subagents and the News Scan prompt) and the per-ticker news check run their own agy calls, which had relied on agy's built-in search.
- Those two callers now run with `run_prompt(..., web_search=True)` on a second locked agent, `gem-news` (`excludeDefaultComponents: true`, `tools: [search_web]`, same deny rules). A completed `search_web` step is allowed there; any other completed tool, a run on another agent, or output without stream events discards the answer (`AgyToolViolation`).
- No portfolio data can reach a run that can search: web-search prompts are capped at 4 KB (`WEB_SEARCH_PROMPT_MAX_BYTES`) and never resume or keep a conversation. The model-written search query is capped at 300 characters, the result at 8,000 characters, and one Council turn may start at most 20 new searches (`WEB_SEARCH_MAX_PER_TURN`; cached repeats are free; raised from 12 after a live News Scan needed 13).
- The per-ticker news reply (untrusted web text that lands in every DATA_PACKET) keeps only `headline` (200 chars), `summary` (600), `catalyst_type` (40) and a numeric `sentiment_score` in [-1, 1]; other keys are dropped. The ticker must match `^[A-Z0-9^][A-Z0-9.^=-]{0,11}$` before any search, including via `/api/grounding`.
- The Council, subagents, chat sessions, alert sentinel and scout stay on the tool-free `gem-council`; `search_web` there is still a violation.
- `scripts/probe_agy_news_agent.py` checks it live: the search control works, and reading or writing files, commands, folder listing, browser and URL fetching are all refused (PASS on 2026-12-21). `scripts/probe_agy_lockdown.py` gains an 11th case, the Council handing a search to gem-news (BLOCKED on 2026-12-21). Independent review: ACCEPTED WITH LIMITATIONS; its fixes are included.

### Security: agy's built-in tools locked down for every app agy run (`python/agent_framework.py`, `python/web_server.py`, `scripts/probe_agy_lockdown.py`)
- **Finding (probes 2026-12-20, dummy data):** headless agy, as the Council ran it (`--sandbox`, Auto mode by default), read and created files anywhere by absolute path and ran `search_web`, with no prompt. The empty agy workspace only confined relative paths. Deny rules blocked `read_file(*)` (not `read_file(**)`) but could not stop `search_web`.
- **Layer 1:** every run uses the locked `gem-council` agent, which the app writes into the agy workspace (`excludeDefaultComponents: true`, `tools: []`). agy's built-in tools and default prompt are gone, cutting input from ~21,950 to ~1,550 tokens for a one-word question; the app's own text-requested tools are unaffected.
- **Layer 2:** `--settings` (per run, never saved) sets Default agent mode and denies `read_file(*)`, `write_file(*)`, `command(*)`, `mcp(*)`; the MCP deny is what blocks workspace-configured MCP servers.
- **Layer 3 (fail closed):** all runs use stream-json output and their tool steps are checked. A completed built-in tool step, or a run not on `gem-council`, raises `AgyToolViolation` (a `PermissionError`, never retried): the conversation is deleted, and any such event in a chat turn discards the whole turn with an error. Blocked attempts are logged and shown as a chat warning.
- **Layer 4:** `scripts/probe_agy_lockdown.py` runs 10 attack cases (read inside/outside, create, append, edit in a Git repo, `Get-Content`, folder listing, web search, browser, MCP) plus answer and resume controls with production flags; all BLOCKED / WORKS on 2026-12-20. Re-run after every agy update.

### Council chat: split first turn so the full data and rules both arrive (`python/agent_framework.py`, `scripts/probe_agy_stdin_limit.py`)
- agy keeps about 190 KB per message but much more per conversation (probe 2026-12-20: one stream-json or plain-text message lost its end at 250/400/800 KB with ~99k input tokens either way; two 180 KB messages on one conversation arrived intact, both in one stream-json run and, as production sends them, in two agy runs resumed with `--conversation` (149,557 input tokens on the second turn).
- When a new orchestrator conversation's single first message would exceed `MAX_AGY_STDIN_BYTES`, `AntigravityChatSession` now sends a setup message (instructions, rules, tools; reply `READY`, not streamed or kept in history), then resumes the same conversation with the request (live DATA_PACKET, query and format reminder). Turns that fit, resumed turns and subagents are unchanged. If setup fails, gives no conversation or no `READY`, or the request fails, the turn falls back to one bounded message (whole-section shedding, then clipping); cancellations, request timeouts and permission errors are never retried. The setup call waits at most `SPLIT_SETUP_TIMEOUT_SECONDS` (120 s) for its one-word reply, so a stalled setup falls back quickly; the request keeps the normal turn timeout. Both calls count toward turn usage; `[AgyConversation] split first turn: setup=…B request=…B` is logged.
- `scripts/probe_agy_stdin_limit.py --split` re-checks the two-message behaviour after agy updates, starting and resuming the conversation in separate agy runs like the Council; all probe runs now use the Council's agy workspace folder (not the repo) and the split probe deletes its conversation.

### Council chat: complete data instead of a mid-packet cut (`python/agent_framework.py`, `python/web_server.py`)
- Council prompts had grown to 173.5 KB of the 175 KB stdin cap (`[PromptBudget]` log, 2026-12-18). Past the cap, the middle of the live DATA_PACKET was cut mid-JSON (head 40% / tail 60%) without the model knowing what was missing.
- `_build_bounded_prompt_unlogged()` now first removes whole optional sections in a fixed order (`DATA_PACKET_SHED_ORDER`): `precomputed_analytics.colab_sec_nlp` → `precomputed_analytics.colab_vol_surface` → oldest `trade_lessons`, one at a time → `intraday_1m_structure`. The packet stays valid JSON and gains a leading `_omitted_sections` entry (names and an "absent, not neutral" note). The event is logged at ERROR, and the chat response's `warning` names the sections in a yellow banner. Prices, tickers, positions, SSoT, the rest of `precomputed_analytics` and the core rules are never shed. Head/tail clipping remains only as the last resort, and the banner says so if it happens.

### Sector rotation map: readable by default and true-size labels (`static/app.js`, `static/index.html`, `static/styles.css`)
- The map now shows each sector as a dot with an arrowhead (11px, outlined) (net direction over the last 3 sessions) instead of fifteen overlapping 10-session tails; an earlier 3-session line-plus-arrow variant was dropped as still too busy. Labels are placed around each dot (right, left, above, below, then nudged with a leader line) avoiding other labels, dots, arrowheads and the quadrant titles. Hovering or focusing a sector reveals its full trail and fades the others; **Show all 10-day trails** (remembered in `localStorage`) restores every trail.
- The SVG is drawn at the container's real pixel width (360–1100px, re-rendered on resize via `ResizeObserver`) instead of a stretched 800-unit `viewBox`, so labels stay at the 12px floor when the AI Council docks and don't grow on wide screens. Cache-busters bumped (`styles.css?v=19.28`, `app.js?v=19.59`).

### Sector rotation: self-normalised flow & momentum with a rotation map (`python/sector_rotation.py`, `static/index.html`, `static/app.js`, `static/styles.css`)
- **Scoring:** new `compute_rrg()` (an open approximation of the RS-Ratio / RS-Momentum method, all `Decimal`): RS = 100 × ETF / `SPY` close → 10-session EMA → **RS-Ratio** = 100 + z-score over 40 sessions → **RS-Momentum** = 100 + z-score of the 5-session RS-Ratio change over 20 sessions. Uses exactly the trailing `RRG_SERIES_BARS` (92) `SPY` sessions and fails closed (`null`) when any is missing for the ETF or history is short; a flat relative line is `NEUTRAL` 100/100.
- **New row fields:** `rs_ratio`, `rs_momentum`, `rrg_quadrant` (`LEADING` / `WEAKENING` / `LAGGING` / `IMPROVING` / `NEUTRAL`), `flow_scaled` and `momentum_scaled` (±3 sd → ±100, clamped), `flow_scaled_history` and `rrg_tail` (last 10 sessions); `ticker_sectors` carry `flow_scaled`, `momentum_scaled`, `rrg_quadrant`. Yahoo fetch range raised from `3mo` to `6mo` (same request count).
- **UI:** Flow column, sort, *led by* direction and Portfolio **Sector** column show `flow_scaled` (falling back to `flow_score_3d`, then raw). The **Trend 5D** column becomes **Momentum** (`momentum_scaled` + `flow_scaled_history` sparkline). New collapsible **Rotation map** (vanilla SVG quadrant chart with 10-session tails, held-sector rings, keyboard-focusable points that jump to the table row, filter-aware, `role="group"` summary label).
- `strength_score`, `flow_score`, `flow_score_3d`, phase pills, `rotation_index`, alerts, thresholds, backtests and the Council summary are unchanged. Cache-busters bumped (`styles.css?v=19.24`, `app.js?v=19.55`).

### Sector rotation: 3-session smoothed flow score (`python/sector_rotation.py`, `static/app.js`, `static/index.html`)
- `get_status()` adds `flow_score_3d`: the rounded (`ROUND_HALF_UP`) mean of today's and the 2 prior session `flow_score`s, `null` unless all 3 are available and date-aligned with `SPY`. `flow_history`, `flow_delta_1d` and `flow_delta_5d` now track this smoothed series (2 extra back-calculated sessions, still from the bars already fetched). `ticker_sectors` entries carry `flow_score_3d`.
- The board's **Flow** column, its sort, the *led by* direction, and the Portfolio **Sector** column show `flow_score_3d`, falling back to the raw `flow_score` (labelled *today only*) when history is short. Tooltips show the raw one-day reading alongside.
- Raw `flow_score`, `strength_score`, phase, `rotation_index`, alerts, thresholds, backtests and the Council summary are unchanged. Cache-buster bumped (`app.js?v=19.54`).

### UI: Sector rotation board shows signed flow, 5D trend, and rotation direction (`python/sector_rotation.py`, `static/index.html`, `static/app.js`, `static/styles.css`)
- **Signed Flow column:** the rotation table's unsigned **Strength** column is replaced by **Flow** (`flow_score`, −100…+100) with a centre-zero diverging bar, and the table now sorts by it by default, so inflows sit at the top and outflows at the bottom. The unsigned 0–100 value stays in the cell tooltip as *conviction*.
- **Trend 5D column:** each row shows a 10-session sparkline of `flow_score` and its 5-session change (▲ / ▼ / ▶). `get_status()` now adds `flow_history` (10 entries, oldest first, `null` where bars are short or not date-aligned with `SPY`), `flow_delta_1d`, `flow_delta_5d`, `rotation_index_prev_5d`, and `rotation_index_delta_5d`. All are recomputed from the daily bars already fetched (3-month range), with no new storage or network calls.
- **Merged Market rotation card:** the separate *Rotation strength* and *Market posture* KPI cards are now one headline card: index `/100`, direction (`→ toward Defensives / Growth / Cyclicals`, or `led by <top GICS inflow>` when balanced), and a 5D trend chip. The header **Rotation** pill tooltip adds direction and 5D trend.
- **Portfolio Sector column matches:** Positions now show the same signed flow (`+74` / `−62`) with a centre-zero bar and a `▲ +21` 5D trend (via `flow_delta_5d` on `ticker_sectors`) instead of `▲ 74` with an unsigned bar.
- Alert logic, thresholds, `strength_score`, backtests, and the Council `DATA_PACKET` summary are unchanged. Cache-busters bumped (`styles.css?v=19.23`, `app.js?v=19.53`).

### Feature: Drone stock sector mapping & Portfolio Sector/Strength column (`python/colab_workers/quant_scout_worker.py`, `python/sector_rotation.py`, `static/index.html`, `static/app.js`, `static/styles.css`)
- **Expanded Drone & Portfolio Sector Mapping:** Added defense/drone/eVTOL pure-plays (`UMAC`, `XTND`, `AVEX`, `KOPN`, `RCAT`, `DPRO`, `ONDS`, `ACHR`, `LHX`, `HEI`, `TDG`, `HWM`, `LDOS`, `SAIC`, `HII`, `DRS`, `BWXT`, `ESLT` → `Aerospace & Defense` / `ITA`; `PDYN` → `AI & Data` / `IGV`; `JOBY` → `Industrials` / `XLI`) plus verified holding/watch tickers (`AKAM` → `Technology`, `DFTX` → `Biotech`, `FRVO` → `Utilities`), and Yahoo Finance sector aliases (`Financial Services`, `Consumer Cyclical`, `Consumer Defensive`, `Basic Materials`).
- **Cached Yahoo Sector Fallback & `ticker_sectors` Contract:** Added `lookup_and_cache_ticker_sectors()` (atomic `cache/ticker_sectors_cache.json`, 30d hit / 24h miss TTL, capped per refresh, `YAHOO_THROTTLE`-aware fail-closed) and exposed `ticker_sectors` on `sector_rotation.get_status()` so held & watched equities resolve reliably instead of defaulting to `"Other"`.
- **Portfolio Positions Sector Column:** Added a sortable **Sector** column (between `Weight` and `Actions`, preserving financial column indices and 10-cell `<tfoot>` alignment) showing sector short label, ETF code, phase-colored strength bar & score, hover tooltip (`5D vs SPY`), and one-click jump to **Opportunities → Sector Rotation**; automatically hydrates when sector rotation refreshes. Cache-busters bumped (`styles.css?v=19.22`, `app.js?v=19.52`).

### Security: Local session auth, Quant Terminal RCE gate & webhook SSRF guard (`python/fetch_stocks.py`, `python/tool_registry.py`, `python/web_server.py`, `static/portfolio.js`, `static/open_charts.html`, `quant-terminal/`)
- **Quant Terminal SSRF Guard (`C2`):** Added `quant-terminal/lib/webhook-guard.js` blocking non-`http(s)` schemes, embedded credentials, non-standard ports, `localhost`/`.local`/`.internal`/metadata hosts, loopback/RFC1918/link-local/reserved IPv4 & IPv6 ranges (including IPv4-mapped IPv6), and DNS records resolving to blocked IPs; enforced in `lib/alerts.js` and `POST /api/webhook-test` with `redirect: "manual"`.
- **Quant Terminal RCE Gate & Session Token (`C1`):** Disabled HTTP `POST`/`DELETE` on `/api/custom` by default (`403` unless `QT_ALLOW_CUSTOM_CODE=1`) with filename/path containment checks on `DELETE /api/custom/*`. Added per-launch CSPRNG `x-qt-token` (`crypto.timingSafeEqual`) injected via `<meta name="qt-token">` (`Cache-Control: no-store`) and written to `.session-token-<port>` (cleaned up on close/exit); updated `api.js`, `panels.js`, `scripts/stop.js`, and `scripts/smoke.js`.
- **GEM Local Session Token & HTTP Role Enforcement (`C3`):** Added `READ_ONLY_HTTP_ROLE = "HTTP Read-Only"` (`READ` only) in `python/tool_registry.py`. Enforced per-process `X-GEM-Session` (`hmac.compare_digest`), `Sec-Fetch-Site` cross-site rejection, `PUT`/`DELETE`/`PATCH` in CORS `allow_methods`, dynamic bound-port registration for trusted origins, `"Owner"` context on authenticated writes (never escalating agent callers), and `READ_ONLY_HTTP_ROLE` on reads. Injected `<meta name="gem-session-token">` into `/`, `/index.html`, and `/open_charts.html` with `Cache-Control: no-store`; added same-origin mutating `window.fetch` wrapper in `static/portfolio.js` (`v=18.82`) and `apply_proposal()` agent-caller guard.

### Reliability, Safety, UI & Cleanup: Batches 2–4 Elephant-Goldfish remediation
- **Governance, Concurrency & Throttle Safety (`A1`–`A7`, `I1`):** Stripped bundled `trade_lessons` keys in `portfolio_proposals.build_apply_payload()` and passed explicit `caller_role=role`; locked and atomically updated `context/config.json` in `save_config()` with strict non-bool int validation (`422`) and agent-caller guard (`403`); made `safe_yf_get()` respect `YAHOO_THROTTLE`, record `429`, and fall back only on transport/TLS errors while suppressing `BATCH_QUOTE` `O(N)` fan-out on `429`; fixed `analytics_engine.classify_regime()` freshness gating across all macro inputs; offloaded blocking sync routes via `asyncio.to_thread()` (`delete_trade_endpoint` converted to `def`); fixed `execute_ephemeral_batch()` cancel shutdown hang and subprocess pipe close race in `agent_framework.py`; removed all inline `onclick=` HTML attributes from `static/app.js` in favor of `data-*` + delegated listeners (`aria-label` added on icon buttons).
- **Live UI & API Contract Fixes (`I2`, `I3`, `I5`–`I11`, `L1`–`L3`):** Added `[hidden] { display: none !important; }`, fixed `1024x768` horizontal overflow (`min-width: 0; max-width: 100%` and table scroll containers), raised `< 12px` font floors (`styles.css` + `_applyChatFontSize` `>= 0.86rem`), fixed two-click Council settings popover with `aria-expanded`, safe `localStorage` JSON parsing, excluded current user turn from recovery history, fixed `portfolio.js` decimal string payloads and `"Save changes"` labels, added request-ID guards in `openChartModal`/`_loadBuybackCheck`, in-flight guard + 15s portfolio/watchlist refresh cadence in `pollData()`, `res.ok` / feedback preservation in `runScout`, word-boundary action matching + NY timezone normalization + unrounded `vs_spy_5d` in `decision_backtester.py`, zero-variance guard in `portfolio_risk.py`, strict `422` validation on `/api/watchlist`, `/api/ai_scout`, and `/api/alert_sentinel/config`, multiline SSE framing in `/api/system_logs`, and Pydantic v2 `model_dump()` + NY date in `/api/save_decision_log`.
- **Safe Cleanup & Reliability (`S1`, `A10`, `A13`, `A15`):** Removed dead `_system_logs_queue`, unused `compile_master_document()` startup call, `closeScoutRankingsModal()`, `toggleSection()`, and all 25 two-arg `classList.toggle` calls in `app.js` (replaced with `_setClass`); removed destructive import-time `save_scout_categories([])` wipe in `fetch_stocks.py`; fixed undefined `WATCHLIST` in daemon news grounding; deferred `_seen` commit in `news_alert_monitor.py` until after scoring/alerting; added `authorize_financial_mutation` to `SqlitePersistenceAdapter.save_scout_categories()`; raised default `get_decision_log(limit=1000)` across persistence adapters; locked/atomic `POST /api/macro` with agent-caller `403` and ticker deduplication. Cache-busters bumped (`styles.css?v=19.21`, `portfolio.js?v=18.83`, `app.js?v=19.51`, `modern_ui.js?v=18.89`).

### Feature: Sector rotation strength & early-warning monitor (`python/sector_rotation.py`, `static/index.html`, `static/styles.css`, `static/app.js`, `static/modern_ui.js`)
- Added an advisory deterministic monitor tracking 1D/5D/20D relative strength vs `SPY`, 5D acceleration, and observation-time pace-normalized volume flow across the 11 S&P GICS sector ETFs plus 4 GEM thematic sub-sector ETFs (`SMH`, `IGV`, `XBI`, `ITA`), preferring split/dividend-adjusted closes with real `High`/`Low` bars, strict `SPY` date alignment, single-flight refresh lock, and market-hours-aware polling (15m `OPEN`, 2h `CLOSED`, 3m retry).
- Added a header **Rotation** pill (shown on `WATCH`/`WARNING`, hidden on `CALM`/`UNAVAILABLE`), single **Today's Brief** outflow warning slot (delegated click handler), and a streamlined **Sector rotation & early warning** board at the top of **Opportunities** (KPI strip with `unavailable_held_sectors` indicator, filter pills, 7-column accessible in-place sortable table with `1D`/`5D Accel` row tooltips, held/watch exposure badges, one-click **Filter Finder** jump, and a collapsible **5D Alert Performance & Active Thresholds** drawer with human-readable labels and **Reset defaults**).
- Logs all 3 rotation alert types (`held_outflow` on the sector ETF with `held_tickers` in snapshot so advisory dismissal never suppresses ticker-level `analytics` mandates, `early_inflow`, `defensive_shift`) with `as_of_date` deduplication and `rotation_snapshot` (`strength_score`, `rs_5d_pct`, `rvol_5d`) into SQLite `decision_log`, scored close-to-close in `America/New_York` via `backtest_alert_log()` / `summarize_rotation_alert_backtest()` (cache-only on live dashboard `GET` polls, reusing precomputed backtest inside `_build_review_evidence()`).
- Persists 4 bounded tunable thresholds atomically in `cache/sector_rotation_settings.json` (`held_outflow_min_strength`, `early_inflow_min_strength`, `early_inflow_min_rvol`, `defensive_shift_min_index`; owner-only `is_agent_caller()` guard, `POST /api/analytics/sector_rotation/thresholds/reset` supersedes pending proposals), hardens `prompts/review_log_prompt.txt` and `[ROTATION_TUNE]` parsing (Actionable Recommendations only, outside code fences, strict token validation, `<= 2`/turn, `evaluated >= 5` server-side gate, stale-apply conflict check), and renders plain-summary Owner-approved cards in AI Council (`IMPROVEMENT_STORE`) without spurious `🔔 Arm` buttons.
- Cross-checks active holdings & watchlist symbols, injects a compact read-only `sector_rotation` summary into the AI Council `DATA_PACKET` and subagent prehydration. New routes: `GET /api/analytics/sector_rotation`, `POST /api/analytics/sector_rotation/refresh`, and `POST /api/analytics/sector_rotation/thresholds/reset`. Zero changes to trading rules or Protocol 06 assets.

### UI Redesign: Portfolio 4-band layout (`static/index.html`, `static/styles.css`, `static/app.js`, `static/portfolio.js`)
- Reorganized `#view-portfolio` into a 4-band `.portfolio-layout` with a top 5-metric KPI summary strip (`Total equity`, `Holdings`, `Today`, `Unrealized P&L`, `Cash`), full-width Positions & Trade Journal tables, and a balanced `1.85fr / 1fr` middle row eliminating wide-screen dead space.
- Structured **Portfolio health & trim plan** into top Regime/Vetoes, 2-column Trim Tranches + Risk/Watchlist Setups, and Decision Backtest footer; removed the manual `↻ Refresh` button in favor of automatic backtest/analytics refresh when opening the Portfolio tab.
- Upgraded **Watchlist** rows to display clickable chart links with live USD quotes and Day %, and aligned the Trade Journal `+ Record a trade` pill button and P&L/Edit column (`td.trade-pnl-cell`).

### Feature: Delete recorded trades (`DELETE /api/trades/{trade_id}`, `static/portfolio.js`)
- Added atomic `delete_trade` support across `TradeJournalRepository`, `SqlitePersistenceAdapter`, `FinancialChangelogRepository` (`delete_trade` audit verification), and `DELETE /api/trades/{trade_id}` (`?reverse_portfolio=true|false`) with exact `Decimal` share, WAC, and EUR/USD cash reversal.
- Added a **Delete** button inside the inline Trade Journal Edit form backed by an in-page `window.gemConfirm` confirmation dialog.

### UI Redesign: AI Council panel (`static/index.html`, `static/modern_ui.css`, `static/modern_ui.js`)
- Collapsed the two-row AI Council header into a single compact row (**Update**, **+ New**, Sessions, Settings, Expand/Dock, Close) and replaced boxy buttons with crisp circular composer send/stop actions.
- Moved `#model-selector` inline into the composer bar alongside compact **⚡ Quick** / **1m** toggles, and tucked the 6 quick-prompt shortcuts into an anchored **`+`** menu to maximize reading space.
- Flattened the advisory verdict header bar, converted model-switch / cancellation notifications into quiet centered dividers (excluded from saved history), suppressed idle `Status: Ready` text and the inner textarea focus border, and replaced 2-argument `classList.toggle` calls so Node mock tests pass cleanly.

### Change: Gemini Helium default orchestrator (`python/agent_framework.py`, `python/alert_sentinel.py`)
- Added `gemini-helium-*` tiers to `DEFAULT_ANTIGRAVITY_MODELS` and set `gemini-helium-high` as the default Orchestrator / Thinking / Pro model (`gemini-helium-low` for Flash / fallback).

### Feature: Inline trade editing (`PUT /api/trades/{trade_id}`, `static/portfolio.js`)
- Added inline **Edit** support for both recorded buys and sells with live preview, optional atomic holdings/cash reconciliation, and full `financial_changelog` audit verification; removed the superseded **Fix cost** button.

### Feature & Fix: Alert logging/backtesting, `ENH_258` double-top state machine & News Scan output
- Logged fired Alert Sentinel, mandate, and external alert events to `decision_log` for per-rule false-alarm backtesting (`alert_backtest` on `/api/analytics/backtest` and **Review Log**).
- Added Peak 1 -> >=1.5% pullback -> Peak 2 retest (>=15 min separation) tracking in `AnalyticsEngine` (`ENH_258`) so fresh highs are no longer misclassified as double tops.
- Updated `prompts/news_scan_prompt.txt` so macro and portfolio/watchlist headlines print directly before `EXECUTION_PAYLOAD`.

### Change: Clearer positions table
- Price ($) now sits before average cost (€), and the average cost also shows in $ at today's rate.
- Value and unrealized P&L show € on a second line under $; a new **Today** column shows each holding's move since the last close.
- A footer totals the holdings, then shows cash and the overall total.
- Headings sort the table (high to low, low to high, then back to your own order); the choice is remembered.

### Change: Links to the Stock Finder results
- The Research card shows how many Stock Finder ideas are ready with a **Show in Opportunities →** link, and the finished **✓ Stock Finder** chip in the cloud progress banner opens them too. The ideas were only listed in Opportunities, with nothing in Research pointing there.

### Feature: Fix the cost of a recorded sale
- **Fix cost** on a sale in the trade history corrects the average cost it was booked against and recalculates its realized P&L. For the stock's latest trade it can also set the holding's average cost. Shares, prices and cash are unchanged, and the old and new values go to the audit log (`correct_trade_cost`). New route: `POST /api/trades/{trade_id}/correct_cost`.

### Fix: Warning before an average cost overwrites your trades
- In **Edit holdings & cash**, changing a stock's average cost to something other than what its recorded trades give now asks before saving, and points out when the number is the dollar fill price rather than euros.

### Change: Trade journal stays compact
- The trade history scrolls inside its card instead of lengthening the page, and lists every trade (it stopped at 100).
- **Show** filters the history to one stock.
- **Group by month** lists trades under collapsible months, each with its trade count and realized P&L.
- The entry form is folded under **Record a trade**. A trade link from Quant Terminal opens it.

### Feature: Past decisions come back with their results
- Trade memory now includes the Council's per-stock decisions, which were missing from it, and says how each turned out against SPY after five trading days.

### Feature: Where your risk is
- **Portfolio health & trim plan** shows each holding's share of the portfolio's risk and the two holdings that move most alike. The Council sees the same numbers.

### Feature: Prediction-market odds
- The Council can look up live Polymarket odds for events such as Fed decisions. Only the event searched for is sent.

### Fix: The Council sees its latest decisions
- Each new chat gave the Council its five oldest recorded decisions instead of its five latest. Its decision-log tool had the same problem.

### Fix: Decision scores wait five full days and compare with SPY
- A decision is scored only after five full trading days. Newer ones were scored on as little as one day and labelled as five-day results.
- A hold or buy now counts as a hit when the stock beats SPY, and a trim or sell when it lags SPY.

### Change: Approved rule changes go into the rules themselves
- **Apply and push** now replaces the rule a change names with a full new version, in either rules file. It adds a new rule only when no existing rule fits.
- The approval card shows the current rule next to the new text. Applying is refused if the rule has changed since the proposal was written.
- Amendments A-1, A-2 and A-4 are merged into the rules they affect, and A-3 is now a rule under Risk & Liquidity. The separate amendments section is gone.

### Change: Agent instructions follow Google's Gemini guidance
- `AGENTS.md` now covers when to ask or act, how to handle failures, and which Gemini thinking level to use.
- `antigravity.md` is retired. `AGENTS.md` and `gem_trading_rules/` replace it.

### Fix: Alert sentinel requests to Gemini
- Requests no longer set a temperature, which newer Gemini models will reject, or a short output limit that could cut replies off.

### Feature: Commit and push rule changes from the dashboard
- Applying a proposed rule also commits it and pushes it to GitHub.
- If other rule changes are waiting, the AI Council panel shows them all first. **Commit and push** publishes exactly the changes shown, and nothing else.

### Change: Amendment A-4 is enforced
- Council replies without an agreement score are no longer logged as decisions, and each stock gets one decision per reply.
- A portfolio update is no longer logged as a decision about the first holding.
- Reviews skip older decisions that have no agreement score.

### Fix: New amendments landed in the wrong section
- Applied rules now go under Owner-Approved Amendments in `rules.md`.

### Change: Signal and score share one box
- The main table's Signal column shows the label and its score together.

### Feature: Daily record of stock borrowing costs
- While the dashboard runs, it saves Interactive Brokers' public list of borrowing costs once per trading day, for the new Cost to short warning.

### Feature: Cost to short in trade plans
- Plans warn when a stock is costly to short (from 5% and 20% a year), and the buy-back checklist warns about a recent surge from 20%. Targets and stops are unchanged.
- Based on a 2018-2026 test of 972 stocks (`scripts/quantconnect_borrow_test.py`): rises in such stocks faded more, and no sign of squeezes was found.

### Fix: Market mood flickered and changed the header height
- The header switched between the market mood and the VIX level on every refresh. It now always shows the market mood.
- A full data refresh turns the Updated time yellow instead of adding a label to the row.

### Feature: Trade plans refresh while open
- An open plan updates every 15 seconds. If an update fails, the last plan stays, marked as not refreshed.

### Feature: Buy-back checklist
- Trade plans list the drop since the morning high, the stock's EMAs, VIX, SPY and QQQ in one place. Display only, not a buy signal.
- The ⚡ button is on every stock in the main table, so the checklist still opens after a full sale. A stock you don't hold no longer shows another stock's plan.

### Feature: Daily target check
- After each close, holdings' peak targets are backtested on a year of daily prices. Changes that hold up on unseen days are suggested for the Owner to approve; approval changes one bounded number per stock, never code or rules.
- Trade plans show how far a stock usually drops after its morning high.

### Change: Peak targets and exhaustion tuned to each stock's normal range
- Replayed on 26 stocks over about 8 weeks: the day's high beat the bottom of the Peak Zone 40% of the time (was 69%) and its top 22% (was 44%) for volatile stocks.
- The daily ceiling now follows ENH_255 (open + 1.25 x ATR). "Exhausted" needs a day range of 1.5 x ATR instead of a price near today's high.

### Feature: Nordea fee level setting
- Settings has the Nordea fee level. It drives the fees in trade plans and the Council's minimum-gain hurdle, which was fixed at the level 4 figure of 0.85%.

### Feature: Trade plans show proceeds after Nordea fees
- Sell targets and defensive trims show the estimated trading and currency fees and the euros received. Display only: limits, stops and share counts are unchanged.

### Feature: Drag tickers into your own order
- Drag rows in the main table or the Portfolio positions table. Both share one order, saved in the browser; holdings data is not changed.

### Feature: Quant Terminal alerts and paper trades reach the dashboard
- Alerts that fire in Quant Terminal join the dashboard's alert feed. The dashboard reads the terminal's alert log every 15 seconds, including the last 24 hours at startup.
- "To dashboard" on a paper trade opens the Trade journal form filled in. It never submits: the Owner checks the real fill and records it.
- Fixed: messages under the Trade journal form (errors and confirmations) were never visible.

### Change: Quant Terminal moved into this repo (`quant-terminal/`)
- The charting app and its history now live here instead of the separate `quant_chart` repo. The stage gate runs its tests and security audit when its files change, and agents cannot edit its saved data.

### Feature: holdings on Quant Terminal charts (`python/chart_terminal.py`, `python/web_server.py`)
- New read-only `GET /api/chart_holdings` gives the local Quant Terminal each holding's shares, USD break-even (euro cost at today's rate) and current trailing stop. The terminal shows them beside its watchlist and as chart lines. It stores nothing and cannot change holdings.

### Feature: open Quant Terminal charts from the dashboard (`python/chart_terminal.py`, `static/open_charts.html`)
- A Charts button in the header, and a chart icon beside each ticker, open the Quant Terminal app in its own tab, starting it when needed. Only the ticker is passed; no holdings data is sent.

### Change: Council starts on Hydrogen Medium and always states an agreement score (`python/agent_framework.py`, `python/decision_backtester.py`, `python/web_server.py`)
- The Council's default model is now `gemini-4-hydrogen-medium` (about 52 s against 93 s for High in a two-run comparison). High remains selectable in the dashboard, and PRO / THINKING subagents stay on High. A retired model ID left in `config.json` no longer overrides the default.
- Every Council reply must include `risk_metrics.agreement_score_sa` (amendment A-2) and `agreement_score_basis`: `debate` for subagent votes, `estimate` for the model's own judgement. The decision log records both.

### Governance: Council instructions editable with consent (Owner decision 2026-12-03)
- The PreToolUse hook now asks for consent on each file edit under `engine_instructions/` instead of refusing it. Bash and PowerShell commands that write there are refused, and the stage gate still flags the change until it is committed. `context/*.json` is unchanged.

### Rules: sell-level report scope and MANDATE_07 heading (`gem_trading_rules/`)
- The two rules requiring the full printed sell-level list now print only holdings near a trigger (or all on request). Levels are still calculated for every holding. The matching `engine_instructions/terminal.md` edit is the Owner's to apply.
- MANDATE_07 does have rule text: it sat under MANDATE_06 without a heading. It now has a heading and anchor, and the incorrect "no rule text" registry note is removed.

### Change: Council boot checks run internally (`static/modern_ui.js`)
- The boot prompt still requires all five Stage 0 checks, but the Council records the proofs in the EXECUTION_PAYLOAD instead of printing an audit section. Failed checks and missing data appear under Alerts.

### Fix: alert prices with thousands separators; Council boot audit collapsed (`python/alert_monitor.py`, `static/modern_ui.js`)
- `extract_triggers_from_chat` read "$1,004.20" as $1 and auto-armed a REGN stop at $1.00. Both price patterns now accept thousands separators. Alerts already armed at a wrong price are not changed.
- The dashboard's Arm button had the same fault and also took the first `$` amount in the line, which could be a position value. It now prefers the price after an explicit trigger phrase ("breaches", "breaks below", "reclaim above").
- The Stage 0 boot / baseline / portfolio audit section of a Council reply is collapsed into a "Calculation audit" panel, and the "Active Compute Tier" line is hidden. Display only: the Council still writes both.

### Fix: test log isolation, plain-English rule references, live draft removed (`python/agent_framework.py`, `python/web_server.py`, `python/main.py`, `python/fetch_stocks.py`, `static/modern_ui.js`, `static/modern_ui.css`)
- **Test log isolation:** importing `agent_framework` no longer attaches the rolling `logs/gem_handshakes.log` handler; the logger gets a `NullHandler` instead. Runtime entry points call `enable_handshake_file_logging()` at startup (`web_server.main`, `main.main`, `fetch_stocks` `__main__`; idempotent, replaces the `NullHandler`). Unit tests, which import but never run those entry points, no longer write to the real log, which had skewed the `[PromptBudget]` statistics. This is a startup step, not a test switch. Verified: a 254-test run left the real log byte-for-byte unchanged.
- **No rule IDs in Council replies:** the orchestrator's app-controlled framing and resume reminder now carry `USER_FACING_RULE_ID_INSTRUCTION`. Replies describe rules in plain English, and internal IDs (ENH_47, MANDATE_06, L-244, A-3, GATE_REG_01…) stay only in the EXECUTION_PAYLOAD JSON. Subagents and the protected `engine_instructions/` are unchanged. As a display-only safety net, `stripRuleReferences()` hides parenthetical groups made only of rule IDs (for example "(ENH_47 / ENH_259)", "(A-3)") outside fenced code; the stored reply keeps them.
- **Live draft removed** at the Owner's request: with conversation resume the full reply arrives shortly after, so the draft added little. The dashboard stream, `GET /api/chat/stream/{turn_id}` and the chat endpoint's stream wiring are removed. `run_prompt(on_text_delta=…)` and the session `stream_sink` stay in the runner (tested, unused). `python/chat_stream.py` is no longer imported and is pending removal on Owner approval.
- Tests: new `tests/test_logging_and_report_style.py`. `tests/test_chat_stream.py` no longer tests the removed hub and endpoint. The dashboard test checks rule-ID stripping, using lines from a real reply, and that no draft stream opens.

### Feature: S5b — resumable Council conversation and agy conversation cleanup (`python/agent_framework.py`, `python/web_server.py`)
- **Orchestrator resume:** `create_chat_session` enables `conversation_mode`. The first call of a chat sends the full prompt (terminal.md, core rules, tools, DATA_PACKET) and keeps agy's conversation. Later tool rounds and follow-up questions send only new material (tool results, or the new message with its fresh DATA_PACKET plus a short format reminder) via `--conversation <id>`, with no system instructions and no replay.
  - The session starts fresh when the instructions or rules change (SHA-256 of the system instruction), above `CONVERSATION_MAX_INPUT_TOKENS = 300,000`, or after `CONVERSATION_MAX_AGE_SECONDS = 2 h`.
  - A failed resume is retried once with a fresh conversation. Cancellations, timeouts and permission errors are never retried. Subagents stay stateless.
  - Live check (low tier): turn 1 52 K input tokens with 0 cached; resumed turns 92% from cache, remembering earlier turns and tool results.
- **Real usage and conversation IDs:** `run_prompt` now asks agy for `--output-format json` (or `stream-json` when streaming). It returns the same final text (non-JSON output is still used verbatim) plus `agy_conversation_id` and `agy_usage`, and logs `[AgyUsage] … input= cache_read= output=`. Invalid conversation IDs are rejected before launch, and `status: ERROR` raises.
- **Cleanup:** agy saves every call as a conversation on disk with its full prompt; 322 conversations (266.6 MB, mostly this app's) had accumulated. `AgyConversationJanitor` now deletes each stateless call's conversation right after it finishes, and the orchestrator's when it is replaced, reset (`/api/reset_chat`) or the model is switched. It deletes by validated ID only (`agy conversations clean --yes <id>…`) and never runs a blanket clean, so other agy conversations are untouched. The existing backlog is not touched.
- **S5a fix:** the real orchestrator session calls agy through `generate_fn` → `generate_response_with_fallback`, which did not forward the stream callback, so the live draft never appeared in real chats. Options (`on_text_delta`, `conversation_id`, `keep_conversation`) now pass through that path, for the orchestrator only.
- Tests: `tests/test_agy_conversation.py` (janitor, JSON parsing, run_prompt resume and cleanup, session resume, reset rules, retry and no-retry cases, stateless subagents, `reset_chat` retirement). Two `tests/test_chat_stream.py` expectations were updated for json mode and `init` parsing.

### Fix: Council agy runs moved out of the repo — about 24 s faster per call (`python/agent_framework.py`)
- agy treats its working directory, and any parent up to the repo root, as an Antigravity workspace. Running from the repo, it loaded the engineering agents' `.agents/` config: the **Stop hook ran the stage gate after every Council answer**, and engineering rules and skills added about 3,200 input tokens. Measured with the same prompt: repo working directory 32.9 s / 28,760 tokens, outside the repo 9.8 s / 25,540 tokens; real streaming `run_prompt` went from 34.9 s to 9.0 s. The saving applies to every orchestrator and subagent call.
- `run_prompt` now launches agy in `agy_workspace_dir()`, an empty folder outside the repo (`%LOCALAPPDATA%\gem_council\agy_workspace`, falling back to the temp directory). This also keeps agy's built-in file tools away from repo data. Tests check the folder is outside the repo with no `.agents/` above it.

### Feature: S5a — live Council draft in the dashboard (`python/chat_stream.py`, `python/agent_framework.py`, `python/web_server.py`, `static/modern_ui.js`, `static/modern_ui.css`)
- The orchestrator's agy run uses `--output-format stream-json` when a stream sink is attached. `run_prompt(on_text_delta=…)` forwards each text fragment as it is written and returns agy's `result.response`, so the final text is identical to before; a `status: ERROR` result raises. stdin is written and stderr drained on helper threads, so 175 KB prompts cannot deadlock the pipes. Subagents and calls without a sink keep the unchanged text-mode path.
- New `GET /api/chat/stream/{turn_id}` (SSE) relays `round` / `delta` / `done` events from a bounded per-turn hub (`CHAT_STREAM_HUB`: 32 turns, 400 K chars backlog, late subscribers get the backlog). `POST /api/chat` still returns the authoritative answer, and the stream is never parsed or persisted. The chat endpoint attaches the sink only to the orchestrator session and always ends the stream in its `finally`.
- The dashboard opens the stream per turn and shows a plain-text draft (`textContent`, never HTML) under the thinking message. Tool-call rounds show "the Council is calling its tools…" instead of raw JSON, and the finished answer replaces the draft. Tests: `tests/test_chat_stream.py` and a `tests/js/dashboard_load.test.js` check (escaping, tool-call masking, close on done).

### Fix: S3 — Council prompts now always carry the core rules (`python/agent_framework.py`, `scripts/probe_agy_stdin_limit.py`)
- `MAX_AGY_STDIN_BYTES` raised from 90,000 to 175,000, below the stdin size agy.exe was verified to deliver intact (`AGY_STDIN_LIMIT_VERIFIED_BYTES = 190,039`; above about 196 KB agy silently drops the end of the prompt and still exits 0). A typical orchestrator turn (terminal.md 25 KB + core rules 46 KB + DATA_PACKET ~68 KB + query/tool replay) is about 145 KB, so the core rules now arrive in full instead of being omitted on every turn.
- `_build_bounded_prompt` reserves `RULES_CORE_RESERVED_BYTES = 56,000` for the core `rules.md`. When a prompt would still exceed the limit, it clips the dynamic prompt (keeping the first 40% and last 60%, so the DATA_PACKET header and `[USER_QUERY]` survive) instead of dropping the rules. It logs an `ERROR` with the bytes clipped and never clips the prompt below `MIN_DYNAMIC_PROMPT_BYTES = 24,000`. Only budgets too small for that fall back to partial rules, and then to the omission note.
- New `scripts/probe_agy_stdin_limit.py` re-verifies agy's real limit with marker prompts (re-run it after agy updates). Tests in `tests/test_prompt_budget.py` cover a typical turn (`rules_mode=full`), an oversized prompt (rules intact, prompt clipped, query kept), tiny budgets and the margin below the verified limit. Docs and the generated python-runtime rule are updated.

### Feature: S2 — `lookup_rule` Council tool (`python/rule_lookup.py`, `python/tools.py`, `python/tool_registry.py`, `python/agent_factory.py`)
- New read-only tool `lookup_rule(rule_id)` returns one rule's verbatim text from `rules.md` or `rules_reference.md` by registry ID. It accepts `MANDATE_48`, `mandate 1`, `enh-16-b`, `L-251` or `A-3`, and the output is capped at about 4,000 characters with a truncation marker. It finds rules by the same `<a name>` anchors the registries link to, keeps the heading line for heading-anchored rules (ENH_78–82, 95–97), and re-indexes when either file changes.
- Registry-only IDs (MANDATE_07) say so explicitly, and unknown IDs return the closest valid IDs. A new `read_rules` permission is part of `READ_ONLY_PERMISSIONS`, so every role can use the tool. It is wired into all 12 LLM Council roles and the orchestrator's tool list, so subagents can read the rules their `engine_instructions` reference for the first time.
- Tests: `tests/test_rule_lookup.py`, including a check that every registry ID resolves to non-empty rule text.

### Change: six small sections moved into the core `rules.md`
- Tool Supremacy Hierarchy, Anti Hallucination Core, Context Write Protocol, Score Protocol, Signal Consistency Thresholds and Execution Protocols (about 5 KB) moved from `rules_reference.md` back into the always-loaded core (now 45.9 KB, 15 sections), in their original order. The move was verified by the same byte-for-byte round trip. The stock-scout loader now reads `rules_reference.md` first, so its extracted text stays identical to the pre-split file. The registry test's core list and size limit (52 KB) are updated.

### Refactor: S1 — `rules.md` split into an always-loaded core and `rules_reference.md` (`gem_trading_rules/`, `python/fetch_stocks.py`)
- `rules.md` (42.5 KB) is now the core that goes into Council prompts: the Enh / Mandate / Amendment / Engine registries, Global Logic Gates, System Thresholds, Risk & Liquidity Parameters and Owner-Approved Amendments. The other 28 sections (156 KB of full rule text) moved word for word, in their original order, to the new `rules_reference.md`.
- The split was verified mechanically: undoing the cross-file link prefixes reproduces every original section byte for byte. 173 registry and body links now point at `rules_reference.md#…`, and 5 reference links point back to `rules.md#…`. A duplicate `mandate_43` anchor (MANDATE_43 is written out twice) was renamed to `mandate_43_behavioral_guardrails` on the Behavioral Guardrails copy. The rule text is unchanged.
- The stock-scout prompt now reads both files, and its extracted MANDATE_11 and Anti Hallucination Core text is identical to before. Review Engine amendments, `tools.update_rules()` and the Council loader keep using `rules.md`.
- `tests/test_rules_registry.py` now enforces the exact core section list, no section or anchor in both files, a core size below 48 KB, and every link resolving in the file it names (GitHub heading slugs included). The compaction test in `tests/test_agent_framework.py` now checks that the whole core survives.
- Not yet effective in Council prompts: the 90 KB stdin cap still drops rules on real turns until S3. The Council cannot read `rules_reference.md` until the S2 `lookup_rule` tool.

### Diagnostics: S0 prompt-budget measurement (`python/agent_framework.py`, `python/web_server.py`)
- Every Council CLI call now logs `[PromptBudget] final= max= instruction= rules= prompt= rules_mode=` to `logs/gem_handshakes.log`, where `rules_mode` is `full`, `compacted`, `omitted`, `dropped` or `none`. Every chat turn logs `[DataPacket] total=…` with the size of each section, largest first, including the `precomputed_analytics.*` sub-keys. The logging cannot break a turn, and the prompt that is sent is unchanged.
- Measured: `agy.exe` delivers stdin intact up to 190,039 bytes and silently drops the end at 196,073 bytes or more (likely a 192 KiB buffer; exit code stays 0). The same holds on `hydrogen-low` and `hydrogen-high`. Today's `MAX_AGY_STDIN_BYTES = 90_000` leaves no room for rules: all 19 logged orchestrator turns omitted `rules.md`.
- Tests: `tests/test_prompt_budget.py`.

### Fix: `rules.md` registries back in sync, plus a new Amendment Registry (`gem_trading_rules/rules.md`, `python/improvement_proposals.py`)
- 47 registry links pointed at anchors that did not exist. Mandates and ENH_89/90/91/93 now carry the short anchor (`mandate_01`, …) next to their existing long one. ENH_36, 41, 78–81 and 95–97 got anchors. ENH_82's lost heading is restored above its orphaned Logic line. MANDATE_07 has no rule text anywhere, so its registry entry is kept without a dead link and marked as registry-only.
- New `## Amendment Registry` (between the Mandate and Engine registries) lists A-1–A-3, each with an `amendment_a_N` anchor. `build_rules_with_amendment()` now adds the anchor and the registry entry for every future amendment applied from the Review Engine. No rule text changed.
- New `tests/test_rules_registry.py` fails if any registry link stops resolving or an amendment is unregistered.

### Governance: `rules.md` removed from Protocol 06 protection (Owner decision 2026-12-02) (`scripts/hook_pre_tool_guard.py`, `scripts/stage_gate.py`, `AGENTS.md`, `.agents/protocols/06-financial-boundaries.md`, role docs)
- Engineering agents may now edit `gem_trading_rules/rules.md` when the Owner asks, so the `Enh Xx Registry` / `Mandate Registry` can be kept in sync with rule changes. The PreToolUse hook no longer denies Edit/Write or shell writes to it. The stage gate no longer lists it as a protected asset, so the owner-approved-amendment replay exemption (`verify_owner_approved_rules_change`) was removed as dead code.
- Still protected: `engine_instructions/*.md` and `context/ssot.json`, `trade_lessons.json`, `decision_log.json` and `config.json`. The runtime `tools.update_rules()` guard (caller role + one-time `GLOBAL_OWNER_APPROVAL`) is unchanged, so the Council still cannot rewrite rules on its own. The Review Engine "Apply to rules.md" flow is unchanged.
- `AGENTS.md`, Protocol 06, `project-state.md`, `README.md`, `antigravity.md`, `AI_DEVELOPMENT_MANAGEMENT.md` and the python-engineer, design and rules-steward role docs are updated, and the manifests are regenerated. `tests/test_agentic_governance.py` now asserts that `rules.md` is editable while the other protected assets still block.

### Feature: Amendment A-3 enforced in the trade plan — new-buy size cap and setup blocks (`python/analytics_engine.py`, `static/app.js`)
- New `compute_new_buy_limits()` returns `new_buy_limits` in the analytics bundle (`/api/analytics`, DATA_PACKET `precomputed_analytics`), the execution plan, and the Regime Engine, Technical Validator, Rule Enforcer and State Validation Router payloads. `size_cap` is the stricter of A-3 (WATCH `0.75`, WARNING `0.50`) and the active ENH_47 macro-shield `sizing_dampener`. The caps never multiply, and the result reports `binding_rule`. Caps are exact `Decimal` strings.
- On A-3 WARNING, `MOMENTUM_BREAKOUT` and `EPISODIC_PIVOT` watchlist setups become `strategy_permissible: false` with `blocked_by: "A-3"`. When A-3 caps, the State Validation Router lists `A-3` in `active_mandates`. An `UNAVAILABLE` state adds no cap and is reported in `unknown_inputs`, and it never relaxes the macro shield.
- A-3 is not added to `global_vetoes`, so a WATCH cap cannot flip the Rule Enforcer verdict to `VETO`. No trims, stops or Merton weights change. The dashboard analytics panel and the trade-plan summary show a plain-English cap line, and the strategy tags reflect A-3 blocks. Tests: `tests/test_analytics_a3_gate.py` and a `tests/js/dashboard_load.test.js` check.

### Feature: AI Council receives the Rates + Credit Stress signal (`python/bond_stress.py`, `python/web_server.py`, `python/agent_framework.py`, `python/main.py`)
- New `bond_stress.council_summary()` produces a compact (< 1 KB), JSON-safe summary: state, both-rising flag, the latest and prior values and bp change for the 10Y yield and HY OAS, the thresholds, and an advisory note. It is attached as `rates_credit_stress` to the web chat DATA_PACKET, the Council subagent prehydration snapshot, and the terminal CLI packet. `safe_council_summary()` never raises; on any error it reports `UNAVAILABLE`.
- `UNAVAILABLE` is described to the model as "unknown, not calm". The note states the signal is not a `rules.md` mandate. Stops, sizing and vetoes are unchanged, and no Protocol 06 asset is edited. The CLI (`main.py`) now also starts the 6 h FRED refresher.

### Feature: Rates + Credit Stress pill (`python/bond_stress.py`, `python/web_server.py`, `static/app.js`, `static/index.html`, `static/styles.css`)
- New **Bonds** header pill warns when the 10Y Treasury yield (FRED `DGS10`) and the US High Yield OAS (FRED `BAMLH0A0HYM2`) rise together. Each is compared with its value 20 observations earlier: `WATCH` at ≥ +10bp yield **and** ≥ +15bp spread, `WARNING` at ≥ +25bp **and** ≥ +50bp, otherwise `CALM`.
- Data comes from FRED's public CSV endpoint (no API key). It is parsed as `Decimal`, refreshed by a background thread every 6 h (15 min retry after a failure), and the last good snapshot is kept when a refresh fails. A series that is stale (> 6 days), has too little history or is missing makes the signal `UNAVAILABLE` (fail closed, never `CALM`).
- Exposed read-only at `GET /api/analytics/bond_stress`. It is informational only: it does not feed regime, veto, sizing or alerts, and no Protocol 06 asset changes. Tests: `tests/test_bond_stress.py` and the `tests/js/dashboard_load.test.js` pill check.

### Feature: Amendment A-2 — agreement score recorded with every logged recommendation (`python/decision_backtester.py`, `python/web_server.py`)
- `extract_agreement_score()` reads the Council's S_A (0..1) from the reply's EXECUTION_PAYLOAD (`risk_metrics.agreement_score_sa`, `Agreement_Score_Sa`, nested) or an explicit "Agreement Score: 0.82" / "S_A = 0.82" in the text; out-of-range or missing values give `None` (never clamped or guessed).
- `_log_chat_recommendations` stores it in each row's `votes.agreement_score_sa` (the field the backtester already reads). Replies without a score are still logged but flagged `agreement_score_missing: true`, with a server warning naming A-2. The backtest reports `missing_agreement_score` for scored decisions lacking it.

### Feature: 90-day rolling delete for the decision log (`python/persistence/sqlite_adapter.py`, `python/persistence/service.py`, `python/persistence/contracts.py`, `python/web_server.py`)
- `prune_decision_log(older_than_days)` deletes `decision_log` rows whose UTC timestamp is older than the cutoff, in one transaction (batched by 500, all-or-nothing) behind `authorize_financial_mutation("update_decision_log")`. Rows with missing, naive or unparseable timestamps are kept. Non-SQLite backends fail closed.
- The server prunes at startup and every 24 h. `DECISION_LOG_RETENTION_DAYS` sets the window (default 90; `0` disables).

### Feature: Amendment A-1 enforced in code — decision-log dedup and conflicting-call block (`python/decision_backtester.py`, `python/web_server.py`)
- `backtest_decision_log` now runs `dedupe_decision_entries()` before taking the most-recent window: entries for one ticker from the same session (same `session_id`, or the same exact timestamp) that point in opposite directions (e.g. HOLD + TRIM) are excluded, and one entry per (date, ticker, action) is kept. The result reports `duplicates_removed`, `conflicting_sessions` and `conflicts_excluded`. On the live log: 34 entries → 21 (11 duplicates, the 2026-11-27 UMAC HOLD+TRIM reply excluded).
- `extract_chat_recommendations` drops every bullet for a ticker that one reply both holds/buys and trims/sells, so self-contradictory calls are neither logged nor armed as triggers; the server logs a warning naming the ticker and actions.

### Governance: Owner-applied rule amendments no longer fail the stage gate (`scripts/stage_gate.py`)
- `check_protected_assets` exempts `gem_trading_rules/rules.md` only when the working file equals HEAD plus a replay (via `build_rules_with_amendment`) of every Owner-applied amendment recorded in `context/improvement_proposals.json`, byte-for-byte apart from line endings. Any other edit, amendment text differing from what was approved, or a missing approval record still blocks; other Protocol 06 assets are never exempted. Exemptions print as `[EXEMPT]` in the gate summary.

### Fix: AI Council quick-prompt chips hidden off-screen (`static/modern_ui.js`)
- The chip bar was a single no-wrap row with a hidden scrollbar: in the 560px docked panel only News Scan, Market Analysis and Audit Portfolio were visible (473px bar, 971px of chips), so **Risk Regime**, **Deep Dive Watchlist** and **Review Log** could not be found. Chips now wrap onto a second row (gap 8px, chip padding 6px 12px). Bumped `modern_ui.js` to `v=18.72`.

### Fix: Existing databases now upgrade to the current schema on startup (`python/persistence/service.py`)
- `get_persistence_service()` only ran `PRAGMA integrity_check` on `context/gem.db`, so the v3 `trade_journal` table was never created on an existing database ("Trade journal unavailable"). It now calls `SchemaMigrator.initialize_core_schema()` after the integrity check: a current DB is only verified, v1/v2 migrate in one transaction that rolls back on any failure, and newer/unknown versions fail closed with `PersistenceIntegrityError`.

### Perf: Vectorized vanna/charm exposures + exposures-only live recompute (`python/colab_workers/vol_surface_worker.py`, `python/vanna_scheduler.py`)
- Dealer GEX/vanna/charm per contract now use one array `norm.pdf` call (log/sqrt kept per contract with `math`, sums left-to-right): full surface output is identical to the previous loop on real SPY/NVDA/AKAM chains and randomized chains (`tests/test_vanna_vectorized.py`).
- New `compute_dealer_exposures()` recomputes only the spot-dependent fields; the 60 s live path merges them over the last download's IV-surface fields (ATM IV, skew, term slope, RMSE), skipping the SVI refit whose IV inputs only change per download. Live recompute ~10 ms per symbol (was ~0.4-0.7 s). Symbols without a live quote keep their last saved values.

### Feature: Live GEX and vanna between Yahoo option-chain fetches (`python/fetch_stocks.py`, `python/vanna_scheduler.py`, `python/yahoo_throttle.py`, `python/colab_workers/vol_surface_worker.py`)
- **GEX math vectorized** (`_bs_gamma_vec` / `_bs_delta_vec`): same Black-Scholes formulas, edge cases and left-to-right summation; output is bit-identical to the old per-contract loop on real SPY/NVDA/AKAM chains and on randomized inventories (`tests/test_live_gex.py` keeps the scalar version as the oracle). SPY 10 s → 0.04 s.
- **GEX:** chains refetch every `GEX_CHAIN_REFRESH_SECONDS` (900 s, was 1,800 s). Each published result carries its validated option inventory (`cache.gex_inventory`), and `recompute_live_gex()` runs every daemon cycle to recompute GEX against the current actionable spot with no requests. Chains older than `GEX_REFRESH_TTL_SECONDS` (still 1,800 s) are not reused; `last_gex_fetch` stays the chain fetch time.
- **Vanna:** chains fetch every 15 min (was 30) with 0.5 s pacing between symbols; every 60 s while `OPEN` the scheduler recomputes the surface from cached chains at live spot (`source: local_scheduler_live`). A fetch that hits a rate limit is discarded so the artifact never shrinks.
- **Shared Yahoo 429 cooldown** (`yahoo_throttle.YAHOO_THROTTLE`): `YFRateLimitError` / HTTP 429 pauses option-chain fetches for GEX and vanna for 60 s, doubling to 15 min and resetting on success. The worker re-raises 429s instead of silently returning fewer expiries. Status is in `GET /api/colab/status` → `vanna_auto_refresh.yahoo_throttle`.

### Feature: Trade journal (`python/trade_accounting.py`, `python/database/repositories/trade_journal.py`, `python/persistence/*`, `python/database/schema.py`, `python/web_server.py`, `static/portfolio.js`, `static/index.html`, `static/styles.css`)
- New `POST /api/trades` / `GET /api/trades` and a **Trade journal** card in the Portfolio view. Recording a buy or sell updates the position (WAC in EUR, buy fee included in cost basis) and EUR cash in one `UnitOfWork` with the journal row. The position/cash changelog entries share the trade id as `correlation_id`.
- Each row stores the fill price, the optional contract-note fee (EUR/USD) and EUR/USD rate (otherwise the live rate; fails closed with none), and the market quote the app had at entry (price, source, validity, freshness, session) for slippage analysis. It also stores before/after shares, WAC and cash, and realized P&L (EUR) for sells.
- Buys are never refused for lack of recorded cash: cash floors at 0, and `cash_shortfall_eur` plus a warning ask the Owner to check and adjust it. Overselling is rejected. All math is exact `Decimal` (`ROUND_HALF_UP`), and floats are rejected at the boundary.
- **Core schema v3:** adds `trade_journal` (+2 indexes). v1/v2 databases migrate in a single transaction with full integrity verification before commit, and roll back to the original version on any failure. The cache schema now has its own `CURRENT_CACHE_SCHEMA_VERSION` (still 2). After this migration, older code refuses the v3 database. The JSON backend refuses trade recording rather than writing into protected `context/ssot.json`.
- `portfolio.js` bumped to `v=18.71`, `styles.css` to `v=19.01`.

### Feature: Automatic vanna / vol-surface refresh (`python/vanna_scheduler.py`, `python/colab_jobs.py`, `python/web_server.py`)
- The Options Flow worker (`colab_workers/vol_surface_worker.py`, CPU-only) now runs in-process every 30 min while the market is `OPEN`, and once at startup when the cached artifact is stale. Results use the same fail-closed `import_colab_artifact("vol_surface", ...)` path, tagged `source: local_scheduler`; failures keep the previous cache.
- New `ColabJobManager.try_reserve_job_slot` / `release_job_slot` share the existing single-flight slot, so a local run and a Colab run never overlap. Status is exposed as `vanna_auto_refresh` in `GET /api/colab/status`. Opt out with `VANNA_AUTO_REFRESH=0`.

### Fix: Holdings lost their price and value after hours (`python/analytics_engine.py`, `static/app.js`, `static/styles.css`)
- After 16:00 ET the last quote is tagged `HISTORICAL` (or `STALE`), and `/api/analytics` positions dropped price, value and P&L, blanking the Positions table and Equity/P&L strip. Each position now carries a display-only `valuation` block (`basis`: `LIVE` / `LAST_CLOSE` / `LAST_KNOWN`) that the Portfolio view shows with a `close` / `last` tag. `price`, `tranches` and the execution plan stay fail-closed. Bumped `app.js` to `v=19.25` and `styles.css` to `v=19.00`.

### Fix: Peak sell limit never recommended below current price (`python/peak_predictor.py`, `python/alert_sentinel.py`, `static/app.js`)
- `predict_daily_peak` now guarantees `front_run_sell_limit_usd` sits strictly above current spot (`>= spot + 0.1%` / `$0.01`): when spot enters the Peak Zone (`peak_low < spot <= peak_high`), the early sell limit steps up to front-run `peak_high`; once spot breaks above `peak_high`, `front_run_sell_limit_usd` becomes `None` with `peak_zone_exceeded: True` and `ABOVE_PEAK_ZONE`.
- `AlertSentinel` only attaches `peak_zone` when an actionable limit above spot exists, and the Execution & Risk Ticket (`static/app.js`, bumped to `v=19.24` in `static/index.html`) uses `crosses_above`, enforces a client-side `> spot` guard, and shows `Above Peak Zone` without triggering false auto-retries.

### Antigravity Model Tier Migration: Retired Flash → Gemini 4 Hydrogen (`python/agent_framework.py`, `python/alert_sentinel.py`, `static/modern_ui.js`)
- Migrated local `agy.exe` model tier defaults from retired `gemini-3.8-flash*` IDs to Gemini 4 Hydrogen (`gemini-4-hydrogen-high` for `PRO`/`THINKING`/Orchestrator default; `gemini-4-hydrogen-low` for `FAST`/`FLASH`/`GEMMA` and `AlertSentinel` Antigravity fallback).
- Added automatic in-memory normalization of legacy `gemini-3.8-flash*` model overrides to their `gemini-4-hydrogen-*` equivalents across `AgentFramework`, `AntigravityAgentRunner`, and `AlertSentinel`.
- Removed retired `gemini-3.8-flash-*` entries from `DEFAULT_ANTIGRAVITY_MODELS` and `MODEL_MAPPING`, and updated UI fallback/cost classification (`static/modern_ui.js`, bumped to `v=18.71` in `static/index.html`) and demo screenshot mocks (`scripts/capture_demo_screenshot.js`).

### Tooling: demo-data dashboard screenshots (`scripts/capture_demo_screenshot.js`)
- New zero-dependency Node script that captures the real dashboard UI with the AI Council docked, using only made-up demo data. A private `127.0.0.1` server serves `static/` and answers `/api/*` from an in-script demo map, and headless Edge/Chrome is driven over the DevTools protocol. It never touches the running app, the database or real holdings.
- `node scripts/capture_demo_screenshot.js [--out file.png] [--scale 1|2] [--width 1440 --height 900]`. The default output is the gitignored `.agents/state/screenshots/demo-ai-council.png` at 2880×1800. Used for the rogergraham.fi portfolio cover; the 1.5:1 cover recipe is in the script header.

### Filing-risk dismissals pinned to SEC filings, not scan runs (`python/sec_risk_overrides.py`, `python/colab_workers/sec_nlp_worker.py`, `python/colab_calibration.py`, `python/web_server.py`)
- Previously every SEC scan reset your dismissals, even when it re-read exactly the same filings (e.g. UMAC's S-3 / 424B3 / 8-K after a re-scan).
- The SEC worker now records the **accession numbers** of the filings it analysed, as an optional `filing_ids` list per ticker. The schema validator accepts only well-formed IDs (`##########-##-######`, at most 20).
- Dismissing a flag stores those filing IDs. The dismissal stays active while every filing in a later scan is one you already dismissed; older filings dropping out of the window don't matter. It **re-arms as soon as a new filing appears**.
- Fail-closed fallback: dismissals or scan results without filing IDs (older ones, offline imports) keep the old per-scan pinning. Malformed stored IDs are ignored, never treated as "matches anything". The raw `dilution_risk_score` is still never changed.
- Dashboard tooltips and `docs/USER_GUIDE.md` now describe the new behaviour.

### Fix: Filing Risk Notice only covers held or watched tickers (`static/app.js`)
- Today's Brief **Filing Risk Notice** could name a ticker you neither hold nor watch (e.g. GOOG). It came from Colab SEC scan results, which can include stale or scout symbols, or from the live EDGAR cache, which fills for any ticker whose chart you open. The notice, its "N stock(s)" count and its Review button now consider only held and watchlist tickers; if none of those is flagged, the notice doesn't appear.

### Fix: SEC Filing Risk Scan only scans held and watched tickers (`python/colab_jobs.py`)
- The Colab **SEC Filing Risk Scan** was sent every symbol in `cache/daily_history_cache.json` as well as holdings and watchlist. That included tickers no longer followed (GOOG, AMZN) and reference ETFs (UUP, VIXY, SPY…), which used slots in the worker's 25-ticker limit. It now gets only holdings (shares > 0) and the watchlist, excluding `^` indices. Explicitly requested `tickers` still take precedence.
- If holdings or the watchlist can't be read, the scan gets an empty list instead of falling back to cached symbols. The holdings-and-watchlist list is shared with the News & Earnings Digest, whose inputs are unchanged. Other Colab jobs still receive the full bundle.
- Existing scan results still include GOOG/AMZN until the next SEC scan runs. The dashboard notice already ignores them.
- The SEC scan no longer sends `portfolio_weights_pct` (each holding's share of total cost) to Colab; the worker never used it. Its inputs are now ticker strings only, like the News & Earnings Digest. Stock Finder still receives the weights, because its portfolio-correlation score uses them.

### Fix: Today strip equity now includes cash (`static/app.js`)
- The Today view's **EQUITY** value used to count holdings only, while the Portfolio **TOTAL** row added cash, so the two disagreed by exactly the cash balance. EQUITY now adds cash at the live EUR/USD rate, so it matches TOTAL.
- If cash or the FX rate hasn't loaded yet, EQUITY shows holdings only and its tooltip says so.
- EQUITY and CASH on the Today strip now update as you type in the Portfolio cash box, instead of waiting for the next data refresh (`static/portfolio.js`).
- **P&L** and **EQUITY** also update as you type a new share count in Edit Holdings. Each holding's server-calculated value, cost and P&L are scaled to the new share count. Editing **WAC** also updates P&L live. Cost is recomputed the way the server does it (shares × WAC in € × live EUR/USD), and P&L = value − cost; EQUITY doesn't change. The tooltip notes *"includes unsaved share/WAC edits"* until you Sync.
- The Portfolio **positions table** updates the same way while you edit: shares, € cost, value, P&L (with recomputed %) and weight. Edited rows get a yellow edge and an **unsaved** tag until you Sync (`static/styles.css`).
- **Newly added tickers** appear in the positions table right away, tagged **new**, before the server has analysed them. They're valued from the dashboard's live quote: value = shares × price; cost = shares × WAC (€) × EUR/USD. Any missing input shows "—"; a holding is never valued at its WAC. These rows also count towards the Today strip's EQUITY and P&L, matching the Portfolio TOTAL. They appear only after the first analytics load, so saved holdings are never mislabelled as new at startup.
- **Deleted holdings** (×) disappear from the positions table and the Today strip right away (`static/portfolio.js`). Each deletion is recorded explicitly, so a holding that is merely missing from a stale editor is never hidden. If the save fails and the editor reloads it, the holding reappears. The strip tooltip now reads *"includes unsaved holdings edits"*.
- The Today strip's **⚡ Plan** buttons follow the same live holdings list. A deleted holding's button disappears immediately and comes back if the holding is restored. Newly added tickers get a button only after Sync, because a trade plan needs the server's analysis. Buttons are rebuilt only when the list changes.
- Fix: after Sync, the new ticker's Plan button could fail to appear until the next refresh. If a routine analytics fetch was already running when you saved, the post-save refresh was skipped, and the older fetch returned data without the new ticker. `refreshQuantAnalyticsLive({ force: true })` now waits for that fetch and then fetches again; routine polls still skip while a fetch is running.
- The positions table's **€ cost** column now always follows WAC edits as you type. Previously, if no EUR/USD rate was available at all, the WAC edit was ignored entirely. € cost needs no exchange rate, so it now updates regardless; without a rate, that row's USD cost and P&L show "—" rather than a figure based on the old WAC. Saving now fetches fresh analytics immediately, so the server's figures replace the estimate.

### Macro calendar: ISM and JOLTS as Tier-2 (`python/macro_calendar.py`, `python/market_timing.py`)
- Added ISM Manufacturing PMI, ISM Services PMI and JOLTS (10:00 ET) from Dec 2026 to Mar 2027 as `TIER_2`.
  - JOLTS dates come from the BLS release schedule.
  - ISM dates follow ISM's 1st / 3rd business-day rule; ISM's own calendar page requires a login.
- `get_macro_calendar_status` (ENH_47 shield, ENH_259 stop tightening, sizing dampener) now counts only `TIER_1` events. All existing events are Tier-1, so shield behaviour is unchanged.
- Releases sharing a timestamp produce one timing note (e.g. *"ISM Manufacturing PMI + JOLTS releases"*).

### Alert timing notes: data releases and European close (`python/market_timing.py`, `python/alert_monitor.py`, `static/app.js`)
- Fired rule events gain `timing_context` and a ` · ⏱ …` message suffix when they fire inside one of these windows:
  - a macro-calendar release (−5/+15 min; FOMC −5/+45 min to cover the press conference)
  - the generic 10:00 ET data slot (09:55–10:10 ET, skipped when a named 10:00 release already covers it)
  - ±10 min of the European cash close, derived from 16:30 Europe/London (11:30 ET, or 12:30 ET in US/UK DST-mismatch weeks)
- Context only: severity, firing and cooldown are unchanged; weekends carry no tags. The alert bar renders the note muted and escaped.

### Intraday timing: opening noise guard and half-hour rhythm (`python/alert_monitor.py`, `python/alert_sentinel.py`, `python/peak_predictor.py`, `static/app.js`)
- New rule confirm key `open_hold_sec` (≤900). A cross inside 09:30–09:45 ET must stay beyond its level that long before firing; a snap-back clears it. Pending holds are keyed by ticker/op/label, so a VWAP rule re-armed at a drifted level keeps its hold. Sentinel VWAP Breakdown / VWAP Reclaim / Entry: VWAP Reclaim rules use 120 s. Rules without the key are unchanged.
- The peak profile adds `intraday_rhythm` from the same 60d 5-minute bars: per half-hour slot, the mean return, % down days and t-stat. A slot is `consistent` only with ≥30 sessions and |t| ≥ 2.9 (Bonferroni across 13 slots). Cached profiles without it are recomputed. The Stock Inspector shows consistent slots only, or says plainly that none exist.
- Rationale: published evidence supports stock-specific half-hour periodicity (Heston, Korajczyk & Sadka, 2010) and heavy opening noise. It does not support fixed market-wide dips at 10:00/10:30/11:00/11:30; the European cash close is 11:30 ET (12:30 ET for ~3 weeks a year).

### Fix: Predicted Daily Peak Sell alert spam (`python/alert_sentinel.py`)
- The sentinel armed peak-sell triggers up to 0.5% *below* spot with a `>=` op, so they fired on the next tick. Fired one-shots were pruned and re-armed each sync, so a stock making new highs alerted every ~30 s (AKAM: 16 alerts in 65 min).
- Peak-sell triggers now arm only ≥0.1% above spot, use `crosses_above`, and are not re-armed the same NY session unless the limit is ≥0.5% above one that already fired. The same guard covers LLM-armed triggers, and the label now reads *"Predicted Daily Peak Sell — price reached sell limit $X"*.

### Owner dismissal of out-of-context filing risk (`python/sec_risk_overrides.py`, `python/web_server.py`, `static/app.js`)
- `POST /api/sec_risk/{ticker}/dismiss` (reason required, ≤280 chars) and `DELETE` to restore. Stored in gitignored `context/sec_risk_overrides.json` (atomic replace). Each dismissal is pinned to the `sec_nlp` run's `generated_at_utc` and expires automatically when a newer run flags the stock again.
- Annotation only: the raw `dilution_risk_score` and the cached artifact are never changed. `owner_dismissal` is added to the ticker entry in `/api/analytics`, the SEC lookup and the Council's `read_colab_quant_signals`, so the Council sees the Owner's reason next to the score.
- UI: the dismissed badge is greyed (*"Filing risk N · dismissed"*, reason in the tooltip) and is skipped by Today's filing-risk notice. The Stock Inspector offers **✕ Dismiss** / **↺ Restore**.

### Local trade memory (`python/lesson_memory.py`, `python/tools.py`, `python/agent_factory.py`, `python/web_server.py`)
- Local semantic search over trade lessons and past Council decisions; nothing leaves the machine. Reads via the persistence service (SQLite) with a read-only `context/*.json` fallback; never writes them. Index cached in `cache/lesson_memory_index.json`, rebuilt incrementally.
- Optional `fastembed` ONNX embeddings (`BAAI/bge-small-en-v1.5`; `GEM_LESSON_MEMORY_MODEL`, `GEM_LESSON_MEMORY_ALLOW_DOWNLOAD=1`, `GEM_LESSON_MEMORY_BACKEND=lexical`), pinned as `fastembed==0.9.1`; model cached in `cache/fastembed_models` (`GEM_LESSON_MEMORY_MODEL_DIR`). Deterministic TF-IDF fallback when unavailable.
- Cash/liquidity balances redacted before indexing; results capped at ~3,000 chars.
- New read-only Council tool `search_trade_memory` (Orchestrator, Red Team, Neutral, Review, Post-Trade Review) and `GET /api/memory/search`. Tests: `tests/test_lesson_memory.py`.

### News alerts monitor (`python/news_alert_monitor.py`, `python/alert_monitor.py`, `python/web_server.py`, `static/app.js`, `static/index.html`)
- Opt-in (off by default) poller; 5/10/15/20/30 min; weekdays 04:00-20:00 ET by default (`always` via config API). Feeds: Fed, White House, FDA, SEC 8-K, Google News policy queries, Finnhub (only with `FINNHUB_API_KEY`), Yahoo per ticker.
- Tier 1 (no AI): 72h de-dup, ticker/company/filer/keyword matching, score 1-10. Tier 2: items >= 6 (max 8 per check) scored by the free Gemini chain on public text only, or a local rule scorer without a key (most policy headlines then score 6 and do not alert).
- Alerts at torque >= 7 (>= 5 if held) show a category pill, source link and acknowledge; new "📰 News alerts" box (toggle, interval, Check News Now). Endpoints `/api/news_alerts`, `/config`, `/run`; `/api/alerts` includes `news_monitor`. Tests: `tests/test_news_alert_monitor.py`.
- Near-duplicate story grouping: within `story_window_hours` (default 6, 1-24) later news on the same held/watchlist ticker joins its story instead of re-alerting (the strongest item of a burst becomes the alert); untickered macro/policy items group on >= 50% headline-word overlap. A story re-alerts only when torque rises by >= 2. The alert shows "+N related" (`AlertMonitor.bump_external_event`); grouping never un-acknowledges.

### Cloud News & Earnings Digest (`python/colab_workers/news_digest_worker.py`, `python/colab_calibration.py`, `python/colab_jobs.py`, `python/tools.py`, `static/app.js`, `static/index.html`)
- Manual Colab job (default L4, ~10-15 min; not in Refresh All or startup). FinBERT scores 500+ tickers; the top 40-60 are summarised by a 4-bit open-weight model (`gemma-4-26b-a4b-it` on L4, `gemma-4-e4b-it` on T4, `Qwen3-8B` fallback) within a 360 s budget, with FinBERT fallback. Symbols only are sent; output validated and cached in `cache/colab_news_digest.json` (24h).
- `POST /api/colab/jobs/news_digest` options: `max_llm_tickers`, `lookback_hours`, `universe_size`, `llm_model_id`.
- UI: Research button and freshness line, Stock Finder summary + sentiment, Today's Brief "Universe Catalysts & Earnings Tone"; Council reads a compact view via `read_colab_quant_signals`. Tests: `tests/test_colab_news_digest.py`.

---

## [Unreleased] — Real open-weight LLM filing review (Phase 1)

### Fixed & Added (`python/colab_workers/sec_nlp_worker.py`, `python/colab_calibration.py`, `static/app.js`, `static/index.html`, `static/styles.css`)
- **Honesty fix:** `use_llm=True` previously only forced an L4 GPU and relabelled `model_used` as "+Qwen2.5-7B" without ever loading or calling the model. `model_used` now names an LLM only when it actually reviewed at least one ticker (and names the lexicon fallback when FinBERT failed to load).
- **Advisory LLM review in the Colab job (no tunnel, CLI path):** `Qwen/Qwen2.5-7B-Instruct` (bf16, L4) reviews each ticker's public evidence snippets (max 12 tickers, 240 s budget inside the 600 s job timeout) and adds `llm_summary`, `llm_flags` (fixed allowlist), and `llm_severity`. The deterministic `dilution_risk_score` is never altered.
- Shared contract `build_filing_review_messages()` / `parse_filing_review()`: excerpts are delimited untrusted data (angle brackets stripped), replies are strictly parsed (unknown flags dropped, severity clamped, malformed → ignored).
- `validate_sec_nlp_artifact` accepts the three fields only together and only within contract.
- UI: "AI read (advisory)" in the Filing risk tooltip and Stock Inspector (escaped), ⚠ when AI and rule scores differ by > 30; tooltip now shows the artifact's real `model_used`.
- Tests: 9 new unit tests (`tests/test_colab_sec_nlp.py`) + 1 dashboard check.

---

## [Unreleased] — Trader UX Overhaul, UX Stages 1–5 (`29e1820` → `99969dc`)

Front-end only (`static/*`, `tests/js/dashboard_load.test.js`); zero backend, financial-engine, or Protocol 06 changes. All 14 `#data-table` columns and element IDs preserved. Screenshots: `docs/images/` (demo data).

### Stage 1 — Data honesty & CSS fixes (`29e1820`)
- Unscanned held/watchlist rows render `—` instead of fabricated `0` / RSI `50.0` / EUR WAC as USD price & VWAP; Dealer, volume, score, trend and MACD cells are null-safe; backend `0.0` "no GEX" placeholder renders `—` (shared `_displayGexFor`).
- Portfolio USD totals exclude unpriced holdings (`*` + tooltip) instead of adding EUR WAC; Command Strip cash shows `—` until loaded.
- Fixed sticky-header z-index inversion, bounded desktop table container, dynamic Simple (6) / Pro (14) `colspan`; removed dead `.alert-item` / duplicate `.modal-*` CSS; overlay z-index tokens.
- Escape closes the Execution Ticket only; same-tab reload restores the chat, a new session archives it; fixed archived-session load being wiped.

### Stage 2 — Table comprehension & plain English (`af1c227`)
- `Dealer (GEX)` header; MACD / Target / Dealer sortable; `$` prices; ▲/▼ cues; column-group dividers; `? Metric guide`; Watchlist filter.
- Execution Ticket plain-English summary + "advisory only, GEM never places broker orders"; AI verdicts read **AI Advisory: …**; plain Market Mood, filing-risk, macro and cloud labels; setup/engine controls collapsed.
- Internal rule IDs (`ENH_*`, `MANDATE_*`) removed from all trader UI via `_stripRuleIds` (kept in LLM-bound text); page-wide test guard.

### Stage 3 — Workspace navigation (`c8a2b8f`)
- TOOLS drawer replaced by **Today · Portfolio · Opportunities · Alerts · Research** views (badges, `1`–`5`, `#hash` deep links); `.desktop-only` mobile lockout removed; ⚙ Settings popover.
- New read-only **Positions** table; stationary alert bar (top 2 + "+N more") with full list in the Alerts view (marquee retired).

### Stage 4 — Visual system & accessibility (`ba41488`)
- Type-scale tokens with a 12px floor (~200 micro-text declarations lifted); explicit transitions; global `prefers-reduced-motion`; chart/chat on the app palette.
- AI Council as a docked, non-modal co-pilot panel with **Expand**; retired Context Caching switch removed; `role="switch"` toggles; `role="dialog"` on every modal; keyboard-sortable headers; `gemConfirm` / `gemNotice` replace native `alert()` / `confirm()`.

### Stage 5 — Stock Inspector & polish (`99969dc`)
- Chart modal **Stock Inspector** strip with **Set alert** / **Ask Council**; focusable rows (Enter opens chart); 3s refresh skips identical markup and restores focus.
- Removed dead clipboard / mobile-bridge JS and unused `.gdrive-select` / `.quick-action-bar` CSS.

### Verification
- `npm run test:dashboard` 66/66, `npm run test:sanitizer`, `tests.test_dashboard_scripts`, `tests.test_chat_sanitizer`, `scripts/audit_security.py`, and `scripts/stage_gate.py --scoped` pass at each stage; `scripts/verify_dashboard_ui.js` passes at 1280 / 1440 / 390 px.

---

## [Unreleased] — Colab MCP Handshake Fix & User Documentation Parity Agent

### Fixed & Improved
- **Council On-Demand Quantitative Investigations (`python/quant_investigations.py`, `python/colab_workers/custom_study_worker.py`, `python/tools.py`, `python/agent_factory.py`, `python/web_server.py`):**
  - Added read-only `run_quant_investigation` tool (wired to `Terminal Orchestrator`, `Data Analyst`, and `Research Engine` + `POST /api/analytics/investigate`) supporting `overnight_to_morning_peak`, `gap_behavior`, `vwap_reversion`, and `regime_forward_returns` locally (`<2s`) or via zero-secret Google Colab offload with Monte Carlo bootstrap CIs, causal zero-lookahead fills, and explicit round-trip friction hurdles.
- **Proposal Apply Owner Attribution & Real-Time Dynamic Alerts (`python/web_server.py`, `python/tool_registry.py`, `python/alert_sentinel.py`, `python/alert_monitor.py`, `python/fetch_stocks.py`):**
  - Fixed `POST /api/proposals/{id}/apply` HTTP 500 caused by `PermissionError` mismatch (`Active context 'System' cannot claim 'Owner' attribution`) by binding `execution_role_context("Owner")` around `PROPOSAL_STORE.apply()` and unifying `_ACTIVE_CALLER_ROLE` across `tool_registry` / `python.tool_registry` imports.
  - Updated deterministic `AlertSentinel` so **watchlist tickers only receive actionable entry-point triggers** (`Entry: VWAP Reclaim`, `Entry: VWAP Pullback`, `Entry: Fib/HOD Breakout`, skipping overbought `RSI >= 75`) while held positions keep exit/risk triggers.
  - Added real-time tick synchronization (`fetch_stocks.py`), automatic pruning of fired one-shot/out-of-universe auto rules (`prune_stale_auto_rules`), dynamic level re-arming when VWAP/Fib/HOD levels shift, and auto-clearing of resolved non-sticky mandate events.
- **Local Deterministic AlertSentinel Default (`python/alert_sentinel.py`, `cache/alert_sentinel_config.json`, `static/index.html`, `static/app.js`):**
  - Added `provider="deterministic"` (`local-rules-v1`, zero-LLM `<1 ms` trigger tuning from live VWAP, Fib resistance/HOD, Gamma Flip / Colab Vol Surface, Peak Window front-run targets, and VIX thresholds) as the default AlertSentinel mode for **⚡ Tune Triggers Now**, eliminating Gemini 404/JSON-truncation failures (`app.js?v=18.94`).
  - Updated the optional `gemini_free` fallback chain from retired `2.0` IDs to `["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-2.5-flash"]` with `max_output_tokens=2048`.
- **Execution & Risk Ticket Live Peak & Price Hydration (`python/agent_factory.py`, `python/peak_predictor.py`, `python/analytics_engine.py`, `python/alert_sentinel.py`, `python/web_server.py`, `static/app.js`, `static/index.html`):**
  - Thawed `fetch_stocks.ImmutableDict` / `ImmutableList` snapshots inside `load_live_analytics_context()`, `predict_daily_peak()`, `format_gex_engine_response()`, `format_strategy_engine_response()`, `AlertSentinel`, and `/api/analytics/peak/{ticker}` so `isinstance(..., dict)` checks never drop live price, open/prev-close anchor, or Fib telemetry.
  - Added bounded 4s auto-refresh polling (up to 8 attempts) inside `openExecutionPlanModal` when opened before the initial market tick populates, and automatic `/api/analytics` re-sync on `pollData()` ticks when positions gain live prices so the sidebar `Position Trim & Execution` never stays stuck on `awaiting live price` (`app.js?v=18.93`).
- **Protocol 06 Out-of-Sample Rule-Delta Gate (`python/colab_workers/walk_forward_worker.py`, `python/colab_calibration.py`):**
  - Tightened `rule_deltas_improve_baseline()` so `proposed_rule_deltas` are emitted/surfaced only when candidate OOS Sharpe exceeds baseline, Max Drawdown does not worsen by >1.0%, and stability `>= 0.5`; non-improving cached deltas are suppressed on load.
- **Retry-Failed-Only Pipeline, Pre-Market Completeness & Inline Watchlist Toggle (`python/colab_jobs.py`, `python/fetch_stocks.py`, `python/web_server.py`, `static/app.js`, `static/index.html`, `static/styles.css`):**
  - **Retry Failed Only:** Banner **↻ Retry Failed** now sends `retry_failed_only: true` to `/api/colab/jobs/run_all`, keeping previously succeeded Colab jobs & cached artifacts intact and re-running only failed steps.
  - **Pre-Market Intraday Chart, VWAP & GEX:** Fixed missing `import asyncio` in `python/fetch_stocks.py` for `/api/intraday/{symbol}`, added Yahoo v8 chart JSON fallback with timestamp dedupe/sorting, enabled pre-market price-weighted VWAP when Yahoo reports zero volume bars (`FALLBACK_VWAP_PREMARKET_TWAP`), substituted median expiry IV for pre-market `impliedVolatility <= 0.05` placeholders in `_acquire_options_gex_raw()`, and surfaced Colab multi-expiry GEX fallback / 4-decimal formatting in `renderRowUnsafe()`.
  - **Inline Modal Watch Button:** Placed **`+ Watch` / `✓ Watching`** directly beside each ticker in `#scout-rankings-table` (`styles.css?v=18.83`, `app.js?v=18.91`), live-synced with Watchlist state.
- **Unified Colab Sector Themes & Top Recommendations Modal (`python/colab_workers/quant_scout_worker.py`, `python/colab_calibration.py`, `python/colab_jobs.py`, `python/web_server.py`, `static/index.html`, `static/styles.css`, `static/app.js`):**
  - Routed **Discovery → Sector Themes** (`POST /api/ai_scout`) through Colab Stock Finder (`quant_scout` with `options.sectors` and `options.max_rsi`), with automatic local fallback when offline.
  - Added canonical sector tagging (`infer_sector_for_ticker`, S&P 500 GICS parsing + parent sector matching), `rsi_14` scoring, and Top-50 default candidate depth; auto-enriches existing cached artifacts on load.
  - Added **📊 Top 20+ Table** (`#scout-rankings-modal-overlay`) showing top-to-bottom Colab rankings, detailed performance/liquidity/RSI/PEAD columns, Colab cluster & notes, sector filter, show-count selector (`10`/`20`/`30`/`50`/`All`), sorting, search, `+ Watch`, and quick chart buttons (`styles.css?v=18.82`, `app.js?v=18.90`).
- **Stock Finder Equity-Only Filter (`python/colab_workers/quant_scout_worker.py`, `python/colab_calibration.py`):**
  - Excluded volatility products (`VIXY`, `^VIX`, `UVXY`, etc.), market indices (`^GSPC`, etc.), macro/bond/currency/commodity ETFs (`UUP`, `IEF`, `TLT`, `GLD`), and broad/sector ETFs (`SPY`, `QQQ`, `XLV`) from Colab Stock Finder (`quant_scout`) screening and persisted artifact loading.
- **Headless Google Colab CLI Mode (`mode="cli"`, `python/colab_mcp_client.py`, `python/colab_jobs.py`, `static/app.js`):**
  - Added `mode="cli"` powered by `google-colab-cli` (`colab run --config <temp> --timeout <sec> [--gpu T4|L4]`), auto-selected as the default when `colab` is installed (`COLAB_CLI_PATH`, `COLAB_CLI_AUTH`). Eliminates browser-tab handshakes and self-terminates each ephemeral VM cleanly; strictly allowlists `CPU`/`T4`/`L4` to prevent silent A100 fallback.
  - Updated `ColabMCPClient._wrap_script()` via `ast.parse` so `GEM_JOB_INPUTS` is injected *after* module docstrings and `from __future__ import annotations` lines.
  - Updated `PersistentColabSession` to tear down and reset if a `stdio` browser handshake times out at 60s, and updated the transport pill to `Colab: Ready (cli)`.
- **Persistent Colab Session — Connect Once per Server Run (`python/colab_mcp_client.py`, `python/colab_jobs.py`, `static/app.js`):**
  - Added `PersistentColabSession` holding one `colab-mcp` stdio session on a dedicated background event loop; pipelines, retries, and single jobs reuse the same linked Colab browser tab (`COLAB_MCP_PERSISTENT_SESSION`, default on). Crashed or timed-out sessions reset and restart lazily.
  - `/api/colab/status` now reports `"session"` (`alive`, `browser_linked`); the MCP pill shows **Colab linked ✓**.
- **Startup Auto-Run Now Opt-In (`COLAB_AUTO_RUN_ON_STARTUP`, default `0`):** No surprise browser tab or 60s countdown at boot; run via **▶ Refresh All Cloud Insights** or set `1`.
- **Google Colab MCP Handshake & Root-Cause Diagnostics (`python/colab_mcp_client.py`, `python/colab_jobs.py`):**
  - Implemented `open_colab_browser_connection` handshake inside `ColabMCPClient._run_on_session()` so `googlecolab/colab-mcp` automatically opens the browser bridge tab and unlocks execution tools cleanly.
  - Fixed `mcp==2.3.0` `Tool.input_schema` attribute compatibility via `_tool_input_schema()`.
  - Added recursive `unwrap_exception_message()` so `ExceptionGroup` / `TaskGroup` errors surface concrete root-cause guidance instead of opaque TaskGroup strings.
  - Added `execute_scripts_batch_sync()` so multi-job pipelines share one Colab browser connection session instead of spawning four tabs, plus an in-process `python/colab_hook/sitecustomize.py` `webbrowser` hook (loaded via `PYTHONPATH`) capturing ephemeral `colab.research.google.com` proxy URLs instantly — avoiding nested `BROWSER` subprocesses that stall inside the Windows MCP stdio Job Object.
- **Cloud Research Connect, Error & Retry Banner (`static/index.html`, `static/styles.css`, `static/app.js`):**
  - Added allowlisted **🔗 Open Google Colab to Connect** banner link (`#colab-connect-link`), red/amber `.is-failed` / `.is-partial` visual states, inline `#colab-pipeline-error-detail` messages, `↻ Retry` (`#colab-banner-retry-btn`), and `×` dismiss (`#colab-banner-dismiss-btn`).
- **User Documentation Parity Agent & Gate (`docs/agents/documentation-agent.md`, `docs/agents/roles.json`, `docs/USER_GUIDE.md`, `scripts/stage_gate.py`):**
  - Expanded `documentation-subagent` to own plain-English user docs (`README.md`, `CHANGELOG.md`, `docs/USER_GUIDE.md`).
  - Added `docs/USER_GUIDE.md` trader handbook and automated `check_user_docs_parity()` in `scripts/stage_gate.py`.

---

## [v19.0] — Startup Colab Auto-Pipeline & Plain-English "Inform & Suggest" UX (`1e8d0a7`)

### Added
- **Startup Auto-Pipeline (`python/colab_jobs.py`, `python/web_server.py`):** Added `ColabJobManager.run_pipeline()`, `maybe_start_startup_pipeline()`, `COLAB_AUTO_RUN_ON_STARTUP`, `POST /api/colab/jobs/run_all`, and live `"pipeline"` progress in `/api/colab/status`.
- **Today's Brief & Suggested Next Steps (`#action-brief-card`):** Added prioritized 1-click guidance card summarizing Risk Alerts, Macro Shields, SEC Filing Risks, Stretched Peaks, and Stock Finder ideas.
- **Simple / Pro (14) Table Toggle & Plain-English Labels:** Added `.view-simple` toggle, `.signal-plain-pill` verdicts, inline `uv` setup box, and `.inline-feedback.active` visibility fix.

---

## [v18.9] — UI Streamlining & Standalone Changelog (`ef67235`)

### Added
- **`CHANGELOG.md`:** Extracted project version history out of `README.md` into a standalone chronological changelog.
- **Unified Sidebar Navigation (`static/index.html`, `static/styles.css`, `static/app.js`):**
  - **Watchlist (`#watchlist-content`):** Relocated Watchlist Rescan (`#scan-watchlist-btn`, `#scan-watchlist-status`) directly beneath the watchlist ticker manager inside `.watchlist-rescan-row`.
  - **`🔭 Discovery` (`#scout-content`):** Consolidated quantitative screening and sector scouting into a single card with a 2-tab segmented switcher: **Quant Screen (500+)** (default, `#colab-run-quant-scout-btn`, `#colab-scout-job-status`, `#colab-quant-scout-panel`) and **Sector AI** (`#scout-categories-container`, `#run-ai-scout-btn`).
  - **`📊 Quant Lab` (`#analytics-quant-content`):** Consolidated live quantitative analytics and Colab MCP GPU workflows into a single card with a 2-tab segmented switcher: **Live Quant** (default, `#analytics-quant-panel`, `#refresh-analytics-btn`) and **Colab MCP Lab** (Vol Surface, SEC NLP + optional L4 7B toggle, Walk-Forward Backtest, Protocol 06 Read-Only Evidence Pack, and collapsible `<details>` Offline Colab Calibration JSON controls).
  - **`⚙️ Admin` (`#admin-content`):** Slimmed down strictly to destructive Decision Log maintenance (`#clear-log-btn`).
- **Tests (`tests/js/dashboard_load.test.js`):** Added JSDOM checks covering Watchlist Rescan placement, Discovery & Quant Lab tab switching (`aria-selected` and `.hidden` state), and slim Admin card boundaries.

### Changed
- **Documentation & Governance Parity:** Streamlined `README.md` (~300 lines), refreshed `docs/governance/project-state.md` to match current `main` baseline, and recorded Colab MCP zero-secret egress / security scanner pitfalls in `.agents/AGENTS.md`.
- **Static Cache Busting (`static/index.html`):** Bumped `styles.css?v=18.78` and `app.js?v=18.84`.

---

## [v18.4] — Colab MCP Walk-Forward Backtester, Read-Only Evidence & Council Signals (Stage M4 — `a99a257`)

### Added
- **Worker #2 (`python/colab_workers/walk_forward_backtester.py`):** Implemented GPU/vectorized out-of-sample walk-forward parameter evaluation emitting Schema v2.0 `backtest_evidence` artifacts with OOS Sharpe, drawdown, stability scores, and proposed parameter deltas.
- **Read-Only Council Tool (`python/tools.py`, `python/agent_factory.py`):** Added strictly read-only `read_colab_quant_signals()` tool returning freshest Vol Surface, Quant Scout, SEC NLP, and Backtest Evidence summaries (with explicit staleness annotations) to Council prompts.
- **Protocol 06 Evidence Pack UI (`static/index.html`, `static/app.js`, `static/styles.css`):** Added read-only Protocol 06 evidence summary card with `📋 Copy Proposal` clipboard export; strictly never mutates `gem_trading_rules/rules.md`.

---

## [v18.3] — Zero-Token GPU SEC/Earnings NLP Worker & Dashboard Badges (Stage M3 — `3f2b41f`)

### Added
- **Worker #3 (`python/colab_workers/sec_nlp_analyzer.py`):** Added Colab worker scoring SEC filings and dilution risk (`dilution_risk_score`, `catalyst_sentiment`, `offering_overhang_flag`, `going_concern_flag`) with FinBERT and opt-in L4 7B 4-bit refinement (`use_llm`).
- **SEC & Analytics Enrichment (`python/sec_edgar.py`, `python/analytics_engine.py`):** Integrated persisted `colab_sec_nlp` artifacts cleanly into ticker/analytics payloads without blocking loopback polling.
- **UI Badges (`static/app.js`, `static/styles.css`):** Added escaped `.sec-nlp-badge` indicators with stale/risk styling and `Use L4 7B LLM for SEC NLP` toggle.

---

## [v18.2] — Multi-Expiry Vol Surface & 500+ Ticker Quant Scout Workers (Stage M2 — `fb9e048`)

### Added
- **Worker #4 (`python/colab_workers/vol_surface_greeks.py`):** Computes multi-expiry implied volatility surfaces, 2nd-order Greeks (Vanna/Charm), and dealer flow regime tags (`VANNA_TAILWIND`, `CHARM_PIN`).
- **Worker #5 (`python/colab_workers/quant_scout_screener.py`):** Screens a 500+ ticker quantitative universe on Colab compute and returns ranked breakout/momentum candidates (`quant_scout`).
- **UI & Analytics Wiring:** Enriched `python/analytics_engine.py` with Vol Surface regime badges (`V+`/`V-`) and added XSS-safe Quant Scout candidate rows with one-click `+ Watch` watchlist promotion.

---

## [v18.1] — Dual-Mode Google Colab MCP Client & Async Job Runner (Stage M1 — `895e253`)

### Added
- **Dual-Mode MCP Client (`python/colab_mcp_client.py`):** Added `mcp==2.3.0` client supporting local stdio (`uvx googlecolab/colab-mcp`), hosted HTTP (`https://colaboratory.googleapis.com/mcp` with `COLAB_MCP_BEARER_TOKEN`), and strict stdout JSON sentinel parsing (`<<<GEM_COLAB_JSON_START>>>` .. `<<<GEM_COLAB_JSON_END>>>`).
- **Single-Flight Job Runner (`python/colab_jobs.py`):** Added background async job orchestration enforcing zero-secret outbound bundle generation (`export_colab_bundle`), single-flight concurrency locks, and fail-closed schema validation (`python/colab_calibration.py`).
- **FastAPI Endpoints (`python/web_server.py`):** Added `/api/colab/status`, `/api/colab/jobs/{job_type}`, `/api/colab/jobs/{job_id}`, `/api/colab/artifacts/{artifact_type}`, and `/api/colab/artifacts/{artifact_type}/import`.

---

## [v17.5] — Protocol 06 Consolidation & Architecture Overhaul Stages A–D (`a048e6f` – `1f7d48c`)

### Changed
- **Protocol 06 Class A/B Consolidation (`1f7d48c`):** Audited and consolidated overlapping Council directives across `gem_trading_rules/rules.md` and `engine_instructions/*.md` under explicit Human Owner sign-off, improving prompt budget compliance under the 90 KB `agy.exe` stdin ceiling.
- **Stage D + Offline Colab Calibration (`46027a6`):** Added schema-validated offline Colab JSON calibration export/import (`/api/calibration/export`, `/api/calibration/import`, `/api/calibration/status`) and split monolithic helpers cleanly into focused modules.
- **Stage C (`e184d96`):** Unified CSS design tokens across `static/styles.css` and `static/modern_ui.css`, removed inline `<style>`/`<script>` blocks from `static/index.html`, and added table live ticker filter (`/`), per-section sorting, compact density mode, and keyboard shortcuts (`t`, `c`, `Esc`).
- **Stage B (`8f409bb`):** Modernized `python/agent_factory.py` and `python/tool_dispatcher.py` for parallel read-tool dispatch, bounded market data caching (`python/fetch_stocks.py`), and atomic I/O (`python/atomic_io.py`).
- **Stage A (`a048e6f`):** Resolved P0 prompt token bloat, duplicate daemon/TTL bugs, Command Strip EUR cash hydration (`#cash-input-eur`), FX-missing portfolio draft guards, and watchlist save feedback regressions.

---

## Historical Summary (Pre-v17)

- **v11.55–v16.x — Deterministic Quant Engines, Alerts, Review & Governance Hardening:**
  - Transitioned runtime execution to the local **Antigravity App Agent (`agy.exe`)** runtime (`python/agent_framework.py`), decoupling external paid cloud fallbacks while retaining optional free-tier Sentinel polling (`python/alert_sentinel.py`).
  - Added SQLite + `PersistenceService` (`python/persistence/`, `python/database/`) with strict `Decimal` (28-digit) accounting contracts, monotonic schema revisions, deterministic SSoT projection into `context/ssot.json`, and HTTP 422 validation guards (`shares > 0, wac == 0`).
  - Implemented deterministic local engines: `python/analytics_engine.py`, `python/peak_predictor.py` (60-day intraday peak timing & exhaustion zones), `python/sec_edgar.py` (72h dilution/shelf filing radar), `python/macro_calendar.py` (`ENH_259` pre-event shield), `python/merton_optimizer.py`, `python/decision_backtester.py`, and `python/alert_monitor.py`.
  - Added owner-gated proposal workflows (`python/portfolio_proposals.py`, `python/improvement_proposals.py`) and read-only `/api/review` log auditing (`scripts/backfill_decision_log.py`).
  - Established `.agents/` governance framework (Protocols 01–06), role manifests (`docs/agents/roles.json` + `scripts/sync_agent_manifests.py`), security scanner (`scripts/audit_security.py`), executable gate (`scripts/stage_gate.py`), and Stop hook verification (`scripts/hook_stop_verify.py`).
- **v11.0–v11.54 — Foundation & TradingView Charting Suite:**
  - Built FastAPI dashboard (`python/web_server.py`) and dual-coordinator market daemon (`python/fetch_stocks.py`) with 1-minute TradingView Lightweight Charts (24h extended hours, EMA 9/30/200 warmup, VWAP envelope bands), Fibonacci expansion & ATR peak targets, Wilder RSI-9/14, MACD, Bollinger %B, rVol, GEX modeling, and legislative rule registries (`MANDATE_*` / `ENH_*`).
