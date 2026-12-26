// Today's Brief & Suggested Next Steps: single owner of the prioritized Today's Brief card,
// overflow toggle, brief action routing, and Opportunities Stock Ideas shortcut.
// Loaded after portfolio.js and before app.js so all functions are defined before app.js init().
//
// Uses from app.js / peer modules, only inside runtime functions:
// _escAlertHtml, _stripRuleIds, _friendlyEnum, _openWorkspace, setWorkspaceView,
// _getSectorRotationStatus, _fmtSignedPct, openExecutionPlanModal, openStockDetails,
// openScoutRankingsModal, openSectorRotationView, renderUniverseCatalysts,
// _lastRenderState, _lastQuantAnalytics, _currentWatchlistSet, secDilutionCache,
// window.ResearchDigest, window.chatUI.

let _briefShowAll = false;
let _lastBriefState = null;
let _lastBriefAnalytics = null;

function _abEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _getQuantScoutCandidates() {
    if (window.ResearchDigest && typeof window.ResearchDigest.getQuantScoutCandidates === 'function') {
        const c = window.ResearchDigest.getQuantScoutCandidates();
        return Array.isArray(c) ? c : [];
    }
    return typeof _lastQuantScoutCandidates !== 'undefined' && Array.isArray(_lastQuantScoutCandidates)
        ? _lastQuantScoutCandidates
        : [];
}

function _getColabStatus() {
    if (window.ResearchDigest && typeof window.ResearchDigest.getColabStatus === 'function') {
        return window.ResearchDigest.getColabStatus();
    }
    return typeof _lastColabStatus !== 'undefined' ? _lastColabStatus : null;
}

function _briefActionClick(actionType, arg) {
    if (actionType === 'chat') {
        if (window.chatUI && typeof window.chatUI.show === 'function') window.chatUI.show();
        else {
            const btn = document.getElementById('launch-chat-btn');
            if (btn) btn.click();
        }
        if (arg) {
            const input = document.getElementById('chat-input');
            if (input) {
                input.value = String(arg);
                if (typeof input.focus === 'function') input.focus();
            }
        }
    } else if (actionType === 'plan' && arg) {
        openExecutionPlanModal(arg);
    } else if (actionType === 'details' && arg) {
        openStockDetails(arg);
    } else if (actionType === 'discovery') {
        if (_getQuantScoutCandidates().length > 0 && typeof openScoutRankingsModal === 'function') {
            openScoutRankingsModal();
        } else {
            _openWorkspace('opportunities', 'scout-content', 'scout-quant');
        }
    } else if (actionType === 'colab') {
        _openWorkspace('research', 'research-content');
    } else if (actionType === 'rotation') {
        openSectorRotationView(arg);
    } else if (actionType === 'view' && arg) {
        _openWorkspace(String(arg));
    }
}
window._briefActionClick = _briefActionClick;

