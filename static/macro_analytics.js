// Header Macro/Regime/Bond Pills, SEC Filing Badges & Analytics Coordinator: single owner of
// the header Volatility Regime, Macro Calendar, and Rates+Credit Bond Stress pills, SEC 72h
// EDGAR + Colab SEC NLP badges, and /api/analytics + /api/analytics/backtest polling.
// Loaded after portfolio.js and before app.js so all functions and lexical bindings
// (_lastQuantAnalytics, _lastBacktestSummary, _lastAnalyticsError, secDilutionCache) are
// defined before app.js init().
//
// Uses from app.js / positions_analytics.js, only inside runtime functions:
// _escAlertHtml, renderQuantAnalyticsPanel.

const API_BASE_MACRO = '/api';
let _lastAnalyticsError = null;

function _maEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function updateVolatilityRegimePill(state) {
    const pill = document.getElementById('volatility-regime-pill');
    if (!pill) return;
    const tickers = Array.isArray(state && state.tickers) ? state.tickers : [];
    const regimeSample = tickers.find(t => t && t.volatility_regime) || null;
    const analyticsRegime =
        (state && state.precomputed_analytics && state.precomputed_analytics.regime && state.precomputed_analytics.regime.volatility_state) ||
        (_lastQuantAnalytics && _lastQuantAnalytics.regime && _lastQuantAnalytics.regime.volatility_state) ||
        '';
    // The rows' volatility_regime only describes the VIX level, so it is used until the market regime has loaded.
    const rawRegime = String(analyticsRegime || (regimeSample && regimeSample.volatility_regime) || '').trim();
    const upper = rawRegime.toUpperCase();

    let cls = 'regime-unknown';
    if (/CRISIS|EXTREME|PANIC|STRESS|HIGH|BEAR_VOLATILE/.test(upper)) {
        cls = 'regime-crisis';
    } else if (/ELEVATED|CAUTION|MODERATE|GUARDED|BEAR_QUIET|BULL_VOLATILE/.test(upper)) {
        cls = 'regime-elevated';
    } else if (/NORMAL|LOW|CALM|STABLE|BULL_QUIET/.test(upper)) {
        cls = 'regime-normal';
    }

    pill.textContent = _friendlyRegimeLabel(upper);
    pill.className = `regime-pill ${cls}`;
    pill.setAttribute('data-regime', upper || '');
    const vixVal = regimeSample && Number.isFinite(Number(regimeSample.vix_price))
        ? `VIX: ${Number(regimeSample.vix_price).toFixed(2)}`
        : '';
    const vixyRoc = regimeSample && Number.isFinite(Number(regimeSample.vixy_roc))
        ? `VIXY RoC: ${Number(regimeSample.vixy_roc).toFixed(2)}%`
        : '';
    const hmmInfo = (_lastQuantAnalytics && _lastQuantAnalytics.colab_regime_hmm && _lastQuantAnalytics.colab_regime_hmm.loaded)
        ? _lastQuantAnalytics.colab_regime_hmm
        : null;
    const hmmTip = hmmInfo
        ? `HMM: ${hmmInfo.current_state} (5d stress ${Number(hmmInfo.p_stress_or_crisis_5d_pct || 0).toFixed(0)}%, corr z=${Number(hmmInfo.corr_zscore || 0).toFixed(1)})`
        : '';
    const tooltip = ['Volatility Regime', rawRegime || 'Pending', vixVal, vixyRoc, hmmTip].filter(Boolean).join(' · ');
    pill.title = tooltip;

    const moodEl = document.getElementById('brief-mood-summary');
    if (moodEl) {
        let friendlyMood = 'Checking market tone…';
        if (/CRISIS|EXTREME|PANIC|STRESS|HIGH|BEAR_VOLATILE/.test(upper)) {
            friendlyMood = 'High Risk — Defensive Posture';
        } else if (/ELEVATED|CAUTION|MODERATE|GUARDED|BEAR_QUIET|BULL_VOLATILE/.test(upper)) {
            friendlyMood = 'Cautious — Elevated Volatility';
        } else if (/BULL_QUIET|NORMAL|LOW|CALM|STABLE/.test(upper)) {
            friendlyMood = 'Calm Uptrend — Normal Risk';
        } else if (upper) {
            friendlyMood = `Market Tone: ${_friendlyRegimeLabel(upper)}`;
        }
        moodEl.textContent = friendlyMood;
    }
}

