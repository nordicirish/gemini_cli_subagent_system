// Colab News & Earnings Digest, Stock Finder & Cloud Research View: single owner of the
// News & Earnings Digest (Stock Finder digest lines, Today's Universe Catalysts, Research meta),
// Quant Scout Stock Finder table/filters/promotion, Cloud Research (Colab MCP) status/progress
// banner/auto-schedule, GPU Research artifact cards (Walk-Forward, Regime HMM, Tail Risk),
// and Colab job launchers.
// Loaded after portfolio.js (session-auth fetch wrapper) and before app.js so all functions and
// shared lexical bindings are defined before app.js runs init() or any polling callback.
//
// Uses from app.js, only inside functions/handlers that run after app.js has parsed:
// _escAlertHtml, _setNavBadge, _openWorkspace, showFeedback, renderActionBrief, renderWatchlist,
// fetchAnalyticsAndBacktest, setActiveView, _lastRenderState, _lastQuantAnalytics,
// _currentWatchlistSet.

const API_BASE_RESEARCH = '/api';

function _rdEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _rdSetClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) el.classList.add(cls);
    else el.classList.remove(cls);
}

let _lastQuantScoutCandidates = [];
let _lastQuantScoutMeta = { universe_size: 0, generated_at_utc: null, notes: '', stale: false };
let _lastColabStatus = null;
let _colabPipelinePollTimer = null;
let _colabBannerDismissedKey = null;

function _isSafeColabConnectUrl(url) {
    return /^https:\/\/(colab\.research\.google\.com|colab\.google\.com)\//i.test(String(url || '').trim());
}

async function fetchQuantScoutCandidates() {
    const staleEl = document.getElementById('colab-scout-stale-note');
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/artifacts/quant_scout`);
        if (!res.ok) return;
        const payload = await res.json();
        const data = payload && payload.data;
        const cands = data && Array.isArray(data.candidates) ? data.candidates : [];
        _lastQuantScoutCandidates = cands;
        if (typeof _setNavBadge === 'function') _setNavBadge('opportunities', cands.length, `${cands.length} stock idea${cands.length === 1 ? '' : 's'} ready`);
        _lastQuantScoutMeta = {
            universe_size: Number((data && data.universe_size) || 0),
            generated_at_utc: (data && data.generated_at_utc) || null,
            notes: String((data && data.notes) || ''),
            stale: Boolean(payload.freshness && payload.freshness.stale),
        };
        if (typeof renderActionBrief === 'function') renderActionBrief(typeof _lastRenderState !== 'undefined' ? _lastRenderState : null, typeof _lastQuantAnalytics !== 'undefined' ? _lastQuantAnalytics : null);
        if (staleEl) {
            staleEl.hidden = !Boolean(payload.loaded && cands.length && _lastQuantScoutMeta.stale);
        }
        renderScoutRankingsModal();
    } catch (_) {}
}

const _SCOUT_SECTOR_CHILDREN = {
    Technology: ['Technology', 'Semiconductors', 'AI & Data'],
    Healthcare: ['Healthcare', 'Biotech'],
    Industrials: ['Industrials', 'Aerospace & Defense'],
};

function _scoutSectorMatches(candidateSector, filterVal) {
    if (!filterVal || filterVal === 'ALL') return true;
    const cand = String(candidateSector || 'Other').trim();
    if (cand.toLowerCase() === String(filterVal).trim().toLowerCase()) return true;
    const children = _SCOUT_SECTOR_CHILDREN[filterVal];
    return Array.isArray(children) && children.some((c) => c.toLowerCase() === cand.toLowerCase());
}

// ─── Colab News & Earnings Digest (Stage 3): Stock Finder lines, Today's catalysts, Research meta ───
let _lastNewsDigest = null;
const NEWS_CATALYST_LABELS = {
    earnings: 'Earnings', guidance: 'Guidance', sec_filing: 'SEC filing', analyst: 'Analyst call',
    macro_sector: 'Macro / sector', product_contract: 'Product / contract', none: 'No clear catalyst',
};

function _digestEntry(sym) {
    const t = _lastNewsDigest && _lastNewsDigest.tickers;
    return t && Object.prototype.hasOwnProperty.call(t, sym) ? t[sym] : null;
}

function _sentimentPillHtml(val) {
    const n = Number(val);
    if (val === null || val === undefined || !Number.isFinite(n)) return '';
    const cls = n >= 0.15 ? 'pos' : (n <= -0.15 ? 'neg' : 'neu');
    const word = cls === 'pos' ? 'Positive' : (cls === 'neg' ? 'Negative' : 'Neutral');
    return `<span class="digest-sent-pill ${cls}" title="News sentiment ${n.toFixed(2)} (−1 to +1)">${word} ${n >= 0 ? '+' : ''}${n.toFixed(2)}</span>`;
}

function _newsDigestLineHtml(sym) {
    const e = _digestEntry(sym);
    if (!e) return '';
    const text = e.one_line_summary || e.top_headline;
    if (!text) return '';
    const sent = e.sentiment_score != null ? e.sentiment_score : e.finbert_sentiment;
    return `<div class="digest-line">${_sentimentPillHtml(sent)} <span>${_rdEscHtml(text)}</span></div>`;
}

async function fetchNewsDigest() {
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/artifacts/news_digest`);
        if (!res.ok) return;
        const payload = await res.json();
        if (!payload || !payload.data || typeof payload.data !== 'object') return;
        _lastNewsDigest = { ...payload.data, _stale: Boolean(payload.freshness && payload.freshness.stale) };
        renderScoutRankingsModal();
        renderUniverseCatalysts();
    } catch (_) {}
}

function _newsDigestIsFallback(digestObj) {
    if (!digestObj || typeof digestObj !== 'object') return false;
    const model = String(digestObj.model_used || '').toLowerCase();
    if (model.includes('fallback') || model.includes('lexicon')) return true;
    const tks = digestObj.tickers && typeof digestObj.tickers === 'object' ? Object.values(digestObj.tickers) : [];
    return tks.length > 0 && tks.every((e) => e && e.llm_reviewed === false);
}

function renderNewsDigestMeta(status) {
    const el = document.getElementById('colab-news-digest-meta');
    if (!el) return;
    if (!status || !status.loaded) {
        el.textContent = 'Headline summaries, sentiment and earnings tone for 500+ stocks.';
        el.className = 'colab-digest-meta';
        return;
    }
    const fr = status.freshness || {};
    const model = (_lastNewsDigest && _lastNewsDigest.model_used) || '';
    const isFb = _newsDigestIsFallback(_lastNewsDigest);
    // Age and freshness are on the card's badge.
    const source = isFb ? 'Lexicon/FinBERT fallback — no LLM' : model;
    el.textContent = `${Number(status.item_count || 0)} tickers${source ? ` · ${source}` : ''}`;
    el.className = `colab-digest-meta ${fr.stale ? 'is-stale' : 'is-fresh'}`;
}

function renderUniverseCatalysts() {
    const box = document.getElementById('universe-catalysts');
    const list = document.getElementById('universe-catalysts-list');
    const meta = document.getElementById('universe-catalysts-meta');
    if (!box || !list) return;
    const tickers = _lastNewsDigest && _lastNewsDigest.tickers ? _lastNewsDigest.tickers : null;
    if (!tickers) { box.hidden = true; return; }
    const _qa = typeof _lastQuantAnalytics !== 'undefined' ? _lastQuantAnalytics : null;
    const positions = (_qa && Array.isArray(_qa.positions)) ? _qa.positions : [];
    const held = new Set(positions.map((p) => String(p.ticker || '').toUpperCase()).filter(Boolean));
    const _wlSet = (typeof _currentWatchlistSet !== 'undefined' && _currentWatchlistSet instanceof Set) ? _currentWatchlistSet : null;
    const focus = new Set([...held, ...(_wlSet || [])]);
    const sentOf = (e) => Number(e.sentiment_score != null ? e.sentiment_score : e.finbert_sentiment) || 0;
    const rows = [...focus]
        .filter((sym) => tickers[sym] && (tickers[sym].one_line_summary || tickers[sym].top_headline))
        .map((sym) => ({ sym, e: tickers[sym], s: sentOf(tickers[sym]) }))
        .sort((a, b) => (Number(held.has(b.sym)) - Number(held.has(a.sym))) || (Math.abs(b.s) - Math.abs(a.s)) || a.sym.localeCompare(b.sym))
        .slice(0, 6);
    if (!rows.length) { box.hidden = true; return; }
    box.hidden = false;
    if (meta) {
        const gen = _lastNewsDigest.generated_at_utc ? String(_lastNewsDigest.generated_at_utc).replace('T', ' ').replace('Z', ' UTC') : '';
        const fbTxt = _newsDigestIsFallback(_lastNewsDigest) ? 'Lexicon/FinBERT fallback — no LLM · ' : '';
        meta.textContent = `${_lastNewsDigest._stale ? 'Stale · ' : ''}${fbTxt}${gen}`;
    }
    list.innerHTML = rows.map(({ sym, e }) => {
        const cat = Object.prototype.hasOwnProperty.call(NEWS_CATALYST_LABELS, e.catalyst_type) ? NEWS_CATALYST_LABELS[e.catalyst_type] : '';
        const tone = e.earnings_call_tone && e.earnings_call_tone !== 'n/a' ? `Earnings tone: ${_rdEscHtml(e.earnings_call_tone)}` : '';
        const tags = [cat, tone].filter(Boolean).join(' · ');
        return `<div class="uc-row"><strong class="uc-sym">${_rdEscHtml(sym)}</strong>${_sentimentPillHtml(e.sentiment_score != null ? e.sentiment_score : e.finbert_sentiment)}<span class="uc-text">${_rdEscHtml(e.one_line_summary || e.top_headline)}${tags ? ` <em class="uc-tags">${tags}</em>` : ''}</span></div>`;
    }).join('');
}
window.renderUniverseCatalysts = renderUniverseCatalysts;

