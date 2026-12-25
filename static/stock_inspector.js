// Stock Details & Stock Inspector Modal: single owner of the Stock Inspector metric strip,
// half-hour intraday rhythm cache, SEC filing-risk dismissal/restore actions, and Quant Terminal
// chart-link modal.
// Loaded after portfolio.js and before app.js so all functions and _chartInspectorSym are
// defined before app.js init() or table refresh runs.
//
// Uses from app.js / execution_ticket.js / positions_analytics.js / modern_ui.js at runtime:
// latestTickersMap, _displayGexFor, _plainSignalFor, _priceFreshnessMeta, _escAlertHtml,
// _aiFilingRead, gemPrompt, gemNotice, openModal, closeModal, setWorkspaceView,
// openExecutionPlanModal, renderQuantAnalyticsPanel, _lastQuantAnalytics, _lastBacktestSummary,
// _lastAnalyticsError, _lastAnalyticsLiveFetchMs, window.chatUI.

const API_BASE_INSPECTOR = '/api';
let _chartInspectorSym = ''; // ticker shown in the stock details panel

function _siEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// ─── Stock Inspector strip ───
// Shows every live metric for the clicked ticker with plain-English hints, so Simple-mode users
// get the full 14-column picture in one click. Values come from latestTickersMap (same data as
// the table); missing values show "—".
function _renderChartInspector(symbol) {
    const el = document.getElementById('chart-inspector-strip');
    if (!el) return;
    const sym = String(symbol || '').trim().toUpperCase();
    _chartInspectorSym = sym;
    const row = (latestTickersMap && latestTickersMap[sym]) || null;
    const num = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const price = num(row && row.price);
    const day = num(row && row.session_change_pct);
    const vwapRaw = num(row && row.vwap);
    const vwap = vwapRaw !== null && vwapRaw > 0 ? vwapRaw : null;
    const volume = num(row && row.volume);
    const rvol = volume !== null && volume > 0 ? num(row && row.rvol) : null;
    const rsi = num(row && row.rsi);
    const atr = num(row && row.atr_percent);
    const score = num(row && row.score);
    const gexInfo = row ? _displayGexFor(row) : { value: null, fromColab: false, unit: 'ratio' };
    const gex = gexInfo.value;
    const vs = (_lastQuantAnalytics && _lastQuantAnalytics.colab_vol_surface && _lastQuantAnalytics.colab_vol_surface.tickers)
        ? _lastQuantAnalytics.colab_vol_surface.tickers[sym] : null;
    const gammaFlip = num(row && row.gamma_flip_price) ?? num(vs && vs.gamma_flip_multi_expiry);
    const gexFlipSub = gammaFlip !== null && gammaFlip > 0 ? ` <span class="inspector-sub">Flip $${gammaFlip.toFixed(2)}</span>` : '';
    const gexText = gex === null
        ? '—'
        : `${gex > 0 ? '+' : ''}${Math.abs(gex) < 0.001 && gex !== 0 ? gex.toFixed(4) : gex.toFixed(3)}${gexInfo.fromColab ? 'M <span class="inspector-sub">Colab $M</span>' : ' <span class="inspector-sub">ratio</span>'}${gexFlipSub}`;
    const gexHint = gexInfo.fromColab
        ? 'Options dealer gamma (Colab multi-expiry fallback in $M per 1% move — different unit from live volume-normalized ratio)'
        : 'Options dealer gamma (live volume-normalized ratio): positive tends to calm swings, negative tends to amplify them';
    const sig = _plainSignalFor(row || {});
    const sigDrivers = [];
    if (price !== null && vwap !== null) sigDrivers.push(`VWAP ${price >= vwap ? 'above' : 'below'}`);
    if (rvol !== null) sigDrivers.push(`rVol ${rvol.toFixed(2)}x`);
    if (rsi !== null) sigDrivers.push(`RSI ${rsi.toFixed(0)}`);
    if (gex !== null) sigDrivers.push(`GEX ${gex >= 0 ? '+' : '−'}`);
    if (row && row.note) sigDrivers.push(String(row.note));
    const sigHint = `GEM combined setup score (−6 to +6)${sigDrivers.length ? ` · Drivers: ${sigDrivers.join(', ')}` : ''}`;
    const signed = (v, d = 2) => (v === null ? '—' : `${v > 0 ? '▲ +' : v < 0 ? '▼ ' : ''}${v.toFixed(d)}%`);
    const metric = (label, value, hint, cls = '') =>
        `<div class="inspector-metric" title="${_siEscHtml(hint)}"><dt>${label}</dt><dd class="${cls}">${value}</dd></div>`;

    const vwapSide = price !== null && vwap !== null ? (price >= vwap ? 'above' : 'below') : null;
    const freshMeta = _priceFreshnessMeta(row);
    const priceDisplay = price === null ? '—' : `$${price.toFixed(2)}${freshMeta.tagHtml}`;
    const priceHint = freshMeta.title ? `Latest share price in USD · ${freshMeta.title}` : 'Latest share price in USD';
    const metrics = [
        metric('Price', priceDisplay, priceHint),
        metric('Day %', signed(day), 'Change during today\'s session', day === null ? '' : (day >= 0 ? 'text-green' : 'text-red')),
        metric('VWAP', vwap === null ? '—' : `$${vwap.toFixed(2)}${vwapSide ? ` <span class="inspector-sub">${vwapSide}</span>` : ''}`,
            'Volume-weighted average price today: above = buyers in control, below = sellers in control',
            vwapSide === 'above' ? 'text-green' : (vwapSide === 'below' ? 'text-red' : '')),
        metric('rVol', rvol === null ? '—' : `${rvol.toFixed(2)}x`, 'Volume vs a normal day at this time: above 1.5x is unusual interest'),
        metric('RSI', rsi === null ? '—' : `${rsi.toFixed(1)}${rsi >= 70 ? ' <span class="inspector-sub">stretched</span>' : (rsi <= 30 ? ' <span class="inspector-sub">oversold</span>' : '')}`,
            'Momentum 0–100: above 70 stretched, below 30 oversold'),
        metric('ATR %', atr === null ? '—' : `${atr.toFixed(2)}%`, 'Typical daily swing — higher means wider stops'),
        metric('Dealer (GEX)', gexText, gexHint),
        metric('Signal', `${_siEscHtml(sig.text)}${score === null ? '' : ` <span class="inspector-sub">${score > 0 ? '+' : ''}${score}</span>`}`,
            sigHint),
    ].join('');

    const safeSym = _siEscHtml(sym);
    const secInfo = _lastQuantAnalytics && _lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.tickers
        ? _lastQuantAnalytics.colab_sec_nlp.tickers[sym] : null;
    const aiRead = _aiFilingRead(secInfo);
    const aiNote = aiRead
        ? `<p class="inspector-ai-note${aiRead.disagree ? ' disagree' : ''}" title="${_siEscHtml(aiRead.text)}">`
            + `<strong>AI filing read (advisory):</strong> ${_siEscHtml(aiRead.summary)}`
            + (aiRead.disagree ? ' <span class="inspector-sub">· models disagree — read the filing</span>' : '')
            + '</p>'
        : '';
    const filingNote = _filingRiskInspectorHtml(sym, secInfo);
    el.innerHTML = `
        <dl class="inspector-metrics">${metrics}</dl>${aiNote}${filingNote}
        <p class="inspector-rhythm" data-rhythm-ticker="${safeSym}">${_rhythmCache[sym] ? _rhythmInspectorHtml(sym, _rhythmCache[sym].data) : '<span class="inspector-sub">Half-hour rhythm: loading…</span>'}</p>
        <div class="inspector-actions">
            <button type="button" class="chart-copy-btn" data-inspector-action="alert" data-ticker="${safeSym}"
                title="Set a price alert for ${safeSym} (opens the Alerts view pre-filled)">🔔 Set alert</button>
            <button type="button" class="chart-copy-btn" data-inspector-action="council" data-ticker="${safeSym}"
                title="Ask the AI Council about ${safeSym}">💬 Ask Council</button>
        </div>`;
    _loadInspectorRhythm(sym);
}

