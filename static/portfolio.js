// Portfolio panel: the single owner of the portfolio manager (holdings, cash, live-FX totals,
// draft rows, degraded/stale state, saving). Loaded before app.js and modern_ui.js.
// Before this file existed, app.js and modern_ui.js each had their own fetchPortfolio /
// renderPortfolio, and modern_ui.js silently replaced app.js's copy through window.*.
//
// Uses from app.js, only inside functions that run after page load: latestTickersMap (live
// prices, updated by pollData), showFeedback (button feedback) and pollData (refresh after save).

// Attach the per-process local session token from <meta name="gem-session-token"> to same-origin
// mutating requests (POST/PUT/PATCH/DELETE). Never sends the token cross-origin.
(function installGemSessionAuth() {
    if (typeof window === 'undefined' || typeof window.fetch !== 'function') return;
    if (window.fetch._gemSessionAuthInstalled) return;
    const origFetch = window.fetch.bind(window);
    const wrappedFetch = function (input, init) {
        try {
            const meta = document.querySelector('meta[name="gem-session-token"]');
            const token = meta ? String(meta.getAttribute('content') || '').trim() : '';
            if (token) {
                const isReqObj = typeof Request !== 'undefined' && input instanceof Request;
                const rawUrl = isReqObj ? input.url : String(input || '');
                const method = String((init && init.method) || (isReqObj ? input.method : 'GET')).toUpperCase();
                if (method === 'POST' || method === 'PUT' || method === 'PATCH' || method === 'DELETE') {
                    const resolved = new URL(rawUrl, window.location.href);
                    if (resolved.origin === window.location.origin) {
                        const nextInit = Object.assign({}, init);
                        if (typeof Headers !== 'undefined') {
                            const h = new Headers((init && init.headers) || (isReqObj ? input.headers : undefined));
                            if (!h.has('X-GEM-Session')) h.set('X-GEM-Session', token);
                            nextInit.headers = h;
                        } else {
                            const h = Object.assign({}, (init && init.headers) || {});
                            if (!Object.keys(h).some((k) => k.toLowerCase() === 'x-gem-session')) {
                                h['X-GEM-Session'] = token;
                            }
                            nextInit.headers = h;
                        }
                        return origFetch(input, nextInit);
                    }
                }
            }
        } catch (_err) {
            // Leave request unmodified if URL/header parsing fails
        }
        return origFetch(input, init);
    };
    wrappedFetch._gemSessionAuthInstalled = true;
    window.fetch = wrappedFetch;
})();

const API_BASE_PORTFOLIO = '/api';
const dPortfolioBody = document.getElementById('portfolio-manager-body');
const dAddPortfolioTicker = document.getElementById('add-portfolio-ticker');
const dAddToPortfolioBtn = document.getElementById('add-to-portfolio-btn');
const dSavePortfolioBtn = document.getElementById('save-portfolio-btn');

// Live EUR/USD (USD per EUR) from /api/basket. null = no fresh quote: conversions show "—"
// instead of assuming a rate. USD cash itself is derived server-side.
let currentEurUsdRate = null;
const FX_UNAVAILABLE_TEXT = '—';
const FX_UNAVAILABLE_TITLE = ' title="Live EUR/USD rate unavailable"';

function liveEurUsdRate(candidate) {
    const n = Number(candidate);
    return candidate !== null && candidate !== undefined && Number.isFinite(n) && n > 0 ? n : null;
}

// Rate for a render: an explicit eurusd_rate key (even null) wins; otherwise keep the current one.
function resolveRenderRate(data) {
    return (data && Object.prototype.hasOwnProperty.call(data, 'eurusd_rate'))
        ? liveEurUsdRate(data.eurusd_rate)
        : currentEurUsdRate;
}

function formatUsdCash(cashEur, rate) {
    return rate ? `$${(cashEur * rate).toFixed(2)}` : FX_UNAVAILABLE_TEXT;
}

// positionsUsd: market value of holdings (USD). Cash is EUR; totals need the live rate.
function formatPortfolioTotals(cashEur, positionsUsd, rate, unpricedCount = 0) {
    if (!rate) return { eur: FX_UNAVAILABLE_TEXT, usd: FX_UNAVAILABLE_TEXT };
    const totalUsd = cashEur * rate + positionsUsd;
    // Holdings without a live USD quote are excluded (never valued at EUR WAC); flag the gap.
    const mark = unpricedCount > 0 ? ' *' : '';
    return {
        eur: `€${Math.round(totalUsd / rate).toLocaleString('en-US')}${mark}`,
        usd: `$${Math.round(totalUsd).toLocaleString('en-US')}${mark}`,
    };
}

// Authoritative display USD price for a ticker: live USD quote first, falling back to
// server-supplied display valuation (LAST_CLOSE / LAST_KNOWN) from /api/analytics when live
// market quotes are absent. Never falls back to EUR WAC.
function _authoritativeDisplayPrice(ticker, tickerMap) {
    const sym = String(ticker || '').trim().toUpperCase();
    const livePx = liveUsdPrice(sym, tickerMap);
    if (livePx !== null) return { price: livePx, basis: 'LIVE' };
    const analytics = (typeof window !== 'undefined' && window._lastQuantAnalytics) || (typeof _lastQuantAnalytics !== 'undefined' ? _lastQuantAnalytics : null);
    const positions = analytics && Array.isArray(analytics.positions) ? analytics.positions : [];
    const pos = positions.find((p) => p && String(p.ticker || '').trim().toUpperCase() === sym);
    if (pos) {
        const direct = Number(pos.price);
        if (pos.price !== null && pos.price !== undefined && Number.isFinite(direct) && direct > 0) {
            return { price: direct, basis: 'LIVE' };
        }
        const val = pos.valuation && typeof pos.valuation === 'object' ? pos.valuation : null;
        const valPx = val ? Number(val.price) : NaN;
        if (val && val.price !== null && val.price !== undefined && Number.isFinite(valPx) && valPx > 0) {
            return { price: valPx, basis: String(val.basis || 'LAST_KNOWN').toUpperCase() };
        }
    }
    return { price: null, basis: null };
}

// Live USD quote for a ticker, or null. Never falls back to WAC (EUR cost basis).
function liveUsdPrice(ticker, tickerMap) {
    const map = tickerMap || ((typeof latestTickersMap !== 'undefined' && latestTickersMap) ? latestTickersMap : {});
    const px = map[ticker] && Number(map[ticker].price);
    return Number.isFinite(px) && px > 0 ? px : null;
}

function unpricedTitle(unpricedCount, basis = 'LIVE') {
    const parts = [];
    if (basis === 'LAST_CLOSE') parts.push('Valued at last regular-session close (not live prices)');
    else if (basis && basis !== 'LIVE') parts.push('Valued at last known quote (not live prices)');
    if (unpricedCount > 0) {
        parts.push(`Excludes ${unpricedCount} holding${unpricedCount === 1 ? '' : 's'} with no live USD quote yet`);
    }
    return parts.join(' · ');
}

function _syncCommandStripDegradedState(isDegraded, isStale, msg) {
    const pill = document.getElementById('cmd-degraded-pill');
    if (!pill) return;
    if (!isDegraded) {
        pill.hidden = true;
        pill.textContent = '';
        pill.removeAttribute('title');
        return;
    }
    pill.hidden = false;
    pill.textContent = isStale ? '⚠️ Portfolio stale' : '⚠️ Portfolio unavailable';
    pill.title = isStale
        ? `Stale portfolio data — ${msg} (showing last known valid portfolio; not authoritative current values)`
        : `Portfolio unavailable — ${msg}`;
}