function renderScoutRankingsModal() {
    const tbody = document.getElementById('scout-rankings-tbody');
    const sectorSel = document.getElementById('scout-modal-sector-filter');
    const limitSel = document.getElementById('scout-modal-limit-select');
    const sortSel = document.getElementById('scout-modal-sort-select');
    const searchEl = document.getElementById('scout-modal-search');
    const metaEl = document.getElementById('scout-modal-meta');
    const footerEl = document.getElementById('scout-modal-footer');
    if (!tbody) return;

    const baseList = Array.isArray(_lastQuantScoutCandidates) ? _lastQuantScoutCandidates : [];
    const rankedAll = baseList.map((item, idx) => ({ ...item, _colabRank: idx + 1 }));

    if (sectorSel) {
        const prevVal = sectorSel.value || 'ALL';
        const counts = {};
        rankedAll.forEach((c) => {
            const sec = String(c.sector || 'Other').trim() || 'Other';
            counts[sec] = (counts[sec] || 0) + 1;
        });
        const sortedSectors = Object.keys(counts).sort();
        const optsHtml = [`<option value="ALL">All Sectors (${rankedAll.length})</option>`]
            .concat(sortedSectors.map((s) => `<option value="${_rdEscHtml(s)}">${_rdEscHtml(s)} (${counts[s]})</option>`));
        if (prevVal !== 'ALL' && !sortedSectors.includes(prevVal)) {
            optsHtml.push(`<option value="${_rdEscHtml(prevVal)}">${_rdEscHtml(prevVal)} (0)</option>`);
        }
        sectorSel.innerHTML = optsHtml.join('');
        sectorSel.value = prevVal;
    }

    const activeSector = sectorSel ? sectorSel.value : 'ALL';
    const rawLimit = limitSel ? limitSel.value : '20';
    const sortKey = sortSel ? sortSel.value : 'score';
    const q = searchEl ? String(searchEl.value || '').trim().toLowerCase() : '';

    let filtered = rankedAll.filter((c) => _scoutSectorMatches(c.sector || 'Other', activeSector));
    if (q) {
        filtered = filtered.filter((c) =>
            String(c.ticker || '').toLowerCase().includes(q)
            || String(c.sector || '').toLowerCase().includes(q)
            || String(c.cluster_label || '').toLowerCase().includes(q)
            || String(c.rationale || '').toLowerCase().includes(q)
        );
    }

    filtered.sort((a, b) => {
        if (sortKey === 'rs_3m_pct') return Number(b.rs_3m_pct || -999) - Number(a.rs_3m_pct || -999);
        if (sortKey === 'rs_1m_pct') return Number(b.rs_1m_pct || -999) - Number(a.rs_1m_pct || -999);
        if (sortKey === 'corr_asc') return Number(a.corr_to_portfolio ?? 99) - Number(b.corr_to_portfolio ?? 99);
        if (sortKey === 'adv_usd_m') return Number(b.adv_usd_m || 0) - Number(a.adv_usd_m || 0);
        return Number(a._colabRank) - Number(b._colabRank);
    });

    const totalMatching = filtered.length;
    const cap = rawLimit === 'all' ? totalMatching : Math.max(1, parseInt(rawLimit, 10) || 20);
    const shown = filtered.slice(0, cap);

    if (metaEl) {
        const uSize = _lastQuantScoutMeta.universe_size ? `${_lastQuantScoutMeta.universe_size} screened` : '';
        const gen = _lastQuantScoutMeta.generated_at_utc ? ` · ${_lastQuantScoutMeta.generated_at_utc.replace('T', ' ').replace('Z', ' UTC')}` : '';
        metaEl.textContent = `Showing ${shown.length} of ${totalMatching}${uSize ? ' · ' + uSize : ''}${gen}`;
    }
    if (footerEl) {
        footerEl.textContent = _lastQuantScoutMeta.notes || 'Ranked by Google Colab Stock Finder composite alpha & diversification score.';
    }

    if (!shown.length) {
        tbody.innerHTML = '<tr><td colspan="11" style="text-align:center; padding: 24px; color: var(--text-muted);">No candidates match the current sector or search filter.</td></tr>';
        return;
    }

    const fmtPct = (val) => Number.isFinite(Number(val)) ? `${Number(val) >= 0 ? '+' : ''}${Number(val).toFixed(1)}%` : '—';
    tbody.innerHTML = shown.map((c) => {
        const rank = c._colabRank;
        const sym = _rdEscHtml(String(c.ticker || '').toUpperCase());
        const sec = _rdEscHtml(String(c.sector || 'Other'));
        const score = Number.isFinite(Number(c.composite_score)) ? Number(c.composite_score).toFixed(1) : '—';
        const rs1m = fmtPct(c.rs_1m_pct);
        const rs3m = fmtPct(c.rs_3m_pct);
        const rs6m = fmtPct(c.rs_6m_pct);
        const rsi = Number.isFinite(Number(c.rsi_14)) ? Number(c.rsi_14).toFixed(0) : '—';
        const corr = Number.isFinite(Number(c.corr_to_portfolio)) ? Number(c.corr_to_portfolio).toFixed(2) : '—';
        const pead = Number.isFinite(Number(c.pead_score)) ? Number(c.pead_score).toFixed(1) : '—';
        const regime = _rdEscHtml(String(c.vol_regime || '—'));
        const adv = Number.isFinite(Number(c.adv_usd_m)) ? `$${Number(c.adv_usd_m).toFixed(0)}M` : '—';
        const cluster = _rdEscHtml(String(c.cluster_label || '—'));
        const rationale = _rdEscHtml(String(c.rationale || 'No Colab notes recorded.'));
        const rawSym = String(c.ticker || '').toUpperCase();
        const isWatched = typeof _currentWatchlistSet !== 'undefined' && _currentWatchlistSet instanceof Set && _currentWatchlistSet.has(rawSym);
        const watchBtnHtml = isWatched
            ? `<button type="button" class="colab-scout-promote-btn is-watched" data-scout-ticker="${sym}" disabled title="Already on your Watchlist">✓ Watching</button>`
            : `<button type="button" class="colab-scout-promote-btn" data-scout-ticker="${sym}" title="Add ${sym} to Watchlist">+ Watch</button>`;
        return `
            <tr data-scout-rank-row="${rank}" data-scout-sector="${sec}">
                <td><span class="scout-rank-badge${rank <= 3 ? ' top3' : ''}">#${rank}</span></td>
                <td>
                    <div class="scout-ticker-row">
                        <strong>${sym}</strong>
                        ${watchBtnHtml}
                    </div>
                    <span class="scout-sector-pill">${sec}</span>
                </td>
                <td><span class="scout-score-pill">${score}</span></td>
                <td style="font-family:'JetBrains Mono',monospace; white-space:nowrap;">${rs1m} / ${rs3m} / ${rs6m}</td>
                <td style="font-family:'JetBrains Mono',monospace;">${rsi}</td>
                <td style="font-family:'JetBrains Mono',monospace;">${corr}</td>
                <td style="font-family:'JetBrains Mono',monospace;">${pead}</td>
                <td>${regime}</td>
                <td style="font-family:'JetBrains Mono',monospace;">${adv}</td>
                <td class="scout-notes-cell">
                    <div><span class="scout-cluster-pill">${cluster}</span></div>
                    <div>${rationale}</div>
                    ${_newsDigestLineHtml(rawSym)}
                </td>
                <td>
                    <div class="scout-action-cell">
                        <a class="glow-btn outline mini scout-modal-chart-btn" href="open_charts.html?symbol=${encodeURIComponent(rawSym)}" target="quant-terminal" title="Open ${sym} in Quant Terminal" aria-label="Open ${sym} in Quant Terminal">📈</a>
                    </div>
                </td>
            </tr>
        `;
    }).join('');
}

