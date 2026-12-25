const API_BASE = '/api';

// DOM Elements
const dTableBody = document.getElementById('table-body');
const dStatus = document.getElementById('market-status');
const dUpdated = document.getElementById('last-updated');
const dIndicator = document.getElementById('live-indicator');

// Progress Bar DOM Elements
const dProgressContainer = document.getElementById('initial-fetch-progress-container');
const dProgressPhase = document.getElementById('progress-phase-title');
const dProgressStatus = document.getElementById('progress-status-text');
const dProgressBar = document.getElementById('initial-fetch-progress-bar');
const dProgressPercent = document.getElementById('progress-bar-percent');
const dProgressDetails = document.getElementById('progress-ticker-details');
const dTableContainer = document.getElementById('main-data-table-container');


const dIndicesInput = document.getElementById('indices-input');
const dUpdateIndicesBtn = document.getElementById('update-indices-btn');
const dIStatus = document.getElementById('indices-status');
const dDynamicMacroCards = document.getElementById('dynamic-macro-cards');

let currentMacroTickers = [];
let MACRO_LABELS = {
    '^VIX': 'VOLATILITY',
    '^VVIX': '^VVIX',
    'VIXY': 'SHORT-TERM VIX',
    'IEF': 'TREASURY BOND',
    'UUP': 'US DOLLAR',
    'SPY': 'S&P 500',
    'QQQ': 'NASDAQ 100',
    'GDX': 'GOLD MINERS'
};
const MACRO_SUBTITLES = {
    '^VIX': 'Fear Index',
    '^VVIX': 'Vol of Vol',
    'VIXY': 'Short VIX',
    'IEF': '7-10Y Bond',
    'UUP': 'US Dollar',
    'SPY': 'S&P 500',
    'QQQ': 'Nasdaq 100',
    'IWM': 'Russell 2000',
    'DIA': 'Dow 30',
    'GDX': 'Gold Miners'
};
let latestTickersMap = {};
let _chartInspectorSym = ''; // ticker shown in the stock details panel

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

