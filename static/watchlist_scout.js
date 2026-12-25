// Watchlist Manager, Sector Discovery & Scout Runner: single owner of the Watchlist UI/CRUD,
// Sector Discovery category toggles/config, and Colab/local Scout execution.
// Loaded after portfolio.js and before app.js so all functions and lexical bindings
// (_currentWatchlistSet, _lastWatchlistItems) are defined before app.js init().
//
// Uses from app.js / research_digest.js, only inside runtime functions:
// _escAlertHtml, getWatchlistStatusEl, showFeedback, pollData, latestTickersMap,
// renderScoutRankingsModal, fetchQuantScoutCandidates, openScoutRankingsModal,
// _getQuantScoutCandidates.

const API_BASE_WATCHLIST = '/api';

function _wsEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

const dWatchlistContainer = document.getElementById('watchlist-manager-container');
const dAddWatchlistTicker = document.getElementById('add-watchlist-ticker');
const dAddToWatchlistBtn = document.getElementById('add-to-watchlist-btn');
const dScoutContainer = document.getElementById('scout-categories-container');
const dRunAiScoutBtn = document.getElementById('run-ai-scout-btn');
const dAiScoutLimitSelect = document.getElementById('scout-limit-select');
const dAiScoutMaxRsiSelect = document.getElementById('scout-max-rsi-select');
const dAiScoutStatus = document.getElementById('ai-scout-status');

// Watchlist Logic
let _currentWatchlistSet = new Set();
let _lastWatchlistItems = null;

async function fetchWatchlist() {
    if (document.activeElement === dAddWatchlistTicker) return;
    try {
        const res = await fetch(`${API_BASE_WATCHLIST}/watchlist`);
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
        const safeTicker = _wsEscHtml(ticker);
        const q = symUpper ? tickerMap[symUpper] : null;
        const px = q && Number(q.price);
        const chg = q && q.session_change_pct !== null && q.session_change_pct !== undefined ? Number(q.session_change_pct) : null;
        const pxHtml = Number.isFinite(px) && px > 0
            ? `<span class="watch-tag-price">$${px.toFixed(2)}</span>`
            : '<span class="watch-tag-price text-muted">—</span>';
        const dirGlyph = Number.isFinite(chg) ? (chg > 0 ? '▲ ' : (chg < 0 ? '▼ ' : '')) : '';
        const chgHtml = Number.isFinite(chg)
            ? `<span class="watch-tag-chg ${chg >= 0 ? 'text-green' : 'text-red'}">${dirGlyph}${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</span>`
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
        const res = await fetch(`${API_BASE_WATCHLIST}/watchlist`);
        const list = await res.json();
        if (list.includes(ticker)) return;
        list.push(ticker);
        await saveWatchlist(list);
        dAddWatchlistTicker.value = '';
    } catch (e) {}
}

async function deleteFromWatchlist(index) {
    try {
        const res = await fetch(`${API_BASE_WATCHLIST}/watchlist`);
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
        const res = await fetch(`${API_BASE_WATCHLIST}/watchlist`, {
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
        const res = await fetch(`${API_BASE_WATCHLIST}/scout_categories`);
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
        const safeSector = _wsEscHtml(sector);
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
            const res = await fetch(`${API_BASE_WATCHLIST}/scout_categories`);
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
        const res = await fetch(`${API_BASE_WATCHLIST}/scout_categories`, {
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
        const res = await fetch(`${API_BASE_WATCHLIST}/scout_config`);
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
        const res = await fetch(`${API_BASE_WATCHLIST}/scout_config`, {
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

// Shared scout runner — mode: 'sectors' | 'watchlist'
async function _pollColabJobUntilDone(jobId, statusEl) {
    for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        const res = await fetch(`${API_BASE_WATCHLIST}/colab/jobs/${encodeURIComponent(jobId)}`);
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
        const res = await fetch(`${API_BASE_WATCHLIST}/ai_scout`, {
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

(function _bindWatchlistScoutDom() {
    if (dAddWatchlistTicker) {
        dAddWatchlistTicker.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') addToWatchlist();
        });
    }

    if (dAddToWatchlistBtn) dAddToWatchlistBtn.addEventListener('click', addToWatchlist);

    if (dAiScoutLimitSelect) {
        dAiScoutLimitSelect.addEventListener('change', saveScoutConfig);
    }
    if (dAiScoutMaxRsiSelect) {
        dAiScoutMaxRsiSelect.addEventListener('change', saveScoutConfig);
    }

    if (dRunAiScoutBtn) {
        dRunAiScoutBtn.addEventListener('click', () => runScout('sectors'));
    }

    const dScanWatchlistBtn = document.getElementById('scan-watchlist-btn');
    if (dScanWatchlistBtn) {
        dScanWatchlistBtn.addEventListener('click', () => runScout('watchlist'));
    }
})();

window.fetchWatchlist = fetchWatchlist;
window.renderWatchlist = renderWatchlist;
window.saveWatchlist = saveWatchlist;
window.deleteFromWatchlist = deleteFromWatchlist;
window.fetchScoutCategories = fetchScoutCategories;
window.toggleScoutCategory = toggleScoutCategory;
window.fetchScoutConfig = fetchScoutConfig;
window.runScout = runScout;

window.WatchlistScout = Object.freeze({
    getWatchlistSet: () => _currentWatchlistSet,
    getLastWatchlistItems: () => _lastWatchlistItems,
    getActiveScoutCategories: () => [...activeScoutCategories],
    fetchWatchlist,
    renderWatchlist,
    addToWatchlist,
    deleteFromWatchlist,
    saveWatchlist,
    fetchScoutCategories,
    renderScoutCategories,
    toggleScoutCategory,
    saveScoutCategories,
    fetchScoutConfig,
    saveScoutConfig,
    runScout,
});
