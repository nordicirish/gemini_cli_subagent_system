#!/usr/bin/env node
/**
 * Demo-data dashboard screenshot — GEM (gemini_cli_subagent_system).
 *
 * Captures the real dashboard UI (static/) with the AI Council docked, filled with made-up demo
 * data, for READMEs and portfolio covers. It never touches the running app, the database or any
 * real holdings: a private local server on 127.0.0.1 serves static/ and answers /api/* from the
 * DEMO_API map below, and a headless Edge/Chrome is driven over the DevTools protocol
 * (Node 24 built-in fetch + WebSocket; zero dependencies).
 *
 * Usage:
 *   node scripts/capture_demo_screenshot.js
 *   node scripts/capture_demo_screenshot.js --out docs/images/ui-ai-council-docked.png --scale 1
 *
 * Options:
 *   --out <file>     PNG to write (default .agents/state/screenshots/demo-ai-council.png, gitignored)
 *   --view <name>    view to capture: council (default) or portfolio
 *   --scale <n>      device pixel ratio, 1 or 2 (default 2 → 2880x1800 for a 1440x900 viewport)
 *   --width/--height viewport size in CSS px (default 1440x900)
 *
 * Portfolio cover (rogergraham.fi, 1.5:1 cards): extend the bottom of the 2x capture to 2880x1920 by
 * repeating its last pixel row, then resize to 1800x1200.
 */
'use strict';

const http = require('node:http');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');

const REPO_ROOT = path.resolve(__dirname, '..');
const STATIC_DIR = path.join(REPO_ROOT, 'static');
const DEFAULT_OUT = path.join(REPO_ROOT, '.agents', 'state', 'screenshots', 'demo-ai-council.png');
const SERVER_PORT = 8765;
const DEBUG_PORT = 9333;
const RATE = 1.0977; // demo EUR/USD