// Degraded / stale state and the authoritative fetch + render (formerly ModernChat methods)
const PortfolioPanel = {
    lastValidPortfolioBasket: null,
    portfolioDegraded: false,
    portfolioDegradedDetail: null,

    markPortfolioDegraded(detail) {
        const msg = detail || 'Authoritative portfolio persistence unavailable';
        const isStale = this.lastValidPortfolioBasket !== null;
        this.portfolioDegraded = true;
        this.portfolioDegradedDetail = msg;

        const tbody = document.getElementById('portfolio-manager-body');
        const container =
            document.getElementById('portfolio-manager-section')
            || document.getElementById('portfolio-content')
            || tbody;
        const portfolioView = document.getElementById('view-portfolio');

        [tbody, container, portfolioView].forEach((node) => {
            if (node && typeof node.setAttribute === 'function') {
                node.setAttribute('data-portfolio-state', 'degraded');
                node.setAttribute('data-portfolio-stale', isStale ? 'true' : 'false');
            }
        });

        let banner = document.getElementById('portfolio-degraded-banner');
        const mountHost = portfolioView || container;
        if (mountHost) {
            if (!banner) {
                banner = document.createElement('div');
                banner.id = 'portfolio-degraded-banner';
                banner.className = 'portfolio-degraded-banner';
                banner.setAttribute('role', 'alert');
                banner.setAttribute('aria-live', 'assertive');
            }
            // Ensure banner is always mounted outside any collapsed holdings editor panel.
            if (portfolioView && banner.parentElement !== portfolioView) {
                if (portfolioView.firstChild) portfolioView.insertBefore(banner, portfolioView.firstChild);
                else portfolioView.appendChild(banner);
            } else if (!portfolioView && banner.parentElement !== mountHost) {
                if (typeof mountHost.insertBefore === 'function' && mountHost.firstChild) {
                    mountHost.insertBefore(banner, mountHost.firstChild);
                } else if (typeof mountHost.appendChild === 'function') {
                    mountHost.appendChild(banner);
                }
            }
            banner.style.display = 'block';
            banner.setAttribute('data-portfolio-state', 'degraded');
            banner.setAttribute('data-portfolio-stale', isStale ? 'true' : 'false');
            banner.textContent = isStale
                ? `⚠️ STALE PORTFOLIO DATA — ${msg} (Showing last known valid portfolio; not authoritative current values)`
                : `⚠️ PORTFOLIO UNAVAILABLE — ${msg} (Authoritative persistence unavailable; no values fabricated)`;
        }
        _syncCommandStripDegradedState(true, isStale, msg);
    },

    clearPortfolioDegraded() {
        this.portfolioDegraded = false;
        this.portfolioDegradedDetail = null;

        const tbody = document.getElementById('portfolio-manager-body');
        const container =
            document.getElementById('portfolio-manager-section')
            || document.getElementById('portfolio-content')
            || tbody;
        const portfolioView = document.getElementById('view-portfolio');

        [tbody, container, portfolioView].forEach((node) => {
            if (node && typeof node.setAttribute === 'function') {
                node.setAttribute('data-portfolio-state', 'authoritative');
                node.setAttribute('data-portfolio-stale', 'false');
            }
        });

        const banner = document.getElementById('portfolio-degraded-banner');
        if (banner) {
            banner.style.display = 'none';
            banner.textContent = '';
            banner.setAttribute('data-portfolio-state', 'authoritative');
            banner.setAttribute('data-portfolio-stale', 'false');
        }
        _syncCommandStripDegradedState(false, false, '');
    },

    async fetchPortfolio(force = false) {
        const tbody = document.getElementById('portfolio-manager-body');
        const hasDraft = tbody && typeof tbody.querySelector === 'function'
            && Boolean(tbody.querySelector('tr.portfolio-item-row[data-draft="true"]'));
        if (!force && hasDraft) {
            return;
        }
        if (
            !force
            && document.activeElement
            && document.activeElement.classList
            && document.activeElement.classList.contains('portfolio-input')
        ) {
            return;
        }
        try {
            const res = await fetch('/api/basket');
            const statusOk = res && (res.ok === true || (res.ok === undefined && (!res.status || res.status < 400)));
            if (!statusOk) {
                let detail = `Authoritative portfolio persistence unavailable (HTTP ${(res && res.status) || 'error'})`;
                try {
                    const errBody = await res.json();
                    if (errBody && (errBody.detail || errBody.message)) {
                        detail = errBody.detail || errBody.message;
                    }
                } catch (_) {}
                this.markPortfolioDegraded(detail);
                return;
            }
            const data = await res.json();
            if (!data || data.status === 'error' || !Array.isArray(data.portfolio)) {
                this.markPortfolioDegraded((data && (data.detail || data.message)) || 'Invalid portfolio payload');
                return;
            }
            this.renderPortfolio(data);
        } catch (e) {
            this.markPortfolioDegraded((e && e.message) || 'Portfolio fetch failed');
        }
    },

    renderPortfolio(data) {
        if (!data || data.status === 'error' || !Array.isArray(data.portfolio)) {
            this.markPortfolioDegraded(
                (data && (data.detail || data.message)) || 'Authoritative portfolio persistence unavailable'
            );
            return false;
        }

        const hasDraft = Boolean(data._hasDraft);
        if (!hasDraft) {
            this.lastValidPortfolioBasket = JSON.parse(JSON.stringify(data));
            this.clearPortfolioDegraded();
        }

        const tbody = document.getElementById('portfolio-manager-body');
        if (!tbody) return true;

        const portfolio = data.portfolio;
        const cashRaw = data.unallocated_cash_eur !== undefined && data.unallocated_cash_eur !== null ? data.unallocated_cash_eur : 0;
        const cashNum = Number(cashRaw) || 0;
        // Live EUR/USD only, never an assumed rate. An explicit eurusd_rate key (even null) wins.
        const rate = resolveRenderRate(data);
        currentEurUsdRate = rate;
        const fxTitle = rate ? '' : FX_UNAVAILABLE_TITLE;
        const cashUsd = formatUsdCash(cashNum, rate);
        const tickerMap = (typeof latestTickersMap !== 'undefined' && latestTickersMap) ? latestTickersMap : {};

        let totalUsd = 0; // positions only; cash is added below via the live rate
        let unpricedCount = 0;
        let nonLiveBasis = null;
        let html = '';
        portfolio.forEach((item, index) => {
            const sharesVal = item.shares !== undefined && item.shares !== null ? item.shares : 0;
            const wacVal = item.wac !== undefined && item.wac !== null ? item.wac : 0;
            const isDraft = Boolean(item._draft);
            const wacNum = Number(wacVal);
            const showEmptyWac = isDraft && !(wacNum > 0);
            const disp = _authoritativeDisplayPrice(item.ticker, tickerMap);
            const sharesNum = Number(sharesVal) || 0;
            if (disp.price !== null) {
                totalUsd += sharesNum * disp.price;
                if (disp.basis && disp.basis !== 'LIVE') nonLiveBasis = nonLiveBasis || disp.basis;
            } else if (sharesNum > 0) {
                unpricedCount += 1;
            }
            const draftAttr = isDraft ? ' data-draft="true"' : '';
            const wacInputVal = showEmptyWac ? '' : wacVal;
            const wacPlaceholderAttr = showEmptyWac ? ' placeholder="WAC > 0" style="border-color: var(--yellow, #d29922);"' : '';
            const escAttr = (v) => String(v ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
            const escTicker = escAttr(item.ticker || '');
            html += `
            <tr data-index="${index}"${draftAttr} class="portfolio-item-row">
                <td style="color: var(--accent); font-weight: 700; font-size: 0.8rem;">${escTicker}</td>
                <td><input type="number" class="portfolio-input" data-key="shares" value="${escAttr(sharesVal)}" oninput="updatePortfolioTotals()" onchange="savePortfolio()"></td>
                <td><input type="number" step="0.01" class="portfolio-input" data-key="wac" data-saved-wac="${isDraft ? '' : escAttr(wacVal)}" value="${escAttr(wacInputVal)}"${wacPlaceholderAttr} oninput="updatePortfolioTotals()" onchange="savePortfolio()"></td>
                <td><button type="button" class="delete-btn" onclick="deleteFromPortfolio(${index})" aria-label="Remove ${escTicker}">&times;</button></td>
            </tr>
        `;
        });

        const totals = formatPortfolioTotals(cashNum, totalUsd, rate, unpricedCount);
        const basisSuffix = nonLiveBasis === 'LAST_CLOSE' ? ' (close)' : (nonLiveBasis ? ' (last)' : '');
        const totalEurText = totals.eur === FX_UNAVAILABLE_TEXT ? totals.eur : `${totals.eur}${basisSuffix}`;
        const totalUsdText = totals.usd === FX_UNAVAILABLE_TEXT ? totals.usd : `${totals.usd}${basisSuffix}`;
        const totalTitleText = rate ? unpricedTitle(unpricedCount, nonLiveBasis || 'LIVE') : '';
        const totalTitle = totalTitleText ? ` title="${totalTitleText}"` : fxTitle;
        html += `
        <tr class="cash-row" style="background: rgba(0, 255, 148, 0.05);">
            <td style="color: var(--green); font-weight: 700; font-size: var(--text-xs);">CASH (€)</td>
            <td><input type="number" step="0.01" class="portfolio-input" id="cash-input-eur" value="${String(cashRaw ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')}" style="color: var(--green);" oninput="updatePortfolioTotals()" onchange="savePortfolio()"></td>
            <td colspan="2" id="cash-val-usd"${fxTitle} style="font-size: var(--text-xs); font-weight: 700; color: #fff; text-align: left; padding-left: 8px; font-family: var(--font-mono);">${cashUsd}</td>
        </tr>
        <tr class="total-row" style="background: rgba(88, 166, 255, 0.08);">
            <td style="color: var(--accent); font-weight: 700; font-size: var(--text-xs);">TOTAL</td>
            <td id="total-val-eur"${totalTitle} style="font-size: var(--text-xs); font-weight: 700; color: #fff; font-family: var(--font-mono);">${totalEurText}</td>
            <td colspan="2" id="total-val-usd"${totalTitle} style="font-size: var(--text-xs); font-weight: 700; color: #fff; text-align: left; padding-left: 8px; font-family: var(--font-mono);">${totalUsdText}</td>
        </tr>
    `;

        tbody.innerHTML = html;
        return true;
    }
};

function fetchPortfolio(force = false) {
    return PortfolioPanel.fetchPortfolio(force);
}

function renderPortfolio(data) {
    return PortfolioPanel.renderPortfolio(data);
}

// Portfolio Logic
function getPortfolioFeedbackEl() {
    return document.getElementById('portfolio-feedback');
}

function setPortfolioHint(message, colorClass = 'text-yellow') {
    const feedbackEl = getPortfolioFeedbackEl();
    if (!feedbackEl) return;
    if (!message) {
        feedbackEl.textContent = '';
        feedbackEl.className = 'status-message inline-feedback';
        return;
    }
    feedbackEl.textContent = message;
    feedbackEl.className = `status-message inline-feedback active ${colorClass}`;
}

function updatePortfolioTotals() {
    const portfolio = getCurrentPortfolio();
    const cashEur = getCurrentCash();
    const rate = currentEurUsdRate;

    const cashUsdEl = document.getElementById('cash-val-usd');
    if (cashUsdEl) {
        cashUsdEl.textContent = formatUsdCash(cashEur, rate);
    }

    let positionsUsd = 0;
    let unpricedCount = 0;
    let nonLiveBasis = null;
    portfolio.forEach(item => {
        const disp = _authoritativeDisplayPrice(item.ticker);
        const shares = Number(item.shares) || 0;
        if (disp.price !== null) {
            positionsUsd += shares * disp.price;
            if (disp.basis && disp.basis !== 'LIVE') nonLiveBasis = nonLiveBasis || disp.basis;
        } else if (shares > 0) {
            unpricedCount += 1;
        }
    });
    const totals = formatPortfolioTotals(cashEur, positionsUsd, rate, unpricedCount);
    const basisSuffix = nonLiveBasis === 'LAST_CLOSE' ? ' (close)' : (nonLiveBasis ? ' (last)' : '');

    const totalEurEl = document.getElementById('total-val-eur');
    const totalUsdEl = document.getElementById('total-val-usd');
    const titleText = rate ? unpricedTitle(unpricedCount, nonLiveBasis || 'LIVE') : 'Live EUR/USD rate unavailable';

    [totalEurEl, totalUsdEl].forEach((el, i) => {
        if (!el) return;
        const raw = i === 0 ? totals.eur : totals.usd;
        el.textContent = raw === FX_UNAVAILABLE_TEXT ? raw : `${raw}${basisSuffix}`;
        if (titleText) el.setAttribute('title', titleText);
        else el.removeAttribute('title');
    });

    // Keep the Today strip's EQUITY / P&L / CASH in step with share and cash edits as they're typed.
    if (typeof refreshCommandStripTotals === 'function') {
        refreshCommandStripTotals();
    }
}

async function addToPortfolio() {
    const ticker = dAddPortfolioTicker.value.trim().toUpperCase();
    if (!ticker) return;
    const portfolio = getCurrentPortfolio();
    if (portfolio.find(i => i.ticker === ticker)) {
        setPortfolioHint(`${ticker} is already in your portfolio.`, 'text-yellow');
        return;
    }

    const livePriceRaw = latestTickersMap[ticker] && Number(latestTickersMap[ticker].price);
    const hasLivePrice = Number.isFinite(livePriceRaw) && livePriceRaw > 0;
    dAddPortfolioTicker.value = '';

    const rate = Number(currentEurUsdRate);
    const hasLiveFx = Number.isFinite(rate) && rate > 0;

    if (hasLivePrice && hasLiveFx) {
        // WAC is stored in EUR; seed it from the USD quote only when live EUR/USD FX is known.
        const seedWac = livePriceRaw / rate;
        portfolio.push({
            ticker,
            shares: 1,
            wac: Number(seedWac.toFixed(2)),
            _draft: false
        });
        const hasDraft = portfolio.some(i => Boolean(i._draft));
        renderPortfolio({
            portfolio: portfolio,
            unallocated_cash_eur: getCurrentCash(),
            eurusd_rate: currentEurUsdRate,
            _hasDraft: hasDraft
        });
        if (!hasDraft) setPortfolioHint('');
        updatePortfolioTotals();
        await savePortfolio(portfolio, { explicit: true });
        return;
    }

    portfolio.push({ ticker, shares: 1, wac: 0, _draft: true });
    renderPortfolio({
        portfolio: portfolio,
        unallocated_cash_eur: getCurrentCash(),
        eurusd_rate: currentEurUsdRate,
        _hasDraft: true
    });
    updatePortfolioTotals();
    const wacHint = hasLivePrice
        ? `Live EUR/USD FX unavailable — enter EUR WAC (> 0) for ${ticker} and press Enter or click Save changes.`
        : `Enter WAC (> 0) for ${ticker} and press Enter or click Save changes.`;
    setPortfolioHint(wacHint, 'text-yellow');
    if (dPortfolioBody) {
        const draftRow = dPortfolioBody.querySelector('tr.portfolio-item-row[data-draft="true"]:last-of-type')
            || dPortfolioBody.querySelector('tr.portfolio-item-row[data-draft="true"]');
        const wacInput = draftRow && draftRow.querySelector('[data-key="wac"]');
        if (wacInput) wacInput.focus();
    }
}

function getCurrentPortfolio() {
    const rows = dPortfolioBody.querySelectorAll('tr.portfolio-item-row');
    const portfolio = [];
    rows.forEach(row => {
        portfolio.push({
            ticker: (row.cells[0].textContent || '').trim().toUpperCase(),
            shares: parseFloat(row.querySelector('[data-key="shares"]').value) || 0,
            wac: parseFloat(row.querySelector('[data-key="wac"]').value) || 0,
            _draft: row.getAttribute('data-draft') === 'true'
        });
    });
    return portfolio;
}

function getCurrentCash() {
    const cashInput = document.getElementById('cash-input-eur');
    return cashInput ? parseFloat(cashInput.value) || 0 : 0;
}

let isSavingPortfolio = false;
let pendingPortfolioSave = null;

// The euro average cost and share count each ticker's newest recorded trade left it at.
function _tradeWacByTicker() {
    const out = new Map();
    const when = (t) => { const d = _tradeDate(t); return d ? d.getTime() : -Infinity; };
    _allTrades.forEach((t) => {
        const ticker = String(t.ticker || '').trim().toUpperCase();
        if (!ticker) return;
        const prev = out.get(ticker);
        if (prev && when(prev.trade) >= when(t)) return;
        out.set(ticker, { trade: t, wac: _tradeNum(t.wac_eur_after), shares: _tradeNum(t.shares_after), price: _tradeNum(t.price_usd) });
    });
    return out;
}

// Average costs changed by hand in Edit holdings that differ by more than 0.5% from the cost
// the holding's recorded trades give. `looksUsd`: the value matches the last fill price in dollars.
function _wacTradeMismatches() {
    if (!dPortfolioBody || !_allTrades.length) return [];
    const fromTrades = _tradeWacByTicker();
    const out = [];
    dPortfolioBody.querySelectorAll('tr.portfolio-item-row').forEach((row) => {
        const ticker = ((row.cells[0] && row.cells[0].textContent) || '').trim().toUpperCase();
        const input = row.querySelector('[data-key="wac"]');
        const last = fromTrades.get(ticker);
        if (!input || !last || !(last.wac > 0) || !(last.shares > 0)) return;
        const typed = _tradeNum(input.value);
        const saved = _tradeNum(input.getAttribute('data-saved-wac'));
        if (!(typed > 0) || typed === saved || Math.abs(typed - last.wac) <= last.wac * 0.005) return;
        const looksUsd = last.price > 0 && Math.abs(typed - last.price) <= last.price * 0.005;
        out.push({ ticker, input, typed, saved, tradeWac: last.wac, price: last.price, looksUsd });
    });
    return out;
}

function _wacMoney(v, sym) {
    return `${sym}${Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;
}

let _wacWarningOpen = false;

// Before a save, warns about hand-typed average costs that disagree with the recorded trades.
// Returns the portfolio to save: unchanged if the owner keeps the typed values, or with those
// average costs put back if they cancel. Returns null while another warning is open.
async function _checkWacAgainstTrades(pArray) {
    const mismatches = _wacTradeMismatches();
    if (!mismatches.length) return pArray;
    if (_wacWarningOpen) return null;
    const lines = mismatches.map((m) => {
        let line = `${m.ticker}: you entered an average cost of ${_wacMoney(m.typed, '€')}, but your recorded trades give ${_wacMoney(m.tradeWac, '€')}.`;
        if (m.looksUsd) line += ` Average cost is in euros; ${_wacMoney(m.price, '$')} is the price you paid in dollars.`;
        return line;
    });
    const many = mismatches.length > 1;
    const message = `${lines.join(' ')} Save ${many ? 'these average costs' : _wacMoney(mismatches[0].typed, '€')} anyway?`;
    let keep = true;
    if (typeof window.gemConfirm === 'function') {
        _wacWarningOpen = true;
        try {
            keep = await window.gemConfirm(message, { confirmLabel: 'Save anyway', cancelLabel: 'Keep the old cost', danger: true });
        } finally {
            _wacWarningOpen = false;
        }
    } else {
        setPortfolioHint(message.replace(/ Save .* anyway\?$/, ''), 'text-yellow');
    }
    if (keep) return pArray;
    const restored = new Map();
    mismatches.forEach((m) => {
        const back = m.saved !== null ? m.saved : m.tradeWac;
        m.input.value = String(back);
        restored.set(m.ticker, back);
    });
    updatePortfolioTotals();
    return pArray.map((i) => {
        const t = String(i.ticker || '').trim().toUpperCase();
        return restored.has(t) ? { ...i, wac: restored.get(t) } : i;
    });
}

async function savePortfolio(portfolioArr, options = {}) {
    let pArray = portfolioArr || getCurrentPortfolio();
    const missingWac = pArray.find(i => (Number(i.shares) || 0) > 0 && !(Number(i.wac) > 0));
    const btn = dSavePortfolioBtn;
    const feedbackEl = getPortfolioFeedbackEl();

    if (missingWac) {
        const msg = `Enter a positive WAC (> 0) for ${missingWac.ticker} to save.`;
        if (options.explicit && btn) {
            showFeedback(btn, "WAC?", msg, true, feedbackEl);
        } else {
            setPortfolioHint(msg, 'text-yellow');
        }
        if (dPortfolioBody) {
            const rows = dPortfolioBody.querySelectorAll('tr.portfolio-item-row');
            for (const row of rows) {
                const rowTicker = (row.cells[0].textContent || '').trim().toUpperCase();
                if (rowTicker === missingWac.ticker) {
                    const wacInput = row.querySelector('[data-key="wac"]');
                    if (wacInput) wacInput.focus();
                    break;
                }
            }
        }
        return;
    }

    if (!options.wacChecked) {
        const checked = await _checkWacAgainstTrades(pArray);
        if (checked === null) return;  // the warning for another save is still open
        options = { ...options, wacChecked: true };
        pArray = checked;
    }

    if (isSavingPortfolio) {
        pendingPortfolioSave = pArray;
        return;
    }
    isSavingPortfolio = true;
    if (btn) {
        btn.innerHTML = "Saving…";
        btn.disabled = true;
    }
    try {
        const cVal = getCurrentCash();
        const rate = currentEurUsdRate;
        const cleanPortfolio = pArray.map(({ ticker, shares, wac }) => ({
            ticker,
            shares: String(shares ?? '0').trim() || '0',
            wac: String(wac ?? '0').trim() || '0',
        }));
        // USD cash is derived server-side from EUR at the live rate (unchanged if no fresh rate)
        const payload = {
            portfolio: cleanPortfolio,
            unallocated_cash_eur: String(cVal ?? '0').trim() || '0'
        };
        const res = await fetch(`${API_BASE_PORTFOLIO}/basket`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (res.ok) {
            const resData = await res.json();
            if (resData && resData.portfolio) {
                renderPortfolio({
                    portfolio: resData.portfolio,
                    unallocated_cash_eur: resData.unallocated_cash_eur !== undefined ? resData.unallocated_cash_eur : cVal,
                    eurusd_rate: resData.eurusd_rate !== undefined && resData.eurusd_rate !== null ? resData.eurusd_rate : rate
                });
            }
            setPortfolioHint('');
            if (btn) {
                btn.innerHTML = "Save changes";
                btn.disabled = false;
                showFeedback(btn, "Saved", "Portfolio saved!", false, feedbackEl);
            }
            updatePortfolioTotals();
            // Trigger an immediate background poll to update the main dashboard table
            await pollData();
            // Swap the strip's share-edit estimate for fresh server P&L straight away,
            // rather than waiting for the next analytics cycle.
            if (typeof refreshQuantAnalyticsLive === 'function') {
                await refreshQuantAnalyticsLive({ force: true });
            }
        } else {
            let detail = `Failed to save portfolio (HTTP ${res.status})`;
            try {
                const errBody = await res.json();
                if (errBody && (errBody.detail || errBody.message)) {
                    detail = errBody.detail || errBody.message;
                }
            } catch (_) {}
            if (btn) {
                btn.innerHTML = "Save changes";
                btn.disabled = false;
                showFeedback(btn, "Save failed", detail, true, feedbackEl);
            } else {
                setPortfolioHint(detail, 'text-red');
            }
        }
    } catch (e) { 
        console.error("Portfolio update failed", e); 
        const msg = (e && e.message) || "Portfolio update failed";
        if (btn) {
            btn.innerHTML = "Save changes";
            btn.disabled = false;
            showFeedback(btn, "Save failed", msg, true, feedbackEl);
        } else {
            setPortfolioHint(msg, 'text-red');
        }
    } finally {
        isSavingPortfolio = false;
        if (btn) {
            btn.disabled = false;
            if (btn.dataset.isFeedback !== "true") {
                btn.innerHTML = "Save changes";
            }
        }
        if (pendingPortfolioSave) {
            const next = pendingPortfolioSave;
            pendingPortfolioSave = null;
            Promise.resolve(savePortfolio(next, { wacChecked: true })).catch((err) => {
                console.error("Queued portfolio save failed", err);
            });
        }
    }
}

// Tickers removed with × whose deletion the server's analytics haven't confirmed yet.
// The positions table hides these while they're absent from the editor; app.js prunes an
// entry once /api/analytics stops listing the ticker or the ticker is back in the editor.
const pendingDeletedHoldings = new Set();

async function deleteFromPortfolio(index) {
    const portfolio = getCurrentPortfolio();
    if (index >= 0 && index < portfolio.length) {
        const removed = String(portfolio[index].ticker || '').trim().toUpperCase();
        if (removed) pendingDeletedHoldings.add(removed);
        portfolio.splice(index, 1);
        const hasDraft = portfolio.some(i => Boolean(i._draft));
        renderPortfolio({
            portfolio: portfolio,
            unallocated_cash_eur: getCurrentCash(),
            eurusd_rate: currentEurUsdRate,
            _hasDraft: hasDraft
        });
        if (!hasDraft) setPortfolioHint('');
        updatePortfolioTotals();
        await savePortfolio(portfolio);
    }
}

// --- Event wiring -------------------------------------------------------------------
if (dAddPortfolioTicker) {
    dAddPortfolioTicker.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') addToPortfolio();
    });
}
if (dAddToPortfolioBtn) dAddToPortfolioBtn.addEventListener('click', addToPortfolio);
if (dSavePortfolioBtn) dSavePortfolioBtn.addEventListener('click', () => savePortfolio(null, { explicit: true }));

// Real-time conversion feedback as user types cash value
if (dPortfolioBody) dPortfolioBody.addEventListener('input', (e) => {
    if (e.target.id === 'cash-input-eur') {
        const val = parseFloat(e.target.value) || 0;
        const usdDisplay = e.target.closest('tr').querySelector('td[colspan="2"]');
        if (usdDisplay) {
            usdDisplay.textContent = formatUsdCash(val, currentEurUsdRate);
        }
    }
});

// Save immediately on Enter inside portfolio table inputs (replaces duplicate change listener)
if (dPortfolioBody) dPortfolioBody.addEventListener('keydown', async (e) => {
    if (e.key === 'Enter' && e.target.classList && e.target.classList.contains('portfolio-input')) {
        e.preventDefault();
        await savePortfolio(null, { explicit: true });
    }
});

// Inline handlers in rendered rows (oninput/onchange/onclick) and other scripts use these
window.PortfolioPanel = PortfolioPanel;
window.fetchPortfolio = fetchPortfolio;
window.renderPortfolio = renderPortfolio;
window.savePortfolio = savePortfolio;
window.deleteFromPortfolio = deleteFromPortfolio;
window.updatePortfolioTotals = updatePortfolioTotals;

// ── Trade journal ─────────────────────────────────────────────────────────────
// Records buys/sells the owner already made at their broker. The server applies each one to
// holdings and EUR cash in the same transaction and stores the market quote it had at that
// moment. Amounts are sent as strings (decimal comma accepted) and never parsed to floats here.
const dTradeForm = document.getElementById('trade-form');
const dTradesBody = document.getElementById('trades-body');
const dTradeFeedback = document.getElementById('trade-feedback');
const dTradeFilter = document.getElementById('trade-filter');
const dTradeCount = document.getElementById('trade-count');
const dTradeGroup = document.getElementById('trade-group-month');
let _allTrades = [];
// The buy/sell currently being edited inline (trade_id), or null.
let _tradeEditingId = null;
// Months the owner opened or closed; any other month starts open only if it is the newest.
const _tradeMonthToggles = new Map();

function _tradeEsc(v) {
    return String(v === null || v === undefined ? '' : v)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function _tradeAmount(id) {
    const el = document.getElementById(id);
    const raw = el ? String(el.value || '').trim().replace(/\s/g, '').replace(',', '.') : '';
    return raw === '' ? null : raw;
}

function _tradeNum(v) {
    const n = v === null || v === undefined || v === '' ? NaN : Number(v);
    return Number.isFinite(n) ? n : null;
}

function _setTradeFeedback(message, cls) {
    if (!dTradeFeedback) return;
    dTradeFeedback.className = `status-message inline-feedback ${message ? 'active' : ''} ${cls || ''}`.trim();
    dTradeFeedback.textContent = message || '';
}

// Builds the POST /api/trades body from the form; returns { payload } or { error }.
function buildTradePayload() {
    const side = (document.getElementById('trade-side') || {}).value || 'SELL';
    const ticker = String((document.getElementById('trade-ticker') || {}).value || '').trim().toUpperCase();
    const shares = _tradeAmount('trade-shares');
    const price = _tradeAmount('trade-price');
    if (!ticker) return { error: 'Enter a ticker.' };
    if (!shares || !(_tradeNum(shares) > 0)) return { error: 'Enter the number of shares (> 0).' };
    if (!price || !(_tradeNum(price) > 0)) return { error: 'Enter your fill price in USD (> 0).' };
    const payload = { ticker, side, shares, price_usd: price };
    const fee = _tradeAmount('trade-fee');
    if (fee !== null) {
        if (!(_tradeNum(fee) >= 0)) return { error: 'Fee must be a number (0 or more).' };
        payload.fee = fee;
        payload.fee_currency = (document.getElementById('trade-fee-ccy') || {}).value || 'EUR';
    }
    const fx = _tradeAmount('trade-fx');
    if (fx !== null) {
        if (!(_tradeNum(fx) > 0)) return { error: 'EUR/USD rate must be a number (e.g. 1.0850).' };
        payload.eurusd_rate = fx;
    }
    const when = String((document.getElementById('trade-when') || {}).value || '').trim();
    if (when) {
        const d = new Date(when);  // datetime-local is the browser's local time
        if (Number.isNaN(d.getTime())) return { error: 'Trade date/time is not valid.' };
        if (d.getTime() > Date.now() + 5 * 60 * 1000) return { error: 'Trade date/time is in the future.' };
        payload.executed_at_utc = d.toISOString().replace(/\.\d{3}Z$/, 'Z');
    }
    const note = String((document.getElementById('trade-note') || {}).value || '').trim();
    if (note) payload.note = note;
    return { payload };
}

// A link such as #trade?side=BUY&ticker=AAPL&shares=10&price=98.5 (Quant Terminal's "To dashboard")
// fills in the form and opens the Portfolio view. It never submits: the owner checks and records it.
function openTradeDraft() {
    const hash = String(window.location.hash || '');
    if (!dTradeForm || !hash.startsWith('#trade?')) return;
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}#portfolio`);
    const draft = new URLSearchParams(hash.slice(7));
    const isAmount = (v) => /^[0-9]{1,9}([.][0-9]{1,4})?$/.test(v || '');
    const [side, ticker, shares, price] = ['side', 'ticker', 'shares', 'price'].map((k) => draft.get(k) || '');
    if (!['BUY', 'SELL'].includes(side) || !/^[A-Z0-9.-]{1,12}$/.test(ticker) || !isAmount(shares) || !isAmount(price)) {
        _setTradeFeedback('That trade link was not valid. Enter the trade by hand.', 'text-red');
        return;
    }
    Object.entries({ side, ticker, shares, price }).forEach(([k, v]) => { document.getElementById(`trade-${k}`).value = v; });
    const entry = document.getElementById('trade-entry');
    if (entry) entry.open = true;
    _setTradeFeedback('From a paper trade in Quant Terminal. Not recorded yet: change the shares and price to your real fill, then press Record trade.', 'text-yellow');
    setTimeout(() => dTradeForm.scrollIntoView && dTradeForm.scrollIntoView({ block: 'center' }), 0);
}