// Plain-English label for a volatility-regime enum (raw value stays in the pill's title/data-regime).
function _friendlyRegimeLabel(upper) {
    const raw = String(upper || '').trim().toUpperCase();
    if (!raw) return '—';
    const known = {
        BEAR_VOLATILE: 'Bearish · Volatile',
        BEAR_QUIET: 'Bearish · Quiet',
        BULL_VOLATILE: 'Bullish · Volatile',
        BULL_QUIET: 'Bullish · Calm',
        ELEVATED_VOLATILITY: 'Elevated volatility',
    };
    if (known[raw]) return known[raw];
    const words = raw.replace(/_/g, ' ').toLowerCase();
    return words.charAt(0).toUpperCase() + words.slice(1);
}

// ─── Phase 3: Quant Analytics, Decision Backtest & SEC 72h Dilution Badges ───
const secDilutionCache = {};
const secDilutionInFlight = new Set();
const _SEC_ETF_SKIP = new Set(['SPY', 'QQQ', 'IWM', 'DIA', 'VIXY', 'IEF', 'UUP', 'GDX']);
let _lastQuantAnalytics = null;
let _lastBacktestSummary = null;

function _buildSecBadgeHtml(sym) {
    const key = String(sym || '').trim().toUpperCase();
    const info = secDilutionCache[key];
    if (!info || !info.dilution_warning_72h) return '';
    const filings = Array.isArray(info.filings) ? info.filings : [];
    const dil = filings.find(f => f && f.is_dilution_form) || filings[0] || {};
    const form = _maEscHtml(info.latest_dilution_form || dil.form || 'DILUTION');
    const fdate = _maEscHtml(info.latest_dilution_date || dil.filing_date || '');
    const rawUrl = String(dil.url || '');
    const safeUrl = /^https:\/\/[^\s"'<>]+$/i.test(rawUrl)
        ? rawUrl
        : `https://www.sec.gov/edgar/searchedgar/companysearch`;
    const title = fdate
        ? `SEC 72h dilution filing (${form} filed ${fdate}) — opens EDGAR`
        : `SEC 72h dilution filing (${form}) — opens EDGAR`;
    return `<a class="sec-dilution-badge" href="${_maEscHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" title="${title}">⚠️ SEC ${form}</a>`;
}

function _buildSecNlpBadgeHtml(sym) {
    const key = String(sym || '').trim().toUpperCase();
    const info = _lastQuantAnalytics && _lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.tickers
        ? _lastQuantAnalytics.colab_sec_nlp.tickers[key]
        : null;
    if (!info || typeof info !== 'object') return '';
    const rawDilution = info.dilution_risk_score;
    const hasDilution = rawDilution !== null && rawDilution !== undefined && rawDilution !== '' && Number.isFinite(Number(rawDilution));
    const dilution = hasDilution ? Number(rawDilution) : null;
    const sentiment = Number(info.catalyst_sentiment || 0);
    const overhang = Boolean(info.offering_overhang_flag);
    const goingConcern = Boolean(info.going_concern_flag);
    const dismissal = info.owner_dismissal && typeof info.owner_dismissal === 'object' ? info.owner_dismissal : null;
    if (dilution === null && !overhang && !goingConcern && !dismissal && !(sentiment >= 0.35)) return '';
    const staleTxt = info.stale ? ' [STALE]' : '';
    const snippets = Array.isArray(info.evidence_snippets) ? info.evidence_snippets : [];
    const snipPreview = snippets.length ? ` | ${String(snippets[0])}` : '';
    // model_used lives on the artifact, not on each ticker entry.
    const model = String((_lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.model_used) || info.model_used || 'FinBERT');
    const aiRead = _aiFilingRead(info);

    let cls = 'sec-nlp-badge';
    let label = dilution !== null ? `Filing risk ${dilution.toFixed(0)}` : 'Filing risk flag';
    if (dismissal) {
        cls += ' is-dismissed';
        label += ' · dismissed';
    } else if (goingConcern || overhang || (dilution !== null && dilution >= 60)) {
        cls += ' risk-high';
    } else if (sentiment >= 0.35) {
        cls += ' catalyst-pos';
        label = `Filings positive +${sentiment.toFixed(2)}`;
    }
    if (info.stale) cls += ' is-stale';

    const flags = [overhang ? 'share-offering overhang' : '', goingConcern ? 'going-concern warning' : ''].filter(Boolean).join(', ');
    const riskText = dilution !== null ? `dilution risk ${dilution.toFixed(1)}/100 (higher = more likely to issue new shares)` : 'dilution risk score unavailable';
    const tip = `SEC filing analysis: ${riskText}`
        + ` · catalyst tone ${sentiment.toFixed(2)}${flags ? ` · flags: ${flags}` : ''}`
        + ` · model ${model}${staleTxt}${snipPreview}`
        + (aiRead ? ` || ${aiRead.text}` : '')
        + (dismissal ? ` || You dismissed this: ${String(dismissal.reason || '')} (returns if a new SEC filing appears)` : '');
    if (aiRead && aiRead.disagree) cls += ' ai-disagrees';
    return `<span class="${cls}" title="${_maEscHtml(tip)}">${_maEscHtml(label)}${aiRead && aiRead.disagree ? ' ⚠' : ''}</span>`;
}

// Advisory open-weight LLM read of a ticker's filings (sec_nlp llm_* fields), or null.
// It never replaces the rule-based dilution score; a large gap between the two is surfaced.
const _AI_FILING_FLAG_LABELS = {
    atm_program: 'at-the-market share sales',
    shelf_registration: 'shelf registration',
    warrants: 'warrants',
    convertible_notes: 'convertible notes',
    reverse_split: 'reverse split',
    going_concern: 'going-concern warning',
};

function _aiFilingRead(info) {
    if (!info || typeof info.llm_summary !== 'string' || !info.llm_summary.trim()) return null;
    const severity = Number(info.llm_severity);
    const ruleScore = Number(info.dilution_risk_score);
    const flags = (Array.isArray(info.llm_flags) ? info.llm_flags : [])
        .map((f) => _AI_FILING_FLAG_LABELS[f]).filter(Boolean);
    const disagree = Number.isFinite(severity) && Number.isFinite(ruleScore) && Math.abs(severity - ruleScore) > 30;
    const text = `AI read (advisory): ${info.llm_summary.trim()}`
        + (flags.length ? ` · ${flags.join(', ')}` : '')
        + (Number.isFinite(severity) ? ` · AI severity ${Math.round(severity)}/100` : '')
        + (disagree ? ' · Models disagree — read the filing' : '');
    return { text, summary: info.llm_summary.trim(), severity: Number.isFinite(severity) ? Math.round(severity) : null, disagree };
}

function _injectSecBadgeForSymbol(sym) {
    const key = String(sym || '').trim().toUpperCase();
    const badgeHtml = _buildSecBadgeHtml(key);
    if (!badgeHtml) return;
    document.querySelectorAll(`td.ticker-cell[data-sec-ticker="${CSS.escape(key)}"]`).forEach((cell) => {
        const existing = cell.querySelector('.sec-dilution-badge');
        if (existing) existing.remove();
        cell.insertAdjacentHTML('beforeend', badgeHtml);
    });
}

function prefetchSecDilutionBadges(symbols) {
    if (!Array.isArray(symbols)) return;
    symbols.forEach((rawSym) => {
        const sym = String(rawSym || '').trim().toUpperCase();
        if (!sym || sym.startsWith('^') || _SEC_ETF_SKIP.has(sym)) return;
        if (Object.prototype.hasOwnProperty.call(secDilutionCache, sym) || secDilutionInFlight.has(sym)) return;
        secDilutionInFlight.add(sym);
        fetch(`${API_BASE_MACRO}/analytics/sec/${encodeURIComponent(sym)}`)
            .then((res) => (res && res.ok ? res.json() : null))
            .then((data) => {
                if (data && typeof data === 'object') {
                    secDilutionCache[sym] = data;
                    if (data.dilution_warning_72h) _injectSecBadgeForSymbol(sym);
                }
            })
            .catch(() => { /* fail-open quietly if SEC lookup offline */ })
            .finally(() => {
                secDilutionInFlight.delete(sym);
            });
    });
}

function updateMacroCalendarPill(macroCal) {
    const pill = document.getElementById('macro-calendar-pill');
    if (!pill || !macroCal || typeof macroCal !== 'object') return;
    const nextEv = macroCal.next_event;
    if (!nextEv || !nextEv.name) {
        pill.className = 'macro-cal-pill macro-cal-clear';
        pill.textContent = '📅 Clear';
        pill.title = 'No upcoming Tier-1 macro releases queued';
        return;
    }
    const shortName = String(nextEv.name)
        .replace(' Rate Decision', '')
        .replace('Non-Farm Payrolls', 'NFP')
        .replace('US ', '');
    const hrs = Number(nextEv.hours_away);
    let timeTag = '';
    if (nextEv.in_release_window || (Number.isFinite(hrs) && hrs <= 0)) {
        timeTag = 'LIVE';
    } else if (Number.isFinite(hrs)) {
        if (hrs < 1) {
            timeTag = `${Math.max(1, Math.round(hrs * 60))}m`;
        } else if (hrs < 48) {
            timeTag = `${Math.round(hrs)}h`;
        } else {
            timeTag = `${Math.round(hrs / 24)}d`;
        }
    }
    if (macroCal.shield_active) {
        pill.className = 'macro-cal-pill macro-cal-shield';
        pill.textContent = `🛡️ ${shortName} ${timeTag} · stops tightened`.trim();
    } else {
        pill.className = 'macro-cal-pill macro-cal-clear';
        pill.textContent = `📅 ${shortName} ${timeTag}`.trim();
    }
    const upcomingLines = (Array.isArray(macroCal.upcoming_events) ? macroCal.upcoming_events : [])
        .map((e) => `${e.name}: ${e.date} ${e.time_et} ET (${e.hours_away}h)`)
        .join(' | ');
    pill.title = `${macroCal.shield_active ? 'Macro shield active: trailing-stop distance cut by 50% ahead of this event · ' : ''}${upcomingLines}`;
}

// Rates + Credit Stress pill: 10Y Treasury yield (US Treasury) vs High Yield spread (FRED API), daily. Input to rule A-3.
const BOND_STRESS_LABELS = {
    CALM: { cls: 'bond-stress-calm', text: '🏦 Calm' },
    WATCH: { cls: 'bond-stress-watch', text: '⚠️ Watch' },
    WARNING: { cls: 'bond-stress-warning', text: '🚨 Rates + spreads ↑' },
    UNAVAILABLE: { cls: 'bond-stress-unavailable', text: '🏦 —' },
};

function _signedBp(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return '?';
    return `${n > 0 ? '+' : ''}${n}bp`;
}

function updateBondStressPill(status) {
    const pill = document.getElementById('bond-stress-pill');
    if (!pill) return;
    const data = status && typeof status === 'object' ? status : {};
    const state = Object.prototype.hasOwnProperty.call(BOND_STRESS_LABELS, data.state) ? data.state : 'UNAVAILABLE';
    const look = BOND_STRESS_LABELS[state];
    pill.className = `macro-cal-pill ${look.cls}`;
    pill.setAttribute('data-state', state);
    const series = data.series && typeof data.series === 'object' ? data.series : {};
    const y = series.DGS10 || {};
    const s = series.BAMLH0A0HYM2 || {};
    if (state === 'UNAVAILABLE') {
        pill.textContent = look.text;
        pill.title = `Rates + credit stress unavailable${data.reason ? `: ${data.reason}` : ''}`;
        return;
    }
    pill.textContent = state === 'CALM' ? look.text : `${look.text} ${_signedBp(y.change_bp)} / ${_signedBp(s.change_bp)}`;
    const n = data.lookback_obs || 20;
    const th = data.thresholds || {};
    const lines = [
        `Over the last ${n} trading days (daily; 10Y from the US Treasury, spread from FRED):`,
        `10Y Treasury yield: ${y.prior_pct}% → ${y.latest_pct}% (${_signedBp(y.change_bp)}, as of ${y.latest_date})`,
        `High Yield spread: ${s.prior_pct}% → ${s.latest_pct}% (${_signedBp(s.change_bp)}, as of ${s.latest_date})`,
        `Watch: yield ≥ +${(th.watch || {}).yield_bp}bp and spread ≥ +${(th.watch || {}).spread_bp}bp · Warning: yield ≥ +${(th.warning || {}).yield_bp}bp and spread ≥ +${(th.warning || {}).spread_bp}bp`,
        'Both rising together = bonds and credit selling off at once. Rule A-3 limits new buys on Watch and Warning; it never forces sells or moves stops.',
    ];
    pill.title = lines.join('\n');
}

// Plain-English line for new_buy_limits (A-3 rates + credit stress cap vs ENH_47 macro shield); '' when unrestricted.
function _newBuyLimitText(limits) {
    if (!limits || typeof limits !== 'object') return '';
    const cap = Number(limits.size_cap);
    const parts = [];
    if (Number.isFinite(cap) && cap < 1) {
        const why = limits.binding_rule === 'A-3'
            ? 'bonds and credit are selling off together'
            : (limits.binding_rule === 'ENH_47' ? 'a major macro release is close' : 'a risk rule is active');
        parts.push(`New buys capped at ${Math.round(cap * 100)}% of normal size (${why}).`);
    }
    const blocked = Array.isArray(limits.blocked_setups) ? limits.blocked_setups : [];
    if (blocked.length) {
        parts.push(`No new breakout or episodic-pivot buys while the Bonds warning is on.`);
    }
    return parts.join(' ');
}

async function refreshBondStressPill() {
    try {
        const res = await fetch(`${API_BASE_MACRO}/analytics/bond_stress`);
        if (!res.ok) return;
        updateBondStressPill(await res.json());
    } catch (e) { /* offline: keep last state */ }
}

let _analyticsLiveInFlight = false;
let _lastAnalyticsLiveFetchMs = 0;
let _lastAnalyticsStateStamp = '';

function _analyticsHasUnpricedPositions(analytics, liveState) {
    const positions = analytics && Array.isArray(analytics.positions) ? analytics.positions : [];
    if (!positions.length) return !analytics;
    const tickers = liveState && Array.isArray(liveState.tickers) ? liveState.tickers : [];
    const pricedSet = new Set();
    tickers.forEach((t) => {
        if (t && t.ticker && t.price_validity === 'VALID' && Number(t.price) > 0) {
            pricedSet.add(String(t.ticker).trim().toUpperCase());
        }
    });
    return positions.some((p) => {
        if (!p || !p.ticker) return false;
        const tr = p.tranches || {};
        const hasTranches = Boolean(tr['25pct'] || tr['50pct']);
        return !hasTranches && pricedSet.has(String(p.ticker).trim().toUpperCase());
    });
}

let _analyticsLivePromise = null;

function _renderAnalyticsErrorState(reason) {
    const panel = document.getElementById('analytics-quant-panel');
    if (!panel) return;
    if (_lastQuantAnalytics) {
        renderQuantAnalyticsPanel(_lastQuantAnalytics, _lastBacktestSummary);
        return;
    }
    panel.innerHTML = `<div class="quant-error-state" role="alert">`
        + `<div class="quant-veto-item">⚠️ Portfolio analytics unavailable (${_maEscHtml(reason || 'network error')}). No values fabricated.</div>`
        + `<button type="button" class="glow-btn outline mini" data-retry-analytics="true">↻ Retry analytics</button>`
        + `</div>`;
}

// Fetches /api/analytics and re-renders. Routine polls skip if a fetch is already running.
// `force` (used after a portfolio save) instead waits for that fetch — which may have started
// before the save and so miss new holdings — and then fetches again, so the result is
// guaranteed to reflect the save (e.g. Plan buttons for newly synced tickers).
async function refreshQuantAnalyticsLive(options = {}) {
    const force = Boolean(options && options.force);
    if (_analyticsLiveInFlight) {
        if (!force) return;
        // Wait out any fetch(es) already running; one started after this call by another
        // forced caller also post-dates the save, so reusing it is enough.
        const startedBefore = _analyticsLivePromise;
        try { await startedBefore; } catch (_) { /* handled inside the fetch */ }
        if (_analyticsLiveInFlight && _analyticsLivePromise !== startedBefore) {
            try { await _analyticsLivePromise; } catch (_) { /* handled inside the fetch */ }
            return;
        }
    }
    _analyticsLiveInFlight = true;
    _analyticsLivePromise = (async () => {
        try {
            const res = await fetch(`${API_BASE_MACRO}/analytics`);
            _lastAnalyticsLiveFetchMs = Date.now();
            if (res && res.ok) {
                _lastQuantAnalytics = await res.json();
                window._lastQuantAnalytics = _lastQuantAnalytics;
                _lastAnalyticsError = null;
                renderQuantAnalyticsPanel(_lastQuantAnalytics, _lastBacktestSummary);
            } else {
                _lastAnalyticsError = `HTTP ${(res && res.status) || 'error'}`;
                _renderAnalyticsErrorState(_lastAnalyticsError);
            }
        } catch (err) {
            _lastAnalyticsLiveFetchMs = Date.now();
            _lastAnalyticsError = (err && err.message) || 'network error';
            _renderAnalyticsErrorState(_lastAnalyticsError);
        } finally {
            _analyticsLiveInFlight = false;
            _analyticsLivePromise = null;
        }
    })();
    await _analyticsLivePromise;
}

let _lastBacktestFetchMs = 0;
let _backtestFetchInFlight = false;

async function fetchAnalyticsAndBacktest() {
    if (_backtestFetchInFlight) return;
    _backtestFetchInFlight = true;
    try {
        const [aRes, bRes] = await Promise.allSettled([
            fetch(`${API_BASE_MACRO}/analytics`),
            fetch(`${API_BASE_MACRO}/analytics/backtest`),
        ]);
        if (aRes.status === 'fulfilled' && aRes.value && aRes.value.ok) {
            _lastQuantAnalytics = await aRes.value.json();
            window._lastQuantAnalytics = _lastQuantAnalytics;
            _lastAnalyticsError = null;
            _lastAnalyticsLiveFetchMs = Date.now();
        } else {
            const status = aRes.status === 'fulfilled' && aRes.value ? `HTTP ${aRes.value.status}` : ((aRes.reason && aRes.reason.message) || 'network error');
            _lastAnalyticsError = status;
        }
        if (bRes.status === 'fulfilled' && bRes.value && bRes.value.ok) {
            _lastBacktestSummary = await bRes.value.json();
        }
        _lastBacktestFetchMs = Date.now();
        if (_lastQuantAnalytics || _lastBacktestSummary) {
            renderQuantAnalyticsPanel(_lastQuantAnalytics, _lastBacktestSummary);
        } else if (_lastAnalyticsError) {
            _renderAnalyticsErrorState(_lastAnalyticsError);
        }
    } catch (err) {
        _lastAnalyticsError = (err && err.message) || 'network error';
        _renderAnalyticsErrorState(_lastAnalyticsError);
    } finally {
        _backtestFetchInFlight = false;
    }
}

window.updateVolatilityRegimePill = updateVolatilityRegimePill;
window.updateMacroCalendarPill = updateMacroCalendarPill;
window.updateBondStressPill = updateBondStressPill;
window.refreshBondStressPill = refreshBondStressPill;
window.prefetchSecDilutionBadges = prefetchSecDilutionBadges;
window.refreshQuantAnalyticsLive = refreshQuantAnalyticsLive;
window.fetchAnalyticsAndBacktest = fetchAnalyticsAndBacktest;
window._renderAnalyticsErrorState = _renderAnalyticsErrorState;

window.MacroAnalytics = Object.freeze({
    getLastAnalytics: () => _lastQuantAnalytics,
    getLastBacktest: () => _lastBacktestSummary,
    getLastError: () => _lastAnalyticsError,
    updateVolatilityRegimePill,
    updateMacroCalendarPill,
    updateBondStressPill,
    refreshBondStressPill,
    prefetchSecDilutionBadges,
    refreshQuantAnalyticsLive,
    fetchAnalyticsAndBacktest,
    renderAnalyticsErrorState: _renderAnalyticsErrorState,
});

refreshBondStressPill();
// Treasury and FRED data are daily; the server refreshes every 6h. Re-poll every 10 minutes while visible.
setInterval(() => {
    if (document.visibilityState === 'visible') refreshBondStressPill();
}, 10 * 60 * 1000);