function openScoutRankingsModal(opts = {}) {
    const sectorSel = document.getElementById('scout-modal-sector-filter');
    const limitSel = document.getElementById('scout-modal-limit-select');
    if (limitSel && opts && opts.limit) limitSel.value = String(opts.limit);
    if (typeof _openWorkspace === 'function') _openWorkspace('opportunities', 'scout-content', 'scout-quant');
    renderScoutRankingsModal();
    if (sectorSel && opts && opts.sector) {
        sectorSel.value = String(opts.sector);
        renderScoutRankingsModal();
    }
}

async function promoteQuantScoutTicker(ticker, btnEl) {
    const sym = String(ticker || '').trim().toUpperCase();
    const statusEls = [
        document.getElementById('colab-scout-job-status'),
        document.getElementById('colab-mcp-job-status'),
        document.getElementById('scout-modal-status'),
    ].filter(Boolean);
    if (!sym) return;
    if (btnEl) btnEl.disabled = true;
    try {
        const wlRes = await fetch(`${API_BASE_RESEARCH}/watchlist`);
        if (!wlRes.ok) throw new Error(`Failed to load watchlist (HTTP ${wlRes.status})`);
        const wlData = await wlRes.json();
        const rawList = Array.isArray(wlData) ? wlData : (Array.isArray(wlData.watchlist) ? wlData.watchlist : []);
        const current = rawList.map((t) => String(t).trim().toUpperCase()).filter(Boolean);
        if (!current.includes(sym)) current.push(sym);
        const saveRes = await fetch(`${API_BASE_RESEARCH}/watchlist`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(current),
        });
        const saveData = await saveRes.json().catch(() => ({}));
        if (!saveRes.ok) throw new Error(saveData.detail || `HTTP ${saveRes.status}`);
        if (typeof _currentWatchlistSet !== 'undefined' && _currentWatchlistSet instanceof Set) _currentWatchlistSet.add(sym);
        if (typeof renderWatchlist === 'function') renderWatchlist(current);
        else renderScoutRankingsModal();
        _setColabJobStatus(statusEls, `Added ${sym} to your Watchlist.`, 'status-message inline-feedback active text-green');
    } catch (err) {
        if (btnEl) btnEl.disabled = false;
        _setColabJobStatus(statusEls, err.message || `Failed to add ${sym}.`, 'status-message inline-feedback active text-red');
    }
}

// Plain-English version of a cloud job error. Callers keep the full text in a tooltip.
function _shortColabError(raw) {
    const text = String(raw || '').replace(/[\u2500-\u257f]+/g, ' ').replace(/\s+/g, ' ').trim();
    if (/service unavailable/i.test(text)) return 'Google Colab is unavailable right now. Try again in a few minutes.';
    if (/too many requests/i.test(text)) return 'Google Colab is limiting requests right now. Try again later.';
    if (/refresh Google Colab CLI authorization/i.test(text)) return "Google Colab needs you to sign in again. Run 'colab sessions' in your terminal.";
    if (!text.startsWith('Colab CLI execution failed:')) return text;
    // Other tool failures: keep only the final "SomeError: reason" of the traceback, without the URL.
    const last = text.match(/.*\b\w*(?:Error|Exception): (.+)$/);
    const reason = (last ? last[1] : text.slice('Colab CLI execution failed:'.length)).replace(/https?:\/\/\S+/g, '').replace(/\s+/g, ' ').trim();
    return `The cloud job failed: ${reason.length > 160 ? `${reason.slice(0, 160)}…` : reason}`;
}

// One progress banner: above the page on other tabs, inside Cloud research on the Research tab.
function placeColabProgressBanner(view) {
    const banner = document.getElementById('colab-progress-banner');
    const slot = document.getElementById('colab-progress-slot');
    const home = document.getElementById('daily-review-banner');
    if (!banner || !slot || !home) return;
    if (view === 'research') {
        if (banner.parentElement !== slot) slot.appendChild(banner);
    } else if (banner.parentElement === slot) {
        home.parentElement.insertBefore(banner, home);
    }
}

function renderColabProgressAndSetup(data) {
    _lastColabStatus = data;
    const tr = data && data.transport ? data.transport : {};
    const pipe = data && data.pipeline ? data.pipeline : {};
    const setupBox = document.getElementById('colab-setup-guidance');
    const setupTextEl = document.getElementById('colab-setup-guidance-text');
    if (setupBox) {
        const needsSetup = !tr.ready && tr.mode !== 'offline';
        setupBox.style.display = needsSetup ? 'flex' : 'none';
        if (needsSetup && setupTextEl && tr.setup_hint) {
            setupTextEl.textContent = tr.setup_hint;
        }
    }

    const banner = document.getElementById('colab-progress-banner');
    const stepEl = document.getElementById('colab-pipeline-step-label');
    const pctEl = document.getElementById('colab-pipeline-percent');
    const fillEl = document.getElementById('colab-pipeline-bar-fill');
    const chipsEl = document.getElementById('colab-pipeline-chips');
    const retryBtn = document.getElementById('colab-banner-retry-btn');
    const connectLink = document.getElementById('colab-connect-link');
    const errDetailEl = document.getElementById('colab-pipeline-error-detail');
    const pipeState = String(pipe.state || 'idle');
    const pct = Math.max(0, Math.min(100, Number(pipe.percent || 0)));
    const jobs = pipe.jobs && typeof pipe.jobs === 'object' ? pipe.jobs : {};
    const order = ['vol_surface', 'sec_nlp', 'quant_scout'];
    const labels = {
        vol_surface: 'Options Flow',
        sec_nlp: 'Filing Risk',
        quant_scout: 'Stock Finder',
    };
    const isErrState = pipeState === 'failed' || pipeState === 'partial';
    const runKey = String(pipe.started_at_utc || pipeState);
    if (pipeState === 'running' && _colabBannerDismissedKey && _colabBannerDismissedKey !== runKey) {
        _colabBannerDismissedKey = null;
    }

    if (banner) {
        const dismissed = _colabBannerDismissedKey && _colabBannerDismissedKey === runKey;
        const showBanner = !dismissed && (
            pipeState === 'running' || pipeState === 'partial' || pipeState === 'failed'
            || (pipeState === 'succeeded' && pipe.trigger === 'manual')
        );
        _rdSetClass(banner, 'hidden', !showBanner);
        _rdSetClass(banner, 'is-failed', pipeState === 'failed');
        _rdSetClass(banner, 'is-partial', pipeState === 'partial');
    }
    if (stepEl) stepEl.textContent = pipe.step_label || 'Ready';
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (fillEl) {
        fillEl.style.width = `${pct}%`;
        _rdSetClass(fillEl, 'is-failed', pipeState === 'failed');
        _rdSetClass(fillEl, 'is-partial', pipeState === 'partial');
    }
    if (retryBtn) {
        retryBtn.style.display = isErrState ? 'inline-block' : 'none';
        retryBtn.textContent = pipeState === 'partial' ? '↻ Retry Failed' : '↻ Retry';
    }
    if (connectLink) {
        const rawUrl = String(pipe.connect_url || '').trim();
        if (pipeState === 'running' && _isSafeColabConnectUrl(rawUrl)) {
            connectLink.href = rawUrl;
            connectLink.style.display = 'inline-block';
        } else {
            connectLink.href = '#';
            connectLink.style.display = 'none';
        }
    }
    if (errDetailEl) {
        let firstErr = String(pipe.error_summary || '').trim();
        if (!firstErr) {
            for (const k of order) {
                if (jobs[k] && jobs[k].error) {
                    firstErr = String(jobs[k].error).trim();
                    break;
                }
            }
        }
        if (isErrState && firstErr) {
            errDetailEl.textContent = _shortColabError(firstErr);
            errDetailEl.title = firstErr;
            errDetailEl.style.display = 'block';
        } else {
            errDetailEl.textContent = '';
            errDetailEl.title = '';
            errDetailEl.style.display = 'none';
        }
    }
    if (chipsEl) {
        chipsEl.innerHTML = order
            .filter((k) => jobs[k])
            .map((k) => {
                const j = jobs[k];
                const st = String(j.status || 'pending');
                let cls = '';
                let icon = '○';
                if (st === 'running') { cls = 'is-running'; icon = '⟳'; }
                else if (st === 'succeeded' || st === 'skipped_fresh') { cls = 'is-done'; icon = '✓'; }
                else if (st === 'failed' || st === 'setup_required') { cls = 'is-failed'; icon = '!'; }
                const lbl = _rdEscHtml(j.label || labels[k] || k);
                const errTip = j.error ? ` title="${_rdEscHtml(String(j.error))}"` : '';
                if (k === 'quant_scout' && cls === 'is-done') {
                    return `<button type="button" class="colab-pipeline-chip ${cls} colab-chip-link" data-show-stock-ideas="1" title="Show the stock ideas in Opportunities">${icon} ${lbl} →</button>`;
                }
                return `<span class="colab-pipeline-chip ${cls}"${errTip}>${icon} ${lbl}</span>`;
            }).join('');
    }
}

