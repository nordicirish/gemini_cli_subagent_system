#!/usr/bin/env node
/**
 * Demo-data dashboard screenshot — GEM (gemini_cli_subagent_system).
 *
 * Captures the real dashboard UI (static/), filled with made-up demo data, for the user guide,
 * READMEs and portfolio covers. It never touches the running app, the database or any
 * real holdings: a private local server on 127.0.0.1 serves static/ and answers /api/* from the
 * DEMO_API map below, and a headless Edge/Chrome is driven over the DevTools protocol
 * (Node 24 built-in fetch + WebSocket; zero dependencies).
 *
 * Usage:
 *   node scripts/capture_demo_screenshot.js
 *   node scripts/capture_demo_screenshot.js --guide      (retake every docs/images/ screenshot)
 *   node scripts/capture_demo_screenshot.js --view alerts --out alerts.png --scale 1
 *
 * Options:
 *   --out <file>     PNG to write (default .agents/state/screenshots/demo-ai-council.png, gitignored)
 *   --guide          write all user guide images to docs/images/ (ignores the options below)
 *   --view <name>    council (default), today, metric-guide, pro, portfolio, ticket or alerts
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

const VIEWS = ['council', 'today', 'metric-guide', 'pro', 'portfolio', 'ticket', 'alerts'];
const GUIDE_SHOTS = [
    { file: 'ui-today.png', view: 'today' },
    { file: 'ui-metric-guide.png', view: 'metric-guide' },
    { file: 'ui-table-pro.png', view: 'pro' },
    { file: 'ui-portfolio.png', view: 'portfolio', height: 1500 },
    { file: 'ui-execution-ticket.png', view: 'ticket' },
    { file: 'ui-alerts.png', view: 'alerts' },
    { file: 'ui-ai-council-docked.png', view: 'council' },
    { file: 'ui-mobile-today.png', view: 'today', width: 390, height: 844 },
].map((s) => ({ width: 1440, height: 900, scale: 1, ...s, out: path.join(REPO_ROOT, 'docs', 'images', s.file) }));

function parseArgs(argv) {
    const opts = { guide: false, out: DEFAULT_OUT, view: 'council', scale: 2, width: 1440, height: 900 };
    for (let i = 0; i < argv.length; i++) {
        const key = argv[i];
        const val = argv[i + 1];
        if (key === '--guide') opts.guide = true;
        else if (key === '--out' && val) { opts.out = path.resolve(val); i++; }
        else if (key === '--view' && val) { opts.view = val.toLowerCase(); i++; }
        else if (key === '--scale' && val) { opts.scale = Number(val); i++; }
        else if (key === '--width' && val) { opts.width = Number(val); i++; }
        else if (key === '--height' && val) { opts.height = Number(val); i++; }
        else throw new Error(`Unknown or incomplete option: ${key}`);
    }
    if (!VIEWS.includes(opts.view)) throw new Error(`--view must be one of: ${VIEWS.join(', ')}`);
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
    const watch = ['MSFT', 'TSLA', 'AMZN', 'META', 'JPM', 'V'];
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
    const alerts = {
        rules: [
            { rule_id: 'demo-1', ticker: 'NVDA', metric: 'price', op: 'crosses_above', target: 122, label: 'HOD Break', source: 'sentinel', enabled: true, trigger_count: 1 },
            { rule_id: 'demo-2', ticker: 'PLTR', metric: 'price', op: 'crosses_below', target: 140.5, label: 'Stop Breach', source: 'manual', enabled: true, trigger_count: 1 },
            { rule_id: 'demo-3', ticker: 'MSFT', metric: 'rsi', op: 'crosses_above', target: 70, label: 'RSI Overbought', source: 'manual', enabled: true, trigger_count: 0 },
        ],
        unacknowledged_events: [
            { event_id: 'demo-e1', rule_id: 'demo-2', ticker: 'PLTR', severity: 'critical', label: 'Stop Breach', message: 'PLTR: Stop Breach (price=140.40 crosses_below 140.50)' },
            { event_id: 'demo-e2', rule_id: 'demo-1', ticker: 'NVDA', severity: 'warning', label: 'HOD Break', message: 'NVDA: HOD Break (price=122.10 crosses_above 122.00)' },
        ],
    };
    const sentinel = { enabled: false, provider: 'local', interval_sec: 600, model_chain: [], api_key_configured: false, last_run: null };
    const newsMonitor = { config: { enabled: false, interval_sec: 900, use_llm: true }, api_key_configured: false, last_poll: null, recent_hits: [] };
    const idea = (ticker, sector, score, rs1m, rs3m, rsi, corr) => ({
        ticker, sector, composite_score: score, rs_1m_pct: rs1m, rs_3m_pct: rs3m, rs_6m_pct: rs3m * 1.4, rsi_14: rsi, corr_to_portfolio: corr,
        pead_score: 0, adv_usd_m: 400, vol_regime: 'NORMAL', cluster_label: 'LOW_CORR', rationale: `3m RS +${rs3m}%, RSI ${rsi}, corr +${corr}`,
    });
    const scoutIdeas = [idea('LLY', 'Healthcare', 74, 7.4, 18.2, 59, 0.12), idea('CAT', 'Industrials', 69, 6.1, 15.5, 60, 0.21), idea('COST', 'Consumer Staples', 63, 4.8, 11.9, 57, 0.15)];
    const semis = { sector: 'Semiconductors', short_label: 'Semis', etf: 'SMH', phase: 'LEADING', strength_score: 42, flow_score: 42, flow_scaled: 42, momentum_scaled: 18, rrg_quadrant: 'LEADING', rs_5d_pct: '1.40', available: true };
    const software = { sector: 'Software', short_label: 'Software', etf: 'IGV', phase: 'WEAKENING', strength_score: 25, flow_score: -25, flow_scaled: -25, momentum_scaled: -14, rrg_quadrant: 'LAGGING', rs_5d_pct: '-0.90', available: true };
    const ladderTier = (tier, label, pct, sharesToSell, limit) => ({
        tier, label, tranche_pct: pct, sell_shares: sharesToSell, limit_usd: limit,
        est_proceeds_usd: +(sharesToSell * limit).toFixed(2), est_proceeds_eur: +((sharesToSell * limit) / RATE).toFixed(2),
        order_text: `SELL ${sharesToSell} NVDA LMT $${limit.toFixed(2)}`,
    });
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
                tk('NVDA', 120.5, 1.2, { score: 3, rsi: 61, macd_status: 'BULLISH', net_gex_total: 0.021, volume: 182_400_000, rvol: 1.3, fib_forecast: { mode: 'EXTENSION', pA: 118, pB: 122, pC: 119.5, impulse: 4, t1_100: 123.5, t2_1618: 125.97, t3_2618: 129.97,
                    next_resistance: 122, next_resistance_label: 'Session HOD', distance_to_next_pct: 1.24, daily_peak_target: 122, daily_peak_atr: 123, daily_peak_status: 'EXPANDING', atr_confluence: true } }),
                tk('AMD', 152.3, -0.8, { score: -1, rsi: 47, macd_status: 'NEUTRAL', net_gex_total: 0.004, volume: 31_200_000, rvol: 0.9 }),
                tk('PLTR', 140.0, -2.1, { score: -2, rsi: 41, vwap: 141.2, macd_status: 'BEARISH', net_gex_total: -0.008, volume: 64_800_000, rvol: 1.6, fib_forecast: { mode: 'RETRACEMENT', pA: 138, pB: 144, pC: 138, impulse: 6, t1_100: 144, t2_1618: 147.71, t3_2618: 153.71,
                    next_resistance: 141, next_resistance_label: '0.500 Retracement', distance_to_next_pct: 0.71, daily_peak_target: 144, daily_peak_atr: 145, daily_peak_status: 'PULLBACK', atr_confluence: false } }),
                tk('MSFT', 431.2, 0.6, { score: 2, rsi: 56, macd_status: 'BULLISH', net_gex_total: 0.012, volume: 18_900_000, rvol: 1.4 }),
                tk('TSLA', 342.8, 1.45, { score: 1, rsi: 58, macd_status: 'BULLISH', net_gex_total: -0.003, volume: 88_100_000 }),
                tk('AMZN', 214.6, 0.9, { score: 3, rsi: 60, macd_status: 'BULLISH', net_gex_total: 0.009, volume: 34_500_000, rvol: 1.2 }),
                tk('META', 612.4, -0.4, { score: 0, rsi: 50, macd_status: 'NEUTRAL', net_gex_total: 0.002, volume: 11_300_000, rvol: 0.8 }),
                tk('JPM', 268.9, 0.5, { score: 2, rsi: 57, macd_status: 'BULLISH', net_gex_total: 0.005, volume: 8_700_000 }),
                tk('V', 321.7, -1.1, { score: -2, rsi: 43, macd_status: 'BEARISH', net_gex_total: -0.002, volume: 6_100_000, rvol: 1.2 }),
                tk('SPY', 718.68, -0.5, { net_gex_total: -0.013 }),
                tk('^VIX', 21.73, -8.74),
            ],
            alerts: { ...alerts, active_rules_count: alerts.rules.length, unacknowledged_count: alerts.unacknowledged_events.length },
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
            event_reactions: {
                available: true, as_of: '2026-12-08', next_event: 'FOMC Rate Decision',
                events: {
                    'FOMC Rate Decision': [
                        { ticker: 'SPY', releases: 16, up: 8, typical_move_pct: 0.7, normal_move_pct: 0.5, next_5d_pct: 0.4 },
                        { ticker: 'AMD', releases: 16, up: 9, typical_move_pct: 2.4, normal_move_pct: 1.9, next_5d_pct: 1.1 },
                        { ticker: 'NVDA', releases: 16, up: 9, typical_move_pct: 2.2, normal_move_pct: 1.6, next_5d_pct: 0.8 },
                        { ticker: 'PLTR', releases: 16, up: 7, typical_move_pct: 3.6, normal_move_pct: 2.3, next_5d_pct: -0.9 },
                    ],
                    'US CPI': [
                        { ticker: 'SPY', releases: 23, up: 13, typical_move_pct: 0.8, normal_move_pct: 0.5, next_5d_pct: 0.3 },
                        { ticker: 'AMD', releases: 23, up: 12, typical_move_pct: 2.6, normal_move_pct: 1.9, next_5d_pct: -0.4 },
                        { ticker: 'NVDA', releases: 23, up: 14, typical_move_pct: 2.5, normal_move_pct: 1.6, next_5d_pct: 1.2 },
                        { ticker: 'PLTR', releases: 23, up: 11, typical_move_pct: 3.1, normal_move_pct: 2.3, next_5d_pct: 0.6 },
                    ],
                    'Non-Farm Payrolls': [
                        { ticker: 'SPY', releases: 23, up: 12, typical_move_pct: 0.6, normal_move_pct: 0.5, next_5d_pct: 0.2 },
                        { ticker: 'AMD', releases: 23, up: 11, typical_move_pct: 2.1, normal_move_pct: 1.9, next_5d_pct: 0.5 },
                        { ticker: 'NVDA', releases: 23, up: 12, typical_move_pct: 1.9, normal_move_pct: 1.6, next_5d_pct: 0.7 },
                        { ticker: 'PLTR', releases: 23, up: 13, typical_move_pct: 2.7, normal_move_pct: 2.3, next_5d_pct: 1.4 },
                    ],
                    'Core PCE': [
                        { ticker: 'SPY', releases: 22, up: 12, typical_move_pct: 0.5, normal_move_pct: 0.5, next_5d_pct: 0.3 },
                        { ticker: 'AMD', releases: 22, up: 10, typical_move_pct: 1.8, normal_move_pct: 1.9, next_5d_pct: -0.2 },
                        { ticker: 'NVDA', releases: 22, up: 11, typical_move_pct: 1.7, normal_move_pct: 1.6, next_5d_pct: 0.4 },
                        { ticker: 'PLTR', releases: 22, up: 12, typical_move_pct: 2.2, normal_move_pct: 2.3, next_5d_pct: 0.9 },
                    ],
                },
            },
            portfolio_risk: {
                available: true, as_of: '2026-12-08', annual_volatility_pct: 38.2, average_correlation: 0.61, sp500_beta: 1.65, worst_1y_fall: { pct: -32.4, sessions: 251 },
                holdings: [
                    { ticker: 'NVDA', weight_pct: 44, risk_share_pct: 48, sp500_beta: 1.72, below_1y_high_pct: -8.6, vol_rank_pct: 46 },
                    { ticker: 'PLTR', weight_pct: 39, risk_share_pct: 37, sp500_beta: 1.58, below_1y_high_pct: -21.3, vol_rank_pct: 84 },
                    { ticker: 'AMD', weight_pct: 17, risk_share_pct: 15, sp500_beta: 1.66, below_1y_high_pct: -14.9, vol_rank_pct: 18 },
                ],
                most_correlated: [{ tickers: ['NVDA', 'AMD'], correlation: 0.74 }],
                not_measured: [],
            },
            colab_regime_hmm: {
                loaded: true, fresh: true, sessions_used: 500, current_state: 'ROTATION_CHOP', p_stress_or_crisis_5d_pct: 24.0,
                avg_corr_20d: 0.41, corr_zscore: 0.6, correlation_spike_warning: false, stress_early_warning: false,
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
        '/api/alerts': { ...alerts, sentinel, news_monitor: newsMonitor },
        '/api/alert_sentinel': sentinel,
        '/api/analytics/sector_rotation': {
            available: true, state: 'CALM', as_of_date: '2026-12-08', gics_available: 11, gics_total: 11,
            rotation_index: 34, rotation_index_prev_5d: 30, rotation_index_delta_5d: 4, intensity_label: 'MODERATE', macro_tilt: 'NEUTRAL',
            sectors: [], early_inflows: [], early_outflows: [], held_outflow_warnings: [], held_inflow_tailwinds: [], watchlist_inflow_leaders: [],
            ticker_sectors: { NVDA: semis, AMD: semis, PLTR: software },
        },
        '/api/analytics/bond_stress': {
            available: true, state: 'CALM', both_rising: false, lookback_obs: 20, reason: null,
            thresholds: { watch: { yield_bp: '10', spread_bp: '15' }, warning: { yield_bp: '25', spread_bp: '50' } },
            series: {
                DGS10: { available: true, label: '10Y Treasury yield', prior_pct: '4.10', latest_pct: '4.14', change_bp: '4', latest_date: '2026-12-07' },
                BAMLH0A0HYM2: { available: true, label: 'US High Yield spread (OAS)', prior_pct: '3.05', latest_pct: '3.02', change_bp: '-3', latest_date: '2026-12-04' },
            },
        },
        '/api/analytics/execution': {
            source: 'python_deterministic',
            macro_calendar: { shield_active: true, stop_tighten_factor: 0.5 },
            cash_reconciliation: { proof: 'Proof: Internally verified 2500.00 EUR Cash Active / 0.00 EUR Allocated this cycle = 2500.00 EUR Unallocated' },
            positions: [{
                ticker: 'NVDA', shares: 20, price: 120.5, sweep_limit_usd: 119.9,
                tranches: { '25pct': { sell_shares: 5 }, '50pct': { sell_shares: 10 }, '100pct': { sell_shares: 20 } },
                trailing_stop: { anchor_price: 119.9, anchor_source: 'vwap', pct_distance_from_anchor: 0.5, effective_stop_pct: 1.0, effective_stop_price: 118.7 },
                fib_limit_ladder: [ladderTier('T1', '1.000 Measured Move', 25, 5, 123.19), ladderTier('T2', '1.618 Golden Ratio', 50, 10, 125.66)],
                order_directives: [],
            }],
            order_directives: [],
        },
        '/api/analytics/peak/NVDA': {
            status: 'ok', ticker: 'NVDA', p50_peak_usd: 122.6, p75_peak_usd: 124.1, predicted_peak_low_usd: 122.6, predicted_peak_high_usd: 124.1,
            front_run_sell_limit_usd: 122.29, exhaustion_score: 35, exhaustion_state: 'BUILDING', signals: [],
            profile: { status: 'ok', sessions_analyzed: 60, median_peak_time_et: '10:05', peak_window_start_et: '09:45', peak_window_end_et: '10:45', pct_peaking_before_1030: 58.3, avg_fade_from_peak_pct: -2.1 },
        },
        '/api/analytics/buyback/NVDA': {
            ticker: 'NVDA', as_of_et: '12:55', borrow: { warn: false, text: '0.3% a year (2026-12-08). Low.' },
            checks: [
                { label: 'VIX falling', ok: true, detail: '21.73, below its 20 EMA of 22.40' },
                { label: 'Price above VWAP', ok: true, detail: '$120.50, above $119.90' },
            ],
        },
        '/api/colab/status': {
            transport: { mode: 'cli', ready: true },
            artifacts: { quant_scout: { loaded: true, item_count: scoutIdeas.length, freshness: { fresh: true, stale: false, age_hours: 1.0, ttl_hours: 48 } } },
            pipeline: { state: 'idle', jobs: {} },
        },
        '/api/colab/artifacts/quant_scout': {
            artifact_type: 'quant_scout', loaded: true, freshness: { fresh: true, stale: false, age_hours: 1.0, ttl_hours: 48 },
            data: { schema_version: '2.0', universe_size: 520, candidates: scoutIdeas },
        },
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

function createDemoServer() {
    return http.createServer((req, res) => {
        const pathname = new URL(req.url, `http://127.0.0.1:${SERVER_PORT}`).pathname;
        if (pathname.startsWith('/api')) {
            const api = buildDemoApi(); // rebuilt each time so "updated" timestamps stay current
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

// Runs in the page once the dashboard has rendered; returns 'ok' or what went wrong.
function prepareExpression(view) {
    const body = {
        today: `window.setWorkspaceView('today');`,
        'metric-guide': `window.setWorkspaceView('today'); document.getElementById('metric-guide-btn').click();`,
        pro: `window.setWorkspaceView('today'); document.getElementById('table-view-pro-btn').click();`,
        portfolio: `window.setWorkspaceView('portfolio');`,
        ticket: `await window.openExecutionPlanModal('NVDA');`,
        alerts: `window.setWorkspaceView('alerts');`,
        council: `
            const ui = window.chatUI;
            if (!ui) return 'chatUI not found';
            ui.show();
            ui.appendMessage('user', 'Review my portfolio before the FOMC decision.', false);
            ui.appendMessage('ai', ${JSON.stringify(DEMO_COUNCIL_REPLY)}, false, 0, null, 'gemini-helium-high');
            await new Promise((r) => setTimeout(r, 800));
            const replies = document.querySelectorAll('.modern-message.ai');
            if (replies.length) replies[replies.length - 1].scrollIntoView({ block: 'start' });`,
    }[view];
    return `(async () => { try { ${body} window.scrollTo(0, 0); return 'ok'; } catch (err) { return String(err); } })()`;
}

async function captureShot(cdp, shot) {
    // Start each picture from a first visit, so a setting from the previous one (Pro table, open chat) is not kept.
    await cdp.send('Page.navigate', { url: 'about:blank' });
    await cdp.send('Storage.clearDataForOrigin', { origin: `http://127.0.0.1:${SERVER_PORT}`, storageTypes: 'all' });
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: shot.width, height: shot.height, deviceScaleFactor: shot.scale, mobile: false });
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${SERVER_PORT}/` });
    await sleep(5000); // let the dashboard poll the demo API and render
    const evaluated = await cdp.send('Runtime.evaluate', { returnByValue: true, awaitPromise: true, expression: prepareExpression(shot.view) });
    const status = evaluated.result && evaluated.result.result && evaluated.result.result.value;
    if (status !== 'ok') throw new Error(`Could not prepare view (${shot.view}): ${status}`);
    await sleep(1500);
    const png = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.mkdirSync(path.dirname(shot.out), { recursive: true });
    fs.writeFileSync(shot.out, Buffer.from(png.result.data, 'base64'));
    console.log(`Saved ${shot.out} (${shot.width * shot.scale}x${shot.height * shot.scale})`);
}

async function main() {
    const opts = parseArgs(process.argv.slice(2));
    const shots = opts.guide ? GUIDE_SHOTS : [opts];
    const browserPath = findBrowser();
    const server = createDemoServer();
    await new Promise((resolve, reject) => { server.once('error', reject); server.listen(SERVER_PORT, '127.0.0.1', resolve); });
    const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'gem-demo-shot-'));
    const browser = spawn(browserPath, [
        '--headless=new', `--remote-debugging-port=${DEBUG_PORT}`, `--user-data-dir=${profileDir}`,
        '--hide-scrollbars', '--no-first-run', `--window-size=${shots[0].width},${shots[0].height}`, 'about:blank',
    ], { stdio: 'ignore' });
    let cdp = null;
    try {
        cdp = await connectCdp();
        await cdp.send('Page.enable');
        await cdp.send('Runtime.enable');
        // No fades, so nothing is photographed halfway. Other animations stay on: with none at all, headless captures stall.
        await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: `document.addEventListener('DOMContentLoaded', () => {
            const style = document.createElement('style');
            style.textContent = '*, *::before, *::after { transition: none !important; } .modal-overlay, .modal-overlay * { animation: none !important; }';
            document.head.appendChild(style);
        });` });
        for (const shot of shots) await captureShot(cdp, shot);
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
