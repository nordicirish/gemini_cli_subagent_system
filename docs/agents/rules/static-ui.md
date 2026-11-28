# Dashboard UI Invariants (`static/**`)

- Any edit to `static/app.js`, `static/modern_ui.js`, `static/portfolio.js`, `static/styles.css`, or `static/modern_ui.css` must bump that file's `?v=` query parameter in `static/index.html`.
- `#data-table` column changes must update `<thead>`, `renderRow()`, fallback placeholder rows, and every `colspan` together (14 columns today, including `rVol`).
- `calculate_rvol()` emits `1.0` for NO DATA placeholder rows (`volume == 0`); gate `rVol` display on `volume > 0`.
- Client draft portfolio rows (`data-draft="true"`) must not be overwritten by `/api/basket` background polling.
- `marked` and `dompurify` CDN versions in `static/index.html` must match `package.json` `devDependencies` (`tests/test_chat_sanitizer.py`); load `purify.min.js` before `modern_ui.js`.
- Vanilla JS/CSS only — no frameworks or new CDN dependencies without Owner approval.
- User-visible feature changes require plain-English updates to `docs/USER_GUIDE.md`, `README.md`, and `CHANGELOG.md`.
