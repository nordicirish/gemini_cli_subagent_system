// Sector Rotation & Early-Warning Monitor (advisory only): single owner of the header rotation
// pill, Opportunities rotation KPIs, SVG RRG rotation map, sortable/filterable 15-ETF table,
// alert hit-rate/thresholds tuning drawer, and rotation refresh polling.
// Loaded immediately after app.js and before modern_ui.js.
//
// Uses from app.js, only inside functions/handlers that run after app.js has parsed:
// API_BASE, _escAlertHtml, showFeedback, setWorkspaceView, renderScoutRankingsModal,
// _lastQuantScoutCandidates, _positionsInput, _draggedRow, renderPositionsTable,
// renderActionBrief, _lastRenderState, _lastQuantAnalytics.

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
const ROT_MAP_MAX_WIDTH = 1600;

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
    const W = Math.round(Math.max(360, Math.min(ROT_MAP_MAX_WIDTH, avail || 800)));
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
                if (avail && Math.abs(Math.max(360, Math.min(ROT_MAP_MAX_WIDTH, avail)) - _rotMapRenderedWidth) > 8 && _rotMapLastItems.length) {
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
        if (heldWarn.length > 0) parts.push(`Outflow (5D): ${heldWarn.map((w) => w.sector).slice(0, 2).join(', ')}`);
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
    const heldWarnSectors = new Set(heldWarn.map((w) => String((w && w.sector) || '').toLowerCase()).filter(Boolean));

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
        const phaseDisagrees = qm && (
            (item.phase === 'LEADING' && item.rrg_quadrant !== 'LEADING')
            || (item.phase === 'LAGGING' && item.rrg_quadrant !== 'LAGGING')
            || (heldWarnSectors.has(secRaw.toLowerCase()) && flowScore > 0)
        );
        const quadSubHtml = phaseDisagrees
            ? `<span class="rot-quad-sub" title="40-session RRG map quadrant differs from the 5D/20D phase">RRG: ${_escAlertHtml(qm.label)}</span>`
            : '';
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
            <td data-value="${_escAlertHtml(pm.label)}"><span class="rot-phase-pill ${pm.cls}">${pm.label}</span>${quadSubHtml}</td>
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

window.SectorRotation = Object.freeze({
    getLastStatus: () => _lastSectorRotationStatus,
    fetchSectorRotation,
    refreshSectorRotationNow,
    resetSectorRotationThresholds,
    renderSectorRotationPanel,
    renderSectorRotationMap,
    renderSectorRotationTuningDrawer,
    updateSectorRotationPill,
    openSectorRotationView,
    sortSectorRotationTable,
    filterFinderFromRotation,
});

fetchSectorRotation();
setInterval(() => {
    if (document.visibilityState === 'visible') fetchSectorRotation();
}, 5 * 60 * 1000);