async function fetchColabMcpStatus() {
    const pillEl = document.getElementById('colab-mcp-transport-status');
    if (!pillEl) return;
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/status`);
        if (!res.ok) return;
        const data = await res.json();
        const tr = data && data.transport ? data.transport : {};
        const ready = Boolean(tr.ready);
        const mode = String(tr.mode || 'cli');
        const linked = Boolean(data && data.session && data.session.browser_linked);
        // Trader-facing label stays plain; the transport mode (cli / stdio / …) lives in the tooltip.
        pillEl.textContent = ready
            ? `Cloud: Ready${linked && mode !== 'cli' ? ' · Colab linked ✓' : ''}`
            : 'Cloud: Setup needed';
        pillEl.setAttribute('data-transport-mode', mode);
        pillEl.className = `colab-mcp-transport-pill${ready ? ' is-ready' : ''}`;
        const modeNote = `Connection mode: ${mode}.`;
        if (tr.setup_hint) {
            pillEl.title = (linked && mode !== 'cli')
                ? `${modeNote} ${tr.setup_hint} Google Colab tab is linked for this server session — keep it open to avoid reconnecting.`
                : `${modeNote} ${tr.setup_hint}`;
        } else {
            pillEl.title = modeNote;
        }
        renderColabProgressAndSetup(data);
        if (typeof renderActionBrief === 'function') renderActionBrief(typeof _lastRenderState !== 'undefined' ? _lastRenderState : null, typeof _lastQuantAnalytics !== 'undefined' ? _lastQuantAnalytics : null);

        const pipeState = data && data.pipeline && data.pipeline.state;
        const hasActiveJobs = data && data.active_jobs && Object.keys(data.active_jobs).length > 0;
        if (pipeState === 'running' || hasActiveJobs) {
            if (!_colabPipelinePollTimer) {
                _colabPipelinePollTimer = setInterval(() => {
                    fetchColabMcpStatus();
                }, 1500);
            }
        } else if (_colabPipelinePollTimer) {
            clearInterval(_colabPipelinePollTimer);
            _colabPipelinePollTimer = null;
            if (typeof fetchAnalyticsAndBacktest === 'function') fetchAnalyticsAndBacktest();
        }

        if (data && data.artifacts && data.artifacts.quant_scout && data.artifacts.quant_scout.loaded) {
            await fetchQuantScoutCandidates();
        }
        if (data && data.artifacts && data.artifacts.news_digest && data.artifacts.news_digest.loaded) {
            await fetchNewsDigest();
        }
        if (data && data.artifacts && data.artifacts.tail_risk && data.artifacts.tail_risk.loaded) {
            await fetchTailRiskArtifact();
        } else {
            renderTailRiskCard(null);
        }
        if (data && data.artifacts && data.artifacts.regime_hmm && data.artifacts.regime_hmm.loaded) {
            await fetchRegimeHmmArtifact();
        } else {
            renderRegimeHmmCard(null);
        }
        renderColabCardBadges(data && data.artifacts ? data.artifacts : {});
        renderColabScheduleControls(data && data.schedule ? data.schedule : null);
        renderNewsDigestMeta(data && data.artifacts ? data.artifacts.news_digest : null);
        renderWalkForwardMeta(data && data.artifacts ? data.artifacts.backtest_evidence : null);
    } catch (_) {}
}

// 'running', 'failed' or '' for a job in the latest Refresh All run. A result saved after that run
// started (for example from the card's own Run button) replaces an earlier failure.
function _colabRunState(key, artifact) {
    const pipe = (_lastColabStatus && _lastColabStatus.pipeline) || {};
    const job = pipe.jobs && pipe.jobs[key];
    if (!job) return '';
    if (job.status === 'running') return pipe.state === 'running' ? 'running' : '';
    if (job.status !== 'failed' && job.status !== 'setup_required') return '';
    const startedMs = Date.parse(pipe.started_at_utc || '');
    const ageHours = artifact && artifact.loaded && artifact.freshness ? artifact.freshness.age_hours : null;
    if (ageHours != null && Number.isFinite(startedMs) && Date.now() - Number(ageHours) * 3600000 > startedMs) return '';
    return 'failed';
}

function renderColabCardBadges(artifacts) {
    const map = artifacts || {};
    const keys = ['vol_surface', 'sec_nlp', 'tail_risk', 'regime_hmm', 'quant_scout', 'backtest_evidence', 'news_digest'];
    keys.forEach((key) => {
        const st = map[key] || null;
        const pill = document.getElementById(`colab-status-${key}`);
        if (pill) {
            const runState = _colabRunState(key, st);
            pill.title = runState === 'failed' ? String(_lastColabStatus.pipeline.jobs[key].error || '') : '';
            if (runState) {
                pill.textContent = runState === 'running' ? 'Running…' : 'Failed';
                pill.className = `colab-state-pill is-${runState}`;
            } else if (!st || !st.loaded) {
                pill.textContent = 'Not run';
                pill.className = 'colab-state-pill';
            } else {
                const fresh = Boolean(st.freshness && st.freshness.fresh);
                const age = st.freshness && st.freshness.age_hours != null ? `${Number(st.freshness.age_hours).toFixed(1)}h` : '';
                pill.textContent = fresh ? `Fresh${age ? ` · ${age}` : ''}` : `Stale${age ? ` · ${age}` : ''}`;
                pill.className = `colab-state-pill ${fresh ? 'is-fresh' : 'is-stale'}`;
            }
        }
        if (key === 'vol_surface' || key === 'sec_nlp' || key === 'quant_scout') {
            const meta = document.getElementById(`colab-meta-${key}`);
            if (meta && st && st.loaded) {
                const cnt = Number(st.item_count || 0);
                if (key === 'vol_surface') meta.textContent = `${cnt} ticker vol surfaces cached.`;
                else if (key === 'sec_nlp') meta.textContent = `${cnt} held/watched ticker filing scans.`;
                else if (key === 'quant_scout') {
                    const screened = Number((_lastQuantScoutMeta && _lastQuantScoutMeta.universe_size) || 0);
                    const ideas = (Array.isArray(_lastQuantScoutCandidates) && _lastQuantScoutCandidates.length) || cnt;
                    meta.textContent = screened > 0
                        ? `${ideas} ranked from ${screened} screened.`
                        : `${ideas} ranked candidates scanned.`;
                    meta.title = '500+ target universe narrowed by liquidity, history length, and data-availability filters.';
                }
            }
        }
    });
    const viewWfBtn = document.getElementById('colab-view-walk-forward-btn');
    if (viewWfBtn) {
        viewWfBtn.hidden = !(map.backtest_evidence && map.backtest_evidence.loaded);
    }
}

function renderColabScheduleControls(sched) {
    const toggle = document.getElementById('colab-auto-schedule-toggle');
    const statusEl = document.getElementById('colab-schedule-status-text');
    const cbs = document.querySelectorAll('.colab-sched-job-cb');
    if (!sched) return;
    const enabled = Boolean(sched.enabled);
    if (toggle) toggle.checked = enabled;
    const selected = new Set(Array.isArray(sched.jobs) ? sched.jobs : []);
    cbs.forEach((cb) => {
        const jt = cb.getAttribute('data-sched-job');
        if (jt && selected.size > 0) cb.checked = selected.has(jt);
    });
    if (statusEl) {
        if (enabled) {
            const nextTxt = sched.next_slot_et ? `Next: ${sched.next_slot_et}` : 'Active';
            const lastTxt = sched.last_slot_key ? ` · Last: ${sched.last_slot_key}` : '';
            statusEl.textContent = `Active · ${nextTxt}${lastTxt}`;
            statusEl.className = 'colab-schedule-status is-active';
        } else {
            statusEl.textContent = 'Auto-schedule: Off (manual runs only)';
            statusEl.className = 'colab-schedule-status';
        }
    }
}

async function saveColabScheduleFromUI() {
    const toggle = document.getElementById('colab-auto-schedule-toggle');
    const cbs = Array.from(document.querySelectorAll('.colab-sched-job-cb'));
    const jobStatusEl = document.getElementById('colab-mcp-job-status');
    const enabled = Boolean(toggle && toggle.checked);
    const jobs = cbs.filter((cb) => cb.checked).map((cb) => cb.getAttribute('data-sched-job')).filter(Boolean);
    if (jobs.length === 0) {
        _setColabJobStatus([jobStatusEl], 'Select at least one job for session auto-schedule.', 'status-message inline-feedback colab-feedback-bar active text-red');
        return;
    }
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/schedule`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled, jobs }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.schedule) renderColabScheduleControls(data.schedule);
        _setColabJobStatus(
            [jobStatusEl],
            enabled
                ? `Session auto-schedule enabled (${jobs.length} jobs · Next: ${(data.schedule && data.schedule.next_slot_et) || '09:45 ET'}).`
                : 'Saved. Auto-run is off, so jobs only run when you start them.',
            'status-message inline-feedback colab-feedback-bar active text-green'
        );
    } catch (err) {
        _setColabJobStatus([jobStatusEl], err.message || 'Failed to update session schedule.', 'status-message inline-feedback colab-feedback-bar active text-red');
    }
}

