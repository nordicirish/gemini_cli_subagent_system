// Execution & Risk Ticket Modal: single owner of the deterministic execution plan modal,
// buy-back checklist, Nordea fee breakdown, auto-refresh timer, order-text copy, and 1-click
// alert arming from plan levels.
// Loaded after portfolio.js and before app.js so all functions are defined before app.js init().
//
// Uses from app.js / alerts_monitor.js, only inside runtime functions:
// _escAlertHtml, _stripRuleIds, _newBuyLimitText, openModal, closeModal, showFeedback,
// renderAlertRules, pollData.

const API_BASE_EXEC = '/api';

function _etEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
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
        const res = await fetch(`${API_BASE_EXEC}/alerts`, {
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
        const res = await fetch(`${API_BASE_EXEC}/analytics/buyback/${encodeURIComponent(sym)}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (reqId !== _buybackReqId) return;
        const rows = (data.checks || []).map((c) => {
            const [icon, cls, word] = c.ok === true ? ['✓', 'text-green', 'Yes'] : (c.ok === false ? ['✗', 'text-red', 'No'] : ['—', 'text-muted', 'Unknown']);
            return `<tr><td><span class="${cls}">${icon} ${word}</span></td><td><strong>${_etEscHtml(c.label)}</strong></td><td style="white-space:normal">${_etEscHtml(c.detail)}</td></tr>`;
        }).join('');
        const borrowBox = document.getElementById('borrow-cost');
        if (borrowBox && data.borrow) {
            borrowBox.className = data.borrow.warn ? 'text-yellow' : 'text-muted';
            borrowBox.textContent = `${data.borrow.warn ? '⚠ ' : ''}${data.borrow.text}`;
        }
        box.innerHTML = `
            <table class="exec-ticket-table"><tbody>${rows}</tbody></table>
            <div class="text-muted" style="margin-top:6px;font-size:0.82rem;">${data.as_of_et ? `5-minute prices from ${_etEscHtml(data.as_of_et)} ET or later. ` : ''}Not a buy signal.</div>`;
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
            fetch(`${API_BASE_EXEC}/analytics/execution`),
            sym ? fetch(`${API_BASE_EXEC}/analytics/peak/${encodeURIComponent(sym)}`) : Promise.resolve(null),
        ]);
        if (execRes.status !== 'fulfilled' || !execRes.value || !execRes.value.ok) {
            throw new Error(`HTTP ${execRes.status === 'fulfilled' && execRes.value ? execRes.value.status : 'error'}`);
        }
        const plan = await execRes.value.json();
        const peakData = (peakRes.status === 'fulfilled' && peakRes.value && peakRes.value.ok)
            ? await peakRes.value.json()
            : null;
        if (run !== _execModalRun) return;
        const marketStatus = String((plan.regime && plan.regime.market_status) || '').toUpperCase();
        const isClosed = marketStatus === 'CLOSED';
        const updatedHtml = `<div id="exec-updated" class="text-muted" style="font-size:0.82rem;">Updated ${new Date().toLocaleTimeString()}.${isClosed ? ' Market is closed — paused rapid polling.' : ' Refreshes while open.'}</div>`;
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
                <div id="borrow-cost" class="${oldBorrow ? oldBorrow.className : 'text-muted'}">${oldBorrow ? _etEscHtml(oldBorrow.textContent) : 'Loading...'}</div>
            </div>
            <div class="exec-ticket-section">
                <div class="quant-section-title">🔁 Buy-back checklist</div>
                <div id="buyback-check" class="text-muted">${oldBuyback ? oldBuyback.innerHTML : 'Loading...'}</div>
            </div>`;
        if (!pos) {
            bodyEl.innerHTML = sym
                ? `<div class="empty-msg">You don't hold ${_etEscHtml(sym)}, so there is no sell plan.</div>${updatedHtml}${buybackHtml}`
                : '<div class="empty-msg">No open positions.</div>';
            _loadBuybackCheck(sym);
            return;
        }

        const pSym = _etEscHtml(pos.ticker || '');
        const stop = pos.trailing_stop || {};
        const ladder = Array.isArray(pos.fib_limit_ladder) ? pos.fib_limit_ladder : [];
        const directives = Array.isArray(pos.order_directives) ? pos.order_directives : [];

        const stopPriceStr = stop.effective_stop_price != null ? `$${Number(stop.effective_stop_price).toFixed(2)}` : '—';
        const anchorStr = stop.anchor_price != null ? `$${Number(stop.anchor_price).toFixed(2)}` : '—';
        const anchorSrcMap = { vwap: 'VWAP', prev_close: 'Prev close', live: 'Live' };
        const anchorSrcLabel = anchorSrcMap[String(stop.anchor_source || '').toLowerCase()] || '';
        const anchorDisplayLabel = anchorSrcLabel ? `Anchor (${anchorSrcLabel})` : 'Anchor';
        const distFromAnchorStr = (stop.pct_distance_from_anchor != null && Number.isFinite(Number(stop.pct_distance_from_anchor)))
            ? `${Number(stop.pct_distance_from_anchor).toFixed(2)}%`
            : '—';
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
                .map((s) => `<span class="peak-signal-chip">${_etEscHtml(s)}</span>`)
                .join('');
            const peakBtns = frLim
                ? `<div class="exec-actions-cell" style="margin-top:6px;">
                        <button type="button" class="exec-mini-btn arm" data-plan-action="arm" data-ticker="${pSym}" data-op="crosses_above" data-price="${Number(frLim)}" data-label="Predicted Daily Peak Sell">🔔 Arm Peak Sell ($${frLim})</button>
                        <button type="button" class="exec-mini-btn" data-plan-action="copy" data-order-text="${_etEscHtml(copyPeakOrd)}">📋 Copy Peak Limit</button>
                   </div>`
                : (peakZoneExceeded
                    ? '<div class="text-muted" style="margin-top:6px;font-size:0.82rem;">Price is already above today\'s predicted Peak Zone — use Trailing Stop, Scale-Out Targets, or Defensive Trim below.</div>'
                    : '');
            const earlyLimitHtml = frLim
                ? `<span title="Sell limit set 0.25% below the active Peak Zone target above current price">Early sell limit: <strong>$${frLim}</strong></span>`
                : (peakZoneExceeded
                    ? '<span title="Current price is already above today\'s predicted Peak Zone — use Trailing Stop, Scale-Out Targets, or Defensive Trim below">Early sell limit: <strong>Above Peak Zone</strong></span>'
                    : '<span title="Sell limit set 0.25% below the predicted peak so it fills before the top">Early sell limit: <strong>—</strong></span>');

            const peakInactive = isClosed || peakData.session_active === false;
            const peakBannerHtml = peakInactive
                ? '<div class="text-muted" style="margin-top:4px;font-size:0.82rem;">Historical 60d profile — market closed (intraday exhaustion timing inactive).</div>'
                : '';
            peakHtml = `
                <div class="exec-ticket-section">
                    <div class="quant-section-title">When does ${pSym} usually top out today? <span class="rule-ref-tag" title="Daily peak window &amp; exhaustion predictor, from ${Number(prof.sessions_analyzed || 0)} days of 5-minute regular-hours bars">${Number(prof.sessions_analyzed || 0)}d history</span></div>
                    ${peakBannerHtml}
                    <div class="peak-stat-grid">
                        <div><span>Typical high of day</span><strong>${_etEscHtml(prof.median_peak_time_et || '—')} ET</strong></div>
                        <div><span>Peak Window</span><strong>${_etEscHtml(prof.peak_window_start_et || '—')}–${_etEscHtml(prof.peak_window_end_et || '—')}</strong></div>
                        <div><span>Days peaking before 10:30</span><strong>${prof.pct_peaking_before_1030 != null ? `${_etEscHtml(prof.pct_peaking_before_1030)}%` : '—'}</strong></div>
                        ${prof.morning_drop_p50_pct != null
                            ? `<div title="From the high before 11:30 ET to the lowest price later that day: half of days drop at least this much, and 3 in 4 days at least ${_etEscHtml(prof.morning_drop_p25_pct)}%. Selling and buying back costs about 1% in Nordea fees, more on small trades."><span>Usual drop after morning high</span><strong>${_etEscHtml(prof.morning_drop_p50_pct)}%</strong></div>`
                            : `<div><span>Avg drop after the high</span><strong>${prof.avg_fade_from_peak_pct != null ? `${_etEscHtml(prof.avg_fade_from_peak_pct)}%` : '—'}</strong></div>`}
                    </div>
                    <div class="exec-kv-row" style="margin-top:6px;">
                        <span>Peak Zone: <strong>${zoneTxt}</strong></span>
                        ${earlyLimitHtml}
                        <span title="0–100 heuristic score: how close today's move is to running out of steam (not a probability)">Exhaustion (Heuristic): <strong>${peakInactive ? 'Inactive (closed)' : `${exScore}/100 (${_etEscHtml(exState)})`}</strong> <span class="rule-ref-tag">Heuristic</span></span>
                    </div>
                    <div class="peak-meter-track"><div class="peak-meter-fill ${exCls}" style="width:${peakInactive ? 0 : Math.max(4, Math.min(100, exScore))}%"></div></div>
                    ${sigChips ? `<div class="peak-signal-chips">${sigChips}</div>` : ''}
                    ${peakBtns}
                </div>`;
        }

        const needsLivePrice = !isClosed && (
            pos.price == null
            || (peakData && peakData.status === 'ok' && peakData.front_run_sell_limit_usd == null && !peakZoneExceeded)
        );
        const closedMsg = isClosed ? 'Market closed — live targets and trims activate when regular trading opens.' : null;
        const awaitingLabel = closedMsg || ((needsLivePrice && _retryAttempt < 8)
            ? 'Awaiting live price — auto-refreshing...'
            : null);

        // Nordea's trading and currency fees; a sale that loses 1% or more to fees is flagged.
        const afterFees = (f) => {
            if (!f) return '';
            const high = Number(f.fee_pct) >= 1;
            return `<div class="${high ? 'text-yellow' : 'text-muted'}" title="Estimated Nordea trading fee plus 0.3% currency fee${high ? '. Fees take a large share of this sale' : ''}">${high ? '⚠ ' : ''}€${Number(f.net_eur).toFixed(0)} after €${Number(f.fee_eur).toFixed(2)} fees (${Number(f.fee_pct).toFixed(1)}%)</div>`;
        };

        const ladderRows = ladder.length
            ? ladder.map((lvl) => {
                const ordTxt = _etEscHtml(lvl.order_text || '');
                const limF = Number(lvl.limit_usd).toFixed(2);
                const proc = lvl.est_proceeds_eur != null
                    ? `$${Number(lvl.est_proceeds_usd).toFixed(0)} / €${Number(lvl.est_proceeds_eur).toFixed(0)}`
                    : `$${Number(lvl.est_proceeds_usd).toFixed(0)}`;
                return `
                    <tr>
                        <td><strong>${_etEscHtml(lvl.tier)}</strong> (${_etEscHtml(lvl.tranche_pct)}%)</td>
                        <td>${_etEscHtml(lvl.sell_shares)} sh</td>
                        <td>$${limF}</td>
                        <td>${proc}${afterFees(lvl.after_fees)}</td>
                        <td class="exec-actions-cell">
                            <button type="button" class="exec-mini-btn arm" data-plan-action="arm" data-ticker="${pSym}" data-op="&gt;=" data-price="${Number(lvl.limit_usd)}" data-label="${_etEscHtml(lvl.tier)} Fib Limit">🔔 Arm</button>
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
                            <button type="button" class="exec-mini-btn" data-plan-action="copy" data-order-text="${_etEscHtml(ordTxt)}">📋 Copy Order</button>
                        </div>`;
                }).join('')
            : `<div class="empty-msg">${awaitingLabel || 'Awaiting live price for sweep trims'}</div>`;

        const directivesBanner = directives.length
            ? `<div class="exec-ticket-section alert">
                    <div class="quant-section-title">🚨 Risk rules triggered right now</div>
                    ${directives.map(d => `<div class="quant-veto-item">${_etEscHtml(_stripRuleIds(d.order_text))}</div>`).join('')}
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
        if (planBuyLimit) summaryParts.push(_etEscHtml(planBuyLimit));
        if (isClosed && pos.price == null) {
            summaryParts.push('Market is closed — live scale-out limits and defensive sweep trims activate during regular hours.');
        }
        const summaryHtml = `
            <div class="exec-plan-summary">
                ${summaryParts.length ? `<div>${summaryParts.join(' ')}</div>` : ''}
                <div class="exec-advisory-note">Advisory plan only — GEM never places broker orders. Arm an alert or copy an order to act on it yourself.</div>
                ${updatedHtml}
            </div>`;

        bodyEl.innerHTML = `
            ${summaryHtml}
            ${directivesBanner}
            <div class="exec-ticket-section">
                <div class="quant-section-title">🛡️ Trailing stop protection${macroCal.shield_active ? ' <span class="rule-ref-tag" title="Macro shield: stop distance cut by 50% before a major economic release">stop tightened 50%</span>' : ''}</div>
                <div class="exec-kv-row">
                    <span title="Price the trailing stop is measured from">${anchorDisplayLabel}: <strong>${anchorStr}</strong></span>
                    <span>Distance from anchor: <strong>${distFromAnchorStr}</strong></span>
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
            ${peakHtml}
            <div class="exec-ticket-section">
                <div class="quant-section-title">💶 Cash balance check</div>
                <div class="quant-tranche-row">${_etEscHtml(_stripRuleIds(cash.proof || 'Cash proof unavailable'))}</div>
            </div>
            ${buybackHtml}
        `;
        _loadBuybackCheck(sym || String(pos.ticker || ''));
        if (isClosed) nextRefreshMs = 60000;
        else if (needsLivePrice && _retryAttempt < 8) nextRefreshMs = 4000;
    } catch (e) {
        if (run !== _execModalRun) return;
        const updatedEl = document.getElementById('exec-updated');
        if (updatedEl) {
            // A failed refresh keeps the last plan, marked as old.
            updatedEl.className = 'text-yellow';
            if (!updatedEl.textContent.startsWith('⚠')) updatedEl.textContent = `⚠ Could not refresh. ${updatedEl.textContent}`;
        } else {
            bodyEl.innerHTML = `<div class="quant-veto-item">Failed to load execution ticket: ${_etEscHtml(e.message || 'error')}</div>`;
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

(function _bindExecutionTicketDom() {
    const _closeExecModalBtn = document.getElementById('close-exec-modal');
    if (_closeExecModalBtn) _closeExecModalBtn.addEventListener('click', closeExecutionPlanModal);
    const _execModalOverlay = document.getElementById('execution-plan-modal-overlay');
    if (_execModalOverlay) {
        _execModalOverlay.addEventListener('click', (e) => {
            if (e.target === _execModalOverlay) closeExecutionPlanModal();
        });
    }
    // Execution Ticket stacks above other modals (e.g. Stock Details), so close it alone first.
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && _execModalOverlay && _execModalOverlay.classList.contains('active')) {
            closeExecutionPlanModal();
            e.stopImmediatePropagation();
        }
    });
})();

window.openExecutionPlanModal = openExecutionPlanModal;
window.armQuickTriggerFromPlan = armQuickTriggerFromPlan;
window.copyExecutionOrderText = copyExecutionOrderText;
window.closeExecutionPlanModal = closeExecutionPlanModal;

window.ExecutionTicket = Object.freeze({
    getActiveSymbol: () => _execModalActiveSym,
    openExecutionPlanModal,
    closeExecutionPlanModal,
    armQuickTriggerFromPlan,
    copyExecutionOrderText,
});