// Keeps the ticker filter's choices in step with the recorded trades, and the choice made if it still exists.
function renderTrades(trades) {
    _allTrades = Array.isArray(trades) ? trades : [];
    if (dTradeFilter) {
        const chosen = dTradeFilter.value;
        const tickers = [...new Set(_allTrades.map((t) => String(t.ticker || '')).filter(Boolean))].sort();
        dTradeFilter.innerHTML = '<option value="">All stocks</option>'
            + tickers.map((s) => `<option value="${_tradeEsc(s)}">${_tradeEsc(s)}</option>`).join('');
        dTradeFilter.value = tickers.includes(chosen) ? chosen : '';
    }
    renderTradeRows();
}

function renderTradeRows() {
    if (!dTradesBody) return;
    const ticker = dTradeFilter ? dTradeFilter.value : '';
    const list = ticker ? _allTrades.filter((t) => t.ticker === ticker) : _allTrades;
    if (dTradeCount) {
        const noun = (n) => `${n} trade${n === 1 ? '' : 's'}`;
        dTradeCount.textContent = ticker ? `${list.length} of ${noun(_allTrades.length)}` : noun(_allTrades.length);
    }
    if (!list.length) {
        dTradesBody.innerHTML = '<tr><td colspan="8" class="empty-msg">No trades recorded yet.</td></tr>';
        return;
    }
    dTradesBody.innerHTML = dTradeGroup && dTradeGroup.checked
        ? _tradeMonths(list).map((m, i) => {
            const open = _tradeMonthToggles.has(m.key) ? _tradeMonthToggles.get(m.key) : i === 0;
            const pnlTxt = m.pnlCents === null ? '' : ` · Realized P&amp;L ${_tradePnlText(m.pnlCents / 100)}`;
            const header = `
            <tr class="trade-month-row"><td colspan="8">
                <button type="button" class="trade-month-btn" data-month="${_tradeEsc(m.key)}" aria-expanded="${open}">${open ? '▾' : '▸'} ${_tradeEsc(m.label)}</button>
                <span class="card-hint">${m.trades.length} trade${m.trades.length === 1 ? '' : 's'}${pnlTxt}</span>
            </td></tr>`;
            return header + (open ? m.trades.map(_tradeRowHtml).join('') : '');
        }).join('')
        : list.map(_tradeRowHtml).join('');
}

