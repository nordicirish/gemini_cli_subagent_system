// Portfolio Positions, KPI/Command Strips & Quant Health Renderer: single owner of the
// Today command-strip valuation totals, Portfolio KPI summary strip, sortable Positions table
// (with unsaved Edit Holdings preview & sector flow cells), and Portfolio Health / Decision
// Backtest panel.
// Loaded after portfolio.js and before app.js so all functions and lexical bindings
// (_positionsInput, _lastPositions) are defined before app.js init() and sector_rotation.js.
//
// Uses from portfolio.js / app.js / sector_rotation.js, only inside runtime functions:
// currentEurUsdRate, pendingDeletedHoldings, liveUsdPrice, _escAlertHtml, _stripRuleIds,
// _friendlyEnum, _friendlyRegimeLabel, _newBuyLimitText, _inTickerOrder, _setNavBadge,
// _getSectorRotationStatus, openSectorRotationView, updateMacroCalendarPill,
// updateVolatilityRegimePill, renderActionBrief, _lastQuantAnalytics, _lastRenderState,
// _lastAnalyticsError, _draggedRow, SECTOR_ROT_PHASE_META, _rotDisplayFlow, _rotTrendInfo,
// _rotQuadMeta, _fmtSignedInt, _fmtSignedPct.

let _lastPositions = null;

function _paEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _paSetClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) el.classList.add(cls);
    else el.classList.remove(cls);
}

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