// In-page, accessible replacement for the browser's native confirm / alert / prompt popups:
// focus moves into the dialog, Tab stays inside it, Esc cancels, and focus returns to where it was.
function _gemDialog({
    message,
    confirmLabel = 'OK',
    cancelLabel = null,
    danger = false,
    inputPlaceholder = null,
    inputDefault = '',
    inputRequired = false,
    inputRequiredMsg = 'A value is required.',
}) {
    return new Promise((resolve) => {
        const isPrompt = inputPlaceholder !== null;
        const uid = `gem-dialog-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay active gem-dialog-overlay';
        overlay.setAttribute('role', isPrompt ? 'dialog' : 'alertdialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.setAttribute('aria-describedby', `${uid}-msg`);
        const box = document.createElement('div');
        box.className = 'modal gem-dialog';
        const msg = document.createElement('p');
        msg.id = `${uid}-msg`;
        msg.className = 'gem-dialog-msg';
        msg.textContent = String(message || '');
        box.appendChild(msg);

        let inputEl = null;
        let errEl = null;
        const focusables = [];
        if (isPrompt) {
            inputEl = document.createElement('input');
            inputEl.type = 'text';
            inputEl.className = 'gem-dialog-input';
            inputEl.placeholder = String(inputPlaceholder || '');
            inputEl.value = String(inputDefault || '');
            inputEl.setAttribute('aria-label', String(message || 'Input'));
            errEl = document.createElement('p');
            errEl.className = 'gem-dialog-error';
            errEl.setAttribute('role', 'alert');
            errEl.hidden = true;
            box.append(inputEl, errEl);
            focusables.push(inputEl);
        }

        const actions = document.createElement('div');
        actions.className = 'gem-dialog-actions';
        const buttons = [];
        if (cancelLabel) {
            const cancel = document.createElement('button');
            cancel.type = 'button';
            cancel.className = 'glow-btn outline mini gem-dialog-cancel';
            cancel.textContent = cancelLabel;
            cancel.addEventListener('click', () => close(isPrompt ? null : false));
            actions.appendChild(cancel);
            buttons.push(cancel);
            focusables.push(cancel);
        }
        const ok = document.createElement('button');
        ok.type = 'button';
        ok.className = `glow-btn mini gem-dialog-confirm${danger ? ' danger' : ''}`;
        ok.textContent = confirmLabel;
        const submit = () => {
            if (isPrompt) {
                const val = String(inputEl ? inputEl.value : '').trim();
                if (inputRequired && !val) {
                    if (errEl) {
                        errEl.textContent = inputRequiredMsg;
                        errEl.hidden = false;
                    }
                    if (inputEl) inputEl.focus();
                    return;
                }
                close(val);
            } else {
                close(true);
            }
        };
        ok.addEventListener('click', submit);
        actions.appendChild(ok);
        buttons.push(ok);
        focusables.push(ok);
        box.appendChild(actions);
        overlay.appendChild(box);

        if (inputEl) {
            inputEl.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    submit();
                }
            });
            inputEl.addEventListener('input', () => {
                if (errEl && !errEl.hidden) errEl.hidden = true;
            });
        }

        const prevFocus = document.activeElement;
        const onKey = (e) => {
            if (e.key === 'Escape') {
                e.preventDefault();
                e.stopImmediatePropagation();
                close(isPrompt ? null : false);
            } else if (e.key === 'Tab' && focusables.length) {
                const idx = focusables.indexOf(document.activeElement);
                const next = e.shiftKey ? (idx <= 0 ? focusables.length - 1 : idx - 1) : (idx + 1) % focusables.length;
                e.preventDefault();
                focusables[next].focus();
            }
        };
        function close(result) {
            document.removeEventListener('keydown', onKey, true);
            overlay.remove();
            if (prevFocus && typeof prevFocus.focus === 'function') {
                try { prevFocus.focus(); } catch (_) {}
            }
            resolve(result);
        }
        document.addEventListener('keydown', onKey, true);
        document.body.appendChild(overlay);
        if (inputEl) inputEl.focus();
        else (cancelLabel && danger ? buttons[0] : ok).focus();
    });
}

function gemConfirm(message, opts = {}) {
    return _gemDialog({
        message,
        confirmLabel: opts.confirmLabel || 'Confirm',
        cancelLabel: opts.cancelLabel || 'Cancel',
        danger: Boolean(opts.danger),
    });
}

function gemNotice(message) {
    return _gemDialog({ message, confirmLabel: 'OK' });
}

function gemPrompt(message, opts = {}) {
    return _gemDialog({
        message,
        confirmLabel: opts.confirmLabel || 'Submit',
        cancelLabel: opts.cancelLabel || 'Cancel',
        inputPlaceholder: opts.placeholder != null ? opts.placeholder : '',
        inputDefault: opts.defaultValue != null ? opts.defaultValue : '',
        inputRequired: opts.required !== false,
        inputRequiredMsg: opts.requiredMessage || 'A reason is required.',
    });
}
window.gemConfirm = gemConfirm;
window.gemNotice = gemNotice;
window.gemPrompt = gemPrompt;

// Rule IDs (ENH_72, MANDATE_36, ENH_16_E …) are for the LLM/rule engine, never the trader UI.
// Strips them from backend-supplied prose, e.g. "(ENH_57 exempts biotechs)" -> "(exempts biotechs)".
function _stripRuleIds(text) {
    return String(text == null ? '' : text)
        .replace(/\b(?:ENH|MANDATE|PROTOCOL)_\d+(?:_[A-Z0-9]+)*\b\s*(?:[:/·-]\s*)?/g, '')
        .replace(/\(\s*\)/g, '')
        .replace(/\(\s+/g, '(')
        .replace(/\s+\)/g, ')')
        .replace(/\s{2,}/g, ' ')
        .trim();
}

// "MANDATORY_50PCT_TRIM" -> "Mandatory 50% trim"
function _friendlyEnum(value) {
    const s = String(value || '').replace(/(\d+)PCT/gi, '$1%').replace(/_/g, ' ').trim().toLowerCase();
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

// ─── Workspace navigation (Today · Portfolio · Opportunities · Alerts · Research) ───
// Plain client-side view switching: every panel stays in the DOM (polling keeps rendering
// into it); only the active view is shown. Deep-linkable via #portfolio etc.
const WORKSPACE_VIEWS = ['today', 'portfolio', 'opportunities', 'alerts', 'research'];
let _activeWorkspaceView = 'today';

function _setClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) el.classList.add(cls);
    else el.classList.remove(cls);
}

function setWorkspaceView(view, opts = {}) {
    const target = WORKSPACE_VIEWS.includes(view) ? view : 'today';
    _activeWorkspaceView = target;
    WORKSPACE_VIEWS.forEach((v) => {
        const panel = document.getElementById(`view-${v}`);
        const tab = document.getElementById(`nav-${v}`);
        const on = v === target;
        if (panel) panel.hidden = !on;
        if (tab) {
            _setClass(tab, 'active', on);
            tab.setAttribute('aria-selected', on ? 'true' : 'false');
            tab.tabIndex = on ? 0 : -1;
        }
    });
    if (opts.updateHash !== false) {
        const hash = target === 'today' ? '' : `#${target}`;
        try {
            if ((window.location.hash || '') !== hash) {
                window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${hash}`);
            }
        } catch (_) {}
    }
    if (opts.focusTab) {
        const tab = document.getElementById(`nav-${target}`);
        if (tab) tab.focus();
    }
    if (target === 'portfolio' && typeof fetchAnalyticsAndBacktest === 'function') {
        const now = Date.now();
        if (!_backtestFetchInFlight && (_lastAnalyticsError || !(_lastBacktestFetchMs > 0) || (now - _lastBacktestFetchMs) >= 15000)) {
            fetchAnalyticsAndBacktest();
        }
    }
}

function _setNavBadge(view, count, title) {
    const badge = document.getElementById(`nav-badge-${view}`);
    if (!badge) return;
    const n = Number(count) || 0;
    badge.hidden = n <= 0;
    badge.textContent = n > 0 ? String(n) : '';
    if (title) badge.title = title;
}

function initWorkspaceNav() {
    const nav = document.getElementById('workspace-nav');
    if (nav && !nav._gemNavBound) {
        nav._gemNavBound = true;
        nav.addEventListener('click', (e) => {
            const tab = e.target && e.target.closest ? e.target.closest('.workspace-tab[data-view]') : null;
            if (tab) setWorkspaceView(tab.getAttribute('data-view'));
        });
        // Arrow keys move between tabs (WAI-ARIA tabs pattern).
        nav.addEventListener('keydown', (e) => {
            if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
            const idx = WORKSPACE_VIEWS.indexOf(_activeWorkspaceView);
            const next = WORKSPACE_VIEWS[(idx + (e.key === 'ArrowRight' ? 1 : WORKSPACE_VIEWS.length - 1)) % WORKSPACE_VIEWS.length];
            e.preventDefault();
            setWorkspaceView(next, { focusTab: true });
        });
    }
    window.name = 'gem-dashboard';  // lets Quant Terminal's "To dashboard" come back to this tab
    if (typeof openTradeDraft === 'function') openTradeDraft();  // may turn the hash into #portfolio
    const fromHash = String(window.location.hash || '').replace('#', '').toLowerCase();
    setWorkspaceView(WORKSPACE_VIEWS.includes(fromHash) ? fromHash : 'today', { updateHash: false });
    if (!window._gemHashBound) {
        window._gemHashBound = true;
        window.addEventListener('hashchange', () => {
            if (typeof openTradeDraft === 'function') openTradeDraft();
            const v = String(window.location.hash || '').replace('#', '').toLowerCase();
            setWorkspaceView(WORKSPACE_VIEWS.includes(v) ? v : 'today', { updateHash: false });
        });
    }
    // Any element with data-goto-view="alerts" (e.g. the alert bar's "+N more") switches views.
    if (!window._gemGotoViewBound) {
        window._gemGotoViewBound = true;
        document.addEventListener('click', (e) => {
            const link = e.target && e.target.closest ? e.target.closest('[data-goto-view]') : null;
            if (!link) return;
            e.preventDefault();
            setWorkspaceView(link.getAttribute('data-goto-view'));
        });
    }
    _initAppSettingsPopover();
}

function _initAppSettingsPopover() {
    const btn = document.getElementById('app-settings-btn');
    const pop = document.getElementById('app-settings-popover');
    const targetCheck = document.getElementById('target-check-status');
    if (!btn || !pop || btn._gemSettingsBound) return;
    btn._gemSettingsBound = true;
    const setOpen = (open) => {
        pop.hidden = !open;
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        _setClass(btn, 'active', open);
    };
    btn.addEventListener('click', (e) => {
        e.stopPropagation();
        setOpen(pop.hidden);
        if (!pop.hidden && targetCheck) {
            fetch('/api/target_check').then((r) => r.json())
                .then((d) => { targetCheck.textContent = d.last_result || ''; })
                .catch(() => { targetCheck.textContent = 'Could not load the last result.'; });
        }
    });
    // Opening the Indices editor (or any modal) from the popover closes the popover.
    pop.addEventListener('click', (e) => {
        if (e.target && e.target.closest && e.target.closest('#open-indices-modal-btn')) setOpen(false);
    });
    document.addEventListener('mousedown', (e) => {
        if (!pop.hidden && !pop.contains(e.target) && !btn.contains(e.target)) setOpen(false);
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !pop.hidden) {
            setOpen(false);
            btn.focus();
        }
    });
}

// Manager Elements
const dWatchlistContainer = document.getElementById('watchlist-manager-container');
const dAddWatchlistTicker = document.getElementById('add-watchlist-ticker');
const dAddToWatchlistBtn = document.getElementById('add-to-watchlist-btn');

// Scout Elements
const dScoutContainer = document.getElementById('scout-categories-container');
const dRunAiScoutBtn = document.getElementById('run-ai-scout-btn');
const dAiScoutLimitSelect = document.getElementById('scout-limit-select');
const dAiScoutMaxRsiSelect = document.getElementById('scout-max-rsi-select');
const dAiScoutStatus = document.getElementById('ai-scout-status');



function getWatchlistStatusEl() {
    return (
        document.getElementById('watchlist-status')
        || document.getElementById('portfolio-feedback')
        || document.getElementById('portfolio-hint')
        || null
    );
}

// Helper for consistent UI feedback on copy/paste actions
function showFeedback(btn, btnText, statusMsg, isError = false, statusEl = null) {
    if (btn && btn.dataset && btn.dataset.isFeedback === "true") return; // Prevent re-triggering during active feedback
    
    // Use per-button inline feedback if available, otherwise fallback safely
    const target = statusEl || getWatchlistStatusEl();
    if (target) {
        target.textContent = statusMsg;
        target.className = `status-message inline-feedback active ${isError ? 'text-red' : 'text-green'}`;
    }

    if (!btn) {
        if (target) {
            setTimeout(() => {
                target.textContent = '';
                target.className = 'status-message inline-feedback';
            }, 2500);
        }
        return;
    }

    btn.dataset.isFeedback = "true";
    const originalHtml = btn.innerHTML;
    btn.innerHTML = btnText;
    btn.classList.add(isError ? 'btn-error' : 'btn-success');
    
    setTimeout(() => {
        btn.innerHTML = originalHtml;
        btn.classList.remove('btn-error', 'btn-success');
        if (target) {
            target.textContent = '';
            target.className = 'status-message inline-feedback';
        }
        btn.dataset.isFeedback = "false";
    }, 2500);
}



const dIndicesModalOverlay = document.getElementById('indices-modal-overlay');
const dOpenIndicesBtn = document.getElementById('open-indices-modal-btn');
const dCloseIndicesBtn = document.getElementById('close-indices-modal');
const dIndicesGrid = document.getElementById('indices-grid');

// Store latest macro data for indices modal
let latestMacroData = {};

// Generic modal helpers
function openModal(overlay) { overlay.classList.add('active'); }
function closeModal(overlay) { overlay.classList.remove('active'); }



// Indices Modal
dOpenIndicesBtn.addEventListener('click', async () => {
    await fetchTickers();
    renderIndicesModal();
    openModal(dIndicesModalOverlay);
});
dCloseIndicesBtn.addEventListener('click', () => closeModal(dIndicesModalOverlay));
dIndicesModalOverlay.addEventListener('click', (e) => {
    if (e.target === dIndicesModalOverlay) closeModal(dIndicesModalOverlay);
});

// Escape to close any open modal
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        // Execution Ticket stacks above other modals (it opens from the chart), so close it
        // alone first and leave whatever it was opened from in place.
        const execOverlay = document.getElementById('execution-plan-modal-overlay');
        if (execOverlay && execOverlay.classList.contains('active')) {
            closeExecutionPlanModal();
            e.stopImmediatePropagation();
            return;
        }
        closeModal(dIndicesModalOverlay);
    }
});

// Render Indices Modal content
function renderIndicesModal() {
    if (!currentMacroTickers || currentMacroTickers.length === 0) {
        currentMacroTickers = ['^VIX', '^VVIX', 'VIXY', 'IEF', 'UUP', 'SPY', 'GDX'];
    }
    const html = currentMacroTickers.map(ticker => {
        const d = latestMacroData[ticker] || latestTickersMap[ticker.toUpperCase()] || (latestMacroData && latestMacroData[ticker.replace('^', '')]);
        const label = MACRO_LABELS[ticker] || ticker;
        const safeTitle = _escAlertHtml(`${label} (${ticker})`);
        
        if (!d) return `
            <div class="index-card">
                <div class="index-name">${safeTitle}</div>
                <div class="index-price text-muted">—</div>
                <div class="index-gap text-muted">Awaiting data</div>
            </div>`;

        const changeVal = d.session_change_pct || d.gap_percent || 0;
        const changeStr = (changeVal > 0 ? '+' : '') + changeVal.toFixed(2) + '%';
        const changeColor = changeVal >= 0 ? 'text-green' : 'text-red';

        let detailsArr = [];
        if (d.rsi !== undefined && d.rsi !== null) detailsArr.push(`RSI ${d.rsi.toFixed(1)}`);
        if (d.atr_percent !== undefined && d.atr_percent !== null && d.atr_percent > 0) detailsArr.push(`ATR ${d.atr_percent.toFixed(2)}%`);
        if (d.volume && d.volume > 0) detailsArr.push(`Vol ${formatVol(d.volume)}`);
        if (d.vwap && d.vwap > 0) detailsArr.push(`VWAP ${d.vwap.toFixed(2)}`);
        if (d.net_gex_total !== undefined && d.net_gex_total !== 0 && !isNaN(d.net_gex_total)) detailsArr.push(`GEX ${d.net_gex_total.toFixed(3)}`);

        let trendStr = '';
        if (d.trend === 'UP') trendStr = ' · ▲ Up';
        else if (d.trend === 'DOWN') trendStr = ' · ▼ Down';
        else trendStr = ' · — Flat';

        return `
            <div class="index-card">
                <div class="index-name">${safeTitle}</div>
                <div class="index-price">${(d.price || 0).toFixed(2)}</div>
                <div class="index-gap ${changeColor}">${changeStr}${trendStr}</div>
                <div class="index-details">${_escAlertHtml(detailsArr.join(' · '))}</div>
            </div>`;
    }).join('');

    dIndicesGrid.innerHTML = html;
}

// Cache previous state to flash updates
let prevPrices = {};
let prevGex = {};

// Stage C: Interactive table filter, sort & density state
let _tableFilterQuery = '';
let _tableFilterMode = 'all';
let _tableSortKey = null;
let _tableSortDir = null;
let _lastRenderTickers = null;
let _lastRenderState = null;

// Number of columns actually visible: all 14 in Pro, the non-.pro-col subset in Simple.
// Full-width rows (section headers, empty-filter row) span exactly this many so the
// table layout stays valid in both views.
function _visibleTableColCount() {
    const ths = document.querySelectorAll('#data-table thead th');
    const total = ths.length || 14;
    const isSimple = Boolean(dTableContainer && dTableContainer.classList.contains('view-simple'));
    if (!isSimple) return total;
    const proCount = document.querySelectorAll('#data-table thead th.pro-col').length;
    return Math.max(1, total - proCount);
}

function _syncFullWidthColspans() {
    const span = String(_visibleTableColCount());
    document.querySelectorAll('#data-table tbody td[data-fullwidth]').forEach((td) => {
        // "rest" cells sit beside the ticker cell, so they span one fewer column.
        const n = td.getAttribute('data-fullwidth') === 'rest' ? Math.max(1, Number(span) - 1) : Number(span);
        td.setAttribute('colspan', String(n));
    });
}

function _applyTableView(viewMode) {
    const mode = viewMode === 'pro' ? 'pro' : 'simple';
    if (dTableContainer) {
        _setClass(dTableContainer, 'view-simple', mode === 'simple');
    }
    _syncFullWidthColspans();
    const simpleBtn = document.getElementById('table-view-simple-btn');
    const proBtn = document.getElementById('table-view-pro-btn');
    if (simpleBtn) {
        _setClass(simpleBtn, 'active', mode === 'simple');
        simpleBtn.setAttribute('aria-pressed', mode === 'simple' ? 'true' : 'false');
    }
    if (proBtn) {
        _setClass(proBtn, 'active', mode === 'pro');
        proBtn.setAttribute('aria-pressed', mode === 'pro' ? 'true' : 'false');
    }
    try {
        localStorage.setItem('gem_table_view', mode);
    } catch (_) {}
}

function _applyTableDensity(isCompact) {
    if (dTableContainer) {
        _setClass(dTableContainer, 'density-compact', Boolean(isCompact));
    }
    const densityBtn = document.getElementById('table-density-btn');
    if (densityBtn) {
        _setClass(densityBtn, 'active', Boolean(isCompact));
        densityBtn.setAttribute('aria-pressed', isCompact ? 'true' : 'false');
        densityBtn.textContent = isCompact ? 'Comfortable' : 'Compact';
    }
    try {
        localStorage.setItem('gem_table_density', isCompact ? 'compact' : 'comfortable');
    } catch (_) {}
}

function _rerenderCurrentTable() {
    if (_lastRenderTickers && _lastRenderState) {
        renderTable(_lastRenderTickers, _lastRenderState);
    }
}

// Settings: Nordea fee level (saved on the server, used by trade plans and the Council).
(function initNordeaLevel() {
    const select = document.getElementById('nordea-level');
    const status = document.getElementById('nordea-level-status');
    if (!select) return;
    let lastSavedLevel = select.value;
    const request = async (options) => {
        const res = await fetch('/api/nordea_level', options);
        if (!res.ok) throw new Error('request failed');
        lastSavedLevel = String((await res.json()).level);
        select.value = lastSavedLevel;
    };
    const show = (text, cls) => {
        status.textContent = text;
        status.className = `status-message inline-feedback active ${cls}`;
    };
    request().catch(() => show('Could not load your level.', 'text-red'));
    select.addEventListener('change', () => {
        const nextLevel = Number(select.value);
        request({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ level: nextLevel }) })
            .then(() => show('Saved.', 'text-green'))
            .catch(() => {
                select.value = lastSavedLevel;
                show('Not saved. Try again.', 'text-red');
            });
    });
})();

// Drag a row to reorder tickers. One order, saved in this browser, is shared by the main table and
// the Portfolio positions table. Display only: holdings data is never changed.
let _tickerOrder = [];
let _allTableTickers = [];  // every ticker in the main table, including rows a filter hides
let _draggedRow = null;     // tables are not redrawn while a row is being dragged
let _lastPositions = null;
try {
    const saved = JSON.parse(localStorage.getItem('gem_ticker_order') || '[]');
    if (Array.isArray(saved)) _tickerOrder = saved;
} catch (_) {}

function _inTickerOrder(rows) {
    const rank = new Map(_tickerOrder.map((sym, i) => [sym, i]));
    const at = (row) => rank.get(String(row.ticker || '').toUpperCase()) ?? _tickerOrder.length;
    return [...rows].sort((a, b) => at(a) - at(b));
}

function _moveTicker(all, shown, sym, target, after) {
    const moved = shown.filter((s) => s !== sym);
    moved.splice(moved.indexOf(target) + (after ? 1 : 0), 0, sym);
    const visible = new Set(shown);
    let i = 0;  // hidden tickers keep their places
    return [...new Set([...all, ...shown])].map((s) => (visible.has(s) ? moved[i++] : s));
}

function _initRowDragging(body) {
    if (!body) return;
    const section = (row) => {
        let el = row;
        while (el && !el.hasAttribute('data-section-row')) el = el.previousElementSibling;
        return el;
    };
    const clearMarks = () => body.querySelectorAll('.drop-before, .drop-after').forEach((el) => el.classList.remove('drop-before', 'drop-after'));
    const dropTarget = (e) => {
        const row = e.target.closest('tr[data-ticker]');
        if (!_draggedRow || !row || row === _draggedRow || !body.contains(_draggedRow) || section(row) !== section(_draggedRow)) return null;
        const r = row.getBoundingClientRect();
        return { row, after: e.clientY > r.top + r.height / 2 };
    };
    body.addEventListener('dragstart', (e) => {
        if (!e.target.matches || !e.target.matches('tr[data-ticker]')) return;  // a link inside the row
        _draggedRow = e.target;
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', _draggedRow.dataset.ticker);
        _draggedRow.classList.add('dragging');
    });
    body.addEventListener('dragover', (e) => {
        clearMarks();
        const t = dropTarget(e);
        if (!t) return;
        e.preventDefault();
        t.row.classList.add(t.after ? 'drop-after' : 'drop-before');
    });
    body.addEventListener('dragleave', (e) => { if (!body.contains(e.relatedTarget)) clearMarks(); });
    body.addEventListener('drop', (e) => {
        const t = dropTarget(e);
        if (!t) return;
        e.preventDefault();
        const shown = [...body.querySelectorAll('tr[data-ticker]')].map((tr) => tr.dataset.ticker.toUpperCase());
        _tickerOrder = _moveTicker(_allTableTickers, shown, _draggedRow.dataset.ticker.toUpperCase(), t.row.dataset.ticker.toUpperCase(), t.after);
        try { localStorage.setItem('gem_ticker_order', JSON.stringify(_tickerOrder)); } catch (_) {}
        if (body === dTableBody) {  // a column sort would hide the new order
            _tableSortKey = null;
            _tableSortDir = null;
            _syncSortHeadersUi();
        }
    });
    body.addEventListener('dragend', () => {
        if (!_draggedRow) return;
        _draggedRow.classList.remove('dragging');
        _draggedRow = null;
        clearMarks();
        _rerenderCurrentTable();
        if (_lastPositions) renderPositionsTable(_lastPositions);
    });
}

function _syncSortHeadersUi() {
    document.querySelectorAll('#data-table thead th[data-sort-key]').forEach((th) => {
        const key = th.getAttribute('data-sort-key');
        if (_tableSortKey && key === _tableSortKey && _tableSortDir) {
            th.setAttribute('aria-sort', _tableSortDir === 'asc' ? 'ascending' : 'descending');
        } else {
            th.removeAttribute('aria-sort');
        }
    });
}

function _initTableToolbarAndShortcuts() {
    const filterInput = document.getElementById('table-filter-input');
    const filterClear = document.getElementById('table-filter-clear');
    const filterPills = document.querySelectorAll('.table-filter-pill[data-table-filter]');
    const densityBtn = document.getElementById('table-density-btn');

    let savedCompact = false;
    let savedView = 'simple';
    try {
        savedCompact = localStorage.getItem('gem_table_density') === 'compact';
        savedView = localStorage.getItem('gem_table_view') || 'simple';
    } catch (_) {}
    _applyTableDensity(savedCompact);
    _applyTableView(savedView);

    const simpleBtn = document.getElementById('table-view-simple-btn');
    const proBtn = document.getElementById('table-view-pro-btn');
    if (simpleBtn && !simpleBtn._gemViewBound) {
        simpleBtn.addEventListener('click', () => _applyTableView('simple'));
        simpleBtn._gemViewBound = true;
    }
    if (proBtn && !proBtn._gemViewBound) {
        proBtn.addEventListener('click', () => _applyTableView('pro'));
        proBtn._gemViewBound = true;
    }

    // Metric guide popover: plain-English meaning of every table column.
    const guideBtn = document.getElementById('metric-guide-btn');
    const guidePop = document.getElementById('metric-guide-popover');
    if (guideBtn && guidePop && !guideBtn._gemGuideBound) {
        const setGuideOpen = (open) => {
            guidePop.hidden = !open;
            guideBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            _setClass(guideBtn, 'active', open);
        };
        guideBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            setGuideOpen(guidePop.hidden);
        });
        document.addEventListener('mousedown', (e) => {
            if (!guidePop.hidden && !guidePop.contains(e.target) && !guideBtn.contains(e.target)) setGuideOpen(false);
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !guidePop.hidden) {
                setGuideOpen(false);
                guideBtn.focus();
            }
        });
        guideBtn._gemGuideBound = true;
    }

    if (filterInput && !filterInput._gemBound) {
        filterInput.addEventListener('input', () => {
            _tableFilterQuery = String(filterInput.value || '').trim().toUpperCase();
            _rerenderCurrentTable();
        });
        filterInput.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') {
                if (filterInput.value) {
                    filterInput.value = '';
                    _tableFilterQuery = '';
                    _rerenderCurrentTable();
                } else {
                    filterInput.blur();
                }
            }
        });
        filterInput._gemBound = true;
    }

    if (filterClear && !filterClear._gemBound) {
        filterClear.addEventListener('click', () => {
            _tableFilterQuery = '';
            if (filterInput) {
                filterInput.value = '';
                filterInput.focus();
            }
            _rerenderCurrentTable();
        });
        filterClear._gemBound = true;
    }

    filterPills.forEach((pill) => {
        if (pill._gemBound) return;
        pill.addEventListener('click', () => {
            const mode = pill.getAttribute('data-table-filter') || 'all';
            _tableFilterMode = mode;
            filterPills.forEach((btn) => {
                const active = btn.getAttribute('data-table-filter') === mode;
                _setClass(btn, 'active', active);
                btn.setAttribute('aria-pressed', active ? 'true' : 'false');
            });
            _rerenderCurrentTable();
        });
        pill._gemBound = true;
    });

    if (densityBtn && !densityBtn._gemBound) {
        densityBtn.addEventListener('click', () => {
            const currentlyCompact = dTableContainer ? dTableContainer.classList.contains('density-compact') : false;
            _applyTableDensity(!currentlyCompact);
        });
        densityBtn._gemBound = true;
    }

    document.querySelectorAll('#data-table thead th[data-sort-key]').forEach((th) => {
        if (th._gemSortBound) return;
        th.addEventListener('click', () => {
            const key = th.getAttribute('data-sort-key');
            if (!key) return;
            if (_tableSortKey !== key) {
                _tableSortKey = key;
                _tableSortDir = 'desc';
            } else if (_tableSortDir === 'desc') {
                _tableSortDir = 'asc';
            } else {
                _tableSortKey = null;
                _tableSortDir = null;
            }
            _syncSortHeadersUi();
            _rerenderCurrentTable();
        });
        // Keyboard: sortable headers are focusable and sort on Enter / Space.
        th.tabIndex = 0;
        th.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                th.click();
            }
        });
        th._gemSortBound = true;
    });

    if (!window._gemGlobalShortcutsBound) {
        document.addEventListener('keydown', (e) => {
            if (e.ctrlKey || e.metaKey || e.altKey) return;
            const target = e.target;
            const tag = target && target.tagName ? target.tagName.toUpperCase() : '';
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (target && target.isContentEditable)) {
                return;
            }
            if (e.key === '/') {
                if (filterInput) {
                    e.preventDefault();
                    filterInput.focus();
                    if (typeof filterInput.select === 'function') filterInput.select();
                }
            } else if (/^[1-5]$/.test(e.key)) {
                // 1–5 switch workspace views (Today, Portfolio, Opportunities, Alerts, Research)
                // Allowed while the AI Council is docked beside the dashboard; not behind modals.
                if (document.querySelector('.modal-overlay.active, .chart-modal-overlay.active, #chat-window.active.is-expanded')) return;
                e.preventDefault();
                setWorkspaceView(WORKSPACE_VIEWS[Number(e.key) - 1]);
            } else if (e.key === 'c' || e.key === 'C') {
                const otherModal = document.querySelector('.modal-overlay.active, .chart-modal-overlay.active');
                if (!otherModal && window.chatUI && typeof window.chatUI.toggle === 'function') {
                    e.preventDefault();
                    window.chatUI.toggle();
                }
            }
        });
        window._gemGlobalShortcutsBound = true;
    }
}

// Sidebar tabbed switcher for unified Discovery and Quant Lab cards
function _activateSidebarTab(container, target) {
    if (!container || !target) return;
    const tablist = container.querySelector('.sidebar-tabs');
    if (tablist) {
        tablist.querySelectorAll('.sidebar-tab-btn[data-panel-tab]').forEach((tabBtn) => {
            const isActive = tabBtn.getAttribute('data-panel-tab') === target;
            _setClass(tabBtn, 'active', isActive);
            tabBtn.setAttribute('aria-selected', isActive ? 'true' : 'false');
        });
    }
    container.querySelectorAll(':scope > .sidebar-tab-pane[data-tab-pane]').forEach((pane) => {
        _setClass(pane, 'hidden', pane.getAttribute('data-tab-pane') !== target);
    });
}

// Switch to a workspace view and (optionally) a tab inside one of its cards.
function _openWorkspace(view, contentId, tabKey) {
    setWorkspaceView(view);
    const content = contentId ? document.getElementById(contentId) : null;
    if (content && tabKey) _activateSidebarTab(content, tabKey);
    const card = content && content.closest ? content.closest('.sidebar-card') : null;
    if (card && typeof card.scrollIntoView === 'function') card.scrollIntoView({ block: 'start', behavior: 'smooth' });
}

function _initSidebarTabs() {
    document.querySelectorAll('.sidebar-tabs').forEach((tablist) => {
        if (tablist._gemTabsBound) return;
        tablist._gemTabsBound = true;
        tablist.addEventListener('click', (ev) => {
            const btn = ev.target && ev.target.closest ? ev.target.closest('.sidebar-tab-btn[data-panel-tab]') : null;
            if (!btn || !tablist.contains(btn)) return;
            _activateSidebarTab(tablist.parentElement, btn.getAttribute('data-panel-tab'));
        });
    });
    const briefToggleBtn = document.getElementById('brief-toggle-btn');
    const briefCard = document.getElementById('action-brief-card');
    if (briefToggleBtn && briefCard && !briefToggleBtn._gemBound) {
        briefToggleBtn.addEventListener('click', () => {
            const collapsed = briefCard.classList.toggle('is-collapsed');
            briefToggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            briefToggleBtn.textContent = collapsed ? 'Expand' : 'Collapse';
        });
        briefToggleBtn._gemBound = true;
    }
    const editHoldingsBtn = document.getElementById('edit-holdings-toggle-btn');
    const holdingsEditorPanel = document.getElementById('holdings-editor-panel');
    if (editHoldingsBtn && holdingsEditorPanel && !editHoldingsBtn._gemBound) {
        editHoldingsBtn.addEventListener('click', () => {
            const collapsed = holdingsEditorPanel.classList.toggle('is-collapsed');
            editHoldingsBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            editHoldingsBtn.textContent = collapsed ? 'Edit holdings' : 'Done editing';
        });
        editHoldingsBtn._gemBound = true;
    }
}

// Initialization
async function init() {
    _initSidebarTabs();
    _initTableToolbarAndShortcuts();
    await fetchTickers();
    await fetchPortfolio();
    await fetchWatchlist();
    await fetchScoutCategories();
    await fetchScoutConfig();
    await fetchAlertsAndSentinel();
    await fetchAnalyticsAndBacktest();
    if (typeof fetchCalibrationStatus === 'function') fetchCalibrationStatus();
    if (typeof fetchColabMcpStatus === 'function') fetchColabMcpStatus();
    // Google Drive sync disabled in this repo
    pollData();
    let _intervalPollTick = 0;
    setInterval(() => {
        if (!document.hidden) {
            _intervalPollTick += 1;
            pollData({ refreshLists: _intervalPollTick % 5 === 0 });
        }
    }, 3000);
    if (!window._gemVisibilityPollBound) {
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) pollData();
        });
        window._gemVisibilityPollBound = true;
    }
}


// Fetch current ticker list
async function fetchTickers() {
    try {
        const res = await fetch(`${API_BASE}/tickers`);
        const data = await res.json();
        dIndicesInput.value = data.macro.join(', ');
        currentMacroTickers = data.macro;
        if (data.macro_labels) MACRO_LABELS = data.macro_labels;
    } catch (e) {
        console.error("Failed to fetch tickers", e);
    }
}



// Update indices list via POST
dUpdateIndicesBtn.addEventListener('click', async () => {
    const raw = dIndicesInput.value;
    const items = raw.split(/[\s,]+/).map(t => t.trim()).filter(t => t);
    
    dUpdateIndicesBtn.disabled = true;
    dUpdateIndicesBtn.textContent = 'Updating...';
    
    try {
        const res = await fetch(`${API_BASE}/macro`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({macro: items})
        });
        const data = await res.json();
        if(data.status === 'success') {
            currentMacroTickers = data.macro;
            renderIndicesModal(); // update immediately
            pollData(); // Force global refresh
            dIStatus.textContent = 'Tracked indices updated successfully.';
            dIStatus.className = 'status-message text-green';
            setTimeout(() => { dIStatus.textContent = ''; }, 3000);
        }
    } catch (e) {
        console.error(e);
        dIStatus.textContent = 'Failed to update indices.';
        dIStatus.className = 'status-message text-red';
    } finally {
        dUpdateIndicesBtn.disabled = false;
        dUpdateIndicesBtn.textContent = 'Update Indices';
    }
});




// ... (cleaned up)

// Format large numbers (Volume)
function formatVol(vol) {
    // Zero/negative volume means no session prints yet (warm-up / pre-market), not "0 shares".
    if (vol === null || vol === undefined || !Number.isFinite(Number(vol)) || Number(vol) <= 0) return '—';
    if (vol >= 1000000) return (vol / 1000000).toFixed(2) + 'M';
    if (vol >= 1000) return (vol / 1000).toFixed(1) + 'K';
    return vol.toString();
}

// Dealer (GEX) value shown in the table: live net GEX, falling back to Colab multi-expiry GEX
// when the live value is absent or zero (pre-market). Returns value=null when neither exists,
// so callers render "—" instead of a fabricated 0.000. Shared by rendering and sorting.
function _displayGexFor(row) {
    const sym = row && row.ticker;
    const rawLive = row ? row.net_gex_total : null;
    const live = rawLive !== null && rawLive !== undefined && rawLive !== '' && Number.isFinite(Number(rawLive))
        ? Number(rawLive) : null;
    const vsMap = _lastQuantAnalytics && _lastQuantAnalytics.colab_vol_surface && _lastQuantAnalytics.colab_vol_surface.tickers;
    const vs = vsMap && sym && vsMap[sym] ? vsMap[sym] : null;
    const rawColab = vs ? vs.net_gex_multi_expiry : null;
    const colab = rawColab !== null && rawColab !== undefined && Number.isFinite(Number(rawColab))
        ? Number(rawColab) : null;
    // fetch_stocks.py coerces "no GEX data" to exactly 0.0, so an exact zero is treated as
    // missing (same convention as the macro HUD's "GEX: —"), never shown as a real 0.000.
    const liveKnown = live !== null && live !== 0;
    const colabKnown = colab !== null && colab !== 0;
    if (!liveKnown && colabKnown) {
        return { value: colab, fromColab: true, vs };
    }
    return { value: liveKnown ? live : null, fromColab: false, vs };
}

// Plain-English setup label for a row's composite score (shared by the table and the Stock
// Inspector so both always agree). RSI >= 75 wins: a strong trend that is stretched.
function _plainSignalFor(row) {
    const num = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const score = num(row && row.score);
    if (score === null) return { cls: 'signal-neutral', text: 'Pending' };
    const rsi = num(row && row.rsi);
    if (rsi !== null && rsi >= 75) return { cls: 'signal-warn', text: '🔥 Overheated' };
    if (score >= 5) return { cls: 'signal-bull', text: '▲ Strong Setup' };
    if (score >= 2) return { cls: 'signal-bull-soft', text: '↗ Favorable' };
    if (score <= -5) return { cls: 'signal-bear', text: '▼ High Risk' };
    if (score <= -2) return { cls: 'signal-bear-soft', text: '↘ Weakening' };
    return { cls: 'signal-neutral', text: '— Steady' };
}

// Sort value for a table column key. Derived columns sort by exactly what the cell shows:
// Target by distance to the next level, Dealer by the displayed GEX (incl. Colab fallback).
function _sortValueFor(row, key) {
    if (!row) return null;
    if (key === 'rvol') return Number(row.volume) > 0 ? row.rvol : null;
    if (key === 'target_distance') {
        const fib = row.fib_forecast;
        return fib && Number(fib.next_resistance) > 0 ? fib.distance_to_next_pct : null;
    }
    if (key === 'dealer_gex') return _displayGexFor(row).value;
    return row[key];
}

// Parse strict aware ISO-8601 UTC/offset timestamp into epoch ms; rejects naive or -00:00.
function _parseAwareIsoMs(raw) {
    if (typeof raw !== 'string') return null;
    const s = raw.trim();
    if (!s || /-00:00$/.test(s)) return null;
    if (!/(?:Z|[+-]\d{2}:\d{2})$/i.test(s)) return null;
    const ms = Date.parse(s);
    return Number.isFinite(ms) ? ms : null;
}

function _formatAgeShort(ageSec) {
    if (!Number.isFinite(ageSec) || ageSec < 0) return '';
    if (ageSec < 5) return 'just now';
    if (ageSec < 60) return `${Math.round(ageSec)}s ago`;
    if (ageSec < 3600) return `${Math.round(ageSec / 60)}m ago`;
    if (ageSec < 86400) return `${Math.round(ageSec / 3600)}h ago`;
    return `${Math.round(ageSec / 86400)}d ago`;
}

// Formats header "Updated:" from the backend's genuine snapshot UTC timestamp (never Date.now()).
function _renderSnapshotTimestamp(state) {
    if (!dUpdated) return;
    const metaUtc = state && state._meta && typeof state._meta.timestamp_utc === 'string'
        ? state._meta.timestamp_utc
        : null;
    const fallbackAware = !metaUtc && state && typeof state.timestamp === 'string'
        ? state.timestamp
        : null;
    const rawIso = metaUtc || fallbackAware;
    const ms = _parseAwareIsoMs(rawIso);
    if (ms === null) {
        dUpdated.textContent = 'Unavailable';
        dUpdated.removeAttribute('data-snapshot-utc');
        _setClass(dUpdated, 'text-yellow', true);
        _setClass(dUpdated, 'is-stale-ts', true);
        dUpdated.title = 'Backend snapshot UTC timestamp unavailable';
        return;
    }
    const ageSec = Math.max(0, (Date.now() - ms) / 1000);
    const statusUpper = String((state && state.status) || '').toUpperCase();
    const staleThresholdSec = statusUpper === 'OPEN' ? 180 : 900;
    const isStale = ageSec > staleThresholdSec;
    const ageTxt = _formatAgeShort(ageSec);
    const timeTxt = new Date(ms).toLocaleTimeString();
    dUpdated.textContent = isStale ? `${timeTxt} (${ageTxt} · stale)` : `${timeTxt} (${ageTxt})`;
    dUpdated.setAttribute('data-snapshot-utc', rawIso.trim());
    _setClass(dUpdated, 'text-yellow', Boolean(state && state.is_heavy_refresh) || isStale);
    _setClass(dUpdated, 'is-stale-ts', isStale);
    const parts = [`Snapshot UTC: ${rawIso.trim()}`];
    if (isStale) parts.push('Market snapshot is stale');
    if (state && state.is_heavy_refresh) parts.push('Full data refresh in progress');
    dUpdated.title = parts.join(' · ');
}

// Per-row price validity & freshness badge (using backend classifications verbatim).
function _priceFreshnessMeta(row) {
    if (!row || typeof row !== 'object') return { tagHtml: '', title: '', cls: '' };
    const validity = row.price_validity ? String(row.price_validity).trim().toUpperCase() : '';
    const freshness = row.freshness ? String(row.freshness).trim().toUpperCase() : '';
    const source = row.price_source ? String(row.price_source).trim() : '';
    const obsIso = row.observation_time ? String(row.observation_time).trim() : '';
    const obsMs = _parseAwareIsoMs(obsIso);
    const obsTxt = obsMs !== null ? `${new Date(obsMs).toLocaleTimeString()} (${_formatAgeShort(Math.max(0, (Date.now() - obsMs) / 1000))})` : (obsIso || '');
    const parts = [];
    if (validity) parts.push(`Validity: ${validity}`);
    if (freshness) parts.push(`Freshness: ${freshness}`);
    if (source) parts.push(`Source: ${source}`);
    if (obsTxt) parts.push(`Observed: ${obsTxt}`);
    const title = parts.join(' · ');

    if (!validity && !freshness) return { tagHtml: '', title, cls: '' };
    if (validity === 'INVALID') {
        return { tagHtml: `<span class="price-freshness-tag is-invalid" title="${_escAlertHtml(title)}">invalid</span>`, title, cls: 'is-invalid' };
    }
    if (validity === 'UNAVAILABLE' || freshness === 'UNAVAILABLE') {
        return { tagHtml: row.price != null ? `<span class="price-freshness-tag is-unavailable" title="${_escAlertHtml(title)}">unavail</span>` : '', title, cls: 'is-unavailable' };
    }
    if (validity === 'STALE' || freshness === 'STALE') {
        return { tagHtml: `<span class="price-freshness-tag is-stale" title="${_escAlertHtml(title)}">stale</span>`, title, cls: 'is-stale' };
    }
    if (freshness === 'HISTORICAL') {
        return { tagHtml: `<span class="price-freshness-tag is-historical" title="${_escAlertHtml(title)}">close</span>`, title, cls: 'is-historical' };
    }
    if (freshness === 'DELAYED') {
        return { tagHtml: `<span class="price-freshness-tag is-delayed" title="${_escAlertHtml(title)}">delayed</span>`, title, cls: 'is-delayed' };
    }
    return { tagHtml: '', title, cls: 'is-current' };
}

// Render the data table with bifurcated sections
function renderTable(tickers, state) {
    if (!tickers || !tickers.length) return;
    _lastRenderTickers = tickers;
    _lastRenderState = state;

    // Get held tickers from portfolio snapshot across all SSOT schema keys
    const ssot = state.local_storage_state || {};
    const ms = ssot.mutable_state || {};
    const ep = ssot.EXECUTION_PAYLOAD || {};
    const portfolio = ms.portfolio_snapshot || ssot.portfolio_snapshot || ep.portfolio_snapshot || [];
    const heldTickers = new Set(portfolio.map(p => (p.ticker || '').toUpperCase()).filter(Boolean));

    // Get macro tickers to exclude
    const MACRO_TICKERS = currentMacroTickers && currentMacroTickers.length > 0 
        ? currentMacroTickers.map(t => t.toUpperCase())
        : ['^VIX', 'VIXY', 'UUP', 'IEF', 'SPY', 'QQQ', 'GDX'].map(t => t.toUpperCase());

    // Group tickers
    const groups = {
        held: [],
        watchlist: [],
        scouts: []
    };

    // Watchlist lives in the SSoT (mutable_state.watched_tickers), the same source as GET /api/watchlist.
    // /api/data has never published a top-level `watchlist`, so reading only state.watchlist left this
    // set empty and dropped every watchlist ticker from the table.
    const watchedRaw = [
        ...(Array.isArray(state.watchlist) ? state.watchlist : []),
        ...(Array.isArray(ms.watched_tickers) ? ms.watched_tickers : []),
        ...(Array.isArray(ssot.watched_tickers) ? ssot.watched_tickers : []),
    ];
    const userWatchlist = new Set(
        watchedRaw.filter(s => typeof s === 'string' && s.trim()).map(s => s.trim().toUpperCase())
    );
    const processedSyms = new Set();

    tickers.forEach(t => {
        if (!t || typeof t.ticker !== 'string' || !t.ticker.trim()) return;
        const sym = t.ticker.trim().toUpperCase();
        if (MACRO_TICKERS.includes(sym) || sym === 'EURUSD=X') return;
        processedSyms.add(sym);

        if (heldTickers.has(sym)) {
            groups.held.push(t);
        } else if (userWatchlist.has(sym)) {
            groups.watchlist.push(t);
        } else if (t._isScout) {
            groups.scouts.push(t);
        }
    });

    // Ensure all held portfolio items display on the dashboard even if initial background scan is still pending
    portfolio.forEach(p => {
        const sym = (p.ticker || '').toUpperCase();
        if (sym && !processedSyms.has(sym) && !MACRO_TICKERS.includes(sym)) {
            // Never substitute p.wac (EUR cost basis) for a USD quote, and never invent
            // neutral-looking metrics: every unknown value stays null and renders as "—".
            const quote = latestTickersMap[sym] && Number(latestTickersMap[sym].price);
            groups.held.push({
                ticker: sym,
                price: Number.isFinite(quote) && quote > 0 ? quote : null,
                session_change_pct: null,
                gap_percent: null,
                volume: null,
                rvol: null,
                atr_percent: null,
                rsi: null,
                macd: null,
                macd_signal: null,
                macd_hist: null,
                macd_slope: null,
                macd_status: null,
                vwap: null,
                trend: null,
                net_gex_total: null,
                score: null,
                note: 'Holding · Pending live quote'
            });
            processedSyms.add(sym);
        }
    });

    // Likewise show watchlist tickers that the background scan has not reached yet
    userWatchlist.forEach(sym => {
        if (!processedSyms.has(sym) && !heldTickers.has(sym) && !MACRO_TICKERS.includes(sym)) {
            groups.watchlist.push({
                ticker: sym,
                price: (latestTickersMap[sym] && latestTickersMap[sym].price) || null,
                session_change_pct: null,
                gap_percent: null,
                volume: null,
                rvol: null,
                atr_percent: null,
                rsi: null,
                vwap: null,
                trend: null,
                net_gex_total: null,
                score: null,
                note: 'Pending scan'
            });
            processedSyms.add(sym);
        }
    });

    Object.keys(groups).forEach((k) => { groups[k] = _inTickerOrder(groups[k]); });
    _allTableTickers = [...groups.held, ...groups.watchlist, ...groups.scouts].map((t) => t.ticker.toUpperCase());

    let html = '';

    // Numbers can be null while the background scan warms up (or for pending watchlist rows);
    // show "—" instead of throwing, which used to abort the whole table render.
    const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
    const fmt = (v, digits) => (isNum(v) ? Number(v).toFixed(digits) : '—');
    const fmtSigned = (v, digits) => (isNum(v) ? `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(digits)}%` : '—');
    // Small ▲/▼ cue next to signed moves so direction never relies on red/green alone.
    const _dirGlyph = (v) => {
        if (!isNum(v) || Number(v) === 0) return '';
        return `<span class="dir-glyph" aria-hidden="true">${Number(v) > 0 ? '▲' : '▼'}</span>`;
    };

    const renderRowUnsafe = (row) => {
        const sym = row.ticker;
        const p = fmt(row.price, 2);

        let pClass = '';
        if (isNum(row.price)) {
            const pNum = Number(row.price);
            if (prevPrices[sym]) {
                if (pNum > prevPrices[sym]) pClass = 'flash-up';
                else if (pNum < prevPrices[sym]) pClass = 'flash-down';
            }
            prevPrices[sym] = pNum;
        }

        let gapColor = row.gap_percent > 0 ? 'text-green' : (row.gap_percent < 0 ? 'text-red' : 'text-white');
        let rsiColor = 'text-white';
        if (row.rsi >= 70) rsiColor = 'text-red';
        else if (row.rsi <= 30) rsiColor = 'text-green';

        const hasScore = isNum(row.score);
        let scoreStr = !hasScore ? '—' : (row.score > 0 ? `+${row.score}` : `${row.score}`);
        const noteHtml = row.note ? `<span class="note-tag">${_escAlertHtml(row.note)}</span>` : '';
        
        const isMacroInv = ['^VIX', 'UUP', 'IEF'].includes(sym);
        let trendHtml = '';
        if(row.trend === 'UP') {
            const cls = isMacroInv ? 'up-inv' : 'up';
            trendHtml = `<span class="trend-tag ${cls}">▲ Up</span>`;
        } else if(row.trend === 'DOWN') {
            const cls = isMacroInv ? 'down-inv' : 'down';
            trendHtml = `<span class="trend-tag ${cls}">▼ Down</span>`;
        } else if (row.trend === null || row.trend === undefined) {
            trendHtml = `<span class="trend-tag flat" title="Trend pending scan">—</span>`;
        } else {
            trendHtml = `<span class="trend-tag flat">— Flat</span>`;
        }

        const dayColor = row.session_change_pct > 0 ? 'text-green' : row.session_change_pct < 0 ? 'text-red' : 'text-white';
        const openColor = row.change_from_open_pct > 0 ? 'text-green' : row.change_from_open_pct < 0 ? 'text-red' : 'text-white';
        // Note: gapColor is already declared at line 378

        // MACD Indicator
        let macdHtml = '';
        const macdHist = (row.macd_hist !== undefined && row.macd_hist !== null) ? Number(row.macd_hist) : null;
        const macdVal = (row.macd !== undefined && row.macd !== null) ? Number(row.macd) : null;
        const macdSig = (row.macd_signal !== undefined && row.macd_signal !== null) ? Number(row.macd_signal) : null;
        const macdSlope = row.macd_slope || '';
        const macdStat = (row.macd_status || '').toUpperCase();

        let macdClass = 'neutral';
        let macdLabel = '— Neutral';

        if (macdStat === 'BULLISH' || (!macdStat && macdHist !== null && macdHist > 0.001)) {
            macdClass = 'bullish';
            macdLabel = '▲ Bull';
        } else if (macdStat === 'BEARISH' || (!macdStat && macdHist !== null && macdHist < -0.001)) {
            macdClass = 'bearish';
            macdLabel = '▼ Bear';
        } else if (!macdStat && macdHist === null) {
            // No MACD data at all (pending scan): don't present it as a real "Neutral" reading.
            macdClass = 'neutral';
            macdLabel = '—';
        } else {
            macdClass = 'neutral';
            macdLabel = '— Neutral';
        }

        const tooltip = (macdVal !== null && macdSig !== null && macdHist !== null)
            ? `MACD: ${macdVal.toFixed(2)} | Signal: ${macdSig.toFixed(2)} | Hist: ${macdHist > 0 ? '+' : ''}${macdHist.toFixed(2)}${macdSlope ? ' (' + macdSlope.replace(/_/g, ' ') + ')' : ''}`
            : 'MACD: Calculating...';

        macdHtml = `<span class="macd-tag ${macdClass}" title="${_escAlertHtml(tooltip)}">${macdLabel}</span>`;

        // Fib Target Indicator
        let fibTargetHtml = '<span class="fib-target-tag none" title="Fib calculation pending">—</span>';
        if (row.fib_forecast && row.fib_forecast.next_resistance > 0) {
            const fib = row.fib_forecast;
            const nextPrice = Number(fib.next_resistance).toFixed(2);
            const dist = Number(fib.distance_to_next_pct || 0);
            const distStr = `${dist >= 0 ? '+' : ''}${dist.toFixed(1)}%`;
            const label = fib.next_resistance_label || '';
            const isRetracement = fib.mode === 'RETRACEMENT'
                || fib.daily_peak_status === 'PULLBACK'
                || fib.daily_peak_status === 'BELOW_VWAP';

            let tagClass = 't1';
            let tagPrefix = 'T1';
            if (isRetracement) {
                tagClass = 'retracement';
                if (label.includes('HOD')) {
                    tagPrefix = '↩ HOD';
                } else if (label.includes('0.786')) {
                    tagPrefix = '↩ 0.786';
                } else if (label.includes('0.618')) {
                    tagPrefix = '↩ 0.618';
                } else if (label.includes('0.500')) {
                    tagPrefix = '↩ 0.50';
                } else if (label.includes('0.382')) {
                    tagPrefix = '↩ 0.382';
                } else if (label.includes('0.236')) {
                    tagPrefix = '↩ 0.236';
                } else {
                    tagPrefix = '↩ Res';
                }
            } else if (label.includes('HOD') || label.includes('Peak')) {
                tagClass = 'peak';
                tagPrefix = 'HOD';
            } else if (label.includes('T3') || label.includes('2.618')) {
                tagClass = 't3';
                tagPrefix = 'T3';
            } else if (label.includes('T2') || label.includes('1.618')) {
                tagClass = 't2';
                tagPrefix = 'T2';
            } else if (label.includes('T1') || label.includes('1.000')) {
                tagClass = 't1';
                tagPrefix = 'T1';
            } else if (label.includes('0.236') || label.includes('Early')) {
                tagClass = 'early';
                tagPrefix = '0.236';
            } else if (label.includes('0.382') || label.includes('Conservative')) {
                tagClass = 'conservative';
                tagPrefix = '0.382';
            } else if (label.includes('0.500') || label.includes('Mid')) {
                tagClass = 'mid';
                tagPrefix = '0.500';
            } else if (label.includes('0.618') || label.includes('Golden')) {
                tagClass = 'golden';
                tagPrefix = '0.618';
            } else {
                tagClass = 't1';
                tagPrefix = 'Fib';
            }

            const atrCapStr = fib.daily_peak_atr ? `$${Number(fib.daily_peak_atr).toFixed(2)}` : '—';
            const peakCapStr = fib.daily_peak_target ? `$${Number(fib.daily_peak_target).toFixed(2)}` : '—';
            const tooltip = `Next Fibonacci price level the move is heading toward (${isRetracement ? 'pullback/retracement level' : 'extension target'}). Mode: ${fib.mode || 'EXTENSION'} | Anchors: A=$${fib.pA || '—'}, B=$${fib.pB || '—'}, C=$${fib.pC || '—'} | Next: ${label} $${nextPrice} (${distStr}) | Cap=${peakCapStr} | ATR Cap=${atrCapStr} | Status=${fib.daily_peak_status || '—'}`;
            const safeFibTip = _escAlertHtml(tooltip);
            if (fib.daily_peak_target && Number(fib.daily_peak_target) > 0) {
                const peakTarget = `$${Number(fib.daily_peak_target).toFixed(2)}`;
                const atrConfBadge = fib.atr_confluence ? `<span class="fib-atr-confluence-badge" title="ATR Confluence detected">⚡ ATR</span>` : '';
                if (isRetracement) {
                    const statusLabel = fib.daily_peak_status === 'BELOW_VWAP'
                        ? 'Below VWAP'
                        : (fib.daily_peak_status === 'PULLBACK' ? 'Pullback' : 'At HOD');
                    fibTargetHtml = `
                        <div class="fib-target-cell-wrapper">
                            <span class="fib-target-tag ${tagClass}" title="${safeFibTip}"><span class="fib-lvl">${tagPrefix}</span> <strong>$${nextPrice}</strong> <span class="fib-dist">(${distStr})</span></span>
                            <div class="fib-peak-indicator" title="Session HOD / ATR Cap: ${peakTarget}">HOD Cap: <strong>${peakTarget}</strong> <span class="fib-status-pill pullback">${statusLabel}</span> ${atrConfBadge}</div>
                        </div>
                    `;
                } else {
                    const exhaustedPill = fib.daily_peak_status === 'PEAK_EXHAUSTED'
                        ? ' <span class="fib-status-pill exhausted">Exhausted</span>'
                        : '';
                    fibTargetHtml = `
                        <div class="fib-target-cell-wrapper">
                            <span class="fib-target-tag ${tagClass}" title="${safeFibTip}"><span class="fib-lvl">${tagPrefix}</span> <strong>$${nextPrice}</strong> <span class="fib-dist">(${distStr})</span></span>
                            <div class="fib-peak-indicator" title="ATR-Capped Intraday Target: ${peakTarget}">Target Cap: <strong>${peakTarget}</strong>${exhaustedPill} ${atrConfBadge}</div>
                        </div>
                    `;
                }
            } else {
                fibTargetHtml = `<span class="fib-target-tag ${tagClass}" title="${safeFibTip}"><span class="fib-lvl">${tagPrefix}</span> <strong>$${nextPrice}</strong> <span class="fib-dist">(${distStr})</span></span>`;
            }
        }

        const scoutIndicator = row._isScout ? `<span class="scout-dot"></span>` : '';
        const secBadgeHtml = _buildSecBadgeHtml(sym);
        const secNlpBadgeHtml = _buildSecNlpBadgeHtml(sym);
        const planTitle = `${row._isHeld ? 'Open Execution &amp; Risk Ticket' : 'Buy-back checklist'} for ${_escAlertHtml(sym)}`;
        const heldPlanHtml = `<button type="button" class="row-plan-btn" data-plan-ticker="${_escAlertHtml(sym)}" title="${planTitle}">⚡</button>`;
        const vwapNum = Number(row.vwap);
        const hasVwap = isNum(row.vwap) && vwapNum > 0;
        let vwapClass = 'num-col text-muted';
        let vwapTitle = '';
        let vwapGlyph = '';
        if (hasVwap) {
            if (isNum(row.price)) {
                const px = Number(row.price);
                const vwapDist = ((px - vwapNum) / vwapNum) * 100;
                vwapClass = px >= vwapNum ? 'num-col text-green' : 'num-col text-red';
                // Glyph = where price sits vs VWAP (colour alone is not enough for colour-blind users).
                vwapGlyph = `<span class="dir-glyph" aria-hidden="true">${px >= vwapNum ? '▲' : '▼'}</span>`;
                vwapTitle = ` title="Price is ${vwapDist >= 0 ? '+' : ''}${vwapDist.toFixed(2)}% ${px >= vwapNum ? 'above' : 'below'} VWAP (${px >= vwapNum ? 'buyers' : 'sellers'} in control)"`;
            } else {
                vwapClass = 'num-col text-white';
            }
        }
        const rvolNum = Number(row.rvol);
        const hasRvol = Number(row.volume) > 0 && Number.isFinite(rvolNum) && rvolNum > 0;
        let rvolClass = 'text-muted';
        let rvolStyle = '';
        if (hasRvol) {
            if (rvolNum >= 2.0) {
                rvolClass = 'text-green';
                rvolStyle = ' style="font-weight: 600;"';
            } else if (rvolNum >= 1.5) {
                rvolClass = 'text-yellow';
            } else if (rvolNum < 0.5) {
                rvolClass = 'text-muted';
            } else {
                rvolClass = 'text-white';
            }
        }
        const rvolDisplay = hasRvol ? `${rvolNum.toFixed(2)}x` : '—';
        const safeSym = _escAlertHtml(sym);
        const plainSig = _plainSignalFor(row);
        const freshMeta = _priceFreshnessMeta(row);
        const priceTitleAttr = freshMeta.title ? ` title="${_escAlertHtml(freshMeta.title)}"` : '';
        return `
            <tr class="chart-clickable" draggable="true" data-ticker="${safeSym}" tabindex="0" title="Open ${safeSym} details (click or Enter) · drag to reorder">
                <td class="ticker-cell ${row._isScout ? 'is-scout' : ''}" data-sec-ticker="${safeSym}">
                    <span class="ticker-symbol ${dayColor}">${safeSym}</span>
                    <a class="open-charts-link" href="open_charts.html?symbol=${encodeURIComponent(sym)}" target="quant-terminal" title="Open ${safeSym} in Quant Terminal" aria-label="Open ${safeSym} in Quant Terminal">📈</a>
                    ${scoutIndicator}${heldPlanHtml}${secBadgeHtml}${secNlpBadgeHtml}
                </td>
                <td class="num-col ${pClass}"${priceTitleAttr}>${isNum(row.price) ? `$${p}` : p}${freshMeta.tagHtml}</td>
                <td class="num-col ${dayColor}">${_dirGlyph(row.session_change_pct)}${fmtSigned(row.session_change_pct, 2)}</td>
                <td class="num-col pro-col ${gapColor}">${fmtSigned(row.gap_percent, 2)}</td>
                <td class="num-col pro-col">${formatVol(row.volume)}</td>
                <td class="num-col pro-col ${rvolClass}"${rvolStyle} title="Relative Volume vs 20d avg (time-paced)">${rvolDisplay}</td>
                <td class="num-col pro-col">${isNum(row.atr_percent) ? `${fmt(row.atr_percent, 2)}%` : '—'}</td>
                <td class="num-col pro-col ${rsiColor}">${fmt(row.rsi, 1)}</td>
                <td class="pro-col ${vwapClass}"${vwapTitle}>${hasVwap ? `${vwapGlyph}$${fmt(row.vwap, 2)}` : '—'}</td>
                <td class="pro-col">${macdHtml}</td>
                <td>${trendHtml}</td>
                <td>${fibTargetHtml}</td>
                <td class="pro-col">${(() => {
                    const diff = Number(row.gex_diff || 0);
                    let chevron = '';
                    if (diff > 0.005) {
                        chevron = `<span class="text-green" style="margin-left: 4px; font-weight: bold;">▲</span>`;
                    } else if (diff < -0.005) {
                        chevron = `<span class="text-red" style="margin-left: 4px; font-weight: bold;">▼</span>`;
                    }

                    const { value: displayGex, fromColab, vs } = _displayGexFor(row);
                    if (displayGex === null) {
                        return `<span class="dealer-badge dealer-neutral" title="Dealer GEX not available yet">—</span>`;
                    }

                    let dpClass = 'dealer-neutral';
                    if (displayGex > 0.0005) dpClass = 'dealer-long';
                    else if (displayGex < -0.0005) dpClass = 'dealer-short';

                    const gexMeaning = displayGex > 0
                        ? 'Positive GEX: dealer hedging tends to calm price swings.'
                        : (displayGex < 0 ? 'Negative GEX: dealer hedging tends to amplify moves.' : 'Neutral dealer positioning.');
                    let vsTitleAttr = ` title="${gexMeaning}"`;
                    let vsTagHtml = '';
                    if (vs) {
                        const staleTxt = vs.stale ? ' [STALE]' : '';
                        const srcNote = fromColab ? ' · using Colab multi-expiry GEX pre-market' : '';
                        const tip = `${gexMeaning} Vol Surface (${vs.dealer_flow_regime || 'NEUTRAL'}${staleTxt}): Flip $${Number(vs.gamma_flip_multi_expiry || 0).toFixed(2)} | Vanna ${Number(vs.vanna_exposure || 0).toFixed(2)} | Charm ${Number(vs.charm_decay_bias || 0).toFixed(2)} | 25d Skew ${Number(vs.svi_skew_25d || 0).toFixed(2)}%${srcNote}`;
                        vsTitleAttr = ` title="${_escAlertHtml(tip)}"`;
                        const vannaUp = Number(vs.vanna_exposure || 0) >= 0;
                        // Only show a STALE badge when the cell itself is displaying the stale Colab
                        // fallback GEX; fresh live GEX keeps the stale Vol Surface note in the tooltip.
                        if (!vs.stale) {
                            const tagLabel = vannaUp ? 'V+' : 'V-';
                            const tagTip = `Vanna flow ${vannaUp ? 'positive' : 'negative'}: how dealer hedging shifts as options volatility changes (from the Colab volatility surface)`;
                            vsTagHtml = `<span class="vol-surface-tag" title="${tagTip}">${tagLabel}</span>`;
                        } else if (fromColab) {
                            vsTagHtml = `<span class="vol-surface-tag is-stale" title="Using cached Colab volatility-surface GEX (out of date)">STALE</span>`;
                        }
                    }

                    const gexText = (Math.abs(displayGex) > 0 && Math.abs(displayGex) < 0.001)
                        ? displayGex.toFixed(4)
                        : displayGex.toFixed(3);
                    return `<span class="dealer-badge ${dpClass}"${vsTitleAttr}>${gexText}${chevron}</span>${vsTagHtml}`;
                })()}</td>
                <td class="score-col">
                    <span class="signal-plain-pill ${plainSig.cls}" title="Composite Signal Score: ${scoreStr} (scale -6 to +6)">${plainSig.text}${hasScore ? ` <span class="signal-score">${scoreStr}</span>` : ''}</span>${noteHtml}
                </td>
            </tr>
        `;
    };

    // One malformed row must not blank the whole table: render a placeholder row instead.
    const renderRow = (row) => {
        try {
            return renderRowUnsafe(row);
        } catch (e) {
            console.error(`Row render failed for ${row && row.ticker}`, e);
            const sym = String((row && row.ticker) || '?').replace(/[<>&"']/g, '');
            return `<tr class="row-render-error"><td><span class="ticker-symbol">${sym}</span></td><td colspan="${Math.max(1, _visibleTableColCount() - 1)}" data-fullwidth="rest">— data unavailable —</td></tr>`;
        }
    };

    const matchesFilter = (row) => {
        if (_tableFilterMode === 'signals') {
            const scoreNum = Math.abs(Number(row && row.score) || 0);
            if (scoreNum < 3) return false;
        }
        if (_tableFilterQuery) {
            const hay = `${row.ticker || ''} ${row.note || ''} ${row.category || ''}`.toUpperCase();
            if (!hay.includes(_tableFilterQuery)) return false;
        }
        return true;
    };

    const sortGroupRows = (rows) => {
        if (!_tableSortKey || !_tableSortDir) return rows;
        const key = _tableSortKey;
        const mult = _tableSortDir === 'asc' ? 1 : -1;
        return [...rows].sort((a, b) => {
            if (key === 'ticker') {
                return String(a.ticker || '').localeCompare(String(b.ticker || '')) * mult;
            }
            const rawA = _sortValueFor(a, key);
            const rawB = _sortValueFor(b, key);
            const numA = rawA !== null && rawA !== undefined && rawA !== '' ? Number(rawA) : NaN;
            const numB = rawB !== null && rawB !== undefined && rawB !== '' ? Number(rawB) : NaN;
            const validA = Number.isFinite(numA);
            const validB = Number.isFinite(numB);
            if (!validA && !validB) return 0;
            if (!validA) return 1;
            if (!validB) return -1;
            return (numA - numB) * mult;
        });
    };

    const heldRows = _tableFilterMode === 'watchlist' ? [] : sortGroupRows(groups.held.filter(matchesFilter));
    const watchRows = _tableFilterMode === 'held' ? [] : sortGroupRows(groups.watchlist.filter(matchesFilter));
    const scoutRows = (_tableFilterMode === 'held' || _tableFilterMode === 'watchlist')
        ? [] : sortGroupRows(groups.scouts.filter(matchesFilter));

    const fullSpan = _visibleTableColCount();
    const renderHeader = (label, cls = '') => `
        <tr class="table-section-header ${cls}" data-section-row="true">
            <td colspan="${fullSpan}" data-fullwidth="true">${label}</td>
        </tr>
    `;

    if (heldRows.length > 0) {
        html += renderHeader('Your Portfolio', 'portfolio-header');
        heldRows.forEach(t => {
            t._isHeld = true;
            html += renderRow(t);
        });
    }

    if (watchRows.length > 0 || scoutRows.length > 0) {
        html += renderHeader('Strategic Watchlist', 'watchlist-header');
        
        if (watchRows.length > 0) {
            watchRows.forEach(t => html += renderRow(t));
        }

        if (scoutRows.length > 0) {
            html += `
                <tr class="table-sub-header scout-header" data-section-row="true">
                    <td colspan="${fullSpan}" data-fullwidth="true">Scout Intelligence Suggestions</td>
                </tr>
            `;
            scoutRows.forEach(t => {
                // Add scout indicator to the row object for renderRow to pick up
                t._isScout = true; 
                html += renderRow(t);
            });
        }
    }

    if (!html && (_tableFilterQuery || _tableFilterMode !== 'all')) {
        html = `<tr class="table-empty-filter-row" data-section-row="true"><td colspan="${fullSpan}" data-fullwidth="true">No matching tickers for current filter.</td></tr>`;
    }

    _writeTableBody(html);
    prefetchSecDilutionBadges([...heldRows, ...watchRows, ...scoutRows].map(r => r && r.ticker));
    // Keep the Stock Inspector live while the details panel is open.
    const chartOverlay = document.getElementById('chart-modal-overlay');
    if (_chartInspectorSym && chartOverlay && chartOverlay.classList.contains('active')) {
        _renderChartInspector(_chartInspectorSym);
    }
}

// The table is re-rendered on every 3s poll. Writing identical markup is skipped entirely, and
// when it does change, keyboard focus (a row, its ⚡ plan button or SEC link) is put back on
// the same ticker so polling never throws the user out of the table.
let _lastTableBodyHtml = null;

function _focusKeyFor(el, row) {
    if (el === row) return null;
    if (el.classList && el.classList.length) return `.${el.classList[0]}`;
    return el.tagName ? el.tagName.toLowerCase() : null;
}

function _writeTableBody(html) {
    if (!dTableBody || _draggedRow) return;
    if (html === _lastTableBodyHtml && dTableBody.childElementCount > 0) return;
    const active = document.activeElement;
    let restore = null;
    if (active && dTableBody.contains(active)) {
        const row = active.closest('tr[data-ticker]');
        if (row) restore = { ticker: row.getAttribute('data-ticker'), sel: _focusKeyFor(active, row) };
    }
    dTableBody.innerHTML = html;
    _lastTableBodyHtml = html;
    if (restore) {
        const row = [...dTableBody.querySelectorAll('tr[data-ticker]')]
            .find((tr) => tr.getAttribute('data-ticker') === restore.ticker);
        const target = row && (restore.sel ? row.querySelector(restore.sel) : row);
        if (target && typeof target.focus === 'function') {
            try { target.focus({ preventScroll: true }); } catch (_) { target.focus(); }
        }
    }
}

_initRowDragging(dTableBody);
_initRowDragging(document.getElementById('portfolio-positions-body'));

// Enter / Space on a focused row opens that ticker's details.
if (dTableBody && !dTableBody._gemRowKeysBound) {
    dTableBody._gemRowKeysBound = true;
    dTableBody.addEventListener('click', (e) => {
        const target = e.target;
        if (!target || typeof target.closest !== 'function') return;
        if (target.closest('a.open-charts-link, a.sec-dilution-badge')) return;
        const planBtn = target.closest('.row-plan-btn[data-plan-ticker]');
        if (planBtn) {
            e.stopPropagation();
            if (typeof openExecutionPlanModal === 'function') openExecutionPlanModal(planBtn.dataset.planTicker);
            return;
        }
        const row = target.closest('tr.chart-clickable[data-ticker]');
        if (row && dTableBody.contains(row) && typeof openStockDetails === 'function') {
            openStockDetails(row.dataset.ticker);
        }
    });
    dTableBody.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        const row = e.target && e.target.matches && e.target.matches('tr[data-ticker]') ? e.target : null;
        if (!row) return;
        e.preventDefault();
        openStockDetails(row.getAttribute('data-ticker'));
    });
}

if (!document._gemDelegatedActionsBound) {
    document._gemDelegatedActionsBound = true;
    document.addEventListener('click', (e) => {
        const target = e.target;
        if (!target || typeof target.closest !== 'function') return;

        const ackBtn = target.closest('.alert-dismiss-btn[data-ack-event-id]');
        if (ackBtn) {
            if (typeof ackAlertEvent === 'function') ackAlertEvent(ackBtn.dataset.ackEventId);
            return;
        }
        const detailsBtn = target.closest('[data-details-ticker]');
        if (detailsBtn) {
            openStockDetails(detailsBtn.dataset.detailsTicker);
            return;
        }
        const watchDelBtn = target.closest('[data-watch-delete-index]');
        if (watchDelBtn) {
            const idx = Number(watchDelBtn.dataset.watchDeleteIndex);
            if (Number.isInteger(idx) && idx >= 0 && typeof deleteFromWatchlist === 'function') {
                deleteFromWatchlist(idx);
            }
            return;
        }
        const scoutBtn = target.closest('#scout-categories-container .scout-toggle-btn[data-sector]');
        if (scoutBtn) {
            if (typeof toggleScoutCategory === 'function') toggleScoutCategory(scoutBtn.dataset.sector);
            return;
        }
        const ruleBtn = target.closest('[data-rule-action][data-rule-id]');
        if (ruleBtn) {
            const rid = ruleBtn.dataset.ruleId;
            if (ruleBtn.dataset.ruleAction === 'toggle' && typeof toggleAlertRule === 'function') {
                toggleAlertRule(rid);
            } else if (ruleBtn.dataset.ruleAction === 'delete' && typeof deleteAlertRule === 'function') {
                deleteAlertRule(rid);
            }
            return;
        }
        const modalActionBtn = target.closest('[data-plan-action]');
        if (modalActionBtn) {
            if (modalActionBtn.dataset.planAction === 'arm' && typeof armQuickTriggerFromPlan === 'function') {
                armQuickTriggerFromPlan(
                    modalActionBtn.dataset.ticker || '',
                    modalActionBtn.dataset.op || '>=',
                    Number(modalActionBtn.dataset.price),
                    modalActionBtn.dataset.label || ''
                );
            } else if (modalActionBtn.dataset.planAction === 'copy' && typeof copyExecutionOrderText === 'function') {
                copyExecutionOrderText(modalActionBtn.dataset.orderText || '', modalActionBtn);
            }
            return;
        }
        const planBtn = target.closest('[data-plan-ticker]');
        if (planBtn && !planBtn.classList.contains('row-plan-btn')) {
            if (typeof openExecutionPlanModal === 'function') openExecutionPlanModal(planBtn.dataset.planTicker);
            return;
        }
        const retryAnalyticsBtn = target.closest('[data-retry-analytics]');
        if (retryAnalyticsBtn) {
            if (typeof fetchAnalyticsAndBacktest === 'function') fetchAnalyticsAndBacktest();
            return;
        }
        const dismissMacroBtn = target.closest('[data-ack-macro-alert]');
        if (dismissMacroBtn) {
            const macroKey = dismissMacroBtn.getAttribute('data-ack-macro-alert') || '';
            const obsVal = Number(dismissMacroBtn.getAttribute('data-ack-macro-val'));
            if (macroKey) {
                _ackedInformationalMacroAlerts.set(macroKey, Number.isFinite(obsVal) ? obsVal : null);
                if (_lastRenderState) pollData({ refreshLists: false });
            }
            return;
        }
        const expandBriefBtn = target.closest('[data-brief-expand-all]');
        if (expandBriefBtn) {
            _briefShowAll = !_briefShowAll;
            renderActionBrief(_lastBriefState || _lastRenderState, _lastBriefAnalytics || _lastQuantAnalytics);
        }
    });
}

// Session-local acknowledgements for informational macro alerts (never suppresses active global vetoes).
const _ackedInformationalMacroAlerts = new Map();
let _briefShowAll = false;
let _lastBriefState = null;
let _lastBriefAnalytics = null;
let _lastAnalyticsError = null;

function _syncPersistenceDegradedBanner(isDegraded, detailText) {
    const banner = document.getElementById('persistence-degraded-banner');
    const textEl = document.getElementById('persistence-degraded-text');
    if (!banner) return;
    if (!isDegraded) {
        banner.hidden = true;
        if (textEl) textEl.textContent = '';
        return;
    }
    if (textEl) {
        textEl.textContent = `Authoritative financial persistence degraded — ${detailText || 'portfolio and financial state cannot be verified'}. Market quotes shown are non-authoritative.`;
    }
    banner.hidden = false;
}

let _pollInFlight = false;

async function pollData(options = {}) {
    if (_pollInFlight) return;
    _pollInFlight = true;
    try {
        // Explicit pollData() refreshes portfolio/watchlist; the 3s interval passes refreshLists every ~15s.
        const active = document.activeElement;
        const shouldRefreshLists = options.refreshLists !== false;
        if (shouldRefreshLists && (!active || (!active.classList.contains('portfolio-input') && active !== dAddWatchlistTicker))) {
            fetchPortfolio();
            fetchWatchlist();
        }

        const res = await fetch(`${API_BASE}/data`);
        const state = await res.json();

        // Handle initial boot/fetch progress bar
        if (state && state.boot_phase) {
            dIndicator.classList.add('active');
            let displayStatus = state.status || 'INITIALIZING...';
            dStatus.textContent = displayStatus;
            dStatus.style.color = 'var(--yellow)';

            // Disable Consult AI Council button
            const launcher = document.getElementById('launch-chat-btn');
            if (launcher) {
                launcher.disabled = true;
                launcher.style.opacity = '0.4';
                launcher.style.pointerEvents = 'none';
                launcher.title = 'Consulting the AI Council is locked until all ticker data has loaded.';
            }

            // Show container & blur table
            if (dProgressContainer) dProgressContainer.style.display = 'block';
            if (dTableContainer) dTableContainer.classList.add('blurred-view');
            
            const phase = state.boot_phase;
            const progress = state.boot_progress || 0;
            const total = state.boot_total || 100;
            const ticker = state.boot_ticker || '';

            let overallPercent = 0;
            let phaseTitle = 'Initializing System';
            let phaseDesc = 'Setting up real-time stock scanners...';

            if (phase === 'STARTING_UP') {
                overallPercent = 5;
                phaseTitle = 'Starting Daemon...';
                phaseDesc = 'Preparing historical data structures';
            } else if (phase === 'TECHNICAL_ANALYSIS') {
                // Phase 1 maps to 5% to 50%
                overallPercent = Math.round(5 + (progress / total) * 45);
                phaseTitle = 'Phase 1: Loading Technical History';
                phaseDesc = `Downloading 200-day daily charts to calculate SMAs and ATR%`;
            } else if (phase === 'GEX_PROFILES') {
                if (ticker === 'COMPLETE') {
                    // Hold window at 100% before dismissal
                    overallPercent = 100;
                    phaseTitle = '✅ System Ready';
                    phaseDesc = `All market data loaded. Launching dashboard...`;
                } else {
                    // Phase 2 maps to 50% to 95%
                    overallPercent = Math.round(50 + (progress / total) * 45);
                    phaseTitle = 'Phase 2: Compiling Option GEX Profiles';
                    phaseDesc = `Fetching option chains & computing synthetic Gamma curves`;
                }
            }

            // Ensure constraints
            overallPercent = Math.max(0, Math.min(100, overallPercent));
            
            // Prevent backward jumps due to async race conditions (persists across refreshes)
            let maxBoot = parseInt(sessionStorage.getItem('max_boot_percent') || '0');
            if (overallPercent > maxBoot) {
                sessionStorage.setItem('max_boot_percent', overallPercent);
            } else {
                overallPercent = maxBoot;
            }

            if (dProgressPhase) dProgressPhase.textContent = phaseTitle;
            if (dProgressStatus) dProgressStatus.textContent = phaseDesc;
            if (dProgressBar) dProgressBar.style.width = `${overallPercent}%`;
            if (dProgressPercent) dProgressPercent.textContent = `${overallPercent}%`;
            
            if (dProgressDetails) {
                if (ticker === 'COMPLETE') {
                    dProgressDetails.innerHTML = `<span class="loading-ticker">All systems ready — initializing live data stream</span>`;
                } else if (ticker && ticker !== 'SYSTEM') {
                    dProgressDetails.innerHTML = `Loading ticker data: <span class="loading-ticker">${_escAlertHtml(ticker)}</span> [${Number(progress) || 0}/${Number(total) || 0}]`;
                } else {
                    dProgressDetails.innerHTML = `Synchronizing state with SSoT database...`;
                }
            }

            // Do not render table data yet
            return;
        } else {
            // Enable Consult AI Council button
            const launcher = document.getElementById('launch-chat-btn');
            if (launcher) {
                launcher.disabled = false;
                launcher.style.opacity = '1';
                launcher.style.pointerEvents = 'auto';
                launcher.title = 'Consult AI Council';
            }

            // Initialization is complete, hide container & remove blur
            if (dProgressContainer) dProgressContainer.style.display = 'none';
            if (dTableContainer) dTableContainer.classList.remove('blurred-view');
            sessionStorage.removeItem('max_boot_percent');
        }

        // Calculate GEX deltas for the current poll cycle
        if (state && state.tickers) {
            const newGexCache = {};
            state.tickers.forEach(t => {
                const sym = t.ticker;
                const currentGex = t.net_gex_total || 0;
                if (prevGex[sym] !== undefined) {
                    t.gex_diff = currentGex - prevGex[sym];
                } else {
                    t.gex_diff = 0;
                }
                newGexCache[sym] = currentGex;
            });
            prevGex = newGexCache;
        }

        if (state && Object.keys(state).length > 0) {
            const rawStatus = String(state.status || '');
            const metaReliability = String((state._meta && state._meta.reliability) || '').toUpperCase();
            const isPersistenceDegraded = Boolean(
                state.financial_state_valid === false
                || metaReliability === 'DEGRADED'
                || /^DEGRADED\b/i.test(rawStatus)
            );
            const persistenceErr = String(
                state.persistence_error
                || (state._meta && state._meta.persistence_error)
                || (isPersistenceDegraded ? rawStatus : '')
            ).trim();

            if (isPersistenceDegraded) {
                _setClass(dIndicator, 'active', false);
                _setClass(dIndicator, 'degraded', true);
                dStatus.textContent = 'DEGRADED · Persistence';
                dStatus.style.color = 'var(--red)';
                dStatus.title = persistenceErr || 'Authoritative financial state unavailable';
                _syncPersistenceDegradedBanner(true, persistenceErr);
            } else {
                _setClass(dIndicator, 'degraded', false);
                dIndicator.classList.add('active');
                let displayStatus = rawStatus || 'FETCHING DATA...';
                if (displayStatus === 'UNKNOWN') displayStatus = 'FETCHING DATA...';
                dStatus.textContent = displayStatus;
                dStatus.title = '';

                let statColor = 'var(--green)';
                if (state.status === 'PRE-MARKET') statColor = 'var(--accent)';
                else if (state.status === 'AFTER-HOURS') statColor = 'var(--purple)';
                else if (state.status === 'CLOSED') statColor = 'var(--red)';
                else if (displayStatus === 'FETCHING DATA...') statColor = 'var(--yellow)';
                dStatus.style.color = statColor;
                _syncPersistenceDegradedBanner(false, '');
            }

            // Updated time from canonical backend UTC snapshot timestamp (never Date.now())
            _renderSnapshotTimestamp(state);

            // Volatility Regime pill
            updateVolatilityRegimePill(state);

            if (state.precomputed_analytics && typeof state.precomputed_analytics === 'object') {
                _lastQuantAnalytics = state.precomputed_analytics;
                window._lastQuantAnalytics = _lastQuantAnalytics;
                _lastAnalyticsError = null;
                _lastAnalyticsLiveFetchMs = Date.now();
                renderQuantAnalyticsPanel(_lastQuantAnalytics, _lastBacktestSummary);
            } else {
                const stateStamp = String((state._meta && state._meta.timestamp_utc) || state.timestamp || '');
                const hasLiveQuotes = Array.isArray(state.tickers)
                    && state.tickers.some((t) => t && t.price_validity === 'VALID' && Number(t.price) > 0);
                const missingTranchesNow = _analyticsHasUnpricedPositions(_lastQuantAnalytics, state);
                const cycleAdvanced = Boolean(stateStamp && stateStamp !== _lastAnalyticsStateStamp);
                const elapsedMs = Date.now() - _lastAnalyticsLiveFetchMs;
                const staleInterval = hasLiveQuotes ? elapsedMs >= 15000 : elapsedMs >= 60000;
                if ((hasLiveQuotes && (missingTranchesNow || cycleAdvanced || staleInterval)) || (!hasLiveQuotes && staleInterval && (!_lastQuantAnalytics || _lastAnalyticsError))) {
                    if (stateStamp) _lastAnalyticsStateStamp = stateStamp;
                    refreshQuantAnalyticsLive();
                }
            }

            // Render table with bifurcated sections
            renderTable(state.tickers, state);
            renderActionBrief(state, _lastQuantAnalytics);
            
            // Render Macro HUD dynamic cards
            if (state.tickers) {
                state.tickers.forEach(t => {
                    if (t && t.ticker) {
                        latestTickersMap[t.ticker.toUpperCase()] = t;
                    }
                });
                if (!document.activeElement || !document.activeElement.closest('.manager-table')) {
                    updatePortfolioTotals();
                }
                if (Array.isArray(_lastWatchlistItems)) {
                    renderWatchlist(_lastWatchlistItems);
                }
                const backendVetoes = (_lastQuantAnalytics && Array.isArray(_lastQuantAnalytics.global_vetoes))
                    ? _lastQuantAnalytics.global_vetoes
                    : null;
                const activeVetoRuleIds = new Set(
                    (backendVetoes || []).map((v) => String((v && v.rule_id) || '').toUpperCase()).filter(Boolean)
                );
                const activeVetoActions = new Set(
                    (backendVetoes || []).map((v) => String((v && v.action) || '').toUpperCase()).filter(Boolean)
                );
                const hasBackendVetoData = backendVetoes !== null;
                const volVetoActive = activeVetoRuleIds.has('ENH_72') || activeVetoActions.has('VETO_NEW_RISK');
                const spyVetoActive = activeVetoRuleIds.has('MANDATE_48') || activeVetoActions.has('FREEZE_NEW_CAPITAL');
                let hudHtml = '';
                
                currentMacroTickers.forEach(tickerStr => {
                    const row = state.tickers.find(t => t.ticker === tickerStr);
                    const displayTicker = tickerStr.replace(/^\^/, '');
                    const symUpper = tickerStr.toUpperCase();
                    const isMacroVeto = Boolean(
                        hasBackendVetoData
                            ? (
                                ((symUpper === '^VIX' || symUpper === '^VVIX') && volVetoActive)
                                || (symUpper === 'SPY' && spyVetoActive)
                            )
                            : false
                    );
                    const label = MACRO_LABELS[tickerStr] || tickerStr;
                    const subtitleRaw = MACRO_SUBTITLES[tickerStr] || (label !== tickerStr ? label : '');
                    const subtitle = subtitleRaw && subtitleRaw.toUpperCase() !== displayTicker.toUpperCase() ? subtitleRaw : '';
                    const title = subtitle ? `${subtitle} (${tickerStr})` : tickerStr;
                    const vetoChip = isMacroVeto ? `<span class="macro-veto-chip" title="Threshold breach — active long-risk veto">VETO</span>` : '';
                    const headerHtml = `
                        <div class="macro-card-header" title="${title}">
                            <span class="macro-ticker">${displayTicker}${vetoChip}</span>
                            ${subtitle ? `<span class="macro-subtitle">${subtitle}</span>` : ''}
                        </div>
                    `;
                    
                    if (row) {
                        latestMacroData[tickerStr] = row;
                        const changeVal = Number(row.session_change_pct) || 0;
                        const changeGlyph = changeVal > 0 ? '▲ ' : (changeVal < 0 ? '▼ ' : '');
                        const changeStr = changeGlyph + (changeVal > 0 ? '+' : '') + changeVal.toFixed(2) + '%';
                        const isInvertedRiskMacro = symUpper === '^VIX' || symUpper === '^VVIX' || symUpper === 'VIXY';
                        const changeColor = isInvertedRiskMacro
                            ? (changeVal > 0 ? 'text-red' : (changeVal < 0 ? 'text-green' : 'text-muted'))
                            : (changeVal > 0 ? 'text-green' : (changeVal < 0 ? 'text-red' : 'text-muted'));
                        
                        const INDEX_GEX_TICKERS = new Set(['SPY', 'QQQ', 'IWM', 'DIA']);
                        let gexLine = '';
                        const rawGex = Number(row.net_gex_total);
                        if (INDEX_GEX_TICKERS.has(symUpper)) {
                            if (Number.isFinite(rawGex) && rawGex !== 0) {
                                const gexSign = rawGex > 0 ? '+' : '';
                                const gexVal = `${gexSign}${rawGex.toFixed(3)}`;
                                let gexColor = 'text-muted';
                                if (rawGex > 0.005) {
                                    gexColor = 'text-green';
                                } else if (rawGex < -0.005) {
                                    gexColor = 'text-red';
                                }
                                
                                const diff = row.gex_diff || 0;
                                let chevron = '';
                                if (diff > 0.005) {
                                    chevron = `<span class="text-green" style="margin-left: 2px; font-weight: bold;">▲</span>`;
                                } else if (diff < -0.005) {
                                    chevron = `<span class="text-red" style="margin-left: 2px; font-weight: bold;">▼</span>`;
                                }
                                gexLine = `<div class="macro-gex ${gexColor}"><span class="macro-gex-label">GEX</span><span>${gexVal}${chevron}</span></div>`;
                            } else {
                                gexLine = `<div class="macro-gex text-muted"><span class="macro-gex-label">GEX</span><span>—</span></div>`;
                            }
                        }

                        hudHtml += `
                            <div class="macro-card glass-panel${isMacroVeto ? ' macro-card-alert' : ''}" id="macro-card-${tickerStr.replace(/[^a-zA-Z0-9]/g, '')}">
                                ${headerHtml}
                                <div class="macro-metrics">
                                    <div class="macro-val">${(row.price || 0).toFixed(2)}</div>
                                    <div class="macro-gap ${changeColor}"><span>${changeStr}</span></div>
                                </div>
                                ${gexLine}
                            </div>
                        `;
                    } else {
                        hudHtml += `
                            <div class="macro-card glass-panel empty-card" id="macro-card-${tickerStr.replace(/[^a-zA-Z0-9]/g, '')}">
                                ${headerHtml}
                                <div class="macro-metrics">
                                    <div class="macro-val text-muted">—</div>
                                    <div class="macro-gap text-muted">Awaiting data...</div>
                                </div>
                            </div>
                        `;
                    }
                });
                
                dDynamicMacroCards.innerHTML = hudHtml;
                
                // Alerts mapping: backend global_vetoes are authoritative (never duplicated in JS
                // thresholds, never suppressible by acknowledgement). Intraday IEF ETF move is
                // clearly distinguished from the 20-day Bonds (Rates + Credit) header indicator.
                const alertsContent = document.getElementById('alerts-content');
                const topBar = document.getElementById('top-alert-bar');
                const vix = state.tickers.find(t => t.ticker === '^VIX');
                const ief = state.tickers.find(t => t.ticker === 'IEF');
                let alertsHtml = '';
                const alertKeys = [];
                const dynamicUpdates = {};
                const renderedAlertTickers = new Set();

                const vixChangePct = vix
                    ? (Number.isFinite(Number(vix.session_change_pct)) ? Number(vix.session_change_pct) : Number(vix.gap_percent))
                    : NaN;
                const iefChangePct = ief
                    ? (Number.isFinite(Number(ief.session_change_pct)) ? Number(ief.session_change_pct) : Number(ief.gap_percent))
                    : NaN;

                (backendVetoes || []).forEach((v, idx) => {
                    if (!v || typeof v !== 'object') return;
                    const rid = String(v.rule_id || '').toUpperCase();
                    const act = String(v.action || '').toUpperCase();
                    if (rid === 'IEF_YIELD_ALERT' || act === 'YIELDS_RISING_RISK') {
                        // Intraday Treasury ETF move: informational notice, distinct from 20D Bonds indicator,
                        // supports session-local acknowledgement (re-arms if IEF drops >= 0.25% further).
                        const ackedAt = _ackedInformationalMacroAlerts.get('IEF_INTRADAY');
                        const rearmed = ackedAt !== undefined && Number.isFinite(iefChangePct) && Number.isFinite(ackedAt) && iefChangePct <= (ackedAt - 0.25);
                        if (rearmed) _ackedInformationalMacroAlerts.delete('IEF_INTRADAY');
                        if (!_ackedInformationalMacroAlerts.has('IEF_INTRADAY')) {
                            const iefPctText = Number.isFinite(iefChangePct) ? `${iefChangePct.toFixed(2)}%` : '';
                            const iefTitle = 'Intraday IEF 7-10Y Treasury ETF price move (distinct from the 20-day Bonds Rates + Credit stress indicator). Dismiss hides until IEF drops an additional 0.25%.';
                            alertsHtml += `<div class="alert-item warning" data-ticker="IEF" data-macro-alert="IEF_INTRADAY" title="${_escAlertHtml(iefTitle)}"><span>📉 INTRADAY TREASURY ETF (IEF <span class="ief-bond-pct">${iefPctText || 'down'}</span>) — rising yields headwind</span><button type="button" class="alert-dismiss-btn" data-ack-macro-alert="IEF_INTRADAY" data-ack-macro-val="${Number.isFinite(iefChangePct) ? iefChangePct.toFixed(2) : ''}" aria-label="Acknowledge intraday Treasury ETF alert" title="Dismiss for this session (re-arms if IEF falls 0.25% further)">&times;</button></div>`;
                            renderedAlertTickers.add('IEF');
                            alertKeys.push('IEF:INTRADAY');
                            if (iefPctText) dynamicUpdates['.ief-bond-pct'] = iefPctText;
                        }
                        return;
                    }
                    // Authoritative active global vetoes (e.g., ENH_72 volatility veto, MANDATE_48 SPY SHORT_GAMMA):
                    // non-suppressible so a genuine active global veto can never be acknowledged away.
                    if (rid === 'ENH_72' || act === 'VETO_NEW_RISK') {
                        const vixLiveText = vix && Number.isFinite(Number(vix.price))
                            ? `${Number(vix.price).toFixed(2)}${Number.isFinite(vixChangePct) ? ` (${vixChangePct >= 0 ? '+' : ''}${vixChangePct.toFixed(2)}%)` : ''}`
                            : '';
                        const reasonClean = _escAlertHtml(_stripRuleIds(v.reason || 'Volatility risk veto active'));
                        const bodyTxt = vixLiveText
                            ? `⚠️ RISK VETO: VOLATILITY ELEVATED — VIX <span class="vix-spike-pct">${vixLiveText}</span>`
                            : `⚠️ RISK VETO: ${reasonClean}`;
                        alertsHtml += `<div class="alert-item critical" data-ticker="^VIX" data-global-veto="true" title="${reasonClean} (Active risk guard — clears automatically when conditions recover)"><span>${bodyTxt}</span></div>`;
                        renderedAlertTickers.add('^VIX');
                        alertKeys.push('VETO:ENH_72');
                        if (vixLiveText) dynamicUpdates['.vix-spike-pct'] = vixLiveText;
                    } else if (rid === 'MANDATE_48' || act === 'FREEZE_NEW_CAPITAL') {
                        const reasonClean = _escAlertHtml(_stripRuleIds(v.reason || 'SPY dealer short gamma — new capital deployment restricted'));
                        alertsHtml += `<div class="alert-item critical" data-ticker="SPY" data-global-veto="true" title="${reasonClean} (Active risk guard — clears automatically when SPY dealer gamma turns positive)"><span>🛡️ RISK VETO: SPY SHORT GAMMA — new entries restricted</span></div>`;
                        renderedAlertTickers.add('SPY');
                        alertKeys.push('VETO:MANDATE_48');
                    } else {
                        const reasonClean = _escAlertHtml(_stripRuleIds(v.reason || _friendlyEnum(act) || 'Global risk veto active'));
                        alertsHtml += `<div class="alert-item critical" data-global-veto="true" title="${reasonClean}"><span>⚠️ RISK VETO: ${reasonClean}</span></div>`;
                        alertKeys.push(`VETO:${rid || idx}`);
                    }
                });

                const alertState = state.alerts || {};
                const rawUnacked = Array.isArray(alertState.unacknowledged_events) ? alertState.unacknowledged_events : [];
                const sevRankMap = { critical: 3, warning: 2, info: 1 };
                const dedupOrder = [];
                const dedupBest = new Map();
                rawUnacked.forEach((ev, idx) => {
                    if (!ev || ev.acknowledged) return;
                    const sym = String(ev.ticker || '').trim().toUpperCase();
                    if (sym && renderedAlertTickers.has(sym)) return;
                    const key = sym || `__event__:${ev.event_id || idx}`;
                    const sev = (ev.severity === 'critical' || ev.severity === 'warning') ? ev.severity : 'info';
                    const rank = sevRankMap[sev] || 1;
                    const prev = dedupBest.get(key);
                    if (!prev) {
                        dedupOrder.push(key);
                        dedupBest.set(key, { rank, ev });
                    } else if (rank > prev.rank) {
                        dedupBest.set(key, { rank, ev });
                    }
                });
                const unackedEvents = dedupOrder.map((k) => dedupBest.get(k).ev);
                unackedEvents.forEach((ev) => {
                    const sev = (ev.severity === 'critical' || ev.severity === 'warning') ? ev.severity : 'info';
                    const icon = sev === 'critical' ? '🚨' : (sev === 'warning' ? '⚠️' : '🔔');
                    const evId = _escAlertHtml(ev.event_id || '');
                    const evTicker = _escAlertHtml(String(ev.ticker || '').trim().toUpperCase());
                    const rawMsg = _stripRuleIds(ev.message || `${ev.ticker || ''} triggered`);
                    const timingAt = rawMsg.indexOf(' · ⏱ ');
                    const evMsg = _escAlertHtml(timingAt >= 0 ? rawMsg.slice(0, timingAt) : rawMsg);
                    // Time-of-day context (data release / European close): shown muted, never changes severity.
                    const timingHtml = timingAt >= 0
                        ? ` <span class="alert-timing-note" title="Context only: this alert fired in a window known for whipsaw">⏱ ${_escAlertHtml(rawMsg.slice(timingAt + 5))}</span>`
                        : '';
                    if (ev.source === 'news_monitor') {
                        alertsHtml += _renderNewsAlertItem(ev, sev, evId, evTicker, evMsg);
                        alertKeys.push(`ev:${ev.event_id || evTicker}:${sev}:${evMsg}:${Number(ev.related_count) || 0}`);
                        _notifyNewAlertEvent(ev);
                        return;
                    }
                    alertsHtml += `<div class="alert-item ${sev}" data-event-id="${evId}" data-ticker="${evTicker}"><span>${icon} ${evMsg}${timingHtml}</span><button type="button" class="alert-dismiss-btn" data-ack-event-id="${evId}" aria-label="Acknowledge alert" title="Acknowledge alert">&times;</button></div>`;
                    alertKeys.push(`ev:${ev.event_id || evTicker}:${sev}:${evMsg}`);
                    _notifyNewAlertEvent(ev);
                });

                if (Array.isArray(alertState.rules)) {
                    renderAlertRules(alertState.rules);
                }
                
                renderAlertTicker(alertsContent, alertsHtml, alertKeys.join('|'), dynamicUpdates);
                if (topBar) _setClass(topBar, 'has-alerts', Boolean(alertsHtml));
            }

        } else {
             dIndicator.classList.remove('active');
             dStatus.textContent = 'FETCHING DATA...';
             dStatus.style.color = 'var(--yellow)';
        }

    } catch (e) {
        console.error("Polling error", e);
        dIndicator.classList.remove('active');
        dStatus.textContent = 'DISCONNECTED';
        dStatus.style.color = 'var(--red)';
    } finally {
        _pollInFlight = false;
    }
}

// Start
init();

// Watchlist Logic
let _currentWatchlistSet = new Set();
let _lastWatchlistItems = null;

async function fetchWatchlist() {
    if (document.activeElement === dAddWatchlistTicker) return;
    try {
        const res = await fetch(`${API_BASE}/watchlist`);
        const data = await res.json();
        renderWatchlist(data);
    } catch (e) { console.error("Watchlist fetch failed", e); }
}

function renderWatchlist(list) {
    if (Array.isArray(list)) {
        _lastWatchlistItems = list.slice();
        _currentWatchlistSet = new Set(list.map((t) => String(t || '').trim().toUpperCase()).filter(Boolean));
        if (typeof renderScoutRankingsModal === 'function') renderScoutRankingsModal();
    }
    if (!dWatchlistContainer || !Array.isArray(list)) return;
    const tickerMap = (typeof latestTickersMap !== 'undefined' && latestTickersMap) ? latestTickersMap : {};
    let html = '';
    list.forEach((ticker, index) => {
        const symUpper = String(ticker || '').trim().toUpperCase();
        const safeTicker = _escAlertHtml(ticker);
        const q = symUpper ? tickerMap[symUpper] : null;
        const px = q && Number(q.price);
        const chg = q && q.session_change_pct !== null && q.session_change_pct !== undefined ? Number(q.session_change_pct) : null;
        const pxHtml = Number.isFinite(px) && px > 0
            ? `<span class="watch-tag-price">$${px.toFixed(2)}</span>`
            : '<span class="watch-tag-price text-muted">—</span>';
        const chgHtml = Number.isFinite(chg)
            ? `<span class="watch-tag-chg ${chg >= 0 ? 'text-green' : 'text-red'}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</span>`
            : '';
        html += `
            <div class="watch-tag">
                <button type="button" class="positions-ticker-btn" data-details-ticker="${safeTicker}" title="Open ${safeTicker} details">${safeTicker}</button>
                <span class="watch-tag-right">
                    <span class="watch-tag-quote">${pxHtml}${chgHtml}</span>
                    <button type="button" class="delete-btn" data-watch-delete-index="${index}" aria-label="Remove ${safeTicker}" title="Remove from watchlist">&times;</button>
                </span>
            </div>
        `;
    });
    dWatchlistContainer.innerHTML = html;
}

async function addToWatchlist() {
    const ticker = dAddWatchlistTicker.value.trim().toUpperCase();
    if (!ticker) return;
    try {
        const res = await fetch(`${API_BASE}/watchlist`);
        const list = await res.json();
        if (list.includes(ticker)) return;
        list.push(ticker);
        await saveWatchlist(list);
        dAddWatchlistTicker.value = '';
    } catch (e) {}
}

async function deleteFromWatchlist(index) {
    try {
        const res = await fetch(`${API_BASE}/watchlist`);
        const list = await res.json();
        list.splice(index, 1);
        await saveWatchlist(list);
    } catch (e) {}
}

function _setWatchlistStatus(msg, isError = false, autoClearMs = 0) {
    const statusEl = getWatchlistStatusEl();
    if (!statusEl) return;
    statusEl.textContent = msg;
    statusEl.className = msg
        ? `status-message inline-feedback active ${isError ? 'text-red' : 'text-green'}`
        : 'status-message inline-feedback';
    if (msg && autoClearMs > 0) {
        setTimeout(() => {
            if (statusEl.textContent === msg) {
                statusEl.textContent = '';
                statusEl.className = 'status-message inline-feedback';
            }
        }, autoClearMs);
    }
}

async function saveWatchlist(list) {
    try {
        const res = await fetch(`${API_BASE}/watchlist`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(list)
        });
        if (res.ok) {
            await fetchWatchlist();
            _setWatchlistStatus("Watchlist updated! (Table refreshing...)", false, 3000);
            pollData(); // Force immediate refresh
        } else {
            // e.g. 400 invalid ticker, 503 persistence failure: say so and resync to what is stored
            const data = await res.json().catch(() => ({}));
            await fetchWatchlist();
            _setWatchlistStatus(`Watchlist not saved: ${data.detail || `HTTP ${res.status}`}`, true);
        }
    } catch (e) {
        console.error("Watchlist update failed", e);
        _setWatchlistStatus("Watchlist not saved: connection failed.", true);
    }
}