function renderActionBrief(state, analytics) {
    const listEl = document.getElementById('action-brief-list');
    if (!listEl) return;
    if (typeof renderUniverseCatalysts === 'function') renderUniverseCatalysts();
    const st = state && typeof state === 'object' ? state : (_lastRenderState || {});
    const data = analytics && typeof analytics === 'object' ? analytics : (_lastQuantAnalytics || {});
    _lastBriefState = st;
    _lastBriefAnalytics = data;
    const tickers = Array.isArray(st.tickers) ? st.tickers : [];
    const positions = Array.isArray(data.positions) ? data.positions : [];
    const heldSet = new Set(positions.map((p) => String(p.ticker || '').toUpperCase()).filter(Boolean));
    const items = [];

    // 1. Global Risk Vetoes (separate hard trade vetoes from bond/yield cautions — F-08)
    const vetoes = Array.isArray(data.global_vetoes) ? data.global_vetoes : [];
    const isYieldCaution = (v) => {
        const rid = String((v && v.rule_id) || '').toUpperCase();
        const act = String((v && v.action) || '').toUpperCase();
        return rid === 'IEF_YIELD_ALERT' || act === 'YIELDS_RISING_RISK';
    };
    const hardVetoes = vetoes.filter((v) => !isYieldCaution(v));
    const yieldVetoes = vetoes.filter((v) => isYieldCaution(v));
    hardVetoes.slice(0, 2).forEach((v) => {
        const msg = _abEscHtml(_stripRuleIds(v.reason || _friendlyEnum(v.action) || 'Market risk guard is active — review stops before adding risk.'));
        items.push({
            rank: 1,
            severity: 'severity-critical',
            title: 'Risk guard active',
            desc: msg,
            btnLabel: 'Review risk',
            action: 'view',
            arg: 'portfolio',
        });
    });
    yieldVetoes.slice(0, 1).forEach((v) => {
        const msg = _abEscHtml(_stripRuleIds(v.reason || _friendlyEnum(v.action) || 'Bond yields rising — caution on rate-sensitive entries.'));
        items.push({
            rank: 1.5,
            severity: 'severity-warn',
            title: 'Bond / Yield warning',
            desc: `${msg} (Advisory caution — not a hard trade veto.)`,
            btnLabel: 'Review risk',
            action: 'view',
            arg: 'portfolio',
        });
    });

    // 2. Tier-1 Macro Calendar Shield
    const macroCal = data.macro_calendar && typeof data.macro_calendar === 'object' ? data.macro_calendar : null;
    if (macroCal && macroCal.shield_active && macroCal.next_event) {
        const ne = macroCal.next_event;
        const evNameRaw = String(ne.name || 'Major Economic Release');
        const evName = _abEscHtml(evNameRaw);
        const hrsTxt = ne.hours_away != null ? ` in ${Number(ne.hours_away).toFixed(0)}h` : '';
        items.push({
            rank: 2,
            severity: 'severity-warn',
            title: `Macro protection (${evName}${hrsTxt})`,
            desc: 'Major news window ahead — trailing stops tighten automatically by 50% to protect gains.',
            btnLabel: 'Inspect macro',
            action: 'chat',
            arg: `Explain the upcoming ${evNameRaw}${hrsTxt} and how the current volatility regime affects my holdings.`,
        });
    }

    // 2b. Advisory Multi-Asset HMM Regime Early Warning (ranked advisory after hard vetoes/filings/rotation)
    const hmm = data.colab_regime_hmm && typeof data.colab_regime_hmm === 'object' ? data.colab_regime_hmm : null;
    if (hmm && hmm.loaded && hmm.stress_early_warning) {
        const stLbl = _abEscHtml(String(hmm.current_state || '').replace(/_/g, ' '));
        const p5d = Number(hmm.p_stress_or_crisis_5d_pct || 0).toFixed(0);
        const corrTxt = hmm.correlation_spike_warning
            ? ` · Cross-sector correlation spike (20d avg ${Number(hmm.avg_corr_20d || 0).toFixed(2)}, z=${Number(hmm.corr_zscore || 0).toFixed(1)})`
            : '';
        items.push({
            rank: 4.5,
            severity: hmm.current_state === 'CRISIS_CONTAGION' ? 'severity-critical' : 'severity-warn',
            title: `HMM Regime Early Warning (${stLbl})`,
            desc: `Advisory 4-state HMM estimates ${p5d}% 5-day stress/crisis probability${corrTxt}.`,
            btnLabel: 'Open Research',
            action: 'view',
            arg: 'research',
        });
    }

    // 3. SEC Filing / Dilution Risk (Colab SEC NLP + Live 72h EDGAR warnings)
    // Only tickers the owner holds or watches count. The Colab bundle can carry stale or scout
    // symbols, and secDilutionCache fills for any ticker whose details were opened.
    const trackedSet = new Set(heldSet);
    if (_currentWatchlistSet instanceof Set) _currentWatchlistSet.forEach((t) => trackedSet.add(t));
    const isTracked = (sym) => trackedSet.has(String(sym || '').trim().toUpperCase());
    const nlpTickers = (data.colab_sec_nlp && data.colab_sec_nlp.tickers) || {};
    const riskSyms = [];
    Object.keys(nlpTickers).forEach((sym) => {
        const info = nlpTickers[sym];
        if (!isTracked(sym) || !info || typeof info !== 'object' || info.owner_dismissal) return;
        if (info.going_concern_flag || info.offering_overhang_flag || Number(info.dilution_risk_score || 0) >= 60) {
            riskSyms.push({ sym: String(sym).trim().toUpperCase(), score: Number(info.dilution_risk_score || 0) });
        }
    });
    if (typeof secDilutionCache === 'object' && secDilutionCache) {
        Object.keys(secDilutionCache).forEach((sym) => {
            const symU = String(sym).trim().toUpperCase();
            if (!isTracked(symU)) return;
            if (secDilutionCache[sym] && secDilutionCache[sym].dilution_warning_72h && !riskSyms.some((x) => x.sym === symU)) {
                riskSyms.push({ sym: symU, score: 80 });
            }
        });
    }
    if (riskSyms.length > 0) {
        const sortedRisk = riskSyms.sort((a, b) => b.score - a.score);
        const top = sortedRisk[0];
        const safeSym = _abEscHtml(top.sym);
        const allSymsEsc = sortedRisk.map((x) => _abEscHtml(x.sym)).join(', ');
        const filingDesc = sortedRisk.length === 1
            ? `${safeSym} shows dilution or financing filing risk. Review filings before sizing up.`
            : `${allSymsEsc} — ${sortedRisk.length} stock(s) show dilution or financing filing risk. Review filings before sizing up.`;
        items.push({
            rank: 3,
            severity: 'severity-warn',
            title: `Filing Risk Notice (${safeSym})`,
            desc: filingDesc,
            btnLabel: `Review ${safeSym}`,
            action: 'details',
            arg: top.sym,
        });
    }

    // 3.5 Sector Rotation Early Warning (advisory only)
    const rot = _getSectorRotationStatus();
    if (rot && rot.available) {
        const heldRotWarnings = Array.isArray(rot.held_outflow_warnings) ? rot.held_outflow_warnings : [];
        if (heldRotWarnings.length > 0) {
            const topW = heldRotWarnings[0];
            const safeSec = _abEscHtml(String(topW.sector || topW.etf || 'Sector'));
            const safeSyms = _abEscHtml((topW.tickers || []).join(', '));
            items.push({
                rank: 3.5,
                severity: 'severity-warn',
                title: `Sector outflow warning (${safeSec})`,
                desc: `5D short-term outflow: ${safeSec} (${_abEscHtml(topW.etf || '')}) is ${_fmtSignedPct(topW.rs_5d_pct, 1)} vs SPY (5D, strength ${Number(topW.strength_score || 0)}) — affects held ${safeSyms}.`,
                btnLabel: 'View rotation',
                action: 'rotation',
                arg: String(topW.sector || ''),
            });
        } else if (rot.state === 'WARNING' && rot.macro_tilt === 'DEFENSIVE_SHIFT') {
            items.push({
                rank: 3.5,
                severity: 'severity-warn',
                title: 'Defensive sector rotation active',
                desc: `Defensives leading offensive sectors by ${_fmtSignedPct(rot.defensive_tilt_5d_pct, 1)} (5D, rotation strength ${Number(rot.rotation_index || 0)}/100).`,
                btnLabel: 'View rotation',
                action: 'rotation',
                arg: '',
            });
        }
    }

    // 4. Held Position Profit-Taking / Overheated Check (report ALL stretched holdings, grouped compactly)
    const peakHeldList = tickers.filter((t) => {
        const sym = String((t && t.ticker) || '').toUpperCase();
        const peakStatus = t && t.fib_forecast && t.fib_forecast.daily_peak_status;
        return heldSet.has(sym) && (peakStatus === 'AT_PEAK_RESISTANCE' || peakStatus === 'PEAK_EXHAUSTED' || peakStatus === 'PARABOLIC_BLOW_OFF' || Number(t.rsi) >= 75);
    }).sort((a, b) => (Number(b && b.rsi) || 0) - (Number(a && a.rsi) || 0));
    if (peakHeldList.length === 1) {
        const peakHeld = peakHeldList[0];
        const safeSym = _abEscHtml(String(peakHeld.ticker).toUpperCase());
        const rsiVal = Number.isFinite(Number(peakHeld.rsi)) ? ` (RSI ${Number(peakHeld.rsi).toFixed(0)})` : '';
        items.push({
            rank: 4,
            severity: 'severity-warn',
            title: `${safeSym} stretched near peak${rsiVal}`,
            desc: 'Consider checking your scale-out limit levels or tightening trailing protection.',
            btnLabel: 'Open exit plan',
            action: 'plan',
            arg: safeSym,
        });
    } else if (peakHeldList.length > 1) {
        const leadSym = String(peakHeldList[0].ticker).toUpperCase();
        const summarySyms = peakHeldList.map((t) => {
            const sym = String(t.ticker).toUpperCase();
            return Number.isFinite(Number(t.rsi)) ? `${sym} (RSI ${Number(t.rsi).toFixed(0)})` : sym;
        }).join(', ');
        items.push({
            rank: 4,
            severity: 'severity-warn',
            title: `${peakHeldList.length} holdings stretched near peak`,
            desc: `${_abEscHtml(summarySyms)} — review scale-out limits or trailing protection.`,
            btnLabel: `Exit plan (${_abEscHtml(leadSym)})`,
            action: 'plan',
            arg: leadSym,
        });
    }

    // 5. Stock Finder Ideas Ready
    const scoutCandidates = _getQuantScoutCandidates();
    if (scoutCandidates.length > 0) {
        const topCand = scoutCandidates[0];
        const topSym = _abEscHtml(String(topCand.ticker || '').toUpperCase());
        const topScore = Number.isFinite(Number(topCand.composite_score)) ? Number(topCand.composite_score).toFixed(0) : '—';
        items.push({
            rank: 5,
            severity: 'severity-opportunity',
            title: `${scoutCandidates.length} stock ideas ready (${topSym} · ${topScore})`,
            desc: 'Broad 500+ stock screen found low-correlation setups you can promote directly to your Watchlist.',
            btnLabel: 'Inspect ideas',
            action: 'discovery',
            arg: '',
        });
    }

    // 6. Colab Setup Notice (only if setup is needed and nothing critical took all 4 slots)
    const colabStatus = _getColabStatus();
    const tr = colabStatus && colabStatus.transport ? colabStatus.transport : null;
    if (tr && !tr.ready && tr.mode !== 'offline') {
        items.push({
            rank: 6,
            severity: 'severity-info',
            title: 'Cloud research setup required',
            desc: 'Automatic Google Colab GPU scans need one-time `uv` install or an offline JSON calibration upload.',
            btnLabel: 'Show setup',
            action: 'colab',
            arg: '',
        });
    }

    if (items.length === 0) {
        listEl.innerHTML = '<div class="action-brief-empty">All clear — no urgent risk alerts or overheated holdings right now. Review your holdings or ask the AI Council for a market briefing.</div>';
        return;
    }

    const sortedItems = items.sort((a, b) => (a.rank || 99) - (b.rank || 99));
    const maxVisible = 4;
    const shownItems = _briefShowAll ? sortedItems : sortedItems.slice(0, maxVisible);
    const hiddenCount = Math.max(0, sortedItems.length - maxVisible);
    const overflowHtml = hiddenCount > 0
        ? `<div class="action-brief-overflow"><button type="button" class="brief-overflow-btn" data-brief-expand-all="true" aria-expanded="${_briefShowAll ? 'true' : 'false'}">${_briefShowAll ? 'Show fewer' : `+${hiddenCount} more item${hiddenCount === 1 ? '' : 's'}`}</button></div>`
        : '';

    listEl.innerHTML = shownItems.map((it) => `
        <div class="action-brief-item ${it.severity}">
            <div class="action-brief-copy">
                <strong>${it.title}</strong>
                <span title="${it.desc}">${it.desc}</span>
            </div>
            <button type="button" class="brief-action-btn" data-brief-action="${_abEscHtml(it.action)}" data-brief-arg="${_abEscHtml(it.arg)}">${_abEscHtml(it.btnLabel)}</button>
        </div>
    `).join('') + overflowHtml;
}