const BROWSER_CANDIDATES = {
    win32: [
        'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
        'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
        'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
        path.join(process.env.LOCALAPPDATA || '', 'Google\\Chrome\\Application\\chrome.exe'),
    ],
    darwin: [
        '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ],
    linux: ['/usr/bin/microsoft-edge', '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'],
};

function parseArgs(argv) {
    const opts = { out: DEFAULT_OUT, view: 'council', scale: 2, width: 1440, height: 900 };
    for (let i = 0; i < argv.length; i++) {
        const key = argv[i];
        const val = argv[i + 1];
        if (key === '--out' && val) { opts.out = path.resolve(val); i++; }
        else if (key === '--view' && val) { opts.view = val.toLowerCase(); i++; }
        else if (key === '--scale' && val) { opts.scale = Number(val); i++; }
        else if (key === '--width' && val) { opts.width = Number(val); i++; }
        else if (key === '--height' && val) { opts.height = Number(val); i++; }
        else throw new Error(`Unknown or incomplete option: ${key}`);
    }
    if (!['council', 'portfolio'].includes(opts.view)) {
        throw new Error('--view must be council or portfolio');
    }
    for (const k of ['scale', 'width', 'height']) {
        if (!Number.isFinite(opts[k]) || opts[k] <= 0) throw new Error(`--${k} must be a positive number`);
    }
    return opts;
}

function findBrowser() {
    const found = (BROWSER_CANDIDATES[process.platform] || []).find((p) => p && fs.existsSync(p));
    if (!found) throw new Error('No Microsoft Edge or Google Chrome installation found.');
    return found;
}

// ── Demo data (made up; never real holdings) ─────────────────────────────────────────────
function buildDemoApi() {
    const now = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    const tk = (ticker, price, chg, extra = {}) => ({
        ticker, price, session_change_pct: chg, gap_percent: 0.1, atr_percent: 2.4, rsi: 52, vwap: price * 0.995,
        volume: 3_000_000, rvol: 1.1, price_validity: 'VALID',
        trend: chg > 0.3 ? 'UP' : (chg < -0.3 ? 'DOWN' : 'FLAT'), ...extra,
    });
    const holdings = [['NVDA', 20, 95.0, 120.5, 1.2], ['AMD', 6, 128.0, 152.3, -0.8], ['PLTR', 15, 118.0, 140.0, -2.1]];
    const watch = ['MSFT', 'TSLA'];
    const position = ([ticker, shares, wacEur, price, sessionChg]) => {
        const mv = shares * price;
        const cost = shares * wacEur * RATE;
        return {
            ticker, shares, wac: wacEur, price, session_change_pct: sessionChg,
            market_value_usd: +mv.toFixed(2), market_value_eur: +(mv / RATE).toFixed(2),
            cost_basis_usd: +cost.toFixed(2), unrealized_pnl_usd: +(mv - cost).toFixed(2),
            unrealized_pnl_pct: +(((mv - cost) / cost) * 100).toFixed(2),
            sweep_limit_usd: +(price * 0.995).toFixed(2),
            tranches: {
                '25pct': { sell_shares: Math.max(1, Math.floor(shares / 4)) },
                '50pct': { sell_shares: Math.max(1, Math.floor(shares / 2)) },
            },
            triggered_mandates: [],
        };
    };
    const basket = holdings.map(([ticker, shares, wac]) => ({ ticker, shares, wac }));
    const fomc = { name: 'FOMC Rate Decision', date: '2026-12-09', time_et: '14:00', tier: 'TIER_1', hours_away: 19 };
    return {
        '/api/tickers': { tickers: holdings.map((h) => h[0]).concat(watch), macro: ['SPY', '^VIX'], macro_labels: { SPY: 'S&P 500', '^VIX': 'CBOE VIX' } },
        '/api/basket': {
            portfolio: basket, unallocated_cash_eur: 2500.0, unallocated_cash_usd: +(2500 * RATE).toFixed(2),
            eurusd_rate: RATE, eurusd_rate_as_of: now,
        },
        '/api/watchlist': watch,
        '/api/scout_categories': ['AI_INFRA'],
        '/api/scout_sectors': [],
        '/api/scout_config': { limit: 5, max_rsi: 70 },
        '/api/list_models': {
            status: 'success', current_model: 'gemini-helium-high',
            models: [{ name: 'gemini-helium-high', label: 'Gemini Helium (High)', provider: 'antigravity' }],
        },
        '/api/data': {
            status: 'OPEN', timestamp: now,
            local_storage_state: { mutable_state: { portfolio_snapshot: basket, watched_tickers: watch } },
            tickers: [
                tk('NVDA', 120.5, 1.2, { fib_forecast: { mode: 'EXTENSION', pA: 118, pB: 122, pC: 119.5, impulse: 4, t1_100: 123.5, t2_1618: 125.97, t3_2618: 129.97,
                    next_resistance: 122, next_resistance_label: 'Session HOD', distance_to_next_pct: 1.24, daily_peak_target: 122, daily_peak_atr: 123, daily_peak_status: 'EXPANDING', atr_confluence: true } }),
                tk('AMD', 152.3, -0.8),
                tk('PLTR', 140.0, -2.1, { fib_forecast: { mode: 'RETRACEMENT', pA: 138, pB: 144, pC: 138, impulse: 6, t1_100: 144, t2_1618: 147.71, t3_2618: 153.71,
                    next_resistance: 141, next_resistance_label: '0.500 Retracement', distance_to_next_pct: 0.71, daily_peak_target: 144, daily_peak_atr: 145, daily_peak_status: 'PULLBACK', atr_confluence: false } }),
                tk('MSFT', 431.2, 0.6),
                tk('TSLA', 342.8, 1.45),
                tk('SPY', 718.68, -0.5, { net_gex_total: -0.013 }),
                tk('^VIX', 21.73, -8.74),
            ],
            alerts: { rules: [], unacknowledged_events: [], active_rules_count: 0, unacknowledged_count: 0 },
        },
        '/api/analytics': {
            regime: { volatility_state: 'ELEVATED_VOLATILITY', strategy_permissibility: { Momentum_Breakouts: false, Episodic_Pivots: false, Long_Pullback_Continuations: true, Short_Pullback_Continuations: false, Mean_Reversion: true } },
            macro_calendar: { shield_active: true, stop_tighten_factor: 0.5, sizing_dampener: 0.5, next_event: fomc, upcoming_events: [fomc] },
            global_vetoes: [{ rule_id: 'ENH_72', reason: 'VIX >= 20 new-risk long veto' }],
            positions: holdings.map(position),
            watchlist_signals: [
                { ticker: 'MSFT', setup: 'PULLBACK_CONTINUATION', strategy_permissible: true, rvol: 1.4 },
                { ticker: 'TSLA', setup: 'RANGE_WAIT', strategy_permissible: true, rvol: 0.9 },
            ],
            portfolio_risk: {
                available: true,
                holdings: [
                    { ticker: 'NVDA', weight_pct: 44, risk_share_pct: 48 },
                    { ticker: 'PLTR', weight_pct: 39, risk_share_pct: 37 },
                    { ticker: 'AMD', weight_pct: 17, risk_share_pct: 15 },
                ],
                most_correlated: [{ tickers: ['NVDA', 'AMD'], correlation: 0.74 }],
                not_measured: [],
            },
            colab_sec_nlp: {
                loaded: true, fresh: true, stale: false, generated_at_utc: now, model_used: 'ProsusAI/finbert',
                tickers: { PLTR: { dilution_risk_score: 72, catalyst_sentiment: -0.25, offering_overhang_flag: true, going_concern_flag: false, filings_analyzed: 3, stale: false } },
            },
        },
        '/api/analytics/backtest': {
            total_logged: 42, evaluated_count: 18, hit_rate_pct: 66.7, avg_ret_5d_pct: 1.85,
        },
        '/api/trades': {
            status: 'success',
            trades: [
                {
                    trade_id: 'a1b2c3d4e5f60123456789abcdef0123',
                    side: 'SELL', ticker: 'NVDA', shares: '5', price_usd: '122.40',
                    market_price_usd: '121.80', market_price_source: 'LIVE', market_price_freshness: 'CURRENT', market_session: 'REGULAR',
                    fee: '4.50', fee_currency: 'EUR', eurusd_rate: String(RATE),
                    wac_eur_before: '95.00', wac_eur_after: '95.00', shares_before: '25', shares_after: '20',
                    realized_pnl_eur: '78.02', cash_eur_before: '1947.01', cash_eur_after: '2500.00',
                    executed_at_utc: '2026-12-08T18:15:00Z', note: 'Trimmed into strength',
                },
                {
                    trade_id: 'b2c3d4e5f60123456789abcdef012345',
                    side: 'BUY', ticker: 'AMD', shares: '6', price_usd: '140.50',
                    market_price_usd: '140.20', market_price_source: 'LIVE', market_price_freshness: 'CURRENT', market_session: 'REGULAR',
                    fee: '4.20', fee_currency: 'EUR', eurusd_rate: String(RATE),
                    wac_eur_before: '0', wac_eur_after: '128.00', shares_before: '0', shares_after: '6',
                    realized_pnl_eur: null, cash_eur_before: '2719.20', cash_eur_after: '1947.01',
                    executed_at_utc: '2026-12-04T16:10:00Z', note: 'Starter pullback entry',
                },
            ],
        },
        '/api/alerts': { rules: [], unacknowledged_events: [] },
        '/api/proposals': { status: 'success', proposals: [] },
    };
}

const DEMO_COUNCIL_REPLY = [
    '### 🚨 Alerts & Risk Warnings',
    '- VIX is elevated: avoid adding new long risk today.',
    '',
    '### 🎯 Actionable Recommendations',
    '- **[TRIGGER] NVDA** — alert if price crosses above $122.00 (session high).',
    '- **[LESSON] PORTFOLIO** — Wait for VIX to cool before adding to winners.',
    '',
    '### 🏁 Final Council Decision',
    'HOLD',
].join('\n');

// ── Local demo server ─────────────────────────────────────────────────────────────────────
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon' };

function createDemoServer(api) {
    return http.createServer((req, res) => {
        const pathname = new URL(req.url, `http://127.0.0.1:${SERVER_PORT}`).pathname;
        if (pathname.startsWith('/api')) {
            const body = api[pathname] !== undefined ? api[pathname] : (req.method === 'GET' ? {} : { status: 'success' });
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end(JSON.stringify(body));
        }
        const rel = pathname === '/' ? 'index.html' : decodeURIComponent(pathname.replace(/^\/+/, '').replace(/^static\//, ''));
        const file = path.resolve(STATIC_DIR, rel);
        if (!file.startsWith(STATIC_DIR + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
            res.writeHead(404);
            return res.end();
        }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream' });
        fs.createReadStream(file).pipe(res);
    });
}

// ── DevTools protocol ─────────────────────────────────────────────────────────────────────
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function connectCdp() {
    let target;
    for (let i = 0; i < 50 && !target; i++) {
        try {
            const list = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json();
            target = list.find((t) => t.type === 'page');
        } catch (_) { /* browser still starting */ }
        if (!target) await sleep(200);
    }
    if (!target) throw new Error('Browser DevTools endpoint not reachable');
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let nextId = 0;
    const pending = new Map();
    ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
    };
    const send = (method, params = {}) => new Promise((resolve) => {
        const id = ++nextId;
        pending.set(id, resolve);
        ws.send(JSON.stringify({ id, method, params }));
    });
    return { send, close: () => ws.close() };
}

async function main() {
    const opts = parseArgs(process.argv.slice(2));
    const browserPath = findBrowser();
    const server = createDemoServer(buildDemoApi());
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(SERVER_PORT, '127.0.0.1', resolve); });
    const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'gem-demo-shot-'));
    const browser = spawn(browserPath, [
        '--headless=new', `--remote-debugging-port=${DEBUG_PORT}`, `--user-data-dir=${profileDir}`,
        '--hide-scrollbars', '--no-first-run', `--window-size=${opts.width},${opts.height}`, 'about:blank',
    ], { stdio: 'ignore' });
    let cdp = null;
    try {
        cdp = await connectCdp();
        await cdp.send('Page.enable');
        await cdp.send('Runtime.enable');
        await cdp.send('Emulation.setDeviceMetricsOverride', { width: opts.width, height: opts.height, deviceScaleFactor: opts.scale, mobile: false });
        await cdp.send('Page.navigate', { url: `http://127.0.0.1:${SERVER_PORT}/` });
        await sleep(6000); // let the dashboard poll the demo API and render
        const evalExpr = opts.view === 'portfolio'
            ? `(async () => {
                if (typeof window.setWorkspaceView !== 'function') return 'setWorkspaceView not found';
                window.setWorkspaceView('portfolio');
                await new Promise((r) => setTimeout(r, 900));
                window.scrollTo(0, 0);
                return 'ok';
            })()`
            : `(async () => {
                const ui = window.chatUI;
                if (!ui) return 'chatUI not found';
                ui.show();
                ui.appendMessage('user', 'Review my portfolio before the FOMC decision.', false);
                ui.appendMessage('ai', ${JSON.stringify(DEMO_COUNCIL_REPLY)}, false, 0, null, 'gemini-helium-high');
                await new Promise((r) => setTimeout(r, 800));
                const replies = document.querySelectorAll('.modern-message.ai');
                if (replies.length) replies[replies.length - 1].scrollIntoView({ block: 'start' });
                window.scrollTo(0, 0);
                return 'ok';
            })()`;
        const evaluated = await cdp.send('Runtime.evaluate', {
            returnByValue: true,
            awaitPromise: true,
            expression: evalExpr,
        });
        const status = evaluated.result && evaluated.result.result && evaluated.result.result.value;
        if (status !== 'ok') throw new Error(`Could not prepare view (${opts.view}): ${status}`);
        await sleep(1500);
        const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
        fs.mkdirSync(path.dirname(opts.out), { recursive: true });
        fs.writeFileSync(opts.out, Buffer.from(shot.result.data, 'base64'));
        console.log(`Saved ${opts.out} (${opts.width * opts.scale}x${opts.height * opts.scale})`);
    } finally {
        if (cdp) cdp.close();
        browser.kill();
        await new Promise((resolve) => server.close(resolve));
        await sleep(500);
        try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch (_) { /* browser may still hold files */ }
    }
}

main().catch((err) => {
    console.error(`capture_demo_screenshot: ${err.message}`);
    process.exit(1);
});