// Scout Logic
const VERIFIED_SCOUT_SECTORS = [
    "Technology", "Healthcare", "Financials", "Energy", "Industrials", 
    "Consumer Discretionary", "Consumer Staples", "Utilities", 
    "Real Estate", "Materials", "Communication Services",
    "AI & Data", "Aerospace & Defense", "Biotech", "Semiconductors"
];
let activeScoutCategories = [];

async function fetchScoutCategories() {
    try {
        const res = await fetch(`${API_BASE}/scout_categories`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const activeCategories = await res.json();
        renderScoutCategories(Array.isArray(activeCategories) ? activeCategories : []);
    } catch (e) { console.error("Scout categories fetch failed", e); }
}

function renderScoutCategories(activeList) {
    if (!dScoutContainer) return;
    const normalized = Array.isArray(activeList) ? activeList : [];
    activeScoutCategories = [...normalized];
    const activeSet = new Set(normalized);
    
    let html = '';
    VERIFIED_SCOUT_SECTORS.forEach(sector => {
        const isActive = activeSet.has(sector);
        const safeSector = _escAlertHtml(sector);
        const style = isActive 
            ? 'background: rgba(0, 255, 148, 0.2); border-color: var(--green); color: var(--green);' 
            : 'background: rgba(255, 255, 255, 0.03); border-color: var(--panel-border); color: var(--text-dim);';
        
        html += `
            <button type="button"
                    class="scout-toggle-btn${isActive ? ' active' : ''}"
                    aria-pressed="${isActive ? 'true' : 'false'}"
                    data-sector="${safeSector}"
                    style="padding: 4px 8px; border-radius: 4px; border: 1px solid; font-size: var(--text-xs); font-weight: 600; cursor: pointer; transition: background-color 0.2s, border-color 0.2s, color 0.2s; ${style}">
                ${safeSector}
            </button>
        `;
    });
    dScoutContainer.innerHTML = `<div style="display: flex; flex-wrap: wrap; gap: 6px;">${html}</div>`;
}

async function toggleScoutCategory(sector) {
    try {
        let list = [...activeScoutCategories];
        try {
            const res = await fetch(`${API_BASE}/scout_categories`);
            if (res.ok) {
                const serverList = await res.json();
                if (Array.isArray(serverList)) list = serverList;
            }
        } catch (fetchErr) {
            console.warn("Using cached scout categories during toggle:", fetchErr);
        }
        
        if (list.includes(sector)) {
            list = list.filter(c => c !== sector);
        } else {
            list.push(sector);
        }
        
        await saveScoutCategories(list);
    } catch (e) {
        console.error("Toggle failed", e);
        showFeedback(null, '', e.message || 'Failed to toggle scout sector.', true, dAiScoutStatus);
    }
}

async function saveScoutCategories(list) {
    try {
        const res = await fetch(`${API_BASE}/scout_categories`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(list)
        });
        let data = null;
        try { data = await res.json(); } catch (_) { data = null; }
        if (res.ok) {
            const updatedList = data && Array.isArray(data.categories) ? data.categories : list;
            renderScoutCategories(updatedList);
            if (dAiScoutStatus) {
                dAiScoutStatus.textContent = '';
                dAiScoutStatus.className = 'status-message inline-feedback';
            }
            pollData(); // Force immediate refresh to pull newly scanned scouts
        } else {
            const errMsg = (data && (data.detail || data.message)) || `Failed to save scout sector (HTTP ${res.status})`;
            console.error("Scout categories save rejected:", res.status, errMsg);
            showFeedback(null, '', errMsg, true, dAiScoutStatus);
        }
    } catch (e) {
        console.error("Scout categories update failed", e);
        showFeedback(null, '', e.message || 'Scout categories update failed.', true, dAiScoutStatus);
    }
}

async function fetchScoutConfig() {
    try {
        const res = await fetch(`${API_BASE}/scout_config`);
        const config = await res.json();
        if (dAiScoutLimitSelect && config.scout_limit !== undefined) {
            dAiScoutLimitSelect.value = config.scout_limit;
        }
        if (dAiScoutMaxRsiSelect && config.scout_max_rsi !== undefined) {
            dAiScoutMaxRsiSelect.value = config.scout_max_rsi;
        }
    } catch (e) {
        console.error("Failed to fetch scout config:", e);
    }
}

async function saveScoutConfig() {
    try {
        const limit = dAiScoutLimitSelect ? parseInt(dAiScoutLimitSelect.value) : 2;
        const max_rsi = dAiScoutMaxRsiSelect ? parseInt(dAiScoutMaxRsiSelect.value) : 75;
        const res = await fetch(`${API_BASE}/scout_config`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ scout_limit: limit, scout_max_rsi: max_rsi })
        });
        if (res.ok) {
            const updated = await res.json();
            console.log("Scout config saved successfully:", updated);
        }
    } catch (e) {
        console.error("Failed to save scout config:", e);
    }
}

if (dAiScoutLimitSelect) {
    dAiScoutLimitSelect.addEventListener('change', saveScoutConfig);
}
if (dAiScoutMaxRsiSelect) {
    dAiScoutMaxRsiSelect.addEventListener('change', saveScoutConfig);
}


// Global Exports
window.deleteFromWatchlist = deleteFromWatchlist;
window.toggleScoutCategory = toggleScoutCategory;
window.setWorkspaceView = setWorkspaceView;
window.runScout = runScout;

// ─── Key-Level Triggers & Low-Power Sentinel Controllers ───
const _seenAlertEventIds = new Set();
let _alertRulesCache = [];
let _sentinelStateCache = null;

function _escAlertHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

let _alertAudioContext = null;

function _notifyNewAlertEvent(ev) {
    if (!ev || !ev.event_id || _seenAlertEventIds.has(ev.event_id)) return;
    _seenAlertEventIds.add(ev.event_id);
    try {
        if (typeof window.Notification === 'function' && window.Notification.permission === 'granted') {
            new window.Notification(`GEM Alert: ${ev.ticker || 'Level'}`, { body: ev.message || ev.label || '' });
        }
    } catch (_) { /* ignore headless/jsdom notification errors */ }
    try {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (AudioCtx) {
            if (!_alertAudioContext || _alertAudioContext.state === 'closed') {
                _alertAudioContext = new AudioCtx();
            }
            const ctx = _alertAudioContext;
            if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
                ctx.resume().catch(() => {});
            }
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = 'sine';
            osc.frequency.value = ev.severity === 'critical' ? 880 : 660;
            gain.gain.value = 0.04;
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.14);
        }
    } catch (_) { /* ignore audio context restrictions */ }
}

// ─── News alert monitor (macro / policy / 8-K / stock headlines) ───
const NEWS_CATEGORY_LABELS = { macro: 'MACRO', political: 'POLICY', sec_filing: '8-K', stock: 'STOCK', sector: 'SECTOR' };
let _newsMonitorStateCache = null;

function _safeHttpUrl(raw) {
    const s = String(raw || '').trim();
    return /^https?:\/\/[^\s"'<>]+$/i.test(s) ? s : '';
}

function _renderNewsAlertItem(ev, sev, evId, evTicker, evMsg) {
    const catKey = Object.prototype.hasOwnProperty.call(NEWS_CATEGORY_LABELS, ev.news_category) ? ev.news_category : 'sector';
    const pill = `<span class="news-cat-pill ${catKey}" title="${_escAlertHtml(ev.feed || 'News')}">${NEWS_CATEGORY_LABELS[catKey]}</span>`;
    const url = _safeHttpUrl(ev.url);
    const link = url
        ? `<a class="news-source-link" href="${_escAlertHtml(url)}" target="_blank" rel="noopener noreferrer" title="Open source: ${_escAlertHtml(ev.feed || 'article')}">↗</a>`
        : '';
    const torque = Number.isFinite(Number(ev.torque_score)) ? ` title="Torque ${Number(ev.torque_score)}/10${ev.direction ? ` · ${_escAlertHtml(ev.direction)}` : ''}"` : '';
    const relN = Math.max(0, Math.floor(Number(ev.related_count) || 0));
    const related = relN ? `<span class="news-related-count" title="${relN} more headline${relN === 1 ? '' : 's'} about the same story were grouped here">+${relN} related</span>` : '';
    return `<div class="alert-item ${sev} news-alert" data-event-id="${evId}" data-ticker="${evTicker}">${pill}<span${torque}>📰 ${evMsg}</span>${related}${link}<button type="button" class="alert-dismiss-btn" data-ack-event-id="${evId}" aria-label="Acknowledge alert" title="Acknowledge alert">&times;</button></div>`;
}

function renderNewsMonitorStatus(nm) {
    if (!nm || typeof nm !== 'object') return;
    _newsMonitorStateCache = nm;
    const cfg = nm.config || {};
    const toggleBtn = document.getElementById('news-monitor-toggle-btn');
    const intervalSel = document.getElementById('news-monitor-interval-select');
    const statusText = document.getElementById('news-monitor-status-text');
    const hitsEl = document.getElementById('news-monitor-hits');
    const enabled = Boolean(cfg.enabled);
    if (toggleBtn) {
        toggleBtn.textContent = enabled ? 'ON' : 'OFF';
        toggleBtn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
        _setClass(toggleBtn, 'active', enabled);
    }
    if (intervalSel && cfg.interval_sec && document.activeElement !== intervalSel) intervalSel.value = String(cfg.interval_sec);
    if (statusText) {
        const last = nm.last_poll || {};
        const scorer = nm.api_key_configured && cfg.use_llm !== false ? 'Gemini free tier' : 'local rules (no API key)';
        let txt;
        if (last.status === 'SKIPPED' && last.skipped_reason) txt = `Idle (${last.skipped_reason.replace(/_/g, ' ')})`;
        else if (last.finished_at_utc) txt = `Last check ${new Date(last.finished_at_utc).toLocaleTimeString()} · ${Number(last.new || 0)} new · ${Number(last.alerts_emitted || 0)} alerts`;
        else txt = enabled ? 'Waiting for first check…' : 'Off — headlines are not being checked';
        const errN = last.feed_errors ? Object.keys(last.feed_errors).length : 0;
        statusText.textContent = `${txt} · scoring: ${scorer}${errN ? ` · ${errN} feed(s) unreachable` : ''}`;
    }
    if (hitsEl) {
        const hits = Array.isArray(nm.recent_hits) ? nm.recent_hits.slice(0, 6) : [];
        if (!hits.length) {
            hitsEl.innerHTML = '<span class="empty-msg">No market-moving headlines yet.</span>';
        } else {
            hitsEl.innerHTML = hits.map((h) => {
                const catKey = Object.prototype.hasOwnProperty.call(NEWS_CATEGORY_LABELS, h.category) ? h.category : 'sector';
                const url = _safeHttpUrl(h.url);
                const text = _escAlertHtml(h.one_line_summary || h.title || '');
                const body = url ? `<a href="${_escAlertHtml(url)}" target="_blank" rel="noopener noreferrer">${text}</a>` : text;
                const tks = Array.isArray(h.affected_tickers) && h.affected_tickers.length ? ` <span class="news-hit-tickers">${_escAlertHtml(h.affected_tickers.slice(0, 3).join(', '))}</span>` : '';
                const grp = h.grouped ? ' <span class="news-hit-grouped" title="Same story as an earlier alert — grouped, no new alert">↳ related</span>' : '';
                return `<div class="news-hit-row${h.grouped ? ' is-grouped' : ''}"><span class="news-cat-pill ${catKey}">${NEWS_CATEGORY_LABELS[catKey]}</span><span class="news-hit-torque" title="Torque score (1-10)">${Number(h.torque_score) || '–'}</span><span class="news-hit-text">${body}${tks}${grp}</span></div>`;
            }).join('');
        }
    }
}

async function saveNewsMonitorConfig(overrides = {}) {
    const intervalSel = document.getElementById('news-monitor-interval-select');
    const statusEl = document.getElementById('alerts-panel-status');
    const payload = { interval_sec: intervalSel ? Number(intervalSel.value) : 900, ...overrides };
    try {
        const res = await fetch(`${API_BASE}/news_alerts/config`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.news_monitor) renderNewsMonitorStatus(data.news_monitor);
    } catch (e) {
        showFeedback(null, '', e.message || 'Failed to update news alerts', true, statusEl);
    }
}

async function runNewsMonitorNow() {
    const btn = document.getElementById('news-monitor-run-btn');
    const statusEl = document.getElementById('alerts-panel-status');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`${API_BASE}/news_alerts/run`, { method: 'POST' });
        const data = await res.json();
        if (data.news_monitor) renderNewsMonitorStatus(data.news_monitor);
        const out = data.outcome || {};
        if (out.status === 'OK' || out.status === 'DEGRADED') {
            showFeedback(null, '', `Checked ${Number(out.fetched || 0)} headline(s): ${Number(out.new || 0)} new, ${Number(out.alerts_emitted || 0)} alerts.`, false, statusEl);
        } else {
            showFeedback(null, '', out.skipped_reason || 'News check did not run.', true, statusEl);
        }
        pollData();
    } catch (e) {
        showFeedback(null, '', e.message || 'News check failed.', true, statusEl);
    } finally {
        if (btn) btn.disabled = false;
    }
}

