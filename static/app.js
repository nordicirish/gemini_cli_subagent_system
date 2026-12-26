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

// Volatility Regime, Macro Calendar & Bond Stress pills live in static/macro_analytics.js.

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
    if (typeof placeColabProgressBanner === 'function') placeColabProgressBanner(target);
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

        const rawPx = d.price;
        const hasPx = rawPx !== null && rawPx !== undefined && rawPx !== '' && Number.isFinite(Number(rawPx));
        const pxStr = hasPx ? Number(rawPx).toFixed(2) : '—';
        const rawChg = d.session_change_pct !== null && d.session_change_pct !== undefined && d.session_change_pct !== ''
            ? d.session_change_pct
            : d.gap_percent;
        const hasChg = rawChg !== null && rawChg !== undefined && rawChg !== '' && Number.isFinite(Number(rawChg));
        const cleanChg = hasChg ? (Math.abs(Number(rawChg)) < 0.005 ? 0 : Number(rawChg)) : null;
        const changeStr = cleanChg === null ? '—' : `${cleanChg > 0 ? '+' : ''}${cleanChg.toFixed(2)}%`;
        const changeColor = cleanChg === null ? 'text-muted' : (cleanChg > 0 ? 'text-green' : (cleanChg < 0 ? 'text-red' : 'text-white'));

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
                <div class="index-price">${pxStr}</div>
                <div class="index-gap ${changeColor}">${changeStr}${trendStr}</div>
                <div class="index-details">${_escAlertHtml(detailsArr.join(' · '))}</div>
            </div>`;
    }).join('');

    dIndicesGrid.innerHTML = html;
}

// Cache previous state to flash updates
let prevGex = {};

// Market Table, Toolbar, Sorting, Drag-Reorder & Freshness live in static/market_table.js.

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
    });
}

// Session-local acknowledgements for informational macro alerts (never suppresses active global vetoes).
const _ackedInformationalMacroAlerts = new Map();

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
        if (shouldRefreshLists && (!active || (!active.classList.contains('portfolio-input') && active.id !== 'add-watchlist-ticker'))) {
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
                        const hasPrice = row.price !== null && row.price !== undefined && row.price !== '' && Number.isFinite(Number(row.price));
                        const priceText = hasPrice ? Number(row.price).toFixed(2) : '—';
                        const hasChg = row.session_change_pct !== null && row.session_change_pct !== undefined && row.session_change_pct !== '' && Number.isFinite(Number(row.session_change_pct));
                        const cleanChg = hasChg ? (Math.abs(Number(row.session_change_pct)) < 0.005 ? 0 : Number(row.session_change_pct)) : null;
                        const changeGlyph = cleanChg === null ? '' : (cleanChg > 0 ? '▲ ' : (cleanChg < 0 ? '▼ ' : ''));
                        const changeStr = cleanChg === null ? '—' : `${changeGlyph}${cleanChg > 0 ? '+' : ''}${cleanChg.toFixed(2)}%`;
                        const isInvertedRiskMacro = symUpper === '^VIX' || symUpper === '^VVIX' || symUpper === 'VIXY';
                        const changeColor = cleanChg === null
                            ? 'text-muted'
                            : (isInvertedRiskMacro
                                ? (cleanChg > 0 ? 'text-red' : (cleanChg < 0 ? 'text-green' : 'text-muted'))
                                : (cleanChg > 0 ? 'text-green' : (cleanChg < 0 ? 'text-red' : 'text-muted')));
                        const macroFresh = typeof _priceFreshnessMeta === 'function' ? _priceFreshnessMeta(row) : { tagHtml: '', title: '' };
                        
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
                            <div class="macro-card glass-panel${isMacroVeto ? ' macro-card-alert' : ''}" id="macro-card-${tickerStr.replace(/[^a-zA-Z0-9]/g, '')}"${macroFresh.title ? ` title="${_escAlertHtml(macroFresh.title)}"` : ''}>
                                ${headerHtml}
                                <div class="macro-metrics">
                                    <div class="macro-val${hasPrice ? '' : ' text-muted'}">${priceText}${macroFresh.tagHtml}</div>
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

// Watchlist, Sector Discovery & Scout Runner live in static/watchlist_scout.js.
window.setWorkspaceView = setWorkspaceView;

// Shared HTML escaper (Alerts/Sentinel/News Monitor live in static/alerts_monitor.js)
function _escAlertHtml(str) {
    return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Header Macro/Regime/Bond pills, SEC filing badges & Analytics coordinator live in static/macro_analytics.js.

// Sector Rotation & Early-Warning Monitor lives in static/sector_rotation.js (loaded after app.js).
function _getSectorRotationStatus() {
    return (typeof _lastSectorRotationStatus !== 'undefined' && _lastSectorRotationStatus && typeof _lastSectorRotationStatus === 'object')
        ? _lastSectorRotationStatus
        : null;
}

// Portfolio Positions, Command/KPI Strips & Quant Health live in static/positions_analytics.js;
// Execution & Risk Ticket modal lives in static/execution_ticket.js.

window.ackAlertEvent = ackAlertEvent;
window.deleteAlertRule = deleteAlertRule;
window.toggleAlertRule = toggleAlertRule;

initWorkspaceNav();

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

// Today's Brief & Suggested Next Steps live in static/action_brief.js.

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