function renderWalkForwardCard(fullPayload) {
    const card = document.getElementById('colab-walk-forward-card');
    const metaEl = document.getElementById('colab-wf-detail-meta');
    const kpisEl = document.getElementById('colab-wf-kpis');
    const tbody = document.getElementById('colab-wf-tbody');
    const deltasEl = document.getElementById('colab-wf-deltas');
    if (!card || !kpisEl || !tbody || !deltasEl) return;
    if (!fullPayload || !fullPayload.baseline_metrics || !fullPayload.candidate_metrics) {
        card.hidden = true;
        return;
    }
    const base = fullPayload.baseline_metrics;
    const cand = fullPayload.candidate_metrics;
    const sv = fullPayload.statistical_validation || {};
    const modalEval = fullPayload.modal_evaluation && typeof fullPayload.modal_evaluation === 'object'
        ? fullPayload.modal_evaluation
        : null;
    const gate = fullPayload.proposal_gate && typeof fullPayload.proposal_gate === 'object'
        ? fullPayload.proposal_gate
        : null;
    if (metaEl) {
        const holdoutDays = modalEval ? (modalEval.holdout_bars || modalEval.oos_observations) : null;
        const frictionPct = fullPayload.friction_hurdle_pct != null && Number.isFinite(Number(fullPayload.friction_hurdle_pct))
            ? `Friction ${Number(fullPayload.friction_hurdle_pct).toFixed(2)}% RT`
            : '';
        const parts = [
            fullPayload.universe_count ? `${fullPayload.universe_count} tickers` : '',
            fullPayload.folds ? `${fullPayload.folds} stitched OOS folds` : '',
            holdoutDays ? `untouched modal holdout ${holdoutDays}d` : '',
            sv.grid_size ? `${sv.grid_size} combos` : '',
            frictionPct,
            sv.device_used ? String(sv.device_used) : '',
        ].filter(Boolean);
        metaEl.textContent = parts.join(' · ');
    }
    kpisEl.textContent = '';
    const hasDeltaCi = Array.isArray(sv.bootstrap_delta_sharpe_ci95) && sv.bootstrap_delta_sharpe_ci95.length === 2;
    const deltaCi = hasDeltaCi
        ? `[${Number(sv.bootstrap_delta_sharpe_ci95[0]).toFixed(2)}, ${Number(sv.bootstrap_delta_sharpe_ci95[1]).toFixed(2)}]`
        : null;
    const standCi = Array.isArray(sv.bootstrap_sharpe_ci95) && sv.bootstrap_sharpe_ci95.length === 2
        ? `[${Number(sv.bootstrap_sharpe_ci95[0]).toFixed(2)}, ${Number(sv.bootstrap_sharpe_ci95[1]).toFixed(2)}]`
        : '—';
    const dsrObsTxt = Number.isFinite(Number(sv.oos_observations)) ? ` (n=${Number(sv.oos_observations)})` : '';
    const deltas = Array.isArray(fullPayload.proposed_rule_deltas) ? fullPayload.proposed_rule_deltas : [];
    const gateLabel = gate
        ? (gate.eligible ? 'ELIGIBLE' : 'SUPPRESSED')
        : (deltas.length > 0 ? 'ELIGIBLE' : 'SUPPRESSED');
    const bootLabel = hasDeltaCi ? 'Bootstrap p / ΔSR CI' : 'Bootstrap p / Cand SR CI';
    const bootVal = Number.isFinite(Number(sv.bootstrap_p_value))
        ? `p=${Number(sv.bootstrap_p_value).toFixed(2)} · ${deltaCi || standCi}`
        : '—';
    const bootTitle = hasDeltaCi
        ? `Paired moving-block bootstrap: one-sided p-value tests Candidate SR > Baseline SR using ΔSR 95% CI ${deltaCi}. Standalone Candidate SR 95% CI: ${standCi}.`
        : `Standalone Candidate SR 95% CI: ${standCi} (paired ΔSR CI unavailable in this cached artifact).`;
    const kpis = [
        ['Stitched OOS Sharpe', `${Number(base.sharpe_ratio || 0).toFixed(2)} → ${Number(cand.sharpe_ratio || 0).toFixed(2)}`, ''],
        ...(modalEval && modalEval.baseline_metrics && modalEval.modal_metrics
            ? [['Modal Holdout Sharpe', `${Number(modalEval.baseline_metrics.sharpe_ratio || 0).toFixed(2)} → ${Number(modalEval.modal_metrics.sharpe_ratio || 0).toFixed(2)}`, '']]
            : []),
        ['Stability', `${(Number(fullPayload.stability_score || 0) * 100).toFixed(0)}%`, ''],
        ['Deflated Sharpe', Number.isFinite(Number(sv.deflated_sharpe_prob)) ? `${(Number(sv.deflated_sharpe_prob) * 100).toFixed(0)}%${dsrObsTxt}` : '—', ''],
        [bootLabel, bootVal, bootTitle],
        ['Proposal Gate', gateLabel, ''],
    ];
    kpis.forEach(([label, val, title]) => {
        const box = document.createElement('div');
        box.className = 'colab-tail-risk-kpi';
        if (title) box.title = title;
        const lEl = document.createElement('span');
        lEl.className = 'colab-tail-risk-kpi-label';
        lEl.textContent = label;
        const vEl = document.createElement('span');
        vEl.className = 'colab-tail-risk-kpi-val';
        vEl.textContent = val;
        box.appendChild(lEl);
        box.appendChild(vEl);
        kpisEl.appendChild(box);
    });
    tbody.textContent = '';
    const metricRows = [
        ['Sharpe Ratio (Stitched OOS)', base.sharpe_ratio, cand.sharpe_ratio, ''],
        ['Sortino Ratio (Stitched OOS)', base.sortino_ratio, cand.sortino_ratio, ''],
        ['Max Drawdown (Stitched OOS)', base.max_drawdown_pct, cand.max_drawdown_pct, '%'],
        ['Hit Rate (Stitched OOS)', base.hit_rate_pct, cand.hit_rate_pct, '%'],
        ['Profit Factor (Stitched OOS)', base.profit_factor, cand.profit_factor, ''],
    ];
    if (modalEval && modalEval.baseline_metrics && modalEval.modal_metrics) {
        metricRows.push([
            'Modal Holdout Sharpe (Untouched)',
            modalEval.baseline_metrics.sharpe_ratio,
            modalEval.modal_metrics.sharpe_ratio,
            '',
        ]);
        metricRows.push([
            'Modal Holdout Max DD (Untouched)',
            modalEval.baseline_metrics.max_drawdown_pct,
            modalEval.modal_metrics.max_drawdown_pct,
            '%',
        ]);
    }
    metricRows.forEach(([name, bVal, cVal, unit]) => {
        const tr = document.createElement('tr');
        const bNum = Number(bVal || 0);
        const cNum = Number(cVal || 0);
        const diff = cNum - bNum;
        const sign = diff > 0 ? '+' : '';
        [name, `${bNum.toFixed(2)}${unit}`, `${cNum.toFixed(2)}${unit}`, `${sign}${diff.toFixed(2)}${unit}`].forEach((txt) => {
            const td = document.createElement('td');
            td.textContent = txt;
            tr.appendChild(td);
        });
        tbody.appendChild(tr);
    });
    deltasEl.textContent = '';
    if (deltas.length === 0) {
        const note = document.createElement('div');
        const reasons = gate && Array.isArray(gate.reasons) && gate.reasons.length
            ? gate.reasons.join('; ')
            : 'candidate parameters did not clear economic, stability, and statistical validation gates';
        note.textContent = `Proposed rule tweaks: None (Proposal Gate: ${gateLabel} — ${reasons}). Note: daily walk-forward tests trailing_stop_vwap_ext_pct using a daily EMA-20 proxy (not intraday VWAP).`;
        deltasEl.appendChild(note);
    } else {
        deltas.forEach((d) => {
            const row = document.createElement('div');
            row.className = 'colab-wf-delta-row';
            row.textContent = `${d.rule_id || 'RULE'} · ${d.parameter}: ${d.current_value} → ${d.proposed_value} — ${d.rationale || ''}`;
            deltasEl.appendChild(row);
        });
        const proxyNote = document.createElement('div');
        proxyNote.className = 'text-muted';
        proxyNote.textContent = 'Methodology note: daily walk-forward tests trailing_stop_vwap_ext_pct using a daily EMA-20 proxy (not intraday VWAP).';
        deltasEl.appendChild(proxyNote);
    }
    card.hidden = false;
}

