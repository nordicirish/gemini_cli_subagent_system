// Alerts, Key-Level Triggers, Sentinel & News Monitor: single owner of fired alert notifications,
// News Alert monitor controls & 60s refresh, manual/Sentinel trigger rules, and top alert bar.
// Loaded after portfolio.js and before app.js so all functions are defined before app.js init().
//
// Uses from app.js, only inside functions/handlers that run after app.js has parsed:
// _escAlertHtml, _stripRuleIds, _setNavBadge, showFeedback, pollData.

const API_BASE_ALERTS = '/api';

function _amEscHtml(str) {
    if (typeof _escAlertHtml === 'function') return _escAlertHtml(str);
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _amSetClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) el.classList.add(cls);
    else el.classList.remove(cls);
}

const _seenAlertEventIds = new Set();
let _alertRulesCache = [];
let _sentinelStateCache = null;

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
    const pill = `<span class="news-cat-pill ${catKey}" title="${_amEscHtml(ev.feed || 'News')}">${NEWS_CATEGORY_LABELS[catKey]}</span>`;
    const url = _safeHttpUrl(ev.url);
    const link = url
        ? `<a class="news-source-link" href="${_amEscHtml(url)}" target="_blank" rel="noopener noreferrer" title="Open source: ${_amEscHtml(ev.feed || 'article')}">↗</a>`
        : '';
    const torque = Number.isFinite(Number(ev.torque_score)) ? ` title="Torque ${Number(ev.torque_score)}/10${ev.direction ? ` · ${_amEscHtml(ev.direction)}` : ''}"` : '';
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
        _amSetClass(toggleBtn, 'active', enabled);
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
            // Deduplicate identical summary/title + url hits, showing a ×N badge for repeats (F-18).
            const deduped = [];
            const seenHits = new Map();
            for (const h of hits) {
                const key = `${String(h.one_line_summary || h.title || '').trim().toLowerCase()}|${String(h.url || '').trim().toLowerCase()}`;
                if (seenHits.has(key)) {
                    seenHits.get(key)._dupCount += 1;
                } else {
                    const entry = { ...h, _dupCount: 1 };
                    seenHits.set(key, entry);
                    deduped.push(entry);
                }
            }
            hitsEl.innerHTML = deduped.map((h) => {
                const catKey = Object.prototype.hasOwnProperty.call(NEWS_CATEGORY_LABELS, h.category) ? h.category : 'sector';
                const url = _safeHttpUrl(h.url);
                const text = _amEscHtml(h.one_line_summary || h.title || '');
                const body = url ? `<a href="${_amEscHtml(url)}" target="_blank" rel="noopener noreferrer">${text}</a>` : text;
                const tks = Array.isArray(h.affected_tickers) && h.affected_tickers.length ? ` <span class="news-hit-tickers">${_amEscHtml(h.affected_tickers.slice(0, 3).join(', '))}</span>` : '';
                const grp = h.grouped ? ' <span class="news-hit-grouped" title="Same story as an earlier alert — grouped, no new alert">↳ related</span>' : '';
                const dup = h._dupCount > 1 ? ` <span class="news-hit-dup" title="${h._dupCount} identical headline entries collapsed">×${h._dupCount}</span>` : '';
                const torqueNum = Number(h.torque_score);
                const torqueTitle = Number.isFinite(torqueNum) && torqueNum > 0
                    ? `Torque ${torqueNum}/10 — headline urgency & market-impact score (1 low – 10 severe; 7+ triggers high-priority alerts)`
                    : 'Torque score (1 low – 10 severe) — not scored for this headline';
                return `<div class="news-hit-row${h.grouped ? ' is-grouped' : ''}"><span class="news-cat-pill ${catKey}">${NEWS_CATEGORY_LABELS[catKey]}</span><span class="news-hit-torque" title="${torqueTitle}">${Number.isFinite(torqueNum) && torqueNum > 0 ? torqueNum : '–'}</span><span class="news-hit-text">${body}${tks}${grp}${dup}</span></div>`;
            }).join('');
        }
    }
}