const _newsToggleBtn = document.getElementById('news-monitor-toggle-btn');
if (_newsToggleBtn) _newsToggleBtn.addEventListener('click', () => saveNewsMonitorConfig({ enabled: !(_newsMonitorStateCache && _newsMonitorStateCache.config && _newsMonitorStateCache.config.enabled) }));
const _newsIntervalSel = document.getElementById('news-monitor-interval-select');
if (_newsIntervalSel) _newsIntervalSel.addEventListener('change', () => saveNewsMonitorConfig());
const _newsRunBtn = document.getElementById('news-monitor-run-btn');
if (_newsRunBtn) _newsRunBtn.addEventListener('click', runNewsMonitorNow);

// Refresh the news panel while the Alerts view is on screen (fired alerts arrive via pollData()).
setInterval(async () => {
    const view = document.getElementById('view-alerts');
    if (document.visibilityState !== 'visible' || !view || view.hidden) return;
    try {
        const res = await fetch(`${API_BASE}/news_alerts`);
        if (!res.ok) return;
        const data = await res.json();
        if (data.news_monitor) renderNewsMonitorStatus(data.news_monitor);
    } catch (e) { /* offline: keep last state */ }
}, 60000);

function renderAlertRules(rules) {
    const container = document.getElementById('alerts-rules-container');
    const countPill = document.getElementById('alerts-active-count');
    const list = Array.isArray(rules) ? rules : [];
    _alertRulesCache = list;
    const activeCount = list.filter((r) => r.enabled !== false).length;
    if (countPill) {
        countPill.textContent = String(activeCount);
        countPill.title = `${activeCount} armed · ${list.length} total`;
    }
    if (!container) return;
    if (!list.length) {
        container.innerHTML = '<span class="empty-msg">No active triggers armed.</span>';
        return;
    }
    container.innerHTML = list.map((r) => {
        const id = _escAlertHtml(r.rule_id || '');
        const ticker = _escAlertHtml(r.ticker || '');
        const label = _escAlertHtml(_stripRuleIds(r.label || ''));
        const src = (r.source === 'council' || r.source === 'sentinel') ? r.source : 'manual';
        const metric = _escAlertHtml(r.metric || 'price');
        const op = _escAlertHtml(r.op || '>=');
        const tgt = r.target_ref ? _escAlertHtml(String(r.target_ref).toUpperCase()) : (r.target != null ? Number(r.target).toFixed(2) : '—');
        const enabled = r.enabled !== false;
        const toggleLabel = enabled ? 'Pause' : 'Arm';
        return `
            <div class="alert-rule-row${enabled ? '' : ' disabled'}" data-rule-id="${id}">
                <div class="alert-rule-meta">
                    <div class="alert-rule-title" title="${label}">
                        <span>${ticker}</span>
                        <span class="alert-source-pill ${src}">${src}</span>
                        <span>${label}</span>
                    </div>
                    <div class="alert-rule-sub">${metric} ${op} ${tgt}${r.trigger_count ? ` · fired ${r.trigger_count}x` : ''}</div>
                </div>
                <div class="alert-rule-actions">
                    <button type="button" class="alert-mini-btn" data-rule-action="toggle" data-rule-id="${id}">${toggleLabel}</button>
                    <button type="button" class="alert-mini-btn" data-rule-action="delete" data-rule-id="${id}" aria-label="Delete trigger" title="Delete trigger">&times;</button>
                </div>
            </div>
        `;
    }).join('');
}

function renderSentinelStatus(sentinel) {
    if (!sentinel || typeof sentinel !== 'object') return;
    _sentinelStateCache = sentinel;
    const toggleBtn = document.getElementById('sentinel-toggle-btn');
    const providerSel = document.getElementById('sentinel-provider-select');
    const intervalSel = document.getElementById('sentinel-interval-select');
    const peakToggle = document.getElementById('sentinel-peak-toggle');
    const statusText = document.getElementById('sentinel-status-text');

    const enabled = Boolean(sentinel.enabled);
    if (toggleBtn) {
        toggleBtn.textContent = enabled ? 'ON' : 'OFF';
        toggleBtn.setAttribute('aria-pressed', enabled ? 'true' : 'false');
        _setClass(toggleBtn, 'active', enabled);
    }
    if (providerSel && sentinel.provider) providerSel.value = sentinel.provider;
    if (intervalSel && sentinel.interval_sec) intervalSel.value = String(sentinel.interval_sec);
    if (peakToggle) peakToggle.checked = Boolean(sentinel.peak_predictor_enabled);
    if (statusText) {
        const last = sentinel.last_run || {};
        if (sentinel.provider === 'deterministic') {
            if (last.error) {
                statusText.textContent = `Degraded: ${last.error}`;
            } else if (last.skipped_reason) {
                statusText.textContent = `Local Deterministic · Idle (${last.skipped_reason})`;
            } else if (last.status === 'OK') {
                const armedN = Number(last.armed_count || 0);
                statusText.textContent = `Local Deterministic · ${armedN} armed (0 LLM)`;
            } else {
                statusText.textContent = 'Engine: local-rules-v1 (0 LLM)';
            }
        } else {
            const chainTop = Array.isArray(sentinel.model_chain) && sentinel.model_chain.length ? sentinel.model_chain[0] : 'gemini-3.5-flash-lite';
            const activeModel = last.model_used || chainTop;
            const keyNote = (sentinel.provider === 'gemini_free' && !sentinel.api_key_configured)
                ? 'GEMINI_API_KEY not set'
                : (last.error ? `Degraded: ${last.error}` : (last.skipped_reason ? `Idle (${last.skipped_reason})` : `Model: ${activeModel}`));
            const fbSuffix = last.fallback_count ? ` · ${last.fallback_count} fallback(s)` : '';
            statusText.textContent = `${keyNote}${fbSuffix}`;
        }
    }
}

async function fetchAlertsAndSentinel() {
    try {
        const res = await fetch(`${API_BASE}/alerts`);
        if (!res.ok) return;
        const data = await res.json();
        if (Array.isArray(data.rules)) renderAlertRules(data.rules);
        if (data.sentinel) renderSentinelStatus(data.sentinel);
        if (data.news_monitor) renderNewsMonitorStatus(data.news_monitor);
    } catch (e) { console.error('Failed to load alerts & sentinel status:', e); }
}

async function addManualAlertRule() {
    const tickerEl = document.getElementById('alert-ticker-input');
    const metricEl = document.getElementById('alert-metric-select');
    const opEl = document.getElementById('alert-op-select');
    const targetEl = document.getElementById('alert-target-input');
    const statusEl = document.getElementById('alerts-panel-status');
    const ticker = tickerEl ? tickerEl.value.trim().toUpperCase() : '';
    const target = targetEl ? Number(targetEl.value) : NaN;
    if (!ticker || !Number.isFinite(target)) {
        showFeedback(null, '', 'Enter ticker and numeric target.', true, statusEl);
        return;
    }
    try {
        const res = await fetch(`${API_BASE}/alerts`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                ticker,
                metric: metricEl ? metricEl.value : 'price',
                op: opEl ? opEl.value : 'crosses_above',
                target,
            }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (tickerEl) tickerEl.value = '';
        if (targetEl) targetEl.value = '';
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        showFeedback(null, '', `Armed trigger for ${ticker}`, false, statusEl);
        pollData();
    } catch (e) {
        showFeedback(null, '', e.message || 'Failed to arm trigger', true, statusEl);
    }
}