function _tradeDate(t) {
    const d = t.executed_at_utc ? new Date(t.executed_at_utc) : null;
    return d && !Number.isNaN(d.getTime()) ? d : null;
}

function _tradePnlText(pnl) {
    return `${pnl >= 0 ? '▲ +' : '▼ −'}€${Math.abs(pnl).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

// Newest-first trades in calendar months of the browser's time zone, the zone the Date column shows.
// Realized P&L is summed in whole cents; it is null for a month with no sells.
function _tradeMonths(list) {
    const months = [];
    list.forEach((t) => {
        const d = _tradeDate(t);
        const key = d ? `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}` : 'undated';
        let m = months.find((x) => x.key === key);
        if (!m) {
            const label = d ? d.toLocaleString(undefined, { month: 'long', year: 'numeric' }) : 'No date';
            m = { key, label, trades: [], pnlCents: null };
            months.push(m);
        }
        m.trades.push(t);
        const pnl = _tradeNum(t.realized_pnl_eur);
        if (pnl !== null) m.pnlCents = (m.pnlCents || 0) + Math.round(pnl * 100);
    });
    return months;
}

function _tradeRowHtml(t) {
    const money = (v, sym) => {
        const n = _tradeNum(v);
        return n === null ? '—' : `${sym}${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    };
    const when = _tradeDate(t);
    const whenTxt = when ? when.toLocaleString() : _tradeEsc(t.executed_at_utc);
    const isSell = t.side === 'SELL';
    const price = _tradeNum(t.price_usd);
    const mkt = _tradeNum(t.market_price_usd);
    let mktTxt = '—';
    let mktTitle = 'No market quote was available when this trade was recorded';
    if (mkt !== null) {
        const diff = price !== null && mkt > 0 ? ((price - mkt) / mkt) * 100 : null;
        const diffTxt = diff === null ? '' : ` (${diff >= 0 ? '+' : ''}${diff.toFixed(2)}%)`;
        mktTxt = `${money(mkt, '$')}${diffTxt}`;
        mktTitle = `Quote ${_tradeEsc(t.market_price_source || '')} · ${_tradeEsc(t.market_price_freshness || '')}`
            + ` · ${_tradeEsc(t.market_session || '')}${diff === null ? '' : ' · your fill vs this quote'}`;
    }
    const feeN = _tradeNum(t.fee);
    const feeTxt = feeN === null ? '—' : money(feeN, t.fee_currency === 'USD' ? '$' : '€');
    const pnl = _tradeNum(t.realized_pnl_eur);
    const pnlCls = pnl === null ? 'text-muted' : (pnl >= 0 ? 'text-green' : 'text-red');
    const pnlTxt = pnl === null ? '—' : _tradePnlText(pnl);
    const noteAttr = t.note ? ` title="${_tradeEsc(t.note)}"` : '';
    const hasId = /^[0-9a-f]{32}$/.test(String(t.trade_id || ''));
    const editBtn = hasId
        ? ` <button type="button" class="trade-edit-btn" data-trade="${_tradeEsc(t.trade_id)}" title="Edit shares, fill price, fee, FX rate, or note">Edit</button>`
        : '';
    return `
        <tr${noteAttr}>
            <td>${whenTxt}</td>
            <td><span class="trade-side ${isSell ? 'trade-side-sell' : 'trade-side-buy'}">${isSell ? 'Sell' : 'Buy'}</span></td>
            <td>${_tradeEsc(t.ticker)}</td>
            <td class="num">${_tradeEsc(t.shares)}</td>
            <td class="num">${money(price, '$')}</td>
            <td class="num" title="${mktTitle}">${mktTxt}</td>
            <td class="num" title="${feeN === null ? 'No broker fee recorded for this trade' : 'Broker commission / fee recorded'}">${feeTxt}</td>
            <td class="num trade-pnl-cell"><span class="${pnlCls}">${pnlTxt}</span>${editBtn}</td>
        </tr>${hasId && t.trade_id === _tradeEditingId ? _tradeEditRowHtml(t) : ''}`;
}