async function fetchWalkForwardArtifactAndShow() {
    try {
        const wfRes = await fetch(`${API_BASE_RESEARCH}/colab/artifacts/backtest_evidence`);
        if (!wfRes.ok) return;
        const wfData = await wfRes.json();
        const payload = wfData && wfData.data ? wfData.data : wfData;
        renderWalkForwardMeta(null, payload);
        renderWalkForwardCard(payload);
    } catch (_) {}
}

let _lastWalkForwardPayload = null;

function renderWalkForwardMeta(statusObj, fullPayload = null) {
    const el = document.getElementById('colab-walk-forward-meta');
    if (!el) return;
    if (fullPayload && fullPayload.baseline_metrics && fullPayload.candidate_metrics) {
        _lastWalkForwardPayload = fullPayload;
    }
    const effPayload = fullPayload || _lastWalkForwardPayload;
    if (effPayload && effPayload.baseline_metrics && effPayload.candidate_metrics) {
        const bSr = Number(effPayload.baseline_metrics.sharpe_ratio || 0).toFixed(2);
        const cSr = Number(effPayload.candidate_metrics.sharpe_ratio || 0).toFixed(2);
        const sv = effPayload.statistical_validation || {};
        const gridTxt = sv.grid_size ? ` · ${sv.grid_size} combos` : '';
        const dsrTxt = Number.isFinite(Number(sv.deflated_sharpe_prob))
            ? ` · DSR ${(Number(sv.deflated_sharpe_prob) * 100).toFixed(0)}%`
            : '';
        const pTxt = Number.isFinite(Number(sv.bootstrap_p_value))
            ? ` · p=${Number(sv.bootstrap_p_value).toFixed(2)}`
            : '';
        const modalEval = effPayload.modal_evaluation;
        const modalTxt = modalEval && modalEval.modal_metrics
            ? ` · Modal Holdout ${Number(modalEval.modal_metrics.sharpe_ratio || 0).toFixed(2)}`
            : '';
        const gate = effPayload.proposal_gate;
        const gateTxt = gate ? ` · Gate ${gate.eligible ? 'ELIGIBLE' : 'SUPPRESSED'}` : '';
        el.textContent = `Stitched Sharpe ${bSr} → ${cSr}${modalTxt}${gridTxt}${dsrTxt}${pTxt}${gateTxt}`;
        el.className = 'colab-digest-meta is-fresh';
        return;
    }
    if (!statusObj || !statusObj.loaded) {
        el.textContent = 'Walk-forward test of the trading rules on past prices.';
        el.className = 'colab-digest-meta';
        return;
    }
    const fresh = statusObj.freshness && statusObj.freshness.fresh;
    const deltas = Number(statusObj.item_count || 0);
    el.textContent = `${deltas} rule delta${deltas === 1 ? '' : 's'} proposed`;
    el.className = `colab-digest-meta ${fresh ? 'is-fresh' : 'is-stale'}`;
}

async function fetchRegimeHmmArtifact() {
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/artifacts/regime_hmm`);
        if (!res.ok) return;
        const payload = await res.json();
        renderRegimeHmmCard(payload && payload.data ? payload.data : payload);
    } catch (_) {}
}

function renderRegimeHmmCard(data) {
    const card = document.getElementById('colab-regime-hmm-card');
    const metaEl = document.getElementById('colab-hmm-detail-meta');
    const kpisEl = document.getElementById('colab-hmm-kpis');
    const barsEl = document.getElementById('colab-hmm-bars');
    const cardSummary = document.getElementById('colab-meta-regime_hmm');
    if (!card || !kpisEl || !barsEl) return;
    if (!data || !data.current_state || !data.state_probs || Number(data.sessions_used || 0) <= 0) {
        if (cardSummary && data && Number(data.sessions_used || 0) <= 0) {
            cardSummary.textContent = 'Insufficient history (0 sessions) — HMM unavailable.';
        }
        card.hidden = true;
        return;
    }
    const curLabel = String(data.current_state).replace(/_/g, ' ');
    const pStress = Number(data.p_stress_or_crisis_5d_pct || 0);
    const pShift = Number(data.p_regime_shift_5d_pct || 0);
    const avgCorr = Number(data.avg_corr_20d || 0);
    const corrZ = Number(data.corr_zscore || 0);
    if (cardSummary) {
        cardSummary.textContent = 'Latest results are shown below.';
    }
    if (metaEl) {
        const parts = [
            data.sessions_used ? `${data.sessions_used} sessions` : '',
            data.device_used ? String(data.device_used) : '',
        ].filter(Boolean);
        metaEl.textContent = parts.join(' · ');
    }
    kpisEl.textContent = '';
    const kpiDefs = [
        ['Current State', curLabel, Boolean(data.stress_early_warning)],
        ['5d Stress/Crisis', `${pStress.toFixed(1)}%`, pStress >= 35],
        ['5d Shift Odds', `${pShift.toFixed(1)}%`, false],
        ['20d Sector Corr', `${avgCorr.toFixed(2)} (z=${corrZ.toFixed(1)})`, Boolean(data.correlation_spike_warning)],
    ];
    kpiDefs.forEach(([label, val, danger]) => {
        const box = document.createElement('div');
        box.className = 'colab-tail-risk-kpi';
        const lEl = document.createElement('span');
        lEl.className = 'colab-tail-risk-kpi-label';
        lEl.textContent = label;
        const vEl = document.createElement('span');
        vEl.className = danger ? 'colab-tail-risk-kpi-val is-danger' : 'colab-tail-risk-kpi-val';
        vEl.textContent = val;
        box.appendChild(lEl);
        box.appendChild(vEl);
        kpisEl.appendChild(box);
    });
    barsEl.textContent = '';
    const stateDefs = [
        ['CALM_TREND', 'Calm Trend', 'is-calm'],
        ['ROTATION_CHOP', 'Rotation Chop', 'is-chop'],
        ['HIGH_VOL_STRESS', 'High-Vol Stress', 'is-stress'],
        ['CRISIS_CONTAGION', 'Crisis Contagion', 'is-crisis'],
    ];
    stateDefs.forEach(([key, label, fillCls]) => {
        const pct = Math.max(0, Math.min(100, Number(data.state_probs[key] || 0) * 100));
        const item = document.createElement('div');
        item.className = 'colab-hmm-bar-item';
        const top = document.createElement('div');
        top.className = 'colab-hmm-bar-top';
        const nameSp = document.createElement('span');
        nameSp.textContent = label;
        const valSp = document.createElement('span');
        valSp.textContent = `${pct.toFixed(1)}%`;
        top.appendChild(nameSp);
        top.appendChild(valSp);
        const track = document.createElement('div');
        track.className = 'colab-hmm-bar-track';
        const fill = document.createElement('div');
        fill.className = `colab-hmm-bar-fill ${fillCls}`;
        fill.style.width = `${pct.toFixed(1)}%`;
        track.appendChild(fill);
        item.appendChild(top);
        item.appendChild(track);
        barsEl.appendChild(item);
    });
    card.hidden = false;
}

async function fetchTailRiskArtifact() {
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/artifacts/tail_risk`);
        if (!res.ok) return;
        const payload = await res.json();
        renderTailRiskCard(payload && payload.data ? payload.data : payload);
    } catch (_) {}
}