async function deleteAlertRule(ruleId) {
    try {
        const res = await fetch(`${API_BASE}/alerts/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
        if (!res.ok) return;
        const data = await res.json();
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        pollData();
    } catch (e) { console.error('Delete alert rule failed:', e); }
}

async function toggleAlertRule(ruleId) {
    try {
        const res = await fetch(`${API_BASE}/alerts/${encodeURIComponent(ruleId)}/toggle`, { method: 'POST' });
        if (!res.ok) return;
        const data = await res.json();
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        pollData();
    } catch (e) { console.error('Toggle alert rule failed:', e); }
}

async function ackAlertEvent(eventId) {
    try {
        const res = await fetch(`${API_BASE}/alerts/events/${encodeURIComponent(eventId)}/ack`, { method: 'POST' });
        if (!res.ok) return;
        // Remove it from the alert bar and the Alerts view; the next poll re-renders both.
        document.querySelectorAll(`.alert-item[data-event-id="${CSS.escape(eventId)}"]`).forEach(el => el.remove());
        const alertsEl = document.getElementById('alerts-content');
        if (alertsEl) {
            delete alertsEl.dataset.renderedKey;
            delete alertsEl.dataset.renderedHtml;
        }
        pollData();
    } catch (e) { console.error('Ack alert failed:', e); }
}

// --- Top alert bar ----------------------------------------------------------------------
// Stationary (no marquee): the bar shows the highest-severity alerts and a "+N more" link to
// the Alerts view, which lists every active alert. The bar hides itself when nothing is active.
const ALERT_BAR_MAX_ITEMS = 2;

function renderAlertTicker(container, alertsHtml, structureKey, dynamicUpdates) {
    if (!container) return;
    const html = alertsHtml || '';
    const key = (typeof structureKey === 'string' && structureKey.length > 0) ? structureKey : html;
    const listEl = document.getElementById('alerts-view-list');
    // Same structure: only patch live numbers (e.g. VIX %) in place, in both places.
    if (container.dataset.renderedKey === key) {
        if (dynamicUpdates && typeof dynamicUpdates === 'object') {
            Object.entries(dynamicUpdates).forEach(([selector, text]) => {
                [container, listEl].forEach((root) => {
                    if (!root) return;
                    root.querySelectorAll(selector).forEach((el) => {
                        if (el.textContent !== text) el.textContent = text;
                    });
                });
            });
        }
        return;
    }
    container.dataset.renderedKey = key;
    container.dataset.renderedHtml = html;

    if (listEl) listEl.innerHTML = html || '<span class="empty-msg">No active alerts.</span>';

    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    const items = [...tpl.content.querySelectorAll('.alert-item')];
    const sevRank = (el) => (el.classList.contains('critical') ? 3 : (el.classList.contains('warning') ? 2 : 1));
    const ranked = items
        .map((el, idx) => ({ el, idx, rank: sevRank(el) }))
        .sort((a, b) => (b.rank - a.rank) || (a.idx - b.idx));

    container.innerHTML = '';
    if (!items.length) {
        container.innerHTML = '<span class="empty-state">No active alerts</span>';
    } else {
        const strip = document.createElement('div');
        strip.className = 'alert-strip';
        ranked.slice(0, ALERT_BAR_MAX_ITEMS).forEach(({ el }) => strip.appendChild(el));
        const extra = items.length - ALERT_BAR_MAX_ITEMS;
        if (extra > 0) {
            const more = document.createElement('button');
            more.type = 'button';
            more.className = 'alert-more-link';
            more.setAttribute('data-goto-view', 'alerts');
            more.textContent = `+${extra} more → Alerts`;
            strip.appendChild(more);
        }
        container.appendChild(strip);
    }
    const bar = document.getElementById('top-alert-bar');
    if (bar) _setClass(bar, 'has-alerts', items.length > 0);
    _setNavBadge('alerts', items.length, `${items.length} active alert${items.length === 1 ? '' : 's'}`);
}


async function saveSentinelConfig(overrides = {}) {
    const providerSel = document.getElementById('sentinel-provider-select');
    const intervalSel = document.getElementById('sentinel-interval-select');
    const peakToggle = document.getElementById('sentinel-peak-toggle');
    const statusEl = document.getElementById('alerts-panel-status');
    const payload = {
        provider: providerSel ? providerSel.value : 'deterministic',
        interval_sec: intervalSel ? Number(intervalSel.value) : 600,
        peak_predictor_enabled: peakToggle ? Boolean(peakToggle.checked) : false,
        ...overrides,
    };
    try {
        const res = await fetch(`${API_BASE}/alert_sentinel/config`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.sentinel) renderSentinelStatus(data.sentinel);
    } catch (e) {
        showFeedback(null, '', e.message || 'Failed to update Sentinel', true, statusEl);
    }
}

async function toggleSentinelEnabled() {
    const currentlyEnabled = Boolean(_sentinelStateCache && _sentinelStateCache.enabled);
    await saveSentinelConfig({ enabled: !currentlyEnabled });
}

async function runSentinelNow() {
    const btn = document.getElementById('sentinel-run-now-btn');
    const statusEl = document.getElementById('alerts-panel-status');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`${API_BASE}/alert_sentinel/run`, { method: 'POST' });
        const data = await res.json();
        if (data.sentinel) renderSentinelStatus(data.sentinel);
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        const out = data.outcome || {};
        if (out.status === 'OK') {
            showFeedback(null, '', `Sentinel (${out.model_used}) armed ${out.armed_count} trigger(s).`, false, statusEl);
        } else {
            showFeedback(null, '', out.error || out.skipped_reason || 'Sentinel run did not update.', true, statusEl);
        }
        pollData();
    } catch (e) {
        showFeedback(null, '', e.message || 'Sentinel run failed.', true, statusEl);
    } finally {
        if (btn) btn.disabled = false;
    }
}

const _addAlertBtn = document.getElementById('add-alert-rule-btn');
if (_addAlertBtn) _addAlertBtn.addEventListener('click', addManualAlertRule);
const _sentinelToggleBtn = document.getElementById('sentinel-toggle-btn');
if (_sentinelToggleBtn) _sentinelToggleBtn.addEventListener('click', toggleSentinelEnabled);
const _sentinelProviderSel = document.getElementById('sentinel-provider-select');
if (_sentinelProviderSel) _sentinelProviderSel.addEventListener('change', () => saveSentinelConfig());
const _sentinelIntervalSel = document.getElementById('sentinel-interval-select');
if (_sentinelIntervalSel) _sentinelIntervalSel.addEventListener('change', () => saveSentinelConfig());
const _sentinelPeakToggle = document.getElementById('sentinel-peak-toggle');
if (_sentinelPeakToggle) _sentinelPeakToggle.addEventListener('change', () => saveSentinelConfig());
const _sentinelRunNowBtn = document.getElementById('sentinel-run-now-btn');
if (_sentinelRunNowBtn) _sentinelRunNowBtn.addEventListener('click', runSentinelNow);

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
    const form = _escAlertHtml(info.latest_dilution_form || dil.form || 'DILUTION');
    const fdate = _escAlertHtml(info.latest_dilution_date || dil.filing_date || '');
    const rawUrl = String(dil.url || '');
    const safeUrl = /^https:\/\/[^\s"'<>]+$/i.test(rawUrl)
        ? rawUrl
        : `https://www.sec.gov/edgar/searchedgar/companysearch`;
    const title = fdate
        ? `SEC 72h dilution filing (${form} filed ${fdate}) — opens EDGAR`
        : `SEC 72h dilution filing (${form}) — opens EDGAR`;
    return `<a class="sec-dilution-badge" href="${_escAlertHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" title="${title}">⚠️ SEC ${form}</a>`;
}

function _buildSecNlpBadgeHtml(sym) {
    const key = String(sym || '').trim().toUpperCase();
    const info = _lastQuantAnalytics && _lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.tickers
        ? _lastQuantAnalytics.colab_sec_nlp.tickers[key]
        : null;
    if (!info || typeof info !== 'object') return '';
    const dilution = Number(info.dilution_risk_score || 0);
    const sentiment = Number(info.catalyst_sentiment || 0);
    const overhang = Boolean(info.offering_overhang_flag);
    const goingConcern = Boolean(info.going_concern_flag);
    const staleTxt = info.stale ? ' [STALE]' : '';
    const snippets = Array.isArray(info.evidence_snippets) ? info.evidence_snippets : [];
    const snipPreview = snippets.length ? ` | ${String(snippets[0])}` : '';
    // model_used lives on the artifact, not on each ticker entry.
    const model = String((_lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.model_used) || info.model_used || 'FinBERT');
    const aiRead = _aiFilingRead(info);

    const dismissal = info.owner_dismissal && typeof info.owner_dismissal === 'object' ? info.owner_dismissal : null;
    let cls = 'sec-nlp-badge';
    let label = `Filing risk ${dilution.toFixed(0)}`;
    if (dismissal) {
        cls += ' is-dismissed';
        label += ' · dismissed';
    } else if (goingConcern || overhang || dilution >= 60) {
        cls += ' risk-high';
    } else if (sentiment >= 0.35) {
        cls += ' catalyst-pos';
        label = `Filings positive +${sentiment.toFixed(2)}`;
    }
    if (info.stale) cls += ' is-stale';

    const flags = [overhang ? 'share-offering overhang' : '', goingConcern ? 'going-concern warning' : ''].filter(Boolean).join(', ');
    const tip = `SEC filing analysis: dilution risk ${dilution.toFixed(1)}/100 (higher = more likely to issue new shares)`
        + ` · catalyst tone ${sentiment.toFixed(2)}${flags ? ` · flags: ${flags}` : ''}`
        + ` · model ${model}${staleTxt}${snipPreview}`
        + (aiRead ? ` || ${aiRead.text}` : '')
        + (dismissal ? ` || You dismissed this: ${String(dismissal.reason || '')} (returns if a new SEC filing appears)` : '');
    if (aiRead && aiRead.disagree) cls += ' ai-disagrees';
    return `<span class="${cls}" title="${_escAlertHtml(tip)}">${_escAlertHtml(label)}${aiRead && aiRead.disagree ? ' ⚠' : ''}</span>`;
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
        fetch(`${API_BASE}/analytics/sec/${encodeURIComponent(sym)}`)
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
        const res = await fetch(`${API_BASE}/analytics/bond_stress`);
        if (!res.ok) return;
        updateBondStressPill(await res.json());
    } catch (e) { /* offline: keep last state */ }
}

refreshBondStressPill();
// Treasury and FRED data are daily; the server refreshes every 6h. Re-poll every 10 minutes while visible.
setInterval(() => {
    if (document.visibilityState === 'visible') refreshBondStressPill();
}, 10 * 60 * 1000);

// ─── Sector Rotation & Early-Warning Monitor (advisory only) ───
let _lastSectorRotationStatus = null;
let _rotFilterMode = 'all';
let _rotSortKey = 'flow_score';
let _rotSortDir = 'descending';
const _rotCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

const SECTOR_ROT_STATE_LABELS = {
    CALM: { cls: 'sector-rot-calm', text: '🧭 Calm' },
    WATCH: { cls: 'sector-rot-watch', text: '🧭 Rotating' },
    WARNING: { cls: 'sector-rot-warning', text: '🚨 Outflow Warning' },
    UNAVAILABLE: { cls: 'sector-rot-unavailable', text: '🧭 —' },
};

const SECTOR_ROT_PHASE_META = {
    ROTATING_IN: { cls: 'rot-phase-rotating_in', label: '↗ Rotating In', rank: 4 },
    LEADING: { cls: 'rot-phase-leading', label: '▲ Leading', rank: 3 },
    NEUTRAL: { cls: 'rot-phase-neutral', label: '— Neutral', rank: 2 },
    ROTATING_OUT: { cls: 'rot-phase-rotating_out', label: '↘ Rotating Out', rank: 1 },
    LAGGING: { cls: 'rot-phase-lagging', label: '▼ Lagging', rank: 0 },
};

const SECTOR_ROT_TILT_LABELS = {
    DEFENSIVE_SHIFT: 'Defensive shift',
    RISK_ON: 'Risk-on leadership',
    CYCLICAL_TILT: 'Cyclical tilt',
    BALANCED: 'Balanced',
};

function _fmtSignedPct(value, digits = 2) {
    if (value === null || value === undefined || value === '') return '—';
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`;
}

function _signedPctClass(value) {
    if (value === null || value === undefined || value === '') return 'rot-val-neu';
    const n = Number(value);
    if (!Number.isFinite(n) || n === 0) return 'rot-val-neu';
    return n > 0 ? 'rot-val-pos' : 'rot-val-neg';
}

function _rotIntOrNull(value) {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? Math.round(n) : null;
}

// Displayed flow, best basis first: self-normalised (flow_scaled) -> 3-session average -> raw 1-session flow_score.
function _rotDisplayFlow(item) {
    const scaled = _rotIntOrNull(item && item.flow_scaled);
    const smoothed = _rotIntOrNull(item && item.flow_score_3d);
    const raw = _rotIntOrNull(item && item.flow_score);
    let value = raw;
    let basis = 'raw';
    if (scaled !== null) { value = scaled; basis = 'scaled'; } else if (smoothed !== null) { value = smoothed; basis = '3d'; }
    return {
        value: value === null ? null : Math.max(-100, Math.min(100, value)),
        raw,
        basis,
        smoothed: basis !== 'raw',
    };
}

// Trend shown next to Flow: self-normalised momentum when available, else the 5-session change in flow.
function _rotTrendInfo(item) {
    const mom = _rotIntOrNull(item && item.momentum_scaled);
    if (mom !== null) {
        return { value: mom, kind: 'momentum', history: item.flow_scaled_history, meta: _rotTrendMeta(mom, 10) };
    }
    const d5 = _rotIntOrNull(item && item.flow_delta_5d);
    return { value: d5, kind: 'delta', history: item ? item.flow_history : null, meta: _rotTrendMeta(d5) };
}

function _rotQuadMeta(key) {
    return Object.prototype.hasOwnProperty.call(SECTOR_RRG_QUADRANT_META, key) ? SECTOR_RRG_QUADRANT_META[key] : null;
}

const SECTOR_RRG_QUADRANT_META = {
    LEADING: { label: 'Leading', cls: 'rrg-leading' },
    WEAKENING: { label: 'Weakening', cls: 'rrg-weakening' },
    LAGGING: { label: 'Lagging', cls: 'rrg-lagging' },
    IMPROVING: { label: 'Improving', cls: 'rrg-improving' },
    NEUTRAL: { label: 'Neutral', cls: 'rrg-neutral' },
};

function _fmtSignedInt(n) {
    if (n === null) return '—';
    if (n === 0) return '0';
    return n > 0 ? `+${n}` : `\u2212${Math.abs(n)}`;
}

// Trend arrow for a score change or momentum; moves smaller than `flat` read as flat.
function _rotTrendMeta(delta, flat = 5) {
    if (delta === null) return { arrow: '', cls: 'rot-val-neu', word: 'no history' };
    if (delta >= flat) return { arrow: '▲', cls: 'rot-val-pos', word: 'rising' };
    if (delta <= -flat) return { arrow: '▼', cls: 'rot-val-neg', word: 'falling' };
    return { arrow: '▶', cls: 'rot-val-neu', word: 'flat' };
}

// Inline SVG sparkline of flow_history (−100..+100) with a zero baseline; null points break the line.
function _rotSparklineSvg(history, cls) {
    const pts = Array.isArray(history) ? history.map(_rotIntOrNull) : [];
    if (pts.filter((p) => p !== null).length < 2) return '';
    const w = 56;
    const h = 18;
    const stepX = w / Math.max(1, pts.length - 1);
    const yOf = (v) => (h / 2 - (Math.max(-100, Math.min(100, v)) / 100) * (h / 2 - 1)).toFixed(1);
    const segments = [];
    let cur = [];
    pts.forEach((v, i) => {
        if (v === null) {
            if (cur.length) segments.push(cur);
            cur = [];
        } else {
            cur.push(`${(i * stepX).toFixed(1)},${yOf(v)}`);
        }
    });
    if (cur.length) segments.push(cur);
    const lines = segments
        .map((seg) => (seg.length > 1 ? `<polyline points="${seg.join(' ')}" />` : ''))
        .join('');
    return `<svg class="rot-spark ${cls}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true" focusable="false">`
        + `<line class="rot-spark-zero" x1="0" y1="${h / 2}" x2="${w}" y2="${h / 2}" />${lines}</svg>`;
}

const SECTOR_ROT_DIRECTION_LABELS = {
    DEFENSIVE_SHIFT: 'toward Defensives',
    RISK_ON: 'toward Growth',
    CYCLICAL_TILT: 'toward Cyclicals',
};

// Where money is heading: the macro tilt when one is set, otherwise the top GICS inflow sector.
function _rotDirectionText(data) {
    const tiltKey = String(data.macro_tilt || 'BALANCED');
    if (SECTOR_ROT_DIRECTION_LABELS[tiltKey]) {
        return { text: SECTOR_ROT_DIRECTION_LABELS[tiltKey], cls: tiltKey === 'DEFENSIVE_SHIFT' ? 'is-warning' : 'is-calm' };
    }
    const leader = (Array.isArray(data.sectors) ? data.sectors : [])
        .filter((s) => s && !s.is_thematic && _rotDisplayFlow(s).value !== null)
        .sort((a, b) => _rotDisplayFlow(b).value - _rotDisplayFlow(a).value)[0];
    if (leader && _rotDisplayFlow(leader).value > 0) {
        return { text: `led by ${leader.short_label || leader.sector}`, cls: '' };
    }
    return { text: 'no clear direction', cls: '' };
}

function openSectorRotationView(focusSector) {
    if (typeof setWorkspaceView === 'function') setWorkspaceView('opportunities');
    const card = document.getElementById('sector-rotation-card');
    if (card && typeof card.scrollIntoView === 'function') card.scrollIntoView({ block: 'start' });
    if (focusSector) {
        const safeFocus = String(focusSector).toLowerCase();
        const rows = document.querySelectorAll('#sector-rotation-tbody tr[data-rot-sector]');
        rows.forEach((tr) => {
            if (String(tr.getAttribute('data-rot-sector') || '').toLowerCase() === safeFocus) {
                tr.focus && tr.focus();
            }
        });
    }
}
window.openSectorRotationView = openSectorRotationView;

function updateSectorRotationPill(status) {
    const pill = document.getElementById('sector-rotation-pill');
    const container = document.getElementById('sector-rotation-container');
    if (!pill) return;
    const data = status && typeof status === 'object' ? status : {};
    const validState = Boolean(data.available) && Object.prototype.hasOwnProperty.call(SECTOR_ROT_STATE_LABELS, data.state);
    const state = validState ? data.state : 'UNAVAILABLE';
    const look = SECTOR_ROT_STATE_LABELS[state];
    pill.className = `macro-cal-pill ${look.cls}`;
    pill.setAttribute('data-state', state);
    if (container) container.hidden = (state === 'CALM' || state === 'UNAVAILABLE');

    if (state === 'UNAVAILABLE') {
        pill.textContent = look.text;
        pill.title = `Sector rotation unavailable${data.reason ? `: ${data.reason}` : ''}. Click to view Opportunities.`;
        return;
    }

    const idx = Number.isFinite(Number(data.rotation_index)) ? Number(data.rotation_index) : 0;
    const heldWarnCount = Array.isArray(data.held_outflow_warnings) ? data.held_outflow_warnings.length : 0;
    if (state === 'WARNING') {
        pill.textContent = heldWarnCount > 0 ? `🚨 Rotation ${idx} (${heldWarnCount} held)` : `🚨 Def. shift ${idx}`;
    } else if (state === 'WATCH') {
        const tiltShort = data.macro_tilt === 'DEFENSIVE_SHIFT' ? 'Def.' : (data.macro_tilt === 'RISK_ON' ? 'Risk-On' : (data.macro_tilt === 'CYCLICAL_TILT' ? 'Cyc.' : 'Rot.'));
        pill.textContent = `🧭 ${tiltShort} ${idx}`;
    } else {
        pill.textContent = `🧭 Calm ${idx}`;
    }

    const inflows = (data.early_inflows || []).slice(0, 2).map((x) => `${x.short_label || x.etf} (${_fmtSignedPct(x.rs_5d_pct, 1)})`).join(', ') || 'none';
    const outflows = (data.early_outflows || []).slice(0, 2).map((x) => `${x.short_label || x.etf} (${_fmtSignedPct(x.rs_5d_pct, 1)})`).join(', ') || 'none';
    const idxDelta = _rotIntOrNull(data.rotation_index_delta_5d);
    pill.title = [
        `Sector Rotation (${data.as_of_date || 'latest'}) — strength ${idx}/100 (${data.intensity_label || '—'})`
            + `${idxDelta === null ? '' : ` · ${_rotTrendMeta(idxDelta).arrow} ${_fmtSignedInt(idxDelta)} over 5D`}`,
        `Direction: ${_rotDirectionText(data).text}`,
        `Posture: ${SECTOR_ROT_TILT_LABELS[data.macro_tilt] || data.macro_tilt || '—'} (def vs off 5D: ${_fmtSignedPct(data.defensive_tilt_5d_pct, 2)})`,
        `Early inflows: ${inflows}`,
        `Early outflows: ${outflows}`,
        heldWarnCount > 0 ? `Held sector warnings: ${heldWarnCount}` : 'No held sector outflow warnings',
        'Advisory only. Click to open Sector Rotation in Opportunities.',
    ].join('\n');
}
window.updateSectorRotationPill = updateSectorRotationPill;

function _rowMatchesRotFilter(item, mode) {
    if (mode === 'gics') return !item.is_thematic;
    if (mode === 'themes') return Boolean(item.is_thematic);
    if (mode === 'signals') return item.phase === 'ROTATING_IN' || item.phase === 'ROTATING_OUT';
    return true;
}

function _applySectorRotationDomSort(table, sortKey, direction, announce) {
    if (!table || !table.tHead || !table.tBodies || !table.tBodies[0]) return;
    const headerRow = table.tHead.rows[0];
    const headers = [...headerRow.cells];
    let targetTh = null;
    headers.forEach((th) => {
        const btn = th.querySelector('button[data-rot-sort]');
        if (btn && btn.getAttribute('data-rot-sort') === sortKey) {
            targetTh = th;
            th.setAttribute('aria-sort', direction);
        } else {
            th.removeAttribute('aria-sort');
        }
    });
    if (!targetTh) return;
    const tbody = table.tBodies[0];
    const rows = [...tbody.rows].filter((r) => r.hasAttribute('data-rot-sector'));
    if (!rows.length) return;
    const colIdx = targetTh.cellIndex;
    const colType = targetTh.getAttribute('data-type') || 'text';
    const factor = direction === 'ascending' ? 1 : -1;

    rows.sort((a, b) => {
        const cellA = a.cells[colIdx];
        const cellB = b.cells[colIdx];
        const rawA = cellA && cellA.dataset ? (cellA.dataset.value ?? cellA.textContent.trim()) : '';
        const rawB = cellB && cellB.dataset ? (cellB.dataset.value ?? cellB.textContent.trim()) : '';
        if (colType === 'number') {
            const numA = rawA === '' ? -999999 : Number(rawA);
            const numB = rawB === '' ? -999999 : Number(rawB);
            return factor * (numA - numB);
        }
        return factor * _rotCollator.compare(String(rawA), String(rawB));
    });

    rows.forEach((row) => {
        if (typeof tbody.moveBefore === 'function') {
            tbody.moveBefore(row, null);
        } else {
            tbody.appendChild(row);
        }
    });

    if (announce) {
        const statusEl = document.getElementById('sector-rotation-sort-status');
        const labelBtn = targetTh.querySelector('button[data-rot-sort]');
        if (statusEl && labelBtn) {
            statusEl.textContent = `Sorted by ${labelBtn.textContent.trim()}, ${direction}, ${rows.length} rows`;
        }
    }
}

function sortSectorRotationTable(button) {
    if (!button) return;
    const th = button.closest('th');
    const table = document.getElementById('sector-rotation-table');
    if (!th || !table) return;
    const key = button.getAttribute('data-rot-sort') || 'strength_score';
    const curDir = th.getAttribute('aria-sort');
    const nextDir = curDir === 'ascending' ? 'descending' : (curDir === 'descending' ? 'ascending' : (th.getAttribute('data-type') === 'number' ? 'descending' : 'ascending'));
    _rotSortKey = key;
    _rotSortDir = nextDir;
    _applySectorRotationDomSort(table, key, nextDir, true);
}
window.sortSectorRotationTable = sortSectorRotationTable;

function filterFinderFromRotation(sectorName) {
    const cleanSector = String(sectorName || '').trim();
    if (!cleanSector) return;
    if (typeof setWorkspaceView === 'function') setWorkspaceView('opportunities');
    const hasIdeas = Array.isArray(_lastQuantScoutCandidates) && _lastQuantScoutCandidates.length > 0;
    const targetTabKey = hasIdeas ? 'scout-quant' : 'scout-sector';
    const tabBtn = document.querySelector(`#scout-content [data-panel-tab="${targetTabKey}"]`);
    if (tabBtn && tabBtn.getAttribute('aria-selected') !== 'true') tabBtn.click();

    if (hasIdeas) {
        const sectorSel = document.getElementById('scout-modal-sector-filter');
        if (sectorSel) {
            // Ensure the option exists BEFORE assigning .value so renderScoutRankingsModal keeps it.
            const exists = [...sectorSel.options].some((o) => o.value === cleanSector);
            if (!exists) {
                const opt = document.createElement('option');
                opt.value = cleanSector;
                opt.textContent = cleanSector;
                sectorSel.appendChild(opt);
            }
            sectorSel.value = cleanSector;
        }
        if (typeof renderScoutRankingsModal === 'function') renderScoutRankingsModal();
    }
    const scoutEl = document.getElementById('scout-content');
    if (scoutEl && typeof scoutEl.scrollIntoView === 'function') scoutEl.scrollIntoView({ block: 'start' });
}
window.filterFinderFromRotation = filterFinderFromRotation;

// Number(null) and Number('') are 0, which would plot a bogus point at the chart edge; treat them as missing.
function _rotNumOrNaN(v) {
    if (v === null || v === undefined || (typeof v === 'string' && v.trim() === '')) return NaN;
    return Number(v);
}

const ROT_MAP_ARROW_SESSIONS = 3; // arrowhead points along the net move over the last N sessions
const ROT_MAP_ARROW_LEN = 11; // arrowhead length (px)
const ROT_MAP_ARROW_HALF = 6; // arrowhead half-width (px)
const ROT_MAP_TRAILS_KEY = 'gem_rot_map_trails';
let _rotMapLastItems = [];
let _rotMapRenderedWidth = 0;

// Rotation map: x = RS-Ratio (flow vs own history), y = RS-Momentum, both centred on 100.
// Drawn at the container's real pixel width (no viewBox scaling) so 12px text stays 12px when the Council docks.
// Each sector shows a short arrow (last 3 sessions); its full 10-session trail appears on hover/focus or via the toggle.
function renderSectorRotationMap(items) {
    const host = document.getElementById('sector-rotation-map');
    if (!host) return;
    _rotMapLastItems = Array.isArray(items) ? items : [];
    const pts = (Array.isArray(items) ? items : [])
        .map((item) => {
            const tail = (Array.isArray(item.rrg_tail) ? item.rrg_tail : [])
                .map((p) => (Array.isArray(p) && p.length >= 2 ? [_rotNumOrNaN(p[0]), _rotNumOrNaN(p[1])] : null))
                .filter((p) => p && Number.isFinite(p[0]) && Number.isFinite(p[1]));
            return { item, tail };
        })
        .filter((p) => p.tail.length > 0);
    if (!pts.length) {
        host.innerHTML = '<p class="empty-msg">The rotation map needs about 92 trading days of history for each sector; none are ready yet.</p>';
        return;
    }

    const avail = host.clientWidth ? host.clientWidth - 24 : 0; // .rot-map-wrap has 12px side padding
    const W = Math.round(Math.max(360, Math.min(1100, avail || 800)));
    const H = Math.round(Math.max(300, Math.min(480, W * 0.55)));
    _rotMapRenderedWidth = W;
    const pad = { l: 46, r: 16, t: 16, b: 32 };
    let devX = 0;
    let devY = 0;
    pts.forEach((p) => p.tail.forEach(([x, y]) => {
        devX = Math.max(devX, Math.abs(x - 100));
        devY = Math.max(devY, Math.abs(y - 100));
    }));
    const spanX = Math.max(1.5, Math.ceil(devX * 1.12 * 2) / 2);
    const spanY = Math.max(1.5, Math.ceil(devY * 1.12 * 2) / 2);
    const sx = (x) => pad.l + ((x - (100 - spanX)) / (2 * spanX)) * (W - pad.l - pad.r);
    const sy = (y) => pad.t + (1 - (y - (100 - spanY)) / (2 * spanY)) * (H - pad.t - pad.b);
    const cx = sx(100);
    const cy = sy(100);
    const f = (n) => n.toFixed(1);

    const quads = [
        { cls: 'rrg-improving', x: pad.l, y: pad.t, w: cx - pad.l, h: cy - pad.t, label: 'Improving', lx: pad.l + 6, ly: pad.t + 14, anchor: 'start' },
        { cls: 'rrg-leading', x: cx, y: pad.t, w: W - pad.r - cx, h: cy - pad.t, label: 'Leading', lx: W - pad.r - 6, ly: pad.t + 14, anchor: 'end' },
        { cls: 'rrg-weakening', x: cx, y: cy, w: W - pad.r - cx, h: H - pad.b - cy, label: 'Weakening', lx: W - pad.r - 6, ly: H - pad.b - 6, anchor: 'end' },
        { cls: 'rrg-lagging', x: pad.l, y: cy, w: cx - pad.l, h: H - pad.b - cy, label: 'Lagging', lx: pad.l + 6, ly: H - pad.b - 6, anchor: 'start' },
    ];
    const quadSvg = quads.map((q) => `<rect class="rrg-quad ${q.cls}" x="${f(q.x)}" y="${f(q.y)}" width="${f(q.w)}" height="${f(q.h)}" />`
        + `<text class="rrg-quad-label ${q.cls}" x="${f(q.lx)}" y="${f(q.ly)}" text-anchor="${q.anchor}">${q.label}</text>`).join('');
    const axes = `<line class="rrg-axis" x1="${f(cx)}" y1="${pad.t}" x2="${f(cx)}" y2="${H - pad.b}" />`
        + `<line class="rrg-axis" x1="${pad.l}" y1="${f(cy)}" x2="${W - pad.r}" y2="${f(cy)}" />`
        + `<text class="rrg-tick" x="${pad.l}" y="${H - 10}" text-anchor="start">${(100 - spanX).toFixed(1)}</text>`
        + `<text class="rrg-tick" x="${f(cx)}" y="${H - 10}" text-anchor="middle">Flow (RS-Ratio) 100</text>`
        + `<text class="rrg-tick" x="${W - pad.r}" y="${H - 10}" text-anchor="end">${(100 + spanX).toFixed(1)}</text>`
        + `<text class="rrg-tick" x="${pad.l - 4}" y="${pad.t + 8}" text-anchor="end">${(100 + spanY).toFixed(1)}</text>`
        + `<text class="rrg-tick" x="${pad.l - 4}" y="${f(cy + 4)}" text-anchor="end">100</text>`
        + `<text class="rrg-tick" x="${pad.l - 4}" y="${H - pad.b}" text-anchor="end">${(100 - spanY).toFixed(1)}</text>`
        + `<text class="rrg-tick" transform="translate(12 ${f(cy)}) rotate(-90)" text-anchor="middle">Momentum</text>`;

    // Per-sector geometry: dot radius and a direction arrowhead (net move over ROT_MAP_ARROW_SESSIONS).
    pts.forEach((p) => {
        const head = p.tail[p.tail.length - 1];
        p.hx = sx(head[0]);
        p.hy = sy(head[1]);
        p.r = Array.isArray(p.item.held_tickers) && p.item.held_tickers.length > 0 ? 6 : 5;
        p.arrow = null;
        const from = p.tail[Math.max(0, p.tail.length - 1 - ROT_MAP_ARROW_SESSIONS)];
        const dx = p.hx - sx(from[0]);
        const dy = p.hy - sy(from[1]);
        const len = Math.hypot(dx, dy);
        if (p.tail.length > 1 && len >= 1) {
            const ux = dx / len;
            const uy = dy / len;
            const tip = [p.hx + ux * (p.r + ROT_MAP_ARROW_LEN + 2), p.hy + uy * (p.r + ROT_MAP_ARROW_LEN + 2)];
            const base = [p.hx + ux * (p.r + 2), p.hy + uy * (p.r + 2)];
            p.arrow = { ux, uy, tip, base, mid: [(tip[0] + base[0]) / 2, (tip[1] + base[1]) / 2] };
        }
    });

    // Label placement: try spots around each dot (right, left, above, below, diagonals), then nudged spots
    // with a leader line; reject any spot that overlaps a placed label, any dot or arrowhead, a quadrant
    // title, or the plot edge. Most crowded sectors are placed first.
    const LH = 13;
    const boxOf = (x, y, w, anchor) => ({ x0: anchor === 'end' ? x - w : x, x1: anchor === 'end' ? x : x + w, y0: y - 10, y1: y + 3 });
    const overlap = (a, b) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;
    const obstacles = [];
    pts.forEach((p) => {
        obstacles.push({ x0: p.hx - p.r - 1, x1: p.hx + p.r + 1, y0: p.hy - p.r - 1, y1: p.hy + p.r + 1 });
        if (p.arrow) {
            const [mx, my] = p.arrow.mid;
            const ah = ROT_MAP_ARROW_LEN / 2 + 1;
            obstacles.push({ x0: mx - ah, x1: mx + ah, y0: my - ah, y1: my + ah });
        }
    });
    quads.forEach((q) => obstacles.push(boxOf(q.lx, q.ly, q.label.length * 8 + 4, q.anchor)));
    const placed = [];
    const labelPos = new Map();
    const crowd = (p) => pts.filter((o) => o !== p && Math.hypot(o.hx - p.hx, o.hy - p.hy) < 60).length;
    [...pts]
        .sort((a, b) => crowd(b) - crowd(a) || a.hy - b.hy)
        .forEach((p) => {
            const text = String(p.item.short_label || p.item.etf || p.item.sector || '');
            const w = text.length * 7 + 4;
            const { hx, hy, r } = p;
            const side = r + 4;
            const cands = [
                { x: hx + side, y: hy + 4, anchor: 'start' },
                { x: hx - side, y: hy + 4, anchor: 'end' },
                { x: hx + 2, y: hy - r - 4, anchor: 'start' },
                { x: hx + 2, y: hy + r + 13, anchor: 'start' },
                { x: hx - 2, y: hy - r - 4, anchor: 'end' },
                { x: hx - 2, y: hy + r + 13, anchor: 'end' },
            ];
            for (let i = 2; i <= 6; i += 1) {
                ['start', 'end'].forEach((anchor) => {
                    const x = anchor === 'start' ? hx + side + 4 : hx - side - 4;
                    cands.push({ x, y: hy + 4 + LH * i, anchor, leader: true });
                    cands.push({ x, y: hy + 4 - LH * i, anchor, leader: true });
                });
            }
            const fits = (c) => {
                const b = boxOf(c.x, c.y, w, c.anchor);
                if (b.x0 < pad.l + 2 || b.x1 > W - pad.r - 2 || b.y0 < pad.t || b.y1 > H - pad.b) return false;
                return !placed.some((o) => overlap(b, o)) && !obstacles.some((o) => overlap(b, o));
            };
            const pick = cands.find(fits) || cands.find((c) => {
                const b = boxOf(c.x, c.y, w, c.anchor);
                return b.x0 >= pad.l + 2 && b.x1 <= W - pad.r - 2 && !placed.some((o) => overlap(b, o));
            }) || cands[0];
            placed.push(boxOf(pick.x, pick.y, w, pick.anchor));
            labelPos.set(p, pick);
        });

    const series = pts.map((p) => {
        const { item, tail } = p;
        const qKey = Object.prototype.hasOwnProperty.call(SECTOR_RRG_QUADRANT_META, item.rrg_quadrant) ? item.rrg_quadrant : 'NEUTRAL';
        const qm = SECTOR_RRG_QUADRANT_META[qKey];
        const secRaw = String(item.sector || '');
        const sec = _escAlertHtml(secRaw);
        const label = _escAlertHtml(String(item.short_label || item.etf || secRaw));
        const held = Array.isArray(item.held_tickers) && item.held_tickers.length > 0;
        const { hx, hy, r, arrow } = p;
        const line = tail.length > 1 ? `<polyline class="rrg-tail" points="${tail.map(([x, y]) => `${f(sx(x))},${f(sy(y))}`).join(' ')}" />` : '';
        const dots = tail.slice(0, -1).map(([x, y], i) => `<circle class="rrg-tail-dot" cx="${f(sx(x))}" cy="${f(sy(y))}" r="1.6" style="opacity: ${(0.25 + (0.6 * i) / Math.max(1, tail.length - 1)).toFixed(2)};" />`).join('');
        const trail = (line || dots) ? `<g class="rrg-trail">${line}${dots}</g>` : '';
        const df = _rotDisplayFlow(item);
        const mom = _rotIntOrNull(item.momentum_scaled);
        const aria = _escAlertHtml(`${secRaw}: ${qm.label}, flow ${_fmtSignedInt(df.value)}, momentum ${_fmtSignedInt(mom)}${held ? ', held' : ''}. Click to find in table.`);
        const lp = labelPos.get(p);
        return `<g class="rrg-series ${qm.cls}${held ? ' is-held' : ''}" data-rot-rrg-sector="${sec}" tabindex="0" role="button" aria-label="${aria}">`
            + `<title>${aria}</title>${trail}`
            + (arrow ? `<polygon class="rrg-arrow" points="${f(arrow.tip[0])},${f(arrow.tip[1])} ${f(arrow.base[0] - arrow.uy * ROT_MAP_ARROW_HALF)},${f(arrow.base[1] + arrow.ux * ROT_MAP_ARROW_HALF)} ${f(arrow.base[0] + arrow.uy * ROT_MAP_ARROW_HALF)},${f(arrow.base[1] - arrow.ux * ROT_MAP_ARROW_HALF)}" />` : '')
            + `<circle class="rrg-head" cx="${f(hx)}" cy="${f(hy)}" r="${r}" />`
            + (lp.leader ? `<line class="rrg-leader" x1="${f(hx)}" y1="${f(hy)}" x2="${f(lp.anchor === 'start' ? lp.x - 2 : lp.x + 2)}" y2="${f(lp.y - 4)}" />` : '')
            + `<text class="rrg-label" x="${f(lp.x)}" y="${f(lp.y)}" text-anchor="${lp.anchor}">${label}</text></g>`;
    }).join('');

    const summary = _escAlertHtml(`Rotation map of ${pts.length} sectors: `
        + Object.keys(SECTOR_RRG_QUADRANT_META)
            .map((k) => {
                const names = pts.filter((p) => p.item.rrg_quadrant === k).map((p) => p.item.short_label || p.item.etf);
                return names.length ? `${SECTOR_RRG_QUADRANT_META[k].label}: ${names.join(', ')}` : '';
            })
            .filter(Boolean)
            .join('; '));
    host.innerHTML = `<svg class="rrg-chart" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="group" aria-label="${summary}">${quadSvg}${axes}${series}</svg>`;
}
window.renderSectorRotationMap = renderSectorRotationMap;

function _applyRotMapTrails(show) {
    const host = document.getElementById('sector-rotation-map');
    if (!host) return;
    if (show) host.classList.add('show-trails');
    else host.classList.remove('show-trails');
}

(function _initRotationMapView() {
    const host = document.getElementById('sector-rotation-map');
    const toggle = document.getElementById('sector-rotation-map-trails');
    if (toggle) {
        let saved = false;
        try { saved = localStorage.getItem(ROT_MAP_TRAILS_KEY) === '1'; } catch (_) { saved = false; }
        toggle.checked = saved;
        _applyRotMapTrails(saved);
        toggle.addEventListener('change', () => {
            _applyRotMapTrails(toggle.checked);
            try { localStorage.setItem(ROT_MAP_TRAILS_KEY, toggle.checked ? '1' : '0'); } catch (_) { /* storage unavailable */ }
        });
    }
    // Re-render at the new pixel width when the container resizes (e.g. AI Council docks/undocks).
    if (host && typeof ResizeObserver === 'function') {
        let frame = 0;
        const ro = new ResizeObserver(() => {
            if (frame) return;
            frame = requestAnimationFrame(() => {
                frame = 0;
                const avail = host.clientWidth ? host.clientWidth - 24 : 0;
                if (avail && Math.abs(Math.max(360, Math.min(1100, avail)) - _rotMapRenderedWidth) > 8 && _rotMapLastItems.length) {
                    renderSectorRotationMap(_rotMapLastItems);
                }
            });
        });
        ro.observe(host);
    }
})();

function renderSectorRotationPanel(status) {
    const tbody = document.getElementById('sector-rotation-tbody');
    const asOfEl = document.getElementById('sector-rotation-asof');
    const strValEl = document.getElementById('rot-kpi-strength-val');
    const intPillEl = document.getElementById('rot-kpi-intensity-pill');
    const meterEl = document.getElementById('rot-kpi-strength-meter');
    const strSubEl = document.getElementById('rot-kpi-strength-sub');
    const dirEl = document.getElementById('rot-kpi-direction');
    const trendEl = document.getElementById('rot-kpi-trend');
    const expValEl = document.getElementById('rot-kpi-exposure-val');
    const expSubEl = document.getElementById('rot-kpi-exposure-sub');
    if (!tbody) return;

    const data = status && typeof status === 'object' ? status : {};
    if (status && typeof status === 'object') _lastSectorRotationStatus = data;
    if (!data.available || !Array.isArray(data.sectors) || !data.sectors.length) {
        if (asOfEl) asOfEl.textContent = '11 GICS + 4 thematic ETFs vs SPY · unavailable';
        if (strValEl) { strValEl.textContent = '—'; strValEl.className = 'rot-kpi-main'; }
        if (intPillEl) intPillEl.hidden = true;
        if (meterEl) { meterEl.style.width = '0%'; meterEl.className = 'rot-strength-fill'; }
        if (strSubEl) strSubEl.textContent = data.reason ? `Data unavailable: ${data.reason}` : 'Waiting for daily ETF bars vs SPY…';
        if (dirEl) { dirEl.textContent = '—'; dirEl.className = 'rot-kpi-direction'; }
        if (trendEl) { trendEl.hidden = true; trendEl.textContent = ''; }
        if (expValEl) { expValEl.textContent = '—'; expValEl.className = 'rot-kpi-main'; }
        if (expSubEl) expSubEl.textContent = 'Checks holdings and watchlist for sector flow';
        tbody.innerHTML = `<tr><td colspan="8" class="empty-msg">${_escAlertHtml(data.reason ? `Unavailable: ${data.reason}` : 'No sector rotation data available yet.')}</td></tr>`;
        renderSectorRotationMap([]);
        renderSectorRotationTuningDrawer(data);
        if (Array.isArray(_positionsInput) && _positionsInput.length && !_draggedRow && typeof renderPositionsTable === 'function') {
            renderPositionsTable(_positionsInput);
        }
        return;
    }

    const spy = data.benchmark || {};
    if (asOfEl) {
        asOfEl.textContent = `As of ${data.as_of_date || '—'} · SPY 5D ${_fmtSignedPct(spy.ret_5d_pct, 2)} · ${data.gics_available || 0}/${data.gics_total || 11} GICS + themes · advisory only`;
    }
    const rotIdx = Math.max(0, Math.min(100, Number(data.rotation_index || 0)));
    const intLabel = String(data.intensity_label || 'LOW').toUpperCase();
    const intCls = intLabel.toLowerCase();
    if (strValEl) {
        strValEl.textContent = `${rotIdx} / 100`;
        strValEl.className = `rot-kpi-main ${intLabel === 'EXTREME' ? 'is-warning' : (intLabel === 'STRONG' ? 'is-watch' : 'is-calm')}`;
    }
    if (intPillEl) {
        intPillEl.hidden = false;
        intPillEl.textContent = intLabel;
        intPillEl.className = `rot-intensity-pill ${intCls}`;
    }
    if (meterEl) {
        meterEl.style.width = `${rotIdx}%`;
        meterEl.className = `rot-strength-fill ${intCls}`;
    }
    const tiltKey = String(data.macro_tilt || 'BALANCED');
    if (dirEl) {
        const dir = _rotDirectionText(data);
        dirEl.textContent = `→ ${dir.text}`;
        dirEl.className = `rot-kpi-direction ${dir.cls}`.trim();
    }
    if (trendEl) {
        const idxDelta = _rotIntOrNull(data.rotation_index_delta_5d);
        if (idxDelta === null) {
            trendEl.hidden = true;
            trendEl.textContent = '';
        } else {
            const tm = _rotTrendMeta(idxDelta);
            trendEl.hidden = false;
            trendEl.textContent = `${tm.arrow} ${_fmtSignedInt(idxDelta)} 5D`;
            trendEl.className = `rot-trend-chip is-${tm.word.replace(/\s+/g, '-')}`;
            trendEl.title = `Rotation ${tm.word}: ${_rotIntOrNull(data.rotation_index_prev_5d)} five sessions ago → ${rotIdx} now`;
        }
    }
    if (strSubEl) {
        strSubEl.textContent = `Posture: ${SECTOR_ROT_TILT_LABELS[tiltKey] || tiltKey}`
            + ` · Defensives vs offensive 5D ${_fmtSignedPct(data.defensive_tilt_5d_pct, 2)}`
            + ` · Top-3 vs bottom-3 spread ${_fmtSignedPct(data.spread_5d_pct, 2)}`;
    }

    const heldWarn = Array.isArray(data.held_outflow_warnings) ? data.held_outflow_warnings : [];
    const heldTail = Array.isArray(data.held_inflow_tailwinds) ? data.held_inflow_tailwinds : [];
    const watchLead = Array.isArray(data.watchlist_inflow_leaders) ? data.watchlist_inflow_leaders : [];
    const unavailHeld = Array.isArray(data.unavailable_held_sectors) ? data.unavailable_held_sectors : [];
    if (expValEl) {
        if (heldWarn.length > 0) {
            expValEl.textContent = `${heldWarn.length} held warning${heldWarn.length === 1 ? '' : 's'}`;
            expValEl.className = 'rot-kpi-main is-warning';
        } else if (unavailHeld.length > 0) {
            expValEl.textContent = `${unavailHeld.length} sector${unavailHeld.length === 1 ? '' : 's'} stale`;
            expValEl.className = 'rot-kpi-main is-watch';
        } else if (heldTail.length > 0) {
            expValEl.textContent = `${heldTail.length} tailwind${heldTail.length === 1 ? '' : 's'}`;
            expValEl.className = 'rot-kpi-main is-calm';
        } else {
            expValEl.textContent = 'Neutral exposure';
            expValEl.className = 'rot-kpi-main';
        }
    }
    if (expSubEl) {
        const parts = [];
        if (heldWarn.length > 0) parts.push(`Outflow: ${heldWarn.map((w) => w.sector).slice(0, 2).join(', ')}`);
        if (unavailHeld.length > 0) parts.push(`Unavailable held: ${unavailHeld.slice(0, 2).join(', ')}`);
        if (watchLead.length > 0) parts.push(`Watchlist inflow: ${watchLead.map((w) => w.tickers.join('/')).slice(0, 2).join(', ')}`);
        if (!parts.length) parts.push('No held sectors currently rotating out.');
        expSubEl.textContent = parts.join(' · ');
    }

    const filtered = data.sectors.filter((item) => _rowMatchesRotFilter(item, _rotFilterMode));
    if (!filtered.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="empty-msg">No sectors match this filter right now.</td></tr>';
        renderSectorRotationMap([]);
        renderSectorRotationTuningDrawer(data);
        return;
    }

    tbody.innerHTML = filtered.map((item) => {
        const secRaw = String(item.sector || '');
        const sec = _escAlertHtml(secRaw);
        const etf = _escAlertHtml(String(item.etf || ''));
        const phaseKey = Object.prototype.hasOwnProperty.call(SECTOR_ROT_PHASE_META, item.phase) ? item.phase : 'NEUTRAL';
        const pm = SECTOR_ROT_PHASE_META[phaseKey];
        const strength = Math.max(0, Math.min(100, Number(item.strength_score || 0)));
        const df = _rotDisplayFlow(item);
        const flowScore = df.value === null ? 0 : df.value;
        const fillCls = flowScore > 0 ? 'inflow' : (flowScore < 0 ? 'outflow' : 'neutral');
        const flowHalfPct = (Math.abs(flowScore) / 2).toFixed(1);
        const flowFillStyle = flowScore >= 0 ? `left: 50%; width: ${flowHalfPct}%;` : `right: 50%; width: ${flowHalfPct}%;`;
        const conviction = _escAlertHtml(String(item.conviction || (strength >= 65 ? 'STRONG' : (strength >= 35 ? 'MODERATE' : 'MILD'))));
        const qm = _rotQuadMeta(item.rrg_quadrant);
        const flowBasis = df.basis === 'scaled'
            ? `vs its own last 40 sessions · RS-Ratio ${item.rs_ratio} · ${qm ? qm.label : '—'}`
            : (df.basis === '3d' ? `3-day avg; today ${_fmtSignedInt(df.raw)}` : 'today only, not enough history to average');
        const flowTip = _escAlertHtml(`Flow ${_fmtSignedInt(flowScore)} (${flowBasis}) · ${flowScore > 0 ? 'rotating in' : (flowScore < 0 ? 'rotating out' : 'no net flow')} · today's conviction ${conviction} (${strength}/100)`);
        const ti = _rotTrendInfo(item);
        const delta5 = ti.value;
        const tm = ti.meta;
        const sparkCls = tm.word === 'rising' ? 'rising' : (tm.word === 'falling' ? 'falling' : 'neutral');
        const trendTip = _escAlertHtml(delta5 === null
            ? 'Not enough history yet'
            : (ti.kind === 'momentum'
                ? `Momentum ${_fmtSignedInt(delta5)} (RS-Momentum ${item.rs_momentum}): flow is ${tm.word === 'flat' ? 'steady' : (tm.word === 'rising' ? 'improving' : 'deteriorating')} relative to its recent pace`
                : `Flow ${tm.word}: ${_fmtSignedInt(delta5)} over 5 sessions · ${_fmtSignedInt(_rotIntOrNull(item.flow_delta_1d))} since yesterday`));
        const rvol5 = item.rvol_5d !== null && item.rvol_5d !== undefined ? Number(item.rvol_5d) : null;
        const rvolText = rvol5 !== null && Number.isFinite(rvol5) ? `${rvol5.toFixed(2)}x` : '—';
        const rvolCls = rvol5 !== null && rvol5 >= 1.25 ? 'rot-rvol-hi' : '';
        const themeHtml = item.is_thematic ? '<span class="rot-theme-tag">Theme</span>' : '';
        const heldTags = (item.held_tickers || []).map((t) => `<span class="rot-exp-badge held">Held: ${_escAlertHtml(t)}</span>`).join('');
        const watchTags = (item.watchlist_tickers || []).map((t) => `<span class="rot-exp-badge watch">Watch: ${_escAlertHtml(t)}</span>`).join('');
        const expRow = (heldTags || watchTags) ? `<div class="rot-exposure-tags">${heldTags}${watchTags}</div>` : '';
        const actionLabel = (Array.isArray(_lastQuantScoutCandidates) && _lastQuantScoutCandidates.length > 0) ? 'Filter Finder' : 'Scan Sector';
        const rowTip = _escAlertHtml(`1D vs SPY: ${_fmtSignedPct(item.rs_1d_pct, 2)} · 5D Accel: ${_fmtSignedPct(item.rs_accel_pct, 2)}`);

        return `<tr tabindex="-1" data-rot-sector="${sec}" data-rot-etf="${etf}" title="${rowTip}">
            <td data-value="${sec}">
                <div class="rot-sector-cell">
                    <div class="rot-sector-top"><strong>${sec}</strong><span class="rot-etf-code">${etf}</span>${themeHtml}</div>
                    ${expRow}
                </div>
            </td>
            <td data-value="${_escAlertHtml(pm.label)}"><span class="rot-phase-pill ${pm.cls}">${pm.label}</span></td>
            <td class="num" data-value="${flowScore}" title="${flowTip}"><span class="rot-str-cell"><span class="rot-flow-bar" aria-hidden="true"><span class="rot-flow-fill ${fillCls}" style="${flowFillStyle}"></span></span><strong class="rot-flow-val ${_signedPctClass(flowScore)}">${_fmtSignedInt(flowScore)}</strong></span></td>
            <td class="num" data-value="${delta5 === null ? '' : delta5}" title="${trendTip}"><span class="rot-trend-cell">${_rotSparklineSvg(ti.history, sparkCls)}<span class="rot-trend-val ${tm.cls}">${tm.arrow ? `${tm.arrow} ` : ''}${_fmtSignedInt(delta5)}</span></span></td>
            <td class="num ${_signedPctClass(item.rs_5d_pct)}" data-value="${Number.isFinite(Number(item.rs_5d_pct)) ? Number(item.rs_5d_pct) : ''}">${_fmtSignedPct(item.rs_5d_pct, 2)}</td>
            <td class="num ${_signedPctClass(item.rs_20d_pct)}" data-value="${Number.isFinite(Number(item.rs_20d_pct)) ? Number(item.rs_20d_pct) : ''}">${_fmtSignedPct(item.rs_20d_pct, 2)}</td>
            <td class="num ${rvolCls}" data-value="${rvol5 !== null && Number.isFinite(rvol5) ? rvol5 : ''}">${rvolText}</td>
            <td><button type="button" class="rot-action-btn" data-rot-action-sector="${sec}">${actionLabel}</button></td>
        </tr>`;
    }).join('');

    const table = document.getElementById('sector-rotation-table');
    _applySectorRotationDomSort(table, _rotSortKey, _rotSortDir, false);
    renderSectorRotationMap(filtered);
    renderSectorRotationTuningDrawer(data);
    if (Array.isArray(_positionsInput) && _positionsInput.length && !_draggedRow && typeof renderPositionsTable === 'function') {
        renderPositionsTable(_positionsInput);
    }
}
window.renderSectorRotationPanel = renderSectorRotationPanel;

const _ROT_BUCKET_LABELS = {
    held_outflow: 'Held Outflow',
    early_inflow: 'Early Inflow',
    defensive_shift: 'Defensive Shift',
};

const _ROT_PARAM_LABELS = {
    held_outflow_min_strength: 'Held outflow min strength',
    early_inflow_min_strength: 'Early inflow min strength',
    early_inflow_min_rvol: 'Early inflow min 5D rVol',
    defensive_shift_min_index: 'Defensive shift min index',
};

function renderSectorRotationTuningDrawer(data) {
    const sumPerfEl = document.getElementById('rot-tuning-summary-perf');
    const modeBadgeEl = document.getElementById('rot-tuning-mode-badge');
    const pendBadgeEl = document.getElementById('rot-tuning-pending-badge');
    const gridEl = document.getElementById('sector-rotation-perf-grid');
    const thListEl = document.getElementById('sector-rotation-thresholds-list');
    const resetBtn = document.getElementById('sector-rotation-reset-thresholds-btn');
    const openCouncilBtn = document.getElementById('sector-rotation-open-council-btn');
    if (!sumPerfEl && !gridEl && !thListEl) return;

    const d = data && typeof data === 'object' ? data : {};
    const perf = d.alert_performance && typeof d.alert_performance === 'object' ? d.alert_performance : {};
    const thMeta = d.thresholds && typeof d.thresholds === 'object' ? d.thresholds : {};
    const activeTh = thMeta.active && typeof thMeta.active === 'object' ? thMeta.active : {};
    const customKeys = new Set(Array.isArray(thMeta.custom_keys) ? thMeta.custom_keys : []);
    const customCount = Number(thMeta.custom_count || customKeys.size || 0);
    const pending = Array.isArray(d.pending_tuning_proposals) ? d.pending_tuning_proposals : [];

    const evalCnt = Number(perf.evaluated_count || 0);
    const pendCnt = Number(perf.pending_count || 0);
    const loggedCnt = Number(perf.total_logged || 0);
    if (sumPerfEl) {
        if (evalCnt > 0 && perf.hit_rate_pct !== null && perf.hit_rate_pct !== undefined) {
            sumPerfEl.textContent = `5D alert hit rate: ${Number(perf.hit_rate_pct).toFixed(1)}% (${evalCnt} scored · ${pendCnt} pending)`;
        } else if (loggedCnt > 0) {
            sumPerfEl.textContent = `5D alert hit rate: awaiting 5-session window (${pendCnt || loggedCnt} logged)`;
        } else {
            sumPerfEl.textContent = '5D alert hit rate: — (no rotation alerts logged yet)';
        }
    }
    if (modeBadgeEl) {
        if (customCount > 0) {
            modeBadgeEl.textContent = `Tuned (${customCount})`;
            modeBadgeEl.className = 'rot-intensity-pill moderate';
        } else {
            modeBadgeEl.textContent = 'Defaults';
            modeBadgeEl.className = 'rot-intensity-pill low';
        }
    }
    if (pendBadgeEl) {
        if (pending.length > 0) {
            pendBadgeEl.hidden = false;
            pendBadgeEl.textContent = `${pending.length} tuning suggestion${pending.length === 1 ? '' : 's'}`;
        } else {
            pendBadgeEl.hidden = true;
        }
    }
    if (openCouncilBtn) openCouncilBtn.hidden = pending.length === 0;
    if (resetBtn) resetBtn.disabled = customCount === 0;

    if (gridEl) {
        const bySig = perf.by_signal && typeof perf.by_signal === 'object' ? perf.by_signal : {};
        gridEl.innerHTML = ['held_outflow', 'early_inflow', 'defensive_shift'].map((sig) => {
            const b = bySig[sig] || {};
            const bEval = Number(b.evaluated || 0);
            const bPend = Number(b.pending || 0);
            const hitStr = bEval > 0 && b.hit_rate_pct !== null && b.hit_rate_pct !== undefined ? `${Number(b.hit_rate_pct).toFixed(1)}% hit` : '—';
            const faStr = bEval > 0 && b.false_alarm_rate_pct !== null && b.false_alarm_rate_pct !== undefined ? `${Number(b.false_alarm_rate_pct).toFixed(1)}% FA` : 'no scored alerts';
            const spyStr = b.avg_vs_spy_5d_pct !== null && b.avg_vs_spy_5d_pct !== undefined ? ` · ${_fmtSignedPct(b.avg_vs_spy_5d_pct, 2)} vs SPY` : '';
            const snapParts = [];
            if (b.hit_avg_strength !== null && b.hit_avg_strength !== undefined) snapParts.push(`hit avg str ${Number(b.hit_avg_strength).toFixed(0)}`);
            if (b.false_alarm_avg_strength !== null && b.false_alarm_avg_strength !== undefined) snapParts.push(`FA avg str ${Number(b.false_alarm_avg_strength).toFixed(0)}`);
            const snapLine = snapParts.length ? snapParts.join(' · ') : `${bEval} scored · ${bPend} pending`;
            return `<div class="rot-perf-card" data-rot-bucket="${_escAlertHtml(sig)}">
                <div class="rot-perf-title">${_escAlertHtml(_ROT_BUCKET_LABELS[sig] || sig)}</div>
                <div class="rot-perf-stat">${_escAlertHtml(hitStr)} (${_escAlertHtml(faStr)})${_escAlertHtml(spyStr)}</div>
                <div class="rot-perf-sub">${_escAlertHtml(snapLine)}</div>
            </div>`;
        }).join('');
    }

    if (thListEl) {
        const labels = thMeta.labels && typeof thMeta.labels === 'object' ? thMeta.labels : {};
        const keys = Object.keys(activeTh).sort();
        if (!keys.length) {
            thListEl.innerHTML = '<span class="rot-perf-sub">Active thresholds load once the backend responds.</span>';
        } else {
            thListEl.innerHTML = keys.map((k) => {
                const isCustom = customKeys.has(k);
                const lbl = labels[k] || _ROT_PARAM_LABELS[k] || k;
                return `<span class="rot-threshold-chip${isCustom ? ' is-custom' : ''}" data-rot-param="${_escAlertHtml(k)}" title="${_escAlertHtml(k)} — ${isCustom ? 'Tuned (owner-approved override)' : 'Factory default'}">${_escAlertHtml(lbl)}: ${_escAlertHtml(String(activeTh[k]))}</span>`;
            }).join('');
        }
    }
}
window.renderSectorRotationTuningDrawer = renderSectorRotationTuningDrawer;

async function resetSectorRotationThresholds() {
    const btn = document.getElementById('sector-rotation-reset-thresholds-btn');
    const msgEl = document.getElementById('sector-rotation-status-msg');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`${API_BASE}/analytics/sector_rotation/thresholds/reset`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        _lastSectorRotationStatus = data;
        updateSectorRotationPill(data);
        renderSectorRotationPanel(data);
        renderActionBrief(_lastRenderState, _lastQuantAnalytics);
        if (msgEl) showFeedback(null, '', 'Sector rotation thresholds restored to defaults.', false, msgEl);
    } catch (e) {
        if (msgEl) showFeedback(null, '', e.message || 'Could not reset thresholds.', true, msgEl);
        if (btn) btn.disabled = false;
    }
}

async function fetchSectorRotation() {
    try {
        const res = await fetch(`${API_BASE}/analytics/sector_rotation`);
        if (!res.ok) return;
        const data = await res.json();
        _lastSectorRotationStatus = data;
        updateSectorRotationPill(data);
        renderSectorRotationPanel(data);
        renderActionBrief(_lastRenderState, _lastQuantAnalytics);
    } catch (e) { /* offline: keep last state */ }
}
window.fetchSectorRotation = fetchSectorRotation;

async function refreshSectorRotationNow() {
    const btn = document.getElementById('sector-rotation-refresh-btn');
    const msgEl = document.getElementById('sector-rotation-status-msg');
    if (btn) btn.disabled = true;
    try {
        const res = await fetch(`${API_BASE}/analytics/sector_rotation/refresh`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        _lastSectorRotationStatus = data;
        updateSectorRotationPill(data);
        renderSectorRotationPanel(data);
        renderActionBrief(_lastRenderState, _lastQuantAnalytics);
        if (msgEl) {
            const label = data.available ? `Updated (${data.as_of_date || 'latest'}) — ${data.gics_available}/${data.gics_total} GICS sectors.` : (data.reason || 'Sector data unavailable.');
            showFeedback(null, '', label, !data.available, msgEl);
        }
    } catch (e) {
        if (msgEl) showFeedback(null, '', e.message || 'Sector rotation refresh failed.', true, msgEl);
    } finally {
        if (btn) btn.disabled = false;
    }
}

(function _initSectorRotationControls() {
    const pill = document.getElementById('sector-rotation-pill');
    if (pill) pill.addEventListener('click', () => openSectorRotationView());
    const refBtn = document.getElementById('sector-rotation-refresh-btn');
    if (refBtn) refBtn.addEventListener('click', () => refreshSectorRotationNow());
    const resetThBtn = document.getElementById('sector-rotation-reset-thresholds-btn');
    if (resetThBtn) resetThBtn.addEventListener('click', () => resetSectorRotationThresholds());
    const openCouncilBtn = document.getElementById('sector-rotation-open-council-btn');
    if (openCouncilBtn) {
        openCouncilBtn.addEventListener('click', () => {
            if (window.chatUI && typeof window.chatUI.show === 'function') window.chatUI.show();
            else {
                const chatBtn = document.getElementById('launch-chat-btn');
                if (chatBtn) chatBtn.click();
            }
        });
    }
    document.querySelectorAll('[data-rot-filter]').forEach((btn) => {
        btn.addEventListener('click', () => {
            _rotFilterMode = btn.getAttribute('data-rot-filter') || 'all';
            document.querySelectorAll('[data-rot-filter]').forEach((other) => {
                const isActive = other === btn;
                if (isActive) other.classList.add('active');
                else other.classList.remove('active');
                other.setAttribute('aria-pressed', isActive ? 'true' : 'false');
            });
            renderSectorRotationPanel(_lastSectorRotationStatus);
        });
    });
    const rotTable = document.getElementById('sector-rotation-table');
    if (rotTable) {
        rotTable.addEventListener('click', (ev) => {
            const sortBtn = ev.target && ev.target.closest ? ev.target.closest('button[data-rot-sort]') : null;
            if (sortBtn) {
                sortSectorRotationTable(sortBtn);
                return;
            }
            const actBtn = ev.target && ev.target.closest ? ev.target.closest('button[data-rot-action-sector]') : null;
            if (actBtn) {
                filterFinderFromRotation(actBtn.getAttribute('data-rot-action-sector'));
            }
        });
    }
    const rotMap = document.getElementById('sector-rotation-map');
    if (rotMap) {
        const focusRowFromMap = (ev) => {
            const g = ev.target && ev.target.closest ? ev.target.closest('[data-rot-rrg-sector]') : null;
            if (!g) return;
            ev.preventDefault();
            const want = String(g.getAttribute('data-rot-rrg-sector') || '').toLowerCase();
            const row = [...document.querySelectorAll('#sector-rotation-tbody tr[data-rot-sector]')]
                .find((tr) => String(tr.getAttribute('data-rot-sector') || '').toLowerCase() === want);
            if (!row) return;
            if (typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'center' });
            if (typeof row.focus === 'function') row.focus();
            row.classList.add('rot-row-flash');
            setTimeout(() => row.classList.remove('rot-row-flash'), 1600);
        };
        rotMap.addEventListener('click', focusRowFromMap);
        rotMap.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter' || ev.key === ' ') focusRowFromMap(ev);
        });
    }
})();

fetchSectorRotation();
setInterval(() => {
    if (document.visibilityState === 'visible') fetchSectorRotation();
}, 5 * 60 * 1000);

// Share counts and WACs typed into the Edit Holdings panel, keyed by ticker:
// { shares: number|null, wac: number|null, savedWac: number|null }. savedWac is the WAC the
// row was rendered with (last saved value). Empty map when the editor isn't rendered.
function _editorHoldingsByTicker() {
    const out = new Map();
    const body = document.getElementById('portfolio-manager-body');
    if (!body) return out;
    const num = (v) => {
        if (v === null || v === undefined || v === '') return null;
        const n = Number(v);
        return Number.isFinite(n) && n >= 0 ? n : null;
    };
    body.querySelectorAll('tr.portfolio-item-row').forEach((row) => {
        const ticker = ((row.cells[0] && row.cells[0].textContent) || '').trim().toUpperCase();
        if (!ticker) return;
        const sharesInput = row.querySelector('[data-key="shares"]');
        const wacInput = row.querySelector('[data-key="wac"]');
        out.set(ticker, {
            shares: sharesInput ? num(sharesInput.value) : null,
            wac: wacInput ? num(wacInput.value) : null,
            savedWac: wacInput ? num(wacInput.getAttribute('data-saved-wac')) : null,
        });
    });
    return out;
}

// Adjusts each server position for unsaved Edit Holdings changes:
// - Share count: value, cost and P&L scale by new/server shares (per-share figures are the
//   server's Decimal results, so this matches what the server will compute).
// - WAC: cost is recomputed the server's way, shares × WAC(EUR) × EUR/USD, using the same live
//   rate as the Portfolio panel (falling back to the rate implied by the server's wac_usd), and
//   P&L = value − cost. With no usable rate, € cost still updates; USD cost and P&L show "—".
// Positions not in the editor, or with a server share count of 0/unknown, pass through.
// When `serverLoaded` (an analytics snapshot exists), editor holdings the server doesn't list
// yet (just added, not synced) are appended as estimated rows — see _newEditorPosition.
// The next /api/analytics fetch (triggered on save) replaces all of this with server totals.
function _positionsWithEditorEdits(positions, serverLoaded = true) {
    const edits = _editorHoldingsByTicker();
    const tickerOf = (p) => String((p && p.ticker) || '').trim().toUpperCase();
    let adjusted = false;

    // Holdings deleted with × (pendingDeletedHoldings, portfolio.js) disappear right away.
    // An entry is dropped once the server no longer lists the ticker (deletion confirmed) or
    // the ticker is back in the editor (re-added, or the editor reloaded after a failed save).
    let base = positions;
    if (typeof pendingDeletedHoldings !== 'undefined' && pendingDeletedHoldings.size) {
        const serverTickers = new Set(positions.map(tickerOf));
        Array.from(pendingDeletedHoldings).forEach((t) => {
            if (edits.has(t) || (serverLoaded && !serverTickers.has(t))) pendingDeletedHoldings.delete(t);
        });
        if (pendingDeletedHoldings.size) {
            base = positions.filter((p) => !pendingDeletedHoldings.has(tickerOf(p)));
            adjusted = base.length !== positions.length;
        }
    }

    if (!edits.size) return { positions: base, adjusted };
    const liveRate = typeof currentEurUsdRate !== 'undefined' ? Number(currentEurUsdRate) : NaN;
    const out = base.map((p) => {
        const ticker = String((p && p.ticker) || '').trim().toUpperCase();
        const serverShares = Number(p && p.shares);
        const edit = edits.get(ticker);
        if (!edit || !(Number.isFinite(serverShares) && serverShares > 0)) return p;

        const newShares = edit.shares !== null ? edit.shares : serverShares;
        const sharesChanged = newShares !== serverShares;
        const wacChanged = edit.wac !== null && edit.wac > 0 && edit.savedWac !== null && edit.wac !== edit.savedWac;
        let fx = null;
        if (wacChanged) {
            if (Number.isFinite(liveRate) && liveRate > 0) fx = liveRate;
            else if (Number(p.wac) > 0 && Number(p.wac_usd) > 0) fx = Number(p.wac_usd) / Number(p.wac);
        }
        if (!sharesChanged && !wacChanged) return p;
        adjusted = true;

        const k = newShares / serverShares;
        const isNum = (v) => v !== null && v !== undefined && Number.isFinite(Number(v));
        const scale = (v) => (isNum(v) ? Number(v) * k : v);
        const mvUsd = scale(p.market_value_usd);
        const next = {
            ...p,
            shares: newShares,
            market_value_usd: mvUsd,
            market_value_eur: scale(p.market_value_eur),
            unrealized_pnl_usd: scale(p.unrealized_pnl_usd),
            cost_basis_usd: scale(p.cost_basis_usd),
        };
        if (wacChanged) {
            // € cost (WAC) needs no FX, so it always follows the edit. USD cost and P&L need
            // the rate; without one they show "—" rather than a figure based on the old WAC.
            next.wac = edit.wac;
            const cost = fx !== null ? newShares * edit.wac * fx : null;
            next.cost_basis_usd = cost;
            next.unrealized_pnl_usd = cost !== null && isNum(mvUsd) ? Number(mvUsd) - cost : null;
        }
        next.unrealized_pnl_pct = isNum(next.unrealized_pnl_usd) && isNum(next.cost_basis_usd) && Number(next.cost_basis_usd) > 0
            ? (Number(next.unrealized_pnl_usd) / Number(next.cost_basis_usd)) * 100
            : null;
        next._unsaved = true;
        return next;
    });
    if (serverLoaded) {
        const known = new Set(positions.map(tickerOf));
        edits.forEach((edit, ticker) => {
            if (known.has(ticker)) return;
            const row = _newEditorPosition(ticker, edit, liveRate);
            if (row) {
                out.push(row);
                adjusted = true;
            }
        });
    }
    return { positions: out, adjusted };
}

