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

// Escape to close the Indices modal (Execution Ticket & Stock Details own their own Escape handlers)
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        const execOverlay = document.getElementById('execution-plan-modal-overlay');
        if (execOverlay && execOverlay.classList.contains('active')) return;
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

// Shared HTML escaper (Alerts/Sentinel/News Monitor live in static/alerts_monitor.js)
function _escAlertHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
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

// Sector Rotation & Early-Warning Monitor lives in static/sector_rotation.js (loaded after app.js).
function _getSectorRotationStatus() {
    return (typeof _lastSectorRotationStatus !== 'undefined' && _lastSectorRotationStatus && typeof _lastSectorRotationStatus === 'object')
        ? _lastSectorRotationStatus
        : null;
}

// Portfolio Positions, Command/KPI Strips & Quant Health live in static/positions_analytics.js;
// Execution & Risk Ticket modal lives in static/execution_ticket.js.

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
                const count = done && done.artifact_summary ? done.artifact_summary.item_count : _getQuantScoutCandidates().length;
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

// Action Brief (Research Digest, Stock Finder & Cloud Research live in static/research_digest.js)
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
    const rot = _getSectorRotationStatus();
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
    const scoutCandidates = _getQuantScoutCandidates();
    if (scoutCandidates.length > 0) {
        const topCand = scoutCandidates[0];
        const topSym = _escAlertHtml(String(topCand.ticker || '').toUpperCase());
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

// Google Drive sync disabled in this repo




// Stock Details & Stock Inspector modal live in static/stock_inspector.js.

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