// Opens Opportunities on the Stock Finder tab, where the cloud Stock Finder's ideas are listed.
function showStockIdeas() {
    if (typeof setWorkspaceView === 'function') setWorkspaceView('opportunities');
    const tab = document.querySelector('#scout-content [data-panel-tab="scout-quant"]');
    if (tab && tab.getAttribute('aria-selected') !== 'true') tab.click();
    const target = document.getElementById('scout-content');
    if (target && typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'start' });
}

(function _bindActionBriefDom() {
    document.addEventListener('click', (ev) => {
        const briefBtn = ev.target && ev.target.closest ? ev.target.closest('#action-brief-list button[data-brief-action]') : null;
        if (!briefBtn) return;
        _briefActionClick(briefBtn.getAttribute('data-brief-action') || '', briefBtn.getAttribute('data-brief-arg') || '');
    });

    document.addEventListener('click', (ev) => {
        const expandBriefBtn = ev.target && ev.target.closest ? ev.target.closest('[data-brief-expand-all]') : null;
        if (!expandBriefBtn) return;
        _briefShowAll = !_briefShowAll;
        renderActionBrief(_lastBriefState || (typeof _lastRenderState !== 'undefined' ? _lastRenderState : null), _lastBriefAnalytics || (typeof _lastQuantAnalytics !== 'undefined' ? _lastQuantAnalytics : null));
    });

    document.addEventListener('click', (ev) => {
        const link = ev.target && ev.target.closest ? ev.target.closest('[data-show-stock-ideas]') : null;
        if (!link) return;
        ev.preventDefault();
        showStockIdeas();
    });
})();

window.renderActionBrief = renderActionBrief;
window.showStockIdeas = showStockIdeas;

window.ActionBrief = Object.freeze({
    isExpanded: () => _briefShowAll,
    renderActionBrief,
    briefActionClick: _briefActionClick,
    showStockIdeas,
});