// F-17: Duplicate "⚡ TICKER Plan" pills removed from the Command Strip (held rows in the Market
// Table and Portfolio Health already provide Plan buttons). Keep the helper so callers stay safe.
function _renderCommandStripPlanButtons(_positions) {
    const actionsEl = document.getElementById('cmd-strip-actions');
    if (!actionsEl) return;
    if (actionsEl._planButtonsHtml === '') return;
    actionsEl._planButtonsHtml = '';
    actionsEl.innerHTML = '';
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
    const unsavedNote = adjusted ? ' · includes unsaved holdings edits (Save changes to confirm)' : '';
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
        const cashEurNum = cashEurInput && cashEurInput.value !== '' ? Number(cashEurInput.value) : NaN;
        const fxRate = typeof currentEurUsdRate !== 'undefined' ? Number(currentEurUsdRate) : NaN;
        const usdFormatted = (Number.isFinite(cashEurNum) && Number.isFinite(fxRate) && fxRate > 0)
            ? `$${(cashEurNum * fxRate).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
            : (usdTxt && usdTxt !== '—'
                ? (Number.isFinite(Number(usdTxt.replace(/[^0-9.-]/g, '')))
                    ? `$${Number(usdTxt.replace(/[^0-9.-]/g, '')).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                    : usdTxt)
                : '');
        if (eurTxt && eurTxt !== '—') {
            cashEl.textContent = usdFormatted ? `${usdFormatted} (${eurTxt})` : eurTxt;
        } else if (usdFormatted) {
            cashEl.textContent = usdFormatted;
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
    const isYieldCaution = (v) => {
        const rid = String((v && v.rule_id) || '').toUpperCase();
        const act = String((v && v.action) || '').toUpperCase();
        return rid === 'IEF_YIELD_ALERT' || act === 'YIELDS_RISING_RISK';
    };
    const vetoes = allVetoes.filter((v) => !isYieldCaution(v));
    const yieldAlerts = allVetoes.filter(isYieldCaution);

    refreshCommandStripTotals(positions, Array.isArray(data.positions));

    if (vetoEl) {
        if (vetoes.length > 0) {
            vetoEl.textContent = String(vetoes.length);
            vetoEl.className = 'cmd-veto-badge active';
            const parts = vetoes.map((v) => _stripRuleIds(v.reason || v.action || 'Risk guard active'));
            if (yieldAlerts.length > 0) {
                parts.push(`Plus ${yieldAlerts.length} bond/yield caution(s)`);
            }
            vetoEl.title = parts.join(' | ');
        } else if (yieldAlerts.length > 0) {
            vetoEl.textContent = '0 · Yield warn';
            vetoEl.className = 'cmd-veto-badge warn';
            vetoEl.title = `No hard trade vetoes; ${yieldAlerts.length} bond/yield caution active: `
                + yieldAlerts.map((v) => _stripRuleIds(v.reason || v.action || 'Bond yields rising')).join(' | ');
        } else {
            vetoEl.textContent = '0';
            vetoEl.className = 'cmd-veto-badge clear';
            vetoEl.title = 'No global risk vetoes active';
        }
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
    const when = p._priceAsOf ? ` (${_paEscHtml(String(p._priceAsOf))})` : '';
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
    const rotStatus = _getSectorRotationStatus();
    if (!sym || !rotStatus) return null;
    const map = rotStatus.ticker_sectors;
    if (map && typeof map === 'object' && Object.prototype.hasOwnProperty.call(map, sym)) {
        const entry = map[sym];
        if (entry && typeof entry === 'object') return entry;
    }
    const sectors = rotStatus.sectors;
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
    const secEsc = _paEscHtml(secRaw);
    const shortEsc = _paEscHtml(String(info.short_label || secRaw));
    const etfEsc = info.etf ? _paEscHtml(String(info.etf)) : '';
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
        const rotStatus = _getSectorRotationStatus();
        const heldWarnList = rotStatus && Array.isArray(rotStatus.held_outflow_warnings) ? rotStatus.held_outflow_warnings : [];
        const has5dOutflowWarn = flowScore >= 0 && heldWarnList.some((w) => String((w && w.sector) || '').toLowerCase() === secRaw.toLowerCase());
        const outflow5dBadge = has5dOutflowWarn
            ? '<span class="rot-outflow-5d-badge" title="5D short-term sector outflow warning active even though 40D RRG flow is positive">5D ↓</span>'
            : '';
        const trendHtml = delta5 === null
            ? ''
            : `<span class="pos-sector-trend ${tm.cls}">${tm.arrow} ${_fmtSignedInt(delta5)}</span>`;
        const flowWord = flowScore > 0 ? 'rotating in' : (flowScore < 0 ? 'rotating out' : 'no net flow');
        const tipEsc = _paEscHtml(
            `${secRaw}${info.etf ? ` (${info.etf})` : ''} · ${pm.label} · Flow ${_fmtSignedInt(flowScore)} (${df.basis === 'scaled' ? `vs own history${qm ? `, ${qm.label}` : ''}` : (df.basis === '3d' ? `3-day avg, today ${_fmtSignedInt(df.raw)}` : 'today only')}; ${flowWord})`
            + `${delta5 === null ? '' : ` · ${ti.kind === 'momentum' ? 'momentum' : '5D trend'} ${tm.word} ${_fmtSignedInt(delta5)}`}`
            + `${has5dOutflowWarn ? ' · 5D short-term outflow warning active' : ''}`
            + ` · 5D vs SPY ${_fmtSignedPct(info.rs_5d_pct, 2)} · Click to inspect sector rotation`
        );
        return `<td class="pos-sector-cell" title="${tipEsc}">`
            + `<button type="button" class="pos-sector-link" data-pos-sector-jump="${secEsc}"><span class="pos-sector-name">${shortEsc}</span>${etfHtml}</button>`
            + `<span class="pos-sector-strength"><span class="rot-flow-bar pos-sector-bar" aria-hidden="true"><span class="rot-flow-fill ${fillCls}" style="${flowFillStyle}"></span></span>`
            + `<span class="pos-sector-score ${flowScore > 0 ? 'rot-phase-leading' : (flowScore < 0 ? 'rot-phase-lagging' : 'rot-phase-neutral')}">${_fmtSignedInt(flowScore)}</span>${trendHtml}${outflow5dBadge}</span></td>`;
    }
    const tipEsc = _paEscHtml(`${secRaw}${info.etf ? ` (${info.etf})` : ''} · Sector rotation data unavailable`);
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
        _paSetClass(btn, 'is-sorted', Boolean(on));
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
    if (typeof _setNavBadge === 'function') _setNavBadge('portfolio', list.length, `${list.length} holding${list.length === 1 ? '' : 's'}`);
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
        const sym = _paEscHtml(p.ticker || '');
        const f = _positionFigures(p);
        const weight = f.mv !== null && totalMv > 0 ? (f.mv / totalMv) * 100 : null;
        const unsaved = Boolean(p._unsaved);
        const unsavedTitle = p._new
            ? 'New holding — not saved yet. Enter a WAC (> 0) and Save changes to confirm'
            : 'Includes unsaved share/WAC edits — Save changes to confirm';
        const rowAttrs = unsaved ? ` class="positions-row-unsaved" title="${unsavedTitle}"` : '';
        const unsavedTag = unsaved ? `<span class="positions-unsaved-tag">${p._new ? 'new' : 'unsaved'}</span>` : '';
        const mandList = Array.isArray(p.triggered_mandates) ? p.triggered_mandates : [];
        const mandHtml = mandList.length
            ? ` <span class="quant-mandate-pill" title="${_paEscHtml(mandList.map((m) => _stripRuleIds(m.detail || '')).filter(Boolean).join(' | '))}">${_paEscHtml([...new Set(mandList.map((m) => _friendlyEnum(m.action) || 'Risk rule triggered'))].join(', '))}</span>`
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

// Release picked in "Reaction to Past Events"; null follows the next scheduled release.
let _eventReactionPick = null;
const EVENT_REACTION_LABELS = [
    ['FOMC Rate Decision', 'Fed'],
    ['US CPI', 'CPI'],
    ['Non-Farm Payrolls', 'Jobs'],
    ['Core PCE', 'PCE'],
];

function _eventReactionsHtml(reactions) {
    const r = reactions && typeof reactions === 'object' ? reactions : null;
    if (!r || !r.available || !r.events) {
        return `<div class="empty-msg">${_paEscHtml((r && r.reason) || 'Past event moves not loaded yet')}</div>`;
    }
    const shown = EVENT_REACTION_LABELS.filter(([name]) => Array.isArray(r.events[name]) && r.events[name].length);
    if (!shown.length) return '<div class="empty-msg">No past releases in the price history yet</div>';
    const has = (name) => shown.some(([n]) => n === name);
    const pick = has(_eventReactionPick) ? _eventReactionPick : (has(r.next_event) ? r.next_event : shown[0][0]);
    const num = (v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v));
    const size = (v) => (v === null ? '—' : `±${v.toFixed(1)}%`);
    const buttons = shown.map(([name, label]) => `<button type="button" class="table-view-btn${name === pick ? ' active' : ''}" data-event-pick="${_paEscHtml(name)}" aria-pressed="${name === pick ? 'true' : 'false'}" title="${_paEscHtml(name)}${name === r.next_event ? ' (next scheduled release)' : ''}">${label}${name === r.next_event ? ' · next' : ''}</button>`).join('');
    const tables = shown.map(([name]) => {
        const rows = r.events[name].map((row) => {
            const typical = num(row.typical_move_pct);
            const normal = num(row.normal_move_pct);
            const next = num(row.next_5d_pct);
            const up = num(row.up);
            const big = typical !== null && normal !== null && normal > 0 && typical >= normal * 1.5;
            const nextTxt = next === null ? '—' : `${next > 0 ? '+' : (next < 0 ? '−' : '')}${Math.abs(next).toFixed(1)}%`;
            return `<tr><td>${_paEscHtml(row.ticker)}</td><td class="${big ? 'risk-vol-high' : ''}">${size(typical)}</td><td>${size(normal)}</td>`
                + `<td>${up === null ? '—' : `${up} of ${Number(row.releases)}`}</td><td>${nextTxt}</td></tr>`;
        }).join('');
        return `<div class="colab-tail-risk-table-wrap" data-event-table="${_paEscHtml(name)}"${name === pick ? '' : ' hidden'}><table class="colab-tail-risk-table quant-risk-table" aria-label="Moves on past ${_paEscHtml(name)} days"><thead><tr>
            <th>Ticker</th>
            <th title="Middle value of how far the stock moved on release days, up or down (close to close)">Release</th>
            <th title="The same for days without one of these four releases">Normal</th>
            <th title="How many release days the stock closed higher">Up</th>
            <th title="Middle value of the change over the five trading days after the release day">Next 5d</th>
        </tr></thead><tbody>${rows}</tbody></table></div>`;
    }).join('');
    const asOf = /^\d{4}-\d{2}-\d{2}$/.test(String(r.as_of || '')) ? ` · daily closes to ${r.as_of}` : '';
    return `<div class="table-view-toggle event-reaction-picker" role="group" aria-label="Past event">${buttons}</div>${tables}`
        + `<div class="empty-msg">Past two years at most: a small sample, not a forecast${asOf}</div>`;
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

    const volState = _paEscHtml(_friendlyRegimeLabel(regime.volatility_state || 'UNKNOWN'));
    const permTags = [
        ['Breakout', Boolean(perm.Momentum_Breakouts) && !a3Blocked.has('MOMENTUM_BREAKOUT')],
        ['EP', Boolean(perm.Episodic_Pivots) && !a3Blocked.has('EPISODIC_PIVOT')],
        ['Long Pullback', Boolean(perm.Long_Pullback_Continuations)],
        ['Short Pullback', Boolean(perm.Short_Pullback_Continuations)],
        ['Mean-Rev', Boolean(perm.Mean_Reversion)],
    ].map(([label, ok]) => `<span class="quant-perm-tag ${ok ? 'allowed' : 'blocked'}">${ok ? '✓' : '✕'} ${label}</span>`).join('');
    const buyLimitText = _newBuyLimitText(buyLimits);
    const buyLimitHtml = buyLimitText
        ? `<div class="quant-veto-item" id="quant-new-buy-limit" style="margin-top: 4px;">🏦 ${_paEscHtml(buyLimitText)}</div>`
        : '';

    let macroRowHtml = '';
    if (macroCal && macroCal.next_event) {
        const ne = macroCal.next_event;
        const cls = macroCal.shield_active ? 'quant-veto-item' : 'quant-ok-line';
        const prefix = macroCal.shield_active ? '🛡️ Shield Active (-50% stops)' : '📅 Clear';
        macroRowHtml = `<div class="${cls}" style="margin-top: 4px;">${prefix} · ${_paEscHtml(ne.name)} (${_paEscHtml(String(ne.hours_away))}h)</div>`;
    }

    const isYieldVeto = (v) => {
        const rid = String((v && v.rule_id) || '').toUpperCase();
        const act = String((v && v.action) || '').toUpperCase();
        return rid === 'IEF_YIELD_ALERT' || act === 'YIELDS_RISING_RISK';
    };
    const vetoesHtml = vetoes.length
        ? vetoes.map((v) => {
            const msg = _paEscHtml(_stripRuleIds(v.reason || _friendlyEnum(v.action) || 'Risk guard active'));
            if (isYieldVeto(v)) {
                return `<div class="quant-veto-item is-yield-caution">📉 Yield warning: ${msg} <span class="text-muted">(advisory caution)</span></div>`;
            }
            return `<div class="quant-veto-item">⚠️ Hard veto: ${msg}</div>`;
        }).join('')
        : '<div class="quant-ok-line">✓ No active global vetoes</div>';

    const tranchesHtml = positions.length
        ? positions.map((p) => {
            const sym = _paEscHtml(p.ticker || '');
            const tr = p.tranches || {};
            const t25 = tr['25pct'];
            const t50 = tr['50pct'];
            const mand = Array.isArray(p.triggered_mandates) ? p.triggered_mandates : [];
            const mandBadge = mand.length
                ? ` <span class="quant-mandate-pill" title="${_paEscHtml(mand.map(m => _stripRuleIds(m.detail || '')).filter(Boolean).join(' | '))}">${_paEscHtml([...new Set(mand.map(m => _friendlyEnum(m.action) || 'Risk rule triggered'))].join(', '))}</span>`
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
            const sym = _paEscHtml(w.ticker || '');
            const rawSetup = String(w.setup || 'RANGE_WAIT');
            const shortSetup = _paEscHtml(rawSetup.replace('PULLBACK_CONTINUATION', 'PULLBACK').replace('MOMENTUM_BREAKOUT', 'BREAKOUT').replace('EPISODIC_PIVOT', 'EP').replace('MEAN_REVERSION', 'MEAN_REV').replace('RANGE_WAIT', 'WAIT'));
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
    let btFullHtml = '<div class="empty-msg">Backtest awaiting logged trades</div>';
    let btSummaryHtml = '<div class="empty-msg">Backtest awaiting logged trades</div>';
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
        const dist = bt.return_distribution && typeof bt.return_distribution === 'object' ? bt.return_distribution : {};

        const metaParts = [];
        if (bt.eval_date_start && bt.eval_date_end) {
            metaParts.push(`${_paEscHtml(bt.eval_date_start)} → ${_paEscHtml(bt.eval_date_end)}`);
        }
        const scopeLabel = loggedCnt > 0
            ? (evalCnt < loggedCnt ? `Subset (${evalCnt}/${loggedCnt} logged)` : `Full logged set (${evalCnt}/${loggedCnt})`)
            : 'No logged recommendations';
        metaParts.push(scopeLabel);
        metaParts.push(`Pending ${pendCnt} · Excl ${exclCnt}${unexamCnt ? ` · Unexam ${unexamCnt}` : ''}`);
        const neffVal = stats.effective_independent_count != null ? Number(stats.effective_independent_count) : null;
        const clustersVal = stats.overlapping_window_clusters != null ? Number(stats.overlapping_window_clusters) : null;
        const neff = neffVal != null ? ` · Neff=${neffVal}` : '';
        const clustersTxt = clustersVal != null ? ` (${clustersVal} non-overlapping cluster${clustersVal === 1 ? '' : 's'})` : '';
        const hasCi = Array.isArray(stats.hit_rate_ci95_pct) && stats.hit_rate_ci95_pct.length === 2;
        if (hasCi) {
            const ciTxt = `Hoeffding 95% CI ${Number(stats.hit_rate_ci95_pct[0]).toFixed(1)}%–${Number(stats.hit_rate_ci95_pct[1]).toFixed(1)}%`;
            const qual = stats.hit_rate_ci95_spans_50 ? ' (spans 50%, small-sample)' : '';
            metaParts.push(`${ciTxt}${qual}${neff}${clustersTxt} (conditional on disjoint-cluster independence; macro autocorrelation may persist)`);
        } else if (evalCnt > 0) {
            metaParts.push(`Hoeffding 95% CI unavailable (insufficient non-overlapping market windows)${neff}${clustersTxt}`);
        }

        // Prominent plain-English sample-sufficiency banner outside <details> (F-10)
        let cautionHtml = '';
        if (evalCnt > 0) {
            if ((neffVal != null && neffVal < 10) || !hasCi) {
                cautionHtml = `<div class="quant-bt-caution">⚠ Small independent sample (Neff=${neffVal != null ? neffVal : '—'} across ${clustersVal != null ? clustersVal : '—'} non-overlapping window(s)) — historical hit rate is not statistically predictive; ${hasCi ? `95% Hoeffding CI ${Number(stats.hit_rate_ci95_pct[0]).toFixed(1)}%–${Number(stats.hit_rate_ci95_pct[1]).toFixed(1)}%` : '95% Hoeffding CI unavailable'}.</div>`;
            } else if (stats.hit_rate_ci95_spans_50) {
                cautionHtml = `<div class="quant-bt-caution">⚠ 95% Hoeffding CI (${Number(stats.hit_rate_ci95_pct[0]).toFixed(1)}%–${Number(stats.hit_rate_ci95_pct[1]).toFixed(1)}%) spans 50% (Neff=${neffVal}) — not distinguishable from chance.</div>`;
            } else {
                cautionHtml = `<div class="quant-bt-info">95% Hoeffding CI ${Number(stats.hit_rate_ci95_pct[0]).toFixed(1)}%–${Number(stats.hit_rate_ci95_pct[1]).toFixed(1)}% · Neff=${neffVal}</div>`;
            }
        }

        // Risk & return distribution strip outside <details> using existing API fields (F-10)
        const mfeVal = bt.avg_directional_mfe_pct;
        const maeVal = bt.avg_directional_mae_pct != null ? bt.avg_directional_mae_pct : bt.avg_mae_pct;
        const medVal = dist.median_net_directional_5d_pct;
        const p10Val = dist.p10_net_directional_5d_pct;
        const p90Val = dist.p90_net_directional_5d_pct;
        const worstVal = dist.worst_net_directional_5d_pct;
        const bestVal = dist.best_net_directional_5d_pct;
        const distHtml = (mfeVal != null || maeVal != null || medVal != null || p10Val != null || worstVal != null)
            ? `<div class="quant-bt-dist">
                    <div><span>Avg MFE</span><strong>${_fmtSignedPct(mfeVal)}</strong></div>
                    <div><span>Avg MAE</span><strong>${_fmtSignedPct(maeVal)}</strong></div>
                    <div><span>Median Net 5D</span><strong>${_fmtSignedPct(medVal)}</strong></div>
                    <div><span>P10 / P90</span><strong>${_fmtSignedPct(p10Val)} / ${_fmtSignedPct(p90Val)}</strong></div>
                    <div><span>Worst / Best</span><strong>${_fmtSignedPct(worstVal)} / ${_fmtSignedPct(bestVal)}</strong></div>
               </div>`
            : '';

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

        const frictionNote = (fm.us_round_trip_pct != null && Number.isFinite(Number(fm.us_round_trip_pct)))
            ? `Friction ${Number(fm.us_round_trip_pct).toFixed(2)}% RT (${fm.excludes_min_fee_floor === false ? 'incl. min-fee floor' : 'excl. min-fee floor'})`
            : '';
        const basisParts = [
            'Hypothetical 5D forward returns (not realized portfolio P&L)',
            `Raw 5D asset ${_fmtSignedPct(bt.avg_ret_5d_pct)}`,
            `Gross Dir 5D ${_fmtSignedPct(bt.avg_gross_directional_ret_5d_pct)}`,
        ];
        if (frictionNote) basisParts.push(frictionNote);

        const byActEntries = bt.by_action && typeof bt.by_action === 'object' ? Object.entries(bt.by_action) : [];
        const byActHtml = byActEntries.length
            ? `<div class="empty-msg">${byActEntries.map(([act, st]) => {
                const cnt = Number((st && st.count) || 0);
                const hr = st && st.hit_rate_pct != null ? `${Number(st.hit_rate_pct).toFixed(0)}%` : '—';
                const nd = _fmtSignedPct(st ? st.avg_net_directional_ret_5d_pct : null);
                return `${_paEscHtml(act)} (n=${cnt}): ${hr} hit, Net Dir ${nd}`;
            }).join(' · ')}</div>`
            : '';
        const coverageHtml = coverageParts.length ? `<div class="empty-msg">${coverageParts.join(' · ')}</div>` : '';

        btFullHtml = `${cautionHtml}<div class="quant-backtest-grid">
                <div><span>Eval / Logged</span><strong>${evalCnt} / ${loggedCnt}</strong></div>
                <div><span>Hit% vs SPY</span><strong>${bt.hit_rate_pct != null ? `${Number(bt.hit_rate_pct).toFixed(1)}%` : '—'}</strong></div>
                <div><span>Dir 5D vs SPY</span><strong>${_fmtSignedPct(bt.avg_directional_vs_spy_5d_pct)}</strong></div>
                <div><span>Net Dir 5D</span><strong>${_fmtSignedPct(bt.avg_net_directional_ret_5d_pct)}</strong></div>
           </div>
           ${distHtml}
           <div class="quant-bt-disclaimer">Hypothetical 5D forward returns (not realized portfolio P&amp;L) · ${scopeLabel}${frictionNote ? ` · ${frictionNote}` : ''} · S_A measures council consensus, not win probability</div>
           <details class="quant-bt-details">
                <summary>Statistical methodology, coverage &amp; S_A notes</summary>
                <div class="empty-msg">${metaParts.join(' · ')}</div>
                ${coverageHtml}
                <div class="empty-msg">${basisParts.join(' · ')}</div>
                ${byActHtml}
           </details>`;

        const hitSummary = bt.hit_rate_pct != null ? `${Number(bt.hit_rate_pct).toFixed(1)}%` : '—';
        btSummaryHtml = `<div class="quant-bt-summary-row">
                <span>Eval ${evalCnt}/${loggedCnt} · Hit ${hitSummary} vs SPY · Net Dir 5D ${_fmtSignedPct(bt.avg_net_directional_ret_5d_pct)}${neff}</span>
                <button type="button" class="glow-btn outline mini" data-open-backtest-research="1">Open Decision Backtest in Research →</button>
           </div>`;
    }

    const researchBtBody = document.getElementById('research-decision-backtest-body');
    if (researchBtBody) researchBtBody.innerHTML = btFullHtml;

    const risk = data.portfolio_risk && typeof data.portfolio_risk === 'object' ? data.portfolio_risk : null;
    let riskHtml = `<div class="empty-msg">${_paEscHtml((risk && risk.reason) || 'Portfolio risk not loaded yet')}</div>`;
    if (risk && risk.available) {
        const volSummary = [];
        if (risk.annual_volatility_pct != null && Number.isFinite(Number(risk.annual_volatility_pct))) {
            volSummary.push(`<span>Annualised vol <strong>${Number(risk.annual_volatility_pct).toFixed(1)}%</strong></span>`);
        }
        if (risk.average_correlation != null && Number.isFinite(Number(risk.average_correlation))) {
            volSummary.push(`<span>Avg correlation <strong>${Number(risk.average_correlation).toFixed(2)}</strong></span>`);
        }
        const optNum = (v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v));
        const signedPct = (v) => `${v > 0 ? '+' : (v < 0 ? '−' : '')}${Math.abs(v).toFixed(1)}%`;
        const bookBeta = optNum(risk.sp500_beta);
        if (bookBeta !== null) {
            volSummary.push(`<span title="Beta ${bookBeta.toFixed(2)}: how your holdings together have moved for each 1% move of the S&amp;P 500 (SPY) over about six months. Cash is not included.">If the S&amp;P 500 falls 1%, holdings tend to move <strong>${signedPct(-bookBeta)}</strong></span>`);
        }
        const worst = risk.worst_1y_fall && typeof risk.worst_1y_fall === 'object' ? risk.worst_1y_fall : null;
        const worstPct = worst ? optNum(worst.pct) : null;
        if (worstPct !== null) {
            const span = Number(worst.sessions) >= 250 ? 'past year' : `past ${Number(worst.sessions)} trading days`;
            volSummary.push(`<span title="The largest fall from a high to a later low if you had held today's share counts all that time. Only days when every measured holding was trading are counted.">Worst fall, ${span} <strong>${signedPct(worstPct)}</strong></span>`);
        }
        const summaryBar = volSummary.length ? `<div class="quant-risk-summary">${volSummary.join(' · ')}</div>` : '';
        const holdingRows = risk.holdings.map((h) => {
            const beta = optNum(h.sp500_beta);
            const below = optNum(h.below_1y_high_pct);
            const rank = optNum(h.vol_rank_pct);
            const rankWord = rank === null ? '—' : (rank >= 80 ? 'High' : (rank <= 20 ? 'Low' : 'Normal'));
            const rankTip = rank === null ? 'Not enough price history' : `20-day volatility is higher than or equal to ${rank.toFixed(0)}% of its readings over the past year`;
            return `<tr><td>${_paEscHtml(h.ticker)}</td><td>${Number(h.weight_pct).toFixed(0)}%</td><td>${Number(h.risk_share_pct).toFixed(0)}%</td>`
                + `<td>${beta === null ? '—' : beta.toFixed(2)}</td><td>${below === null ? '—' : signedPct(below)}</td>`
                + `<td class="${rank !== null && rank >= 80 ? 'risk-vol-high' : ''}" title="${rankTip}">${rankWord}${rank === null ? '' : ` ${rank.toFixed(0)}`}</td></tr>`;
        }).join('');
        const rows = `<div class="colab-tail-risk-table-wrap"><table class="colab-tail-risk-table quant-risk-table" aria-label="Risk per holding"><thead><tr>
            <th>Ticker</th>
            <th title="Share of your holdings' value">Value</th>
            <th title="Share of your holdings' total risk">Risk</th>
            <th title="How much the stock has moved for each 1% move of the S&amp;P 500 (SPY), over about six months. 1.5 means about 1.5%.">Beta</th>
            <th title="Latest daily close compared with the highest close of the past year">From high</th>
            <th title="How jumpy the stock is now compared with its own past year: 0 is its calmest, 100 its most volatile">Volatility</th>
        </tr></thead><tbody>${holdingRows}</tbody></table></div>`;
        const pairs = Array.isArray(risk.most_correlated) ? risk.most_correlated.slice(0, 3) : [];
        const top = pairs[0];
        const extraPairs = pairs.slice(1);
        const topHtml = top
            ? `<div class="quant-ok-line">Most alike: ${_paEscHtml(top.tickers.join(' and '))} (correlation ${Number(top.correlation).toFixed(2)})</div>`
            : '';
        const extraPairsHtml = extraPairs.length
            ? `<details class="quant-corr-details"><summary>More correlated pairs (${extraPairs.length})</summary>${extraPairs.map((pair) =>
                `<div class="empty-msg">${_paEscHtml(pair.tickers.join(' and '))} (correlation ${Number(pair.correlation).toFixed(2)})</div>`
            ).join('')}</details>`
            : '';
        const missing = Array.isArray(risk.not_measured) && risk.not_measured.length
            ? `<div class="empty-msg">Not measured: ${_paEscHtml(risk.not_measured.join(', '))}</div>`
            : '';
        const asOf = /^\d{4}-\d{2}-\d{2}$/.test(String(risk.as_of || '')) ? `<div class="empty-msg">Daily closes to ${risk.as_of}</div>` : '';
        riskHtml = `${summaryBar}${rows}${topHtml}${extraPairsHtml}${missing}${asOf}`;
    }

    const eventHtml = _eventReactionsHtml(data.event_reactions);

    // Compact sector concentration roll-up (authoritative position weights joined with existing sector mapping).
    let sectorExpHtml = '';
    if (positions.length && _getSectorRotationStatus()) {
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
                    `<div class="quant-setup-row"><span><strong>${_paEscHtml(sec)}</strong> <span class="text-muted">(${_paEscHtml(info.syms.join(', '))})</span></span><span>${info.pct.toFixed(0)}%</span></div>`
                ).join('');
                const unmappedPct = unmapped.reduce((acc, u) => acc + u.pct, 0);
                const unmappedRow = unmapped.length
                    ? `<div class="empty-msg">Unmapped sector (${unmappedPct.toFixed(0)}%): ${_paEscHtml(unmapped.map((u) => u.sym).join(', '))}</div>`
                    : '';
                sectorExpHtml = `<div class="quant-section" id="quant-sector-exposure"><div class="quant-section-title">Sector Exposure</div>${secRows}${unmappedRow}</div>`;
            }
        }
    }

    const analyticsWarnBanner = (typeof _lastAnalyticsError !== 'undefined' && _lastAnalyticsError)
        ? `<div class="quant-veto-item quant-error-banner">⚠️ Refresh failed (${_paEscHtml(_lastAnalyticsError)}) — showing last loaded snapshot. <button type="button" class="glow-btn outline mini" data-retry-analytics="true">↻ Retry</button></div>`
        : '';

    // F-21: advisory side-by-side comparison of deterministic 5-state rule regime vs 4-state HMM.
    const hmmData = data.colab_regime_hmm && typeof data.colab_regime_hmm === 'object' ? data.colab_regime_hmm : null;
    const hmmValid = Boolean(hmmData && hmmData.loaded && Number(hmmData.sessions_used || 0) > 0);
    const hmmStateLbl = hmmValid ? _paEscHtml(String(hmmData.current_state || 'UNKNOWN').replace(/_/g, ' ')) : 'Unavailable';
    const hmmSubTxt = hmmValid
        ? `${Number(hmmData.p_stress_or_crisis_5d_pct || 0).toFixed(0)}% 5d stress/crisis odds · Advisory — rules govern sizing`
        : 'Run Regime HMM in Research · Advisory — rules govern sizing';
    const regimeCompareHtml = `
        <div id="quant-regime-comparison" class="quant-regime-comparison">
            <div class="regime-compare-card">
                <div class="regime-compare-head"><span>Rule Engine (5-State)</span><span class="quant-perm-tag allowed">Authoritative</span></div>
                <div class="regime-compare-val">${volState}</div>
                <div class="regime-compare-sub">Sets permissions &amp; sizing</div>
            </div>
            <div class="regime-compare-card">
                <div class="regime-compare-head"><span>Colab HMM (4-State)</span><span class="rule-ref-tag">Advisory</span></div>
                <div class="regime-compare-val">${hmmStateLbl}</div>
                <div class="regime-compare-sub">${hmmSubTxt}</div>
            </div>
        </div>`;

    panel.innerHTML = `
        ${analyticsWarnBanner}
        <div class="quant-top-row">
            <div class="quant-section">
                <div class="quant-section-title">Regime: <strong>${volState}</strong></div>
                <div class="quant-perm-grid">${permTags}</div>
                ${regimeCompareHtml}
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
                <div class="quant-section" id="quant-event-reactions">
                    <div class="quant-section-title">Reaction to Past Events</div>
                    ${eventHtml}
                </div>
                <details class="quant-trim-details">
                    <summary class="quant-section-title">Quick Trim Sizing (${positions.length} holding${positions.length === 1 ? '' : 's'})</summary>
                    ${tranchesHtml}
                </details>
            </div>
        </div>
        <div class="quant-section quant-bottom-section">
            <div class="quant-section-title">Decision Backtest</div>
            ${btSummaryHtml}
        </div>
    `;
    if (typeof renderActionBrief === 'function') renderActionBrief(typeof _lastRenderState !== 'undefined' ? _lastRenderState : null, data);
}