function _tradeEditRowHtml(t) {
    const isSell = t.side === 'SELL';
    const feeVal = t.fee === null || t.fee === undefined ? '' : _tradeEsc(t.fee);
    const feeCcy = t.fee_currency === 'USD' ? 'USD' : 'EUR';
    const wacField = isSell
        ? `<label>Avg cost (€)
               <input type="text" inputmode="decimal" class="trade-edit-wac" autocomplete="off" value="${t.wac_eur_before == null ? '' : _tradeEsc(t.wac_eur_before)}" style="width:90px">
           </label>`
        : '';
    return `
        <tr class="trade-fix-row trade-edit-row"><td colspan="8">
            <form class="trade-fix-form trade-edit-form" data-trade="${_tradeEsc(t.trade_id)}">
                <label>Shares
                    <input type="text" inputmode="decimal" class="trade-edit-shares" autocomplete="off" value="${_tradeEsc(t.shares)}" style="width:80px">
                </label>
                <label>Price ($)
                    <input type="text" inputmode="decimal" class="trade-edit-price" autocomplete="off" value="${_tradeEsc(t.price_usd)}" style="width:95px">
                </label>
                <label>Fee
                    <input type="text" inputmode="decimal" class="trade-edit-fee" autocomplete="off" value="${feeVal}" placeholder="0" style="width:70px">
                </label>
                <select class="trade-edit-fee-ccy" aria-label="Fee currency" style="width:66px">
                    <option value="EUR"${feeCcy === 'EUR' ? ' selected' : ''}>EUR</option>
                    <option value="USD"${feeCcy === 'USD' ? ' selected' : ''}>USD</option>
                </select>
                <label>EUR/USD
                    <input type="text" inputmode="decimal" class="trade-edit-fx" autocomplete="off" value="${_tradeEsc(t.eurusd_rate)}" style="width:88px">
                </label>
                ${wacField}
                <label>Note
                    <input type="text" class="trade-edit-note" autocomplete="off" value="${t.note == null ? '' : _tradeEsc(t.note)}" placeholder="Optional note" style="width:150px">
                </label>
                <label class="trade-fix-holding">
                    <input type="checkbox" class="trade-edit-apply" checked> Also update holdings &amp; cash
                </label>
                <span class="trade-edit-preview card-hint"></span>
                <button type="submit" class="glow-btn mini">Save trade</button>
                <button type="button" class="glow-btn outline mini trade-edit-cancel">Cancel</button>
                <button type="button" class="glow-btn outline danger mini trade-edit-delete">Delete</button>
                <span class="trade-edit-msg" role="status" aria-live="polite"></span>
            </form>
        </td></tr>`;
}

