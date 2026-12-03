# Quant Terminal Invariants (`quant-terminal/**`)

A modified fork of Quant Terminal (Lewis Jackson, MIT): a zero-dependency Node 18+ charting app on `http://localhost:3777`, opened from the dashboard by `python/chart_terminal.py`.

- `quant-terminal/data/` (saved charts, alerts, paper account, API keys) and `public/vendor/` are never edited by agents. Never read or print `data/feeds.json`.
- Keep `LICENSE`, `NOTICE` and `public/vendor/*.LICENSE`. Keep edits to upstream files small so updates merge cleanly.
- Loopback only. Keep the `allowed()` host check and the `x-qt` header check on every non-GET route.
- Node built-ins only: no dependencies, `npm install`, CDN scripts or inline scripts. Escape inserted text with `esc()`.
- Outbound requests go only to hosts reviewed in `scripts/audit_terminal.mjs`. A new host is an Owner decision.
- Never add a path that places real-money orders, and never let paper trades change real holdings. Holdings are read-only here (`lib/holdings.js`) and are not saved. "To dashboard" only fills in the dashboard's trade form; the Owner records it there.
- Indicator formulas (`public/lib/`) change only with Owner sign-off and a passing `test/reference.test.js`.
- Tests use `node:test`. The stage gate runs the offline suites and `scripts/audit_terminal.mjs` when these files change; never run `test/live.test.js` there.
- Upstream update (Owner request only): commit the new release on top of tag `quant-terminal-upstream-v1.0.0`, tag it, then `git subtree merge --prefix=quant-terminal <new tag>`.