function renderTailRiskCard(data) {
    const card = document.getElementById('colab-tail-risk-card');
    const metaEl = document.getElementById('colab-tail-risk-meta');
    const kpisEl = document.getElementById('colab-tail-risk-kpis');
    const tbody = document.getElementById('colab-tail-risk-tbody');
    if (!card || !kpisEl || !tbody) return;
    if (!data || !data.portfolio || !data.tickers || Object.keys(data.tickers).length === 0) {
        card.hidden = true;
        return;
    }
    const p = data.portfolio;
    const cardSummary = document.getElementById('colab-meta-tail_risk');
    if (cardSummary) {
        cardSummary.textContent = 'Latest results are shown below.';
    }
    if (metaEl) {
        const pathsStr = data.n_paths ? `${Number(data.n_paths).toLocaleString()} paths` : '';
        const devStr = data.device_used ? String(data.device_used) : '';
        const dfStr = Number.isFinite(Number(p.effective_df)) ? `df=${Number(p.effective_df).toFixed(1)}` : '';
        const wb = String(data.weight_basis || '').toUpperCase();
        const wbStr = wb === 'MARKET_VALUE'
            ? 'market-value weights'
            : (wb === 'COST_BASIS_FALLBACK'
                ? '⚠ cost-basis fallback'
                : (wb === 'EQUAL_WEIGHT_FALLBACK' ? '⚠ equal-weight fallback' : ''));
        const unpList = Array.isArray(data.unpriced_excluded) ? data.unpriced_excluded.filter(Boolean) : [];
        const unpStr = unpList.length ? `Excluded (unpriced): ${unpList.join(', ')}` : '';
        metaEl.textContent = [pathsStr, devStr, dfStr, wbStr, unpStr].filter(Boolean).join(' · ');
    }
    kpisEl.textContent = '';
    const kpiDefs = [
        ['5d 95% CVaR', `${Number(p.cvar_95_5d_pct || 0).toFixed(1)}%`, true],
        ['5d 99% CVaR', `${Number(p.cvar_99_5d_pct || 0).toFixed(1)}%`, true],
        ['VIX>30 5d 99%', `${Number(p.stress_vix30_cvar_99_5d_pct || 0).toFixed(1)}%`, true],
        ['1d 95% CVaR', `${Number(p.cvar_95_1d_pct || 0).toFixed(1)}%`, false],
    ];
    kpiDefs.forEach(([label, val, danger]) => {
        const box = document.createElement('div');
        box.className = 'colab-tail-risk-kpi';
        const lEl = document.createElement('span');
        lEl.className = 'colab-tail-risk-kpi-label';
        lEl.textContent = label;
        const vEl = document.createElement('span');
        vEl.className = danger ? 'colab-tail-risk-kpi-val is-danger' : 'colab-tail-risk-kpi-val';
        vEl.textContent = val;
        box.appendChild(lEl);
        box.appendChild(vEl);
        kpisEl.appendChild(box);
    });
    tbody.textContent = '';
    const rows = Object.entries(data.tickers).sort((a, b) => Number(b[1].weight_pct || 0) - Number(a[1].weight_pct || 0));
    rows.forEach(([sym, row]) => {
        const tr = document.createElement('tr');
        const cells = [
            sym,
            `${Number(row.weight_pct || 0).toFixed(1)}%`,
            `${Number(row.marginal_cvar_95_5d_pct || 0).toFixed(2)}%`,
            `${Number(row.trim_15_cvar99_reduction_pct || 0).toFixed(1)}%`,
            `${Number(row.gap_through_2pct_stop_prob_pct || 0).toFixed(1)}% / ${Number(row.gap_through_5pct_stop_prob_pct || 0).toFixed(1)}%`,
        ];
        cells.forEach((txt) => {
            const td = document.createElement('td');
            td.textContent = txt;
            tr.appendChild(td);
        });
        tbody.appendChild(tr);
    });
    card.hidden = false;
}

function _setColabJobStatus(statusEls, text, className, fullText = '') {
    statusEls.forEach((el) => {
        if (!el) return;
        el.textContent = text || '';
        el.title = fullText;
        if (className) {
            el.className = className;
        } else {
            _rdSetClass(el, 'active', Boolean(text));
        }
    });
}

function _setButtonBusy(btnEl, busyText) {
    if (!btnEl) return;
    if (!btnEl.dataset.origLabel) btnEl.dataset.origLabel = btnEl.textContent;
    btnEl.disabled = true;
    btnEl.textContent = busyText;
}

function _restoreButtonBusy(btnEl) {
    if (!btnEl) return;
    btnEl.disabled = false;
    if (btnEl.dataset.origLabel) btnEl.textContent = btnEl.dataset.origLabel;
}

async function launchAllColabJobs(btnEl, opts = {}) {
    const jobStatusEl = document.getElementById('colab-mcp-job-status');
    const scoutStatusEl = document.getElementById('colab-scout-job-status');
    const statusEls = [jobStatusEl, scoutStatusEl].filter(Boolean);
    const useLlmEl = document.getElementById('colab-sec-use-llm-toggle');
    const retryFailedOnly = Boolean(opts && opts.retryFailedOnly);
    _setButtonBusy(btnEl, retryFailedOnly ? '⏳ Retrying Failed...' : '⏳ Running All...');
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/jobs/run_all`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                only_stale: false,
                retry_failed_only: retryFailedOnly,
                use_llm: useLlmEl ? Boolean(useLlmEl.checked) : true,
            }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        renderColabProgressAndSetup({ transport: (_lastColabStatus && _lastColabStatus.transport) || {}, pipeline: data });
        const st = String(data.state || 'running');
        const cls = st === 'setup_required' || st === 'failed'
            ? 'status-message inline-feedback active text-red'
            : 'status-message inline-feedback active';
        // While running, the progress banner on Research already shows this text.
        const running = st === 'running';
        if (running) _setColabJobStatus([jobStatusEl], '', 'status-message inline-feedback colab-feedback-bar');
        _setColabJobStatus(running ? [scoutStatusEl].filter(Boolean) : statusEls, data.step_label || 'Cloud research pipeline started…', cls);
        await fetchColabMcpStatus();
    } catch (err) {
        _setColabJobStatus(statusEls, err.message || 'Failed to start Cloud Research pipeline.', 'status-message inline-feedback active text-red');
    } finally {
        _restoreButtonBusy(btnEl);
    }
}

async function launchColabJob(jobType, btnEl) {
    const jobStatusEl = document.getElementById('colab-mcp-job-status');
    const scoutStatusEl = jobType === 'quant_scout' ? document.getElementById('colab-scout-job-status') : null;
    const modalStatusEl = jobType === 'quant_scout' ? document.getElementById('scout-modal-status') : null;
    const statusEls = [jobStatusEl, scoutStatusEl, modalStatusEl].filter(Boolean);
    const useLlmEl = document.getElementById('colab-sec-use-llm-toggle');
    let reqBody = {};
    if (jobType === 'sec_nlp') {
        reqBody = { options: { use_llm: useLlmEl ? Boolean(useLlmEl.checked) : true } };
    } else if (jobType === 'tail_risk') {
        reqBody = { options: { n_paths: 100000 } };
    } else if (jobType === 'walk_forward') {
        reqBody = { options: { gpu_grid: true, bootstrap_trials: 2000 } };
    }
    _setButtonBusy(btnEl, '⏳ Running...');
    _setColabJobStatus(statusEls, `Starting ${jobType} on Cloud Research…`, 'status-message inline-feedback active');
    try {
        const res = await fetch(`${API_BASE_RESEARCH}/colab/jobs/${encodeURIComponent(jobType)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(reqBody),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        const jobId = data.job_id;
        _setColabJobStatus(statusEls, `Queued ${data.label || jobType} (${jobId})...`, 'status-message inline-feedback active');
        if (jobId) {
            const timer = setInterval(async () => {
                try {
                    const pRes = await fetch(`${API_BASE_RESEARCH}/colab/jobs/${encodeURIComponent(jobId)}`);
                    if (!pRes.ok) {
                        clearInterval(timer);
                        _restoreButtonBusy(btnEl);
                        return;
                    }
                    const pData = await pRes.json();
                    if (pData.connect_url && _isSafeColabConnectUrl(pData.connect_url)) {
                        renderColabProgressAndSetup({
                            transport: (_lastColabStatus && _lastColabStatus.transport) || {},
                            pipeline: {
                                state: 'running',
                                trigger: 'manual',
                                percent: Number(pData.progress_pct || 25),
                                step_label: pData.progress || `Waiting to connect ${pData.label || jobType}...`,
                                connect_url: pData.connect_url,
                                jobs: { [jobType]: { status: 'running', label: pData.label || jobType } },
                            },
                        });
                    }
                    if (pData.status === 'succeeded') {
                        clearInterval(timer);
                        _restoreButtonBusy(btnEl);
                        renderColabProgressAndSetup({ transport: (_lastColabStatus && _lastColabStatus.transport) || {}, pipeline: { state: 'idle' } });
                        _setColabJobStatus(statusEls, `${pData.label || jobType} completed cleanly.`, 'status-message inline-feedback active text-green');
                        await fetchColabMcpStatus();
                        if (jobType === 'walk_forward') {
                            await fetchWalkForwardArtifactAndShow();
                        }
                        if (typeof fetchAnalyticsAndBacktest === 'function') fetchAnalyticsAndBacktest();
                    } else if (pData.status === 'failed') {
                        clearInterval(timer);
                        _restoreButtonBusy(btnEl);
                        _setColabJobStatus(statusEls, _shortColabError(pData.error) || `${jobType} failed.`, 'status-message inline-feedback active text-red', String(pData.error || ''));
                    } else if (pData.progress) {
                        const pctTxt = Number.isFinite(Number(pData.progress_pct)) ? ` (${pData.progress_pct}%)` : '';
                        _setColabJobStatus(statusEls, `${pData.progress}${pctTxt}`, 'status-message inline-feedback active');
                    }
                } catch (_) {
                    clearInterval(timer);
                    _restoreButtonBusy(btnEl);
                }
            }, 2000);
        } else {
            _restoreButtonBusy(btnEl);
        }
    } catch (err) {
        _restoreButtonBusy(btnEl);
        _setColabJobStatus(statusEls, err.message || `Failed to start ${jobType}.`, 'status-message inline-feedback active text-red');
    }
}