// Half-hour rhythm (60d of 5-minute bars, /api/analytics/peak): only statistically consistent slots are named.
const _rhythmCache = {};
const _RHYTHM_TTL_MS = 10 * 60 * 1000;

function _rhythmInspectorHtml(sym, rhythm) {
    const safeSym = _siEscHtml(sym);
    if (!rhythm || typeof rhythm !== 'object') {
        return '<span class="inspector-sub">Half-hour rhythm: unavailable.</span>';
    }
    const sessions = Number(rhythm.sessions || 0);
    const minSessions = Number(rhythm.min_sessions || 30);
    const tip = `Average move in each half-hour of the regular session over the last ${sessions} trading days. `
        + `A time slot is named only if it moved the same way consistently enough to pass a strict test (|t| ≥ ${Number(rhythm.t_threshold || 2.9)} across all 13 slots). `
        + 'Includes whole-market moves; a pattern can stop working.';
    if (!rhythm.enough_history) {
        return `<span title="${_siEscHtml(tip)}"><strong>Half-hour rhythm:</strong> not enough history yet (${sessions} of ${minSessions} days).</span>`;
    }
    const consistent = Array.isArray(rhythm.consistent_slots) ? rhythm.consistent_slots : [];
    if (!consistent.length) {
        return `<span title="${_siEscHtml(tip)}"><strong>Half-hour rhythm (${sessions}d):</strong> no reliable time-of-day pattern for ${safeSym}. `
            + 'Moves at set times (e.g. 10:00 or 11:30) are not consistent enough to plan around.</span>';
    }
    const parts = consistent.map((x) => {
        const avg = Number(x.avg_return_pct || 0);
        const dir = avg < 0 ? 'fall' : 'rise';
        const share = avg < 0 ? Number(x.pct_down_days || 0) : 100 - Number(x.pct_down_days || 0);
        return `tends to ${dir} ${_siEscHtml(String(x.slot || '').replace('-', '–'))} ET `
            + `(avg ${avg > 0 ? '+' : ''}${avg.toFixed(2)}%, ${share.toFixed(0)}% of days)`;
    });
    return `<span title="${_siEscHtml(tip)}"><strong>Half-hour rhythm (${sessions}d):</strong> ${safeSym} ${parts.join('; ')}.</span>`;
}

