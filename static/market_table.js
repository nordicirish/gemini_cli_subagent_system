// Market Table, Toolbar, Sorting, Drag-Reorder & Freshness Formatters: single owner of the
// 14-column live Market Table (including GEX, rVOL, VWAP, Fib targets, freshness tags & signal
// pills), Simple/Pro view & density toggles, Metric Guide popover, column sorting, drag-to-reorder
// shared ticker order, snapshot UTC header timestamp, and focus-preserving table updates.
// Loaded after portfolio.js and before app.js so all functions and lexical bindings
// (_lastRenderTickers, _lastRenderState, _draggedRow, _inTickerOrder) are defined before app.js
// runs init() or pollData().
//
// Uses from app.js / peer modules, only inside runtime functions:
// _escAlertHtml, WORKSPACE_VIEWS, setWorkspaceView, currentMacroTickers, latestTickersMap,
// _lastQuantAnalytics, _lastPositions, renderPositionsTable, _buildSecBadgeHtml,
// _buildSecNlpBadgeHtml, prefetchSecDilutionBadges, _chartInspectorSym, _renderChartInspector,
// openExecutionPlanModal, openStockDetails, window.chatUI.

function _mtEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _mtSetClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) el.classList.add(cls);
    else el.classList.remove(cls);
}

let prevPrices = {};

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
    const tc = document.getElementById('main-data-table-container');
    const isSimple = Boolean(tc && tc.classList.contains('view-simple'));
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
    const tc = document.getElementById('main-data-table-container');
    if (tc) {
        _mtSetClass(tc, 'view-simple', mode === 'simple');
    }
    _syncFullWidthColspans();
    const simpleBtn = document.getElementById('table-view-simple-btn');
    const proBtn = document.getElementById('table-view-pro-btn');
    if (simpleBtn) {
        _mtSetClass(simpleBtn, 'active', mode === 'simple');
        simpleBtn.setAttribute('aria-pressed', mode === 'simple' ? 'true' : 'false');
    }
    if (proBtn) {
        _mtSetClass(proBtn, 'active', mode === 'pro');
        proBtn.setAttribute('aria-pressed', mode === 'pro' ? 'true' : 'false');
    }
    try {
        localStorage.setItem('gem_table_view', mode);
    } catch (_) {}
}