(function _bindResearchDigestDom() {
    const dColabRunAllBtn = document.getElementById('colab-run-all-btn');
    const dColabBannerRetryBtn = document.getElementById('colab-banner-retry-btn');
    const dColabBannerDismissBtn = document.getElementById('colab-banner-dismiss-btn');
    const dColabCopySetupBtn = document.getElementById('colab-copy-setup-btn');
    const dColabVolBtn = document.getElementById('colab-run-vol-surface-btn');
    const dColabScoutBtn = document.getElementById('colab-run-quant-scout-btn');
    const dColabSecBtn = document.getElementById('colab-run-sec-nlp-btn');
    const dColabScoutRefreshBtn = document.getElementById('colab-refresh-scout-btn');

    if (dColabRunAllBtn) dColabRunAllBtn.addEventListener('click', () => {
        _colabBannerDismissedKey = null;
        launchAllColabJobs(dColabRunAllBtn);
    });
    if (dColabBannerRetryBtn) dColabBannerRetryBtn.addEventListener('click', () => {
        _colabBannerDismissedKey = null;
        launchAllColabJobs(dColabBannerRetryBtn, { retryFailedOnly: true });
    });
    if (dColabBannerDismissBtn) dColabBannerDismissBtn.addEventListener('click', () => {
        const p = _lastColabStatus && _lastColabStatus.pipeline ? _lastColabStatus.pipeline : {};
        _colabBannerDismissedKey = String(p.started_at_utc || p.state || 'dismissed');
        const b = document.getElementById('colab-progress-banner');
        if (b) b.classList.add('hidden');
    });
    if (dColabCopySetupBtn) {
        dColabCopySetupBtn.addEventListener('click', async () => {
            const codeEl = document.getElementById('colab-setup-cmd-code');
            const cmdText = codeEl ? codeEl.textContent : 'winget install --id=astral-sh.uv -e';
            const statusEl = document.getElementById('colab-mcp-job-status');
            try {
                if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
                    await navigator.clipboard.writeText(cmdText);
                }
                if (typeof showFeedback === 'function') showFeedback(dColabCopySetupBtn, '✅ Copied', 'Copied setup command. Restart app after installing uv.', false, statusEl);
            } catch (_) {
                if (typeof showFeedback === 'function') showFeedback(dColabCopySetupBtn, 'ℹ️ Cmd Shown', `Run in terminal: ${cmdText}`, false, statusEl);
            }
        });
    }
    if (dColabVolBtn) dColabVolBtn.addEventListener('click', () => launchColabJob('vol_surface', dColabVolBtn));
    if (dColabScoutBtn) dColabScoutBtn.addEventListener('click', () => launchColabJob('quant_scout', dColabScoutBtn));
    if (dColabSecBtn) dColabSecBtn.addEventListener('click', () => launchColabJob('sec_nlp', dColabSecBtn));
    const dColabTailRiskBtn = document.getElementById('colab-run-tail-risk-btn');
    if (dColabTailRiskBtn) dColabTailRiskBtn.addEventListener('click', () => launchColabJob('tail_risk', dColabTailRiskBtn));
    const dColabRegimeHmmBtn = document.getElementById('colab-run-regime-hmm-btn');
    if (dColabRegimeHmmBtn) dColabRegimeHmmBtn.addEventListener('click', () => launchColabJob('regime_hmm', dColabRegimeHmmBtn));
    const dColabGpuWfBtn = document.getElementById('colab-run-gpu-walk-forward-btn');
    if (dColabGpuWfBtn) dColabGpuWfBtn.addEventListener('click', () => launchColabJob('walk_forward', dColabGpuWfBtn));
    const dColabViewWfBtn = document.getElementById('colab-view-walk-forward-btn');
    if (dColabViewWfBtn) dColabViewWfBtn.addEventListener('click', async () => {
        await fetchWalkForwardArtifactAndShow();
        const wfCard = document.getElementById('colab-walk-forward-card');
        if (wfCard && !wfCard.hidden && typeof wfCard.scrollIntoView === 'function') wfCard.scrollIntoView({ block: 'start' });
    });
    const dColabOpenOppsBtn = document.getElementById('colab-open-opportunities-btn');
    if (dColabOpenOppsBtn) {
        dColabOpenOppsBtn.addEventListener('click', () => {
            if (typeof showStockIdeas === 'function') showStockIdeas();
            else if (typeof setWorkspaceView === 'function') setWorkspaceView('opportunities');
        });
    }
    const dColabAutoSchedToggle = document.getElementById('colab-auto-schedule-toggle');
    if (dColabAutoSchedToggle) dColabAutoSchedToggle.addEventListener('change', () => saveColabScheduleFromUI());
    document.querySelectorAll('.colab-sched-job-cb').forEach((cb) => {
        cb.addEventListener('change', () => saveColabScheduleFromUI());
    });
    const dColabNewsDigestBtn = document.getElementById('colab-run-news-digest-btn');
    if (dColabNewsDigestBtn) dColabNewsDigestBtn.addEventListener('click', () => launchColabJob('news_digest', dColabNewsDigestBtn));
    if (dColabScoutRefreshBtn) dColabScoutRefreshBtn.addEventListener('click', () => fetchQuantScoutCandidates());
    const dScoutModalSectorSel = document.getElementById('scout-modal-sector-filter');
    const dScoutModalLimitSel = document.getElementById('scout-modal-limit-select');
    const dScoutModalSortSel = document.getElementById('scout-modal-sort-select');
    const dScoutModalSearch = document.getElementById('scout-modal-search');
    const dScoutModalTbody = document.getElementById('scout-rankings-tbody');

    [dScoutModalSectorSel, dScoutModalLimitSel, dScoutModalSortSel].forEach((el) => {
        if (el) el.addEventListener('change', renderScoutRankingsModal);
    });
    if (dScoutModalSearch) dScoutModalSearch.addEventListener('input', renderScoutRankingsModal);
    if (dScoutModalTbody) {
        dScoutModalTbody.addEventListener('click', (ev) => {
            const addBtn = ev.target && ev.target.closest ? ev.target.closest('.colab-scout-promote-btn') : null;
            if (addBtn) {
                promoteQuantScoutTicker(addBtn.getAttribute('data-scout-ticker'), addBtn);
                return;
            }
        });
    }
})();

window.fetchColabMcpStatus = fetchColabMcpStatus;
window.fetchTailRiskArtifact = fetchTailRiskArtifact;
window.fetchRegimeHmmArtifact = fetchRegimeHmmArtifact;
window.fetchWalkForwardArtifactAndShow = fetchWalkForwardArtifactAndShow;
window.renderTailRiskCard = renderTailRiskCard;
window.renderRegimeHmmCard = renderRegimeHmmCard;
window.renderWalkForwardCard = renderWalkForwardCard;
window.renderWalkForwardMeta = renderWalkForwardMeta;
window.renderColabScheduleControls = renderColabScheduleControls;
window.fetchQuantScoutCandidates = fetchQuantScoutCandidates;
window.openScoutRankingsModal = openScoutRankingsModal;
window.renderScoutRankingsModal = renderScoutRankingsModal;
window.launchColabJob = launchColabJob;
window.launchAllColabJobs = launchAllColabJobs;
window.promoteQuantScoutTicker = promoteQuantScoutTicker;

window.ResearchDigest = Object.freeze({
    getNewsDigest: () => _lastNewsDigest,
    getQuantScoutCandidates: () => _lastQuantScoutCandidates,
    getQuantScoutMeta: () => _lastQuantScoutMeta,
    getColabStatus: () => _lastColabStatus,
    getWalkForwardPayload: () => _lastWalkForwardPayload,
    fetchNewsDigest,
    renderNewsDigestMeta,
    renderUniverseCatalysts,
    fetchQuantScoutCandidates,
    renderScoutRankingsModal,
    openScoutRankingsModal,
    promoteQuantScoutTicker,
    renderColabProgressAndSetup,
    fetchColabMcpStatus,
    renderColabCardBadges,
    renderColabScheduleControls,
    saveColabScheduleFromUI,
    renderWalkForwardCard,
    fetchWalkForwardArtifactAndShow,
    renderWalkForwardMeta,
    fetchRegimeHmmArtifact,
    renderRegimeHmmCard,
    fetchTailRiskArtifact,
    renderTailRiskCard,
    launchColabJob,
    launchAllColabJobs,
});