async function _loadInspectorRhythm(sym) {
    const key = String(sym || '').toUpperCase();
    if (!key) return;
    const hit = _rhythmCache[key];
    if (hit && (Date.now() - hit.at) < _RHYTHM_TTL_MS) return;
    let rhythm = null;
    try {
        const res = await fetch(`${API_BASE_INSPECTOR}/analytics/peak/${encodeURIComponent(key)}`);
        if (res && res.ok) {
            const body = await res.json();
            rhythm = body && body.profile && body.profile.intraday_rhythm ? body.profile.intraday_rhythm : null;
        }
    } catch (_) {
        rhythm = null;
    }
    _rhythmCache[key] = { at: Date.now(), data: rhythm };
    const escKey = (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') ? CSS.escape(key) : key.replace(/["\\]/g, '\\$&');
    document.querySelectorAll(`.inspector-rhythm[data-rhythm-ticker="${escKey}"]`).forEach((node) => {
        node.innerHTML = _rhythmInspectorHtml(key, rhythm);
    });
}

// Trim ragged mid-word snippet fragments on word boundaries for cleaner display (F-14).
function _cleanFilingSnippet(raw) {
    let s = String(raw || '').replace(/\s+/g, ' ').trim();
    if (!s) return '';
    let prefix = '';
    const formMatch = s.match(/^(\[[^\]]+\]\s*)/);
    if (formMatch) {
        prefix = formMatch[1];
        s = s.slice(prefix.length).trim();
    }
    if (s && /^[a-z]/.test(s)) {
        const sp = s.indexOf(' ');
        if (sp > 0 && sp < s.length - 12) s = '…' + s.slice(sp + 1);
    }
    if (s.length > 20 && /[a-zA-Z0-9]$/.test(s) && !/[.!?…)]$/.test(s)) {
        const lastSp = s.lastIndexOf(' ');
        if (lastSp > 12) s = s.slice(0, lastSp) + '…';
    }
    return prefix + s;
}