(function _bindPositionsAnalyticsDom() {
    document.addEventListener('click', (ev) => {
        const eventBtn = ev.target && ev.target.closest ? ev.target.closest('#quant-event-reactions [data-event-pick]') : null;
        if (eventBtn) {
            _eventReactionPick = eventBtn.dataset.eventPick;
            document.querySelectorAll('#quant-event-reactions [data-event-pick]').forEach((b) => {
                const on = b.dataset.eventPick === _eventReactionPick;
                if (on) b.classList.add('active'); else b.classList.remove('active');
                b.setAttribute('aria-pressed', on ? 'true' : 'false');
            });
            document.querySelectorAll('#quant-event-reactions [data-event-table]').forEach((t) => {
                t.hidden = t.dataset.eventTable !== _eventReactionPick;
            });
            return;
        }
        const btn = ev.target && ev.target.closest ? ev.target.closest('#positions-table [data-pos-sort]') : null;
        if (btn) { cyclePositionsSort(btn.dataset.posSort); return; }
        const secJump = ev.target && ev.target.closest ? ev.target.closest('#positions-table [data-pos-sector-jump]') : null;
        if (secJump) { openSectorRotationView(secJump.getAttribute('data-pos-sector-jump')); return; }
        const btJump = ev.target && ev.target.closest ? ev.target.closest('[data-open-backtest-research]') : null;
        if (btJump) {
            if (typeof setWorkspaceView === 'function') setWorkspaceView('research');
            const target = document.getElementById('research-decision-backtest-card');
            if (target && typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'start' });
        }
    });
})();

window.cyclePositionsSort = cyclePositionsSort;
window.refreshCommandStripTotals = refreshCommandStripTotals;
window.renderPortfolioCommandStrip = renderPortfolioCommandStrip;
window.renderPositionsTable = renderPositionsTable;
window.renderQuantAnalyticsPanel = renderQuantAnalyticsPanel;

window.PositionsAnalytics = Object.freeze({
    getPositionsInput: () => _positionsInput,
    getLastPositions: () => _lastPositions,
    getSortState: () => (_posSort ? { ..._posSort } : null),
    refreshCommandStripTotals,
    renderPortfolioCommandStrip,
    renderPositionsTable,
    renderQuantAnalyticsPanel,
    cyclePositionsSort,
});