async function saveNewsMonitorConfig(overrides = {}) {
    const intervalSel = document.getElementById('news-monitor-interval-select');
    const statusEl = document.getElementById('alerts-panel-status');
    const payload = { interval_sec: intervalSel ? Number(intervalSel.value) : 900, ...overrides };
    try {
        const res = await fetch(`${API_BASE_ALERTS}/news_alerts/config`, {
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
        const res = await fetch(`${API_BASE_ALERTS}/news_alerts/run`, { method: 'POST' });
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
        const id = _amEscHtml(r.rule_id || '');
        const ticker = _amEscHtml(r.ticker || '');
        const label = _amEscHtml(_stripRuleIds(r.label || ''));
        const src = (r.source === 'council' || r.source === 'sentinel') ? r.source : 'manual';
        const metric = _amEscHtml(r.metric || 'price');
        const op = _amEscHtml(r.op || '>=');
        const tgt = r.target_ref ? _amEscHtml(String(r.target_ref).toUpperCase()) : (r.target != null ? Number(r.target).toFixed(2) : '—');
        const enabled = r.enabled !== false;
        const toggleLabel = enabled ? 'Pause' : 'Arm';
        let farFromSpotHtml = '';
        if (enabled && String(r.metric || 'price').toLowerCase() === 'price' && !r.target_ref && r.target != null) {
            const symKey = String(r.ticker || '').trim().toUpperCase();
            const qRow = (typeof latestTickersMap !== 'undefined' && latestTickersMap && latestTickersMap[symKey]) || null;
            const spot = qRow && qRow.price != null ? Number(qRow.price) : NaN;
            const tgtNum = Number(r.target);
            if (Number.isFinite(spot) && spot > 0 && Number.isFinite(tgtNum) && (tgtNum < spot * 0.5 || tgtNum > spot * 2.0)) {
                farFromSpotHtml = ` <span class="alert-source-pill warning" title="Target ($${tgtNum.toFixed(2)}) is far from current price ($${spot.toFixed(2)}) — verify this is not a mistyped level">⚠ Far from spot</span>`;
            }
        }
        return `
            <div class="alert-rule-row${enabled ? '' : ' disabled'}" data-rule-id="${id}">
                <div class="alert-rule-meta">
                    <div class="alert-rule-title" title="${label}">
                        <span>${ticker}</span>
                        <span class="alert-source-pill ${src}">${src}</span>${farFromSpotHtml}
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
        _amSetClass(toggleBtn, 'active', enabled);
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
        const res = await fetch(`${API_BASE_ALERTS}/alerts`);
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
        const res = await fetch(`${API_BASE_ALERTS}/alerts`, {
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
        const res = await fetch(`${API_BASE_ALERTS}/alerts/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
        if (!res.ok) return;
        const data = await res.json();
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        pollData();
    } catch (e) { console.error('Delete alert rule failed:', e); }
}

async function toggleAlertRule(ruleId) {
    try {
        const res = await fetch(`${API_BASE_ALERTS}/alerts/${encodeURIComponent(ruleId)}/toggle`, { method: 'POST' });
        if (!res.ok) return;
        const data = await res.json();
        if (data.alerts && Array.isArray(data.alerts.rules)) renderAlertRules(data.alerts.rules);
        pollData();
    } catch (e) { console.error('Toggle alert rule failed:', e); }
}

async function ackAlertEvent(eventId) {
    try {
        const res = await fetch(`${API_BASE_ALERTS}/alerts/events/${encodeURIComponent(eventId)}/ack`, { method: 'POST' });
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
    if (bar) _amSetClass(bar, 'has-alerts', items.length > 0);
    if (typeof _setNavBadge === 'function') _setNavBadge('alerts', items.length, `${items.length} active alert${items.length === 1 ? '' : 's'}`);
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
        const res = await fetch(`${API_BASE_ALERTS}/alert_sentinel/config`, {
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
        const res = await fetch(`${API_BASE_ALERTS}/alert_sentinel/run`, { method: 'POST' });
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

(function _bindAlertsMonitorDom() {
    const _newsToggleBtn = document.getElementById('news-monitor-toggle-btn');
    if (_newsToggleBtn) _newsToggleBtn.addEventListener('click', () => saveNewsMonitorConfig({ enabled: !(_newsMonitorStateCache && _newsMonitorStateCache.config && _newsMonitorStateCache.config.enabled) }));
    const _newsIntervalSel = document.getElementById('news-monitor-interval-select');
    if (_newsIntervalSel) _newsIntervalSel.addEventListener('change', () => saveNewsMonitorConfig());
    const _newsRunBtn = document.getElementById('news-monitor-run-btn');
    if (_newsRunBtn) _newsRunBtn.addEventListener('click', runNewsMonitorNow);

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
})();

// Refresh the news panel while the Alerts view is on screen (fired alerts arrive via pollData()).
setInterval(async () => {
    const view = document.getElementById('view-alerts');
    if (document.visibilityState !== 'visible' || !view || view.hidden) return;
    try {
        const res = await fetch(`${API_BASE_ALERTS}/news_alerts`);
        if (!res.ok) return;
        const data = await res.json();
        if (data.news_monitor) renderNewsMonitorStatus(data.news_monitor);
    } catch (e) { /* offline: keep last state */ }
}, 60000);

window.AlertsMonitor = Object.freeze({
    getAlertRules: () => _alertRulesCache,
    getSentinelState: () => _sentinelStateCache,
    getNewsMonitorState: () => _newsMonitorStateCache,
    renderNewsMonitorStatus,
    saveNewsMonitorConfig,
    runNewsMonitorNow,
    renderAlertRules,
    renderSentinelStatus,
    fetchAlertsAndSentinel,
    addManualAlertRule,
    deleteAlertRule,
    toggleAlertRule,
    ackAlertEvent,
    renderAlertTicker,
    saveSentinelConfig,
    toggleSentinelEnabled,
    runSentinelNow,
});