// Filing-risk review row in the Stock Inspector: dismiss an out-of-context flag (reason required) or restore it.
function _filingRiskInspectorHtml(sym, info) {
    if (!info || typeof info !== 'object') return '';
    const safeSym = _siEscHtml(sym);
    const score = Number(info.dilution_risk_score || 0);
    const dismissal = info.owner_dismissal && typeof info.owner_dismissal === 'object' ? info.owner_dismissal : null;
    const liveSec = (typeof secDilutionCache === 'object' && secDilutionCache) ? secDilutionCache[sym] : null;
    const filingDate = info.latest_filing_date || (liveSec && liveSec.filing_date) || null;
    const dateTxt = filingDate ? ` · Filed ${_siEscHtml(String(filingDate))}` : '';
    const rawUrl = liveSec && typeof liveSec.url === 'string' ? liveSec.url.trim() : '';
    const edgarUrl = /^https:\/\/(www\.)?sec\.gov\//i.test(rawUrl)
        ? rawUrl
        : `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${encodeURIComponent(sym)}&type=&dateb=&owner=include&count=40`;
    const edgarLink = `<a class="inspector-edgar-link" href="${_siEscHtml(edgarUrl)}" target="_blank" rel="noopener noreferrer" title="Open SEC EDGAR filings for ${safeSym}">SEC EDGAR ↗</a>`;
    const snippets = Array.isArray(info.evidence_snippets) ? info.evidence_snippets.slice(0, 2) : [];
    const cleanedSnips = snippets.map(_cleanFilingSnippet).filter(Boolean);
    const evidence = cleanedSnips.length
        ? `<span class="inspector-sub">Evidence: ${cleanedSnips.map((x) => _siEscHtml(x)).join(' · ')}</span>`
        : '';
    if (dismissal) {
        return `<p class="inspector-filing-note is-dismissed"><strong>Filing risk ${score.toFixed(0)} — dismissed by you${dateTxt}:</strong> `
            + `${_siEscHtml(String(dismissal.reason || ''))} ${edgarLink} `
            + `<button type="button" class="chart-copy-btn" data-inspector-action="filing-restore" data-ticker="${safeSym}"`
            + ` title="Show this filing risk again">↺ Restore</button></p>`;
    }
    if (score < 30 && !info.offering_overhang_flag && !info.going_concern_flag) return '';
    return `<p class="inspector-filing-note"><strong>Filing risk ${score.toFixed(0)}/100${dateTxt}.</strong> ${evidence} ${edgarLink} `
        + `<button type="button" class="chart-copy-btn" data-inspector-action="filing-dismiss" data-ticker="${safeSym}"`
        + ` title="Hide this flag if it is out of context (e.g. a completed acquisition). It stays dismissed across re-scans of the same filings and returns automatically when a new SEC filing appears.">✕ Dismiss</button></p>`;
}

async function _filingRiskDismissAction(action, ticker) {
    const url = `${API_BASE_INSPECTOR}/sec_risk/${encodeURIComponent(ticker)}/dismiss`;
    try {
        let res;
        if (action === 'filing-dismiss') {
            const reason = await gemPrompt(
                `Why is ${ticker}'s filing risk out of context?`,
                {
                    placeholder: 'e.g. acquisition already completed',
                    confirmLabel: 'Dismiss risk',
                    required: true,
                    requiredMessage: 'A reason is required to dismiss a filing risk.',
                }
            );
            if (reason === null) return;
            res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: reason.trim() }) });
        } else {
            res = await fetch(url, { method: 'DELETE' });
        }
        if (!res.ok) {
            const body = await res.json().catch(() => ({}));
            await gemNotice(`Could not update filing risk: ${body.detail || res.status}`);
            return;
        }
        const aRes = await fetch(`${API_BASE_INSPECTOR}/analytics`);
        if (aRes.ok) {
            _lastQuantAnalytics = await aRes.json();
            window._lastQuantAnalytics = _lastQuantAnalytics;
            _lastAnalyticsError = null;
            _lastAnalyticsLiveFetchMs = Date.now();
            renderQuantAnalyticsPanel(_lastQuantAnalytics, _lastBacktestSummary);
        }
        _renderChartInspector(ticker);
    } catch (err) {
        await gemNotice(`Could not update filing risk: ${err && err.message ? err.message : err}`);
    }
}