// Estimated row for a holding typed into Edit Holdings that the server hasn't analysed yet.
// Mirrors the server's sums: value = shares × live USD quote, cost = shares × WAC(EUR) × EUR/USD,
// P&L = value − cost. Any missing input (no live quote, no WAC, no FX) leaves that figure null,
// shown as "—" — never valued at WAC. Rows with 0 shares are skipped, as the server skips them.
function _newEditorPosition(ticker, edit, liveRate) {
    const shares = edit.shares;
    if (!(shares !== null && shares > 0)) return null;
    const price = typeof liveUsdPrice === 'function' ? liveUsdPrice(ticker) : null;
    const fx = Number.isFinite(liveRate) && liveRate > 0 ? liveRate : null;
    const wac = edit.wac !== null && edit.wac > 0 ? edit.wac : null;
    const mvUsd = price !== null ? shares * price : null;
    const cost = wac !== null && fx !== null ? shares * wac * fx : null;
    const pnl = mvUsd !== null && cost !== null ? mvUsd - cost : null;
    return {
        ticker,
        shares,
        wac,
        price,
        market_value_usd: mvUsd,
        market_value_eur: mvUsd !== null && fx !== null ? mvUsd / fx : null,
        cost_basis_usd: cost,
        unrealized_pnl_usd: pnl,
        unrealized_pnl_pct: pnl !== null && cost > 0 ? (pnl / cost) * 100 : null,
        _unsaved: true,
        _new: true,
    };
}

// "⚡ TICKER Plan" buttons on the Today strip, one per holding the server has analysed.
// Deleted holdings are already filtered out of `positions`; unsynced new tickers (_new) are
// skipped because their trade plan needs server analytics. Rebuilt only when the list changes,
// so per-keystroke calls don't churn the DOM.
function _renderCommandStripPlanButtons(positions) {
    const actionsEl = document.getElementById('cmd-strip-actions');
    if (!actionsEl) return;
    const html = positions.filter((p) => p && !p._new).map((p) => {
        const sym = _escAlertHtml(p.ticker || '');
        return `<button type="button" class="cmd-plan-btn" data-plan-ticker="${sym}" title="Open Execution &amp; Risk Ticket for ${sym}">⚡ ${sym} Plan</button>`;
    }).join('');
    if (actionsEl._planButtonsHtml === html) return;
    actionsEl._planButtonsHtml = html;
    actionsEl.innerHTML = html;
}

// Updates the strip's EQUITY, P&L and CASH values and the Portfolio positions table. Cheap
// enough to call on every keystroke in the Edit Holdings panel (from updatePortfolioTotals);
// positions default to the last /api/analytics snapshot, adjusted for unsaved share/WAC edits.
// Outside a live session the server leaves `price` / value / P&L null so trade plans stay
// fail-closed, and adds a display-only `valuation` at the last close (or last known quote).
// The Portfolio view shows that, labelled, instead of blanking every holding after the bell.
// Returns a copy; the analytics snapshot used by trade plans is never modified.
function _withDisplayValuation(p) {
    const v = p && p.valuation;
    if (!v || v.basis === 'LIVE' || (p.price !== null && p.price !== undefined)) return p;
    return {
        ...p,
        price: v.price,
        market_value_usd: v.market_value_usd,
        market_value_eur: v.market_value_eur,
        cost_basis_usd: v.cost_basis_usd,
        unrealized_pnl_usd: v.unrealized_pnl_usd,
        unrealized_pnl_pct: v.unrealized_pnl_pct,
        _priceBasis: v.basis,
        _priceAsOf: v.observation_time || null,
    };
}