function _tradeEditDecimal(form, selector, maxDecimals, allowZero) {
    const el = form.querySelector(selector);
    const raw = el ? String(el.value || '').trim().replace(/\s/g, '').replace(',', '.') : '';
    if (raw === '') return null;
    const re = new RegExp(`^[0-9]{1,9}(?:[.][0-9]{1,${maxDecimals}})?$`);
    if (!re.test(raw)) return undefined;
    const n = Number(raw);
    if (!Number.isFinite(n) || (!allowZero && n <= 0) || (allowZero && n < 0)) return undefined;
    return raw;
}

function _tradeEditPreview(form) {
    const t = _allTrades.find((x) => x.trade_id === form.dataset.trade);
    const out = form.querySelector('.trade-edit-preview');
    if (!t || !out) return;
    const shares = _tradeEditDecimal(form, '.trade-edit-shares', 4, false);
    const price = _tradeEditDecimal(form, '.trade-edit-price', 4, false);
    const rate = _tradeEditDecimal(form, '.trade-edit-fx', 6, false);
    const fee = _tradeEditDecimal(form, '.trade-edit-fee', 2, true);
    if (!shares || !price || !rate || fee === undefined) {
        out.textContent = 'Enter valid positive numbers for shares, price, and EUR/USD.';
        return;
    }
    const feeCcyEl = form.querySelector('.trade-edit-fee-ccy');
    const feeCcy = feeCcyEl ? feeCcyEl.value : 'EUR';
    const feeN = fee ? Number(fee) : 0;
    const feeEur = feeCcy === 'USD' ? feeN / Number(rate) : feeN;
    const grossEur = (Number(shares) * Number(price)) / Number(rate);
    const cashBefore = _tradeNum(t.cash_eur_before) || 0;
    const oldCashAfter = _tradeNum(t.cash_eur_after) || 0;
    const isSell = t.side === 'SELL';
    const nextCashAfter = isSell
        ? Math.round((cashBefore + grossEur - feeEur) * 100) / 100
        : Math.max(0, Math.round((cashBefore - grossEur - feeEur) * 100) / 100);
    const cashDelta = Math.round((nextCashAfter - oldCashAfter) * 100) / 100;
    const deltaSign = cashDelta >= 0 ? '+' : '−';
    const parts = [`Cash delta: ${deltaSign}€${Math.abs(cashDelta).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`];
    if (isSell) {
        const wacRaw = _tradeEditDecimal(form, '.trade-edit-wac', 4, false);
        const wacN = wacRaw ? Number(wacRaw) : _tradeNum(t.wac_eur_before);
        if (wacN > 0) {
            const nextPnl = Math.round((grossEur - feeEur - Number(shares) * wacN) * 100) / 100;
            const oldPnl = _tradeNum(t.realized_pnl_eur);
            parts.push(`Realized P&L: ${oldPnl === null ? '—' : _tradePnlText(oldPnl)} → ${_tradePnlText(nextPnl)}`);
        }
    }
    out.textContent = parts.join(' · ');
}