function _chartInspectorAction(action, sym) {
    const ticker = String(sym || '').toUpperCase();
    if (!ticker) return;
    if (action === 'filing-dismiss' || action === 'filing-restore') {
        _filingRiskDismissAction(action, ticker);
        return;
    }
    const row = latestTickersMap && latestTickersMap[ticker];
    closeStockDetails();
    if (action === 'alert') {
        setWorkspaceView('alerts');
        const tickerInput = document.getElementById('alert-ticker-input');
        const targetInput = document.getElementById('alert-target-input');
        const metricSel = document.getElementById('alert-metric-select');
        if (tickerInput) tickerInput.value = ticker;
        if (metricSel) metricSel.value = 'price';
        const px = row && Number(row.price);
        if (targetInput) {
            if (Number.isFinite(px) && px > 0) targetInput.value = px.toFixed(2);
            targetInput.focus();
        }
    } else if (action === 'council' && window.chatUI) {
        window.chatUI.show();
        const input = document.getElementById('chat-input');
        if (input) {
            input.value = `Give me a plain-English read on ${ticker}: trend, key levels to watch, and the main risk right now.`;
            input.focus();
        }
    }
}

function openStockDetails(symbol) {
    const overlay = document.getElementById('chart-modal-overlay');
    const tickerEl = document.getElementById('chart-modal-ticker');
    if (!overlay) return;
    _renderChartInspector(symbol);
    if (tickerEl) tickerEl.textContent = symbol;
    const charts = `open_charts.html?symbol=${encodeURIComponent(symbol)}`;
    document.getElementById('details-chart-link').href = charts;
    document.getElementById('details-fib-link').href = `${charts}&fib=1`;
    const execBtn = document.getElementById('chart-exec-plan-btn');
    const held = ((_lastQuantAnalytics && _lastQuantAnalytics.positions) || [])
        .some((p) => String(p.ticker || '').toUpperCase() === symbol.toUpperCase());
    execBtn.style.display = held ? 'inline-flex' : 'none';
    execBtn.onclick = () => {
        closeStockDetails();
        openExecutionPlanModal(symbol);
    };
    openModal(overlay);
}

function closeStockDetails() {
    _chartInspectorSym = '';
    const overlay = document.getElementById('chart-modal-overlay');
    if (overlay) closeModal(overlay);
}

(function _bindStockInspectorDom() {
    const dChartModalOverlay = document.getElementById('chart-modal-overlay');
    const dChartModalClose   = document.getElementById('chart-modal-close');


    if (dChartModalClose) {
        dChartModalClose.addEventListener('click', closeStockDetails);
    }
    if (dChartModalOverlay) {
        dChartModalOverlay.addEventListener('click', (e) => {
            if (e.target === dChartModalOverlay) closeStockDetails();
        });
    }
    // ESC closes it too (unless Execution Ticket is stacked above it)
    document.addEventListener('keydown', (e) => {
        const execOverlay = document.getElementById('execution-plan-modal-overlay');
        if (execOverlay && execOverlay.classList.contains('active')) return;
        if (e.key === 'Escape' && dChartModalOverlay && dChartModalOverlay.classList.contains('active')) {
            closeStockDetails();
        }
    });

    if (!window._gemInspectorBound) {
        window._gemInspectorBound = true;
        document.addEventListener('click', (e) => {
            const btn = e.target && e.target.closest ? e.target.closest('[data-inspector-action]') : null;
            if (!btn) return;
            _chartInspectorAction(btn.getAttribute('data-inspector-action'), btn.getAttribute('data-ticker'));
        });
    }
})();

window._renderChartInspector = _renderChartInspector;
window.openStockDetails = openStockDetails;
window.closeStockDetails = closeStockDetails;

window.StockInspector = Object.freeze({
    getActiveSymbol: () => _chartInspectorSym,
    renderInspector: _renderChartInspector,
    openStockDetails,
    closeStockDetails,
});