function refreshCommandStripTotals(positionsArg, serverLoadedArg) {
    const eqEl = document.getElementById('cmd-equity-val');
    const pnlEl = document.getElementById('cmd-pnl-val');
    const cashEl = document.getElementById('cmd-cash-val');
    const snapshotPositions = Array.isArray((_lastQuantAnalytics || {}).positions) ? _lastQuantAnalytics.positions : null;
    const basePositions = (Array.isArray(positionsArg) ? positionsArg : (snapshotPositions || [])).map(_withDisplayValuation);
    // Only synthesize rows for unsynced holdings once the server has listed what it knows;
    // before the first analytics load every editor holding would look "new".
    const serverLoaded = typeof serverLoadedArg === 'boolean'
        ? serverLoadedArg
        : (Array.isArray(positionsArg) || snapshotPositions !== null);
    const { positions, adjusted } = _positionsWithEditorEdits(basePositions, serverLoaded);
    renderPositionsTable(positions);
    _renderCommandStripPlanButtons(positions);
    const unsavedNote = adjusted ? ' · includes unsaved holdings edits (Sync to confirm)' : '';
    const cashEurInput = document.getElementById('cash-input-eur');
    const nonLiveBasis = positions.reduce((acc, p) => acc || (p && p._priceBasis ? p._priceBasis : null), null);
    const basisTag = nonLiveBasis === 'LAST_CLOSE' ? ' (close)' : (nonLiveBasis ? ' (last)' : '');
    const basisDesc = nonLiveBasis === 'LAST_CLOSE'
        ? 'at last regular-session close'
        : (nonLiveBasis ? 'at last known quotes' : 'at live prices');
    const unpricedCount = positions.filter((p) => p && Number(p.shares) > 0 && !(Number.isFinite(Number(p.market_value_usd)) && p.market_value_usd !== null)).length;
    const unpricedNote = unpricedCount > 0 ? ` · ${unpricedCount} unpriced` : '';

    if (pnlEl) {
        let totalCostUsd = 0;
        let hasPnl = false;
        let totalPnlUsd = 0;
        positions.forEach((p) => {
            if (Number.isFinite(Number(p.unrealized_pnl_usd)) && p.unrealized_pnl_usd !== null) {
                totalPnlUsd += Number(p.unrealized_pnl_usd);
                hasPnl = true;
                // WAC is in EUR; the server supplies the USD cost basis converted at the live rate.
                if (Number.isFinite(Number(p.cost_basis_usd)) && p.cost_basis_usd !== null) {
                    totalCostUsd += Number(p.cost_basis_usd);
                }
            }
        });
        if (hasPnl) {
            const pct = totalCostUsd > 0 ? (totalPnlUsd / totalCostUsd) * 100 : null;
            const sign = totalPnlUsd >= 0 ? '+' : '';
            const arrow = totalPnlUsd >= 0 ? '▲' : '▼';
            const pctTxt = pct !== null ? ` (${sign}${pct.toFixed(1)}%)` : '';
            const absUsd = Math.abs(totalPnlUsd).toLocaleString('en-US', { maximumFractionDigits: 0 });
            pnlEl.textContent = `${arrow} ${totalPnlUsd >= 0 ? '+' : '−'}$${absUsd}${pctTxt}${basisTag}`;
            pnlEl.className = totalPnlUsd >= 0 ? 'text-green' : 'text-red';
        } else {
            pnlEl.textContent = '—';
            pnlEl.className = 'text-muted';
        }
        pnlEl.title = `Unrealized P&L ${basisDesc}${unpricedNote}${unsavedNote}`;
    }

    if (eqEl) {
        let totalMvUsd = 0;
        let totalMvEur = 0;
        let hasMvUsd = false;
        let hasMvEur = false;
        positions.forEach((p) => {
            if (Number.isFinite(Number(p.market_value_usd)) && p.market_value_usd !== null) {
                totalMvUsd += Number(p.market_value_usd);
                hasMvUsd = true;
            }
            if (Number.isFinite(Number(p.market_value_eur)) && p.market_value_eur !== null) {
                totalMvEur += Number(p.market_value_eur);
                hasMvEur = true;
            }
        });
        // Equity = positions + cash, matching the Portfolio panel TOTAL row.
        // Cash is only added when hydrated and the live EUR/USD rate is known;
        // otherwise the figure is positions-only and the tooltip says so.
        const cashEurNum = cashEurInput && cashEurInput.value !== '' ? Number(cashEurInput.value) : NaN;
        const fxRate = typeof currentEurUsdRate !== 'undefined' ? Number(currentEurUsdRate) : NaN;
        const cashIncluded = Number.isFinite(cashEurNum) && Number.isFinite(fxRate) && fxRate > 0;
        if (cashIncluded) {
            totalMvEur += cashEurNum;
            totalMvUsd += cashEurNum * fxRate;
        }
        eqEl.title = (cashIncluded
            ? `Holdings ${basisDesc} + cash (same as Portfolio TOTAL)`
            : `Holdings only (${basisDesc}) — cash or live EUR/USD rate not loaded yet`) + unpricedNote + unsavedNote;
        if (hasMvUsd && hasMvEur) {
            const usdFmt = Math.round(totalMvUsd).toLocaleString('en-US');
            const eurFmt = Math.round(totalMvEur).toLocaleString('en-US');
            eqEl.textContent = `$${usdFmt} (€${eurFmt})${basisTag}${unpricedNote}`;
        } else if (hasMvUsd) {
            eqEl.textContent = `$${totalMvUsd.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${basisTag}${unpricedNote}`;
        } else if (positions.length > 0) {
            eqEl.textContent = `${positions.length} Held (unpriced)`;
        } else {
            eqEl.textContent = '—';
        }
    }

    if (cashEl) {
        const cashEurLegacy = document.getElementById('cash-val-eur');
        const cashUsdEl = document.getElementById('cash-val-usd');
        let eurTxt = '';
        if (cashEurInput && cashEurInput.value !== '' && Number.isFinite(Number(cashEurInput.value))) {
            eurTxt = `€${Number(cashEurInput.value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        } else if (cashEurLegacy) {
            eurTxt = cashEurLegacy.textContent.trim();
        }
        const usdTxt = cashUsdEl ? cashUsdEl.textContent.trim() : '';
        if (eurTxt && eurTxt !== '—') {
            cashEl.textContent = usdTxt && usdTxt !== '—' ? `${eurTxt} (${usdTxt})` : eurTxt;
        } else if (usdTxt && usdTxt !== '—') {
            cashEl.textContent = usdTxt;
        } else {
            // Cash not hydrated yet (or portfolio degraded): never show a fabricated €0.00.
            cashEl.textContent = '—';
        }
    }
}

function renderPortfolioCommandStrip(analytics) {
    const strip = document.getElementById('portfolio-command-strip');
    if (!strip) return;
    const vetoEl = document.getElementById('cmd-vetoes-val');

    const data = analytics && typeof analytics === 'object' ? analytics : (_lastQuantAnalytics || {});
    const positions = Array.isArray(data.positions) ? data.positions : [];
    const allVetoes = Array.isArray(data.global_vetoes) ? data.global_vetoes : [];
    const vetoes = allVetoes.filter((v) => {
        const rid = String((v && v.rule_id) || '').toUpperCase();
        const act = String((v && v.action) || '').toUpperCase();
        return rid !== 'IEF_YIELD_ALERT' && act !== 'YIELDS_RISING_RISK';
    });

    refreshCommandStripTotals(positions, Array.isArray(data.positions));

    if (vetoEl) {
        vetoEl.textContent = String(vetoes.length);
        vetoEl.className = vetoes.length > 0 ? 'cmd-veto-badge active' : 'cmd-veto-badge clear';
        vetoEl.title = vetoes.length > 0 ? vetoes.map(v => _stripRuleIds(v.reason || v.action || 'Risk guard active')).join(' | ') : 'No global risk vetoes active';
    }

    // Plan buttons and the positions table are rendered by refreshCommandStripTotals
    // (with unsaved holdings edits applied).
}

// Portfolio view: one row per holding with live value, P&L and weight. Values come from
// /api/analytics (server-side Decimal math). Rows marked _unsaved carry the client-side
// estimate for unsaved Edit Holdings changes (see _positionsWithEditorEdits) and are tagged
// until Sync. Unpriced holdings show "—" and are left out of the weight denominator.
function _priceBasisTag(p) {
    if (!p || !p._priceBasis || p.price === null || p.price === undefined) return '';
    const label = p._priceBasis === 'LAST_CLOSE' ? 'close' : 'last';
    const when = p._priceAsOf ? ` (${_escAlertHtml(String(p._priceAsOf))})` : '';
    const title = p._priceBasis === 'LAST_CLOSE'
        ? `Valued at the last regular-session close${when}; no live quote outside market hours`
        : `Valued at the last known quote${when}; no current live quote`;
    return `<span class="positions-basis-tag" title="${title}">${label}</span>`;
}

// Positions sort: { key, dir } or null for the owner's own (drag) order. Saved per browser.
let _posSort = null;
let _positionsInput = [];  // positions as given, before any sort
try {
    const savedSort = JSON.parse(localStorage.getItem('gem_positions_sort') || 'null');
    if (savedSort && typeof savedSort.key === 'string' && ['asc', 'desc'].includes(savedSort.dir)) _posSort = savedSort;
} catch (_) {}

const _posNum = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
const _posMoney = (v, sym, digits = 2) => (v === null ? '—' : `${sym}${v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`);
const _posSigned = (v, sym) => (v === null ? '—' : `${v >= 0 ? '+' : '−'}${_posMoney(Math.abs(v), sym)}`);
const _posPnlText = (v, sym, pct) => (v === null ? '—'
    : `${v >= 0 ? '▲ +' : '▼ −'}${_posMoney(Math.abs(v), sym)}${pct !== null ? ` (${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%)` : ''}`);
const _posCls = (v) => (v === null ? 'text-muted' : (v >= 0 ? 'text-green' : 'text-red'));
// A cell with a main figure and a smaller second line (the other currency).
const _posTwoLine = (main, sub) => (sub ? `<span class="pos-main">${main}</span><span class="pos-sub">${sub}</span>` : main);

// The display figures for one holding. EUR figures: value from the server (or value / rate),
// average cost in USD and P&L in EUR at the rate the server valued the holding with
// (value $ / value €), falling back to the live EUR/USD rate.
function _positionFigures(p) {
    const shares = _posNum(p.shares);
    const wac = _posNum(p.wac);
    const mv = _posNum(p.market_value_usd);
    const live = typeof currentEurUsdRate !== 'undefined' ? _posNum(currentEurUsdRate) : null;
    let mvEur = _posNum(p.market_value_eur);
    const fx = mv !== null && mvEur !== null && mv > 0 && mvEur > 0 ? mv / mvEur : (live !== null && live > 0 ? live : null);
    if (mvEur === null && mv !== null && fx !== null) mvEur = mv / fx;
    const pnl = _posNum(p.unrealized_pnl_usd);
    const pnlEur = pnl !== null && mvEur !== null && shares !== null && wac !== null && wac > 0 ? mvEur - shares * wac : null;
    const todayPct = _posNum(p.session_change_pct);
    const todayUsd = todayPct !== null && mv !== null && todayPct > -100 ? mv - mv / (1 + todayPct / 100) : null;
    return {
        shares, wac, mv, mvEur, pnl, pnlEur, todayPct, todayUsd,
        price: _posNum(p.price),
        wacUsd: wac !== null && fx !== null ? wac * fx : null,
        pnlPct: _posNum(p.unrealized_pnl_pct),
        cost: _posNum(p.cost_basis_usd),
    };
}

function _positionSectorInfo(rawTicker) {
    const sym = String(rawTicker || '').trim().toUpperCase();
    if (!sym || !_lastSectorRotationStatus || typeof _lastSectorRotationStatus !== 'object') return null;
    const map = _lastSectorRotationStatus.ticker_sectors;
    if (map && typeof map === 'object' && Object.prototype.hasOwnProperty.call(map, sym)) {
        const entry = map[sym];
        if (entry && typeof entry === 'object') return entry;
    }
    const sectors = _lastSectorRotationStatus.sectors;
    if (Array.isArray(sectors)) {
        for (const row of sectors) {
            if (!row || typeof row !== 'object') continue;
            const held = Array.isArray(row.held_tickers) ? row.held_tickers : [];
            const watch = Array.isArray(row.watchlist_tickers) ? row.watchlist_tickers : [];
            if (String(row.etf || '').toUpperCase() === sym || held.includes(sym) || watch.includes(sym)) {
                return {
                    sector: row.sector,
                    short_label: row.short_label || row.sector,
                    etf: row.etf,
                    phase: row.phase,
                    strength_score: row.strength_score,
                    flow_score: row.flow_score,
                    flow_score_3d: row.flow_score_3d,
                    flow_scaled: row.flow_scaled,
                    momentum_scaled: row.momentum_scaled,
                    rrg_quadrant: row.rrg_quadrant,
                    flow_delta_5d: row.flow_delta_5d,
                    rs_5d_pct: row.rs_5d_pct,
                    rvol_5d: row.rvol_5d,
                    available: true,
                };
            }
        }
    }
    return null;
}

function _renderPositionSectorCell(rawTicker) {
    const info = _positionSectorInfo(rawTicker);
    if (!info || !info.sector || info.sector === 'Other') {
        return '<td class="pos-sector-cell text-muted" title="Sector not yet mapped">—</td>';
    }
    const secRaw = String(info.sector || '');
    const secEsc = _escAlertHtml(secRaw);
    const shortEsc = _escAlertHtml(String(info.short_label || secRaw));
    const etfEsc = info.etf ? _escAlertHtml(String(info.etf)) : '';
    const etfHtml = etfEsc ? `<span class="pos-sector-etf">${etfEsc}</span>` : '';
    if (info.available && info.strength_score !== null && info.strength_score !== undefined) {
        const phaseKey = Object.prototype.hasOwnProperty.call(SECTOR_ROT_PHASE_META, info.phase) ? info.phase : 'NEUTRAL';
        const pm = SECTOR_ROT_PHASE_META[phaseKey];
        const strength = Math.max(0, Math.min(100, Number(info.strength_score) || 0));
        const df = _rotDisplayFlow(info);
        const flowScore = df.value === null ? 0 : df.value;
        const fillCls = flowScore > 0 ? 'inflow' : (flowScore < 0 ? 'outflow' : 'neutral');
        const flowHalfPct = (Math.abs(flowScore) / 2).toFixed(1);
        const flowFillStyle = flowScore >= 0 ? `left: 50%; width: ${flowHalfPct}%;` : `right: 50%; width: ${flowHalfPct}%;`;
        const ti = _rotTrendInfo(info);
        const delta5 = ti.value;
        const tm = ti.meta;
        const qm = _rotQuadMeta(info.rrg_quadrant);
        const trendHtml = delta5 === null
            ? ''
            : `<span class="pos-sector-trend ${tm.cls}">${tm.arrow} ${_fmtSignedInt(delta5)}</span>`;
        const flowWord = flowScore > 0 ? 'rotating in' : (flowScore < 0 ? 'rotating out' : 'no net flow');
        const tipEsc = _escAlertHtml(
            `${secRaw}${info.etf ? ` (${info.etf})` : ''} · ${pm.label} · Flow ${_fmtSignedInt(flowScore)} (${df.basis === 'scaled' ? `vs own history${qm ? `, ${qm.label}` : ''}` : (df.basis === '3d' ? `3-day avg, today ${_fmtSignedInt(df.raw)}` : 'today only')}; ${flowWord})`
            + `${delta5 === null ? '' : ` · ${ti.kind === 'momentum' ? 'momentum' : '5D trend'} ${tm.word} ${_fmtSignedInt(delta5)}`}`
            + ` · 5D vs SPY ${_fmtSignedPct(info.rs_5d_pct, 2)} · Click to inspect sector rotation`
        );
        return `<td class="pos-sector-cell" title="${tipEsc}">`
            + `<button type="button" class="pos-sector-link" data-pos-sector-jump="${secEsc}"><span class="pos-sector-name">${shortEsc}</span>${etfHtml}</button>`
            + `<span class="pos-sector-strength"><span class="rot-flow-bar pos-sector-bar" aria-hidden="true"><span class="rot-flow-fill ${fillCls}" style="${flowFillStyle}"></span></span>`
            + `<span class="pos-sector-score ${flowScore > 0 ? 'rot-phase-leading' : (flowScore < 0 ? 'rot-phase-lagging' : 'rot-phase-neutral')}">${_fmtSignedInt(flowScore)}</span>${trendHtml}</span></td>`;
    }
    const tipEsc = _escAlertHtml(`${secRaw}${info.etf ? ` (${info.etf})` : ''} · Sector rotation data unavailable`);
    return `<td class="pos-sector-cell" title="${tipEsc}">`
        + `<button type="button" class="pos-sector-link" data-pos-sector-jump="${secEsc}"><span class="pos-sector-name">${shortEsc}</span>${etfHtml}</button>`
        + `<span class="pos-sub text-muted">—</span></td>`;
}

function _sortPositions(list) {
    if (!_posSort) return _inTickerOrder(list);
    const key = _posSort.key;
    const val = (p) => {
        if (key === 'ticker') return String(p.ticker || '').toUpperCase();
        if (key === 'sector') {
            const info = _positionSectorInfo(p.ticker);
            return info && info.available && _rotDisplayFlow(info).value !== null
                ? _rotDisplayFlow(info).value
                : null;
        }
        const f = _positionFigures(p);
        return { shares: f.shares, price: f.price, wac: f.wac, value: f.mv, weight: f.mv, today: f.todayPct, pnl: f.pnl }[key];
    };
    const sign = _posSort.dir === 'asc' ? 1 : -1;
    return _inTickerOrder(list).sort((a, b) => {
        const x = val(a);
        const y = val(b);
        if (x === null || x === undefined) return (y === null || y === undefined) ? 0 : 1;  // blanks last
        if (y === null || y === undefined) return -1;
        return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sign;
    });
}

function _syncPositionsSortUi() {
    document.querySelectorAll('#positions-table thead th').forEach((th) => {
        const btn = th.querySelector('[data-pos-sort]');
        if (!btn) return;
        const on = _posSort && _posSort.key === btn.dataset.posSort;
        th.setAttribute('aria-sort', on ? (_posSort.dir === 'asc' ? 'ascending' : 'descending') : 'none');
        _setClass(btn, 'is-sorted', Boolean(on));
        btn.dataset.dir = on ? _posSort.dir : '';
        btn.title = on && _posSort.dir === (btn.dataset.posSort === 'ticker' ? 'desc' : 'asc')
            ? 'Click to return to your own order'
            : `Sort by ${btn.textContent.trim()}`;
    });
}

// Each heading cycles: high to low (A to Z for Ticker), the other way, then back to your order.
function cyclePositionsSort(key) {
    const first = key === 'ticker' ? 'asc' : 'desc';
    if (!_posSort || _posSort.key !== key) _posSort = { key, dir: first };
    else if (_posSort.dir === first) _posSort = { key, dir: first === 'asc' ? 'desc' : 'asc' };
    else _posSort = null;
    try { localStorage.setItem('gem_positions_sort', JSON.stringify(_posSort)); } catch (_) {}
    renderPositionsTable(_positionsInput);
}
window.cyclePositionsSort = cyclePositionsSort;
document.addEventListener('click', (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('#positions-table [data-pos-sort]') : null;
    if (btn) { cyclePositionsSort(btn.dataset.posSort); return; }
    const secJump = ev.target && ev.target.closest ? ev.target.closest('#positions-table [data-pos-sector-jump]') : null;
    if (secJump) openSectorRotationView(secJump.getAttribute('data-pos-sector-jump'));
});

function _renderPortfolioKpiStrip(k) {
    const setTile = (id, mainText, subText, cls = '') => {
        const mainEl = document.getElementById(`${id}-main`);
        const subEl = document.getElementById(`${id}-sub`);
        if (mainEl) {
            mainEl.textContent = mainText || '—';
            mainEl.className = cls ? `portfolio-kpi-main ${cls}` : 'portfolio-kpi-main';
        }
        if (subEl) subEl.textContent = subText || '—';
    };
    const cashEur = k.cashEur;
    const rate = k.rate;
    const cashUsd = cashEur !== null && rate !== null && rate > 0 ? cashEur * rate : null;
    const basisNote = k.priceBasis === 'LAST_CLOSE' ? 'last close' : (k.priceBasis && k.priceBasis !== 'LIVE' ? 'last known' : '');
    const unpricedPart = k.unpriced > 0 ? `${k.unpriced} unpriced` : '';
    if (k.priced > 0) {
        const eqUsd = k.mv + (cashUsd !== null ? cashUsd : 0);
        const eqEur = k.mvEur !== null ? k.mvEur + (cashEur !== null && cashUsd !== null ? cashEur : 0) : null;
        const eqSub = [eqEur === null ? 'Holdings only' : _posMoney(eqEur, '€'), basisNote, unpricedPart].filter(Boolean).join(' · ');
        setTile('pf-kpi-equity', _posMoney(eqUsd, '$'), eqSub);
        const holdSub = [k.mvEur === null ? '—' : _posMoney(k.mvEur, '€'), basisNote, unpricedPart].filter(Boolean).join(' · ');
        setTile('pf-kpi-holdings', _posMoney(k.mv, '$'), holdSub);
    } else {
        const eqSub = [cashEur !== null ? _posMoney(cashEur, '€') : '—', unpricedPart].filter(Boolean).join(' · ');
        setTile('pf-kpi-equity', cashUsd !== null ? _posMoney(cashUsd, '$') : '—', eqSub);
        setTile('pf-kpi-holdings', '—', k.unpriced > 0 ? `${k.unpriced} awaiting quote` : '—');
    }
    const todayMain = k.todayPct === null ? '—' : `${k.todayPct >= 0 ? '▲ +' : '▼ −'}${Math.abs(k.todayPct).toFixed(2)}%`;
    const todaySub = k.today === null ? '—' : _posSigned(k.today, '$');
    setTile('pf-kpi-today', todayMain, todaySub, k.today === null ? 'text-muted' : _posCls(k.today));

    const pnlMain = k.pnl === null ? '—' : _posPnlText(k.pnl, '$', k.pnlPct);
    const pnlSub = [k.pnl !== null && k.pnlEur !== null ? _posSigned(k.pnlEur, '€') : '—', basisNote].filter(Boolean).join(' · ');
    setTile('pf-kpi-pnl', pnlMain, pnlSub, k.pnl === null ? 'text-muted' : _posCls(k.pnl));

    if (cashUsd !== null) {
        setTile('pf-kpi-cash', _posMoney(cashUsd, '$'), _posMoney(cashEur, '€'));
    } else if (cashEur !== null) {
        setTile('pf-kpi-cash', _posMoney(cashEur, '€'), 'FX unavailable');
    } else {
        setTile('pf-kpi-cash', '—', '—');
    }
}

// Footer: holdings total, then cash and the overall total when cash is known.
function _renderPositionsFoot(list) {
    const foot = document.getElementById('portfolio-positions-foot');
    const t = { mv: 0, mvEur: 0, eurOk: true, today: 0, todayBase: 0, todayN: 0, pnl: 0, cost: 0, pnlEur: 0, pnlEurOk: true, pnlN: 0, priced: 0 };
    list.forEach((p) => {
        const f = _positionFigures(p);
        if (f.mv === null) return;
        t.priced += 1;
        t.mv += f.mv;
        if (f.mvEur === null) t.eurOk = false; else t.mvEur += f.mvEur;
        if (f.todayUsd !== null) { t.today += f.todayUsd; t.todayBase += f.mv - f.todayUsd; t.todayN += 1; }
        if (f.pnl !== null && f.cost !== null) {
            t.pnl += f.pnl; t.cost += f.cost; t.pnlN += 1;
            if (f.pnlEur === null) t.pnlEurOk = false; else t.pnlEur += f.pnlEur;
        }
    });
    const unpriced = list.length - t.priced;
    const todayPct = t.todayN && t.todayBase > 0 ? (t.today / t.todayBase) * 100 : null;
    const today = t.todayN ? t.today : null;
    const pnl = t.pnlN ? t.pnl : null;
    const pnlPct = t.pnlN && t.cost > 0 ? (t.pnl / t.cost) * 100 : null;
    const mvEur = t.eurOk && t.priced > 0 ? t.mvEur : null;
    const pnlEur = pnl !== null && t.pnlEurOk ? t.pnlEur : null;
    const cashInput = document.getElementById('cash-input-eur');
    const cashEur = cashInput && cashInput.value !== '' ? _posNum(cashInput.value) : null;
    const rate = typeof currentEurUsdRate !== 'undefined' ? _posNum(currentEurUsdRate) : null;
    const priceBasis = list.reduce((acc, p) => acc || (p && p._priceBasis ? p._priceBasis : null), null) || 'LIVE';

    _renderPortfolioKpiStrip({
        mv: t.mv, mvEur, priced: t.priced, unpriced,
        today, todayPct, pnl, pnlPct, pnlEur, cashEur, rate, priceBasis,
    });

    if (!foot) return;
    if (!list.length || !t.priced) { foot.innerHTML = ''; return; }
    const label = `Holdings${unpriced ? ` <span class="card-hint" title="Holdings without a price are not counted">(${unpriced} unpriced)</span>` : ''}`;
    const rows = [`
        <tr class="positions-total-row">
            <td>${label}</td><td></td><td></td><td></td>
            <td class="num">${_posTwoLine(_posMoney(t.mv, '$'), mvEur === null ? '' : _posMoney(mvEur, '€'))}</td>
            <td class="num ${_posCls(today)}">${_posTwoLine(todayPct === null ? '—' : `${todayPct >= 0 ? '▲ +' : '▼ −'}${Math.abs(todayPct).toFixed(2)}%`, today === null ? '' : _posSigned(today, '$'))}</td>
            <td class="num ${_posCls(pnl)}">${_posTwoLine(_posPnlText(pnl, '$', pnlPct), pnlEur !== null ? _posSigned(pnlEur, '€') : '')}</td>
            <td class="num">100%</td><td></td><td></td>
        </tr>`];
    if (cashEur !== null && rate !== null && rate > 0) {
        const cashUsd = cashEur * rate;
        rows.push(`
        <tr class="positions-cash-row">
            <td>Cash</td><td></td><td></td><td></td>
            <td class="num">${_posTwoLine(_posMoney(cashUsd, '$'), _posMoney(cashEur, '€'))}</td>
            <td></td><td></td><td></td><td></td><td></td>
        </tr>
        <tr class="positions-total-row positions-grand-total">
            <td>Total</td><td></td><td></td><td></td>
            <td class="num">${_posTwoLine(_posMoney(t.mv + cashUsd, '$'), mvEur === null ? '' : _posMoney(mvEur + cashEur, '€'))}</td>
            <td></td><td></td><td></td><td></td><td></td>
        </tr>`);
    }
    foot.innerHTML = rows.join('');
}

function renderPositionsTable(positions) {
    const body = document.getElementById('portfolio-positions-body');
    _positionsInput = Array.isArray(positions) ? positions : [];
    const list = _sortPositions(_positionsInput);
    _lastPositions = list;
    _setNavBadge('portfolio', list.length, `${list.length} holding${list.length === 1 ? '' : 's'}`);
    if (!body || _draggedRow) return;
    _syncPositionsSortUi();
    _renderPositionsFoot(list);
    if (!list.length) {
        body.innerHTML = '<tr><td colspan="10" class="empty-msg">No holdings yet — add them under “Edit holdings &amp; cash”.</td></tr>';
        return;
    }
    const totalMv = list.reduce((acc, p) => acc + (_posNum(p.market_value_usd) || 0), 0);
    // Dragging sets your own order, so rows only drag while no column sort is active.
    const draggable = _posSort ? 'false' : 'true';
    body.innerHTML = list.map((p) => {
        const sym = _escAlertHtml(p.ticker || '');
        const f = _positionFigures(p);
        const weight = f.mv !== null && totalMv > 0 ? (f.mv / totalMv) * 100 : null;
        const unsaved = Boolean(p._unsaved);
        const unsavedTitle = p._new
            ? 'New holding — not saved yet. Enter a WAC (> 0) and Sync to confirm'
            : 'Includes unsaved share/WAC edits — Sync to confirm';
        const rowAttrs = unsaved ? ` class="positions-row-unsaved" title="${unsavedTitle}"` : '';
        const unsavedTag = unsaved ? `<span class="positions-unsaved-tag">${p._new ? 'new' : 'unsaved'}</span>` : '';
        const mandList = Array.isArray(p.triggered_mandates) ? p.triggered_mandates : [];
        const mandHtml = mandList.length
            ? ` <span class="quant-mandate-pill" title="${_escAlertHtml(mandList.map((m) => _stripRuleIds(m.detail || '')).filter(Boolean).join(' | '))}">${_escAlertHtml([...new Set(mandList.map((m) => _friendlyEnum(m.action) || 'Risk rule triggered'))].join(', '))}</span>`
            : '';
        const todayTxt = f.todayPct === null ? '—' : `${f.todayPct >= 0 ? '▲ +' : '▼ −'}${Math.abs(f.todayPct).toFixed(2)}%`;
        return `
            <tr draggable="${draggable}" data-ticker="${sym}"${rowAttrs}>
                <td><button type="button" class="positions-ticker-btn" data-details-ticker="${sym}" title="Open ${sym} details">${sym}</button>${unsavedTag}${mandHtml}</td>
                <td class="num">${f.shares === null ? '—' : f.shares.toLocaleString('en-US')}</td>
                <td class="num">${_posMoney(f.price, '$')}${_priceBasisTag(p)}</td>
                <td class="num">${_posTwoLine(_posMoney(f.wac, '€'), f.wacUsd === null ? '' : _posMoney(f.wacUsd, '$'))}</td>
                <td class="num">${_posTwoLine(_posMoney(f.mv, '$'), f.mv === null || f.mvEur === null ? '' : _posMoney(f.mvEur, '€'))}</td>
                <td class="num ${_posCls(f.todayPct)}">${_posTwoLine(todayTxt, f.todayUsd === null ? '' : _posSigned(f.todayUsd, '$'))}</td>
                <td class="num ${_posCls(f.pnl)}">${_posTwoLine(_posPnlText(f.pnl, '$', f.pnlPct), f.pnlEur === null ? '' : _posSigned(f.pnlEur, '€'))}</td>
                <td class="num">${weight === null ? '—' : `${weight.toFixed(1)}%`}</td>
                ${_renderPositionSectorCell(p.ticker || '')}
                <td><button type="button" class="cmd-plan-btn" data-plan-ticker="${sym}" title="Open trade plan for ${sym}">Trade plan</button></td>
            </tr>`;
    }).join('');
}

function renderQuantAnalyticsPanel(analytics, backtest) {
    const panel = document.getElementById('analytics-quant-panel');
    const data = analytics && typeof analytics === 'object' ? analytics : {};
    if (data.macro_calendar) {
        updateMacroCalendarPill(data.macro_calendar);
    }
    if (data.regime && data.regime.volatility_state) {
        updateVolatilityRegimePill({ precomputed_analytics: data });
    }
    renderPortfolioCommandStrip(data);
    if (!panel) return;
    const regime = data.regime && typeof data.regime === 'object' ? data.regime : {};
    const perm = regime.strategy_permissibility && typeof regime.strategy_permissibility === 'object'
        ? regime.strategy_permissibility
        : {};
    const vetoes = Array.isArray(data.global_vetoes) ? data.global_vetoes : [];
    const positions = Array.isArray(data.positions) ? data.positions : [];
    const watchlistSignals = Array.isArray(data.watchlist_signals) ? data.watchlist_signals : [];
    const macroCal = data.macro_calendar && typeof data.macro_calendar === 'object' ? data.macro_calendar : null;
    const buyLimits = data.new_buy_limits && typeof data.new_buy_limits === 'object' ? data.new_buy_limits : null;
    const a3Blocked = new Set(buyLimits && Array.isArray(buyLimits.blocked_setups) ? buyLimits.blocked_setups : []);

    const volState = _escAlertHtml(_friendlyRegimeLabel(regime.volatility_state || 'UNKNOWN'));
    const permTags = [
        ['Breakout', Boolean(perm.Momentum_Breakouts) && !a3Blocked.has('MOMENTUM_BREAKOUT')],
        ['EP', Boolean(perm.Episodic_Pivots) && !a3Blocked.has('EPISODIC_PIVOT')],
        ['Long Pullback', Boolean(perm.Long_Pullback_Continuations)],
        ['Short Pullback', Boolean(perm.Short_Pullback_Continuations)],
        ['Mean-Rev', Boolean(perm.Mean_Reversion)],
    ].map(([label, ok]) => `<span class="quant-perm-tag ${ok ? 'allowed' : 'blocked'}">${ok ? '✓' : '✕'} ${label}</span>`).join('');
    const buyLimitText = _newBuyLimitText(buyLimits);
    const buyLimitHtml = buyLimitText
        ? `<div class="quant-veto-item" id="quant-new-buy-limit" style="margin-top: 4px;">🏦 ${_escAlertHtml(buyLimitText)}</div>`
        : '';

    let macroRowHtml = '';
    if (macroCal && macroCal.next_event) {
        const ne = macroCal.next_event;
        const cls = macroCal.shield_active ? 'quant-veto-item' : 'quant-ok-line';
        const prefix = macroCal.shield_active ? '🛡️ Shield Active (-50% stops)' : '📅 Clear';
        macroRowHtml = `<div class="${cls}" style="margin-top: 4px;">${prefix} · ${_escAlertHtml(ne.name)} (${_escAlertHtml(String(ne.hours_away))}h)</div>`;
    }

    const vetoesHtml = vetoes.length
        ? vetoes.map((v) => {
            const msg = _escAlertHtml(_stripRuleIds(v.reason || _friendlyEnum(v.action) || 'Risk guard active'));
            return `<div class="quant-veto-item">⚠️ ${msg}</div>`;
        }).join('')
        : '<div class="quant-ok-line">✓ No active global vetoes</div>';

    const tranchesHtml = positions.length
        ? positions.map((p) => {
            const sym = _escAlertHtml(p.ticker || '');
            const tr = p.tranches || {};
            const t25 = tr['25pct'];
            const t50 = tr['50pct'];
            const mand = Array.isArray(p.triggered_mandates) ? p.triggered_mandates : [];
            const mandBadge = mand.length
                ? ` <span class="quant-mandate-pill" title="${_escAlertHtml(mand.map(m => _stripRuleIds(m.detail || '')).filter(Boolean).join(' | '))}">${_escAlertHtml([...new Set(mand.map(m => _friendlyEnum(m.action) || 'Risk rule triggered'))].join(', '))}</span>`
                : '';
            const planBtn = `<button type="button" class="quant-plan-btn" data-plan-ticker="${sym}" title="Open Execution &amp; Risk Ticket">📋 Plan</button>`;
            if (!t25 && !t50) {
                return `<div class="quant-tranche-row"><div class="quant-tranche-left"><strong class="quant-tranche-sym">${sym}</strong>${mandBadge}<span class="quant-tranche-metrics text-muted">awaiting live price</span></div>${planBtn}</div>`;
            }
            const s25 = t25 ? `${t25.sell_shares}sh` : '—';
            const s50 = t50 ? `${t50.sell_shares}sh` : '—';
            const lim = p.sweep_limit_usd != null ? `$${Number(p.sweep_limit_usd).toFixed(2)}` : '—';
            return `<div class="quant-tranche-row"><div class="quant-tranche-left"><strong class="quant-tranche-sym">${sym}</strong>${mandBadge}<span class="quant-tranche-metrics">25%: ${s25} · 50%: ${s50} · Sweep ${lim}</span></div>${planBtn}</div>`;
        }).join('')
        : '<div class="empty-msg">No held positions</div>';

    const setupsHtml = watchlistSignals.length
        ? watchlistSignals.map((w) => {
            const sym = _escAlertHtml(w.ticker || '');
            const rawSetup = String(w.setup || 'RANGE_WAIT');
            const shortSetup = _escAlertHtml(rawSetup.replace('PULLBACK_CONTINUATION', 'PULLBACK').replace('MOMENTUM_BREAKOUT', 'BREAKOUT').replace('EPISODIC_PIVOT', 'EP').replace('MEAN_REVERSION', 'MEAN_REV').replace('RANGE_WAIT', 'WAIT'));
            const dirTxt = w.direction === 'SHORT' ? ' SHORT' : '';
            const ok = Boolean(w.strategy_permissible);
            const rvolTxt = w.rvol != null ? ` · ${Number(w.rvol).toFixed(1)}x` : '';
            const blockTitle = w.blocked_by === 'A-3'
                ? ' title="Blocked: bonds and credit are selling off together (Bonds warning)"'
                : w.blocked_by === 'ENH_263'
                    ? ' title="Not tradable: the account cannot sell short. On a stock you hold this setup is a trim signal."'
                    : '';
            return `<div class="quant-setup-row"><strong>${sym}</strong><span class="quant-setup-pill ${ok ? 'ok' : 'blocked'}"${blockTitle}>${shortSetup}${dirTxt}${rvolTxt}</span></div>`;
        }).join('')
        : '<div class="empty-msg">No watchlist telemetry yet</div>';

    const bt = backtest && typeof backtest === 'object' ? backtest : null;
    const _fmtSignedPct = (v) => (v != null && Number.isFinite(Number(v)) ? `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(2)}%` : '—');
    let btHtml = '<div class="empty-msg">Backtest awaiting logged trades</div>';
    if (bt) {
        const evalCnt = Number(bt.evaluated_count || 0);
        const loggedCnt = Number(bt.total_logged || 0);
        const pendCnt = Number(bt.pending_count || 0);
        const recon = bt.reconciliation && typeof bt.reconciliation === 'object' ? bt.reconciliation : {};
        const cov = bt.evidence_coverage && typeof bt.evidence_coverage === 'object' ? bt.evidence_coverage : {};
        const saStrat = bt.agreement_score_outcome_stratification && typeof bt.agreement_score_outcome_stratification === 'object'
            ? bt.agreement_score_outcome_stratification
            : {};
        const exclCnt = Number(recon.excluded_total ?? bt.excluded_count ?? 0);
        const unexamCnt = Number(recon.unexamined_due_to_limit ?? bt.unexamined_due_to_limit ?? 0);
        const stats = bt.statistical_summary && typeof bt.statistical_summary === 'object' ? bt.statistical_summary : {};
        const fm = bt.friction_model && typeof bt.friction_model === 'object' ? bt.friction_model : {};

        const metaParts = [];
        if (bt.eval_date_start && bt.eval_date_end) {
            metaParts.push(`${_escAlertHtml(bt.eval_date_start)} → ${_escAlertHtml(bt.eval_date_end)}`);
        }
        const scopeLabel = loggedCnt > 0
            ? (evalCnt < loggedCnt ? `Subset (${evalCnt}/${loggedCnt} logged)` : `Full logged set (${evalCnt}/${loggedCnt})`)
            : 'No logged recommendations';
        metaParts.push(scopeLabel);
        metaParts.push(`Pending ${pendCnt} · Excl ${exclCnt}${unexamCnt ? ` · Unexam ${unexamCnt}` : ''}`);
        const neff = stats.effective_independent_count != null ? ` · Neff=${Number(stats.effective_independent_count)}` : '';
        const clustersTxt = stats.overlapping_window_clusters != null ? ` (${Number(stats.overlapping_window_clusters)} non-overlapping cluster${Number(stats.overlapping_window_clusters) === 1 ? '' : 's'})` : '';
        if (Array.isArray(stats.hit_rate_ci95_pct) && stats.hit_rate_ci95_pct.length === 2) {
            const ciTxt = `Hoeffding 95% CI ${Number(stats.hit_rate_ci95_pct[0]).toFixed(1)}%–${Number(stats.hit_rate_ci95_pct[1]).toFixed(1)}%`;
            const qual = stats.hit_rate_ci95_spans_50 ? ' (spans 50%, small-sample)' : '';
            metaParts.push(`${ciTxt}${qual}${neff}${clustersTxt} (conditional on disjoint-cluster independence; macro autocorrelation may persist)`);
        } else if (evalCnt > 0) {
            metaParts.push(`Hoeffding 95% CI unavailable (insufficient non-overlapping market windows)${neff}${clustersTxt}`);
        }

        const coverageParts = [];
        const missingSaLogged = Number(cov.logged_without_valid_sa ?? recon.logged_without_valid_sa ?? 0);
        const stratN = cov.agreement_stratification_sample_size ?? saStrat.stratified_count;
        if (stratN != null || missingSaLogged > 0 || cov.logged_missing_sa != null) {
            coverageParts.push(`Missing/invalid S_A: ${missingSaLogged}`);
            if (stratN != null) {
                coverageParts.push(`S_A consensus stratification n=${Number(stratN)} (consensus strength, not win probability)`);
            }
        }
        const snapEval = cov.market_context_snapshots && typeof cov.market_context_snapshots === 'object'
            ? cov.market_context_snapshots.evaluated
            : null;
        if (snapEval && typeof snapEval === 'object') {
            coverageParts.push(
                `Context snapshots: ${Number(snapEval.complete || 0)} complete · ${Number(snapEval.partial || 0)} partial · ${Number(snapEval.unavailable || 0)} unavailable`
            );
        }

        const basisParts = [
            'Hypothetical 5D forward returns (not realized portfolio P&L)',
            `Raw 5D asset ${_fmtSignedPct(bt.avg_ret_5d_pct)}`,
            `Gross Dir 5D ${_fmtSignedPct(bt.avg_gross_directional_ret_5d_pct)}`,
        ];
        if (fm.us_round_trip_pct != null && Number.isFinite(Number(fm.us_round_trip_pct))) {
            const floorTxt = fm.excludes_min_fee_floor === false ? 'incl. min-fee floor' : 'excl. min-fee floor';
            basisParts.push(`Friction ${Number(fm.us_round_trip_pct).toFixed(2)}% RT (${floorTxt})`);
        }

        const byActEntries = bt.by_action && typeof bt.by_action === 'object' ? Object.entries(bt.by_action) : [];
        const byActHtml = byActEntries.length
            ? `<div class="empty-msg">${byActEntries.map(([act, st]) => {
                const cnt = Number((st && st.count) || 0);
                const hr = st && st.hit_rate_pct != null ? `${Number(st.hit_rate_pct).toFixed(0)}%` : '—';
                const nd = _fmtSignedPct(st ? st.avg_net_directional_ret_5d_pct : null);
                return `${_escAlertHtml(act)} (n=${cnt}): ${hr} hit, Net Dir ${nd}`;
            }).join(' · ')}</div>`
            : '';
        const coverageHtml = coverageParts.length ? `<div class="empty-msg">${coverageParts.join(' · ')}</div>` : '';

        btHtml = `<div class="quant-backtest-grid">
                <div><span>Eval / Logged</span><strong>${evalCnt} / ${loggedCnt}</strong></div>
                <div><span>Hit% vs SPY</span><strong>${bt.hit_rate_pct != null ? `${Number(bt.hit_rate_pct).toFixed(1)}%` : '—'}</strong></div>
                <div><span>Dir 5D vs SPY</span><strong>${_fmtSignedPct(bt.avg_directional_vs_spy_5d_pct)}</strong></div>
                <div><span>Net Dir 5D</span><strong>${_fmtSignedPct(bt.avg_net_directional_ret_5d_pct)}</strong></div>
           </div>
           <div class="quant-bt-disclaimer">Hypothetical 5D forward returns (not realized portfolio P&amp;L) · ${scopeLabel}</div>
           <details class="quant-bt-details">
                <summary>Statistical methodology, coverage &amp; S_A notes</summary>
                <div class="empty-msg">${metaParts.join(' · ')}</div>
                ${coverageHtml}
                <div class="empty-msg">${basisParts.join(' · ')}</div>
                ${byActHtml}
           </details>`;
    }

    const risk = data.portfolio_risk && typeof data.portfolio_risk === 'object' ? data.portfolio_risk : null;
    let riskHtml = `<div class="empty-msg">${_escAlertHtml((risk && risk.reason) || 'Portfolio risk not loaded yet')}</div>`;
    if (risk && risk.available) {
        const volSummary = [];
        if (risk.annual_volatility_pct != null && Number.isFinite(Number(risk.annual_volatility_pct))) {
            volSummary.push(`<span>Annualised vol <strong>${Number(risk.annual_volatility_pct).toFixed(1)}%</strong></span>`);
        }
        if (risk.average_correlation != null && Number.isFinite(Number(risk.average_correlation))) {
            volSummary.push(`<span>Avg correlation <strong>${Number(risk.average_correlation).toFixed(2)}</strong></span>`);
        }
        const summaryBar = volSummary.length ? `<div class="quant-risk-summary">${volSummary.join(' · ')}</div>` : '';
        const rows = risk.holdings.map((h) =>
            `<div class="quant-setup-row"><strong>${_escAlertHtml(h.ticker)}</strong><span>${Number(h.weight_pct).toFixed(0)}% of value · ${Number(h.risk_share_pct).toFixed(0)}% of risk</span></div>`
        ).join('');
        const pairs = Array.isArray(risk.most_correlated) ? risk.most_correlated.slice(0, 3) : [];
        const top = pairs[0];
        const extraPairs = pairs.slice(1);
        const topHtml = top
            ? `<div class="quant-ok-line">Most alike: ${_escAlertHtml(top.tickers.join(' and '))} (correlation ${Number(top.correlation).toFixed(2)})</div>`
            : '';
        const extraPairsHtml = extraPairs.length
            ? `<details class="quant-corr-details"><summary>More correlated pairs (${extraPairs.length})</summary>${extraPairs.map((pair) =>
                `<div class="empty-msg">${_escAlertHtml(pair.tickers.join(' and '))} (correlation ${Number(pair.correlation).toFixed(2)})</div>`
            ).join('')}</details>`
            : '';
        const missing = Array.isArray(risk.not_measured) && risk.not_measured.length
            ? `<div class="empty-msg">Not measured: ${_escAlertHtml(risk.not_measured.join(', '))}</div>`
            : '';
        riskHtml = `${summaryBar}${rows}${topHtml}${extraPairsHtml}${missing}`;
    }

    // Compact sector concentration roll-up (authoritative position weights joined with existing sector mapping).
    let sectorExpHtml = '';
    if (positions.length && _lastSectorRotationStatus && typeof _lastSectorRotationStatus === 'object') {
        const pricedPos = positions.map(_withDisplayValuation).filter((p) => Number.isFinite(Number(p.market_value_usd)) && Number(p.market_value_usd) > 0);
        const totalMv = pricedPos.reduce((acc, p) => acc + Number(p.market_value_usd), 0);
        if (totalMv > 0) {
            const bySector = new Map();
            const unmapped = [];
            pricedPos.forEach((p) => {
                const sym = String(p.ticker || '').trim().toUpperCase();
                const mv = Number(p.market_value_usd);
                const info = _positionSectorInfo(sym);
                const sec = info && info.sector && info.sector !== 'Other' ? String(info.short_label || info.sector) : null;
                if (!sec) {
                    unmapped.push({ sym, pct: (mv / totalMv) * 100 });
                } else {
                    const prev = bySector.get(sec) || { pct: 0, syms: [] };
                    prev.pct += (mv / totalMv) * 100;
                    prev.syms.push(sym);
                    bySector.set(sec, prev);
                }
            });
            const sortedSectors = [...bySector.entries()].sort((a, b) => b[1].pct - a[1].pct);
            if (sortedSectors.length || unmapped.length) {
                const secRows = sortedSectors.map(([sec, info]) =>
                    `<div class="quant-setup-row"><span><strong>${_escAlertHtml(sec)}</strong> <span class="text-muted">(${_escAlertHtml(info.syms.join(', '))})</span></span><span>${info.pct.toFixed(0)}%</span></div>`
                ).join('');
                const unmappedPct = unmapped.reduce((acc, u) => acc + u.pct, 0);
                const unmappedRow = unmapped.length
                    ? `<div class="empty-msg">Unmapped sector (${unmappedPct.toFixed(0)}%): ${_escAlertHtml(unmapped.map((u) => u.sym).join(', '))}</div>`
                    : '';
                sectorExpHtml = `<div class="quant-section" id="quant-sector-exposure"><div class="quant-section-title">Sector Exposure</div>${secRows}${unmappedRow}</div>`;
            }
        }
    }

    const analyticsWarnBanner = _lastAnalyticsError
        ? `<div class="quant-veto-item quant-error-banner">⚠️ Refresh failed (${_escAlertHtml(_lastAnalyticsError)}) — showing last loaded snapshot. <button type="button" class="glow-btn outline mini" data-retry-analytics="true">↻ Retry</button></div>`
        : '';

    panel.innerHTML = `
        ${analyticsWarnBanner}
        <div class="quant-top-row">
            <div class="quant-section">
                <div class="quant-section-title">Regime: <strong>${volState}</strong></div>
                <div class="quant-perm-grid">${permTags}</div>
                ${macroRowHtml}
                ${buyLimitHtml}
            </div>
            <div class="quant-section">
                <div class="quant-section-title">Global Vetoes</div>
                ${vetoesHtml}
            </div>
        </div>
        <div class="quant-main-grid">
            <div class="quant-main-col">
                <div class="quant-section" id="quant-portfolio-risk">
                    <div class="quant-section-title">Where Your Risk Is</div>
                    ${riskHtml}
                </div>
                ${sectorExpHtml}
            </div>
            <div class="quant-main-col">
                <div class="quant-section">
                    <div class="quant-section-title">Watchlist Setups</div>
                    ${setupsHtml}
                </div>
                <details class="quant-trim-details">
                    <summary class="quant-section-title">Quick Trim Sizing (${positions.length} holding${positions.length === 1 ? '' : 's'})</summary>
                    ${tranchesHtml}
                </details>
            </div>
        </div>
        <div class="quant-section quant-bottom-section">
            <div class="quant-section-title">Decision Backtest</div>
            ${btHtml}
        </div>
    `;
    renderActionBrief(_lastRenderState, data);
}

async function copyExecutionOrderText(orderText, btn) {
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            await navigator.clipboard.writeText(orderText);
        }
        if (btn) {
            const orig = btn.textContent;
            btn.textContent = '✓ Copied';
            setTimeout(() => { btn.textContent = orig; }, 1200);
        }
    } catch (_) { /* clipboard optional in headless/http contexts */ }
}

async function armQuickTriggerFromPlan(ticker, op, target, label) {
    const fb = document.getElementById('exec-modal-feedback');
    try {
        const res = await fetch(`${API_BASE}/alerts`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ticker, metric: 'price', op, target: Number(target), label }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        const opLabel = op === 'crosses_above' ? 'crosses above' : (op === 'crosses_below' ? 'crosses below' : op);
        showFeedback(null, '', `Armed alert: ${ticker} ${opLabel} $${Number(target).toFixed(2)}`, false, fb);
        pollData();
    } catch (e) {
        showFeedback(null, '', e.message || 'Failed to arm trigger', true, fb);
    }
}

let _execModalRetryTimer = null;
let _execModalActiveSym = '';
let _execModalRun = 0;  // a newer run, or closing the plan, makes older responses stale
const EXEC_MODAL_REFRESH_MS = 15000;

function _clearExecModalRetry() {
    if (_execModalRetryTimer) {
        clearTimeout(_execModalRetryTimer);
        _execModalRetryTimer = null;
    }
}

function closeExecutionPlanModal() {
    _clearExecModalRetry();
    _execModalRun += 1;
    _execModalActiveSym = '';
    const overlay = document.getElementById('execution-plan-modal-overlay');
    if (overlay) closeModal(overlay);
}

// Fills the buy-back section after the plan is drawn, so slow price downloads never hold the plan up.
let _buybackReqId = 0;
async function _loadBuybackCheck(sym) {
    const box = document.getElementById('buyback-check');
    if (!box) return;
    const reqId = ++_buybackReqId;
    try {
        const res = await fetch(`${API_BASE}/analytics/buyback/${encodeURIComponent(sym)}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (reqId !== _buybackReqId) return;
        const rows = (data.checks || []).map((c) => {
            const [icon, cls, word] = c.ok === true ? ['✓', 'text-green', 'Yes'] : (c.ok === false ? ['✗', 'text-red', 'No'] : ['—', 'text-muted', 'Unknown']);
            return `<tr><td><span class="${cls}">${icon} ${word}</span></td><td><strong>${_escAlertHtml(c.label)}</strong></td><td style="white-space:normal">${_escAlertHtml(c.detail)}</td></tr>`;
        }).join('');
        const borrowBox = document.getElementById('borrow-cost');
        if (borrowBox && data.borrow) {
            borrowBox.className = data.borrow.warn ? 'text-yellow' : 'text-muted';
            borrowBox.textContent = `${data.borrow.warn ? '⚠ ' : ''}${data.borrow.text}`;
        }
        box.innerHTML = `
            <table class="exec-ticket-table"><tbody>${rows}</tbody></table>
            <div class="text-muted" style="margin-top:6px;font-size:0.82rem;">${data.as_of_et ? `5-minute prices from ${_escAlertHtml(data.as_of_et)} ET or later. ` : ''}Not a buy signal.</div>`;
    } catch (e) {
        if (reqId !== _buybackReqId) return;
        box.textContent = 'Buy-back checklist unavailable. Trying again shortly.';
        const borrowBox = document.getElementById('borrow-cost');
        if (borrowBox && borrowBox.textContent === 'Loading...') borrowBox.textContent = 'Unavailable. Trying again shortly.';
    }
}

async function openExecutionPlanModal(ticker, _retryAttempt = 0) {
    const overlay = document.getElementById('execution-plan-modal-overlay');
    const titleSym = document.getElementById('exec-modal-ticker');
    const bodyEl = document.getElementById('exec-modal-body');
    const fbEl = document.getElementById('exec-modal-feedback');
    if (!overlay || !bodyEl) return;

    const sym = String(ticker || '').trim().toUpperCase();
    _clearExecModalRetry();
    _execModalActiveSym = sym;
    const run = ++_execModalRun;
    let nextRefreshMs = EXEC_MODAL_REFRESH_MS;
    if (titleSym) titleSym.textContent = sym || 'PORTFOLIO';
    if (_retryAttempt === 0) {
        if (fbEl) { fbEl.textContent = ''; fbEl.className = 'status-message inline-feedback'; }
        bodyEl.innerHTML = '<div class="empty-msg">Computing deterministic execution plan...</div>';
        openModal(overlay);
    }

    try {
        const [execRes, peakRes] = await Promise.allSettled([
            fetch(`${API_BASE}/analytics/execution`),
            sym ? fetch(`${API_BASE}/analytics/peak/${encodeURIComponent(sym)}`) : Promise.resolve(null),
        ]);
        if (execRes.status !== 'fulfilled' || !execRes.value || !execRes.value.ok) {
            throw new Error(`HTTP ${execRes.status === 'fulfilled' && execRes.value ? execRes.value.status : 'error'}`);
        }
        const plan = await execRes.value.json();
        const peakData = (peakRes.status === 'fulfilled' && peakRes.value && peakRes.value.ok)
            ? await peakRes.value.json()
            : null;
        if (run !== _execModalRun) return;
        const updatedHtml = `<div id="exec-updated" class="text-muted" style="font-size:0.82rem;">Updated ${new Date().toLocaleTimeString()}. Refreshes while open.</div>`;
        const positions = Array.isArray(plan.positions) ? plan.positions : [];
        const pos = positions.find((p) => String(p.ticker || '').toUpperCase() === sym) || (sym ? null : positions[0]);
        const cash = plan.cash_reconciliation || {};
        const macroCal = plan.macro_calendar || {};
        // Keep the last checklist on screen until the new one arrives.
        const oldBuyback = document.getElementById('buyback-check');
        const oldBorrow = document.getElementById('borrow-cost');
        const buybackHtml = `
            <div class="exec-ticket-section">
                <div class="quant-section-title" title="What short sellers pay to borrow the shares (Interactive Brokers)">📉 Cost to short</div>
                <div id="borrow-cost" class="${oldBorrow ? oldBorrow.className : 'text-muted'}">${oldBorrow ? _escAlertHtml(oldBorrow.textContent) : 'Loading...'}</div>
            </div>
            <div class="exec-ticket-section">
                <div class="quant-section-title">🔁 Buy-back checklist</div>
                <div id="buyback-check" class="text-muted">${oldBuyback ? oldBuyback.innerHTML : 'Loading...'}</div>
            </div>`;
        if (!pos) {
            bodyEl.innerHTML = sym
                ? `<div class="empty-msg">You don't hold ${_escAlertHtml(sym)}, so there is no sell plan.</div>${updatedHtml}${buybackHtml}`
                : '<div class="empty-msg">No open positions.</div>';
            _loadBuybackCheck(sym);
            return;
        }

        const pSym = _escAlertHtml(pos.ticker || '');
        const stop = pos.trailing_stop || {};
        const ladder = Array.isArray(pos.fib_limit_ladder) ? pos.fib_limit_ladder : [];
        const directives = Array.isArray(pos.order_directives) ? pos.order_directives : [];

        const stopPriceStr = stop.effective_stop_price != null ? `$${Number(stop.effective_stop_price).toFixed(2)}` : '—';
        const anchorStr = stop.anchor_price != null ? `$${Number(stop.anchor_price).toFixed(2)}` : '—';
        const armStopBtn = stop.effective_stop_price != null
            ? `<button type="button" class="exec-mini-btn arm" data-plan-action="arm" data-ticker="${pSym}" data-op="&lt;=" data-price="${Number(stop.effective_stop_price)}" data-label="Trailing Stop">🔔 Arm Stop (${stopPriceStr})</button>`
            : '';

        let peakHtml = '';
        let peakZoneExceeded = false;
        if (peakData && peakData.status === 'ok') {
            const prof = peakData.profile || {};
            const exScore = Number(peakData.exhaustion_score || 0);
            const exState = String(peakData.exhaustion_state || 'BUILDING');
            const exCls = exState === 'SELL_ZONE' ? 'sell-zone' : (exState === 'APPROACHING_PEAK' ? 'approaching' : 'building');
            const spotRef = (pos.price != null && Number.isFinite(Number(pos.price)) && Number(pos.price) > 0)
                ? Number(pos.price)
                : ((peakData.current_price_usd != null && Number.isFinite(Number(peakData.current_price_usd)) && Number(peakData.current_price_usd) > 0)
                    ? Number(peakData.current_price_usd)
                    : null);
            const rawFr = peakData.front_run_sell_limit_usd != null ? Number(peakData.front_run_sell_limit_usd) : null;
            const validAboveSpot = rawFr != null && Number.isFinite(rawFr) && rawFr > 0 && (spotRef == null || rawFr > spotRef);
            const frLim = validAboveSpot ? rawFr.toFixed(2) : null;
            peakZoneExceeded = Boolean(peakData.peak_zone_exceeded) || (rawFr != null && spotRef != null && rawFr <= spotRef);
            const zoneTxt = (peakData.predicted_peak_low_usd != null && peakData.predicted_peak_high_usd != null)
                ? `$${Number(peakData.predicted_peak_low_usd).toFixed(2)} – $${Number(peakData.predicted_peak_high_usd).toFixed(2)}`
                : '—';
            const t25Shares = (pos.tranches && pos.tranches['25pct']) ? pos.tranches['25pct'].sell_shares : null;
            const copyPeakOrd = (frLim && t25Shares) ? `SELL ${t25Shares} ${pSym} LMT $${frLim}` : (frLim ? `SELL ${pSym} LMT $${frLim}` : '');
            const sigChips = (Array.isArray(peakData.signals) ? peakData.signals : [])
                .map((s) => `<span class="peak-signal-chip">${_escAlertHtml(s)}</span>`)
                .join('');
            const peakBtns = frLim
                ? `<div class="exec-actions-cell" style="margin-top:6px;">
                        <button type="button" class="exec-mini-btn arm" data-plan-action="arm" data-ticker="${pSym}" data-op="crosses_above" data-price="${Number(frLim)}" data-label="Predicted Daily Peak Sell">🔔 Arm Peak Sell ($${frLim})</button>
                        <button type="button" class="exec-mini-btn" data-plan-action="copy" data-order-text="${_escAlertHtml(copyPeakOrd)}">📋 Copy Peak Limit</button>
                   </div>`
                : (peakZoneExceeded
                    ? '<div class="text-muted" style="margin-top:6px;font-size:0.82rem;">Price is already above today\'s predicted Peak Zone — use Trailing Stop, Scale-Out Targets, or Defensive Trim below.</div>'
                    : '');
            const earlyLimitHtml = frLim
                ? `<span title="Sell limit set 0.25% below the active Peak Zone target above current price">Early sell limit: <strong>$${frLim}</strong></span>`
                : (peakZoneExceeded
                    ? '<span title="Current price is already above today\'s predicted Peak Zone — use Trailing Stop, Scale-Out Targets, or Defensive Trim below">Early sell limit: <strong>Above Peak Zone</strong></span>'
                    : '<span title="Sell limit set 0.25% below the predicted peak so it fills before the top">Early sell limit: <strong>—</strong></span>');

            peakHtml = `
                <div class="exec-ticket-section">
                    <div class="quant-section-title">When does ${pSym} usually top out today? <span class="rule-ref-tag" title="Daily peak window &amp; exhaustion predictor, from ${Number(prof.sessions_analyzed || 0)} days of 5-minute regular-hours bars">${Number(prof.sessions_analyzed || 0)}d history</span></div>
                    <div class="peak-stat-grid">
                        <div><span>Typical high of day</span><strong>${_escAlertHtml(prof.median_peak_time_et || '—')} ET</strong></div>
                        <div><span>Peak Window</span><strong>${_escAlertHtml(prof.peak_window_start_et || '—')}–${_escAlertHtml(prof.peak_window_end_et || '—')}</strong></div>
                        <div><span>Days peaking before 10:30</span><strong>${prof.pct_peaking_before_1030 != null ? `${_escAlertHtml(prof.pct_peaking_before_1030)}%` : '—'}</strong></div>
                        ${prof.morning_drop_p50_pct != null
                            ? `<div title="From the high before 11:30 ET to the lowest price later that day: half of days drop at least this much, and 3 in 4 days at least ${_escAlertHtml(prof.morning_drop_p25_pct)}%. Selling and buying back costs about 1% in Nordea fees, more on small trades."><span>Usual drop after morning high</span><strong>${_escAlertHtml(prof.morning_drop_p50_pct)}%</strong></div>`
                            : `<div><span>Avg drop after the high</span><strong>${prof.avg_fade_from_peak_pct != null ? `${_escAlertHtml(prof.avg_fade_from_peak_pct)}%` : '—'}</strong></div>`}
                    </div>
                    <div class="exec-kv-row" style="margin-top:6px;">
                        <span>Peak Zone: <strong>${zoneTxt}</strong></span>
                        ${earlyLimitHtml}
                        <span title="0–100: how close today's move is to running out of steam">Exhaustion: <strong>${exScore}/100 (${_escAlertHtml(exState)})</strong></span>
                    </div>
                    <div class="peak-meter-track"><div class="peak-meter-fill ${exCls}" style="width:${Math.max(4, Math.min(100, exScore))}%"></div></div>
                    ${sigChips ? `<div class="peak-signal-chips">${sigChips}</div>` : ''}
                    ${peakBtns}
                </div>`;
        }

        const needsLivePrice = pos.price == null
            || (peakData && peakData.status === 'ok' && peakData.front_run_sell_limit_usd == null && !peakZoneExceeded);
        const awaitingLabel = (needsLivePrice && _retryAttempt < 8)
            ? 'Awaiting live price — auto-refreshing...'
            : null;

        // Nordea's trading and currency fees; a sale that loses 1% or more to fees is flagged.
        const afterFees = (f) => {
            if (!f) return '';
            const high = Number(f.fee_pct) >= 1;
            return `<div class="${high ? 'text-yellow' : 'text-muted'}" title="Estimated Nordea trading fee plus 0.3% currency fee${high ? '. Fees take a large share of this sale' : ''}">${high ? '⚠ ' : ''}€${Number(f.net_eur).toFixed(0)} after €${Number(f.fee_eur).toFixed(2)} fees (${Number(f.fee_pct).toFixed(1)}%)</div>`;
        };

        const ladderRows = ladder.length
            ? ladder.map((lvl) => {
                const ordTxt = _escAlertHtml(lvl.order_text || '');
                const limF = Number(lvl.limit_usd).toFixed(2);
                const proc = lvl.est_proceeds_eur != null
                    ? `$${Number(lvl.est_proceeds_usd).toFixed(0)} / €${Number(lvl.est_proceeds_eur).toFixed(0)}`
                    : `$${Number(lvl.est_proceeds_usd).toFixed(0)}`;
                return `
                    <tr>
                        <td><strong>${_escAlertHtml(lvl.tier)}</strong> (${_escAlertHtml(lvl.tranche_pct)}%)</td>
                        <td>${_escAlertHtml(lvl.sell_shares)} sh</td>
                        <td>$${limF}</td>
                        <td>${proc}${afterFees(lvl.after_fees)}</td>
                        <td class="exec-actions-cell">
                            <button type="button" class="exec-mini-btn arm" data-plan-action="arm" data-ticker="${pSym}" data-op="&gt;=" data-price="${Number(lvl.limit_usd)}" data-label="${_escAlertHtml(lvl.tier)} Fib Limit">🔔 Arm</button>
                            <button type="button" class="exec-mini-btn" data-plan-action="copy" data-order-text="${ordTxt}">📋 Copy</button>
                        </td>
                    </tr>`;
            }).join('')
            : `<tr><td colspan="5" class="empty-msg">${awaitingLabel || 'Awaiting live price for Fib ladder'}</td></tr>`;

        const t25 = (pos.tranches || {})['25pct'];
        const t50 = (pos.tranches || {})['50pct'];
        const sweepLim = pos.sweep_limit_usd != null ? Number(pos.sweep_limit_usd).toFixed(2) : null;
        const sweepRows = (t25 || t50) && sweepLim
            ? [ ['25% Defensive Trim', t25, '25pct'], ['50% Heavy Trim', t50, '50pct'] ]
                .filter(([, t]) => t && t.sell_shares)
                .map(([lbl, t, key]) => {
                    const ordTxt = `SELL ${t.sell_shares} ${pSym} LMT $${sweepLim}`;
                    return `
                        <div class="exec-sweep-row">
                            <span><strong>${lbl}:</strong> ${t.sell_shares} sh @ $${sweepLim} <span class="text-muted" title="Limit set 0.50% below the current price so the trim fills quickly">(0.50% below price)</span>${afterFees((pos.trim_after_fees || {})[key])}</span>
                            <button type="button" class="exec-mini-btn" data-plan-action="copy" data-order-text="${_escAlertHtml(ordTxt)}">📋 Copy Order</button>
                        </div>`;
                }).join('')
            : `<div class="empty-msg">${awaitingLabel || 'Awaiting live price for sweep trims'}</div>`;

        const directivesBanner = directives.length
            ? `<div class="exec-ticket-section alert">
                    <div class="quant-section-title">🚨 Risk rules triggered right now</div>
                    ${directives.map(d => `<div class="quant-veto-item">${_escAlertHtml(_stripRuleIds(d.order_text))}</div>`).join('')}
               </div>`
            : '';

        const firstTargets = ladder.slice(0, 2)
            .map((lvl) => Number(lvl.limit_usd))
            .filter((v) => Number.isFinite(v) && v > 0)
            .map((v) => `$${v.toFixed(2)}`);
        const summaryParts = [];
        if (stop.effective_stop_price != null) summaryParts.push(`Protective stop at <strong>${stopPriceStr}</strong>.`);
        if (firstTargets.length) summaryParts.push(`Scale-out sell limits at <strong>${firstTargets.join(' / ')}</strong>.`);
        if (macroCal.shield_active) summaryParts.push('Stop is tightened ahead of a major macro event.');
        const planBuyLimit = _newBuyLimitText(plan.new_buy_limits);
        if (planBuyLimit) summaryParts.push(_escAlertHtml(planBuyLimit));
        const summaryHtml = `
            <div class="exec-plan-summary">
                ${summaryParts.length ? `<div>${summaryParts.join(' ')}</div>` : ''}
                <div class="exec-advisory-note">Advisory plan only — GEM never places broker orders. Arm an alert or copy an order to act on it yourself.</div>
                ${updatedHtml}
            </div>`;

        bodyEl.innerHTML = `
            ${summaryHtml}
            ${directivesBanner}
            ${peakHtml}
            ${buybackHtml}
            <div class="exec-ticket-section">
                <div class="quant-section-title">🛡️ Trailing stop protection${macroCal.shield_active ? ' <span class="rule-ref-tag" title="Macro shield: stop distance cut by 50% before a major economic release">stop tightened 50%</span>' : ''}</div>
                <div class="exec-kv-row">
                    <span title="Price the trailing stop is measured from">Anchor: <strong>${anchorStr}</strong></span>
                    <span>Distance from anchor: <strong>${stop.pct_distance_from_anchor != null ? `${Number(stop.pct_distance_from_anchor).toFixed(2)}%` : '—'}</strong></span>
                    <span>Stop (${stop.effective_stop_pct || 2.0}%): <strong>${stopPriceStr}</strong></span>
                    ${armStopBtn}
                </div>
            </div>
            <div class="exec-ticket-section">
                <div class="quant-section-title">🎯 Scale-out profit targets <span class="text-muted">(limits 0.25% below each Fibonacci level)</span></div>
                <table class="exec-ticket-table">
                    <thead><tr><th>Tier</th><th>Shares</th><th>Limit</th><th>Est. Proceeds</th><th>Actions</th></tr></thead>
                    <tbody>${ladderRows}</tbody>
                </table>
            </div>
            <div class="exec-ticket-section">
                <div class="quant-section-title">⚡ Defensive trim orders</div>
                ${sweepRows}
            </div>
            <div class="exec-ticket-section">
                <div class="quant-section-title">💶 Cash balance check</div>
                <div class="quant-tranche-row">${_escAlertHtml(_stripRuleIds(cash.proof || 'Cash proof unavailable'))}</div>
            </div>
        `;
        _loadBuybackCheck(sym || String(pos.ticker || ''));
        if (needsLivePrice && _retryAttempt < 8) nextRefreshMs = 4000;
    } catch (e) {
        if (run !== _execModalRun) return;
        const updatedEl = document.getElementById('exec-updated');
        if (updatedEl) {
            // A failed refresh keeps the last plan, marked as old.
            updatedEl.className = 'text-yellow';
            if (!updatedEl.textContent.startsWith('⚠')) updatedEl.textContent = `⚠ Could not refresh. ${updatedEl.textContent}`;
        } else {
            bodyEl.innerHTML = `<div class="quant-veto-item">Failed to load execution ticket: ${_escAlertHtml(e.message || 'error')}</div>`;
        }
    } finally {
        if (run === _execModalRun) {
            const refresh = () => {
                if (!overlay.classList.contains('active')) return;
                if (document.hidden) _execModalRetryTimer = setTimeout(refresh, EXEC_MODAL_REFRESH_MS);
                else openExecutionPlanModal(sym, _retryAttempt + 1);
            };
            _execModalRetryTimer = setTimeout(refresh, nextRefreshMs);
        }
    }
}

const _closeExecModalBtn = document.getElementById('close-exec-modal');
if (_closeExecModalBtn) _closeExecModalBtn.addEventListener('click', closeExecutionPlanModal);
const _execModalOverlay = document.getElementById('execution-plan-modal-overlay');
if (_execModalOverlay) {
    _execModalOverlay.addEventListener('click', (e) => {
        if (e.target === _execModalOverlay) closeExecutionPlanModal();
    });
}
window.openExecutionPlanModal = openExecutionPlanModal;
window.armQuickTriggerFromPlan = armQuickTriggerFromPlan;
window.copyExecutionOrderText = copyExecutionOrderText;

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
        + `<div class="quant-veto-item">⚠️ Portfolio analytics unavailable (${_escAlertHtml(reason || 'network error')}). No values fabricated.</div>`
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
            const res = await fetch(`${API_BASE}/analytics`);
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
            fetch(`${API_BASE}/analytics`),
            fetch(`${API_BASE}/analytics/backtest`),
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

window.ackAlertEvent = ackAlertEvent;
window.deleteAlertRule = deleteAlertRule;
window.toggleAlertRule = toggleAlertRule;

initWorkspaceNav();

if (dAddWatchlistTicker) {
    dAddWatchlistTicker.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') addToWatchlist();
    });
}

if (dAddToWatchlistBtn) dAddToWatchlistBtn.addEventListener('click', addToWatchlist);

// Shared scout runner — mode: 'sectors' | 'watchlist'
async function _pollColabJobUntilDone(jobId, statusEl) {
    for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        const res = await fetch(`${API_BASE}/colab/jobs/${encodeURIComponent(jobId)}`);
        if (!res.ok) throw new Error(`HTTP ${res.status} polling Colab scan`);
        const pData = await res.json();
        if (statusEl && pData.progress) {
            statusEl.textContent = pData.progress;
            statusEl.className = 'status-message inline-feedback active text-yellow';
        }
        if (pData.status === 'succeeded') return pData;
        if (pData.status === 'failed') throw new Error(pData.error || 'Colab sector scan failed.');
    }
    throw new Error('Colab sector scan timed out waiting for result.');
}