async function _submitTradeEdit(form) {
    const t = _allTrades.find((x) => x.trade_id === form.dataset.trade);
    const msg = form.querySelector('.trade-edit-msg');
    const say = (text, cls) => { if (msg) { msg.className = `trade-edit-msg ${cls || ''}`.trim(); msg.textContent = text; } };
    if (!t) return;
    const shares = _tradeEditDecimal(form, '.trade-edit-shares', 4, false);
    const price = _tradeEditDecimal(form, '.trade-edit-price', 4, false);
    const rate = _tradeEditDecimal(form, '.trade-edit-fx', 6, false);
    const fee = _tradeEditDecimal(form, '.trade-edit-fee', 2, true);
    if (!shares) { say('Enter valid shares (> 0, up to 4 decimals).', 'text-red'); return; }
    if (!price) { say('Enter a valid fill price in USD (> 0, up to 4 decimals).', 'text-red'); return; }
    if (!rate) { say('Enter a valid EUR/USD rate (> 0, up to 6 decimals).', 'text-red'); return; }
    if (fee === undefined) { say('Enter a valid fee (>= 0, up to 2 decimals) or leave blank.', 'text-red'); return; }

    const feeCcyEl = form.querySelector('.trade-edit-fee-ccy');
    const noteEl = form.querySelector('.trade-edit-note');
    const applyEl = form.querySelector('.trade-edit-apply');
    const body = {
        shares,
        price_usd: price,
        fee,
        fee_currency: fee ? (feeCcyEl ? feeCcyEl.value : 'EUR') : null,
        eurusd_rate: rate,
        note: noteEl ? String(noteEl.value || '').trim() : null,
        apply_to_portfolio: Boolean(applyEl && applyEl.checked),
    };
    if (t.side === 'SELL') {
        const wac = _tradeEditDecimal(form, '.trade-edit-wac', 4, false);
        if (!wac) { say('Enter a valid average cost in EUR (> 0, up to 4 decimals).', 'text-red'); return; }
        body.wac_eur_before = wac;
    }

    form.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    say('Saving…', 'text-muted');
    try {
        const res = await fetch(`${API_BASE_PORTFOLIO}/trades/${encodeURIComponent(form.dataset.trade)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        let data = null;
        try { data = await res.json(); } catch (_) { data = null; }
        if (!res.ok || !data || data.status !== 'success') {
            say((data && (data.detail || data.message)) || `Could not save changes (HTTP ${res.status})`, 'text-red');
            form.querySelectorAll('button').forEach((b) => { b.disabled = false; });
            return;
        }
        const saved = data.trade || {};
        const warnings = Array.isArray(data.warnings) ? data.warnings : [];
        _tradeEditingId = null;
        const summary = `Updated: ${saved.side === 'SELL' ? 'Sell' : 'Buy'} ${saved.shares} ${saved.ticker} @ $${saved.price_usd}.`
            + `${data.cash_updated ? ' Cash adjusted.' : ''}${data.holding_updated ? ' Holding updated.' : ''}`;
        _setTradeFeedback(warnings.length ? `${summary} ⚠️ ${warnings.join(' ')}` : summary, warnings.length ? 'text-yellow' : 'text-green');
        await loadTrades();
        if (data.holding_updated || data.cash_updated) {
            await fetchPortfolio(true);
            if (typeof pollData === 'function') await pollData();
            if (typeof refreshQuantAnalyticsLive === 'function') await refreshQuantAnalyticsLive({ force: true });
        }
    } catch (err) {
        say((err && err.message) || 'Could not save changes', 'text-red');
        form.querySelectorAll('button').forEach((b) => { b.disabled = false; });
    }
}

async function _deleteTrade(form) {
    if (!form) return;
    const tradeId = form.dataset.trade;
    const t = _allTrades.find((x) => x.trade_id === tradeId);
    const msg = form.querySelector('.trade-edit-msg');
    const say = (text, cls) => { if (msg) { msg.className = `trade-edit-msg ${cls || ''}`.trim(); msg.textContent = text; } };
    if (!t) return;
    const applyEl = form.querySelector('.trade-edit-apply');
    const reverse = Boolean(applyEl && applyEl.checked);
    const sideLabel = t.side === 'SELL' ? 'Sell' : 'Buy';
    const promptText = reverse
        ? `Delete ${sideLabel} ${t.shares} ${t.ticker} @ $${t.price_usd} and reverse its effect on holdings & cash?`
        : `Delete ${sideLabel} ${t.shares} ${t.ticker} @ $${t.price_usd} from the trade journal? Your current holdings & cash will not change.`;
    if (typeof window.gemConfirm === 'function') {
        const ok = await window.gemConfirm(promptText, { confirmLabel: 'Delete trade', danger: true });
        if (!ok) return;
    }

    form.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    say('Deleting…', 'text-muted');
    try {
        const res = await fetch(
            `${API_BASE_PORTFOLIO}/trades/${encodeURIComponent(tradeId)}?reverse_portfolio=${reverse ? 'true' : 'false'}`,
            { method: 'DELETE' }
        );
        let data = null;
        try { data = await res.json(); } catch (_) { data = null; }
        if (!res.ok || !data || data.status !== 'success') {
            say((data && (data.detail || data.message)) || `Could not delete trade (HTTP ${res.status})`, 'text-red');
            form.querySelectorAll('button').forEach((b) => { b.disabled = false; });
            return;
        }
        const warnings = Array.isArray(data.warnings) ? data.warnings : [];
        _tradeEditingId = null;
        const summary = `Deleted: ${sideLabel} ${t.shares} ${t.ticker} @ $${t.price_usd}.`
            + `${data.cash_updated ? ' Cash reversed.' : ''}${data.holding_updated ? ' Holding reversed.' : ''}`;
        _setTradeFeedback(warnings.length ? `${summary} ⚠️ ${warnings.join(' ')}` : summary, warnings.length ? 'text-yellow' : 'text-green');
        await loadTrades();
        if (data.holding_updated || data.cash_updated) {
            await fetchPortfolio(true);
            if (typeof pollData === 'function') await pollData();
            if (typeof refreshQuantAnalyticsLive === 'function') await refreshQuantAnalyticsLive({ force: true });
        }
    } catch (err) {
        say((err && err.message) || 'Could not delete trade', 'text-red');
        form.querySelectorAll('button').forEach((b) => { b.disabled = false; });
    }
}

async function loadTrades() {
    if (!dTradesBody) return;
    try {
        const res = await fetch(`${API_BASE_PORTFOLIO}/trades?limit=5000`);
        const data = await res.json();
        if (!res.ok || !data || data.status !== 'success') {
            dTradesBody.innerHTML = `<tr><td colspan="8" class="empty-msg">${_tradeEsc((data && data.detail) || 'Trade journal unavailable')}</td></tr>`;
            return;
        }
        renderTrades(data.trades);
    } catch (_) {
        dTradesBody.innerHTML = '<tr><td colspan="8" class="empty-msg">Trade journal unavailable</td></tr>';
    }
}

async function submitTrade(e) {
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    const built = buildTradePayload();
    if (built.error) {
        _setTradeFeedback(built.error, 'text-red');
        return;
    }
    const btn = document.getElementById('trade-submit');
    if (btn) btn.disabled = true;
    _setTradeFeedback('Recording…', 'text-muted');
    try {
        const res = await fetch(`${API_BASE_PORTFOLIO}/trades`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(built.payload),
        });
        let data = null;
        try { data = await res.json(); } catch (_) { data = null; }
        if (!res.ok || !data || data.status !== 'success') {
            _setTradeFeedback((data && (data.detail || data.message)) || `Could not record trade (HTTP ${res.status})`, 'text-red');
            return;
        }
        const t = data.trade || {};
        const warnings = Array.isArray(data.warnings) ? data.warnings : [];
        const msg = `Recorded: ${t.side === 'SELL' ? 'sold' : 'bought'} ${t.shares} ${t.ticker} at $${t.price_usd}.`;
        _setTradeFeedback(warnings.length ? `${msg} ⚠️ ${warnings.join(' ')}` : msg, warnings.length ? 'text-yellow' : 'text-green');
        ['trade-ticker', 'trade-shares', 'trade-price', 'trade-fee', 'trade-fx', 'trade-when', 'trade-note'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        await loadTrades();
        await fetchPortfolio(true);
        if (typeof pollData === 'function') await pollData();
        if (typeof refreshQuantAnalyticsLive === 'function') await refreshQuantAnalyticsLive({ force: true });
    } catch (err) {
        _setTradeFeedback((err && err.message) || 'Could not record trade', 'text-red');
    } finally {
        if (btn) btn.disabled = false;
    }
}

if (dTradeForm) dTradeForm.addEventListener('submit', submitTrade);
if (dTradeFilter) dTradeFilter.addEventListener('change', renderTradeRows);
if (dTradeGroup) {
    try { dTradeGroup.checked = localStorage.getItem('gem_trade_group_by_month') === '1'; } catch (_) {}
    dTradeGroup.addEventListener('change', () => {
        try { localStorage.setItem('gem_trade_group_by_month', dTradeGroup.checked ? '1' : '0'); } catch (_) {}
        renderTradeRows();
    });
}
if (dTradesBody) {
    dTradesBody.addEventListener('click', (e) => {
        const editBtn = e.target.closest && e.target.closest('.trade-edit-btn');
        if (editBtn) {
            _tradeEditingId = _tradeEditingId === editBtn.dataset.trade ? null : editBtn.dataset.trade;
            renderTradeRows();
            const form = dTradesBody.querySelector('.trade-edit-form');
            if (form) {
                _tradeEditPreview(form);
                const input = form.querySelector('.trade-edit-price');
                if (input) input.focus();
            }
            return;
        }
        if (e.target.closest && e.target.closest('.trade-edit-cancel')) {
            _tradeEditingId = null;
            renderTradeRows();
            return;
        }
        const delBtn = e.target.closest && e.target.closest('.trade-edit-delete');
        if (delBtn) {
            _deleteTrade(delBtn.closest('.trade-edit-form'));
            return;
        }
        const btn = e.target.closest && e.target.closest('.trade-month-btn');
        if (!btn) return;
        _tradeMonthToggles.set(btn.dataset.month, btn.getAttribute('aria-expanded') !== 'true');
        renderTradeRows();
    });
    dTradesBody.addEventListener('input', (e) => {
        const editForm = e.target.closest && e.target.closest('.trade-edit-form');
        if (editForm) _tradeEditPreview(editForm);
    });
    dTradesBody.addEventListener('change', (e) => {
        const editForm = e.target.closest && e.target.closest('.trade-edit-form');
        if (editForm) _tradeEditPreview(editForm);
    });
    dTradesBody.addEventListener('submit', (e) => {
        const editForm = e.target.closest && e.target.closest('.trade-edit-form');
        if (!editForm) return;
        e.preventDefault();
        _submitTradeEdit(editForm);
    });
}
loadTrades();

window.loadTrades = loadTrades;
window.renderTrades = renderTrades;
window.buildTradePayload = buildTradePayload;
window.submitTrade = submitTrade;