function _applyTableDensity(isCompact) {
    const tc = document.getElementById('main-data-table-container');
    if (tc) {
        _mtSetClass(tc, 'density-compact', Boolean(isCompact));
    }
    const densityBtn = document.getElementById('table-density-btn');
    if (densityBtn) {
        _mtSetClass(densityBtn, 'active', Boolean(isCompact));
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
        if (body && body.id === 'table-body') {  // a column sort would hide the new order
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
        // The table scrolls inside its own box, which would cut the guide off. A native popover is
        // drawn above the page instead, so it is placed by hand under its button.
        const placeGuide = () => {
            if (guidePop.hidden) return;
            const btn = guideBtn.getBoundingClientRect();
            const top = Math.max(12, Math.min(btn.bottom + 6, window.innerHeight - guidePop.offsetHeight - 12));
            const left = Math.max(16, Math.min(btn.right - guidePop.offsetWidth, window.innerWidth - guidePop.offsetWidth - 16));
            guidePop.style.top = `${top}px`;
            guidePop.style.left = `${left}px`;
        };
        const setGuideOpen = (open) => {
            const wasOpen = !guidePop.hidden;
            guidePop.hidden = !open;
            if (typeof guidePop.showPopover === 'function' && open !== wasOpen) {
                if (open) {
                    guidePop.showPopover();
                    placeGuide();
                } else {
                    guidePop.hidePopover();
                }
            }
            guideBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            _mtSetClass(guideBtn, 'active', open);
        };
        if (typeof guidePop.showPopover === 'function') {
            window.addEventListener('resize', placeGuide);
            window.addEventListener('scroll', placeGuide, { passive: true });
        }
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
                _mtSetClass(btn, 'active', active);
                btn.setAttribute('aria-pressed', active ? 'true' : 'false');
            });
            _rerenderCurrentTable();
        });
        pill._gemBound = true;
    });

    if (densityBtn && !densityBtn._gemBound) {
        densityBtn.addEventListener('click', () => {
            const tc = document.getElementById('main-data-table-container');
            const currentlyCompact = tc ? tc.classList.contains('density-compact') : false;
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
                    const todayView = document.getElementById('view-today');
                    if (todayView && todayView.hidden && typeof setWorkspaceView === 'function') {
                        setWorkspaceView('today');
                    }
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
        return { value: colab, fromColab: true, unit: '$M', vs };
    }
    return { value: liveKnown ? live : null, fromColab: false, unit: 'ratio', vs };
}

// Plain-English setup label for a row's composite score (shared by the table and the Stock
// Inspector so both always agree). RSI >= 75 wins: a strong trend that is stretched.
function _plainSignalFor(row) {
    const num = (v) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);
    const score = num(row && row.score);
    if (score === null) return { cls: 'signal-neutral', text: 'Pending' };
    const rsi = num(row && row.rsi);
    if (rsi !== null && rsi >= 75) return { cls: 'signal-warn', text: `🔥 Overheated · RSI ${Math.round(rsi)}` };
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
    const dUpdatedEl = document.getElementById('last-updated');
    if (!dUpdatedEl) return;
    const metaUtc = state && state._meta && typeof state._meta.timestamp_utc === 'string'
        ? state._meta.timestamp_utc
        : null;
    const fallbackAware = !metaUtc && state && typeof state.timestamp === 'string'
        ? state.timestamp
        : null;
    const rawIso = metaUtc || fallbackAware;
    const ms = _parseAwareIsoMs(rawIso);
    if (ms === null) {
        dUpdatedEl.textContent = 'Unavailable';
        dUpdatedEl.removeAttribute('data-snapshot-utc');
        _mtSetClass(dUpdatedEl, 'text-yellow', true);
        _mtSetClass(dUpdatedEl, 'is-stale-ts', true);
        dUpdatedEl.title = 'Backend snapshot UTC timestamp unavailable';
        return;
    }
    const ageSec = Math.max(0, (Date.now() - ms) / 1000);
    const statusUpper = String((state && state.status) || '').toUpperCase();
    const staleThresholdSec = statusUpper === 'OPEN' ? 180 : 900;
    const isStale = ageSec > staleThresholdSec;
    const ageTxt = _formatAgeShort(ageSec);
    const timeTxt = new Date(ms).toLocaleTimeString();
    dUpdatedEl.textContent = isStale ? `${timeTxt} (${ageTxt} · stale)` : `${timeTxt} (${ageTxt})`;
    dUpdatedEl.setAttribute('data-snapshot-utc', rawIso.trim());
    _mtSetClass(dUpdatedEl, 'text-yellow', Boolean(state && state.is_heavy_refresh) || isStale);
    _mtSetClass(dUpdatedEl, 'is-stale-ts', isStale);
    const parts = [`Snapshot UTC: ${rawIso.trim()}`];
    if (isStale) parts.push('Market snapshot is stale');
    if (state && state.is_heavy_refresh) parts.push('Full data refresh in progress');
    dUpdatedEl.title = parts.join(' · ');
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
        return { tagHtml: `<span class="price-freshness-tag is-invalid" title="${_mtEscHtml(title)}">invalid</span>`, title, cls: 'is-invalid' };
    }
    if (validity === 'UNAVAILABLE' || freshness === 'UNAVAILABLE') {
        return { tagHtml: row.price != null ? `<span class="price-freshness-tag is-unavailable" title="${_mtEscHtml(title)}">unavail</span>` : '', title, cls: 'is-unavailable' };
    }
    if (validity === 'STALE' || freshness === 'STALE') {
        return { tagHtml: `<span class="price-freshness-tag is-stale" title="${_mtEscHtml(title)}">stale</span>`, title, cls: 'is-stale' };
    }
    if (freshness === 'HISTORICAL') {
        return { tagHtml: `<span class="price-freshness-tag is-historical" title="${_mtEscHtml(title)}">close</span>`, title, cls: 'is-historical' };
    }
    if (freshness === 'DELAYED') {
        return { tagHtml: `<span class="price-freshness-tag is-delayed" title="${_mtEscHtml(title)}">delayed</span>`, title, cls: 'is-delayed' };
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
    const _cleanSignedZero = (v, digits) => {
        const n = Number(v);
        if (!Number.isFinite(n)) return null;
        return Object.is(n, -0) || Math.abs(n) < 0.5 * Math.pow(10, -digits) ? 0 : n;
    };
    const fmtSigned = (v, digits) => {
        if (!isNum(v)) return '—';
        const clean = _cleanSignedZero(v, digits);
        return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`;
    };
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

        const cleanGap = isNum(row.gap_percent) ? _cleanSignedZero(row.gap_percent, 2) : null;
        let gapColor = cleanGap > 0 ? 'text-green' : (cleanGap < 0 ? 'text-red' : 'text-white');
        let rsiColor = 'text-white';
        if (row.rsi >= 70) rsiColor = 'text-red';
        else if (row.rsi <= 30) rsiColor = 'text-green';

        const hasScore = isNum(row.score);
        let scoreStr = !hasScore ? '—' : (row.score > 0 ? `+${row.score}` : `${row.score}`);
        const noteHtml = row.note ? `<span class="note-tag">${_mtEscHtml(row.note)}</span>` : '';
        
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

        macdHtml = `<span class="macd-tag ${macdClass}" title="${_mtEscHtml(tooltip)}">${macdLabel}</span>`;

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
            const safeFibTip = _mtEscHtml(tooltip);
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
        const planTitle = `${row._isHeld ? 'Open Execution &amp; Risk Ticket' : 'Buy-back checklist'} for ${_mtEscHtml(sym)}`;
        const heldPlanHtml = `<button type="button" class="row-plan-btn" data-plan-ticker="${_mtEscHtml(sym)}" title="${planTitle}">⚡</button>`;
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
        const safeSym = _mtEscHtml(sym);
        const plainSig = _plainSignalFor(row);
        const freshMeta = _priceFreshnessMeta(row);
        const priceTitleAttr = freshMeta.title ? ` title="${_mtEscHtml(freshMeta.title)}"` : '';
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
                    // Source-appropriate neutral band: Colab multi-expiry GEX is in $M per 1% move;
                    // live GEX is a dimensionless volume-normalized ratio.
                    const neutralBand = fromColab ? 1.0 : 0.0005;
                    if (displayGex > neutralBand) dpClass = 'dealer-long';
                    else if (displayGex < -neutralBand) dpClass = 'dealer-short';

                    const gexMeaning = displayGex > 0
                        ? 'Positive GEX: dealer hedging tends to calm price swings.'
                        : (displayGex < 0 ? 'Negative GEX: dealer hedging tends to amplify moves.' : 'Neutral dealer positioning.');
                    const unitNote = fromColab
                        ? ' Unit: $M per 1% move (Colab multi-expiry fallback — different scale from live volume-normalized ratio).'
                        : ' Unit: volume-normalized ratio (live intraday).';
                    let vsTitleAttr = ` title="${gexMeaning}${unitNote}"`;
                    let vsTagHtml = '';
                    let gexUnitHtml = fromColab
                        ? `<span class="vol-surface-tag gex-unit-tag" title="Colab multi-expiry GEX in $M per 1% move (different unit from live ratio)">Colab $M</span>`
                        : '';
                    if (vs) {
                        const fmtOpt = (val, d = 2, suffix = '') => (val !== null && val !== undefined && val !== '' && Number.isFinite(Number(val)) ? `${Number(val).toFixed(d)}${suffix}` : '—');
                        const staleTxt = vs.stale ? ' [STALE]' : '';
                        const flipTxt = vs.gamma_flip_multi_expiry !== null && vs.gamma_flip_multi_expiry !== undefined && Number.isFinite(Number(vs.gamma_flip_multi_expiry)) ? `$${Number(vs.gamma_flip_multi_expiry).toFixed(2)}` : '—';
                        const tip = `${gexMeaning}${unitNote} Vol Surface (${vs.dealer_flow_regime || 'NEUTRAL'}${staleTxt}): Flip ${flipTxt} | Vanna ${fmtOpt(vs.vanna_exposure, 2)} | Charm ${fmtOpt(vs.charm_decay_bias, 2)} | 25d Skew ${fmtOpt(vs.svi_skew_25d, 2, '%')}`;
                        vsTitleAttr = ` title="${_mtEscHtml(tip)}"`;
                        const vannaVal = (vs.vanna_exposure !== null && vs.vanna_exposure !== undefined && vs.vanna_exposure !== '' && Number.isFinite(Number(vs.vanna_exposure))) ? Number(vs.vanna_exposure) : null;
                        // Only show a STALE badge when the cell itself is displaying the stale Colab
                        // fallback GEX; fresh live GEX keeps the stale Vol Surface note in the tooltip.
                        if (!vs.stale && vannaVal !== null) {
                            const vannaUp = vannaVal >= 0;
                            const tagLabel = vannaUp ? 'V+' : 'V-';
                            const tagTip = `Vanna flow ${vannaUp ? 'positive' : 'negative'}: how dealer hedging shifts as options volatility changes (from the Colab volatility surface)`;
                            vsTagHtml = `<span class="vol-surface-tag" title="${tagTip}">${tagLabel}</span>`;
                        } else if (vs.stale && fromColab) {
                            gexUnitHtml = `<span class="vol-surface-tag is-stale" title="Using cached Colab volatility-surface GEX in $M per 1% move (out of date)">Colab $M · STALE</span>`;
                        }
                    }

                    const gexText = fromColab
                        ? `${displayGex > 0 ? '+' : ''}${displayGex.toFixed(2)}M`
                        : ((Math.abs(displayGex) > 0 && Math.abs(displayGex) < 0.001)
                            ? displayGex.toFixed(4)
                            : displayGex.toFixed(3));
                    const tagsHtml = `${vsTagHtml}${gexUnitHtml}`;
                    return tagsHtml
                        ? `<div class="gex-cell-stack"><span class="dealer-badge ${dpClass}"${vsTitleAttr}>${gexText}${chevron}</span><span class="gex-tag-row">${tagsHtml}</span></div>`
                        : `<span class="dealer-badge ${dpClass}"${vsTitleAttr}>${gexText}${chevron}</span>`;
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
            const rawRsi = row ? row.rsi : null;
            const isOverheated = rawRsi !== null && rawRsi !== undefined && rawRsi !== '' && Number.isFinite(Number(rawRsi)) && Number(rawRsi) >= 75;
            if (scoreNum < 3 && !isOverheated) return false;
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
            if (key === 'dealer_gex') {
                // Keep live volume-normalized ratios grouped separately from Colab $M fallbacks.
                const gA = _displayGexFor(a);
                const gB = _displayGexFor(b);
                const validA = gA.value !== null && Number.isFinite(gA.value);
                const validB = gB.value !== null && Number.isFinite(gB.value);
                if (!validA && !validB) return 0;
                if (!validA) return 1;
                if (!validB) return -1;
                if (gA.fromColab !== gB.fromColab) return gA.fromColab ? 1 : -1;
                return (gA.value - gB.value) * mult;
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
    const tb = document.getElementById('table-body');
    if (!tb || _draggedRow) return;
    if (html === _lastTableBodyHtml && tb.childElementCount > 0) return;
    const active = document.activeElement;
    let restore = null;
    if (active && tb.contains(active)) {
        const row = active.closest('tr[data-ticker]');
        if (row) restore = { ticker: row.getAttribute('data-ticker'), sel: _focusKeyFor(active, row) };
    }
    tb.innerHTML = html;
    _lastTableBodyHtml = html;
    if (restore) {
        const row = [...tb.querySelectorAll('tr[data-ticker]')]
            .find((tr) => tr.getAttribute('data-ticker') === restore.ticker);
        const target = row && (restore.sel ? row.querySelector(restore.sel) : row);
        if (target && typeof target.focus === 'function') {
            try { target.focus({ preventScroll: true }); } catch (_) { target.focus(); }
        }
    }
}

(function _bindMarketTableDom() {
    const tableBody = document.getElementById('table-body');
    _initRowDragging(tableBody);
    _initRowDragging(document.getElementById('portfolio-positions-body'));

    // Enter / Space on a focused row opens that ticker's details.
    if (tableBody && !tableBody._gemRowKeysBound) {
        tableBody._gemRowKeysBound = true;
        tableBody.addEventListener('click', (e) => {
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
            if (row && tableBody.contains(row) && typeof openStockDetails === 'function') {
                openStockDetails(row.dataset.ticker);
            }
        });
        tableBody.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return;
            const row = e.target && e.target.matches && e.target.matches('tr[data-ticker]') ? e.target : null;
            if (!row) return;
            e.preventDefault();
            openStockDetails(row.getAttribute('data-ticker'));
        });
    }
})();

window.formatVol = formatVol;
window._displayGexFor = _displayGexFor;
window._plainSignalFor = _plainSignalFor;
window._renderSnapshotTimestamp = _renderSnapshotTimestamp;
window._priceFreshnessMeta = _priceFreshnessMeta;
window.renderTable = renderTable;
window._initTableToolbarAndShortcuts = _initTableToolbarAndShortcuts;
window._inTickerOrder = _inTickerOrder;

window.MarketTable = Object.freeze({
    getLastTickers: () => _lastRenderTickers,
    getLastState: () => _lastRenderState,
    getTickerOrder: () => [..._tickerOrder],
    getFilterState: () => ({ query: _tableFilterQuery, mode: _tableFilterMode }),
    getSortState: () => ({ key: _tableSortKey, dir: _tableSortDir }),
    renderTable,
    rerenderCurrentTable: _rerenderCurrentTable,
    applyTableView: _applyTableView,
    applyTableDensity: _applyTableDensity,
    initTableToolbarAndShortcuts: _initTableToolbarAndShortcuts,
    initRowDragging: _initRowDragging,
    inTickerOrder: _inTickerOrder,
    formatVol,
    displayGexFor: _displayGexFor,
    plainSignalFor: _plainSignalFor,
    renderSnapshotTimestamp: _renderSnapshotTimestamp,
    priceFreshnessMeta: _priceFreshnessMeta,
});