async function runScout(mode) {
    const isWatchlist = mode === 'watchlist';
    const btn = isWatchlist ? document.getElementById('scan-watchlist-btn') : dRunAiScoutBtn;
    const statusEl = isWatchlist ? document.getElementById('scan-watchlist-status') : dAiScoutStatus;
    
    if (!btn) return;
    btn.disabled = true;
    const originalHtml = btn.innerHTML;
    btn.innerHTML = isWatchlist ? '🎯 Scanning...' : '🔭 Scouting Colab...';
    if (statusEl) {
        statusEl.textContent = isWatchlist ? 'Triggering watchlist refresh...' : 'Dispatching Colab sector discovery...';
        statusEl.className = 'status-message inline-feedback active text-yellow';
    }

    try {
        const limit = dAiScoutLimitSelect ? parseInt(dAiScoutLimitSelect.value) : 2;
        const maxRsi = dAiScoutMaxRsiSelect ? parseInt(dAiScoutMaxRsiSelect.value) : 75;
        const res = await fetch(`${API_BASE}/ai_scout`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mode, limit, max_rsi: maxRsi })
        });
        const data = await res.json();
        if (!res.ok) {
            throw new Error((data && (data.detail || data.message)) || `HTTP ${res.status}`);
        }
        if (data.status === 'success') {
            if (data.engine === 'colab' && data.colab_job_id) {
                if (statusEl) {
                    statusEl.textContent = data.message || 'Running Colab sector scan...';
                    statusEl.className = 'status-message inline-feedback active text-yellow';
                }
                const done = await _pollColabJobUntilDone(data.colab_job_id, statusEl);
                await fetchQuantScoutCandidates();
                const count = done && done.artifact_summary ? done.artifact_summary.item_count : _lastQuantScoutCandidates.length;
                showFeedback(btn, '🔭 Done! ✅', `Colab found ${count} ranked pick(s).`, false, statusEl);
                const sectors = Array.isArray(data.sectors) ? data.sectors : [];
                if (typeof openScoutRankingsModal === 'function') {
                    openScoutRankingsModal({ sector: sectors.length === 1 ? sectors[0] : 'ALL', limit: '20' });
                }
            } else {
                const msg = data.message || (data.scouts && data.scouts.length > 0
                    ? `Found: ${data.scouts.join(', ')}`
                    : 'Scan triggered — table will update shortly.');
                showFeedback(btn, isWatchlist ? '🎯 Done! ✅' : '🔭 Triggered! ✅', msg, false, statusEl);
                pollData();
            }
        } else {
            throw new Error(data.detail || data.message || 'Scout request failed.');
        }
    } catch (e) {
        console.error('Scout Error:', e);
        showFeedback(btn, '❌ Failed', e.message || 'Scout request failed.', true, statusEl);
    } finally {
        btn.disabled = false;
        if (btn.dataset.isFeedback !== 'true') {
            btn.innerHTML = originalHtml;
        }
    }
}

if (dRunAiScoutBtn) {
    dRunAiScoutBtn.addEventListener('click', () => runScout('sectors'));
}

const dScanWatchlistBtn = document.getElementById('scan-watchlist-btn');
if (dScanWatchlistBtn) {
    dScanWatchlistBtn.addEventListener('click', () => runScout('watchlist'));
}


// Clear Decision Log Handler
const dClearLogBtn = document.getElementById('clear-log-btn');
if (dClearLogBtn) {
    dClearLogBtn.addEventListener('click', async () => {
        const ok = await gemConfirm('Clear the entire decision log? This cannot be undone.', { confirmLabel: 'Clear log', danger: true });
        if (!ok) return;
        
        const statusEl = document.getElementById('clear-log-status');
        dClearLogBtn.disabled = true;
        try {
            const res = await fetch(`${API_BASE}/clear_decision_log`, {
                method: 'POST'
            });
            const data = await res.json();
            if (data.status === 'success') {
                showFeedback(dClearLogBtn, "✅ Cleared!", "Decision log wiped.", false, statusEl);
            } else {
                throw new Error(data.message);
            }
        } catch (e) {
            console.error("Clear Log Error: ", e);
            showFeedback(dClearLogBtn, "❌ Error", e.message || "Failed to clear log.", true, statusEl);
        } finally {
            dClearLogBtn.disabled = false;
        }
    });
}

// Offline Colab Calibration Handlers
async function fetchCalibrationStatus() {
    const statusEl = document.getElementById('colab-calibration-status');
    if (!statusEl) return;
    try {
        const res = await fetch(`${API_BASE}/calibration/status`);
        if (!res.ok) return;
        const data = await res.json();
        if (data && data.loaded) {
            const count = Array.isArray(data.tickers_calibrated) ? data.tickers_calibrated.length : 0;
            statusEl.textContent = `Colab calibration loaded (${count} ticker priors)`;
            statusEl.className = 'status-message inline-feedback active text-green';
        } else {
            statusEl.textContent = 'No Colab calibration loaded';
            statusEl.className = 'status-message inline-feedback active';
        }
    } catch (_) {}
}

const dColabExportBtn = document.getElementById('colab-export-btn');
const dColabImportBtn = document.getElementById('colab-import-btn');
const dColabImportFile = document.getElementById('colab-import-file');

if (dColabExportBtn) {
    dColabExportBtn.addEventListener('click', () => {
        window.open(`${API_BASE}/calibration/export`, '_blank', 'noopener');
    });
}

if (dColabImportBtn && dColabImportFile) {
    dColabImportBtn.addEventListener('click', () => dColabImportFile.click());
    dColabImportFile.addEventListener('change', async () => {
        const file = dColabImportFile.files && dColabImportFile.files[0];
        if (!file) return;
        const statusEl = document.getElementById('colab-calibration-status');
        dColabImportBtn.disabled = true;
        try {
            const rawText = await file.text();
            const parsed = JSON.parse(rawText);
            const res = await fetch(`${API_BASE}/calibration/import`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(parsed),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
            const cnt = Array.isArray(data.tickers_calibrated) ? data.tickers_calibrated.length : 0;
            showFeedback(dColabImportBtn, '✅ Imported', `Imported calibration for ${cnt} ticker(s).`, false, statusEl);
        } catch (err) {
            showFeedback(dColabImportBtn, '❌ Invalid', err.message || 'Calibration import failed.', true, statusEl);
        } finally {
            dColabImportFile.value = '';
            dColabImportBtn.disabled = false;
        }
    });
}
window.fetchCalibrationStatus = fetchCalibrationStatus;

// Google Colab MCP Quant Jobs, Auto-Pipeline Progress & Action Brief
let _lastQuantScoutCandidates = [];
let _lastQuantScoutMeta = { universe_size: 0, generated_at_utc: null, notes: '', stale: false };
let _lastColabStatus = null;
let _colabPipelinePollTimer = null;
let _colabBannerDismissedKey = null;

function _isSafeColabConnectUrl(url) {
    return /^https:\/\/(colab\.research\.google\.com|colab\.google\.com)\//i.test(String(url || '').trim());
}

function _briefActionClick(actionType, arg) {
    if (actionType === 'chat') {
        if (window.chatUI && typeof window.chatUI.show === 'function') window.chatUI.show();
        else {
            const btn = document.getElementById('launch-chat-btn');
            if (btn) btn.click();
        }
    } else if (actionType === 'plan' && arg) {
        openExecutionPlanModal(arg);
    } else if (actionType === 'details' && arg) {
        openStockDetails(arg);
    } else if (actionType === 'discovery') {
        if (Array.isArray(_lastQuantScoutCandidates) && _lastQuantScoutCandidates.length > 0 && typeof openScoutRankingsModal === 'function') {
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
    renderUniverseCatalysts();
    const st = state && typeof state === 'object' ? state : (_lastRenderState || {});
    const data = analytics && typeof analytics === 'object' ? analytics : (_lastQuantAnalytics || {});
    _lastBriefState = st;
    _lastBriefAnalytics = data;
    const tickers = Array.isArray(st.tickers) ? st.tickers : [];
    const positions = Array.isArray(data.positions) ? data.positions : [];
    const heldSet = new Set(positions.map((p) => String(p.ticker || '').toUpperCase()).filter(Boolean));
    const items = [];

    // 1. Global Risk Vetoes
    const vetoes = Array.isArray(data.global_vetoes) ? data.global_vetoes : [];
    vetoes.slice(0, 2).forEach((v) => {
        const msg = _escAlertHtml(_stripRuleIds(v.reason || _friendlyEnum(v.action) || 'Market risk guard is active — review stops before adding risk.'));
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

    // 2. Tier-1 Macro Calendar Shield
    const macroCal = data.macro_calendar && typeof data.macro_calendar === 'object' ? data.macro_calendar : null;
    if (macroCal && macroCal.shield_active && macroCal.next_event) {
        const ne = macroCal.next_event;
        const evName = _escAlertHtml(ne.name || 'Major Economic Release');
        const hrsTxt = ne.hours_away != null ? ` in ${Number(ne.hours_away).toFixed(0)}h` : '';
        items.push({
            rank: 2,
            severity: 'severity-warn',
            title: `Macro protection (${evName}${hrsTxt})`,
            desc: 'Major news window ahead — trailing stops tighten automatically by 50% to protect gains.',
            btnLabel: 'Inspect macro',
            action: 'chat',
            arg: '',
        });
    }

    // 2b. Advisory Multi-Asset HMM Regime Early Warning (ranked advisory after hard vetoes/filings/rotation)
    const hmm = data.colab_regime_hmm && typeof data.colab_regime_hmm === 'object' ? data.colab_regime_hmm : null;
    if (hmm && hmm.loaded && hmm.stress_early_warning) {
        const stLbl = _escAlertHtml(String(hmm.current_state || '').replace(/_/g, ' '));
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
        const top = riskSyms.sort((a, b) => b.score - a.score)[0];
        const safeSym = _escAlertHtml(top.sym);
        items.push({
            rank: 3,
            severity: 'severity-warn',
            title: `Filing Risk Notice (${safeSym})`,
            desc: `${riskSyms.length} stock(s) show dilution or financing filing risk. Review filings before sizing up.`,
            btnLabel: `Review ${safeSym}`,
            action: heldSet.has(top.sym) ? 'plan' : 'details',
            arg: safeSym,
        });
    }

    // 3.5 Sector Rotation Early Warning (advisory only)
    const rot = _lastSectorRotationStatus && typeof _lastSectorRotationStatus === 'object' ? _lastSectorRotationStatus : null;
    if (rot && rot.available) {
        const heldRotWarnings = Array.isArray(rot.held_outflow_warnings) ? rot.held_outflow_warnings : [];
        if (heldRotWarnings.length > 0) {
            const topW = heldRotWarnings[0];
            const safeSec = _escAlertHtml(String(topW.sector || topW.etf || 'Sector'));
            const safeSyms = _escAlertHtml((topW.tickers || []).join(', '));
            items.push({
                rank: 3.5,
                severity: 'severity-warn',
                title: `Sector outflow warning (${safeSec})`,
                desc: `${safeSec} (${_escAlertHtml(topW.etf || '')}) is ${_fmtSignedPct(topW.rs_5d_pct, 1)} vs SPY (5D, strength ${Number(topW.strength_score || 0)}) — affects held ${safeSyms}.`,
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
        const safeSym = _escAlertHtml(String(peakHeld.ticker).toUpperCase());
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
            desc: `${_escAlertHtml(summarySyms)} — review scale-out limits or trailing protection.`,
            btnLabel: `Exit plan (${_escAlertHtml(leadSym)})`,
            action: 'plan',
            arg: leadSym,
        });
    }

    // 5. Stock Finder Ideas Ready
    if (Array.isArray(_lastQuantScoutCandidates) && _lastQuantScoutCandidates.length > 0) {
        const topCand = _lastQuantScoutCandidates[0];
        const topSym = _escAlertHtml(String(topCand.ticker || '').toUpperCase());
        const topScore = Number.isFinite(Number(topCand.composite_score)) ? Number(topCand.composite_score).toFixed(0) : '—';
        items.push({
            rank: 5,
            severity: 'severity-opportunity',
            title: `${_lastQuantScoutCandidates.length} stock ideas ready (${topSym} · ${topScore})`,
            desc: 'Broad 500+ stock screen found low-correlation setups you can promote directly to your Watchlist.',
            btnLabel: 'Inspect ideas',
            action: 'discovery',
            arg: '',
        });
    }

    // 6. Colab Setup Notice (only if setup is needed and nothing critical took all 4 slots)
    const tr = _lastColabStatus && _lastColabStatus.transport ? _lastColabStatus.transport : null;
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
                <span>${it.desc}</span>
            </div>
            <button type="button" class="brief-action-btn" data-brief-action="${_escAlertHtml(it.action)}" data-brief-arg="${_escAlertHtml(it.arg)}">${_escAlertHtml(it.btnLabel)}</button>
        </div>
    `).join('') + overflowHtml;
}
window.renderActionBrief = renderActionBrief;
document.addEventListener('click', (ev) => {
    const briefBtn = ev.target && ev.target.closest ? ev.target.closest('#action-brief-list button[data-brief-action]') : null;
    if (!briefBtn) return;
    _briefActionClick(briefBtn.getAttribute('data-brief-action') || '', briefBtn.getAttribute('data-brief-arg') || '');
});

// Opens Opportunities on the Stock Finder tab, where the cloud Stock Finder's ideas are listed.
function showStockIdeas() {
    if (typeof setWorkspaceView === 'function') setWorkspaceView('opportunities');
    const tab = document.querySelector('#scout-content [data-panel-tab="scout-quant"]');
    if (tab && tab.getAttribute('aria-selected') !== 'true') tab.click();
    const target = document.getElementById('scout-content');
    if (target && typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'start' });
}
window.showStockIdeas = showStockIdeas;
document.addEventListener('click', (ev) => {
    const link = ev.target && ev.target.closest ? ev.target.closest('[data-show-stock-ideas]') : null;
    if (!link) return;
    ev.preventDefault();
    showStockIdeas();
});

// Research card line: how many Stock Finder ideas are ready, linking to them.
function renderStockIdeasLink() {
    const el = document.getElementById('colab-scout-results-link');
    if (!el) return;
    const n = Array.isArray(_lastQuantScoutCandidates) ? _lastQuantScoutCandidates.length : 0;
    if (!n) {
        el.hidden = true;
        el.innerHTML = '';
        return;
    }
    const meta = _lastQuantScoutMeta || {};
    const when = meta.generated_at_utc ? ` · ${_escAlertHtml(String(meta.generated_at_utc).replace('T', ' ').replace(/:\d{2}Z$/, ' UTC'))}` : '';
    el.hidden = false;
    _setClass(el, 'is-stale', Boolean(meta.stale));
    _setClass(el, 'is-fresh', !meta.stale);
    el.innerHTML = `Stock Finder: ${n} stock idea${n === 1 ? '' : 's'} ready${when}${meta.stale ? ' (stale)' : ''} `
        + '<button type="button" class="colab-scout-results-btn" data-show-stock-ideas="1">Show in Opportunities →</button>';
}

async function fetchQuantScoutCandidates() {
    const staleEl = document.getElementById('colab-scout-stale-note');
    try {
        const res = await fetch(`${API_BASE}/colab/artifacts/quant_scout`);
        if (!res.ok) return;
        const payload = await res.json();
        const data = payload && payload.data;
        const cands = data && Array.isArray(data.candidates) ? data.candidates : [];
        _lastQuantScoutCandidates = cands;
        _setNavBadge('opportunities', cands.length, `${cands.length} stock idea${cands.length === 1 ? '' : 's'} ready`);
        _lastQuantScoutMeta = {
            universe_size: Number((data && data.universe_size) || 0),
            generated_at_utc: (data && data.generated_at_utc) || null,
            notes: String((data && data.notes) || ''),
            stale: Boolean(payload.freshness && payload.freshness.stale),
        };
        renderStockIdeasLink();
        renderActionBrief(_lastRenderState, _lastQuantAnalytics);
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
    return `<div class="digest-line">${_sentimentPillHtml(sent)} <span>${_escAlertHtml(text)}</span></div>`;
}

async function fetchNewsDigest() {
    try {
        const res = await fetch(`${API_BASE}/colab/artifacts/news_digest`);
        if (!res.ok) return;
        const payload = await res.json();
        if (!payload || !payload.data || typeof payload.data !== 'object') return;
        _lastNewsDigest = { ...payload.data, _stale: Boolean(payload.freshness && payload.freshness.stale) };
        renderScoutRankingsModal();
        renderUniverseCatalysts();
    } catch (_) {}
}

function renderNewsDigestMeta(status) {
    const el = document.getElementById('colab-news-digest-meta');
    if (!el) return;
    if (!status || !status.loaded) {
        el.textContent = 'News digest: not run yet';
        el.className = 'colab-digest-meta';
        return;
    }
    const fr = status.freshness || {};
    const age = Number.isFinite(Number(fr.age_hours)) && fr.age_hours !== null ? `${Number(fr.age_hours).toFixed(1)}h ago` : 'age unknown';
    const model = (_lastNewsDigest && _lastNewsDigest.model_used) || '';
    el.textContent = `News digest: ${fr.stale ? 'Stale' : 'Fresh'} · ${age} · ${Number(status.item_count || 0)} tickers${model ? ` · ${model}` : ''}`;
    el.className = `colab-digest-meta ${fr.stale ? 'is-stale' : 'is-fresh'}`;
}

function renderUniverseCatalysts() {
    const box = document.getElementById('universe-catalysts');
    const list = document.getElementById('universe-catalysts-list');
    const meta = document.getElementById('universe-catalysts-meta');
    if (!box || !list) return;
    const tickers = _lastNewsDigest && _lastNewsDigest.tickers ? _lastNewsDigest.tickers : null;
    if (!tickers) { box.hidden = true; return; }
    const positions = (_lastQuantAnalytics && Array.isArray(_lastQuantAnalytics.positions)) ? _lastQuantAnalytics.positions : [];
    const held = new Set(positions.map((p) => String(p.ticker || '').toUpperCase()).filter(Boolean));
    const focus = new Set([...held, ...(_currentWatchlistSet || [])]);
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
        meta.textContent = `${_lastNewsDigest._stale ? 'Stale · ' : ''}${gen}`;
    }
    list.innerHTML = rows.map(({ sym, e }) => {
        const cat = Object.prototype.hasOwnProperty.call(NEWS_CATALYST_LABELS, e.catalyst_type) ? NEWS_CATALYST_LABELS[e.catalyst_type] : '';
        const tone = e.earnings_call_tone && e.earnings_call_tone !== 'n/a' ? `Earnings tone: ${_escAlertHtml(e.earnings_call_tone)}` : '';
        const tags = [cat, tone].filter(Boolean).join(' · ');
        return `<div class="uc-row"><strong class="uc-sym">${_escAlertHtml(sym)}</strong>${_sentimentPillHtml(e.sentiment_score != null ? e.sentiment_score : e.finbert_sentiment)}<span class="uc-text">${_escAlertHtml(e.one_line_summary || e.top_headline)}${tags ? ` <em class="uc-tags">${tags}</em>` : ''}</span></div>`;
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
            .concat(sortedSectors.map((s) => `<option value="${_escAlertHtml(s)}">${_escAlertHtml(s)} (${counts[s]})</option>`));
        if (prevVal !== 'ALL' && !sortedSectors.includes(prevVal)) {
            optsHtml.push(`<option value="${_escAlertHtml(prevVal)}">${_escAlertHtml(prevVal)} (0)</option>`);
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
        const sym = _escAlertHtml(String(c.ticker || '').toUpperCase());
        const sec = _escAlertHtml(String(c.sector || 'Other'));
        const score = Number.isFinite(Number(c.composite_score)) ? Number(c.composite_score).toFixed(1) : '—';
        const rs1m = fmtPct(c.rs_1m_pct);
        const rs3m = fmtPct(c.rs_3m_pct);
        const rs6m = fmtPct(c.rs_6m_pct);
        const rsi = Number.isFinite(Number(c.rsi_14)) ? Number(c.rsi_14).toFixed(0) : '—';
        const corr = Number.isFinite(Number(c.corr_to_portfolio)) ? Number(c.corr_to_portfolio).toFixed(2) : '—';
        const pead = Number.isFinite(Number(c.pead_score)) ? Number(c.pead_score).toFixed(1) : '—';
        const regime = _escAlertHtml(String(c.vol_regime || '—'));
        const adv = Number.isFinite(Number(c.adv_usd_m)) ? `$${Number(c.adv_usd_m).toFixed(0)}M` : '—';
        const cluster = _escAlertHtml(String(c.cluster_label || '—'));
        const rationale = _escAlertHtml(String(c.rationale || 'No Colab notes recorded.'));
        const rawSym = String(c.ticker || '').toUpperCase();
        const isWatched = _currentWatchlistSet.has(rawSym);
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
    _openWorkspace('opportunities', 'scout-content', 'scout-quant');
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
        const wlRes = await fetch(`${API_BASE}/watchlist`);
        if (!wlRes.ok) throw new Error(`Failed to load watchlist (HTTP ${wlRes.status})`);
        const wlData = await wlRes.json();
        const rawList = Array.isArray(wlData) ? wlData : (Array.isArray(wlData.watchlist) ? wlData.watchlist : []);
        const current = rawList.map((t) => String(t).trim().toUpperCase()).filter(Boolean);
        if (!current.includes(sym)) current.push(sym);
        const saveRes = await fetch(`${API_BASE}/watchlist`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(current),
        });
        const saveData = await saveRes.json().catch(() => ({}));
        if (!saveRes.ok) throw new Error(saveData.detail || `HTTP ${saveRes.status}`);
        _currentWatchlistSet.add(sym);
        if (typeof renderWatchlist === 'function') renderWatchlist(current);
        else renderScoutRankingsModal();
        _setColabJobStatus(statusEls, `Added ${sym} to your Watchlist.`, 'status-message inline-feedback active text-green');
    } catch (err) {
        if (btnEl) btnEl.disabled = false;
        _setColabJobStatus(statusEls, err.message || `Failed to add ${sym}.`, 'status-message inline-feedback active text-red');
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
        _setClass(banner, 'hidden', !showBanner);
        _setClass(banner, 'is-failed', pipeState === 'failed');
        _setClass(banner, 'is-partial', pipeState === 'partial');
    }
    if (stepEl) stepEl.textContent = pipe.step_label || 'Ready';
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (fillEl) {
        fillEl.style.width = `${pct}%`;
        _setClass(fillEl, 'is-failed', pipeState === 'failed');
        _setClass(fillEl, 'is-partial', pipeState === 'partial');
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
            errDetailEl.textContent = firstErr;
            errDetailEl.style.display = 'block';
        } else {
            errDetailEl.textContent = '';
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
                const lbl = _escAlertHtml(j.label || labels[k] || k);
                const errTip = j.error ? ` title="${_escAlertHtml(String(j.error))}"` : '';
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
        const res = await fetch(`${API_BASE}/colab/status`);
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
        renderActionBrief(_lastRenderState, _lastQuantAnalytics);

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

function renderColabCardBadges(artifacts) {
    const map = artifacts || {};
    const keys = ['vol_surface', 'sec_nlp', 'tail_risk', 'regime_hmm', 'quant_scout', 'backtest_evidence', 'news_digest'];
    keys.forEach((key) => {
        const st = map[key] || null;
        const pill = document.getElementById(`colab-status-${key}`);
        if (pill) {
            if (!st || !st.loaded) {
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
                const ageTxt = st.freshness && st.freshness.age_hours != null
                    ? `${Number(st.freshness.age_hours).toFixed(1)}h ago`
                    : 'cached';
                if (key === 'vol_surface') meta.textContent = `${cnt} ticker vol surfaces cached (${ageTxt}).`;
                else if (key === 'sec_nlp') meta.textContent = `${cnt} held/watched ticker filing scans (${ageTxt}).`;
                else if (key === 'quant_scout') meta.textContent = `${cnt} ranked candidates scanned (${ageTxt}).`;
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
        const res = await fetch(`${API_BASE}/colab/schedule`, {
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
                : 'Session auto-schedule disabled.',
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
        const parts = [
            fullPayload.universe_count ? `${fullPayload.universe_count} tickers` : '',
            fullPayload.folds ? `${fullPayload.folds} stitched OOS folds` : '',
            holdoutDays ? `untouched modal holdout ${holdoutDays}d` : '',
            sv.grid_size ? `${sv.grid_size} combos` : '',
            sv.device_used ? String(sv.device_used) : '',
        ].filter(Boolean);
        metaEl.textContent = parts.join(' · ');
    }
    kpisEl.textContent = '';
    const ci = Array.isArray(sv.bootstrap_sharpe_ci95) && sv.bootstrap_sharpe_ci95.length === 2
        ? `[${Number(sv.bootstrap_sharpe_ci95[0]).toFixed(2)}, ${Number(sv.bootstrap_sharpe_ci95[1]).toFixed(2)}]`
        : '—';
    const dsrObsTxt = Number.isFinite(Number(sv.oos_observations)) ? ` (n=${Number(sv.oos_observations)})` : '';
    const deltas = Array.isArray(fullPayload.proposed_rule_deltas) ? fullPayload.proposed_rule_deltas : [];
    const gateLabel = gate
        ? (gate.eligible ? 'ELIGIBLE' : 'SUPPRESSED')
        : (deltas.length > 0 ? 'ELIGIBLE' : 'SUPPRESSED');
    const kpis = [
        ['Stitched OOS Sharpe', `${Number(base.sharpe_ratio || 0).toFixed(2)} → ${Number(cand.sharpe_ratio || 0).toFixed(2)}`],
        ...(modalEval && modalEval.baseline_metrics && modalEval.modal_metrics
            ? [['Modal Holdout Sharpe', `${Number(modalEval.baseline_metrics.sharpe_ratio || 0).toFixed(2)} → ${Number(modalEval.modal_metrics.sharpe_ratio || 0).toFixed(2)}`]]
            : []),
        ['Stability', `${(Number(fullPayload.stability_score || 0) * 100).toFixed(0)}%`],
        ['Deflated Sharpe', Number.isFinite(Number(sv.deflated_sharpe_prob)) ? `${(Number(sv.deflated_sharpe_prob) * 100).toFixed(0)}%${dsrObsTxt}` : '—'],
        ['Bootstrap p / CI', Number.isFinite(Number(sv.bootstrap_p_value)) ? `p=${Number(sv.bootstrap_p_value).toFixed(2)} · ${ci}` : '—'],
        ['Proposal Gate', gateLabel],
    ];
    kpis.forEach(([label, val]) => {
        const box = document.createElement('div');
        box.className = 'colab-tail-risk-kpi';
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
        note.textContent = `Proposed rule tweaks: None (Proposal Gate: ${gateLabel} — ${reasons}).`;
        deltasEl.appendChild(note);
    } else {
        deltas.forEach((d) => {
            const row = document.createElement('div');
            row.className = 'colab-wf-delta-row';
            row.textContent = `${d.rule_id || 'RULE'} · ${d.parameter}: ${d.current_value} → ${d.proposed_value} — ${d.rationale || ''}`;
            deltasEl.appendChild(row);
        });
    }
    card.hidden = false;
}

async function fetchWalkForwardArtifactAndShow() {
    try {
        const wfRes = await fetch(`${API_BASE}/colab/artifacts/backtest_evidence`);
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
        el.textContent = `Strategy backtest (T4): Stitched Sharpe ${bSr} → ${cSr}${modalTxt}${gridTxt}${dsrTxt}${pTxt}${gateTxt}`;
        el.className = 'colab-digest-meta is-fresh';
        return;
    }
    if (!statusObj || !statusObj.loaded) {
        el.textContent = 'Strategy backtest (T4): not run yet';
        el.className = 'colab-digest-meta';
        return;
    }
    const fresh = statusObj.freshness && statusObj.freshness.fresh;
    const age = statusObj.freshness && statusObj.freshness.age_hours != null
        ? `${Number(statusObj.freshness.age_hours).toFixed(1)}h ago`
        : 'cached';
    const deltas = Number(statusObj.item_count || 0);
    el.textContent = `Strategy backtest (T4): ${deltas} rule delta${deltas === 1 ? '' : 's'} (${age})`;
    el.className = `colab-digest-meta ${fresh ? 'is-fresh' : 'is-stale'}`;
}

async function fetchRegimeHmmArtifact() {
    try {
        const res = await fetch(`${API_BASE}/colab/artifacts/regime_hmm`);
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
    if (!data || !data.current_state || !data.state_probs) {
        card.hidden = true;
        return;
    }
    const curLabel = String(data.current_state).replace(/_/g, ' ');
    const pStress = Number(data.p_stress_or_crisis_5d_pct || 0);
    const pShift = Number(data.p_regime_shift_5d_pct || 0);
    const avgCorr = Number(data.avg_corr_20d || 0);
    const corrZ = Number(data.corr_zscore || 0);
    if (cardSummary) {
        const spike = data.correlation_spike_warning ? ' · Corr Spike!' : '';
        cardSummary.textContent = `${curLabel} · 5d Stress ${pStress.toFixed(0)}% · Corr ${avgCorr.toFixed(2)} (z=${corrZ.toFixed(1)})${spike}`;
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
        const res = await fetch(`${API_BASE}/colab/artifacts/tail_risk`);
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
        cardSummary.textContent = `5d 99% CVaR ${Number(p.cvar_99_5d_pct || 0).toFixed(1)}% · VIX>30 Stress ${Number(p.stress_vix30_cvar_99_5d_pct || 0).toFixed(1)}%`;
    }
    if (metaEl) {
        const pathsStr = data.n_paths ? `${Number(data.n_paths).toLocaleString()} paths` : '';
        const devStr = data.device_used ? String(data.device_used) : '';
        const dfStr = Number.isFinite(Number(p.effective_df)) ? `df=${Number(p.effective_df).toFixed(1)}` : '';
        metaEl.textContent = [pathsStr, devStr, dfStr].filter(Boolean).join(' · ');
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

function _setColabJobStatus(statusEls, text, className) {
    statusEls.forEach((el) => {
        if (!el) return;
        el.textContent = text || '';
        if (className) {
            el.className = className;
        } else {
            _setClass(el, 'active', Boolean(text));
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
        const res = await fetch(`${API_BASE}/colab/jobs/run_all`, {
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
        _setColabJobStatus(statusEls, data.step_label || 'Cloud research pipeline started…', cls);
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
        const res = await fetch(`${API_BASE}/colab/jobs/${encodeURIComponent(jobType)}`, {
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
                    const pRes = await fetch(`${API_BASE}/colab/jobs/${encodeURIComponent(jobId)}`);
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
                        _setColabJobStatus(statusEls, pData.error || `${jobType} failed.`, 'status-message inline-feedback active text-red');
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
            showFeedback(dColabCopySetupBtn, '✅ Copied', 'Copied setup command. Restart app after installing uv.', false, statusEl);
        } catch (_) {
            showFeedback(dColabCopySetupBtn, 'ℹ️ Cmd Shown', `Run in terminal: ${cmdText}`, false, statusEl);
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
if (dColabViewWfBtn) dColabViewWfBtn.addEventListener('click', () => fetchWalkForwardArtifactAndShow());
const dColabOpenOppsBtn = document.getElementById('colab-open-opportunities-btn');
if (dColabOpenOppsBtn) {
    dColabOpenOppsBtn.addEventListener('click', () => {
        if (typeof setActiveView === 'function') setActiveView('opportunities');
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

// Google Drive sync disabled in this repo




// ─── Stock details (opens from a table row or ticker; charts live in Quant Terminal) ───

const dChartModalOverlay = document.getElementById('chart-modal-overlay');
const dChartModalClose   = document.getElementById('chart-modal-close');
const dChartModalTicker  = document.getElementById('chart-modal-ticker');

if (dChartModalClose) {
    dChartModalClose.addEventListener('click', closeStockDetails);
}
if (dChartModalOverlay) {
    dChartModalOverlay.addEventListener('click', (e) => {
        if (e.target === dChartModalOverlay) closeStockDetails();
    });
}
// ESC closes it too
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && dChartModalOverlay && dChartModalOverlay.classList.contains('active')) {
        closeStockDetails();
    }
});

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
    const gex = row ? _displayGexFor(row).value : null;
    const sig = _plainSignalFor(row || {});
    const signed = (v, d = 2) => (v === null ? '—' : `${v > 0 ? '▲ +' : v < 0 ? '▼ ' : ''}${v.toFixed(d)}%`);
    const metric = (label, value, hint, cls = '') =>
        `<div class="inspector-metric" title="${_escAlertHtml(hint)}"><dt>${label}</dt><dd class="${cls}">${value}</dd></div>`;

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
        metric('Dealer (GEX)', gex === null ? '—' : `${gex > 0 ? '+' : ''}${Math.abs(gex) < 0.001 && gex !== 0 ? gex.toFixed(4) : gex.toFixed(3)}`,
            'Options dealer gamma: positive tends to calm swings, negative tends to amplify them'),
        metric('Signal', `${_escAlertHtml(sig.text)}${score === null ? '' : ` <span class="inspector-sub">${score > 0 ? '+' : ''}${score}</span>`}`,
            'GEM combined setup score (−6 to +6)'),
    ].join('');

    const safeSym = _escAlertHtml(sym);
    const secInfo = _lastQuantAnalytics && _lastQuantAnalytics.colab_sec_nlp && _lastQuantAnalytics.colab_sec_nlp.tickers
        ? _lastQuantAnalytics.colab_sec_nlp.tickers[sym] : null;
    const aiRead = _aiFilingRead(secInfo);
    const aiNote = aiRead
        ? `<p class="inspector-ai-note${aiRead.disagree ? ' disagree' : ''}" title="${_escAlertHtml(aiRead.text)}">`
            + `<strong>AI filing read (advisory):</strong> ${_escAlertHtml(aiRead.summary)}`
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
    const safeSym = _escAlertHtml(sym);
    if (!rhythm || typeof rhythm !== 'object') {
        return '<span class="inspector-sub">Half-hour rhythm: unavailable.</span>';
    }
    const sessions = Number(rhythm.sessions || 0);
    const minSessions = Number(rhythm.min_sessions || 30);
    const tip = `Average move in each half-hour of the regular session over the last ${sessions} trading days. `
        + `A time slot is named only if it moved the same way consistently enough to pass a strict test (|t| ≥ ${Number(rhythm.t_threshold || 2.9)} across all 13 slots). `
        + 'Includes whole-market moves; a pattern can stop working.';
    if (!rhythm.enough_history) {
        return `<span title="${_escAlertHtml(tip)}"><strong>Half-hour rhythm:</strong> not enough history yet (${sessions} of ${minSessions} days).</span>`;
    }
    const consistent = Array.isArray(rhythm.consistent_slots) ? rhythm.consistent_slots : [];
    if (!consistent.length) {
        return `<span title="${_escAlertHtml(tip)}"><strong>Half-hour rhythm (${sessions}d):</strong> no reliable time-of-day pattern for ${safeSym}. `
            + 'Moves at set times (e.g. 10:00 or 11:30) are not consistent enough to plan around.</span>';
    }
    const parts = consistent.map((x) => {
        const avg = Number(x.avg_return_pct || 0);
        const dir = avg < 0 ? 'fall' : 'rise';
        const share = avg < 0 ? Number(x.pct_down_days || 0) : 100 - Number(x.pct_down_days || 0);
        return `tends to ${dir} ${_escAlertHtml(String(x.slot || '').replace('-', '–'))} ET `
            + `(avg ${avg > 0 ? '+' : ''}${avg.toFixed(2)}%, ${share.toFixed(0)}% of days)`;
    });
    return `<span title="${_escAlertHtml(tip)}"><strong>Half-hour rhythm (${sessions}d):</strong> ${safeSym} ${parts.join('; ')}.</span>`;
}

async function _loadInspectorRhythm(sym) {
    const key = String(sym || '').toUpperCase();
    if (!key) return;
    const hit = _rhythmCache[key];
    if (hit && (Date.now() - hit.at) < _RHYTHM_TTL_MS) return;
    let rhythm = null;
    try {
        const res = await fetch(`${API_BASE}/analytics/peak/${encodeURIComponent(key)}`);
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

// Filing-risk review row in the Stock Inspector: dismiss an out-of-context flag (reason required) or restore it.
function _filingRiskInspectorHtml(sym, info) {
    if (!info || typeof info !== 'object') return '';
    const safeSym = _escAlertHtml(sym);
    const score = Number(info.dilution_risk_score || 0);
    const dismissal = info.owner_dismissal && typeof info.owner_dismissal === 'object' ? info.owner_dismissal : null;
    const snippets = Array.isArray(info.evidence_snippets) ? info.evidence_snippets.slice(0, 2) : [];
    const evidence = snippets.length
        ? `<span class="inspector-sub">Evidence: ${snippets.map((x) => _escAlertHtml(String(x))).join(' · ')}</span>`
        : '';
    if (dismissal) {
        return `<p class="inspector-filing-note is-dismissed"><strong>Filing risk ${score.toFixed(0)} — dismissed by you:</strong> `
            + `${_escAlertHtml(String(dismissal.reason || ''))} `
            + `<button type="button" class="chart-copy-btn" data-inspector-action="filing-restore" data-ticker="${safeSym}"`
            + ` title="Show this filing risk again">↺ Restore</button></p>`;
    }
    if (score < 30 && !info.offering_overhang_flag && !info.going_concern_flag) return '';
    return `<p class="inspector-filing-note"><strong>Filing risk ${score.toFixed(0)}/100.</strong> ${evidence} `
        + `<button type="button" class="chart-copy-btn" data-inspector-action="filing-dismiss" data-ticker="${safeSym}"`
        + ` title="Hide this flag if it is out of context (e.g. a completed acquisition). It stays dismissed across re-scans of the same filings and returns automatically when a new SEC filing appears.">✕ Dismiss</button></p>`;
}

async function _filingRiskDismissAction(action, ticker) {
    const url = `${API_BASE}/sec_risk/${encodeURIComponent(ticker)}/dismiss`;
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
        const aRes = await fetch(`${API_BASE}/analytics`);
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

if (!window._gemInspectorBound) {
    window._gemInspectorBound = true;
    document.addEventListener('click', (e) => {
        const btn = e.target && e.target.closest ? e.target.closest('[data-inspector-action]') : null;
        if (!btn) return;
        _chartInspectorAction(btn.getAttribute('data-inspector-action'), btn.getAttribute('data-ticker'));
    });
}

function openStockDetails(symbol) {
    if (!dChartModalOverlay) return;
    _renderChartInspector(symbol);
    dChartModalTicker.textContent = symbol;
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
    openModal(dChartModalOverlay);
}

function closeStockDetails() {
    _chartInspectorSym = '';
    closeModal(dChartModalOverlay);
}

/**
 * Render and capture up-to-date TradingView 1m candlestick charts for target tickers offscreen.
 * If targetTickers is not specified, it automatically resolves:
 * 1. All active portfolio tickers
 * 2. SPY benchmark
 * 3. Active watchlist tickers (top 5)
 * Streams all captured base64 PNGs to /api/save_chart_screenshots in one payload.
 */
async function captureTargetChartScreenshots(targetTickers = null) {
    // Chart PNG capture is disabled; intraday structure is provided via lightweight 1m text telemetry when requested.
    return;
}

window.captureTargetChartScreenshots = captureTargetChartScreenshots;
