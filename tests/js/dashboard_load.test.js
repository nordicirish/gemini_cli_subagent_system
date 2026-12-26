// Dashboard load test: runs static/index.html with portfolio.js, app.js and modern_ui.js as real
// classic scripts (shared global scope, page order) in jsdom against a mocked API. Catches
// cross-file problems a per-file syntax check cannot: duplicate top-level declarations, load-order
// bugs, and one file silently overriding another's functions.
// Run: npm install && node tests/js/dashboard_load.test.js
const path = require('path');
const fs = require('fs');
const assert = require('assert');
const { JSDOM, VirtualConsole } = require('jsdom');

const staticDir = process.argv[2] || path.join(__dirname, '..', '..', 'static');
const read = (rel) => fs.readFileSync(rel, 'utf8');
const localNodeModules = path.join(__dirname, '..', '..', 'node_modules');
const envNodePath = (process.env.NODE_PATH || '').split(path.delimiter).find((p) => p && fs.existsSync(p));
const nodeModules = fs.existsSync(localNodeModules) ? localNodeModules : (envNodePath || localNodeModules);

const API = {
    '/api/tickers': { tickers: ['NVDA'], macro: ['SPY', '^VIX'], macro_labels: { SPY: 'S&P 500', '^VIX': 'CBOE VIX' } },
    '/api/basket': {
        portfolio: [{ ticker: 'NVDA', shares: 10, wac: 100.0 }],
        unallocated_cash_eur: 1000.0, unallocated_cash_usd: 1097.7,
        eurusd_rate: 1.0977, eurusd_rate_as_of: '2026-11-24T16:00:00Z',
    },
    '/api/watchlist': ['AMD'],
    '/api/trades': {
        status: 'success',
        trades: [{
            trade_id: 'a'.repeat(32), ticker: 'NVDA', side: 'SELL', shares: 4, price_usd: 132,
            market_price_usd: 120, market_price_source: 'BATCH_QUOTE', market_price_freshness: 'CURRENT',
            market_session: 'OPEN', fee: 6, fee_currency: 'EUR', realized_pnl_eur: 74,
            executed_at_utc: '2026-11-24T15:30:00Z', note: '<b>trim</b>',
        }],
    },
    '/api/scout_categories': ['AI_INFRA'],
    '/api/scout_sectors': [],
    '/api/scout_config': { scout_limit: 5, scout_max_rsi: 70 },
    '/api/data': {
        status: 'OPEN',
        timestamp: '2026-11-24T16:00:00Z',
        // Watchlist comes from the SSoT (the only place /api/data publishes it)
        local_storage_state: { mutable_state: { portfolio_snapshot: [{ ticker: 'NVDA', shares: 10, wac: 100 }], watched_tickers: ['AMD', 'PLTR', 'TSLA'] } },
        tickers: [
            {
                ticker: 'NVDA', price: 120.5, session_change_pct: 1.2, gap_percent: 0.1, atr_percent: 2.5, rsi: 55, vwap: 119,
                volatility_regime: 'ELEVATED', vix_price: 24.5,
                fib_forecast: {
                    mode: 'EXTENSION', pA: 118.0, pB: 122.0, pC: 119.5, impulse: 4.0,
                    t1_100: 123.5, t2_1618: 125.97, t3_2618: 129.97,
                    next_resistance: 122.0, next_resistance_label: 'Session HOD', distance_to_next_pct: 1.24,
                    daily_peak_target: 122.0, daily_peak_atr: 123.0, daily_peak_status: 'EXPANDING', atr_confluence: true,
                },
            },
            {
                ticker: 'SPY', price: 718.68, session_change_pct: -0.5, gap_percent: -0.2, atr_percent: 1.1, rsi: 48, vwap: 719.0, net_gex_total: -0.013,
            },
            {
                ticker: '^VIX', price: 33.42, session_change_pct: 26.75, gap_percent: 6.83, atr_percent: 15.0, rsi: 64,
            },
            // Warm-up row: no numbers yet. Used to throw in renderRow and blank the whole table.
            { ticker: 'AMD', price: null, session_change_pct: null, gap_percent: null, atr_percent: null, rsi: null },
            {
                ticker: 'PLTR', price: 140.0, session_change_pct: -2.1, gap_percent: -0.5, atr_percent: 3.1, rsi: 41, vwap: 141.5, volume: 2500000, rvol: 0.62,
                fib_forecast: {
                    mode: 'RETRACEMENT', pA: 138.0, pB: 144.0, pC: 138.0, impulse: 6.0,
                    t1_100: 144.0, t2_1618: 147.71, t3_2618: 153.71,
                    next_resistance: 141.0, next_resistance_label: '0.500 Retracement', distance_to_next_pct: 0.71,
                    daily_peak_target: 144.0, daily_peak_atr: 145.0, daily_peak_status: 'PULLBACK', atr_confluence: false,
                },
            },
            // TSLA is on the watchlist but not scanned yet: must still get a row.
        ],
        alerts: {
            rules: [
                { rule_id: 'trg-1', ticker: 'NVDA', metric: 'price', op: 'crosses_above', target: 122.0, label: 'HOD Break', source: 'sentinel', enabled: true, trigger_count: 1 },
            ],
            unacknowledged_events: [
                { event_id: 'evt-1', rule_id: 'trg-1', ticker: 'NVDA', severity: 'warning', label: 'HOD Break', message: 'NVDA: HOD Break (price=122.10 crosses_above 122.00) · ⏱ fired near the European close (11:30 ET) <b>x</b>' },
                { event_id: 'evt-2', rule_id: 'trg-2', ticker: 'NVDA', severity: 'info', label: 'Stale Support', message: 'NVDA: Stale Support Trigger' },
                { event_id: 'evt-3', rule_id: 'trg-3', ticker: 'PLTR', severity: 'info', label: 'Minor Bounce', message: 'PLTR: Minor Bounce' },
                { event_id: 'evt-4', rule_id: 'trg-4', ticker: 'PLTR', severity: 'critical', label: 'Stop Breach', message: 'PLTR: Stop Breach' },
                { event_id: 'evt-n1', rule_id: 'news_monitor:abc', ticker: '', severity: 'warning', source: 'news_monitor', news_category: 'political', url: 'https://example.com/tariffs', torque_score: 7, direction: 'macro_risk', feed: 'Treasury/USTR', message: 'New chip tariffs announced', related_count: 2 },
                { event_id: 'evt-n2', rule_id: 'news_monitor:def', ticker: '', severity: 'info', source: 'news_monitor', news_category: 'sec_filing', url: 'javascript:alert(1)', torque_score: 5, feed: 'SEC 8-K', message: '8-K filed <img src=x onerror=alert(1)>' },
            ],
            active_rules_count: 1,
            unacknowledged_count: 2,
        },
    },
    '/api/alerts': {
        rules: [
            { rule_id: 'trg-1', ticker: 'NVDA', metric: 'price', op: 'crosses_above', target: 122.0, label: 'HOD Break', source: 'sentinel', enabled: true, trigger_count: 1 },
        ],
        unacknowledged_events: [
            { event_id: 'evt-1', rule_id: 'trg-1', ticker: 'NVDA', severity: 'warning', label: 'HOD Break', message: 'NVDA: HOD Break (price=122.10 crosses_above 122.00) · ⏱ fired near the European close (11:30 ET) <b>x</b>' },
        ],
        sentinel: { enabled: false, provider: 'gemini_free', interval_sec: 600, model_chain: ['gemini-2.5-flash-lite'], api_key_configured: true, last_run: { model_used: 'gemini-2.0-flash-lite', fallback_count: 1 } },
        news_monitor: {
            config: { enabled: true, interval_sec: 600, use_llm: true },
            api_key_configured: false,
            last_poll: { status: 'OK', finished_at_utc: '2026-11-24T15:30:00Z', new: 4, alerts_emitted: 1, feed_errors: {} },
            recent_hits: [{ category: 'political', torque_score: 7, one_line_summary: 'Tariffs on chips <b>now</b>', url: 'https://example.com/tariffs', affected_tickers: ['NVDA'] }],
        },
    },
    '/api/alert_sentinel': { enabled: false, provider: 'gemini_free', interval_sec: 600, model_chain: ['gemini-2.5-flash-lite'], api_key_configured: true, last_run: { model_used: 'gemini-2.0-flash-lite', fallback_count: 1 } },
    '/api/proposals': { status: 'success', proposals: [] },
    '/api/analytics': {
        event_reactions: {
            available: true,
            as_of: '2026-11-24',
            next_event: 'US CPI',
            events: {
                'FOMC Rate Decision': [{ ticker: 'SPY', releases: 16, up: 7, typical_move_pct: 0.6, normal_move_pct: 0.5, next_5d_pct: 0.4 }],
                'US CPI': [{ ticker: 'NVDA', releases: 23, up: 14, typical_move_pct: 3.1, normal_move_pct: 1.5, next_5d_pct: -1.2 }, { ticker: 'AMD', releases: 3, up: null, typical_move_pct: null, normal_move_pct: null, next_5d_pct: null }],
            },
        },
        portfolio_risk: {
            available: true,
            as_of: '2026-11-24',
            sp500_beta: 1.42,
            worst_1y_fall: { pct: -31.2, sessions: 251 },
            holdings: [{ ticker: 'NVDA', weight_pct: 40, risk_share_pct: 70, sp500_beta: 1.85, below_1y_high_pct: -12.4, vol_rank_pct: 91 }, { ticker: 'AMD', weight_pct: 60, risk_share_pct: 30 }],
            most_correlated: [{ tickers: ['NVDA', 'AMD'], correlation: 0.81 }],
            not_measured: [],
        },
        regime: {
            volatility_state: 'ELEVATED_VOLATILITY',
            strategy_permissibility: {
                Momentum_Breakouts: false,
                Episodic_Pivots: false,
                Long_Pullback_Continuations: false,
                Short_Pullback_Continuations: true,
                Mean_Reversion: true,
            },
        },
        macro_calendar: {
            shield_active: true,
            stop_tighten_factor: 0.5,
            sizing_dampener: 0.5,
            next_event: { name: 'FOMC Rate Decision', date: '2026-12-09', time_et: '14:00', tier: 'TIER_1', hours_away: 18.5 },
            upcoming_events: [{ name: 'FOMC Rate Decision', date: '2026-12-09', time_et: '14:00', tier: 'TIER_1', hours_away: 18.5 }],
        },
        global_vetoes: [{ rule_id: 'ENH_72', reason: 'VIX >= 20 new-risk long veto' }],
        new_buy_limits: {
            size_cap: '0.50',
            binding_rule: 'A-3',
            rates_credit_stress_state: 'WARNING',
            rates_credit_stress_cap: '0.50',
            macro_shield_cap: '0.5',
            blocked_setups: ['MOMENTUM_BREAKOUT', 'EPISODIC_PIVOT'],
            unknown_inputs: [],
        },
        positions: [
            {
                ticker: 'NVDA',
                sweep_limit_usd: 119.90,
                tranches: { '25pct': { sell_shares: 2 }, '50pct': { sell_shares: 5 } },
                triggered_mandates: [],
            },
        ],
        watchlist_signals: [
            { ticker: 'PLTR', setup: 'PULLBACK_CONTINUATION', direction: 'LONG', strategy_permissible: false, rvol: 0.62 },
            { ticker: 'SNAP', setup: 'PULLBACK_CONTINUATION', direction: 'SHORT', strategy_permissible: false, blocked_by: 'ENH_263', rvol: 0.9 },
        ],
        colab_vol_surface: {
            loaded: true,
            fresh: true,
            stale: false,
            generated_at_utc: '2026-11-26T20:00:00Z',
            tickers: {
                NVDA: {
                    atm_iv_30d: 44.5,
                    svi_skew_25d: -4.1,
                    gamma_flip_multi_expiry: 118.5,
                    net_gex_multi_expiry: 320.0,
                    vanna_exposure: 18.5,
                    charm_decay_bias: -3.2,
                    dealer_flow_regime: 'VANNA_TAILWIND',
                    expiries_analyzed: 5,
                    stale: false,
                },
            },
        },
        colab_sec_nlp: {
            loaded: true,
            fresh: true,
            stale: false,
            generated_at_utc: '2026-11-26T20:00:00Z',
            model_used: 'ProsusAI/finbert',
            tickers: {
                PLTR: {
                    dilution_risk_score: 72.0,
                    catalyst_sentiment: -0.25,
                    offering_overhang_flag: true,
                    going_concern_flag: false,
                    earnings_tone_delta: -0.1,
                    filings_analyzed: 3,
                    evidence_snippets: ['424B5 shelf <script>alert(1)</script>'],
                    stale: false,
                    model_used: 'ProsusAI/finbert',
                },
            },
        },
        colab_regime_hmm: {
            loaded: true,
            fresh: true,
            stale: false,
            age_hours: 0.3,
            generated_at_utc: '2026-12-22T22:00:00Z',
            advisory_only: true,
            device_used: 'cuda:Tesla T4',
            current_state: 'ROTATION_CHOP',
            state_probs: { CALM_TREND: 0.25, ROTATION_CHOP: 0.55, HIGH_VOL_STRESS: 0.16, CRISIS_CONTAGION: 0.04 },
            p_stress_or_crisis_5d_pct: 22.0,
            p_regime_shift_5d_pct: 28.0,
            avg_corr_20d: 0.48,
            corr_zscore: 0.6,
            correlation_spike_warning: false,
            stress_early_warning: false,
        },
    },
    '/api/analytics/execution': {
        source: 'python_deterministic',
        macro_calendar: { shield_active: true, stop_tighten_factor: 0.5 },
        cash_reconciliation: { proof: 'Proof: Internally verified 1000.00 EUR Cash Active / 0.00 EUR Allocated this cycle = 1000.00 EUR Unallocated' },
        positions: [
            {
                ticker: 'NVDA',
                shares: 10,
                price: 120.5,
                sweep_limit_usd: 119.90,
                tranches: { '25pct': { sell_shares: 2 }, '50pct': { sell_shares: 5 }, '100pct': { sell_shares: 10 } },
                trailing_stop: {
                    anchor_price: 119.0,
                    pct_distance_from_anchor: 1.26,
                    effective_stop_pct: 1.0,
                    effective_stop_price: 117.81,
                },
                fib_limit_ladder: [
                    { tier: 'T1', label: '1.000 Measured Move', tranche_pct: 25, sell_shares: 2, limit_usd: 123.19, est_proceeds_usd: 246.38, est_proceeds_eur: 224.45, after_fees: { fee_eur: 8.67, net_eur: 215.78, fee_pct: 3.86 }, order_text: 'SELL 2 NVDA LMT $123.19' },
                    { tier: 'T2', label: '1.618 Golden Ratio', tranche_pct: 50, sell_shares: 5, limit_usd: 125.65, est_proceeds_usd: 628.25, est_proceeds_eur: 572.33, order_text: 'SELL 5 NVDA LMT $125.65' },
                ],
                order_directives: [],
            },
        ],
        order_directives: [],
    },
    '/api/analytics/backtest': {
        total_logged: 8,
        evaluated_count: 5,
        pending_count: 2,
        excluded_count: 1,
        unexamined_due_to_limit: 0,
        eval_date_start: '2026-11-02',
        eval_date_end: '2026-11-18',
        hit_rate_pct: 60.0,
        avg_ret_5d_pct: 2.45,
        avg_gross_directional_ret_5d_pct: 3.10,
        avg_directional_vs_spy_5d_pct: 1.85,
        avg_net_directional_ret_5d_pct: 2.15,
        statistical_summary: {
            evaluated_count: 5,
            effective_independent_count: 3,
            hit_rate_ci95_pct: [23.1, 88.2],
            hit_rate_ci95_spans_50: true,
        },
        reconciliation: {
            excluded_total: 1,
            unexamined_due_to_limit: 0,
            logged_without_valid_sa: 2,
        },
        evidence_coverage: {
            logged_recommendations: 8,
            evaluated_recommendations: 5,
            pending_recommendations: 2,
            excluded_recommendations: 1,
            unexamined_due_to_limit: 0,
            is_subset_of_logged: true,
            logged_missing_sa: 2,
            logged_invalid_sa: 0,
            logged_without_valid_sa: 2,
            agreement_stratification_sample_size: 3,
            market_context_snapshots: {
                logged: { complete: 3, partial: 2, unavailable: 3 },
                evaluated: { complete: 2, partial: 1, unavailable: 2 },
            },
        },
        agreement_score_outcome_stratification: {
            metric_meaning: 'consensus_strength_not_probability_of_success',
            stratified_count: 3,
            excluded_missing_sa_count: 2,
            excluded_invalid_sa_count: 0,
            buckets: {
                '<0.60': { count: 0, hit_rate_pct: null },
                '0.60-0.79': { count: 1, hit_rate_pct: 100.0 },
                '>=0.80': { count: 2, hit_rate_pct: 50.0 },
            },
        },
        friction_model: {
            us_round_trip_pct: 1.13,
            excludes_min_fee_floor: true,
        },
        by_action: {
            BUY: { count: 3, hit_rate_pct: 66.7, avg_net_directional_ret_5d_pct: 2.80 },
            TRIM: { count: 2, hit_rate_pct: 50.0, avg_net_directional_ret_5d_pct: 1.18 },
        },
    },
    '/api/analytics/bond_stress': {
        available: true,
        state: 'WARNING',
        both_rising: true,
        lookback_obs: 20,
        thresholds: { watch: { yield_bp: '10', spread_bp: '15' }, warning: { yield_bp: '25', spread_bp: '50' } },
        series: {
            DGS10: { available: true, label: '10Y Treasury yield', prior_pct: '4.00', latest_pct: '4.30', change_bp: '30', latest_date: '2026-12-01' },
            BAMLH0A0HYM2: { available: true, label: 'US High Yield spread (OAS)', prior_pct: '3.00', latest_pct: '3.60', change_bp: '60', latest_date: '2026-12-01' },
        },
        reason: null,
    },
    '/api/analytics/sector_rotation': {
        available: true,
        state: 'WATCH',
        as_of_date: '2026-12-02',
        gics_available: 11,
        gics_total: 11,
        rotation_index: 68,
        rotation_index_prev_5d: 52,
        rotation_index_delta_5d: 16,
        intensity_label: 'STRONG',
        spread_5d_pct: '4.80',
        macro_tilt: 'DEFENSIVE_SHIFT',
        defensive_tilt_5d_pct: '2.45',
        benchmark: { symbol: 'SPY', price: '600.00', ret_1d_pct: '-0.20', ret_5d_pct: '-0.50', ret_20d_pct: '1.10', as_of_date: '2026-12-02' },
        early_inflows: [
            { etf: 'XBI', sector: 'Biotech', short_label: 'Biotech', phase: 'ROTATING_IN', strength_score: 48, flow_score: 48, rs_5d_pct: '1.60', rs_accel_pct: '1.10', rvol_5d: '1.18', held_tickers: [], watchlist_tickers: ['REGN'] },
        ],
        early_outflows: [
            { etf: 'SMH', sector: 'Semiconductors', short_label: 'Semis', phase: 'ROTATING_OUT', strength_score: 64, flow_score: -64, rs_5d_pct: '-2.20', rs_accel_pct: '-2.80', rvol_5d: '1.45', held_tickers: ['NVDA'], watchlist_tickers: ['AMD'] },
        ],
        held_outflow_warnings: [],
        held_inflow_tailwinds: [],
        watchlist_inflow_leaders: [
            { etf: 'XBI', sector: 'Biotech', phase: 'ROTATING_IN', strength_score: 72, rs_5d_pct: '2.60', tickers: ['REGN'] },
        ],
        thresholds: {
            active: {
                held_outflow_min_strength: 55,
                early_inflow_min_strength: 65,
                early_inflow_min_rvol: '1.20',
                defensive_shift_min_index: 45,
            },
            labels: {
                held_outflow_min_strength: 'Held outflow min strength',
                early_inflow_min_strength: 'Early inflow min strength',
                early_inflow_min_rvol: 'Early inflow min 5D rVol',
                defensive_shift_min_index: 'Defensive shift min index',
            },
            custom_keys: ['held_outflow_min_strength'],
            custom_count: 1,
        },
        alert_performance: {
            total_logged: 6,
            evaluated_count: 4,
            pending_count: 2,
            hit_rate_pct: 75.0,
            false_alarm_rate_pct: 25.0,
            avg_vs_spy_5d_pct: 1.85,
            by_signal: {
                held_outflow: { logged: 3, evaluated: 2, pending: 1, hits: 2, false_alarms: 0, hit_rate_pct: 100.0, false_alarm_rate_pct: 0.0, avg_vs_spy_5d_pct: -2.4, hit_avg_strength: 62, false_alarm_avg_strength: null },
                early_inflow: { logged: 2, evaluated: 1, pending: 1, hits: 1, false_alarms: 0, hit_rate_pct: 100.0, false_alarm_rate_pct: 0.0, avg_vs_spy_5d_pct: 3.1, hit_avg_strength: 71, false_alarm_avg_strength: null },
                defensive_shift: { logged: 1, evaluated: 1, pending: 0, hits: 0, false_alarms: 1, hit_rate_pct: 0.0, false_alarm_rate_pct: 100.0, avg_vs_spy_5d_pct: 1.2, hit_avg_strength: null, false_alarm_avg_strength: 47 },
            },
        },
        pending_tuning_proposals: [
            {
                id: 'imp-rot-1',
                kind: 'rotation_tuning',
                source: 'Review Engine',
                text: 'Raise defensive shift index threshold to cut false alarms.',
                changes: { defensive_shift_min_index: 55 },
                previous_values: { defensive_shift_min_index: 45 },
                justification: 'Defensive shift had 1 false alarm at rotation_index 47.',
            },
        ],
        sectors: [
            { etf: 'XLK', sector: 'Technology', short_label: 'Tech', group: 'offensive', is_thematic: false, rs_1d_pct: '-0.80', rs_5d_pct: '-1.90', rs_20d_pct: '2.10', rs_accel_pct: '-2.43', rvol_5d: '1.32', phase: 'ROTATING_OUT', strength_score: 58, flow_score: -58, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLC', sector: 'Communication Services', short_label: 'Comm Svcs', group: 'offensive', is_thematic: false, rs_1d_pct: '-0.20', rs_5d_pct: '-0.70', rs_20d_pct: '1.20', rs_accel_pct: '-1.00', rvol_5d: '1.05', phase: 'ROTATING_OUT', strength_score: 41, flow_score: -41, flow_scaled: -50, momentum_scaled: -40, rrg_quadrant: 'LAGGING', rs_ratio: '98.50', rs_momentum: '98.80', flow_scaled_history: [-5, -10, -15, -20, -25, -30, -35, -40, -45, -50], rrg_tail: [['99.40', '99.60'], ['98.90', '99.20'], ['98.50', '98.80']], held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLY', sector: 'Consumer Discretionary', short_label: 'Cons Disc', group: 'offensive', is_thematic: false, rs_1d_pct: '-0.40', rs_5d_pct: '-1.10', rs_20d_pct: '-1.60', rs_accel_pct: '-0.70', rvol_5d: '0.98', phase: 'LAGGING', strength_score: 36, flow_score: -36, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLF', sector: 'Financials', short_label: 'Financials', group: 'cyclical', is_thematic: false, rs_1d_pct: '0.10', rs_5d_pct: '0.20', rs_20d_pct: '0.40', rs_accel_pct: '0.10', rvol_5d: '1.02', phase: 'NEUTRAL', strength_score: 12, flow_score: 12, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLI', sector: 'Industrials', short_label: 'Industrials', group: 'cyclical', is_thematic: false, rs_1d_pct: '0.05', rs_5d_pct: '0.15', rs_20d_pct: '0.30', rs_accel_pct: '0.08', rvol_5d: '0.95', phase: 'NEUTRAL', strength_score: 10, flow_score: 10, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLE', sector: 'Energy', short_label: 'Energy', group: 'cyclical', is_thematic: false, rs_1d_pct: '0.30', rs_5d_pct: '0.90', rs_20d_pct: '1.80', rs_accel_pct: '0.45', rvol_5d: '1.15', phase: 'LEADING', strength_score: 34, flow_score: 34, flow_scaled: -12, momentum_scaled: 54, rrg_quadrant: 'IMPROVING', rs_ratio: '99.64', rs_momentum: '101.62', flow_scaled_history: [-60, -55, -50, -44, -38, -32, -26, -20, -16, -12], rrg_tail: [['98.90', '100.40'], ['99.30', '101.10'], ['99.64', '101.62']], held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLB', sector: 'Materials', short_label: 'Materials', group: 'cyclical', is_thematic: false, rs_1d_pct: '-0.10', rs_5d_pct: '-0.25', rs_20d_pct: '-0.20', rs_accel_pct: '-0.20', rvol_5d: '0.90', phase: 'NEUTRAL', strength_score: 8, flow_score: -8, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLV', sector: 'Healthcare', short_label: 'Healthcare', group: 'defensive', is_thematic: false, rs_1d_pct: '0.60', rs_5d_pct: '1.80', rs_20d_pct: '-0.50', rs_accel_pct: '1.93', rvol_5d: '1.28', phase: 'ROTATING_IN', strength_score: 54, flow_score: 54, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLP', sector: 'Consumer Staples', short_label: 'Staples', group: 'defensive', is_thematic: false, rs_1d_pct: '0.40', rs_5d_pct: '1.30', rs_20d_pct: '0.10', rs_accel_pct: '1.28', rvol_5d: '1.18', phase: 'ROTATING_IN', strength_score: 42, flow_score: 42, held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLU', sector: 'Utilities', short_label: 'Utilities', group: 'defensive', is_thematic: false, rs_1d_pct: '0.50', rs_5d_pct: '1.60', rs_20d_pct: '2.20', rs_accel_pct: '1.05', rvol_5d: '1.22', phase: 'LEADING', strength_score: 48, flow_score: 48, flow_scaled: 20, momentum_scaled: -27, rrg_quadrant: 'WEAKENING', rs_ratio: '100.60', rs_momentum: '99.10', flow_scaled_history: [60, 58, 55, 50, 45, 40, 34, 29, 24, 20], rrg_tail: [['101.40', '100.20'], ['101.00', '99.60'], ['100.60', '99.10']], held_tickers: [], watchlist_tickers: [] },
            { etf: 'XLRE', sector: 'Real Estate', short_label: 'Real Estate', group: 'defensive', is_thematic: false, rs_1d_pct: '0.20', rs_5d_pct: '0.70', rs_20d_pct: '-0.80', rs_accel_pct: '0.90', rvol_5d: '1.04', phase: 'ROTATING_IN', strength_score: 26, flow_score: 26, held_tickers: [], watchlist_tickers: [] },
            { etf: 'SMH', sector: 'Semiconductors', short_label: 'Semis', group: 'offensive', is_thematic: true, parent_sector: 'Technology', rs_1d_pct: '-1.10', rs_5d_pct: '-2.20', rs_20d_pct: '2.40', rs_accel_pct: '-2.80', rvol_5d: '1.45', phase: 'ROTATING_OUT', strength_score: 64, flow_score: -64, flow_score_3d: -60, flow_history: [10, 4, null, -8, -20, -26, -35, -44, -52, -64], flow_delta_1d: -12, flow_delta_5d: -44, held_tickers: ['NVDA'], watchlist_tickers: ['AMD'] },
            { etf: 'IGV', sector: 'AI & Data', short_label: 'AI & Data', group: 'offensive', is_thematic: true, parent_sector: 'Technology', rs_1d_pct: '-0.30', rs_5d_pct: '-0.90', rs_20d_pct: '1.60', rs_accel_pct: '-1.30', rvol_5d: '1.12', phase: 'ROTATING_OUT', strength_score: 38, flow_score: -38, held_tickers: [], watchlist_tickers: ['PLTR'] },
            { etf: 'XBI', sector: 'Biotech', short_label: 'Biotech', group: 'offensive', is_thematic: true, parent_sector: 'Healthcare', rs_1d_pct: '1.20', rs_5d_pct: '2.60', rs_20d_pct: '0.20', rs_accel_pct: '2.55', rvol_5d: '1.38', phase: 'ROTATING_IN', strength_score: 72, flow_score: 72, flow_history: [0, 5, 12, 20, 31, 40, 48, 55, 63, 72], flow_delta_1d: 9, flow_delta_5d: 32, held_tickers: [], watchlist_tickers: ['REGN'] },
            { etf: 'ITA', sector: 'Aerospace & Defense', short_label: 'Defense', group: 'cyclical', is_thematic: true, parent_sector: 'Industrials', rs_1d_pct: '0.15', rs_5d_pct: '0.45', rs_20d_pct: '1.00', rs_accel_pct: '0.20', rvol_5d: '1.00', phase: 'NEUTRAL', strength_score: 18, flow_score: 18, flow_scaled: 30, momentum_scaled: 25, rrg_quadrant: 'LEADING', rs_ratio: '100.90', rs_momentum: '100.75', flow_scaled_history: [10, 12, 15, 17, 20, 22, 24, 26, 28, 30], rrg_tail: [['100.20', '99.80'], ['100.50', '100.30'], ['100.90', '100.75']], held_tickers: [], watchlist_tickers: [] },
        ],
    },
    '/api/calibration/status': {
        loaded: true,
        schema_version: '1.0',
        tickers_calibrated: ['NVDA'],
        imported_at_utc: '2026-11-26T17:00:00Z',
    },
    '/api/colab/status': {
        transport: {
            mode: 'stdio',
            ready: false,
            mcp_sdk_available: true,
            uvx_available: false,
            setup_hint: 'Install uv',
        },
        artifacts: {
            vol_surface: { loaded: true, freshness: { fresh: true, stale: false } },
            quant_scout: { loaded: true, freshness: { fresh: true, stale: false } },
            sec_nlp: { loaded: false },
            backtest_evidence: { loaded: true, freshness: { fresh: true, stale: false } },
            news_digest: { loaded: true, item_count: 3, freshness: { fresh: true, stale: false, age_hours: 2.5, ttl_hours: 24 } },
            tail_risk: { loaded: true, item_count: 2, freshness: { fresh: true, stale: false, age_hours: 0.4, ttl_hours: 24 } },
            regime_hmm: { loaded: true, item_count: 0, freshness: { fresh: true, stale: false, age_hours: 0.3, ttl_hours: 24 } },
        },
        schedule: {
            enabled: false,
            slots_et: ['09:45', '12:30', '15:15'],
            jobs: ['vol_surface', 'sec_nlp', 'tail_risk', 'regime_hmm', 'quant_scout'],
            next_slot_et: 'Tomorrow 09:45 ET',
            last_slot_key: null,
        },
        pipeline: {
            state: 'setup_required',
            trigger: 'startup',
            percent: 0,
            step_label: 'Install uv',
            jobs: {},
        },
    },
    '/api/colab/artifacts/regime_hmm': {
        artifact_type: 'regime_hmm',
        loaded: true,
        freshness: { fresh: true, stale: false, age_hours: 0.3, ttl_hours: 24.0 },
        data: {
            schema_version: '2.0',
            generated_at_utc: '2026-12-22T22:00:00Z',
            advisory_only: true,
            device_used: 'cuda:Tesla T4',
            sessions_used: 500,
            current_state: 'HIGH_VOL_STRESS',
            state_probs: { CALM_TREND: 0.08, ROTATION_CHOP: 0.22, HIGH_VOL_STRESS: 0.58, CRISIS_CONTAGION: 0.12 },
            p_stress_or_crisis_5d_pct: 48.5,
            p_regime_shift_5d_pct: 34.0,
            avg_corr_20d: 0.76,
            corr_zscore: 2.3,
            correlation_spike_warning: true,
            stress_early_warning: true,
        },
    },
    '/api/colab/artifacts/tail_risk': {
        artifact_type: 'tail_risk',
        loaded: true,
        freshness: { fresh: true, stale: false, age_hours: 0.4, ttl_hours: 24.0 },
        data: {
            schema_version: '2.0',
            generated_at_utc: '2026-12-22T22:00:00Z',
            device_used: 'cuda:Tesla T4',
            n_paths: 100000,
            sessions_used: 500,
            portfolio: {
                ann_vol_pct: 72.5,
                effective_df: 4.8,
                var_95_1d_pct: -8.1,
                cvar_95_1d_pct: -11.4,
                cvar_99_1d_pct: -18.2,
                var_95_5d_pct: -18.0,
                cvar_95_5d_pct: -24.6,
                cvar_99_5d_pct: -33.4,
                var_95_20d_pct: -32.0,
                cvar_95_20d_pct: -40.2,
                cvar_99_20d_pct: -51.0,
                stress_vix30_cvar_95_5d_pct: -36.5,
                stress_vix30_cvar_99_5d_pct: -49.8,
            },
            tickers: {
                UMAC: {
                    weight_pct: 60.0,
                    ann_vol_pct: 120.0,
                    jump_prob_daily_pct: 1.1,
                    avg_jump_down_pct: -28.0,
                    marginal_cvar_95_5d_pct: -19.2,
                    trim_15_cvar99_reduction_pct: 10.4,
                    gap_through_2pct_stop_prob_pct: 29.5,
                    gap_through_5pct_stop_prob_pct: 14.8,
                },
                AKAM: {
                    weight_pct: 40.0,
                    ann_vol_pct: 28.0,
                    jump_prob_daily_pct: 0.4,
                    avg_jump_down_pct: -9.5,
                    marginal_cvar_95_5d_pct: -5.4,
                    trim_15_cvar99_reduction_pct: 1.8,
                    gap_through_2pct_stop_prob_pct: 8.2,
                    gap_through_5pct_stop_prob_pct: 1.9,
                },
            },
        },
    },
    '/api/colab/artifacts/backtest_evidence': {
        artifact_type: 'backtest_evidence',
        loaded: true,
        freshness: { fresh: true, stale: false, age_hours: 1.0, ttl_hours: 168.0 },
        data: {
            schema_version: '2.0',
            generated_at_utc: '2026-11-26T20:00:00Z',
            protocol_06_read_only: true,
            folds: 6,
            universe_count: 15,
            friction_hurdle_pct: 0.85,
            stability_score: 0.83,
            baseline_metrics: { sharpe_ratio: 1.18, sortino_ratio: 1.5, max_drawdown_pct: -14.0, hit_rate_pct: 53.0, profit_factor: 1.4 },
            candidate_metrics: { sharpe_ratio: 1.44, sortino_ratio: 1.9, max_drawdown_pct: -10.2, hit_rate_pct: 58.0, profit_factor: 1.75 },
            modal_evaluation: {
                evaluation_scope: 'untouched_final_holdout_oos',
                holdout_bars: 65,
                baseline_metrics: { sharpe_ratio: 0.95, sortino_ratio: 1.2, max_drawdown_pct: -9.5, hit_rate_pct: 51.0, profit_factor: 1.3 },
                modal_metrics: { sharpe_ratio: 1.22, sortino_ratio: 1.6, max_drawdown_pct: -8.1, hit_rate_pct: 56.0, profit_factor: 1.55 },
            },
            proposal_gate: {
                eligible: true,
                reasons: [],
            },
            statistical_validation: {
                grid_size: 180,
                oos_observations: 180,
                deflated_sharpe_prob: 0.96,
                bootstrap_p_value: 0.02,
                bootstrap_sharpe_ci95: [1.05, 1.85],
            },
            proposed_rule_deltas: [
                {
                    rule_id: 'ENH_104',
                    parameter: 'trailing_stop_vwap_ext_pct',
                    current_value: 2.0,
                    proposed_value: 2.5,
                    rationale: 'OOS improvement <img src=x onerror=alert(1)>',
                },
            ],
        },
    },
    '/api/colab/artifacts/news_digest': {
        artifact_type: 'news_digest',
        loaded: true,
        freshness: { fresh: true, stale: false, age_hours: 2.5, ttl_hours: 24.0 },
        data: {
            schema_version: '2.0',
            generated_at_utc: '2026-11-26T18:00:00Z',
            model_used: 'google/gemma-4-26b-a4b-it+ProsusAI/finbert',
            universe_size: 550,
            lookback_hours: 48,
            tickers: {
                SMCI: { finbert_sentiment: 0.4, headline_count: 4, top_headline: 'SMCI headline', one_line_summary: 'Server demand lifts outlook <img src=x onerror=alert(1)>', sentiment_score: 0.62, catalyst_type: 'guidance', earnings_call_tone: 'n/a', llm_reviewed: true },
                NVDA: { finbert_sentiment: 0.7, headline_count: 6, top_headline: 'NVIDIA beats', one_line_summary: 'NVIDIA beat estimates and raised guidance.', sentiment_score: 0.8, catalyst_type: 'earnings', earnings_call_tone: 'bullish', llm_reviewed: true },
                AMD: { finbert_sentiment: -0.35, headline_count: 2, top_headline: 'AMD slips on downgrade' },
            },
        },
    },
    '/api/colab/artifacts/quant_scout': {
        artifact_type: 'quant_scout',
        loaded: true,
        freshness: { fresh: true, stale: false, age_hours: 1.0, ttl_hours: 48.0 },
        data: {
            schema_version: '2.0',
            universe_size: 520,
            notes: 'Screened 520 universe ticker(s); ADV >= $20M.',
            candidates: [
                {
                    ticker: 'SMCI',
                    sector: 'AI & Data',
                    composite_score: 77.5,
                    rs_1m_pct: 12.1,
                    rs_3m_pct: 29.4,
                    rs_6m_pct: 48.0,
                    rsi_14: 61.5,
                    corr_to_portfolio: 0.18,
                    pead_score: 14.2,
                    adv_usd_m: 920.0,
                    vol_regime: 'NORMAL',
                    cluster_label: 'LOW_CORR<img src=x onerror=alert(1)>',
                    rationale: 'Orthogonal alpha <script>evil()</script>',
                },
                {
                    ticker: 'REGN',
                    sector: 'Biotech',
                    composite_score: 64.0,
                    rs_1m_pct: 8.2,
                    rs_3m_pct: 19.5,
                    rs_6m_pct: 22.0,
                    rsi_14: 58.0,
                    corr_to_portfolio: 0.05,
                    pead_score: 0.0,
                    adv_usd_m: 410.0,
                    vol_regime: 'NORMAL',
                    cluster_label: 'LOW_CORR_ALPHA',
                    rationale: '[Biotech] 3m RS +19.5%, RSI 58, corr +0.05',
                },
            ],
        },
    },
    '/api/analytics/sec/NVDA': {
        status: 'ok',
        ticker: 'NVDA',
        dilution_warning_72h: true,
        latest_dilution_form: '424B3',
        latest_dilution_date: '2026-11-23',
        filings: [
            {
                form: '424B3',
                filing_date: '2026-11-23',
                is_dilution_form: true,
                url: 'https://www.sec.gov/Archives/edgar/data/1045810/test_424b3.htm',
            },
        ],
    },
    '/api/analytics/peak/NVDA': {
        status: 'ok',
        ticker: 'NVDA',
        p50_peak_usd: 123.50,
        p75_peak_usd: 126.00,
        predicted_peak_low_usd: 123.50,
        predicted_peak_high_usd: 125.50,
        front_run_sell_limit_usd: 123.19,
        exhaustion_score: 76,
        exhaustion_state: 'SELL_ZONE',
        signals: ['TIME_WINDOW (10:05 ET inside peak corridor)', 'VWAP_EXTENDED (+3.20%)'],
        profile: {
            status: 'ok',
            sessions_analyzed: 60,
            median_peak_time_et: '10:05',
            peak_window_start_et: '09:45',
            peak_window_end_et: '10:45',
            pct_peaking_before_1030: 68.3,
            avg_fade_from_peak_pct: -2.4,
        },
    },
    '/api/analytics/buyback/NVDA': { ticker: 'NVDA', as_of_et: '12:55', borrow: { warn: true, text: '25.0% a year (2026-12-03). Very high.' }, checks: [{ label: 'VIX falling', ok: true, detail: '18.75, below its 20 EMA of 18.90' }] },
    '/api/analytics/buyback/SOLD': { ticker: 'SOLD', as_of_et: null, checks: [{ label: 'SPY rising', ok: null, detail: 'No prices for today yet' }] },
    '/api/list_models': { status: 'success', models: [], current_model: 'test-model' },
    '/api/chat': { status: 'success', response: 'Boot complete.', proposals: [], turn_id: 't1' },
    '/api/review': { status: 'success', response: '### 🎯 Actionable Recommendations\n- [LESSON] PORTFOLIO — Log per-ticker decisions.', turn_id: 't-review', improvement_proposals: [{ id: 'imp-1', kind: 'rule', rule_id: 'ENH_1', action: 'ADD', text: 'Halve size before PCE.', justification: 'row 3', source: 'Review Engine', status: 'pending' }] },
    '/api/review/daily': { status: 'ready', banner_visible: true, last_review_ny_date: '2026-12-22', digest: '### Post-Close Daily Review\n- Tighten UMAC trailing stop.', evidence: { scored_against_price_history: 3 }, pending_proposal_count: 1, pending_proposals: [{ id: 'imp-daily-9', kind: 'lesson', text: 'Avoid chasing extended RSI > 75.', source: 'Review Engine', status: 'pending' }] },
    '/api/review/daily/dismiss': { status: 'success', dismissed_ny_date: '2026-12-22' },
    '/api/improvements/imp-1/apply': { status: 'success', proposal: { id: 'imp-1', kind: 'rule', status: 'applied', amendment_id: 'A-1' } },
};

async function main() {
    const errors = [];
    const virtualConsole = new VirtualConsole();
    virtualConsole.on('jsdomError', (e) => errors.push(`jsdomError: ${e.message}`));
    virtualConsole.on('error', (...args) => errors.push(`console.error: ${args.map(String).join(' ')}`));

    // Page markup without its <script> tags; scripts are re-added below in the same order.
    const html = read(path.join(staticDir, 'index.html')).replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
    const dom = new JSDOM(html, { runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole, url: 'http://127.0.0.1:8000/' });
    const { window } = dom;
    window.addEventListener('error', (e) => errors.push(`uncaught: ${e.message}`));
    window.addEventListener('unhandledrejection', (e) => errors.push(`unhandled rejection: ${e.reason}`));

    const calls = [];
    const watchlistPosts = [];
    const colabJobPosts = [];
    let mockColabPipeline = null;
    let scoutCategories = [];
    window.fetch = async (url, opts = {}) => {
        const pathOnly = String(url).split('?')[0];
        const method = (opts.method || 'GET').toUpperCase();
        calls.push(`${method} ${pathOnly}`);
        if (pathOnly === '/api/colab/jobs/run_all' && method === 'POST') {
            const body = JSON.parse(opts.body || '{}');
            colabJobPosts.push({ path: pathOnly, body });
            mockColabPipeline = {
                state: 'running',
                trigger: 'manual',
                percent: 50,
                step_label: 'Step 2/3: Running SEC Filing Risk Scan...',
                jobs: {
                    vol_surface: { status: 'succeeded', label: 'Options Flow & Vol Surface', progress_pct: 100 },
                    sec_nlp: { status: 'running', label: 'SEC Filing Risk Scan', progress_pct: 55 },
                    quant_scout: { status: 'pending', label: 'Stock Finder (500+)', progress_pct: 0 },
                },
            };
            return {
                ok: true,
                status: 202,
                json: async () => mockColabPipeline,
            };
        }
        if (pathOnly === '/api/colab/status' && mockColabPipeline) {
            const base = JSON.parse(JSON.stringify(API['/api/colab/status']));
            base.pipeline = mockColabPipeline;
            return { ok: true, status: 200, json: async () => base };
        }
        if (pathOnly === '/api/colab/schedule' && method === 'POST') {
            const body = JSON.parse(opts.body || '{}');
            colabJobPosts.push({ path: pathOnly, body });
            // Saved like the real server, so a later status poll returns the same schedule.
            const schedule = {
                enabled: Boolean(body.enabled),
                jobs: Array.isArray(body.jobs) ? body.jobs : ['vol_surface'],
                slots_et: ['09:45', '12:30', '15:15'],
                next_slot_et: 'Tomorrow 09:45 ET',
                last_slot_key: null,
            };
            API['/api/colab/status'].schedule = schedule;
            return { ok: true, status: 200, json: async () => ({ status: 'success', schedule }) };
        }
        if (pathOnly.startsWith('/api/colab/jobs/') && method === 'POST') {
            colabJobPosts.push({ path: pathOnly, body: JSON.parse(opts.body || '{}') });
            return { ok: true, status: 202, json: async () => ({ job_id: 'colab-sec_nlp-test1', status: 'queued' }) };
        }
        if (pathOnly === '/api/watchlist' && method === 'POST') {
            watchlistPosts.push(JSON.parse(opts.body || '[]'));
            return { ok: true, status: 200, json: async () => ({ status: 'success' }) };
        }
        if (pathOnly === '/api/analytics/sector_rotation/refresh' && method === 'POST') {
            return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify({ ...API['/api/analytics/sector_rotation'], alerts: {} })) };
        }
        if (pathOnly === '/api/analytics/sector_rotation/thresholds/reset' && method === 'POST') {
            const resetData = JSON.parse(JSON.stringify(API['/api/analytics/sector_rotation']));
            resetData.thresholds.custom_keys = [];
            resetData.thresholds.custom_count = 0;
            resetData.thresholds.active.held_outflow_min_strength = 45;
            return { ok: true, status: 200, json: async () => ({ status: 'success', ...resetData }) };
        }
        if (pathOnly === '/api/improvements/imp-rot-1/apply' && method === 'POST') {
            return { ok: true, status: 200, json: async () => ({ status: 'success', proposal: { id: 'imp-rot-1', kind: 'rotation_tuning', status: 'applied' } }) };
        }
        if (pathOnly === '/api/scout_categories') {
            if (method === 'POST') {
                scoutCategories = JSON.parse(opts.body || '[]');
                return { ok: true, status: 200, json: async () => ({ status: 'success', categories: [...scoutCategories] }) };
            }
            return { ok: true, status: 200, json: async () => [...scoutCategories] };
        }
        const prompt = pathOnly.startsWith('/api/prompts/') ? { prompt: '' } : undefined;
        const body = API[pathOnly] ?? prompt ?? {};
        return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)) };
    };
    window.HTMLCanvasElement.prototype.getContext = () => null;
    window.EventSource = class { constructor() { this.onmessage = null; } close() {} };  // jsdom has no SSE

    const addScript = (code) => {
        const s = window.document.createElement('script');
        s.textContent = code;
        window.document.body.appendChild(s);
    };
    addScript(read(path.join(nodeModules, 'marked', 'marked.min.js')));
    addScript(read(path.join(nodeModules, 'dompurify', 'dist', 'purify.min.js')));
    const dashboardScripts = [
        'portfolio.js',
        'alerts_monitor.js',
        'positions_analytics.js',
        'execution_ticket.js',
        'stock_inspector.js',
        'watchlist_scout.js',
        'macro_analytics.js',
        'action_brief.js',
        'research_digest.js',
        'market_table.js',
        'app.js',
        'sector_rotation.js',
        'modern_ui.js',
    ];
    for (const file of dashboardScripts) addScript(read(path.join(staticDir, file)));
    window.dispatchEvent(new window.Event('load'));
    await new Promise((r) => setTimeout(r, 500));

    const results = [];
    const check = (name, fn) => {
        try { fn(); results.push(`PASS ${name}`); } catch (e) { results.push(`FAIL ${name} - ${e.message}`); }
    };

    check('all thirteen scripts load without errors', () => assert.deepStrictEqual(errors, []));
    check('modular ownership: extracted modules expose frozen APIs without app.js duplication', () => {
        const appSrc = read(path.join(staticDir, 'app.js'));
        const specs = [
            [
                'AlertsMonitor',
                ['getAlertRules', 'getSentinelState', 'getNewsMonitorState', 'renderNewsMonitorStatus', 'saveNewsMonitorConfig', 'runNewsMonitorNow', 'renderAlertRules', 'renderSentinelStatus', 'fetchAlertsAndSentinel', 'addManualAlertRule', 'deleteAlertRule', 'toggleAlertRule', 'ackAlertEvent', 'renderAlertTicker', 'saveSentinelConfig', 'toggleSentinelEnabled', 'runSentinelNow'],
                ['renderAlertRules', 'renderSentinelStatus', 'renderNewsMonitorStatus', 'renderAlertTicker', 'fetchAlertsAndSentinel', 'ackAlertEvent'],
                ['function renderAlertRules(', 'function renderSentinelStatus(', 'function renderNewsMonitorStatus(', 'function renderAlertTicker(', 'function fetchAlertsAndSentinel(', 'function ackAlertEvent('],
            ],
            [
                'PositionsAnalytics',
                ['getPositionsInput', 'getLastPositions', 'getSortState', 'refreshCommandStripTotals', 'renderPortfolioCommandStrip', 'renderPositionsTable', 'renderQuantAnalyticsPanel', 'cyclePositionsSort'],
                ['refreshCommandStripTotals', 'renderPortfolioCommandStrip', 'renderPositionsTable', 'renderQuantAnalyticsPanel', 'cyclePositionsSort'],
                ['function refreshCommandStripTotals(', 'function renderPortfolioCommandStrip(', 'function renderPositionsTable(', 'function renderQuantAnalyticsPanel(', 'function cyclePositionsSort('],
            ],
            [
                'ExecutionTicket',
                ['getActiveSymbol', 'openExecutionPlanModal', 'closeExecutionPlanModal', 'armQuickTriggerFromPlan', 'copyExecutionOrderText'],
                ['openExecutionPlanModal', 'closeExecutionPlanModal', 'armQuickTriggerFromPlan', 'copyExecutionOrderText'],
                ['function openExecutionPlanModal(', 'function closeExecutionPlanModal(', 'function armQuickTriggerFromPlan(', 'function copyExecutionOrderText('],
            ],
            [
                'StockInspector',
                ['getActiveSymbol', 'renderInspector', 'openStockDetails', 'closeStockDetails'],
                ['openStockDetails', 'closeStockDetails'],
                ['function _renderChartInspector(', 'function _filingRiskDismissAction(', 'function openStockDetails(', 'function closeStockDetails('],
            ],
            [
                'WatchlistScout',
                ['getWatchlistSet', 'getLastWatchlistItems', 'getActiveScoutCategories', 'fetchWatchlist', 'renderWatchlist', 'addToWatchlist', 'deleteFromWatchlist', 'saveWatchlist', 'fetchScoutCategories', 'renderScoutCategories', 'toggleScoutCategory', 'saveScoutCategories', 'fetchScoutConfig', 'saveScoutConfig', 'runScout'],
                ['fetchWatchlist', 'renderWatchlist', 'saveWatchlist', 'deleteFromWatchlist', 'toggleScoutCategory', 'runScout'],
                ['function fetchWatchlist(', 'function renderWatchlist(', 'function saveWatchlist(', 'function fetchScoutCategories(', 'function toggleScoutCategory(', 'function runScout('],
            ],
            [
                'MacroAnalytics',
                ['getLastAnalytics', 'getLastBacktest', 'getLastError', 'updateVolatilityRegimePill', 'updateMacroCalendarPill', 'updateBondStressPill', 'refreshBondStressPill', 'prefetchSecDilutionBadges', 'refreshQuantAnalyticsLive', 'fetchAnalyticsAndBacktest', 'renderAnalyticsErrorState'],
                ['updateVolatilityRegimePill', 'updateMacroCalendarPill', 'updateBondStressPill', 'refreshBondStressPill', 'prefetchSecDilutionBadges', 'refreshQuantAnalyticsLive', 'fetchAnalyticsAndBacktest'],
                ['function updateVolatilityRegimePill(', 'function updateMacroCalendarPill(', 'function updateBondStressPill(', 'function refreshQuantAnalyticsLive(', 'function fetchAnalyticsAndBacktest('],
            ],
            [
                'ActionBrief',
                ['isExpanded', 'renderActionBrief', 'briefActionClick', 'showStockIdeas'],
                ['renderActionBrief', 'showStockIdeas'],
                ['function _briefActionClick(', 'function renderActionBrief(', 'function showStockIdeas('],
            ],
            [
                'MarketTable',
                ['getLastTickers', 'getLastState', 'getTickerOrder', 'getFilterState', 'getSortState', 'renderTable', 'rerenderCurrentTable', 'applyTableView', 'applyTableDensity', 'initTableToolbarAndShortcuts', 'initRowDragging', 'inTickerOrder', 'formatVol', 'displayGexFor', 'plainSignalFor', 'renderSnapshotTimestamp', 'priceFreshnessMeta'],
                ['renderTable', 'formatVol'],
                ['function renderTable(', 'function _writeTableBody(', 'function _initRowDragging(', 'function _initTableToolbarAndShortcuts(', 'function _displayGexFor(', 'function _renderSnapshotTimestamp('],
            ],
        ];
        for (const [ns, methods, aliases, forbiddenInApp] of specs) {
            assert(window[ns] && Object.isFrozen(window[ns]), `frozen window.${ns} missing`);
            for (const m of methods) assert.strictEqual(typeof window[ns][m], 'function', `${ns}.${m} missing`);
            for (const a of aliases) assert.strictEqual(window[a], window[ns][a], `window.${a} must alias ${ns}.${a}`);
            for (const sig of forbiddenInApp) assert(!appSrc.includes(sig), `app.js must not duplicate ${sig}`);
        }
        assert.strictEqual(window._renderChartInspector, window.StockInspector.renderInspector);
        assert.strictEqual(window._renderAnalyticsErrorState, window.MacroAnalytics.renderAnalyticsErrorState);
        assert.strictEqual(window._briefActionClick, window.ActionBrief.briefActionClick);
        assert.strictEqual(window._displayGexFor, window.MarketTable.displayGexFor);
        assert.strictEqual(window._renderSnapshotTimestamp, window.MarketTable.renderSnapshotTimestamp);
        assert(Array.isArray(window.AlertsMonitor.getAlertRules()) && window.AlertsMonitor.getAlertRules().length >= 1,
            'AlertsMonitor.getAlertRules() should reflect fetched alert rules');
        assert(Array.isArray(window.PositionsAnalytics.getPositionsInput()) && window.PositionsAnalytics.getPositionsInput().length >= 1,
            'PositionsAnalytics.getPositionsInput() should reflect rendered positions');
        assert(window.WatchlistScout.getWatchlistSet() instanceof window.Set,
            'WatchlistScout.getWatchlistSet() should return a Set');
        assert(window.MacroAnalytics.getLastAnalytics() && typeof window.MacroAnalytics.getLastAnalytics() === 'object',
            'MacroAnalytics.getLastAnalytics() should reflect fetched analytics');
        assert(Array.isArray(window.MarketTable.getLastTickers()) && window.MarketTable.getLastTickers().length >= 1,
            'MarketTable.getLastTickers() should reflect rendered market table tickers');
    });
    check('one research digest module: window.ResearchDigest comes from research_digest.js, preserves aliases, and app.js holds no duplicate', () => {
        assert(window.ResearchDigest && Object.isFrozen(window.ResearchDigest), 'frozen window.ResearchDigest missing');
        for (const fn of [
            'getNewsDigest',
            'getQuantScoutCandidates',
            'getQuantScoutMeta',
            'getColabStatus',
            'getWalkForwardPayload',
            'fetchNewsDigest',
            'renderNewsDigestMeta',
            'renderUniverseCatalysts',
            'fetchQuantScoutCandidates',
            'renderScoutRankingsModal',
            'openScoutRankingsModal',
            'promoteQuantScoutTicker',
            'renderColabProgressAndSetup',
            'fetchColabMcpStatus',
            'renderColabCardBadges',
            'renderColabScheduleControls',
            'saveColabScheduleFromUI',
            'renderWalkForwardCard',
            'fetchWalkForwardArtifactAndShow',
            'renderWalkForwardMeta',
            'fetchRegimeHmmArtifact',
            'renderRegimeHmmCard',
            'fetchTailRiskArtifact',
            'renderTailRiskCard',
            'launchColabJob',
            'launchAllColabJobs',
        ]) {
            assert.strictEqual(typeof window.ResearchDigest[fn], 'function', `ResearchDigest.${fn} missing`);
        }
        for (const alias of [
            'renderUniverseCatalysts',
            'fetchColabMcpStatus',
            'fetchTailRiskArtifact',
            'fetchRegimeHmmArtifact',
            'fetchWalkForwardArtifactAndShow',
            'renderTailRiskCard',
            'renderRegimeHmmCard',
            'renderWalkForwardCard',
            'renderWalkForwardMeta',
            'renderColabScheduleControls',
            'fetchQuantScoutCandidates',
            'openScoutRankingsModal',
            'renderScoutRankingsModal',
            'renderColabProgressAndSetup',
            'launchColabJob',
            'launchAllColabJobs',
            'promoteQuantScoutTicker',
        ]) {
            assert.strictEqual(window[alias], window.ResearchDigest[alias], `window.${alias} must alias ResearchDigest.${alias}`);
        }
        const appSrc = read(path.join(staticDir, 'app.js'));
        for (const sig of [
            'function fetchNewsDigest(',
            'function renderNewsDigestMeta(',
            'function renderUniverseCatalysts(',
            'function fetchQuantScoutCandidates(',
            'function renderScoutRankingsModal(',
            'function openScoutRankingsModal(',
            'function promoteQuantScoutTicker(',
            'function renderColabProgressAndSetup(',
            'function fetchColabMcpStatus(',
            'function renderWalkForwardCard(',
            'function renderWalkForwardMeta(',
            'function renderRegimeHmmCard(',
            'function renderTailRiskCard(',
            'function launchColabJob(',
            'function launchAllColabJobs(',
        ]) {
            assert(!appSrc.includes(sig), `app.js must not duplicate ${sig}`);
        }
        assert(window.ResearchDigest.getNewsDigest() && window.ResearchDigest.getNewsDigest().tickers,
            'ResearchDigest.getNewsDigest() should reflect fetched news digest');
        assert(Array.isArray(window.ResearchDigest.getQuantScoutCandidates()) && window.ResearchDigest.getQuantScoutCandidates().length > 0,
            'ResearchDigest.getQuantScoutCandidates() should reflect fetched candidates');
        assert(window.ResearchDigest.getColabStatus() && window.ResearchDigest.getColabStatus().transport,
            'ResearchDigest.getColabStatus() should reflect fetched Colab status');
    });
    check('one sector rotation module: window.SectorRotation comes from sector_rotation.js and app.js holds no rotation implementation', () => {
        assert(window.SectorRotation && Object.isFrozen(window.SectorRotation), 'frozen window.SectorRotation missing');
        for (const fn of [
            'getLastStatus',
            'fetchSectorRotation',
            'refreshSectorRotationNow',
            'resetSectorRotationThresholds',
            'renderSectorRotationPanel',
            'renderSectorRotationMap',
            'renderSectorRotationTuningDrawer',
            'updateSectorRotationPill',
            'openSectorRotationView',
            'sortSectorRotationTable',
            'filterFinderFromRotation',
        ]) {
            assert.strictEqual(typeof window.SectorRotation[fn], 'function', `SectorRotation.${fn} missing`);
        }
        assert.strictEqual(window.fetchSectorRotation, window.SectorRotation.fetchSectorRotation);
        assert.strictEqual(window.renderSectorRotationPanel, window.SectorRotation.renderSectorRotationPanel);
        assert.strictEqual(window.openSectorRotationView, window.SectorRotation.openSectorRotationView);
        const appSrc = read(path.join(staticDir, 'app.js'));
        for (const sig of [
            'function renderSectorRotationPanel(',
            'function renderSectorRotationMap(',
            'function renderSectorRotationTuningDrawer(',
            'function updateSectorRotationPill(',
            'function fetchSectorRotation(',
            'function refreshSectorRotationNow(',
            'function openSectorRotationView(',
        ]) {
            assert(!appSrc.includes(sig), `app.js must not duplicate ${sig}`);
        }
        assert(window.SectorRotation.getLastStatus() && window.SectorRotation.getLastStatus().available === true,
            'SectorRotation.getLastStatus() should reflect fetched status');
    });
    check('one portfolio implementation: window.fetchPortfolio comes from portfolio.js', () => {
        assert(window.PortfolioPanel, 'PortfolioPanel missing');
        assert(String(window.fetchPortfolio).includes('PortfolioPanel.fetchPortfolio'));
        assert(String(window.renderPortfolio).includes('PortfolioPanel.renderPortfolio'));
    });
    check('chat controller holds no portfolio code', () => {
        const chat = window.chatUI;
        assert(chat, 'chatUI missing');
        for (const key of ['fetchPortfolio', 'renderPortfolio', 'markPortfolioDegraded', 'clearPortfolioDegraded', 'lastValidPortfolioBasket']) {
            assert(!(key in chat), `chatUI still has ${key}`);
        }
    });
    check('portfolio panel renders the basket with live-FX cash', () => {
        const body = window.document.getElementById('portfolio-manager-body');
        assert(body && body.innerHTML.includes('NVDA'), 'NVDA row missing');
        assert.strictEqual(window.document.getElementById('cash-val-usd').textContent.trim(), '$1097.70');
        assert.strictEqual(window.PortfolioPanel.portfolioDegraded, false);
    });
    // app.js's polling must reach the single portfolio.js implementation (no shadow copy)
    let panelFetches = 0;
    let pollError = null;
    const basketBefore = calls.filter((c) => c === 'GET /api/basket').length;
    try {
        const realFetch = window.PortfolioPanel.fetchPortfolio;
        window.PortfolioPanel.fetchPortfolio = function (...args) { panelFetches += 1; return realFetch.apply(this, args); };
        await window.eval('pollData()');
        await new Promise((r) => setTimeout(r, 100));
    } catch (e) {
        pollError = e;
    }
    const basketAfter = calls.filter((c) => c === 'GET /api/basket').length;
    check('app.js polling goes through PortfolioPanel', () => {
        assert.strictEqual(pollError, null, `polling failed: ${pollError}`);
        assert.strictEqual(panelFetches, 1, `PortfolioPanel.fetchPortfolio called ${panelFetches}x`);
        assert.strictEqual(basketAfter - basketBefore, 1, 'expected exactly one basket request per poll');
    });
    check('market table shows portfolio and watchlist sections, tolerating missing numbers', () => {
        const rows = [...window.document.querySelectorAll('#data-table tbody tr')];
        const sections = rows.filter((r) => r.matches('tr[data-section-row]')).map((r) => r.textContent.trim());
        assert.deepStrictEqual(sections, ['Your Portfolio', 'Strategic Watchlist']);
        const symOf = (r) => (r.querySelector('.ticker-symbol') || r.cells[0]).textContent.trim();
        const symbols = rows.filter((r) => !r.matches('tr[data-section-row]')).map(symOf);
        assert.deepStrictEqual(symbols, ['NVDA', 'AMD', 'PLTR', 'TSLA']);
        const amd = rows.find((r) => symOf(r) === 'AMD');
        assert.strictEqual(amd.cells[1].textContent.trim(), '—', 'null price should render as —');
        assert(rows.find((r) => symOf(r) === 'TSLA').textContent.includes('Pending scan'));
    });
    check('Fib Target UI separates Extension vs Retracement without dual Peak ambiguity', () => {
        const rows = [...window.document.querySelectorAll('#data-table tbody tr')];
        const symOf = (r) => (r.querySelector('.ticker-symbol') || r.cells[0]).textContent.trim();
        const nvda = rows.find((r) => symOf(r) === 'NVDA');
        const pltr = rows.find((r) => symOf(r) === 'PLTR');
        assert(nvda && pltr, 'NVDA and PLTR rows missing');
        const nvdaFib = nvda.cells[11];
        assert(nvdaFib.textContent.includes('HOD $122.00'), `expected HOD tag, got: ${nvdaFib.textContent}`);
        assert(nvdaFib.textContent.includes('Target Cap: $122.00'), `expected Target Cap subtitle, got: ${nvdaFib.textContent}`);
        assert(!nvdaFib.textContent.includes('Daily Peak:'), 'should not render contradictory Daily Peak label');
        const pltrFib = pltr.cells[11];
        assert(pltrFib.querySelector('.fib-target-tag.retracement'), 'expected retracement tag class');
        assert(pltrFib.textContent.includes('0.50 $141.00'), `expected retracement prefix, got: ${pltrFib.textContent}`);
        assert(pltrFib.textContent.includes('HOD Cap: $144.00'), `expected HOD Cap subtitle, got: ${pltrFib.textContent}`);
        assert(pltrFib.textContent.includes('Pullback'), 'expected Pullback status pill');
    });
    check('chat skips auto-boot on load and market table polls', () => {
        assert(!calls.includes('POST /api/chat'), 'chat should not auto-boot on page load');
        assert(calls.includes('GET /api/data'), 'market data not polled');
    });
    const updateAnalysisBtn = window.document.getElementById('update-analysis-btn');
    if (updateAnalysisBtn) updateAnalysisBtn.click();
    await new Promise((r) => setTimeout(r, 80));
    check('Update Analysis button runs Council briefing on demand', () => {
        assert(updateAnalysisBtn, 'update-analysis-btn missing');
        assert(calls.includes('POST /api/chat'), 'Update Analysis click did not trigger POST /api/chat');
    });
    check('Rates + credit stress pill renders WARNING from /api/analytics/bond_stress and fails closed', () => {
        assert(calls.includes('GET /api/analytics/bond_stress'), 'bond_stress endpoint was not polled');
        const pill = window.document.getElementById('bond-stress-pill');
        assert(pill, 'bond-stress-pill missing');
        assert.strictEqual(pill.getAttribute('data-state'), 'WARNING');
        assert(pill.classList.contains('bond-stress-warning'), 'expected bond-stress-warning class');
        assert(pill.textContent.includes('+30bp / +60bp'), `unexpected pill text: ${pill.textContent}`);
        assert(pill.title.includes('4.00% → 4.30%'), 'tooltip should show the yield move');
        window.updateBondStressPill({ state: 'BOGUS' });
        assert.strictEqual(pill.getAttribute('data-state'), 'UNAVAILABLE', 'unknown states must fail closed');
        window.updateBondStressPill(API['/api/analytics/bond_stress']);
    });
    check('Council replies: parenthetical rule-ID groups are hidden on display, code and prose kept', () => {
        const strip = window.stripRuleReferences;
        assert.strictEqual(typeof strip, 'function', 'stripRuleReferences missing');
        assert.strictEqual(strip('[WARNING] Pre-Event Macro Shield (ENH_47 / ENH_259): NFP in 41h'), '[WARNING] Pre-Event Macro Shield: NFP in 41h');
        assert.strictEqual(strip('Baseline Sync & Math/FX Proofs (MANDATE_06 / ENH_31):'), 'Baseline Sync & Math/FX Proofs:');
        assert.strictEqual(strip('[INFO] Rates & Credit Gate (A-3): CALM'), '[INFO] Rates & Credit Gate: CALM');
        assert.strictEqual(strip('Reject (`MANDATE_20` / `ENH_57`) now'), 'Reject now');
        assert.strictEqual(strip('trim (per L-244) staggered'), 'trim staggered');
        assert.strictEqual(strip('score (0 to 5, clearing gate)'), 'score (0 to 5, clearing gate)', 'ordinary parentheses kept');
        assert.strictEqual(strip('UMAC (+16.26%, HV breakout)'), 'UMAC (+16.26%, HV breakout)');
        const fenced = '```json\n{"rule_id": "x (ENH_47)"}\n```';
        assert.strictEqual(strip(fenced), fenced, 'fenced code untouched');
    });
    check('Arm buttons read the trigger price, with thousands separators', () => {
        const px = (s) => { const m = window.extractTriggerPrice(s); return m ? Number(m[1].replace(/,/g, '')) : null; };
        assert.strictEqual(px('HOLD AVEX — Hold 110 shares ($1,741.54 / €1,606.29); AVOID adding at $15.83. If price breaches $15.69 VWAP, sell 27 shares'), 15.69);
        assert.strictEqual(px('[STOP] DFTX — If price breaks below $33.83 VWAP, sell 59 shares (25%) limit $33.75'), 33.83);
        assert.strictEqual(px('WATCH REGN — Avoid entry at $998.86 (-0.53% below $1,004.20 VWAP)'), 998.86);
        assert.strictEqual(px('Re-evaluate on a VWAP reclaim above $1,004.27 with rVol'), 1004.27);
        assert.strictEqual(px('TRIM AVEX — Limit sell 16 shares (15%) at $15.89 (staggered $15.89–$16.01)'), 15.89);
        assert.strictEqual(px('Stop at $12.43, then trail'), 12.43, 'a comma after the price must not truncate it');
        assert.strictEqual(
            px('WATCH / REJECT IMMEDIATE BUY GOOG — Hold EUR 1,766.41 ($1,887.23) cash; only reconsider 6 sh (~$1,669) on a pullback to VWAP ($275.42) or a confirmed >= 1.50x volume breakout above $278.68'),
            275.42,
            'pullback to VWAP should win over cash balance',
        );
        assert.strictEqual(
            px('Hold EUR 1,766.41 ($1,887.23) cash; breakout above $278.68'),
            278.68,
            'breakout above should win over cash balance',
        );
        assert.strictEqual(px('Hold ($1,887.23) cash'), null, 'cash-only amount must not be armed');
        assert.strictEqual(px('no price here'), null);
    });
    check('Council report: Stage 0 audit collapsed, compute-tier line dropped, brief and telemetry kept', () => {
        const chat = window.chatUI;
        const md = [
            '### 🚨 Alerts & Risk Warnings', '- [WARNING] Pre-Payrolls Macro Shield Active', '',
            '### 🎯 Actionable Recommendations', '- **HOLD UMAC** — If price breaches $12.43 VWAP, sell 357 sh', '',
            '🖥️ **Active Compute Tier:** Gemini 4 Hydrogen (High)', '',
            '### 🏁 Final Council Decision', 'HOLD', '',
            '### 🔍 Stage 0 Boot Sequence Audit', '**Baseline Sync:** UMAC $12.72 (Proof: (12.72 - 10.98) / 10.98 = +15.80%)', '',
            '### 📊 Active Telemetry & Suggested Sell Quantities', 'UMAC (Holding: 1431 shares): T1 $13.56',
        ].join('\n');
        chat.appendMessage('ai', md, false);
        const msg = chat.messages.lastElementChild;
        const audit = msg.querySelector('details.chat-audit-details');
        assert(audit && !audit.open, 'audit should be a closed details block');
        assert(audit.textContent.includes('Proof: (12.72 - 10.98)'), 'audit content kept inside the panel');
        assert(!Array.from(msg.querySelectorAll('h1,h2,h3,h4')).some((h) => /stage\s*0/i.test(h.textContent)), 'no open Stage 0 heading');
        assert(!msg.textContent.includes('Active Compute Tier'), 'compute tier line removed');
        assert(msg.textContent.includes('Active Telemetry & Suggested Sell Quantities'), 'telemetry kept');
        assert(msg.textContent.includes('Pre-Payrolls Macro Shield'), 'alerts kept');
        msg.remove();
    });
    check('Boot prompt keeps all five checks but does not ask for a printed audit', () => {
        const p = window.chatUI.BOOT_PROMPT;
        for (const step of ['Baseline sync', 'Cash reconciliation', 'Regime classification', 'Portfolio health audit', 'Market posture assessment']) {
            assert(p.includes(step), `boot check missing: ${step}`);
        }
        assert(p.includes('internal reasoning') && p.includes('do NOT print a Stage 0'));
    });
    check('Council chat: no live draft stream is opened (removed)', () => {
        const chat = window.chatUI;
        assert(chat && typeof chat._openTurnStream === 'undefined', 'draft stream code should be gone');
        assert(!calls.some((c) => c.includes('/api/chat/stream/')), 'no stream endpoint requests expected');
    });
    check('A-3 new-buy cap: plain-English line in the analytics panel, empty when unrestricted', () => {
        const line = window.document.getElementById('quant-new-buy-limit');
        assert(line, 'quant-new-buy-limit line missing');
        assert(line.textContent.includes('New buys capped at 50% of normal size (bonds and credit are selling off together)'), line.textContent);
        assert(line.textContent.includes('No new breakout or episodic-pivot buys'), line.textContent);
        assert.strictEqual(window._newBuyLimitText({ size_cap: '1.00', blocked_setups: [] }), '');
        assert.strictEqual(window._newBuyLimitText(null), '');
        assert(window._newBuyLimitText({ size_cap: '0.75', binding_rule: 'ENH_47', blocked_setups: [] }).includes('75% of normal size (a major macro release is close)'));
    });
    check('Package A: regime pill, ticker-first macro HUD, and collapsible tools sidebar', () => {
        const pill = window.document.getElementById('volatility-regime-pill');
        assert(pill, 'volatility-regime-pill missing');
        assert.strictEqual(pill.textContent.trim(), 'Elevated volatility');
        assert.strictEqual(pill.getAttribute('data-regime'), 'ELEVATED_VOLATILITY');
        assert(pill.classList.contains('regime-elevated'), 'expected regime-elevated class');

        const macroTicker = window.document.querySelector('#macro-card-SPY .macro-ticker');
        const macroSubtitle = window.document.querySelector('#macro-card-SPY .macro-subtitle');
        assert(macroTicker && macroTicker.textContent.trim() === 'SPY', 'macro card ticker header missing');
        assert(macroSubtitle && macroSubtitle.textContent.trim() === 'S&P 500', 'macro card subtitle missing');

        // UX Stage 3: top-level workspace views replace the hidden TOOLS drawer.
        const doc = window.document;
        assert(!doc.getElementById('dashboard-sidebar') && !doc.getElementById('toggle-sidebar-btn'), 'TOOLS drawer should be gone');
        assert(!doc.getElementById('view-today').hidden, 'Today should be the default view');
        ['portfolio', 'opportunities', 'alerts', 'research'].forEach((v) => {
            assert(doc.getElementById(`view-${v}`).hidden, `${v} view should start hidden`);
        });
        assert.strictEqual(doc.getElementById('nav-today').getAttribute('aria-selected'), 'true');
        doc.getElementById('nav-portfolio').click();
        assert(!doc.getElementById('view-portfolio').hidden && doc.getElementById('view-today').hidden, 'Portfolio tab should switch views');
        assert.strictEqual(doc.getElementById('nav-portfolio').getAttribute('aria-selected'), 'true');
        assert.strictEqual(window.location.hash, '#portfolio', 'view should be deep-linkable');
        doc.getElementById('nav-today').click();
        assert(!doc.getElementById('view-today').hidden, 'Today tab should switch back');
        assert.strictEqual(doc.querySelectorAll('.desktop-only').length, 0, 'no panels may be hidden on mobile');
    });
    check('Chat Structure: hoists verdict, Alerts & Recommendations above prose and collapses Source Index', () => {
        const sampleReply = [
            '### 🏁 Final Council Decision',
            'HOLD',
            '',
            '### 💡 AI Overview',
            'Broad indices remain choppy under negative dealer gamma.',
            '',
            '### 🚨 Alerts & Risk Warnings',
            '- [CRITICAL] VIX elevated above 25; tighten trailing VWAP stops.',
            '',
            '### 🎯 Actionable Recommendations',
            '- **[TRIM] NVDA** — Trim 25% into resistance near $125.00.',
            '- **[HOLD] AMD** — Wait for rVol > 1.5x confirmation.',
            '',
            '### 📚 Source Index',
            '- [SEC EDGAR](https://www.sec.gov/)',
        ].join('\n');
        window.chatUI.appendMessage('ai', sampleReply, false, 0, null, 'gemini-4-hydrogen');
        const aiMsgs = [...window.document.querySelectorAll('.modern-message.ai')];
        const msg = aiMsgs[aiMsgs.length - 1];
        assert(msg.firstElementChild && msg.firstElementChild.classList.contains('chat-top-brief'), '.chat-top-brief should be prepended first');
        assert.strictEqual(msg.querySelector('.verdict-pill').textContent.trim(), 'AI Advisory: Hold');
        assert.strictEqual(msg.querySelector('.verdict-pill').getAttribute('data-verdict'), 'HOLD');
        assert(msg.querySelector('.verdict-advisory-note'), 'verdict must carry an advisory-only note');
        assert(msg.querySelector('.chat-callout-alert').textContent.includes('VIX elevated'));
        const pills = [...msg.querySelectorAll('.chat-callout-reco .action-pill')].map((p) => p.textContent.trim());
        assert.deepStrictEqual(pills, ['TRIM', 'HOLD']);
        const srcDetails = msg.querySelector('details.chat-sources-details');
        assert(srcDetails && srcDetails.open === false, 'Source Index should auto-collapse');
    });

    const techBtnBefore = window.document.querySelector('#scout-categories-container button[data-sector="Technology"]');
    const initialPressed = techBtnBefore ? techBtnBefore.getAttribute('aria-pressed') : null;
    if (techBtnBefore) techBtnBefore.click();
    await new Promise((r) => setTimeout(r, 60));
    const techBtnAfterOn = window.document.querySelector('#scout-categories-container button[data-sector="Technology"]');
    const pressedAfterOn = techBtnAfterOn ? techBtnAfterOn.getAttribute('aria-pressed') : null;
    const activeClassAfterOn = techBtnAfterOn ? techBtnAfterOn.classList.contains('active') : false;
    if (techBtnAfterOn) techBtnAfterOn.click();
    await new Promise((r) => setTimeout(r, 60));
    const techBtnAfterOff = window.document.querySelector('#scout-categories-container button[data-sector="Technology"]');
    const pressedAfterOff = techBtnAfterOff ? techBtnAfterOff.getAttribute('aria-pressed') : null;
    const activeClassAfterOff = techBtnAfterOff ? techBtnAfterOff.classList.contains('active') : true;
    const postScoutCalls = calls.filter((c) => c === 'POST /api/scout_categories').length;
    check('Sector Discovery: clicking a sector button toggles it on and off', () => {
        assert(techBtnBefore, 'Technology sector button missing');
        assert.strictEqual(initialPressed, 'false');
        assert.strictEqual(pressedAfterOn, 'true', 'clicking sector button should toggle it active');
        assert.strictEqual(activeClassAfterOn, true);
        assert.strictEqual(pressedAfterOff, 'false', 'clicking active sector button should toggle it off');
        assert.strictEqual(activeClassAfterOff, false);
        assert.strictEqual(postScoutCalls, 2, `expected 2 POST /api/scout_categories calls, got ${postScoutCalls}`);
    });
    check('Key-Level Triggers & Sentinel: renders fired alert banner, armed rule row, and fallback status', () => {
        // Bar shows the 2 most severe alerts; the full set (incl. this warning) lives in the Alerts view.
        const alertBanner = window.document.getElementById('alerts-content');
        const alertsList = window.document.getElementById('alerts-view-list');
        assert(alertsList && alertsList.textContent.includes('NVDA: HOD Break'), 'triggered alert missing from Alerts view');
        assert(alertBanner && alertBanner.querySelectorAll('.alert-item.critical').length === 2, 'bar should lead with the critical alerts');
        assert(alertBanner.querySelector('.alert-more-link'), 'bar should link to the remaining alerts');
        assert(alertBanner.textContent.includes('33.42 (+26.75%)'), `expected live VIX price & session % in alert bar, got: ${alertBanner.textContent}`);
        assert(!alertBanner.textContent.includes('+6.83%'), 'VIX alert should show live session_change_pct, not static opening gap_percent');
        // De-duplication is checked on the full set (Alerts view), not just the 2-slot bar.
        const nvdaItems = alertsList.querySelectorAll('.alert-item[data-ticker="NVDA"]');
        const pltrItems = alertsList.querySelectorAll('.alert-item[data-ticker="PLTR"]');
        assert.strictEqual(nvdaItems.length, 1, `expected 1 NVDA alert, got ${nvdaItems.length}`);
        const nvdaTiming = nvdaItems[0].querySelector('.alert-timing-note');
        assert(nvdaTiming && nvdaTiming.textContent.includes('European close (11:30 ET)'), 'timing context should render as a muted note');
        assert(!nvdaTiming.querySelector('b'), 'timing note must be escaped');
        assert(!nvdaItems[0].textContent.includes('Stale Support Trigger'), 'stale lower-severity NVDA alert should be collapsed');
        assert.strictEqual(pltrItems.length, 1, `expected 1 PLTR alert, got ${pltrItems.length}`);
        assert(pltrItems[0].textContent.includes('PLTR: Stop Breach'), `expected critical PLTR alert, got ${pltrItems[0].textContent}`);
        const rulesList = window.document.getElementById('alerts-rules-container');
        assert(rulesList && rulesList.textContent.includes('NVDA') && rulesList.textContent.includes('sentinel'), 'armed trigger missing from sidebar');
        const sentinelStatus = window.document.getElementById('sentinel-status-text');
        assert(sentinelStatus && sentinelStatus.textContent.includes('gemini-2.0-flash-lite'), 'sentinel fallback model status missing');
    });
    check('News alerts: category pills, safe source links, Ack button, and monitor controls', () => {
        const alertsList = window.document.getElementById('alerts-view-list');
        const newsItems = [...alertsList.querySelectorAll('.alert-item.news-alert')];
        assert.strictEqual(newsItems.length, 2, `expected 2 news alerts, got ${newsItems.length}`);
        const policy = newsItems.find((el) => el.dataset.eventId === 'evt-n1');
        const filing = newsItems.find((el) => el.dataset.eventId === 'evt-n2');
        assert(policy && policy.querySelector('.news-cat-pill.political').textContent === 'POLICY', 'POLICY pill missing');
        const link = policy.querySelector('a.news-source-link');
        assert(link && link.getAttribute('href') === 'https://example.com/tariffs', 'source link missing');
        assert.strictEqual(link.getAttribute('rel'), 'noopener noreferrer');
        assert.strictEqual(link.getAttribute('target'), '_blank');
        assert(policy.querySelector('.alert-dismiss-btn'), 'news alert must keep the Ack button');
        const rel = policy.querySelector('.news-related-count');
        assert(rel && rel.textContent === '+2 related', 'grouped headlines should show a +N related tag');
        assert(!filing.querySelector('.news-related-count'), 'no related tag when nothing was grouped');
        assert(filing && filing.querySelector('.news-cat-pill.sec_filing').textContent === '8-K', '8-K pill missing');
        assert(!filing.querySelector('a'), 'javascript: URLs must never become links');
        assert(!filing.querySelector('img') && filing.textContent.includes('<img'), 'news message must be escaped');

        const toggle = window.document.getElementById('news-monitor-toggle-btn');
        assert(toggle && toggle.textContent === 'ON' && toggle.getAttribute('aria-pressed') === 'true', 'news monitor toggle should show ON');
        assert.strictEqual(window.document.getElementById('news-monitor-interval-select').value, '600');
        const statusTxt = window.document.getElementById('news-monitor-status-text').textContent;
        assert(statusTxt.includes('4 new') && statusTxt.includes('local rules'), `unexpected news status: ${statusTxt}`);
        const hits = window.document.getElementById('news-monitor-hits');
        assert(hits.querySelector('.news-cat-pill.political') && !hits.querySelector('b'), 'recent hits must render escaped with a category pill');
    });
    check('Phase 3 UI: Quant & Backtest panel and SEC 72h dilution badge render cleanly', () => {
        const quantPanel = window.document.getElementById('analytics-quant-panel');
        const btBody = window.document.getElementById('research-decision-backtest-body');
        assert(quantPanel, 'analytics-quant-panel missing');
        assert(btBody, 'research-decision-backtest-body missing');
        assert(quantPanel.textContent.includes('Elevated volatility') && !quantPanel.textContent.includes('ELEVATED_VOLATILITY'), 'plain-English regime missing from quant panel');
        assert(quantPanel.textContent.includes('VIX >= 20 new-risk long veto') && !quantPanel.textContent.includes('ENH_72'), 'global veto should show its reason without the rule ID');
        assert(quantPanel.textContent.includes('NVDA') && quantPanel.textContent.includes('2sh'), 'NVDA trim sizing missing from quant panel');
        assert(quantPanel.textContent.includes('60.0%'), 'backtest hit rate summary missing from quant panel');
        assert(quantPanel.querySelector('[data-open-backtest-research]'), 'Research jump link missing from quant panel');
        assert(!btBody.textContent.includes('5D Avg'), 'unqualified 5D Avg label must not appear in backtest card');
        assert(btBody.textContent.includes('Dir 5D vs SPY') && btBody.textContent.includes('+1.85%'), 'directional vs SPY return missing from backtest card');
        assert(btBody.textContent.includes('Net Dir 5D') && btBody.textContent.includes('+2.15%'), 'net directional return missing from backtest card');
        assert(btBody.textContent.includes('Raw 5D asset +2.45%'), 'raw vs directional distinction missing from backtest card');
        assert(btBody.textContent.includes('Hypothetical 5D forward returns (not realized portfolio P&L)'), 'hypothetical forward-return disclaimer missing from backtest card');
        assert(btBody.textContent.includes('Subset (5/8 logged)'), 'subset vs full logged population distinction missing from backtest card');
        assert(btBody.textContent.includes('Pending 2') && btBody.textContent.includes('Excl 1'), 'pending/excluded counts missing from backtest card');
        assert(btBody.textContent.includes('Missing/invalid S_A: 2'), 'missing S_A count missing from backtest card');
        assert(btBody.textContent.includes('S_A consensus stratification n=3 (consensus strength, not win probability)'), 'S_A consensus strength clarification missing from backtest card');
        assert(btBody.textContent.includes('Context snapshots: 2 complete · 1 partial · 2 unavailable'), 'market context snapshot coverage missing from backtest card');
        assert(btBody.textContent.includes('95% Hoeffding CI 23.1%') || btBody.textContent.includes('95% CI 23.1%'), 'statistical uncertainty missing from backtest card');
        assert(btBody.textContent.includes('Neff=3'), 'Neff missing from backtest card');
        assert(btBody.textContent.includes('excl. min-fee floor'), 'friction min-fee-floor note missing from backtest card');
        assert(btBody.textContent.includes('BUY (n=3)') && btBody.textContent.includes('TRIM (n=2)'), 'action-level breakdown missing from backtest card');
        const riskText = window.document.getElementById('quant-portfolio-risk').textContent;
        const riskCells = [...window.document.querySelectorAll('#quant-portfolio-risk .quant-risk-table tbody tr:first-child td')].map((td) => td.textContent);
        assert.deepStrictEqual(riskCells, ['NVDA', '40%', '70%', '1.85', '−12.4%', 'High 91']);
        assert(riskText.includes('If the S&P 500 falls 1%, holdings tend to move −1.4%') && riskText.includes('Worst fall, past year −31.2%') && riskText.includes('Daily closes to 2026-11-24'), riskText);
        assert(!/null|NaN|undefined/.test(riskText), 'missing figures show as a dash');
        assert(riskText.includes('NVDA and AMD (correlation 0.81)'), 'portfolio risk missing from quant panel');

        const evBox = () => window.document.getElementById('quant-event-reactions');
        const evRows = () => [...evBox().querySelectorAll('[data-event-table]:not([hidden]) tbody tr')].map((tr) => [...tr.children].map((td) => td.textContent));
        assert.deepStrictEqual([...evBox().querySelectorAll('[data-event-pick]')].map((b) => [b.textContent, b.getAttribute('aria-pressed')]), [['Fed', 'false'], ['CPI · next', 'true']]);
        assert.deepStrictEqual(evRows(), [['NVDA', '±3.1%', '±1.5%', '14 of 23', '−1.2%'], ['AMD', '—', '—', '—', '—']]);
        evBox().querySelector('[data-event-pick="FOMC Rate Decision"]').click();
        assert.deepStrictEqual(evRows(), [['SPY', '±0.6%', '±0.5%', '7 of 16', '+0.4%']]);
        window.renderQuantAnalyticsPanel(window._lastQuantAnalytics, null);
        assert.strictEqual(evRows()[0][0], 'SPY', 'the picked event survives a refresh');
        evBox().querySelector('[data-event-pick="US CPI"]').click();

        const nvdaBadge = window.document.querySelector('td.ticker-cell[data-sec-ticker="NVDA"] .sec-dilution-badge');
        assert(nvdaBadge, 'SEC 72h dilution badge missing on NVDA row');
        assert(nvdaBadge.textContent.includes('SEC 424B3'), `unexpected badge text: ${nvdaBadge.textContent}`);
        assert.strictEqual(nvdaBadge.getAttribute('href'), 'https://www.sec.gov/Archives/edgar/data/1045810/test_424b3.htm');
    });

    const planBtn = window.document.querySelector('.quant-plan-btn');
    if (planBtn) planBtn.click();
    await new Promise((r) => setTimeout(r, 80));
    const armStopBtn = window.document.querySelector('#exec-modal-body .exec-mini-btn.arm');
    if (armStopBtn) armStopBtn.click();
    await new Promise((r) => setTimeout(r, 80));
    check('Phase 4 UI: Macro Shield pill, Watchlist Setup tags, and Execution Ticket modal with 1-click alert arming', () => {
        const macroPill = window.document.getElementById('macro-calendar-pill');
        assert(macroPill && macroPill.classList.contains('macro-cal-shield'), 'expected active macro-cal-shield class');
        assert(macroPill.textContent.includes('FOMC'), `expected FOMC in macro pill, got ${macroPill.textContent}`);

        const quantPanel = window.document.getElementById('analytics-quant-panel');
        assert(quantPanel.textContent.includes('PLTR') && quantPanel.textContent.includes('PULLBACK'), 'watchlist setup tag missing');
        assert(quantPanel.textContent.includes('PULLBACK SHORT'), 'short pullback setup should show its direction');
        assert(quantPanel.querySelector('[title*="cannot sell short"]'), 'unheld short setup should explain that the account cannot short');
        assert(quantPanel.textContent.includes('✕ Long Pullback') && quantPanel.textContent.includes('✓ Short Pullback'), 'pullback permission chips should be split by direction');
        assert(planBtn, 'Execution Plan button missing in Quant panel');

        const execOverlay = window.document.getElementById('execution-plan-modal-overlay');
        const execBody = window.document.getElementById('exec-modal-body');
        assert(execOverlay && execOverlay.classList.contains('active'), 'Execution Ticket modal did not open');
        assert(execBody && execBody.textContent.includes('$117.81') && execBody.textContent.includes('$123.19'), 'trailing stop or T1 fib limit missing');
        assert(execBody.textContent.includes('1000.00 EUR'), 'cash reconciliation proof missing');
        assert(execBody.textContent.includes('⚠ €216 after €8.67 fees (3.9%)'), 'proceeds after fees missing');
        assert(calls.includes('POST /api/alerts'), '1-click Arm Stop did not POST /api/alerts');
    });
    check('Design Packages 1-3: Command Strip, numeric alignment, held-row Plan button, Regime fallback & Chart-to-Ticket link', () => {
        const eqEl = window.document.getElementById('cmd-equity-val');
        const vetoesEl = window.document.getElementById('cmd-vetoes-val');
        const cmdPlanBtn = window.document.querySelector('#cmd-strip-actions .cmd-plan-btn');
        assert(eqEl && eqEl.textContent.trim().length > 0, 'cmd-equity-val missing');
        assert(vetoesEl && vetoesEl.textContent.trim() === '1', `expected 1 global veto, got ${vetoesEl && vetoesEl.textContent}`);
        assert.strictEqual(cmdPlanBtn, null, 'duplicate Command Strip Plan buttons removed in Stage 3 F-17');

        assert.strictEqual(window.document.querySelectorAll('#data-table thead th').length, 14);
        assert.strictEqual(window.document.querySelectorAll('#data-table thead th.num-col').length, 8);
        const nvdaRowPlanBtn = window.document.querySelector('td.ticker-cell[data-sec-ticker="NVDA"] .row-plan-btn');
        assert(nvdaRowPlanBtn, 'inline Execution Ticket button missing on held NVDA row');

        window.updateVolatilityRegimePill({
            tickers: [{ ticker: 'SPY', volatility_regime: 'NORMAL' }],  // VIX level only: must not replace the mood
            precomputed_analytics: { regime: { volatility_state: 'BEAR_VOLATILE' } },
        });
        const pill = window.document.getElementById('volatility-regime-pill');
        assert.strictEqual(pill.textContent.trim(), 'Bearish · Volatile');
        assert.strictEqual(pill.getAttribute('data-regime'), 'BEAR_VOLATILE');
        assert(pill.classList.contains('regime-crisis'), 'BEAR_VOLATILE should map to regime-crisis');
        assert(window.document.getElementById('chart-exec-plan-btn'), 'chart-exec-plan-btn missing from stock details');
    });

    // Top alert bar (UX Stage 3): stationary, highest severity first, "+N more" → Alerts view
    {
        const content = window.document.getElementById('alerts-content');
        const bar = window.document.getElementById('top-alert-bar');
        const listEl = window.document.getElementById('alerts-view-list');
        const many = '<div class="alert-item info" data-event-id="e0"><span>INFO first</span></div>'
            + '<div class="alert-item critical" data-ticker="^VIX">⚠️ FEAR ALERT: (<span class="vix-spike-pct">+6.83%</span>)</div>'
            + '<div class="alert-item critical" data-event-id="e1"><span>A</span><button type="button" class="alert-dismiss-btn">&times;</button></div>'
            + '<div class="alert-item warning">B</div>';
        window.renderAlertTicker(content, many, 'vix|e1', { '.vix-spike-pct': '+6.83%' });
        const firstStrip = content.querySelector('.alert-strip');
        window.renderAlertTicker(content, many, 'vix|e1', { '.vix-spike-pct': '+7.12%' }); // live VIX % jitter
        const sameStrip = content.querySelector('.alert-strip') === firstStrip;
        const barItems = [...content.querySelectorAll('.alert-item')];
        const barSeverities = barItems.map((el) => (el.classList.contains('critical') ? 'critical' : el.classList.contains('warning') ? 'warning' : 'info'));
        const moreLink = content.querySelector('.alert-more-link');
        const listCount = listEl ? listEl.querySelectorAll('.alert-item').length : 0;
        const vixPcts = [...window.document.querySelectorAll('.vix-spike-pct')].map((el) => el.textContent);
        const navBadge = window.document.getElementById('nav-badge-alerts');
        const badgeTxt = navBadge && !navBadge.hidden ? navBadge.textContent : '';
        const barShown = bar.classList.contains('has-alerts');
        const noMotion = !content.querySelector('.ticker-track') && !content.classList.contains('is-scrolling');
        if (moreLink) moreLink.click();
        const wentToAlerts = !window.document.getElementById('view-alerts').hidden;
        window.setWorkspaceView('today');
        window.renderAlertTicker(content, '');
        const emptyHidesBar = !bar.classList.contains('has-alerts') && navBadge.hidden
            && listEl.textContent.includes('No active alerts');
        const cssText = read(path.join(staticDir, 'styles.css'));
        check('Alert bar: stationary, top-2 by severity, "+N more" opens Alerts view, live % updates in place', () => {
            assert(noMotion, 'alert bar must not scroll (no marquee track / is-scrolling)');
            assert.deepStrictEqual(barSeverities, ['critical', 'critical'], `bar should show the 2 most severe, got ${barSeverities}`);
            assert(moreLink && moreLink.textContent.includes('+2 more'), `missing +N more link: ${moreLink && moreLink.textContent}`);
            assert.strictEqual(listCount, 4, 'Alerts view must list every active alert');
            assert(sameStrip, 'live numeric update must not rebuild the strip');
            assert(vixPcts.length >= 1 && vixPcts.every((t) => t === '+7.12%'), `VIX % should update in place, got ${JSON.stringify(vixPcts)}`);
            assert.strictEqual(badgeTxt, '4', `Alerts nav badge should show 4, got "${badgeTxt}"`);
            assert(barShown, 'bar should be visible while alerts are active');
            assert(wentToAlerts, '"+N more" should switch to the Alerts view');
            assert(emptyHidesBar, 'no alerts: bar hidden, badge hidden, Alerts view shows empty state');
            assert(cssText.includes('.top-alert-bar:not(.has-alerts)') && !cssText.includes('@keyframes marquee'), 'marquee CSS should be retired');
        });
    }

    // Replies saved before payload stripping (e.g. archived sessions) must not show the SSoT JSON either
    window.chatUI.appendMessage('ai', [
        'Routine wrap.',
        '',
        '<details class="execution-payload-details" data-payload-state="no_changes">',
        '<summary>⚖️ SSoT Execution Payload (Hidden)</summary>',
        '<div class="payload-body">',
        '',
        '```json',
        '{"EXECUTION_PAYLOAD": {"portfolio_snapshot": []}}',
        '```',
        '',
        '</div>',
        '</details>',
    ].join('\n'), false);
    const legacyMsg = [...window.document.querySelectorAll('.modern-message.ai')].slice(-1)[0];
    check('Chat replies never display SSoT EXECUTION_PAYLOAD JSON (legacy blocks removed)', () => {
        assert.strictEqual(legacyMsg.querySelector('.execution-payload-details'), null, 'payload details block still rendered');
        assert(!legacyMsg.textContent.includes('EXECUTION_PAYLOAD'), 'payload JSON text still visible');
        assert(legacyMsg.textContent.includes('Routine wrap.'), 'prose should remain');
    });

    // Review Log chip goes to the dedicated read-only review endpoint, not the orchestrator chat
    const chatCallsBefore = calls.filter((c) => c === 'POST /api/chat').length;
    const saveLogBefore = calls.filter((c) => c === 'POST /api/save_decision_log').length;
    window.document.getElementById('qp-review-log').click();
    await new Promise((r) => setTimeout(r, 120));
    check('Review Log chip: POSTs /api/review (not /api/chat) and does not auto-save the review as a decision', () => {
        assert(calls.includes('POST /api/review'), 'Review Log click did not POST /api/review');
        assert.strictEqual(calls.filter((c) => c === 'POST /api/chat').length, chatCallsBefore, 'Review Log must not go through /api/chat');
        assert.strictEqual(calls.filter((c) => c === 'POST /api/save_decision_log').length, saveLogBefore, 'review output must not be auto-saved to decision log');
        const lastAi = [...window.document.querySelectorAll('.modern-message.ai')].slice(-1)[0];
        assert(lastAi && lastAi.querySelector('.reco-action-btn.save-lesson'), 'review [LESSON] line should render a Save Lesson button');
    });

    const impCard = window.document.querySelector('.improvement-card[data-improvement-id="imp-1"]');
    const impTitleBefore = impCard ? impCard.querySelector('.proposal-title').textContent : '';
    let applyBody = null;
    const origFetch = window.fetch;
    window.fetch = async (url, opts = {}) => {
        if (String(url).includes('/api/improvements/imp-1/apply')) applyBody = opts.body;
        return origFetch(url, opts);
    };
    if (impCard) {
        impCard.querySelector('.improvement-text').value = 'Halve size before PCE (edited).';
        impCard.querySelector('.proposal-apply').click();
    }
    await new Promise((r) => setTimeout(r, 80));
    window.fetch = origFetch;
    check('Improvement proposals: review rule proposal renders an approval card and Apply sends the edited text', () => {
        assert(impCard, 'improvement card for imp-1 not rendered');
        assert(!impTitleBefore.includes('ENH_1') && impTitleBefore.includes('not applied'), `pending title was: ${impTitleBefore}`);
        assert(applyBody && JSON.parse(applyBody).text === 'Halve size before PCE (edited).', `apply body was ${applyBody}`);
        assert.strictEqual(impCard.dataset.state, 'applied');
        assert(impCard.textContent.includes('A-1'), 'applied card should show the amendment id');
    });

    check('Rule rewrite: current and new text side by side, with changed words marked as the Owner edits', () => {
        const card = window.chatUI._buildImprovementCard({ id: 'imp-r', kind: 'rule', rule_id: 'ENH_1', action: 'MODIFY', change: 'MODIFY: wait 9', current_text: '### A\n- wait 5\n- <b>cap</b>', text: '### A\n- wait 9\n- <b>cap</b>' });
        const changed = () => [...card.querySelectorAll('.rule-current del, .rule-current ins')].map((el) => `${el.tagName}:${el.textContent}`);
        const box = card.querySelector('.rule-compare .improvement-text');
        assert.strictEqual(box.value, '### A\n- wait 9\n- <b>cap</b>');
        assert.deepStrictEqual(changed(), ['DEL:5', 'INS:9']);
        box.value = '### A\n- wait 5\n- <b>cap</b> more';
        box.dispatchEvent(new window.Event('input'));
        assert.deepStrictEqual(changed(), ['INS: more']);
        assert(card.textContent.includes('Requested change: MODIFY: wait 9'));
    });

    check('Rules Steward review renders verdict, class badge, and XSS-safe findings on rule cards', () => {
        const card = window.chatUI._buildImprovementCard({
            id: 'imp-steward',
            kind: 'rule',
            rule_id: 'ENH_259',
            action: 'ADD',
            text: 'Halve size before PCE.',
            steward_review: {
                verdict: 'FINDINGS',
                change_class: 'B',
                summary: 'Overlaps ENH_47.',
                findings: ['Near-duplicate of ENH_47 <img src=x onerror=alert(1)>'],
            },
        });
        const box = card.querySelector('.steward-review-box.steward-findings');
        assert(box, 'expected steward-review-box with steward-findings class');
        assert(box.textContent.includes('Rules Steward: FINDINGS · Class B'));
        assert(box.textContent.includes('Overlaps ENH_47.'));
        assert(box.textContent.includes('Near-duplicate of ENH_47 <img src=x onerror=alert(1)>'));
        assert.strictEqual(box.querySelector('img'), null, 'steward findings must render via textContent');

        const incCard = window.chatUI._buildImprovementCard({
            id: 'imp-steward-inc',
            kind: 'rule',
            rule_id: 'MANDATE_26',
            action: 'MODIFY',
            text: 'Revised rule.',
            steward_review: { verdict: 'FINDINGS', change_class: 'B', summary: 's', findings: ['f'], incorporated: true },
        });
        assert(incCard.querySelector('.steward-review-head').textContent.includes('Suggestions incorporated'));

        const manualCard = window.chatUI._buildImprovementCard({
            id: 'imp-steward-man',
            kind: 'rule',
            rule_id: 'MANDATE_26',
            action: 'MODIFY',
            text: 'Draft rule.',
            steward_review: { verdict: 'FINDINGS', change_class: 'B', summary: 's', findings: ['f'], incorporated: false },
        });
        assert(manualCard.querySelector('.steward-review-head').textContent.includes('Review manually'));
    });

    const sendWithReply = async (status, body) => {
        window.fetch = async (url, opts = {}) => (String(url) === '/api/chat'
            ? { ok: status < 400, status, json: async () => body }
            : origFetch(url, opts));
        window.chatUI.input.value = 'news scan';
        await window.chatUI.sendMessage();
        window.fetch = origFetch;
        const bubble = window.chatUI.messages.lastElementChild;
        const text = bubble.textContent;
        bubble.remove();
        return text;
    };
    const staleText = await sendWithReply(403, { status: 'error', detail: 'Missing or invalid local session token' });
    const originText = await sendWithReply(403, { status: 'error', detail: 'Untrusted origin rejected' });
    const messageText = await sendWithReply(200, { status: 'error', message: 'Council halted' });
    const emptyText = await sendWithReply(500, {});
    check('Chat errors: a stale session token says to reload, and no reply ever shows "undefined"', () => {
        assert(staleText.includes('Reload the page'), staleText);
        assert(originText.includes('Untrusted origin rejected') && !originText.includes('Reload'), originText);
        assert(messageText.includes('Council halted'), messageText);
        assert(emptyText.includes('HTTP 500'), emptyText);
        assert(![staleText, originText, messageText, emptyText].some((t) => t.includes('undefined')), 'undefined shown');
    });

    const ruleCard = window.chatUI._buildRuleChangesCard({ diff: '+<b>rule</b>', fingerprint: 'f1', blocked: null });
    let publishBody = null;
    window.fetch = async (url, opts = {}) => {
        assert.strictEqual(url, '/api/rule_changes/publish');
        publishBody = opts.body;
        return { ok: true, status: 200, json: async () => ({ commit: 'abc1234' }) };
    };
    const diffText = ruleCard.querySelector('.rule-changes-diff').textContent;
    const publishedBeforeClick = publishBody;
    ruleCard.querySelector('.proposal-apply').click();
    await new Promise((r) => setTimeout(r, 20));
    window.fetch = origFetch;
    check('Rule changes: the diff is shown as text and only a click commits and pushes it', () => {
        assert.strictEqual(diffText, '+<b>rule</b>');
        assert.strictEqual(publishedBeforeClick, null);
        assert.strictEqual(JSON.parse(publishBody).fingerprint, 'f1');
        assert(ruleCard.textContent.includes('Commit abc1234'), ruleCard.textContent);
        const blocked = window.chatUI._buildRuleChangesCard({ diff: '+x', fingerprint: 'f2', blocked: 'Push those first.' });
        assert(blocked.querySelector('.proposal-apply').disabled && blocked.textContent.includes('Push those first.'));
    });

    const applyRule = async (id, waitingDiff) => {
        const published = [];
        let diff = waitingDiff;
        window.fetch = async (url, opts = {}) => {
            let body = {};
            if (url === '/api/rule_changes') body = { diff, fingerprint: `fp:${diff}`, blocked: null };
            if (url.endsWith('/apply')) { diff += '+new rule'; body = { status: 'success', proposal: {} }; }
            if (url.endsWith('/publish')) { published.push(JSON.parse(opts.body).fingerprint); body = { commit: 'abc1234' }; }
            return { ok: true, status: 200, json: async () => body };
        };
        window.chatUI._buildImprovementCard({ id, kind: 'rule', text: 'New rule' }).querySelector('.proposal-apply').click();
        await new Promise((r) => setTimeout(r, 60));
        window.fetch = origFetch;
        return published;
    };
    const pushedAlone = await applyRule('imp-3', '');
    const pushedWithOthers = await applyRule('imp-4', '+unreviewed');
    const waitingCard = window.document.querySelector('.rule-changes-card[data-state="pending"]');
    check('Applying a rule pushes it, unless other rule changes are waiting for review', () => {
        assert.deepStrictEqual(pushedAlone, ['fp:+new rule']);
        assert.deepStrictEqual(pushedWithOthers, []);
        assert(waitingCard && waitingCard.textContent.includes('+unreviewed'), 'the whole diff waits for review');
    });

    const targetCard = window.chatUI._buildImprovementCard({ id: 'imp-2', kind: 'target', ticker: 'UMAC', text: 'Raise by 10%.' });
    check('Daily target check: a suggestion renders as its own approval card', () => {
        assert(targetCard.textContent.includes('Suggested peak target change (UMAC): not applied yet'), targetCard.textContent);
        assert.strictEqual(targetCard.querySelector('.proposal-apply').textContent, 'Apply new target');
        assert(targetCard.querySelector('.improvement-text').readOnly, 'the suggested number cannot be edited');
    });

    // Review Log / Chat actionable recommendation buttons & cost estimate removal check
    window.chatUI.appendMessage('ai', [
        '### 🏁 Final Council Decision',
        'HOLD',
        '### 🎯 Actionable Recommendations',
        '- **[LESSON] UMAC** — Tighten pre-PCE stop by 50%.',
        '- **[TRIGGER] NVDA** — Arm defensive support stop at $118.50.',
        '- **[AVOID] FRVO** — Below $17.99 VWAP with weak volume.',
    ].join('\n'), false, 0.05, { prompt_tokens: 100, candidates_tokens: 50 }, 'gemini-4-hydrogen-high');
    const latestChatMsg = [...window.document.querySelectorAll('.modern-message.ai')].slice(-1)[0];
    const saveLessonBtn = latestChatMsg.querySelector('.reco-action-btn.save-lesson');
    const armRecoBtns = Array.from(latestChatMsg.querySelectorAll('.reco-action-btn.arm-trigger'));
    const armRecoBtn = armRecoBtns[0];
    if (saveLessonBtn) saveLessonBtn.click();
    if (armRecoBtn) armRecoBtn.click();
    await new Promise((r) => setTimeout(r, 80));
    check('Chat Actions & Cost Removal: omits cost estimate UI and wires 1-click Save Lesson & Arm Trigger buttons', () => {
        assert.strictEqual(window.document.getElementById('chat-session-cost'), null, '#chat-session-cost should be removed');
        assert.strictEqual(latestChatMsg.querySelector('.cost-estimator'), null, '.cost-estimator badge should not render');
        const pillLi = latestChatMsg.querySelector('.chat-callout-reco li');
        assert(pillLi && pillLi.textContent.includes('LESSON UMAC'), `expected space after pill, got: ${pillLi && pillLi.textContent}`);
        assert(saveLessonBtn && calls.includes('POST /api/trade_lessons/add'), '1-click Save Lesson did not POST /api/trade_lessons/add');
        assert(armRecoBtn && armRecoBtn.textContent.includes('Armed') || armRecoBtn.textContent.includes('$118.50'), '1-click Arm Trigger missing');
        assert.strictEqual(armRecoBtns.length, 1, 'AVOID bullet must not render an Arm Trigger button');
    });
    check('Sentinel 1m Cadence & Daily Peak Predictor UI: exposes 1m option, peak checkbox & Execution modal peak window', () => {
        const ivSelect = window.document.getElementById('sentinel-interval-select');
        const opt1m = ivSelect && ivSelect.querySelector('option[value="60"]');
        assert(opt1m && opt1m.textContent.trim() === '1m', '1m (60s) Sentinel interval option missing');
        assert(window.document.getElementById('sentinel-peak-toggle'), '#sentinel-peak-toggle missing');
        const execBody = window.document.getElementById('exec-modal-body');
        assert(execBody && execBody.textContent.includes('10:05 ET'), 'Median peak time missing from Execution Ticket modal');
        assert(execBody.textContent.includes('SELL_ZONE') && execBody.textContent.includes('Arm Peak Sell ($123.19)'), 'Peak exhaustion / Arm Peak Sell button missing');
    });

    await window.openExecutionPlanModal('NVDA');
    await new Promise((r) => setTimeout(r, 50));
    const heldPlanText = window.document.getElementById('exec-modal-body').textContent;
    await window.openExecutionPlanModal('SOLD');
    await new Promise((r) => setTimeout(r, 50));
    const soldPlanText = window.document.getElementById('exec-modal-body').textContent;
    check('Trade plan has a buy-back checklist, also for a stock that was fully sold', () => {
        assert(heldPlanText.includes('✓ Yes') && heldPlanText.includes('VIX falling') && heldPlanText.includes('⚠ 25.0% a year') && heldPlanText.includes('12:55 ET'), heldPlanText);
        assert(soldPlanText.includes('— Unknown') && soldPlanText.includes('SPY rising'), soldPlanText);
        assert(!soldPlanText.includes('NVDA'), 'another stock\'s plan must not be shown');
    });

    // Open plans refresh themselves: capture the timer instead of waiting for it.
    const realSetTimeout = window.setTimeout;
    const realFetch = window.fetch;
    let refreshPlan = null;
    window.setTimeout = (fn, ms, ...a) => {
        if (ms === 15000) { refreshPlan = fn; return 0; }
        return realSetTimeout(fn, ms, ...a);
    };
    const buybackNvda = API['/api/analytics/buyback/NVDA'];
    try {
        const body = window.document.getElementById('exec-modal-body');
        const settle = () => new Promise((r) => setTimeout(r, 50));
        await window.openExecutionPlanModal('NVDA');
        await settle();
        API['/api/analytics/buyback/NVDA'] = { ...buybackNvda, as_of_et: '13:10' };
        refreshPlan();
        await settle();
        const refreshed = body.textContent;
        window.fetch = async () => { throw new Error('offline'); };
        refreshPlan();
        await settle();
        const offline = body.textContent;
        window.fetch = realFetch;
        refreshPlan();
        window.document.getElementById('close-exec-modal').click();
        refreshPlan = null;
        await settle();
        check('An open trade plan refreshes itself, keeps the old plan if that fails, and stops when closed', () => {
            assert(refreshed.includes('13:10 ET'), 'new data missing');
            assert(offline.includes('Could not refresh') && offline.includes('Trailing stop protection'), 'old plan lost');
            assert.strictEqual(refreshPlan, null, 'still refreshing after close');
        });
    } finally {
        window.setTimeout = realSetTimeout;
        window.fetch = realFetch;
        API['/api/analytics/buyback/NVDA'] = buybackNvda;
    }

    // Peak Zone Exceeded & Client-Side Below-Spot Guard
    const origNvdaPeak = API['/api/analytics/peak/NVDA'];
    try {
        API['/api/analytics/peak/NVDA'] = {
            ...origNvdaPeak,
            predicted_peak_low_usd: 118.00,
            predicted_peak_high_usd: 119.50,
            front_run_sell_limit_usd: null,
            peak_zone_exceeded: true,
        };
        await window.openExecutionPlanModal('NVDA');
        check('Execution Ticket suppresses Peak Sell and shows Above Peak Zone when spot exceeds Peak Zone', () => {
            const execBody = window.document.getElementById('exec-modal-body');
            assert(execBody && execBody.textContent.includes('Above Peak Zone'), 'Above Peak Zone label missing');
            assert(!execBody.textContent.includes('Arm Peak Sell'), 'Arm Peak Sell button must be suppressed above Peak Zone');
            assert(!execBody.textContent.includes('Copy Peak Limit'), 'Copy Peak Limit button must be suppressed above Peak Zone');
        });

        API['/api/analytics/peak/NVDA'] = {
            ...origNvdaPeak,
            current_price_usd: 120.50,
            front_run_sell_limit_usd: 119.00,
            peak_zone_exceeded: false,
        };
        await window.openExecutionPlanModal('NVDA');
        check('Execution Ticket client guard suppresses stale front_run_sell_limit_usd below spot', () => {
            const execBody = window.document.getElementById('exec-modal-body');
            assert(execBody && execBody.textContent.includes('Above Peak Zone'), 'Fallback Above Peak Zone label missing');
            assert(!execBody.textContent.includes('Arm Peak Sell'), 'Arm Peak Sell must be suppressed when limit <= spot');
        });
    } finally {
        API['/api/analytics/peak/NVDA'] = origNvdaPeak;
    }

    // Stage A UI regressions: watchlist save without ReferenceError, Command Strip EUR cash, FX-missing draft guard
    await window.saveWatchlist(['AMD', 'MSFT']);
    check('Stage A: saveWatchlist succeeds without dDataStatus ReferenceError and updates #watchlist-status', () => {
        const st = window.document.getElementById('watchlist-status');
        assert(st && st.textContent.includes('Watchlist updated'), `unexpected watchlist status: ${st && st.textContent}`);
    });
    check('Stage A: Command Strip cash reads #cash-input-eur instead of missing #cash-val-eur', () => {
        const cmdCash = window.document.getElementById('cmd-cash-val');
        assert(cmdCash && cmdCash.textContent.includes('€1,000.00'), `unexpected #cmd-cash-val: ${cmdCash && cmdCash.textContent}`);
    });
    const origRate = window.eval('currentEurUsdRate');
    window.eval('currentEurUsdRate = null;');
    const addInput = window.document.getElementById('add-portfolio-ticker');
    addInput.value = 'PLTR';
    await window.addToPortfolio();
    const draftPltr = window.document.querySelector('tr.portfolio-item-row[data-draft="true"]');
    const pfHint = window.document.getElementById('portfolio-feedback');
    check('Stage A: addToPortfolio opens draft row when live FX rate is unavailable', () => {
        assert(draftPltr && draftPltr.textContent.includes('PLTR'), 'PLTR should open as draft row without FX rate');
        assert(pfHint && pfHint.textContent.includes('FX unavailable'), `expected FX warning, got: ${pfHint && pfHint.textContent}`);
    });
    window.eval(`currentEurUsdRate = ${JSON.stringify(origRate)};`);

    // Stage C: CSS/HTML unification & interactive trader UX checks
    const rawHtmlText = read(path.join(staticDir, 'index.html'));
    const modernCssText = read(path.join(staticDir, 'modern_ui.css'));
    check('Stage C: CSS/HTML unification removes duplicate dashboard rules and inline style/script blocks', () => {
        assert(!modernCssText.includes('--panel-bg:'), 'modern_ui.css should not define --panel-bg');
        assert(!modernCssText.includes('--text-secondary:'), 'modern_ui.css should not define --text-secondary');
        assert(!modernCssText.includes('.dashboard-grid'), 'modern_ui.css still contains dead .dashboard-grid');
        assert(!modernCssText.includes('.modern-table'), 'modern_ui.css still contains dead .modern-table');
        assert(!/<style\b/i.test(rawHtmlText), 'index.html should contain no inline <style> blocks');
        assert(!/<script(?![^>]*\bsrc=)[^>]*>[^<\s]/i.test(rawHtmlText), 'index.html should contain no inline <script> body');
    });

    const filterInput = window.document.getElementById('table-filter-input');
    const filterClearBtn = window.document.getElementById('table-filter-clear');
    const getRenderedSymbols = () => [...window.document.querySelectorAll('#data-table tbody tr')]
        .filter((r) => !r.matches('tr[data-section-row]'))
        .map((r) => (r.querySelector('.ticker-symbol') || r.cells[0]).textContent.trim());
    filterInput.value = 'PLTR';
    filterInput.dispatchEvent(new window.Event('input', { bubbles: true }));
    const filteredSyms = getRenderedSymbols();
    filterClearBtn.click();
    const restoredSyms = getRenderedSymbols();
    check('Stage C: table search filter narrows rows to matching ticker and clears cleanly', () => {
        assert.deepStrictEqual(filteredSyms, ['PLTR']);
        assert.deepStrictEqual(restoredSyms, ['NVDA', 'AMD', 'PLTR', 'TSLA']);
    });

    const tickerTh = window.document.querySelector('#data-table thead th[data-sort-key="ticker"]');
    tickerTh.click(); // desc within each section
    const sortDescSyms = getRenderedSymbols();
    const sortDescAttr = tickerTh.getAttribute('aria-sort');
    tickerTh.click(); // asc within each section
    const sortAscSyms = getRenderedSymbols();
    const sortAscAttr = tickerTh.getAttribute('aria-sort');
    tickerTh.click(); // clear sort
    const sortResetAttr = tickerTh.getAttribute('aria-sort');
    check('Stage C: sortable column headers sort per-section and reset on third click', () => {
        assert.strictEqual(sortDescAttr, 'descending');
        assert.deepStrictEqual(sortDescSyms, ['NVDA', 'TSLA', 'PLTR', 'AMD']);
        assert.strictEqual(sortAscAttr, 'ascending');
        assert.deepStrictEqual(sortAscSyms, ['NVDA', 'AMD', 'PLTR', 'TSLA']);
        assert.strictEqual(sortResetAttr, null);
    });

    const densityBtn = window.document.getElementById('table-density-btn');
    const tableContainer = window.document.getElementById('main-data-table-container');
    densityBtn.click();
    const compactOn = tableContainer.classList.contains('density-compact') && densityBtn.getAttribute('aria-pressed') === 'true';
    densityBtn.click();
    const compactOff = !tableContainer.classList.contains('density-compact') && densityBtn.getAttribute('aria-pressed') === 'false';
    check('Stage C: table density button toggles compact mode cleanly', () => {
        assert.strictEqual(compactOn, true);
        assert.strictEqual(compactOff, true);
    });

    window.adjustChatSize(1);
    const dynamicStyle = window.document.getElementById('dynamic-chat-style');
    const intradayCtxBtn = window.document.getElementById('toggle-intraday-ctx-btn');
    const ctxDefaultOn = window.chatUI.includeChartsNext === true
        && intradayCtxBtn.getAttribute('aria-pressed') === 'true'
        && intradayCtxBtn.classList.contains('active')
        && window.chatUI.shouldCaptureCharts('Review my portfolio') === true;
    intradayCtxBtn.click();
    const ctxOff = window.chatUI.includeChartsNext === false
        && intradayCtxBtn.getAttribute('aria-pressed') === 'false'
        && window.localStorage.getItem('gem_chat_intraday_ctx') === '0'
        && window.chatUI.shouldCaptureCharts('Review my portfolio') === false
        && window.chatUI.shouldCaptureCharts('Review my portfolio', { includeCharts: true }) === true;
    intradayCtxBtn.click();
    const ctxOn = window.chatUI.includeChartsNext === true
        && intradayCtxBtn.getAttribute('aria-pressed') === 'true'
        && window.localStorage.getItem('gem_chat_intraday_ctx') === '1';
    check('Stage C: adjustChatSize and 1m intraday context toggle work cleanly', () => {
        assert(dynamicStyle && dynamicStyle.textContent.includes('1.05rem'), `unexpected dynamic-chat-style: ${dynamicStyle && dynamicStyle.textContent}`);
        assert.strictEqual(ctxDefaultOn, true);
        assert.strictEqual(ctxOff, true);
        assert.strictEqual(ctxOn, true);
    });

    const closeExecBtn = window.document.getElementById('close-exec-modal');
    if (closeExecBtn) closeExecBtn.click();
    window.document.body.focus();
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: '/', bubbles: true }));
    const slashFocusedFilter = window.document.activeElement === filterInput;
    const chatInputEl = window.document.getElementById('chat-input');
    chatInputEl.focus();
    chatInputEl.dispatchEvent(new window.KeyboardEvent('keydown', { key: '2', bubbles: true }));
    const viewKeyIgnoredInsideInput = !window.document.getElementById('view-today').hidden;
    chatInputEl.blur();
    window.document.body.focus();
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: '2', bubbles: true }));
    const viewKeySwitched = !window.document.getElementById('view-portfolio').hidden;
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: '1', bubbles: true }));
    const viewKeyBackToToday = !window.document.getElementById('view-today').hidden;
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'c', bubbles: true }));
    const chatOpenedViaShortcut = window.document.getElementById('chat-window').classList.contains('active');
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    const chatClosedViaEsc = !window.document.getElementById('chat-window').classList.contains('active');
    check('Stage C: keyboard shortcuts (/, 1–5 views, c, Esc) work and ignore editable inputs', () => {
        assert.strictEqual(slashFocusedFilter, true);
        assert.strictEqual(viewKeyIgnoredInsideInput, true, 'view keys must be ignored while typing');
        assert.strictEqual(viewKeySwitched, true, '"2" should open the Portfolio view');
        assert.strictEqual(viewKeyBackToToday, true, '"1" should return to Today');
        assert.strictEqual(chatOpenedViaShortcut, true);
        assert.strictEqual(chatClosedViaEsc, true);
    });
    check('Colab & Stage D: offline calibration buttons render and status hydrates cleanly', () => {
        const expBtn = window.document.getElementById('colab-export-btn');
        const impBtn = window.document.getElementById('colab-import-btn');
        const calSt = window.document.getElementById('colab-calibration-status');
        assert(expBtn && impBtn, 'Colab calibration export/import buttons missing');
        assert(calSt && calSt.textContent.includes('1 ticker priors'), `unexpected #colab-calibration-status: ${calSt && calSt.textContent}`);
    });
    const promoteBtn = window.document.querySelector('#colab-quant-scout-list .colab-scout-promote-btn[data-scout-ticker="SMCI"]');
    if (promoteBtn) {
        promoteBtn.click();
        await new Promise((r) => setTimeout(r, 80));
    }
    check('Stage M2: Colab MCP panel, job buttons, Vol Surface GEX enrichment & XSS-safe Quant Scout promotion work', () => {
        const pill = window.document.getElementById('colab-mcp-transport-status');
        const btnIds = ['colab-run-vol-surface-btn', 'colab-run-quant-scout-btn', 'colab-run-sec-nlp-btn'];
        btnIds.forEach((id) => assert(window.document.getElementById(id), `Missing ${id}`));
        assert.strictEqual(window.document.getElementById('colab-run-walk-forward-btn'), null, '#colab-run-walk-forward-btn should be removed');
        const runAllEl = window.document.getElementById('colab-run-all-btn');
        assert(runAllEl && (runAllEl.getAttribute('title') || '').includes('3'), '#colab-run-all-btn title should reference 3 tasks');
        assert(pill && pill.textContent.includes('Cloud: Setup needed'), `Unexpected pill: ${pill && pill.textContent}`);
        assert.strictEqual(pill.getAttribute('data-transport-mode'), 'stdio');
        assert((pill.getAttribute('title') || '').includes('Connection mode: stdio'), 'transport mode should move into the tooltip');

        const vsTag = window.document.querySelector('.vol-surface-tag');
        assert(vsTag && vsTag.textContent === 'V+', `Expected V+ vol-surface tag, got ${vsTag && vsTag.textContent}`);
        const badgeWithTip = window.document.querySelector('.dealer-badge[title*="VANNA_TAILWIND"]');
        assert(badgeWithTip, 'Expected GEX badge tooltip to include VANNA_TAILWIND');

        const scoutList = window.document.getElementById('colab-quant-scout-list');
        assert(scoutList && scoutList.textContent.includes('SMCI'), 'Expected SMCI in Quant Scout list');
        assert.strictEqual(scoutList.querySelectorAll('img, script').length, 0, 'XSS elements must never render in Quant Scout list');

        assert(promoteBtn, 'Missing + Watch button for SMCI');
        assert(calls.includes('POST /api/watchlist'), 'Expected POST /api/watchlist on + Watch click');
        const lastWlPost = watchlistPosts[watchlistPosts.length - 1];
        assert.deepStrictEqual(lastWlPost, ['AMD', 'SMCI']);
    });

    const useLlmToggle = window.document.getElementById('colab-sec-use-llm-toggle');
    const secUseLlmDefaultChecked = Boolean(useLlmToggle && useLlmToggle.checked);
    const secNlpBtn = window.document.getElementById('colab-run-sec-nlp-btn');
    if (useLlmToggle && secNlpBtn) {
        secNlpBtn.click();
        await new Promise((r) => setTimeout(r, 40));
    }
    const newsDigestBtn = window.document.getElementById('colab-run-news-digest-btn');
    if (newsDigestBtn) {
        newsDigestBtn.click();
        await new Promise((r) => setTimeout(r, 40));
    }
    // The SMCI promotion above adds it to the page's watchlist, but the mock server does not store the
    // POST. Resync here instead of relying on a background poll to land before the check below.
    await window.fetchWatchlist();
    await window.fetchNewsDigest();
    check('Stage 3: News & Earnings Digest in Stock Finder, Today\'s Brief, and the Research job card', () => {
        const smciRow = [...window.document.querySelectorAll('#scout-rankings-tbody tr')].find((tr) => tr.textContent.includes('SMCI'));
        const line = smciRow && smciRow.querySelector('.digest-line');
        assert(line && line.textContent.includes('Server demand lifts outlook'), 'digest summary missing from Stock Finder row');
        assert(line.querySelector('.digest-sent-pill.pos') && line.textContent.includes('+0.62'), 'positive sentiment pill missing');
        assert(!line.querySelector('img'), 'digest summary must be escaped');

        const box = window.document.getElementById('universe-catalysts');
        assert(box && !box.hidden, "Today's catalysts block should be visible");
        const ucText = box.textContent;
        assert(ucText.includes('AMD') && ucText.includes('AMD slips on downgrade'), 'watchlist name with Stage-A fallback text missing');
        assert(box.querySelector('.digest-sent-pill.neg'), 'negative sentiment pill missing');
        assert(!ucText.includes('SMCI'), 'non-held, non-watchlist names stay out of Today');

        const meta = window.document.getElementById('colab-news-digest-meta');
        assert(meta && meta.textContent.includes('gemma-4-26b'), `digest model missing: ${meta && meta.textContent}`);
        const digestBadge = window.document.getElementById('colab-status-news_digest');
        assert(digestBadge && digestBadge.textContent.includes('Fresh'), `digest freshness badge missing: ${digestBadge && digestBadge.textContent}`);
        const post = colabJobPosts.find((p) => p.path === '/api/colab/jobs/news_digest');
        assert(post, 'Run News & Earnings Digest should POST /api/colab/jobs/news_digest');
    });
    check('Stage M3: SEC NLP risk badge escapes snippets and L4 7B LLM toggle sends use_llm option', () => {
        assert.strictEqual(secUseLlmDefaultChecked, true, '#colab-sec-use-llm-toggle should be checked by default');
        const nlpBadge = window.document.querySelector('.sec-nlp-badge.risk-high');
        assert(nlpBadge && nlpBadge.textContent === 'Filing risk 72', `Unexpected SEC NLP badge: ${nlpBadge && nlpBadge.textContent}`);
        assert(nlpBadge.getAttribute('title').includes('424B5 shelf'), 'Expected escaped snippet in SEC NLP tooltip');
        const secPost = colabJobPosts.find((p) => p.path === '/api/colab/jobs/sec_nlp');
        assert(secPost && secPost.body && secPost.body.options && secPost.body.options.use_llm === true, 'Expected use_llm:true option on SEC NLP POST');
    });
    check('Suggested Rule Tweaks panel and Strategy Check UI hooks are removed cleanly', () => {
        ['colab-evidence-panel', 'colab-evidence-summary', 'colab-refresh-evidence-btn', 'colab-copy-p06-btn', 'colab-run-walk-forward-btn'].forEach((id) => {
            assert.strictEqual(window.document.getElementById(id), null, `#${id} should be removed from the DOM`);
        });
        assert.strictEqual(typeof window.fetchBacktestEvidence, 'undefined', 'fetchBacktestEvidence export should be removed');
        assert.strictEqual(typeof window.copyProtocol06Proposal, 'undefined', 'copyProtocol06Proposal export should be removed');
        assert(!calls.includes('GET /api/colab/artifacts/backtest_evidence'), 'fetchColabMcpStatus should not fetch backtest_evidence');
    });

    // UI Streamlining: Watchlist Rescan, unified Discovery tabs, unified Quant Lab tabs, slim Admin
    const wlContent = window.document.getElementById('watchlist-content');
    const scoutContent = window.document.getElementById('scout-content');
    const quantContent = window.document.getElementById('analytics-quant-content');
    const adminContent = window.document.getElementById('admin-content');
    const scoutQuantTab = scoutContent.querySelector('.sidebar-tab-btn[data-panel-tab="scout-quant"]');
    const scoutSectorTab = scoutContent.querySelector('.sidebar-tab-btn[data-panel-tab="scout-sector"]');
    const scoutQuantPane = scoutContent.querySelector('.sidebar-tab-pane[data-tab-pane="scout-quant"]');
    const scoutSectorPane = scoutContent.querySelector('.sidebar-tab-pane[data-tab-pane="scout-sector"]');
    const researchContent = window.document.getElementById('research-content');
    const viewOf = (id) => {
        const el = window.document.getElementById(id);
        const v = el && el.closest('.workspace-view');
        return v ? v.getAttribute('data-view') : null;
    };

    const discoveryDefaultOk = scoutQuantTab.classList.contains('active')
        && scoutQuantTab.getAttribute('aria-selected') === 'true'
        && !scoutQuantPane.classList.contains('hidden')
        && scoutSectorPane.classList.contains('hidden');
    scoutSectorTab.click();
    const discoverySwitchedOk = !scoutQuantTab.classList.contains('active')
        && scoutSectorTab.classList.contains('active')
        && scoutSectorTab.getAttribute('aria-selected') === 'true'
        && scoutQuantPane.classList.contains('hidden')
        && !scoutSectorPane.classList.contains('hidden');
    scoutQuantTab.click();
    const discoveryRestoredOk = scoutQuantTab.classList.contains('active')
        && !scoutQuantPane.classList.contains('hidden')
        && scoutSectorPane.classList.contains('hidden');

    check('UI Streamlining: Watchlist Rescan, Discovery tabs, workspace homes for health/research, Admin in Settings', () => {
        assert(wlContent.contains(window.document.getElementById('scan-watchlist-btn')), '#scan-watchlist-btn should live inside #watchlist-content');
        assert(!scoutContent.contains(window.document.getElementById('scan-watchlist-btn')), '#scan-watchlist-btn should not live inside #scout-content');
        assert(scoutContent.contains(window.document.getElementById('colab-run-quant-scout-btn')), '#colab-run-quant-scout-btn should live inside #scout-content');
        assert(scoutContent.contains(window.document.getElementById('colab-quant-scout-panel')), '#colab-quant-scout-panel should live inside #scout-content');
        assert(scoutContent.contains(window.document.getElementById('run-ai-scout-btn')), '#run-ai-scout-btn should live inside #scout-content');
        assert.strictEqual(discoveryDefaultOk, true, 'Discovery default tab should be scout-quant');
        assert.strictEqual(discoverySwitchedOk, true, 'Discovery tab switch to scout-sector failed');
        assert.strictEqual(discoveryRestoredOk, true, 'Discovery tab switch back to scout-quant failed');

        assert(quantContent.contains(window.document.getElementById('analytics-quant-panel')), '#analytics-quant-panel should live inside #analytics-quant-content');
        assert(researchContent.contains(window.document.getElementById('colab-run-all-btn')), '#colab-run-all-btn should live inside #research-content');
        assert(researchContent.contains(window.document.getElementById('colab-export-btn')), '#colab-export-btn should live inside #research-content');
        assert.strictEqual(viewOf('analytics-quant-panel'), 'portfolio', 'portfolio health belongs in the Portfolio view');
        assert.strictEqual(viewOf('portfolio-manager-body'), 'portfolio');
        assert.strictEqual(viewOf('watchlist-content'), 'portfolio');
        assert.strictEqual(viewOf('scout-content'), 'opportunities');
        assert.strictEqual(viewOf('alerts-rules-container'), 'alerts');
        assert.strictEqual(viewOf('colab-run-all-btn'), 'research');
        assert.strictEqual(viewOf('data-table'), 'today');

        assert(window.document.getElementById('app-settings-popover').contains(adminContent), '#admin-content should live in the Settings popover');
        assert(window.document.getElementById('app-settings-popover').contains(window.document.getElementById('open-indices-modal-btn')), 'Manage indices should live in Settings');
        assert(adminContent.contains(window.document.getElementById('clear-log-btn')), '#clear-log-btn should remain inside #admin-content');
        assert(!adminContent.contains(window.document.getElementById('colab-quant-scout-panel')), '#colab-quant-scout-panel should be removed from #admin-content');
        assert.strictEqual(window.document.getElementById('colab-evidence-panel'), null, '#colab-evidence-panel should be removed from the DOM');
        assert(!adminContent.contains(window.document.getElementById('colab-export-btn')), '#colab-export-btn should be removed from #admin-content');
    });

    const runAllBtn = window.document.getElementById('colab-run-all-btn');
    if (runAllBtn) {
        runAllBtn.click();
        await new Promise((r) => setTimeout(r, 80));
    }
    check('Package 1: Colab job feedback becomes active, Setup Guidance shows when not ready, and Run All updates progress banner', () => {
        const jobStatus = window.document.getElementById('colab-mcp-job-status');
        const scoutJobStatus = window.document.getElementById('colab-scout-job-status');
        assert(scoutJobStatus && scoutJobStatus.classList.contains('active'), 'Opportunities should show Run All feedback');
        const stepLabel = window.document.getElementById('colab-pipeline-step-label').textContent;
        assert(stepLabel && !jobStatus.textContent.includes(stepLabel), 'Research should not repeat the progress banner text');
        const setupBox = window.document.getElementById('colab-setup-guidance');
        assert(setupBox && setupBox.style.display === 'flex', '#colab-setup-guidance should be visible when MCP transport is not ready');
        assert(setupBox.textContent.includes('Install uv'), '#colab-setup-guidance should display transport setup_hint');
        const runAllPost = colabJobPosts.find((p) => p.path === '/api/colab/jobs/run_all');
        assert(runAllPost, 'Expected POST /api/colab/jobs/run_all on #colab-run-all-btn click');
        const banner = window.document.getElementById('colab-progress-banner');
        const fill = window.document.getElementById('colab-pipeline-bar-fill');
        const chips = window.document.getElementById('colab-pipeline-chips');
        assert(banner && !banner.classList.contains('hidden'), '#colab-progress-banner should show while pipeline is running');
        assert(fill && fill.style.width === '50%', `Expected 50% progress width, got ${fill && fill.style.width}`);
        assert(chips && chips.textContent.includes('Options Flow') && chips.textContent.includes('Filing Risk'), 'Pipeline chips missing expected job labels');
    });

    check('Package 2: Today\'s Brief & Suggested Next Steps synthesizes plain-English actionable items safely', () => {
        const briefCard = window.document.getElementById('action-brief-card');
        const briefList = window.document.getElementById('action-brief-list');
        const moodPill = window.document.getElementById('brief-mood-summary');
        assert(briefCard && briefList && moodPill, 'Action brief elements missing');
        assert(!moodPill.textContent.includes('Analyzing market state'), `Mood summary did not update: ${moodPill.textContent}`);
        assert(briefList.textContent.includes('SMCI'), `Expected Stock Finder top candidate SMCI in action brief, got: ${briefList.textContent}`);
        assert(briefList.querySelectorAll('.brief-action-btn').length > 0, 'Expected actionable buttons in Today\'s Brief');
        assert.strictEqual(briefList.querySelectorAll('img, script').length, 0, 'XSS elements must never render in Today\'s Brief');
    });

    const simpleBtn = window.document.getElementById('table-view-simple-btn');
    const proBtn = window.document.getElementById('table-view-pro-btn');
    const defaultSimple = tableContainer.classList.contains('view-simple') && simpleBtn.getAttribute('aria-pressed') === 'true';
    proBtn.click();
    const switchedPro = !tableContainer.classList.contains('view-simple') && proBtn.getAttribute('aria-pressed') === 'true';
    simpleBtn.click();
    const restoredSimple = tableContainer.classList.contains('view-simple') && simpleBtn.getAttribute('aria-pressed') === 'true';
    check('Package 3 & 4: Simple/Pro table toggle, plain-English signal pills, slim header & nav actions render cleanly', () => {
        assert.strictEqual(defaultSimple, true, 'Table should default to Simple view (.view-simple)');
        assert.strictEqual(switchedPro, true, 'Clicking Pro (14) should remove .view-simple');
        assert.strictEqual(restoredSimple, true, 'Clicking Simple should restore .view-simple');
        const plainPill = window.document.querySelector('#data-table tbody .signal-plain-pill');
        assert(plainPill && plainPill.textContent.trim().length > 0, 'Plain-English signal pill missing in table row');
        const verEl = window.document.querySelector('header .version');
        assert.strictEqual(verEl, null, 'Version number should be removed from header');
        const h1El = window.document.querySelector('header h1');
        assert(h1El && h1El.textContent.trim() === 'GEM Copilot', `Expected GEM Copilot heading, got ${h1El && h1El.textContent}`);
        const navActions = window.document.querySelector('.workspace-nav-wrap .workspace-nav-actions');
        assert(navActions && navActions.querySelector('#launch-chat-btn') && navActions.querySelector('#open-charts-btn') && navActions.querySelector('#app-settings-btn'),
            'Ask AI Council, Charts, and Settings should live inside .workspace-nav-actions');
    });

    mockColabPipeline = {
        state: 'failed',
        trigger: 'startup',
        started_at_utc: '2026-11-26T20:00:00Z',
        percent: 100,
        step_label: 'Cloud research finished with 3 failure(s)',
        error_summary: 'Google Colab browser session did not connect within 60s.',
        jobs: {
            vol_surface: { status: 'failed', label: 'Options Flow & Vol Surface', progress_pct: 100, error: 'Google Colab browser session did not connect within 60s.' },
        },
    };
    await window.fetchColabMcpStatus();
    const bannerEl = window.document.getElementById('colab-progress-banner');
    const errDetailEl = window.document.getElementById('colab-pipeline-error-detail');
    const retryBannerBtn = window.document.getElementById('colab-banner-retry-btn');
    const dismissBannerBtn = window.document.getElementById('colab-banner-dismiss-btn');
    const errBannerRendered = bannerEl.classList.contains('is-failed')
        && !bannerEl.classList.contains('hidden')
        && retryBannerBtn.style.display === 'inline-block'
        && errDetailEl.style.display === 'block'
        && errDetailEl.textContent.includes('Google Colab browser session did not connect');
    check('Cloud jobs: long Colab errors are shortened, with the full text on hover', () => {
        const box = '│'.repeat(3);
        const raw = `Colab CLI execution failed: ${box} 239 ${box} ColabRequestError: Failed to issue request POST https://colab.research.google.com/tun/m/assign?accelerator=L4: Service Unavailable`;
        const show = (error) => {
            window.renderColabProgressAndSetup({ transport: { ready: true }, pipeline: { ...mockColabPipeline, error_summary: error } });
            return errDetailEl.textContent;
        };
        assert.strictEqual(show(raw), 'Google Colab is unavailable right now. Try again in a few minutes.');
        assert.strictEqual(errDetailEl.title, raw);
        assert.strictEqual(show(`Colab CLI execution failed: ${box} 503 ${box} RuntimeError: kernel died`), 'The cloud job failed: kernel died');
        assert(/sign in again/.test(show("Colab CLI execution failed: 401 Run 'colab sessions' in your terminal to refresh Google Colab CLI authorization.")));
        assert.strictEqual(show(mockColabPipeline.error_summary), mockColabPipeline.error_summary, 'short messages are unchanged');
    });
    const failedPill = window.document.getElementById('colab-status-vol_surface');
    const failedPillText = failedPill.textContent;
    const failedPillTitle = failedPill.title;
    const freshJob = (ageHours) => ({ vol_surface: { loaded: true, item_count: 3, freshness: { fresh: true, age_hours: ageHours } } });
    const hoursSinceRun = (Date.now() - Date.parse(mockColabPipeline.started_at_utc)) / 3600000;
    window.renderColabCardBadges(freshJob(hoursSinceRun + 1));
    const olderResultPill = failedPill.textContent;
    window.renderColabCardBadges(freshJob(hoursSinceRun - 1));
    const newerResultPill = failedPill.textContent;
    check('Cloud jobs: a card shows its failed run until a newer result is saved', () => {
        assert.strictEqual(failedPillText, 'Failed');
        assert(failedPillTitle.includes('did not connect'), failedPillTitle);
        assert.strictEqual(olderResultPill, 'Failed');
        assert(newerResultPill.startsWith('Fresh'), newerResultPill);
    });
    window.setWorkspaceView('research');
    const bannerInSlot = window.document.getElementById('colab-progress-slot').contains(bannerEl);
    window.setWorkspaceView('today');
    const bannerBackHome = bannerEl.nextElementSibling && bannerEl.nextElementSibling.id === 'daily-review-banner';
    check('Cloud jobs: the progress banner sits inside Cloud research on Research and above the page elsewhere', () => {
        assert(bannerInSlot, 'banner moves into #colab-progress-slot');
        assert(bannerBackHome, 'banner returns above the workspace views');
    });
    dismissBannerBtn.click();
    const dismissedBannerOk = bannerEl.classList.contains('hidden');
    check('Colab Failure Banner: surfaces root-cause error, Retry button, and dismiss button', () => {
        assert.strictEqual(errBannerRendered, true, 'Expected failed state banner, retry button, and error detail');
        assert.strictEqual(dismissedBannerOk, true, 'Dismiss button should hide #colab-progress-banner');
    });

    const connectUrl = 'https://colab.research.google.com/notebooks/empty.ipynb#mcpProxyToken=abc&mcpProxyPort=51277';
    mockColabPipeline = {
        state: 'running',
        trigger: 'manual',
        started_at_utc: '2026-11-26T20:10:00Z',
        percent: 25,
        step_label: "Click 'Open Google Colab to Connect' in the banner",
        connect_url: connectUrl,
        jobs: {
            vol_surface: { status: 'running', label: 'Options Flow & Vol Surface', progress_pct: 25 },
        },
    };
    await window.fetchColabMcpStatus();
    const connectLink = window.document.getElementById('colab-connect-link');
    const safeLinkShown = connectLink && connectLink.style.display === 'inline-block' && connectLink.getAttribute('href') === connectUrl;

    mockColabPipeline = {
        ...mockColabPipeline,
        started_at_utc: '2026-11-26T20:11:00Z',
        connect_url: 'javascript:alert(1)',
    };
    await window.fetchColabMcpStatus();
    const badLinkBlocked = connectLink && connectLink.style.display === 'none' && connectLink.getAttribute('href') === '#';
    mockColabPipeline = { state: 'idle', percent: 0, step_label: 'Idle', jobs: {} };
    await window.fetchColabMcpStatus();
    check('Colab Connect Link: surfaces safe colab.research.google.com URL and blocks unsafe URLs', () => {
        assert.strictEqual(safeLinkShown, true, 'Expected #colab-connect-link visible with safe Colab URL');
        assert.strictEqual(badLinkBlocked, true, 'Unsafe javascript: URL must remain hidden and reset to #');
    });

    mockColabPipeline = {
        state: 'partial',
        trigger: 'manual',
        started_at_utc: '2026-11-26T20:15:00Z',
        percent: 100,
        step_label: 'Completed with 1 issue(s) across 4 steps',
        error_summary: 'Simulated step failure',
        jobs: {
            vol_surface: { status: 'succeeded', label: 'Options Flow & Vol Surface', progress_pct: 100 },
            quant_scout: { status: 'failed', label: 'Stock Finder (500+)', progress_pct: 100, error: 'Simulated step failure' },
        },
    };
    await window.fetchColabMcpStatus();
    const partialRetryLabelOk = retryBannerBtn && retryBannerBtn.textContent === '↻ Retry Failed';
    colabJobPosts.length = 0;
    retryBannerBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    const retrySentFailedOnly = colabJobPosts.some((p) => p.path === '/api/colab/jobs/run_all' && p.body && p.body.retry_failed_only === true);
    check('Colab Partial Retry: Retry button relabels and sends retry_failed_only=true', () => {
        assert.strictEqual(partialRetryLabelOk, true, 'Expected Retry Failed label on partial pipeline state');
        assert.strictEqual(retrySentFailedOnly, true, 'Expected Retry button to send retry_failed_only=true');
    });

    const viewOpp = window.document.getElementById('view-opportunities');
    const scoutModalTbody = window.document.getElementById('scout-rankings-tbody');
    const scoutModalSectorSel = window.document.getElementById('scout-modal-sector-filter');
    const scoutModalLimitSel = window.document.getElementById('scout-modal-limit-select');

    window.openScoutRankingsModal();
    const inlineOpenedAll = !window.document.getElementById('scout-rankings-modal-overlay')
        && viewOpp && !viewOpp.hidden && viewOpp.contains(scoutModalTbody)
        && scoutModalTbody.querySelectorAll('tr[data-scout-rank-row]').length === 2
        && scoutModalTbody.querySelectorAll('.scout-ticker-row .colab-scout-promote-btn').length === 2
        && scoutModalTbody.innerHTML.includes('SMCI')
        && scoutModalTbody.innerHTML.includes('REGN')
        && scoutModalTbody.innerHTML.includes('#1')
        && !scoutModalTbody.innerHTML.includes('<script>evil()</script>');

    const regnWatchBtn = scoutModalTbody.querySelector('.scout-ticker-row .colab-scout-promote-btn[data-scout-ticker="REGN"]');
    if (regnWatchBtn) regnWatchBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    const regnMarkedWatched = Boolean(
        scoutModalTbody.querySelector('.scout-ticker-row .colab-scout-promote-btn.is-watched[data-scout-ticker="REGN"]')
    );

    scoutModalSectorSel.value = 'Biotech';
    scoutModalSectorSel.dispatchEvent(new window.Event('change', { bubbles: true }));
    const filteredToBiotech = scoutModalTbody.querySelectorAll('tr[data-scout-rank-row]').length === 1
        && scoutModalTbody.innerHTML.includes('REGN')
        && !scoutModalTbody.innerHTML.includes('SMCI');

    scoutModalSectorSel.value = 'ALL';
    scoutModalLimitSel.value = '10';
    scoutModalSectorSel.dispatchEvent(new window.Event('change', { bubbles: true }));
    const resetSectorOk = scoutModalTbody.querySelectorAll('tr[data-scout-rank-row]').length === 2;
    window.setWorkspaceView('today');

    check('Inline Opportunities Table: renders inside Opportunities view with inline Watch toggle, sector filter, and limit control', () => {
        assert.strictEqual(inlineOpenedAll, true, 'Expected inline Opportunities table inside #view-opportunities without a modal');
        assert.strictEqual(regnMarkedWatched, true, 'Clicking + Watch beside REGN should mark it ✓ Watching (.is-watched)');
        assert.strictEqual(filteredToBiotech, true, 'Expected Biotech sector filter to isolate REGN');
        assert.strictEqual(resetSectorOk, true, 'Expected ALL sector filter to restore both candidates');
    });

    const origQuantFetch = window.fetch;
    let analyticsPhase = 0;
    window.fetch = async (url, opts = {}) => {
        const pathOnly = String(url).split('?')[0];
        if (pathOnly === '/api/analytics') {
            analyticsPhase += 1;
            const body = analyticsPhase === 1
                ? {
                    regime: { volatility_state: 'BEAR_VOLATILE', strategy_permissibility: {} },
                    global_vetoes: [],
                    positions: [{ ticker: 'UMAC', price: null, tranches: {}, triggered_mandates: [] }],
                    watchlist_signals: [],
                }
                : {
                    regime: { volatility_state: 'BEAR_VOLATILE', strategy_permissibility: {} },
                    global_vetoes: [],
                    positions: [{ ticker: 'UMAC', price: 9.52, sweep_limit_usd: 9.47, tranches: { '25pct': { sell_shares: 465 }, '50pct': { sell_shares: 930 } }, triggered_mandates: [] }],
                    watchlist_signals: [],
                };
            return { ok: true, status: 200, json: async () => body };
        }
        if (pathOnly === '/api/data') {
            const baseData = JSON.parse(JSON.stringify(API['/api/data']));
            baseData.timestamp = '2026-11-27T10:35:00-05:00';
            baseData.tickers = [
                { ticker: 'UMAC', price: 9.52, price_validity: 'VALID', freshness: 'CURRENT', regular_close: 9.07, fib_forecast: {} },
                ...(baseData.tickers || []),
            ];
            return { ok: true, status: 200, json: async () => baseData };
        }
        return origQuantFetch(url, opts);
    };
    await window.eval('fetchAnalyticsAndBacktest()');
    const quantPanelEl = window.document.getElementById('analytics-quant-panel');
    const showedAwaitingInitially = Boolean(quantPanelEl && quantPanelEl.textContent.includes('awaiting live price'));
    await window.eval('pollData()');
    await new Promise((r) => setTimeout(r, 80));
    const clearedAwaitingAfterPoll = Boolean(
        quantPanelEl
        && !quantPanelEl.textContent.includes('awaiting live price')
        && quantPanelEl.textContent.includes('465sh')
        && quantPanelEl.textContent.includes('$9.47')
    );
    window.fetch = origQuantFetch;
    check('Quant Analytics auto-resync: pollData updates UMAC awaiting live price once /api/data receives VALID quote', () => {
        assert.strictEqual(showedAwaitingInitially, true, 'Expected initial unpriced /api/analytics to show awaiting live price');
        assert.strictEqual(clearedAwaitingAfterPoll, true, 'Expected pollData() with live UMAC quote to re-fetch /api/analytics and render 465sh / $9.47');
    });

    const sentProvSel = window.document.getElementById('sentinel-provider-select');
    const hasDeterministicOpt = Boolean(sentProvSel && [...sentProvSel.options].some((o) => o.value === 'deterministic'));
    window.renderSentinelStatus({
        enabled: true,
        provider: 'deterministic',
        interval_sec: 60,
        peak_predictor_enabled: true,
        api_key_configured: false,
        last_run: { status: 'OK', provider_used: 'deterministic', model_used: 'local-rules-v1', armed_count: 5 },
    });
    const sentMetaTxt = (window.document.getElementById('sentinel-status-text') || {}).textContent || '';
    check('Sentinel Deterministic mode: exposes deterministic option and renders 0-LLM status without key warning', () => {
        assert.strictEqual(hasDeterministicOpt, true, 'Expected #sentinel-provider-select to include deterministic option');
        assert.strictEqual(sentMetaTxt.includes('Local Deterministic') && sentMetaTxt.includes('5 armed'), true, `Unexpected status text: ${sentMetaTxt}`);
        assert.strictEqual(sentMetaTxt.includes('GEMINI_API_KEY'), false, 'Deterministic mode must never show missing API key error');
    });

    // ── UX Stage 1: data honesty, colspan, chat persistence, Esc on Execution Ticket ──
    const s1State = JSON.parse(JSON.stringify(API['/api/data']));
    // Backend emits net_gex_total: 0.0 when it has no GEX data for a ticker.
    s1State.tickers.find((t) => t.ticker === 'PLTR').net_gex_total = 0.0;
    s1State.local_storage_state.mutable_state.portfolio_snapshot = [
        { ticker: 'NVDA', shares: 10, wac: 100 },
        { ticker: 'ZZZ', shares: 5, wac: 42 }, // held but never scanned, no quote
    ];
    window.renderTable(s1State.tickers, s1State);
    const s1Rows = [...window.document.querySelectorAll('#data-table tbody tr')];
    const s1SymOf = (r) => (r.querySelector('.ticker-symbol') || r.cells[0]).textContent.trim();
    const zzz = s1Rows.find((r) => !r.matches('tr[data-section-row]') && s1SymOf(r) === 'ZZZ');
    const amdRow = s1Rows.find((r) => !r.matches('tr[data-section-row]') && s1SymOf(r) === 'AMD');
    check('Stage 1: unscanned held row shows — instead of fabricated 0 / 50.0 / EUR WAC as USD', () => {
        assert(zzz, 'held-but-unscanned ZZZ row missing');
        const cellTxt = (i) => zzz.cells[i].textContent.trim();
        assert.strictEqual(cellTxt(1), '—', `Price should be —, got ${cellTxt(1)}`);
        assert.strictEqual(cellTxt(2), '—', `Day % should be —, got ${cellTxt(2)}`);
        assert.strictEqual(cellTxt(4), '—', `Volume should be —, got ${cellTxt(4)}`);
        assert.strictEqual(cellTxt(7), '—', `RSI should be —, got ${cellTxt(7)}`);
        assert.strictEqual(cellTxt(8), '—', `VWAP should be —, got ${cellTxt(8)}`);
        assert.strictEqual(cellTxt(12), '—', `Dealer GEX should be —, got ${cellTxt(12)}`);
        assert(!zzz.textContent.includes('42.00'), 'EUR WAC leaked into a USD column');
        assert(!zzz.textContent.includes('50.0'), 'fabricated neutral RSI 50.0 rendered');
        assert(zzz.textContent.includes('Pending live quote'), 'missing pending-quote note');
        assert.strictEqual(zzz.querySelector('.score-col .signal-plain-pill').textContent.trim(), 'Pending', 'an unscored row must not show a score');
        assert(amdRow && amdRow.cells[12].textContent.trim() === '—', 'scanned row without GEX must not show 0.000');
        const pltrRow = s1Rows.find((r) => !r.matches('tr[data-section-row]') && s1SymOf(r) === 'PLTR');
        assert(pltrRow && pltrRow.cells[12].textContent.trim() === '—', `backend 0.0 GEX placeholder must render —, got ${pltrRow && pltrRow.cells[12].textContent.trim()}`);
    });

    const s1SimpleBtn = window.document.getElementById('table-view-simple-btn');
    const s1ProBtn = window.document.getElementById('table-view-pro-btn');
    const spanOf = () => [...window.document.querySelectorAll('#data-table tbody tr[data-section-row] td')].map((td) => td.getAttribute('colspan'));
    if (s1SimpleBtn) s1SimpleBtn.click();
    const simpleSpans = spanOf();
    if (s1ProBtn) s1ProBtn.click();
    const proSpans = spanOf();
    if (s1SimpleBtn) s1SimpleBtn.click();
    check('Stage 1: section-row colspan matches visible columns (6 Simple / 14 Pro)', () => {
        assert(simpleSpans.length > 0, 'no section rows rendered');
        assert(simpleSpans.every((s) => s === '6'), `Simple spans: ${simpleSpans}`);
        assert(proSpans.every((s) => s === '14'), `Pro spans: ${proSpans}`);
    });

    window.renderPortfolio({
        portfolio: [{ ticker: 'NVDA', shares: 10, wac: 100.0 }, { ticker: 'ZZZ', shares: 5, wac: 42.0 }],
        unallocated_cash_eur: 1000.0, eurusd_rate: 1.0977,
    });
    const s1TotalUsd = window.document.getElementById('total-val-usd');
    check('Stage 1: portfolio USD total excludes unpriced holdings instead of adding EUR WAC', () => {
        // 1000 EUR * 1.0977 + 10 * 120.50 = 2302.70 -> $2,303 (adding 5 * 42 EUR WAC would give $2,513)
        assert(s1TotalUsd && s1TotalUsd.textContent.includes('$2,303'), `unexpected total: ${s1TotalUsd && s1TotalUsd.textContent}`);
        assert(s1TotalUsd.textContent.includes('*'), 'unpriced marker missing');
        assert((s1TotalUsd.getAttribute('title') || '').includes('Excludes 1 holding'), 'unpriced tooltip missing');
    });
    window.renderPortfolio(API['/api/basket']);

    const s1CashInput = window.document.getElementById('cash-input-eur');
    const s1CashUsd = window.document.getElementById('cash-val-usd');
    const savedCash = s1CashInput ? s1CashInput.value : '';
    const savedCashUsd = s1CashUsd ? s1CashUsd.textContent : '';
    if (s1CashInput) s1CashInput.value = '';
    if (s1CashUsd) s1CashUsd.textContent = '—';
    window.renderPortfolioCommandStrip({ positions: [], global_vetoes: [] });
    const s1CmdCash = (window.document.getElementById('cmd-cash-val') || {}).textContent || '';
    if (s1CashInput) s1CashInput.value = savedCash;
    if (s1CashUsd) s1CashUsd.textContent = savedCashUsd;
    check('Stage 1: Command Strip cash shows — (not €0.00) before cash hydrates', () => {
        assert.strictEqual(s1CmdCash.trim(), '—', `got ${s1CmdCash}`);
    });

    // Equity must match the Portfolio TOTAL row (positions + cash), not positions only.
    const savedRate = window.eval('currentEurUsdRate');
    window.eval('currentEurUsdRate = 1.1');
    if (s1CashInput) s1CashInput.value = '1000';
    window.renderPortfolioCommandStrip({
        positions: [{ ticker: 'NVDA', shares: 10, market_value_usd: 2200, market_value_eur: 2000 }],
        global_vetoes: [],
    });
    const s1EqWithCash = window.document.getElementById('cmd-equity-val');
    const s1EqWithCashText = s1EqWithCash ? s1EqWithCash.textContent.trim() : '';
    if (s1CashInput) s1CashInput.value = '';
    window.renderPortfolioCommandStrip({
        positions: [{ ticker: 'NVDA', shares: 10, market_value_usd: 2200, market_value_eur: 2000 }],
        global_vetoes: [],
    });
    const s1EqNoCashText = s1EqWithCash ? s1EqWithCash.textContent.trim() : '';
    const s1EqNoCashTitle = s1EqWithCash ? s1EqWithCash.title : '';
    // Typing in the cash box updates EQUITY immediately (no analytics refresh needed).
    const savedAnalytics = window.eval('_lastQuantAnalytics');
    window.__savedAnalytics = savedAnalytics;
    window.eval("_lastQuantAnalytics = { positions: [{ ticker: 'NVDA', shares: 10, market_value_usd: 2200, market_value_eur: 2000 }], global_vetoes: [] }");
    if (s1CashInput) {
        s1CashInput.value = '500';
        s1CashInput.dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1EqLiveText = s1EqWithCash ? s1EqWithCash.textContent.trim() : '';
    const s1CashLiveText = (window.document.getElementById('cmd-cash-val') || {}).textContent || '';
    if (s1CashInput) s1CashInput.value = savedCash;
    window.eval(`currentEurUsdRate = ${JSON.stringify(savedRate)}`);
    window.eval('_lastQuantAnalytics = window.__savedAnalytics; delete window.__savedAnalytics;');
    check('Command Strip equity and cash update live while typing in the cash box', () => {
        assert.strictEqual(s1EqLiveText, '$2,750 (€2,500)', `got ${s1EqLiveText}`);
        assert(s1CashLiveText.includes('€500.00'), `got ${s1CashLiveText}`);
    });

    // Typing a new share count rescales that holding's P&L / value from the server's per-share figures.
    window.eval(`window.__savedAnalytics = _lastQuantAnalytics; _lastQuantAnalytics = { positions: [
        { ticker: 'NVDA', shares: 10, market_value_usd: 1200, market_value_eur: 1100, unrealized_pnl_usd: 100, cost_basis_usd: 1100 },
    ], global_vetoes: [] }`);
    const s1NvdaShares = window.document.querySelector('#portfolio-manager-body tr.portfolio-item-row [data-key="shares"]');
    const savedShares = s1NvdaShares ? s1NvdaShares.value : '';
    if (s1CashInput) s1CashInput.value = '';
    if (s1NvdaShares) {
        s1NvdaShares.value = '20';
        s1NvdaShares.dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1PnlEl = window.document.getElementById('cmd-pnl-val');
    const s1PnlLiveText = s1PnlEl ? s1PnlEl.textContent.trim() : '';
    const s1PnlLiveTitle = s1PnlEl ? s1PnlEl.title : '';
    const s1EqSharesText = s1EqWithCash ? s1EqWithCash.textContent.trim() : '';
    // Positions cells: Ticker, Shares, Price, Avg cost, Value, Today, P&L, Weight. A cell's main
    // figure is in .pos-main when the other currency sits on a second line.
    const posText = (c) => ((c.querySelector('.pos-main') || c).textContent || '').trim();
    const s1PosRow = () => window.document.querySelector('#portfolio-positions-body tr');
    const s1RowEdited = s1PosRow();
    const s1RowEditedCells = s1RowEdited ? Array.from(s1RowEdited.cells).map(posText) : [];
    const s1RowEditedUnsaved = Boolean(s1RowEdited && s1RowEdited.classList.contains('positions-row-unsaved'));
    if (s1NvdaShares) {
        s1NvdaShares.value = savedShares;
        s1NvdaShares.dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1PnlBackText = s1PnlEl ? s1PnlEl.textContent.trim() : '';
    const s1RowBack = s1PosRow();
    const s1RowBackShares = s1RowBack && s1RowBack.cells[1] ? s1RowBack.cells[1].textContent.trim() : '';
    const s1RowBackUnsaved = Boolean(s1RowBack && s1RowBack.classList.contains('positions-row-unsaved'));

    // Typing a new WAC recomputes cost = shares × WAC(EUR) × live EUR/USD, and P&L = value − cost.
    const s1NvdaWac = window.document.querySelector('#portfolio-manager-body tr.portfolio-item-row [data-key="wac"]');
    const savedWac = s1NvdaWac ? s1NvdaWac.value : '';
    const savedRateWac = window.eval('currentEurUsdRate');
    window.eval('currentEurUsdRate = 1.1');
    if (s1NvdaWac) {
        s1NvdaWac.value = '50';
        s1NvdaWac.dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1PnlWacText = s1PnlEl ? s1PnlEl.textContent.trim() : '';
    const s1PnlWacTitle = s1PnlEl ? s1PnlEl.title : '';
    const s1EqWacText = s1EqWithCash ? s1EqWithCash.textContent.trim() : '';
    const s1WacRowCells = () => {
        const r = window.document.querySelector('#portfolio-positions-body tr');
        return r ? Array.from(r.cells).map(posText) : [];
    };
    const s1WacRowFx = s1WacRowCells();
    // No EUR/USD rate at all (no live rate, no server wac_usd): € cost still follows the edit,
    // while P&L shows — instead of a figure based on the old WAC.
    window.eval('currentEurUsdRate = null');
    if (s1NvdaWac) s1NvdaWac.dispatchEvent(new window.Event('input', { bubbles: true }));
    const s1WacRowNoFx = s1WacRowCells();
    window.eval('currentEurUsdRate = 1.1');
    if (s1NvdaWac) {
        s1NvdaWac.value = savedWac;
        s1NvdaWac.dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1PnlWacBackText = s1PnlEl ? s1PnlEl.textContent.trim() : '';
    const s1PnlWacBackTitle = s1PnlEl ? s1PnlEl.title : '';
    const s1WacRowBack = s1WacRowCells();
    window.eval(`currentEurUsdRate = ${JSON.stringify(savedRateWac)}`);
    if (s1CashInput) s1CashInput.value = savedCash;
    window.eval('_lastQuantAnalytics = window.__savedAnalytics; delete window.__savedAnalytics;');
    check('Command Strip P&L and equity update live while editing share counts', () => {
        assert(s1NvdaShares, 'NVDA shares input missing from Edit Holdings panel');
        assert.strictEqual(s1PnlLiveText, '▲ +$200 (+9.1%)', `got ${s1PnlLiveText}`);
        assert(s1PnlLiveTitle.includes('unsaved holdings edits'), `missing unsaved note: ${s1PnlLiveTitle}`);
        assert.strictEqual(s1EqSharesText, '$2,400 (€2,200)', `got ${s1EqSharesText}`);
        assert.strictEqual(s1PnlBackText, '▲ +$100 (+9.1%)', `revert not reflected: ${s1PnlBackText}`);
    });
    check('Positions table updates live while editing share counts and tags the row unsaved', () => {
        assert(s1RowEditedCells.length >= 7, `positions row missing: ${JSON.stringify(s1RowEditedCells)}`);
        assert(s1RowEditedCells[0].startsWith('NVDA') && s1RowEditedCells[0].includes('unsaved'), `ticker cell: ${s1RowEditedCells[0]}`);
        assert.strictEqual(s1RowEditedCells[1], '20', `shares: ${s1RowEditedCells[1]}`);
        assert.strictEqual(s1RowEditedCells[4], '$2,400.00', `value: ${s1RowEditedCells[4]}`);
        assert.strictEqual(s1RowEditedCells[6], '▲ +$200.00 (+9.1%)', `P&L: ${s1RowEditedCells[6]}`);
        assert(s1RowEditedUnsaved, 'edited row not marked unsaved');
        assert.strictEqual(s1RowBackShares, '10', `revert shares: ${s1RowBackShares}`);
        assert(!s1RowBackUnsaved, 'reverted row still marked unsaved');
    });

    // Tickers added in Edit Holdings but not yet analysed by the server appear as estimated "new" rows.
    window.eval(`window.__savedAnalytics = _lastQuantAnalytics;
        window.__savedRateNew = currentEurUsdRate;
        currentEurUsdRate = 1.1;
        _lastQuantAnalytics = { positions: [
            { ticker: 'NVDA', shares: 10, market_value_usd: 1200, market_value_eur: 1100, unrealized_pnl_usd: 100, cost_basis_usd: 1100 },
        ], global_vetoes: [] };
        latestTickersMap['ZZZT'] = { price: 50 };`);
    window.renderPortfolio({
        portfolio: [
            { ticker: 'NVDA', shares: 10, wac: 100 },
            { ticker: 'ZZZT', shares: 4, wac: 40, _draft: true },
            { ticker: 'ZZZU', shares: 2, wac: 0, _draft: true },
        ],
        unallocated_cash_eur: 1000,
        eurusd_rate: 1.1,
        _hasDraft: true,
    });
    window.updatePortfolioTotals();
    const s1NewRows = Array.from(window.document.querySelectorAll('#portfolio-positions-body tr'))
        .map((r) => ({ cells: Array.from(r.cells).map(posText), unsaved: r.classList.contains('positions-row-unsaved') }));
    // Before any analytics snapshot exists, editor holdings must not be shown as "new".
    window.eval('_lastQuantAnalytics = null;');
    window.updatePortfolioTotals();
    const s1NoSnapshotText = (window.document.getElementById('portfolio-positions-body') || {}).textContent || '';
    window.eval(`delete latestTickersMap['ZZZT'];
        currentEurUsdRate = window.__savedRateNew; delete window.__savedRateNew;
        _lastQuantAnalytics = window.__savedAnalytics; delete window.__savedAnalytics;`);
    window.renderPortfolio(API['/api/basket']);
    window.updatePortfolioTotals();
    check('Positions table shows newly added tickers live as estimated "new" rows', () => {
        assert.strictEqual(s1NewRows.length, 3, `rows: ${JSON.stringify(s1NewRows)}`);
        const [nvda, zzzt, zzzu] = s1NewRows;
        assert(nvda.cells[0] === 'NVDA' && !nvda.unsaved, `saved NVDA row changed: ${JSON.stringify(nvda)}`);
        // ZZZT: value 4 × $50 = $200; cost 4 × €40 × 1.1 = $176; P&L +$24 (+13.6%)
        assert(zzzt.cells[0].startsWith('ZZZT') && zzzt.cells[0].includes('new') && zzzt.unsaved, `ZZZT ticker cell: ${JSON.stringify(zzzt)}`);
        assert.strictEqual(zzzt.cells[1], '4');
        assert.strictEqual(zzzt.cells[4], '$200.00', `ZZZT value: ${zzzt.cells[4]}`);
        assert.strictEqual(zzzt.cells[6], '▲ +$24.00 (+13.6%)', `ZZZT P&L: ${zzzt.cells[6]}`);
        // ZZZU: no live quote and no WAC — shown, but never valued.
        assert(zzzu.cells[0].startsWith('ZZZU') && zzzu.unsaved, `ZZZU row: ${JSON.stringify(zzzu)}`);
        assert.strictEqual(zzzu.cells[4], '—', `ZZZU value must be — : ${zzzu.cells[4]}`);
        assert.strictEqual(zzzu.cells[6], '—', `ZZZU P&L must be — : ${zzzu.cells[6]}`);
        assert(!s1NoSnapshotText.includes('new') && !s1NoSnapshotText.includes('ZZZT'), `rows synthesized before analytics loaded: ${s1NoSnapshotText}`);
    });

    // Holdings deleted with × vanish from the positions table (and EQUITY) before the server confirms.
    const s1DelTickers = () => Array.from(window.document.querySelectorAll('#portfolio-positions-body tr'))
        .map((r) => ((r.cells[0] && r.cells[0].textContent) || '').trim());
    const s1DelEq = () => ((window.document.getElementById('cmd-equity-val') || {}).textContent || '').trim();
    const s1DelPlans = () => Array.from(window.document.querySelectorAll('#cmd-strip-actions .cmd-plan-btn'))
        .map((b) => b.textContent.trim());
    // Copy into a Node-realm array so deepStrictEqual compares contents, not jsdom's Array prototype.
    const s1DelPending = () => Array.from(window.eval('Array.from(pendingDeletedHoldings)'));
    const s1DelServer = `[
        { ticker: 'NVDA', shares: 10, market_value_usd: 1200, market_value_eur: 1100, unrealized_pnl_usd: 100, cost_basis_usd: 1100 },
        { ticker: 'AAPL', shares: 5, market_value_usd: 1000, market_value_eur: 900, unrealized_pnl_usd: 50, cost_basis_usd: 950 },
    ]`;
    window.eval(`window.__savedAnalytics = _lastQuantAnalytics;
        _lastQuantAnalytics = { positions: ${s1DelServer}, global_vetoes: [] };`);
    const s1DelEditor = (withAapl) => window.renderPortfolio({
        portfolio: withAapl
            ? [{ ticker: 'NVDA', shares: 10, wac: 100 }, { ticker: 'AAPL', shares: 5, wac: 190 }]
            : [{ ticker: 'NVDA', shares: 10, wac: 100 }],
        unallocated_cash_eur: '',
    });
    s1DelEditor(true);
    const s1CashInputNow = () => window.document.getElementById('cash-input-eur');
    const s1ClearCash = () => { const el = s1CashInputNow(); if (el) el.value = ''; };
    s1ClearCash();
    window.updatePortfolioTotals();
    const s1DelBefore = s1DelTickers();
    const s1DelPlansBefore = s1DelPlans();
    const s1DelPlanNode = window.document.querySelector('#cmd-strip-actions .cmd-plan-btn');
    // A keystroke that changes nothing must not rebuild the buttons (same DOM node survives).
    window.updatePortfolioTotals();
    const s1DelPlanNodeKept = window.document.querySelector('#cmd-strip-actions .cmd-plan-btn') === s1DelPlanNode;
    // Weight column (index 7) is each row's share of the table's total value, so it follows edits.
    const s1Weights = () => Array.from(window.document.querySelectorAll('#portfolio-positions-body tr'))
        .map((r) => (r.cells[7] ? r.cells[7].textContent.trim() : ''));
    const s1WeightsBefore = s1Weights();
    const s1AaplShares = () => window.document.querySelectorAll('#portfolio-manager-body tr.portfolio-item-row [data-key="shares"]')[1];
    if (s1AaplShares()) {
        s1AaplShares().value = '10';
        s1AaplShares().dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    const s1WeightsShares = s1Weights();
    if (s1AaplShares()) {
        s1AaplShares().value = '5';
        s1AaplShares().dispatchEvent(new window.Event('input', { bubbles: true }));
    }
    // × on AAPL: deleteFromPortfolio records the ticker and re-renders the editor without it.
    window.eval("pendingDeletedHoldings.add('AAPL')");
    s1DelEditor(false);
    s1ClearCash();
    window.updatePortfolioTotals();
    const s1DelAfter = s1DelTickers();
    const s1WeightsDeleted = s1Weights();
    const s1DelEqAfter = s1DelEq();
    const s1DelPlansAfter = s1DelPlans();
    // A new, unsynced ticker gets a table row but no Plan button (needs server analytics).
    window.renderPortfolio({
        portfolio: [{ ticker: 'NVDA', shares: 10, wac: 100 }, { ticker: 'ZZZV', shares: 1, wac: 0, _draft: true }],
        unallocated_cash_eur: '',
        _hasDraft: true,
    });
    s1ClearCash();
    window.updatePortfolioTotals();
    const s1DelPlansNew = s1DelPlans();
    const s1DelTickersNew = s1DelTickers();
    // Save failed and the editor reloaded with AAPL: it comes back and the pending entry clears.
    s1DelEditor(true);
    s1ClearCash();
    window.updatePortfolioTotals();
    const s1DelRestored = s1DelTickers();
    const s1DelPlansRestored = s1DelPlans();
    const s1DelPendingRestored = s1DelPending();
    // Delete again, then the server confirms (AAPL gone from analytics): the pending entry clears.
    window.eval("pendingDeletedHoldings.add('AAPL')");
    s1DelEditor(false);
    window.eval(`_lastQuantAnalytics = { positions: ${s1DelServer}.slice(0, 1), global_vetoes: [] };`);
    s1ClearCash();
    window.updatePortfolioTotals();
    const s1DelConfirmed = s1DelTickers();
    const s1DelPendingConfirmed = s1DelPending();
    window.eval('pendingDeletedHoldings.clear(); _lastQuantAnalytics = window.__savedAnalytics; delete window.__savedAnalytics;');
    window.renderPortfolio(API['/api/basket']);
    window.updatePortfolioTotals();
    check('Positions table drops deleted holdings live; restores them if the editor brings them back', () => {
        assert.deepStrictEqual(s1DelBefore, ['NVDA', 'AAPL'], `before: ${JSON.stringify(s1DelBefore)}`);
        assert.deepStrictEqual(s1DelAfter, ['NVDA'], `after delete: ${JSON.stringify(s1DelAfter)}`);
        // Weights: 1200/2200 and 1000/2200; AAPL to 10 shares → 1200/3200 and 2000/3200; AAPL deleted → 100%.
        assert.deepStrictEqual(s1WeightsBefore, ['54.5%', '45.5%'], `weights before: ${JSON.stringify(s1WeightsBefore)}`);
        assert.deepStrictEqual(s1WeightsShares, ['37.5%', '62.5%'], `weights after share edit: ${JSON.stringify(s1WeightsShares)}`);
        assert.deepStrictEqual(s1WeightsDeleted, ['100.0%'], `weights after delete: ${JSON.stringify(s1WeightsDeleted)}`);
        assert.strictEqual(s1DelEqAfter, '$1,200 (€1,100)', `equity must drop AAPL: ${s1DelEqAfter}`);
        assert.deepStrictEqual(s1DelRestored, ['NVDA', 'AAPL'], `restored: ${JSON.stringify(s1DelRestored)}`);
        assert.deepStrictEqual(s1DelPendingRestored, [], `pending not cleared on restore: ${JSON.stringify(s1DelPendingRestored)}`);
        assert.deepStrictEqual(s1DelConfirmed, ['NVDA'], `confirmed: ${JSON.stringify(s1DelConfirmed)}`);
        assert.deepStrictEqual(s1DelPendingConfirmed, [], `pending not cleared on confirm: ${JSON.stringify(s1DelPendingConfirmed)}`);
    });
    check('Today strip omits duplicate Plan buttons (F-17) while positions table tracks live edits & deletions', () => {
        assert.deepStrictEqual(s1DelPlansBefore, [], `expected empty Command Strip actions, got: ${JSON.stringify(s1DelPlansBefore)}`);
        assert(s1DelPlanNodeKept, 'Command Strip actions stayed stable across unchanged keystrokes');
        assert.deepStrictEqual(s1DelPlansAfter, [], `expected empty Command Strip actions after delete: ${JSON.stringify(s1DelPlansAfter)}`);
        assert(s1DelTickersNew.some((t) => t.startsWith('ZZZV')), `new ticker missing from table: ${JSON.stringify(s1DelTickersNew)}`);
        assert.deepStrictEqual(s1DelPlansNew, [], `expected empty Command Strip actions for new ticker: ${JSON.stringify(s1DelPlansNew)}`);
        assert.deepStrictEqual(s1DelPlansRestored, [], `expected empty Command Strip actions on restore: ${JSON.stringify(s1DelPlansRestored)}`);
    });

    // Sync race: a routine analytics fetch that started before the save (and so lacks the new
    // ticker) is still running when savePortfolio asks for fresh analytics. The forced refresh
    // must wait for it and fetch again, so the new ticker's Plan button appears.
    const syncOld = { positions: [{ ticker: 'NVDA', shares: 10, market_value_usd: 1200, market_value_eur: 1100 }], global_vetoes: [] };
    const syncNew = { positions: [...syncOld.positions, { ticker: 'ZZZW', shares: 3, market_value_usd: 300, market_value_eur: 270 }], global_vetoes: [] };
    const syncSavedAnalytics = window.eval('_lastQuantAnalytics');
    const syncOrigFetch = window.fetch;
    let syncAnalyticsCalls = 0;
    let releaseOld = null;
    window.fetch = async (url, opts = {}) => {
        if (String(url).split('?')[0] === '/api/analytics') {
            syncAnalyticsCalls += 1;
            if (syncAnalyticsCalls === 1) {
                await new Promise((r) => { releaseOld = r; });
                return { ok: true, json: async () => syncOld };
            }
            return { ok: true, json: async () => syncNew };
        }
        return syncOrigFetch(url, opts);
    };
    let syncPlans = [];
    let syncCallsAfterRoutine = -1;
    try {
        const routine = window.refreshQuantAnalyticsLive(); // pre-save poll, hangs
        const forced = window.refreshQuantAnalyticsLive({ force: true }); // savePortfolio's call
        await window.refreshQuantAnalyticsLive(); // another routine poll: must skip, not fetch
        syncCallsAfterRoutine = syncAnalyticsCalls;
        if (releaseOld) releaseOld();
        await Promise.all([routine, forced]);
        syncPlans = Array.from(window.document.querySelectorAll('#analytics-quant-panel .quant-plan-btn')).map((b) => b.getAttribute('data-plan-ticker'));
    } finally {
        if (releaseOld) releaseOld();
        window.fetch = syncOrigFetch;
        window.__syncSaved = syncSavedAnalytics;
        window.eval('_lastQuantAnalytics = window.__syncSaved; delete window.__syncSaved;');
        window.updatePortfolioTotals();
    }
    check('Sync shows Plan buttons for newly synced tickers even if an older analytics fetch was running', () => {
        assert.strictEqual(syncCallsAfterRoutine, 1, `routine poll during an in-flight fetch must not fetch again (calls: ${syncCallsAfterRoutine})`);
        assert.strictEqual(syncAnalyticsCalls, 2, `forced refresh must fetch again after the in-flight one (calls: ${syncAnalyticsCalls})`);
        assert.deepStrictEqual(syncPlans, ['NVDA', 'ZZZW'], `quant plan buttons: ${JSON.stringify(syncPlans)}`);
    });
    check('Command Strip P&L updates live while editing WAC; equity unchanged', () => {
        assert(s1NvdaWac, 'NVDA WAC input missing from Edit Holdings panel');
        assert.strictEqual(s1NvdaWac.getAttribute('data-saved-wac'), '100', 'saved WAC not recorded on row');
        // cost = 10 × €50 × 1.1 = $550; P&L = $1200 − $550 = $650 (+118.2%)
        assert.strictEqual(s1PnlWacText, '▲ +$650 (+118.2%)', `got ${s1PnlWacText}`);
        assert(s1PnlWacTitle.includes('unsaved holdings edits'), `missing unsaved note: ${s1PnlWacTitle}`);
        assert.strictEqual(s1EqWacText, '$1,200 (€1,100)', `WAC must not change equity: ${s1EqWacText}`);
        // Restoring the saved WAC returns to the server's figure with no unsaved note.
        assert.strictEqual(s1PnlWacBackText, '▲ +$100 (+9.1%)', `revert not reflected: ${s1PnlWacBackText}`);
        assert(!s1PnlWacBackTitle.includes('unsaved'), `stale unsaved note: ${s1PnlWacBackTitle}`);
    });
    check('Positions table € cost updates live while editing WAC (with or without EUR/USD)', () => {
        assert.strictEqual(s1WacRowFx[3], '€50.00', `€ cost with FX: ${s1WacRowFx[3]}`);
        assert.strictEqual(s1WacRowFx[6], '▲ +$650.00 (+118.2%)', `P&L with FX: ${s1WacRowFx[6]}`);
        assert(s1WacRowFx[0].includes('unsaved'), `row not tagged unsaved: ${s1WacRowFx[0]}`);
        assert.strictEqual(s1WacRowNoFx[3], '€50.00', `€ cost without FX: ${s1WacRowNoFx[3]}`);
        assert.strictEqual(s1WacRowNoFx[6], '—', `P&L without FX must be — : ${s1WacRowNoFx[6]}`);
        assert.strictEqual(s1WacRowBack[3], '—', `server row has no wac field, so restored € cost shows — : ${s1WacRowBack[3]}`);
    });
    check('Command Strip equity includes cash like the Portfolio TOTAL', () => {
        assert.strictEqual(s1EqWithCashText, '$3,300 (€3,000)', `got ${s1EqWithCashText}`);
        assert.strictEqual(s1EqNoCashText, '$2,200 (€2,000)', `got ${s1EqNoCashText}`);
        assert(s1EqNoCashTitle.includes('Holdings only'), `missing holdings-only tooltip: ${s1EqNoCashTitle}`);
    });

    const chat = window.chatUI;
    const ls = window.localStorage;
    const ss = window.sessionStorage;
    const convo = [{ role: 'user', text: 'Review NVDA' }, { role: 'ai', text: 'NVDA briefing body text' }];
    ls.setItem('gemini_chat_sessions', '[]');
    ls.setItem('gem_chat_history', JSON.stringify(convo));
    ss.removeItem('gem_chat_tab_active');
    chat.loadHistory(); // new browser session
    const archivedAfterNew = JSON.parse(ls.getItem('gemini_chat_sessions') || '[]');
    const domAfterNew = chat.messages.textContent;
    ls.setItem('gem_chat_history', JSON.stringify(convo));
    chat.loadHistory(); // same-tab reload (flag now set)
    const domAfterReload = chat.messages.textContent;
    const archivedAfterReload = JSON.parse(ls.getItem('gemini_chat_sessions') || '[]');
    ss.removeItem('gem_chat_tab_active');
    ls.setItem('gem_chat_history', JSON.stringify([{ role: 'ai', text: 'Council standing by.' }]));
    chat.loadHistory(); // new session with only the standby greeting
    const archivedAfterStandby = JSON.parse(ls.getItem('gemini_chat_sessions') || '[]');
    check('Stage 1: chat restores on same-tab reload, archives + starts clean on a new session', () => {
        assert.strictEqual(archivedAfterNew.length, 1, 'new session should archive the previous conversation');
        assert.strictEqual(archivedAfterNew[0].preview, 'Review NVDA');
        assert(!domAfterNew.includes('NVDA briefing body text'), 'new session should start clean');
        assert(domAfterReload.includes('NVDA briefing body text'), 'same-tab reload should restore the conversation');
        assert.strictEqual(archivedAfterReload.length, 1, 'reload must not archive a duplicate');
        assert.strictEqual(archivedAfterStandby.length, 1, 'standby-only transcript must not be archived');
    });

    const s1Exec = window.document.getElementById('execution-plan-modal-overlay');
    const s1Chart = window.document.getElementById('chart-modal-overlay');
    s1Chart.classList.add('active');
    s1Exec.classList.add('active');
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    const execClosed = !s1Exec.classList.contains('active');
    const chartStillOpen = s1Chart.classList.contains('active');
    s1Chart.classList.remove('active');
    check('Stage 1: Escape closes the Execution Ticket only, leaving the stock details it was opened from', () => {
        assert.strictEqual(s1Exec.getAttribute('role'), 'dialog');
        assert.strictEqual(execClosed, true, 'Esc should close the Execution Ticket');
        assert.strictEqual(chartStillOpen, true, 'Esc on the ticket must not also close the stock details');
    });

    // ── UX Stage 2: table comprehension & plain-English labels ──
    const s2State = JSON.parse(JSON.stringify(API['/api/data']));
    window.renderTable(s2State.tickers, s2State);
    const s2Ths = [...window.document.querySelectorAll('#data-table thead th')];
    const s2RowOf = (sym) => [...window.document.querySelectorAll('#data-table tbody tr')]
        .find((r) => !r.matches('tr[data-section-row]') && (r.querySelector('.ticker-symbol') || r.cells[0]).textContent.trim() === sym);
    const s2Nvda = s2RowOf('NVDA');
    check('Stage 2: 14 columns preserved, Dealer (GEX) label, $ prices and ▲/▼ direction cues', () => {
        assert.strictEqual(s2Ths.length, 14, 'must keep all 14 columns');
        assert.strictEqual(window.document.querySelectorAll('#data-table thead th.num-col').length, 8);
        assert(s2Ths[12].textContent.includes('Dealer (GEX)'), `col 13 header: ${s2Ths[12].textContent}`);
        ['macd_hist', 'target_distance', 'dealer_gex'].forEach((k) => {
            assert(window.document.querySelector(`#data-table thead th[data-sort-key="${k}"]`), `${k} should be sortable`);
        });
        assert(s2Nvda, 'NVDA row missing');
        assert.strictEqual(s2Nvda.cells[1].textContent.trim(), '$120.50');
        assert(s2Nvda.cells[2].textContent.includes('▲') && s2Nvda.cells[2].textContent.includes('+1.20%'), `Day %: ${s2Nvda.cells[2].textContent}`);
        assert(s2Nvda.cells[8].textContent.includes('▲') && s2Nvda.cells[8].textContent.includes('$119.00'), `VWAP: ${s2Nvda.cells[8].textContent}`);
        assert(!s2Nvda.cells[11].textContent.includes('🎯'), 'Target cell should drop decorative emoji');
    });

    check('Stage 2: derived sort keys match what the cells display', () => {
        const sv = window._sortValueFor;
        assert.strictEqual(sv({ fib_forecast: { next_resistance: 10, distance_to_next_pct: 1.5 } }, 'target_distance'), 1.5);
        assert.strictEqual(sv({ fib_forecast: { next_resistance: 0, distance_to_next_pct: 1.5 } }, 'target_distance'), null);
        assert.strictEqual(sv({ ticker: 'X1', net_gex_total: 0.32 }, 'dealer_gex'), 0.32);
        assert.strictEqual(sv({ ticker: 'X1', net_gex_total: 0.0 }, 'dealer_gex'), null);
        assert.strictEqual(sv({ volume: 0, rvol: 1.0 }, 'rvol'), null);
        assert.strictEqual(sv({ macd_hist: -0.4 }, 'macd_hist'), -0.4);
    });

    const s2WatchPill = window.document.querySelector('.table-filter-pill[data-table-filter="watchlist"]');
    if (s2WatchPill) s2WatchPill.click();
    const s2WatchSections = [...window.document.querySelectorAll('#data-table tbody tr[data-section-row]')].map((r) => r.textContent.trim());
    const s2WatchHasHeld = Boolean(s2RowOf('NVDA'));
    const s2AllPill = window.document.querySelector('.table-filter-pill[data-table-filter="all"]');
    if (s2AllPill) s2AllPill.click();
    check('Stage 2: Watchlist filter pill shows only watchlist tickers', () => {
        assert(s2WatchPill, 'Watchlist pill missing');
        assert.deepStrictEqual(s2WatchSections, ['Strategic Watchlist']);
        assert.strictEqual(s2WatchHasHeld, false, 'held NVDA must be hidden in Watchlist filter');
    });

    const s2GuideBtn = window.document.getElementById('metric-guide-btn');
    const s2GuidePop = window.document.getElementById('metric-guide-popover');
    s2GuideBtn.click();
    const s2GuideOpened = !s2GuidePop.hidden && s2GuideBtn.getAttribute('aria-expanded') === 'true';
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    check('Stage 2: Metric guide explains GEX / rVol / VWAP / ATR % / RSI and closes on Esc', () => {
        assert.strictEqual(s2GuideOpened, true, 'guide should open on click');
        assert.strictEqual(s2GuidePop.hidden, true, 'guide should close on Esc');
        assert.strictEqual(s2GuidePop.getAttribute('popover'), 'manual', 'guide is a native popover, so the table box cannot cut it off');
        const txt = s2GuidePop.textContent;
        ['Dealer (GEX)', 'rVol', 'VWAP', 'ATR %', 'RSI', 'Signal'].forEach((k) => assert(txt.includes(k), `guide missing ${k}`));
    });

    const s2ExecBody = window.document.getElementById('exec-modal-body');
    const s2SentinelSel = window.document.getElementById('sentinel-provider-select');
    check('Stage 2: plain-English Execution Ticket, advisory note, and tucked-away engine settings', () => {
        const t = s2ExecBody.textContent;
        assert(t.includes('Protective stop at'), 'plain-English summary missing');
        assert(t.includes('Advisory plan only'), 'advisory-only note missing');
        assert(t.includes('Trailing stop protection') && t.includes('Cash balance check'), 'plain-English headings missing');
        assert(!/\b(?:ENH|MANDATE)_\d+/.test(t), 'rule IDs must not appear in the Execution Ticket');
        assert(!t.includes('Trailing Stop Audit'), 'old compliance-style heading still present');
        assert(s2SentinelSel && s2SentinelSel.closest('details.tech-settings'), 'Sentinel provider should sit inside Engine settings');
    });

    // Rule IDs are internal (LLM / rule engine). Nothing outside the AI chat transcript
    // (which is model prose) may show them — neither visible text nor tooltips.
    const ruleIdRe = /\b(?:ENH|MANDATE)_\d+/;
    const leakedText = [];
    const walker = window.document.createTreeWalker(window.document.body, 4 /* SHOW_TEXT */);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const el = n.parentElement;
        if (!el || el.closest('#chat-messages, script, style')) continue;
        if (ruleIdRe.test(n.nodeValue)) leakedText.push(`${el.tagName}#${el.id || ''}.${el.className || ''}: ${n.nodeValue.trim().slice(0, 80)}`);
    }
    const leakedTitles = [...window.document.querySelectorAll('[title]')]
        .filter((el) => !el.closest('#chat-messages') && ruleIdRe.test(el.getAttribute('title')))
        .map((el) => `${el.tagName}#${el.id || ''}: ${el.getAttribute('title').slice(0, 80)}`);
    check('Stage 2: no internal rule IDs (ENH_* / MANDATE_*) anywhere in the dashboard UI', () => {
        assert.deepStrictEqual(leakedText, [], `rule IDs in text: ${leakedText.join(' || ')}`);
        assert.deepStrictEqual(leakedTitles, [], `rule IDs in tooltips: ${leakedTitles.join(' || ')}`);
    });

    // ── UX Stage 3: workspace views, positions table, settings popover ──
    window.renderPositionsTable([
        { ticker: 'NVDA', shares: 10, wac: 100.0, price: 120.5, market_value_usd: 1205.0, unrealized_pnl_usd: 107.2, unrealized_pnl_pct: 9.76 },
        { ticker: 'ZZZ', shares: 5, wac: 42.0, price: null, market_value_usd: null, unrealized_pnl_usd: null, unrealized_pnl_pct: null },
    ]);
    const s3Rows = [...window.document.querySelectorAll('#portfolio-positions-body tr')];
    const s3Cells = (i) => [...s3Rows[i].cells].map(posText);
    const s3PortfolioBadge = window.document.getElementById('nav-badge-portfolio');
    check('Stage 3: Positions table shows shares, € cost, $ price/value, P&L and weight; unpriced rows show —', () => {
        assert.strictEqual(s3Rows.length, 2);
        const nvda = s3Cells(0);
        assert.deepStrictEqual(nvda.slice(0, 5), ['NVDA', '10', '$120.50', '€100.00', '$1,205.00']);
        assert(nvda[6].includes('▲ +$107.20') && nvda[6].includes('(+9.8%)'), `P&L cell: ${nvda[6]}`);
        assert.strictEqual(nvda[7], '100.0%', 'weight uses priced holdings only');
        const zzz = s3Cells(1);
        assert.deepStrictEqual([zzz[2], ...zzz.slice(4, 8)], ['—', '—', '—', '—', '—'], `unpriced row: ${zzz}`);
        assert.strictEqual(zzz[3], '€42.00', 'EUR cost stays labelled as EUR');
        assert(s3PortfolioBadge && !s3PortfolioBadge.hidden && s3PortfolioBadge.textContent === '2', 'Portfolio nav badge should count holdings');
    });

    // Euro lines, today's move, the totals footer and column sorting.
    const ptSavedRate = window.eval('currentEurUsdRate');
    window.eval('currentEurUsdRate = 1.1');
    const ptCash = window.document.getElementById('cash-input-eur');
    const ptCashSaved = ptCash ? ptCash.value : '';
    if (ptCash) ptCash.value = '500';
    const ptPositions = [
        { ticker: 'AAA', shares: 10, wac: 100, price: 132, market_value_usd: 1320, market_value_eur: 1200,
          unrealized_pnl_usd: 220, unrealized_pnl_pct: 20, cost_basis_usd: 1100, session_change_pct: 10 },
        { ticker: 'BBB', shares: 5, wac: 200, price: 198, market_value_usd: 990, market_value_eur: 900,
          unrealized_pnl_usd: -110, unrealized_pnl_pct: -10, cost_basis_usd: 1100, session_change_pct: -1 },
    ];
    window.eval("localStorage.removeItem('gem_positions_sort'); _posSort = null;");
    window.renderPositionsTable(ptPositions);
    const ptRow = (sym) => window.document.querySelector(`#portfolio-positions-body tr[data-ticker="${sym}"]`);
    const ptSub = (sym, i) => { const s = ptRow(sym).cells[i].querySelector('.pos-sub'); return s ? s.textContent.trim() : ''; };
    const ptAaa = [3, 4, 5, 6].map((i) => [posText(ptRow('AAA').cells[i]), ptSub('AAA', i)]);
    const ptFoot = [...window.document.querySelectorAll('#portfolio-positions-foot tr')]
        .map((tr) => [...tr.cells].map((c) => c.textContent.replace(/\s+/g, ' ').trim()).filter(Boolean).join(' | '));
    const ptOrder = () => [...window.document.querySelectorAll('#portfolio-positions-body tr[data-ticker]')].map((r) => r.dataset.ticker).join(' ');
    const ptSortBtn = (k) => window.document.querySelector(`#positions-table [data-pos-sort="${k}"]`);
    ptSortBtn('today').click();
    const ptTodayDesc = [ptOrder(), ptSortBtn('today').closest('th').getAttribute('aria-sort'), ptRow('AAA').getAttribute('draggable')];
    ptSortBtn('today').click();
    const ptTodayAsc = ptOrder();
    ptSortBtn('today').click();
    const ptOwnOrder = [ptOrder(), ptRow('AAA').getAttribute('draggable'), window.localStorage.getItem('gem_positions_sort')];
    ptSortBtn('ticker').click();
    const ptTickerFirst = window.eval('_posSort.dir');
    window.eval("localStorage.removeItem('gem_positions_sort'); _posSort = null;");
    if (ptCash) ptCash.value = ptCashSaved;
    window.eval(`currentEurUsdRate = ${JSON.stringify(ptSavedRate)}`);
    check('Positions: € lines, Today, totals with cash, and sortable headings that return to your order', () => {
        assert.deepStrictEqual(ptAaa, [
            ['€100.00', '$110.00'],              // average cost, and in $ at the holding's rate (1320 / 1200)
            ['$1,320.00', '€1,200.00'],          // value
            ['▲ +10.00%', '+$120.00'],           // today: 1320 - 1320 / 1.10
            ['▲ +$220.00 (+20.0%)', '+€200.00'], // P&L: €1200 - 10 x €100
        ]);
        assert.deepStrictEqual(ptFoot, [
            'Holdings | $2,310.00€2,100.00 | ▲ +5.00%+$110.00 | ▲ +$110.00 (+5.0%)+€100.00 | 100%',
            'Cash | $550.00€500.00',
            'Total | $2,860.00€2,600.00',
        ]);
        assert.deepStrictEqual(ptTodayDesc, ['AAA BBB', 'descending', 'false'], 'sorted rows do not drag');
        assert.strictEqual(ptTodayAsc, 'BBB AAA');
        assert.deepStrictEqual(ptOwnOrder, ['AAA BBB', 'true', 'null']);
        assert.strictEqual(ptTickerFirst, 'asc', 'Ticker sorts A to Z first');
    });

    // Drag to reorder: main table and positions share one saved order; sections never mix.
    const dragBody = window.document.getElementById('table-body') || window.document.querySelector('#data-table tbody');
    const dragOrder = (body) => [...body.querySelectorAll('tr[data-ticker]')].map((r) => r.dataset.ticker).join(' ');
    const dragRow = (body, from, to) => {
        const row = (sym) => body.querySelector(`tr[data-ticker="${sym}"]`);
        const fire = (el, type) => {
            const ev = new window.Event(type, { bubbles: true, cancelable: true });
            ev.dataTransfer = { setData() {} };
            ev.clientY = 0;
            el.dispatchEvent(ev);
        };
        fire(row(from), 'dragstart');
        fire(row(to), 'drop');
        fire(row(from), 'dragend');
    };
    const dragState = { local_storage_state: { mutable_state: {
        portfolio_snapshot: [{ ticker: 'AAA' }, { ticker: 'BBB' }, { ticker: 'CCC' }], watched_tickers: ['WWW'] } } };
    window.renderTable(['AAA', 'BBB', 'CCC', 'WWW'].map((ticker) => ({ ticker, price: 1 })), dragState);
    const dragStart = dragOrder(dragBody);
    dragRow(dragBody, 'CCC', 'AAA');
    const dragMoved = dragOrder(dragBody);
    dragRow(dragBody, 'WWW', 'AAA');
    const dragCross = dragOrder(dragBody);
    window.renderPositionsTable(['AAA', 'BBB', 'CCC'].map((ticker) => ({ ticker, shares: 1 })));
    const dragPositions = dragOrder(window.document.getElementById('portfolio-positions-body'));
    const dragHidden = window._moveTicker(['A', 'HIDDEN', 'B', 'C'], ['A', 'B', 'C'], 'C', 'A', false).join(' ');
    check('Rows drag into a shared, saved order within their own section', () => {
        assert.strictEqual(dragStart, 'AAA BBB CCC WWW');
        assert.strictEqual(dragMoved, 'CCC AAA BBB WWW');
        assert.strictEqual(dragCross, dragMoved, 'a watchlist row cannot be dropped among holdings');
        assert.strictEqual(dragPositions, 'CCC AAA BBB');
        assert.strictEqual(dragHidden, 'C HIDDEN A B', 'filtered-out tickers keep their places');
    });

    // Quick-prompt chips sit in the '+' composer popover and wrap cleanly; model selector lives in the composer.
    const qpBar = window.document.getElementById('quick-prompt-bar');
    const qpPopover = window.document.getElementById('quick-prompt-popover');
    const plusBtn = window.document.getElementById('chat-plus-btn');
    const modelSel = window.document.getElementById('model-selector');
    const inputAreaEl = window.document.querySelector('.modern-input-area');
    const chatHeaderEl = window.document.querySelector('.modern-chat-header');
    let plusToggleWorked = false;
    if (plusBtn && qpPopover) {
        const closedInitially = qpPopover.hidden === true && plusBtn.getAttribute('aria-expanded') === 'false';
        plusBtn.click();
        const openedOnClick = qpPopover.hidden === false && plusBtn.getAttribute('aria-expanded') === 'true';
        plusBtn.click();
        const closedOnSecondClick = qpPopover.hidden === true && plusBtn.getAttribute('aria-expanded') === 'false';
        plusToggleWorked = closedInitially && openedOnClick && closedOnSecondClick;
    }
    check('AI Council quick-prompt menu toggles from + and model selector lives in composer', () => {
        assert(qpPopover && qpBar && qpPopover.contains(qpBar), 'quick-prompt bar mounted inside #quick-prompt-popover');
        assert.strictEqual(plusToggleWorked, true, '+ button toggles quick-prompt popover cleanly');
        assert.strictEqual(qpBar.style.flexWrap, 'wrap', `flex-wrap: ${qpBar.style.flexWrap}`);
        assert.notStrictEqual(qpBar.style.overflowX, 'auto', 'no hidden horizontal scroller');
        const ids = [...qpBar.children].map((c) => c.id);
        for (const id of ['qp-news-scan', 'qp-analysis', 'qp-audit-portfolio', 'qp-risk', 'qp-review-log']) {
            assert(ids.includes(id), `missing chip ${id}: ${ids.join(',')}`);
        }
        assert(modelSel && inputAreaEl && inputAreaEl.contains(modelSel), '#model-selector must be inside .modern-input-area');
        assert(!chatHeaderEl || !chatHeaderEl.contains(modelSel), '#model-selector must not be in .modern-chat-header');
    });

    // Quant Terminal's "To dashboard": the link fills in the trade form and never submits it.
    const draftForm = () => ['side', 'ticker', 'shares', 'price'].map((k) => window.document.getElementById(`trade-${k}`).value);
    const tradeEntry = window.document.getElementById('trade-entry');
    const entryClosedAtStart = !tradeEntry.open;
    window.history.replaceState(null, '', '#trade?side=BUY&ticker=AAPL&shares=10.5&price=98.25');
    window.openTradeDraft();
    const entryOpenAfterDraft = tradeEntry.open;
    const draftFilled = draftForm();
    const draftHash = window.location.hash;
    window.history.replaceState(null, '', '#trade?side=BUY&ticker=%3Cb%3E&shares=-1&price=x');
    window.openTradeDraft();
    const draftAfterBad = draftForm();
    const draftBadMsg = window.document.getElementById('trade-feedback').textContent;
    window.history.replaceState(null, '', window.location.pathname);
    check('Trade links fill in the trade form, reject bad values and open the Portfolio view', () => {
        assert.strictEqual(draftFilled.join('|'), 'BUY|AAPL|10.5|98.25');
        assert.strictEqual(draftHash, '#portfolio');
        assert(entryClosedAtStart && entryOpenAfterDraft, 'the form starts folded away and a trade link opens it');
        assert.strictEqual(draftAfterBad.join('|'), 'BUY|AAPL|10.5|98.25', 'a bad link changes nothing');
        assert(/not valid/.test(draftBadMsg), draftBadMsg);
        assert(window.document.getElementById('trade-feedback').classList.contains('active'), 'messages must be visible');
    });

    // Trade journal: history renders from /api/trades; the form sends exact strings.
    const tjRows = [...window.document.querySelectorAll('#trades-body tr')];
    const tjCells = tjRows.length ? [...tjRows[0].cells].map((c) => c.textContent.trim()) : [];
    const setVal = (id, v) => { window.document.getElementById(id).value = v; };
    setVal('trade-side', 'BUY'); setVal('trade-ticker', ' amd '); setVal('trade-shares', '1,5');
    setVal('trade-price', '120,25'); setVal('trade-fee', '9'); setVal('trade-fee-ccy', 'EUR');
    setVal('trade-fx', ''); setVal('trade-when', ''); setVal('trade-note', '');
    const tjBuilt = window.buildTradePayload();
    setVal('trade-when', '2999-01-01T10:00');
    const tjFuture = window.buildTradePayload();
    setVal('trade-when', ''); setVal('trade-shares', '0');
    const tjZero = window.buildTradePayload();
    check('Trade journal: history row (fill vs market %, fee, realized P&L, escaped note) and string payload', () => {
        assert.strictEqual(tjRows.length, 1, 'one recorded trade row');
        assert.deepStrictEqual(tjCells.slice(1, 7), ['Sell', 'NVDA', '4', '$132.00', '$120.00 (+10.00%)', '€6.00']);
        assert.strictEqual(tjRows[0].cells[7].querySelector('span').textContent, '▲ +€74.00');
        assert(tjRows[0].cells[7].querySelector('.trade-edit-btn'), 'a recorded trade offers Edit');
        assert.strictEqual(tjRows[0].getAttribute('title'), '<b>trim</b>', 'note is shown as text, not HTML');
        assert(!tjRows[0].querySelector('b'), 'note must not inject markup');
        // jsdom objects come from another realm, so compare by value.
        assert.deepStrictEqual(JSON.parse(JSON.stringify(tjBuilt.payload)), {
            ticker: 'AMD', side: 'BUY', shares: '1.5', price_usd: '120.25', fee: '9', fee_currency: 'EUR',
        });
        assert(/future/.test(tjFuture.error || ''), `future date rejected: ${JSON.stringify(tjFuture)}`);
        assert(/shares/.test(tjZero.error || ''), 'zero shares rejected');
    });

    // Trade history: a ticker filter, and the table scrolls inside the card.
    const tjFilter = window.document.getElementById('trade-filter');
    const tjVisible = () => [...window.document.querySelectorAll('#trades-body tr')].map((tr) => tr.cells[2].textContent.trim());
    const tjCount = () => window.document.getElementById('trade-count').textContent;
    const tjTrade = (ticker, side) => ({ ticker, side, shares: 1, price_usd: 10, executed_at_utc: '2026-12-01T15:00:00Z' });
    window.renderTrades([tjTrade('UMAC', 'SELL'), tjTrade('<x>', 'BUY'), tjTrade('UMAC', 'BUY'), tjTrade('AKAM', 'BUY')]);
    const tjOptions = [...tjFilter.options].map((o) => o.textContent);
    const tjAll = [tjVisible(), tjCount()];
    tjFilter.value = 'UMAC';
    tjFilter.dispatchEvent(new window.Event('change'));
    const tjUmac = [tjVisible(), tjCount()];
    window.renderTrades([tjTrade('UMAC', 'BUY'), tjTrade('AKAM', 'SELL')]);
    const tjKept = [tjFilter.value, tjVisible()];
    window.renderTrades([tjTrade('AKAM', 'SELL')]);
    const tjGone = [tjFilter.value, tjVisible(), tjCount()];
    check('Trade history: ticker filter (escaped, kept across reloads, reset when gone) and a scrolling table', () => {
        assert.deepStrictEqual(tjOptions, ['All stocks', '<x>', 'AKAM', 'UMAC']);
        assert(!tjFilter.querySelector('x'), 'a ticker must not inject markup');
        assert.deepStrictEqual(tjAll, [['UMAC', '<x>', 'UMAC', 'AKAM'], '4 trades']);
        assert.deepStrictEqual(tjUmac, [['UMAC', 'UMAC'], '2 of 4 trades']);
        assert.deepStrictEqual(tjKept, ['UMAC', ['UMAC']]);
        assert.deepStrictEqual(tjGone, ['', ['AKAM'], '1 trade']);
        assert(window.document.getElementById('trades-table').closest('.trades-scroll'), 'history sits in the scrolling box');
    });

    // Group by month: one header per month with its trade count and realized P&L; the newest starts open.
    const tjGroup = window.document.getElementById('trade-group-month');
    const tjAt = (ticker, when, pnl) => ({ ticker, side: pnl === null ? 'BUY' : 'SELL', shares: 1, price_usd: 10, executed_at_utc: when, realized_pnl_eur: pnl });
    window.renderTrades([
        tjAt('UMAC', '2026-12-09T15:00:00Z', 71.38), tjAt('XTND', '2026-12-02T15:00:00Z', -0.1),
        tjAt('AKAM', '2026-11-20T15:00:00Z', null), tjAt('<m>', 'not a date', null),
    ]);
    const tjMonthView = () => [...window.document.querySelectorAll('#trades-body tr')].map((tr) => (
        tr.classList.contains('trade-month-row') ? `# ${tr.textContent.replace(/\s+/g, ' ').trim()}` : tr.cells[2].textContent.trim()));
    tjGroup.checked = true;
    tjGroup.dispatchEvent(new window.Event('change'));
    const tjGrouped = tjMonthView();
    const tjSaved = window.localStorage.getItem('gem_trade_group_by_month');
    window.document.querySelector('.trade-month-btn[data-month="2026-11"]').click();
    window.document.querySelector('.trade-month-btn[data-month="2026-12"]').click();
    const tjToggled = tjMonthView();
    window.renderTrades([tjAt('UMAC', '2026-12-09T15:00:00Z', 1), tjAt('AKAM', '2026-11-20T15:00:00Z', null)]);
    const tjAfterReload = tjMonthView();
    tjGroup.checked = false;
    tjGroup.dispatchEvent(new window.Event('change'));
    const tjFlat = tjMonthView();
    check('Trade history: group by month (count, P&L in cents, newest open, toggles kept, remembered)', () => {
        assert.deepStrictEqual(tjGrouped, [
            '# ▾ December 2026 2 trades · Realized P&L ▲ +€71.28', 'UMAC', 'XTND',
            '# ▸ November 2026 1 trade', '# ▸ No date 1 trade',
        ]);
        assert.strictEqual(tjSaved, '1', 'the choice is remembered');
        assert.deepStrictEqual(tjToggled.filter((r) => !r.startsWith('#')), ['AKAM']);
        assert.deepStrictEqual(tjAfterReload.filter((r) => !r.startsWith('#')), ['AKAM'], 'months stay as the owner left them');
        assert.deepStrictEqual(tjFlat, ['UMAC', 'AKAM']);
    });

    // Edit trade: both buys and sells can be edited inline (price, shares, avg cost on sells, preview, validation).
    const edBuyId = 'b'.repeat(32);
    const edSellId = 'c'.repeat(32);
    const edTrades = [
        { trade_id: edSellId, ticker: 'AVEX', side: 'SELL', shares: '16', price_usd: '16.87', eurusd_rate: '1.0827',
          executed_at_utc: '2026-12-03T15:50:46Z', shares_after: '94', wac_eur_before: '15.36', wac_eur_after: '15.36',
          cash_eur_before: '100.00', cash_eur_after: '349.30', realized_pnl_eur: '3.54' },
        { trade_id: edBuyId, ticker: 'AVEX', side: 'BUY', shares: '110', price_usd: '15.36', eurusd_rate: '1.0859',
          executed_at_utc: '2026-12-02T15:01:00Z', shares_after: '110', wac_eur_after: '14.1449',
          cash_eur_before: '1656.00', cash_eur_after: '100.00' },
    ];
    window.renderTrades(edTrades);
    const edButtons = [...window.document.querySelectorAll('#trades-body .trade-edit-btn')].map((b) => b.dataset.trade);
    window.document.querySelector(`.trade-edit-btn[data-trade="${edSellId}"]`).click();
    const edForm = () => window.document.querySelector('#trades-body .trade-edit-form');
    const edOpened = Boolean(edForm());
    const edPrefillPrice = edForm().querySelector('.trade-edit-price').value;
    const edWac = edForm().querySelector('.trade-edit-wac');
    edWac.value = '14,1449';
    edWac.dispatchEvent(new window.Event('input', { bubbles: true }));
    const edPreview = edForm().querySelector('.trade-edit-preview').textContent;
    const edPuts = [];
    const edFetch = window.fetch;
    window.fetch = async (url, opts = {}) => {
        if (opts.method === 'PUT' && String(url).includes(`/trades/${edSellId}`)) {
            edPuts.push({ url: String(url), body: JSON.parse(opts.body) });
            return { ok: true, status: 200, json: async () => ({
                status: 'success', holding_updated: true, cash_updated: false,
                trade: { ...edTrades[0], wac_eur_before: '14.1449', wac_eur_after: '14.1449', realized_pnl_eur: '22.98' },
            }) };
        }
        return edFetch(url, opts);
    };
    edForm().dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    await new Promise((r) => setTimeout(r, 50));
    window.fetch = edFetch;
    const edFeedback = window.document.getElementById('trade-feedback').textContent;
    const edClosed = !edForm();
    window.renderTrades(edTrades);
    window.document.querySelector(`.trade-edit-btn[data-trade="${edSellId}"]`).click();
    edForm().querySelector('.trade-edit-price').value = '16.12345';
    edForm().dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    await new Promise((r) => setTimeout(r, 0));
    const edBadMsg = edForm().querySelector('.trade-edit-msg').textContent;
    edForm().querySelector('.trade-edit-cancel').click();
    const edCancelled = !edForm();
    check('Trade history: Edit updates buys and sells inline (preview, PUT payload, validation)', () => {
        assert.deepStrictEqual(edButtons, [edSellId, edBuyId], 'both sells and buys offer Edit');
        assert(edOpened, 'the edit form opens under the trade');
        assert.strictEqual(edPrefillPrice, '16.87');
        assert(/Realized P&L: ▲ \+€3\.54 → ▲ \+€22\.98/.test(edPreview), edPreview);
        assert.strictEqual(edPuts.length, 1);
        assert.strictEqual(edPuts[0].url, `/api/trades/${edSellId}`);
        assert.strictEqual(edPuts[0].body.wac_eur_before, '14.1449');
        assert.strictEqual(edPuts[0].body.apply_to_portfolio, true);
        assert(/Updated: Sell 16 AVEX @ \$16\.87/.test(edFeedback), edFeedback);
        assert(edClosed, 'the form closes after saving');
        assert(/up to 4 decimals/.test(edBadMsg), edBadMsg);
        assert(edCancelled, 'Cancel closes the form');
    });
    window.renderTrades(API['/api/trades'].trades);

    // Stock Finder results are one click away from the Research view and the cloud progress banner.
    const siCount = API['/api/colab/artifacts/quant_scout'].data.candidates.length;
    const siLink = window.document.getElementById('colab-meta-quant_scout');
    const siLinkText = siLink.textContent.replace(/\s+/g, ' ').trim();
    const siOpportunitiesShown = () => !window.document.getElementById('view-opportunities').hidden;
    window.setWorkspaceView('research');
    const siInlineDupBtn = siLink.querySelector('[data-show-stock-ideas]');
    const siFooterBtn = window.document.getElementById('colab-open-opportunities-btn');
    if (siFooterBtn) siFooterBtn.click();
    const siLinkOpened = siOpportunitiesShown();
    window.setWorkspaceView('research');
    window.renderColabProgressAndSetup({ transport: { ready: true }, pipeline: { state: 'succeeded', trigger: 'manual', percent: 100, jobs: {
        vol_surface: { status: 'succeeded', label: 'Options Flow & Vol Surface' },
        quant_scout: { status: 'succeeded', label: 'Stock Finder (500+)' },
    } } });
    const siChip = window.document.querySelector('#colab-pipeline-chips button[data-show-stock-ideas]');
    const siOtherChipIsText = window.document.querySelector('#colab-pipeline-chips span.colab-pipeline-chip');
    if (siChip) siChip.click();
    const siChipOpened = siOpportunitiesShown();
    window.renderColabProgressAndSetup({ transport: { ready: true }, pipeline: { state: 'running', percent: 50, jobs: {
        quant_scout: { status: 'running', label: 'Stock Finder (500+)' },
    } } });
    const siRunningChipLink = window.document.querySelector('#colab-pipeline-chips button[data-show-stock-ideas]');
    window.setWorkspaceView('today');
    check('Stock Finder: Research shows how many ideas are ready, and the footer button and finished chip open Opportunities', () => {
        assert(siLinkText.startsWith(`${siCount} ranked `), siLinkText);
        assert(!siInlineDupBtn, 'duplicate inline Show in Opportunities button removed in favor of footer button');
        assert(siLinkOpened, 'the Research Opportunities button opens Opportunities');
        assert(siChip && /Stock Finder \(500\+\) →/.test(siChip.textContent), 'a finished Stock Finder chip is a link');
        assert(siOtherChipIsText, 'other chips stay plain labels');
        assert(siChipOpened, 'the chip opens Opportunities');
        assert(!siRunningChipLink, 'a running Stock Finder chip is not a link');
    });

    // Edit holdings: a hand-typed average cost that disagrees with the recorded trades asks first.
    window.renderPortfolio(API['/api/basket']);  // NVDA 10 @ €100
    window.renderTrades([
        { ticker: 'NVDA', side: 'BUY', shares: 5, price_usd: '120', executed_at_utc: '2026-11-01T15:00:00Z', shares_after: '5', wac_eur_after: '90' },
        { ticker: 'NVDA', side: 'BUY', shares: 5, price_usd: '120', executed_at_utc: '2026-12-02T15:00:00Z', shares_after: '10', wac_eur_after: '100' },
    ]);
    const wcInput = () => window.document.querySelector('#portfolio-manager-body tr.portfolio-item-row [data-key="wac"]');
    const wcPosts = () => calls.filter((c) => c === 'POST /api/basket').length;
    const wcDialog = () => window.document.querySelector('.gem-dialog-overlay');
    const wcPosts0 = wcPosts();
    wcInput().value = '120';
    const wcCancelSave = window.savePortfolio(null, { explicit: true });
    await new Promise((r) => setTimeout(r, 0));
    const wcMsg = wcDialog() ? wcDialog().textContent : '';
    window.document.querySelector('.gem-dialog-cancel').click();
    await wcCancelSave;
    const wcAfterCancel = [wcInput().value, wcPosts() - wcPosts0];
    wcInput().value = '120';
    const wcKeepSave = window.savePortfolio(null, { explicit: true });
    await new Promise((r) => setTimeout(r, 0));
    window.document.querySelector('.gem-dialog-confirm').click();
    await wcKeepSave;
    const wcKeptPosts = wcPosts() - wcPosts0;
    window.renderPortfolio(API['/api/basket']);
    wcInput().value = '100.3';  // within 0.5% of the trades' cost: no question
    await window.savePortfolio(null, { explicit: true });
    const wcCloseNoDialog = [!wcDialog(), wcPosts() - wcPosts0];
    window.renderPortfolio(API['/api/basket']);
    window.renderTrades(API['/api/trades'].trades);
    check('Edit holdings: warns before saving an average cost that disagrees with the recorded trades', () => {
        assert(/NVDA: you entered an average cost of €120\.00, but your recorded trades give €100\.00\./.test(wcMsg), wcMsg);
        assert(/in euros; \$120\.00 is the price you paid in dollars/.test(wcMsg), `dollar hint: ${wcMsg}`);
        assert.deepStrictEqual(wcAfterCancel, ['100', 1], 'cancel puts the old cost back and saves only that');
        assert.strictEqual(wcKeptPosts, 2, 'Save anyway saves');
        assert.deepStrictEqual(wcCloseNoDialog, [true, 3]);
    });

    // After the bell the server leaves price/value null (trade plans fail closed) and sends a
    // display-only `valuation` at the last close; the Positions view must show it, labelled.
    const ahPositions = [
        {
            ticker: 'NVDA', shares: 10, wac: 100.0, price: null, market_value_usd: null, unrealized_pnl_usd: null,
            unrealized_pnl_pct: null, tranches: {},
            valuation: {
                basis: 'LAST_CLOSE', price: 120.5, market_value_usd: 1205.0, market_value_eur: 1095.45,
                cost_basis_usd: 1100.0, unrealized_pnl_usd: 105.0, unrealized_pnl_pct: 9.55,
                observation_time: '2026-12-01T21:00:00Z',
            },
        },
        { ticker: 'ZZZ', shares: 5, wac: 42.0, price: null, market_value_usd: null, valuation: null },
    ];
    const ahSnapshot = JSON.stringify(ahPositions);
    window.refreshCommandStripTotals(ahPositions, true);
    const ahRows = [...window.document.querySelectorAll('#portfolio-positions-body tr')];
    const ahCells = (i) => [...ahRows[i].cells].map(posText);
    check('After hours: holdings are valued at the last close with a "close" tag; input is not mutated', () => {
        assert.strictEqual(ahRows.length, 2);
        const nvda = ahCells(0);
        assert.strictEqual(nvda[2], '$120.50close', `price cell: ${nvda[2]}`);
        assert.strictEqual(nvda[4], '$1,205.00');
        assert(nvda[6].includes('▲ +$105.00'), `P&L cell: ${nvda[6]}`);
        const tag = ahRows[0].querySelector('.positions-basis-tag');
        assert(tag && /last regular-session close/.test(tag.getAttribute('title')), 'basis tag explains the price');
        assert.deepStrictEqual([ahCells(1)[2], ahCells(1)[4]], ['—', '—'], 'no valuation stays unpriced');
        assert.strictEqual(JSON.stringify(ahPositions), ahSnapshot, 'analytics positions must not be mutated');
        assert.strictEqual(window.document.getElementById('nav-badge-portfolio').textContent, '2');
    });

    const s3SettingsBtn = window.document.getElementById('app-settings-btn');
    const s3SettingsPop = window.document.getElementById('app-settings-popover');
    s3SettingsBtn.click();
    const s3SettingsOpened = !s3SettingsPop.hidden && s3SettingsBtn.getAttribute('aria-expanded') === 'true';
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    const s3SettingsClosed = s3SettingsPop.hidden;
    window._briefActionClick('view', 'portfolio');
    const s3BriefToPortfolio = !window.document.getElementById('view-portfolio').hidden;
    window._briefActionClick('colab', '');
    const s3BriefToResearch = !window.document.getElementById('view-research').hidden;
    window.setWorkspaceView('today');
    check('Stage 3: Settings popover opens/closes (Esc) and Today\'s Brief actions jump to the right view', () => {
        assert.strictEqual(s3SettingsOpened, true, 'settings should open on click');
        assert.strictEqual(s3SettingsClosed, true, 'settings should close on Esc');
        assert.strictEqual(s3BriefToPortfolio, true, '"Review risk" should open the Portfolio view');
        assert.strictEqual(s3BriefToResearch, true, 'cloud-research actions should open the Research view');
    });

    // ── UX Stage 4: type scale, motion, palette, chat co-pilot, accessible dialogs ──
    const s4Css = read(path.join(staticDir, 'styles.css')) + '\n' + read(path.join(staticDir, 'modern_ui.css'));
    const s4Markup = ['index.html', ...dashboardScripts].map((f) => read(path.join(staticDir, f))).join('\n');
    const tinyRem = [...(s4Css + s4Markup).matchAll(/font-size:\s*(0?\.\d+)rem/g)].map((m) => m[0]).filter((d) => parseFloat(d.split(':')[1]) < 0.75);
    const tinyPx = [...(s4Css + s4Markup).matchAll(/font-size:\s*(\d+(?:\.\d+)?)px/g)].map((m) => m[0]).filter((d) => parseFloat(d.split(':')[1]) < 12);
    check('Stage 4: 12px type floor, no "transition: all", global reduced-motion, single palette', () => {
        assert.deepStrictEqual(tinyRem, [], `sub-12px rem font sizes remain: ${tinyRem.slice(0, 8).join(', ')}`);
        assert.deepStrictEqual(tinyPx, [], `sub-12px px font sizes remain: ${tinyPx.slice(0, 8).join(', ')}`);
        assert(/--text-xs:\s*12px/.test(s4Css) && /--text-sm:\s*13px/.test(s4Css) && /--text-body:\s*15px/.test(s4Css), 'type-scale tokens missing');
        assert(!/transition:\s*all\b/.test(s4Css), 'transition: all must be replaced with explicit properties');
        assert(/@media \(prefers-reduced-motion: reduce\)\s*\{\s*\*, \*::before, \*::after/.test(s4Css), 'global reduced-motion rule missing');
        ['#131722', '#089981', '#f23645', '#bc85ff', '#8b5cf6', '#6e7681'].forEach((c) => {
            assert(!(s4Css + s4Markup).includes(c), `stray off-palette colour ${c}`);
        });
    });
    check('Stage 4: no native alert()/confirm() popups in dashboard scripts', () => {
        dashboardScripts.forEach((f) => {
            const src = read(path.join(staticDir, f));
            assert(!/(^|[^.\w])(alert|confirm)\(/m.test(src.replace(/window\.gem(Confirm|Notice)/g, '')), `${f} still calls alert()/confirm()`);
        });
    });

    const s4Chat = window.document.getElementById('chat-window');
    const s4Expand = window.document.getElementById('chat-expand-btn');
    window.chatUI.setExpanded(false);
    window.chatUI.show();
    const s4DockedOk = s4Chat.classList.contains('active') && !s4Chat.classList.contains('is-expanded')
        && s4Chat.getAttribute('aria-modal') === 'false';
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: '2', bubbles: true }));
    const s4ViewSwitchWhileDocked = !window.document.getElementById('view-portfolio').hidden;
    window.setWorkspaceView('today');
    s4Expand.click();
    const s4ExpandedOk = s4Chat.classList.contains('is-expanded') && s4Chat.getAttribute('aria-modal') === 'true'
        && s4Expand.getAttribute('aria-pressed') === 'true';
    s4Expand.click();
    const s4ReDocked = !s4Chat.classList.contains('is-expanded');
    window.chatUI.hide();
    const s4PaidSwitch = window.document.getElementById('settings-paid-toggle');
    check('Stage 4: AI Council docks beside the dashboard (non-modal) and expands on demand', () => {
        assert.strictEqual(s4DockedOk, true, 'chat should open docked and non-modal');
        assert.strictEqual(s4ViewSwitchWhileDocked, true, 'dashboard stays usable while the chat is docked');
        assert.strictEqual(s4ExpandedOk, true, 'Expand should switch to the modal full-screen view');
        assert.strictEqual(s4ReDocked, true, 'Dock should return to the side panel');
        assert(!window.document.getElementById('settings-caching-toggle'), 'retired Context Caching switch should be removed');
        assert(s4PaidSwitch && s4PaidSwitch.getAttribute('role') === 'switch' && s4PaidSwitch.tabIndex === 0, 'settings toggles must be keyboard switches');
        assert(['true', 'false'].includes(s4PaidSwitch.getAttribute('aria-checked')), 'switch must expose aria-checked');
    });

    const s4ConfirmCancel = window.gemConfirm('Delete it?', { confirmLabel: 'Delete', danger: true });
    const s4DialogOpen = window.document.querySelector('.gem-dialog-overlay[role="alertdialog"]');
    const s4FocusInDialog = Boolean(s4DialogOpen && s4DialogOpen.contains(window.document.activeElement));
    window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    const s4CancelResult = await s4ConfirmCancel;
    const s4ConfirmOk = window.gemConfirm('Proceed?');
    window.document.querySelector('.gem-dialog-confirm').click();
    const s4OkResult = await s4ConfirmOk;
    const s4Modals = [...window.document.querySelectorAll('.modal-overlay')];
    const s4Unlabelled = s4Modals.filter((m) => !['dialog', 'alertdialog'].includes(m.getAttribute('role'))).map((m) => m.id);
    const s4SortTh = window.document.querySelector('#data-table thead th[data-sort-key="price"]');
    s4SortTh.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    const s4SortedByKey = s4SortTh.getAttribute('aria-sort') === 'descending';
    s4SortTh.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    s4SortTh.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    check('Stage 4: accessible confirm dialog, dialog roles on every modal, keyboard-sortable headers', () => {
        assert(s4DialogOpen, 'gemConfirm should render an alertdialog');
        assert.strictEqual(s4FocusInDialog, true, 'focus should move into the dialog');
        assert.strictEqual(s4CancelResult, false, 'Esc should cancel');
        assert.strictEqual(s4OkResult, true, 'Confirm should resolve true');
        assert(!window.document.querySelector('.gem-dialog-overlay'), 'dialog should be removed after closing');
        assert.deepStrictEqual(s4Unlabelled, [], `modals without role=dialog: ${s4Unlabelled}`);
        assert.strictEqual(s4SortTh.tabIndex, 0, 'sortable headers must be focusable');
        assert.strictEqual(s4SortedByKey, true, 'Enter on a sortable header should sort');
    });

    // ── UX Stage 5: Stock Inspector, focus-preserving refresh, dead-code removal ──
    window.eval("latestTickersMap['NVDA'] = Object.assign({}, latestTickersMap['NVDA'] || {}, { ticker: 'NVDA', price: 120.5, session_change_pct: 1.2, vwap: 119, volume: 1000000, rvol: 1.85, rsi: 55, atr_percent: 2.5, score: 3, net_gex_total: 0.32 });");
    window._renderChartInspector('NVDA');
    const s5Strip = window.document.getElementById('chart-inspector-strip');
    const s5StripText = s5Strip.textContent.replace(/\s+/g, ' ');
    window.document.querySelector('[data-inspector-action="alert"][data-ticker="NVDA"]').click();
    const s5AlertView = !window.document.getElementById('view-alerts').hidden;
    const s5AlertTicker = window.document.getElementById('alert-ticker-input').value;
    const s5AlertTarget = window.document.getElementById('alert-target-input').value;
    window.setWorkspaceView('today');
    check('Stage 5: Stock Inspector shows all key metrics in plain English and pre-fills a price alert', () => {
        ['Price', '$120.50', 'Day %', '+1.20%', 'VWAP', '$119.00', 'above', 'rVol', '1.85x', 'RSI', '55.0', 'ATR %', '2.50%', 'Dealer (GEX)', '+0.320', 'Signal', 'Favorable']
            .forEach((t) => assert(s5StripText.includes(t), `inspector missing "${t}": ${s5StripText}`));
        assert(s5Strip.querySelector('[data-inspector-action="council"]'), 'Ask Council action missing');
        assert.strictEqual(s5AlertView, true, 'Set alert should open the Alerts view');
        assert.strictEqual(s5AlertTicker, 'NVDA');
        assert.strictEqual(s5AlertTarget, '120.50', 'alert target should pre-fill with the live price');
    });

    const s5State = JSON.parse(JSON.stringify(API['/api/data']));
    window.renderTable(s5State.tickers, s5State);
    const s5RowOf = () => window.document.querySelector('#data-table tbody tr[data-ticker="NVDA"]');
    const s5FirstRow = s5RowOf();
    window.renderTable(s5State.tickers, s5State); // identical data
    const s5SkippedIdentical = s5RowOf() === s5FirstRow;
    s5RowOf().focus();
    s5State.tickers.find((t) => t.ticker === 'NVDA').price = 121.75; // a live tick changes the markup
    window.renderTable(s5State.tickers, s5State);
    const s5Rebuilt = s5RowOf() !== s5FirstRow;
    const s5FocusKept = window.document.activeElement === s5RowOf();
    window.openStockDetails('NVDA');
    const s5Overlay = window.document.getElementById('chart-modal-overlay');
    const s5Links = ['details-chart-link', 'details-fib-link'].map((id) => window.document.getElementById(id).getAttribute('href'));
    const s5Opened1 = s5Overlay.classList.contains('active');
    window.closeStockDetails();
    check('Stock details has no chart of its own; its links open Quant Terminal, with or without fib targets', () => {
        assert(s5Opened1 && !s5Overlay.classList.contains('active'), 'details should open and close');
        assert.deepStrictEqual(s5Links, ['open_charts.html?symbol=NVDA', 'open_charts.html?symbol=NVDA&fib=1']);
        assert(!window.document.getElementById('chart-container'), 'the old fib chart should be gone');
    });
    const s5OrigOpen = window.openStockDetails;
    let s5Opened = null;
    window.openStockDetails = (sym) => { s5Opened = sym; };
    s5RowOf().dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    window.openStockDetails = s5OrigOpen;
    check('Stage 5: 3s refresh keeps keyboard focus, skips identical re-renders, Enter opens stock details', () => {
        assert.strictEqual(s5SkippedIdentical, true, 'identical data must not rebuild the table');
        assert.strictEqual(s5Rebuilt, true, 'changed data should rebuild the rows');
        assert.strictEqual(s5FocusKept, true, 'focus should return to the same ticker row after a refresh');
        assert.strictEqual(s5Opened, 'NVDA', 'Enter on a focused row should open its details');
    });

    // Advisory open-weight LLM filing read (sec_nlp llm_* fields): escaped, labelled, disagreement flagged
    window.eval(`_lastQuantAnalytics = Object.assign({}, _lastQuantAnalytics || {}, { colab_sec_nlp: {
        model_used: 'ProsusAI/finbert+Qwen/Qwen2.5-7B-Instruct',
        tickers: { NVDA: { dilution_risk_score: 20, catalyst_sentiment: 0.1, offering_overhang_flag: false, going_concern_flag: false,
            filings_analyzed: 2, llm_summary: 'New $2B shelf <img src=x onerror=alert(1)> filed; no active ATM.',
            llm_flags: ['shelf_registration'], llm_severity: 61 } } } });`);
    const s6Badge = window._buildSecNlpBadgeHtml('NVDA');
    window._renderChartInspector('NVDA');
    const s6Note = window.document.querySelector('#chart-inspector-strip .inspector-ai-note');
    check('LLM filing read: advisory label, escaped text, model shown, disagreement flagged', () => {
        assert(s6Badge.includes('AI read (advisory)') && s6Badge.includes('shelf registration'), `badge tooltip: ${s6Badge}`);
        assert(s6Badge.includes('Qwen/Qwen2.5-7B-Instruct'), 'tooltip should name the model that actually ran');
        assert(s6Badge.includes('ai-disagrees') && s6Badge.includes('Models disagree'), 'a 41-point gap should be flagged');
        assert(!s6Badge.includes('<img'), 'model text must be escaped in the badge');
        assert(s6Note && s6Note.textContent.includes('AI filing read (advisory)') && s6Note.classList.contains('disagree'));
        assert(!s6Note.querySelector('img'), 'model text must be escaped in the inspector');
    });

    // Owner filing-risk dismissal: high flag offers Dismiss; dismissed flag is greyed, reason escaped, Restore offered
    window.eval(`_lastQuantAnalytics = Object.assign({}, _lastQuantAnalytics || {}, { colab_sec_nlp: { model_used: 'ProsusAI/finbert',
        tickers: {
            NVDA: { dilution_risk_score: 91, catalyst_sentiment: -0.2, offering_overhang_flag: true, going_concern_flag: false, filings_analyzed: 4 },
            UMAC: { dilution_risk_score: 91, catalyst_sentiment: -0.2, offering_overhang_flag: true, going_concern_flag: false, filings_analyzed: 4,
                owner_dismissal: { reason: 'Acquisition done <img src=x onerror=alert(1)>', dismissed_at_utc: '2026-11-30T12:00:00Z' } } } } });`);
    window._renderChartInspector('NVDA');
    const s7DismissBtn = window.document.querySelector('#chart-inspector-strip [data-inspector-action="filing-dismiss"][data-ticker="NVDA"]');
    const s7Badge = window._buildSecNlpBadgeHtml('UMAC');
    window._renderChartInspector('UMAC');
    const s7Note = window.document.querySelector('#chart-inspector-strip .inspector-filing-note.is-dismissed');
    check('Filing-risk dismissal: Dismiss offered on a high flag; dismissed badge greyed with escaped reason and Restore', () => {
        assert(s7DismissBtn, 'a high filing risk should offer a Dismiss button in the inspector');
        assert(s7Badge.includes('is-dismissed') && !s7Badge.includes('risk-high'), `dismissed badge should not be red: ${s7Badge}`);
        assert(s7Badge.includes('Filing risk 91 · dismissed') && s7Badge.includes('You dismissed this'), `badge: ${s7Badge}`);
        assert(!s7Badge.includes('<img'), 'dismissal reason must be escaped in the badge');
        assert(s7Note && s7Note.textContent.includes('dismissed by you') && !s7Note.querySelector('img'), 'inspector dismissal note missing or unescaped');
        assert(s7Note.querySelector('[data-inspector-action="filing-restore"][data-ticker="UMAC"]'), 'Restore button missing');
    });

    // Today's Brief filing-risk notice counts only held or watched tickers. Colab results can carry
    // stale/scout symbols (GOOG) and secDilutionCache fills for any chart opened (TSLA).
    const s7bHigh = { dilution_risk_score: 90, offering_overhang_flag: true, going_concern_flag: false };
    const s7bSavedWatch = window.eval('_currentWatchlistSet');
    const s7bSavedAnalytics = window.eval('_lastQuantAnalytics');
    // Start from an empty EDGAR cache (earlier tests leave a genuine NVDA warning in it).
    window.eval(`window.__s7bCache = Object.assign({}, secDilutionCache);
        Object.keys(secDilutionCache).forEach((k) => { delete secDilutionCache[k]; });
        _currentWatchlistSet = new Set(['AMD']); secDilutionCache['TSLA'] = { dilution_warning_72h: true };`);
    const s7bBrief = (nlp) => {
        window.renderActionBrief({ tickers: [] }, {
            positions: [{ ticker: 'NVDA', shares: 10 }],
            global_vetoes: [],
            colab_sec_nlp: { tickers: nlp },
        });
        return ((window.document.getElementById('action-brief-list') || {}).textContent || '');
    };
    const s7bMixed = s7bBrief({ GOOG: { ...s7bHigh, dilution_risk_score: 99 }, NVDA: s7bHigh, AMD: { ...s7bHigh, dilution_risk_score: 70 } });
    const s7bOnlyGoog = s7bBrief({ GOOG: s7bHigh });
    window.eval(`delete secDilutionCache['TSLA'];
        Object.assign(secDilutionCache, window.__s7bCache); delete window.__s7bCache;`);
    window.__s7bWatch = s7bSavedWatch;
    window.__s7bAnalytics = s7bSavedAnalytics;
    window.eval('_currentWatchlistSet = window.__s7bWatch; _lastQuantAnalytics = window.__s7bAnalytics; delete window.__s7bWatch; delete window.__s7bAnalytics;');
    check("Today's Brief filing-risk notice ignores tickers that aren't held or watched", () => {
        assert(s7bMixed.includes('Filing Risk Notice (NVDA)'), `top tracked ticker should lead: ${s7bMixed}`);
        assert(s7bMixed.includes('2 stock(s) show dilution'), `only NVDA (held) + AMD (watched) count: ${s7bMixed}`);
        assert(!s7bMixed.includes('GOOG') && !s7bMixed.includes('TSLA'), `untracked tickers leaked: ${s7bMixed}`);
        assert(!s7bOnlyGoog.includes('Filing Risk Notice'), `no notice when only untracked tickers are flagged: ${s7bOnlyGoog}`);
    });

    // Half-hour rhythm: names only consistent slots, says so plainly when none, and handles short history
    const s8Consistent = window._rhythmInspectorHtml('AKAM', { sessions: 58, min_sessions: 30, t_threshold: 2.9, enough_history: true,
        consistent_slots: [{ slot: '10:00-10:30', avg_return_pct: -0.21, pct_down_days: 69 }] });
    const s8None = window._rhythmInspectorHtml('AKAM', { sessions: 58, min_sessions: 30, enough_history: true, consistent_slots: [] });
    const s8Short = window._rhythmInspectorHtml('AKAM', { sessions: 12, min_sessions: 30, enough_history: false, consistent_slots: [] });
    check('Intraday rhythm: consistent slots named, none / short history explained', () => {
        assert(s8Consistent.includes('tends to falls') === false && s8Consistent.includes('tends to fall 10:00–10:30 ET'), s8Consistent);
        assert(s8Consistent.includes('avg -0.21%') && s8Consistent.includes('69% of days'), s8Consistent);
        assert(s8None.includes('no reliable time-of-day pattern'), s8None);
        assert(s8Short.includes('not enough history yet (12 of 30 days)'), s8Short);
    });

    const s5AppJs = read(path.join(staticDir, 'app.js'));
    check('Stage 5: dead legacy clipboard / mobile-bridge code and CSS removed', () => {
        ['copyMarketSnapshot', 'copySessionBoot', 'copyNewsScan', 'ingestExecutionPayload', 'copySessionReviewPayload', 'dMobileCopyBtn']
            .forEach((id) => assert(!s5AppJs.includes(id), `${id} should be removed`));
        assert.strictEqual(typeof window.copySessionReviewPayload, 'undefined');
        const cssAll = read(path.join(staticDir, 'styles.css'));
        ['gdrive-select', 'quick-action-bar', 'full-width-field'].forEach((c) => assert(!cssAll.includes(c), `dead CSS ${c} remains`));
    });

    const headerCssMatch = read(path.join(staticDir, 'styles.css')).match(/header\.glass-panel\s*\{[^}]*z-index:\s*(\d+)/);
    const chatTopRow = window.document.querySelector('.modern-chat-header .modern-header-top');
    const chatWinCtrls = chatTopRow && chatTopRow.querySelector('.modern-header-window-controls');
    const chatActionRow = window.document.querySelector('.modern-chat-header .modern-header-right');
    check('UI Polish: header z-index clears macro cards and AI Council Expand/Close sit in top-right', () => {
        assert(headerCssMatch && Number(headerCssMatch[1]) >= 200, 'header.glass-panel needs an explicit z-index >= 200');
        assert(chatWinCtrls && chatWinCtrls.contains(s4Expand) && chatWinCtrls.contains(window.document.getElementById('chat-close-btn')),
            'Expand and Close buttons should live in .modern-header-window-controls inside .modern-header-top');
        assert(!chatActionRow, 'AI Council header should stay single-row without .modern-header-right');
    });

    window.eval(`_lastQuantAnalytics = Object.assign({}, _lastQuantAnalytics, { colab_vol_surface: { loaded: true, stale: true, tickers: {
        NVDA: { dealer_flow_regime: 'VANNA_TAILWIND', gamma_flip_multi_expiry: 118.0, vanna_exposure: 1.5, charm_decay_bias: 0.2, svi_skew_25d: 3.1, net_gex_multi_expiry: 0.22, stale: true },
        AMD: { dealer_flow_regime: 'NEUTRAL', gamma_flip_multi_expiry: 140.0, vanna_exposure: -0.5, charm_decay_bias: -0.1, svi_skew_25d: 4.0, net_gex_multi_expiry: 0.14, stale: true }
    } } });`);
    const dealerRows = [
        { ticker: 'NVDA', price: 120.5, session_change_pct: 1.2, volume: 1000000, rvol: 1.5, atr_percent: 2.5, rsi: 55, vwap: 119, trend: 'UP', score: 3, net_gex_total: 0.32 },
        { ticker: 'AMD', price: 142.0, session_change_pct: 0.4, volume: 800000, rvol: 1.1, atr_percent: 3.0, rsi: 48, vwap: 141, trend: 'FLAT', score: 1, net_gex_total: 0.0 },
    ];
    window.renderTable(dealerRows, {
        local_storage_state: {
            mutable_state: {
                portfolio_snapshot: [
                    { ticker: 'NVDA', shares: 10, wac: 100 },
                    { ticker: 'AMD', shares: 5, wac: 140 },
                ],
            },
        },
    });
    const nvdaDealerTd = window.document.querySelector('tr[data-ticker="NVDA"] td:nth-child(13)');
    const amdDealerTd = window.document.querySelector('tr[data-ticker="AMD"] td:nth-child(13)');
    const proCss = read(path.join(staticDir, 'styles.css'));
    const nvdaSignal = window.document.querySelector('tr[data-ticker="NVDA"] .signal-plain-pill').textContent.trim();
    check('Signal column shows the label and score in one box', () => {
        assert.strictEqual(nvdaSignal, '↗ Favorable +3');
    });
    check('Dealer GEX: fresh live GEX suppresses stale Colab badge, fallback keeps STALE, desktop Pro padding tightened', () => {
        assert(nvdaDealerTd && !nvdaDealerTd.querySelector('.vol-surface-tag.is-stale'),
            `fresh live GEX should not show STALE badge: ${nvdaDealerTd && nvdaDealerTd.innerHTML}`);
        assert(nvdaDealerTd.querySelector('.dealer-badge[title*="[STALE]"]'),
            'fresh live GEX tooltip should still note [STALE] on the Colab Vol Surface overlay');
        assert(amdDealerTd && amdDealerTd.querySelector('.vol-surface-tag.is-stale'),
            `stale Colab fallback GEX should show STALE badge: ${amdDealerTd && amdDealerTd.innerHTML}`);
        assert(proCss.includes('#main-data-table-container:not(.view-simple) #data-table th'),
            'desktop Pro view should tighten table cell horizontal padding to prevent Dealer clipping');
    });

    // ── Full UI Redesign regressions (VIX polarity, docked push-reflow, brief collapse, unified holdings) ──
    const vixGap = window.document.querySelector('#macro-card-VIX .macro-gap');
    const spyGap = window.document.querySelector('#macro-card-SPY .macro-gap');
    const briefToggle = window.document.getElementById('brief-toggle-btn');
    const briefSection = window.document.getElementById('action-brief-card');
    if (briefToggle) briefToggle.click();
    const briefCollapsed = briefSection && briefSection.classList.contains('is-collapsed') && briefToggle.getAttribute('aria-expanded') === 'false';
    if (briefToggle) briefToggle.click();
    const briefExpanded = briefSection && !briefSection.classList.contains('is-collapsed') && briefToggle.getAttribute('aria-expanded') === 'true';

    const editHoldingsToggle = window.document.getElementById('edit-holdings-toggle-btn');
    const holdingsPanel = window.document.getElementById('holdings-editor-panel');
    const holdingsInitiallyCollapsed = holdingsPanel && holdingsPanel.classList.contains('is-collapsed');
    if (editHoldingsToggle) editHoldingsToggle.click();
    const holdingsOpened = holdingsPanel && !holdingsPanel.classList.contains('is-collapsed') && editHoldingsToggle.getAttribute('aria-expanded') === 'true';
    if (editHoldingsToggle) editHoldingsToggle.click();

    window.chatUI.setExpanded(false);
    window.chatUI.show();
    const bodyDockedOnShow = window.document.body.classList.contains('chat-docked');
    window.chatUI.setExpanded(true);
    const bodyUndockedOnExpand = !window.document.body.classList.contains('chat-docked');
    window.chatUI.setExpanded(false);
    const bodyRedocked = window.document.body.classList.contains('chat-docked');
    window.chatUI.hide();
    const bodyUndockedOnHide = !window.document.body.classList.contains('chat-docked');
    const managerMaxHeightClipped = /max-height:\s*200px/.test(proCss);

    check('UI Redesign: VIX rising shows text-red, docked Council toggles body.chat-docked, Brief & Holdings collapse cleanly, and 200px clip removed', () => {
        assert(vixGap && vixGap.classList.contains('text-red') && !vixGap.classList.contains('text-green'),
            `rising VIX must render text-red, got: ${vixGap && vixGap.className}`);
        assert(spyGap && spyGap.classList.contains('text-red'),
            `falling SPY (-0.50%) should render text-red, got: ${spyGap && spyGap.className}`);
        assert.strictEqual(briefCollapsed, true, 'Brief Collapse button should collapse #action-brief-card');
        assert.strictEqual(briefExpanded, true, 'Brief Expand button should restore #action-brief-card');
        assert.strictEqual(holdingsInitiallyCollapsed, true, 'Holdings editor panel should start collapsed inside #positions-card');
        assert.strictEqual(holdingsOpened, true, 'Edit holdings toggle should open #holdings-editor-panel');
        assert.strictEqual(bodyDockedOnShow, true, 'Opening docked chat should set body.chat-docked for push-reflow');
        assert.strictEqual(bodyUndockedOnExpand, true, 'Expanding chat to modal should remove body.chat-docked');
        assert.strictEqual(bodyRedocked, true, 'Docking chat again should restore body.chat-docked');
        assert.strictEqual(bodyUndockedOnHide, true, 'Closing chat should remove body.chat-docked');
        assert.strictEqual(managerMaxHeightClipped, false, '.manager-table-container must not cap max-height at 200px');
    });

    check('Macro HUD: 2-row card metrics layout separates GEX footer and uses container query', () => {
        const spyCard = window.document.getElementById('macro-card-SPY');
        const spyMetrics = spyCard && spyCard.querySelector('.macro-metrics');
        const spyGexDirect = window.document.querySelector('#macro-card-SPY > .macro-gex');
        assert(spyMetrics && spyMetrics.querySelector('.macro-val') && spyMetrics.querySelector('.macro-gap'),
            'macro card should wrap .macro-val and .macro-gap inside .macro-metrics');
        assert(spyGexDirect && !spyMetrics.contains(spyGexDirect) && !(spyGap && spyGap.contains(spyGexDirect)),
            'macro-gex should sit as a direct child of .macro-card outside .macro-gap');
        assert(proCss.includes('flex-direction: column;') && proCss.includes('container: macro-card / inline-size;'),
            'styles.css should define .macro-card as a vertical container-queried tile');
        assert(!/\.macro-card\s*\{\s*flex:\s*1\s+1\s+100%\s*;\s*\}/.test(proCss),
            'styles.css must not keep stale .macro-card { flex: 1 1 100%; } override');
    });

    // Portfolio view overhaul: 4-band layout, KPI summary strip, Health & Watchlist above Trade Journal.
    window.renderPositionsTable([
        { ticker: 'NVDA', shares: 10, wac: 95.0, price: 120.5, market_value_usd: 1205.0, market_value_eur: 1100.0, cost_basis_usd: 1040.0, unrealized_pnl_usd: 165.0, unrealized_pnl_pct: 15.87, session_change_pct: 2.5 },
    ]);
    const pfLayout = window.document.querySelector('#view-portfolio > .portfolio-layout');
    const pfChildrenIds = pfLayout ? [...pfLayout.children].map((el) => el.id) : [];
    const pfKpiEq = window.document.getElementById('pf-kpi-equity-main');
    const pfKpiHold = window.document.getElementById('pf-kpi-holdings-main');
    const pfKpiToday = window.document.getElementById('pf-kpi-today-main');
    const pfKpiPnl = window.document.getElementById('pf-kpi-pnl-main');
    const pfKpiCash = window.document.getElementById('pf-kpi-cash-main');
    const wlContentEl = window.document.getElementById('watchlist-content');
    check('Portfolio Overhaul: 4-band layout, KPI summary strip, and balanced Health + Watchlist row', () => {
        assert(pfLayout && !window.document.querySelector('#view-portfolio > .workspace-grid'),
            'Portfolio view should use .portfolio-layout instead of auto-fill .workspace-grid');
        assert.deepStrictEqual(
            pfChildrenIds,
            ['portfolio-kpi-strip', 'positions-card', 'portfolio-health-card', 'watchlist-card', 'trades-card'],
            `unexpected portfolio band order: ${pfChildrenIds.join(', ')}`
        );
        assert(pfKpiEq && pfKpiEq.textContent.includes('$'), `expected equity USD in KPI strip, got ${pfKpiEq && pfKpiEq.textContent}`);
        assert(pfKpiHold && pfKpiHold.textContent === '$1,205.00', `expected holdings $1,205.00, got ${pfKpiHold && pfKpiHold.textContent}`);
        assert(pfKpiToday && pfKpiToday.textContent.includes('+2.50%'), `expected Today +2.50%, got ${pfKpiToday && pfKpiToday.textContent}`);
        assert(pfKpiPnl && pfKpiPnl.textContent.includes('+$165.00'), `expected P&L +$165.00, got ${pfKpiPnl && pfKpiPnl.textContent}`);
        assert(pfKpiCash && pfKpiCash.textContent.trim().length > 0, 'cash KPI populated');
        assert(wlContentEl && wlContentEl.contains(window.document.getElementById('scan-watchlist-btn')),
            '#scan-watchlist-btn remains inside #watchlist-content');
        assert(!window.document.getElementById('refresh-analytics-btn'),
            'manual #refresh-analytics-btn should be removed (backtest auto-refreshes on Portfolio view)');
    });

    // Trade journal inline Delete button (uses gemConfirm, never native confirm)
    window.renderTrades([
        { trade_id: edBuyId, side: 'BUY', ticker: 'AVEX', shares: '10', price_usd: '15.00', eurusd_rate: '1.08',
          executed_at_utc: '2026-12-02T15:01:00Z', shares_after: '10', wac_eur_after: '13.89',
          cash_eur_before: '1000.00', cash_eur_after: '861.11' },
    ]);
    window.document.querySelector(`.trade-edit-btn[data-trade="${edBuyId}"]`).click();
    const delForm = window.document.querySelector('#trades-body .trade-edit-form');
    const delBtn = delForm && delForm.querySelector('.trade-edit-delete');
    const delFetchOrig = window.fetch;
    const delCalls = [];
    window.fetch = async (url, opts = {}) => {
        if (opts.method === 'DELETE') {
            delCalls.push(String(url));
            return { ok: true, status: 200, json: async () => ({
                status: 'success', holding_updated: true, cash_updated: true, warnings: [],
            }) };
        }
        return delFetchOrig(url, opts);
    };
    const delConfirmOrig = window.gemConfirm;
    let delConfirmSeen = '';
    window.gemConfirm = async (msg) => { delConfirmSeen = msg; return false; };
    if (delBtn) delBtn.click();
    await new Promise((r) => setTimeout(r, 20));
    const delSkippedOnCancel = delCalls.length === 0;
    window.gemConfirm = async (msg) => { delConfirmSeen = msg; return true; };
    if (delBtn) delBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    window.gemConfirm = delConfirmOrig;
    window.fetch = delFetchOrig;
    check('Trade history: inline Delete confirms via gemConfirm and sends DELETE /api/trades/{id}', () => {
        assert(delBtn, 'inline Edit form should include a Delete button');
        assert(/reverse its effect on holdings & cash/.test(delConfirmSeen), delConfirmSeen);
        assert.strictEqual(delSkippedOnCancel, true, 'cancelling confirm must not delete');
        assert.deepStrictEqual(delCalls, [`/api/trades/${edBuyId}?reverse_portfolio=true`]);
    });

    // Upgrade mock sector rotation snapshot to WARNING + held outflow to test brief/pill/KPI escalation
    const rotWarnPayload = JSON.parse(JSON.stringify(API['/api/analytics/sector_rotation']));
    rotWarnPayload.state = 'WARNING';
    rotWarnPayload.early_inflows[0].strength_score = 72;
    rotWarnPayload.early_inflows[0].flow_score = 72;
    rotWarnPayload.early_inflows[0].rs_5d_pct = '2.60';
    rotWarnPayload.early_inflows[0].rvol_5d = '1.38';
    rotWarnPayload.held_outflow_warnings = [
        { etf: 'SMH', sector: 'Semiconductors', phase: 'ROTATING_OUT', strength_score: 64, rs_5d_pct: '-2.20', rvol_5d: '1.45', tickers: ['NVDA'] },
    ];
    const origFetchForRot = window.fetch;
    window.fetch = async (url, opts = {}) => {
        if (String(url).split('?')[0] === '/api/analytics/sector_rotation') {
            return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(rotWarnPayload)) };
        }
        return origFetchForRot(url, opts);
    };
    await window.eval('fetchSectorRotation()');
    window.fetch = origFetchForRot;

    check('Sector Rotation: header pill, Today brief warning, Opportunities board, in-place sort, filter & Finder jump', () => {
        const doc = window.document;
        assert(calls.includes('GET /api/analytics/sector_rotation'), 'sector_rotation endpoint not polled');
        const pill = doc.getElementById('sector-rotation-pill');
        const container = doc.getElementById('sector-rotation-container');
        assert(pill, 'sector-rotation-pill missing');
        assert.strictEqual(pill.getAttribute('data-state'), 'WARNING');
        assert.strictEqual(container.hidden, false, 'header pill container should be visible on WARNING');
        assert(pill.classList.contains('sector-rot-warning'), 'expected sector-rot-warning class');
        assert(pill.textContent.includes('1 held'), `unexpected pill text: ${pill.textContent}`);

        // Header pill stays hidden on CALM and UNAVAILABLE
        window.updateSectorRotationPill({ available: true, state: 'CALM', rotation_index: 20 });
        assert.strictEqual(container.hidden, true, 'header pill container should hide on CALM');

        // Fail-closed on bogus/unavailable state
        window.updateSectorRotationPill({ available: true, state: 'BOGUS' });
        assert.strictEqual(pill.getAttribute('data-state'), 'UNAVAILABLE', 'unknown rotation state must fail closed');
        assert.strictEqual(container.hidden, true, 'header pill container should hide on UNAVAILABLE');
        window.updateSectorRotationPill(rotWarnPayload);

        // Today's brief includes sector outflow warning with delegated data attributes (no inline onclick)
        const briefEl = doc.getElementById('action-brief-list');
        const briefHtml = (briefEl || {}).innerHTML || '';
        assert(briefHtml.includes('Sector outflow warning (Semiconductors)'), `missing brief warning: ${briefHtml}`);
        assert(!briefHtml.includes('onclick='), `inline onclick must not appear in action brief: ${briefHtml}`);
        assert(briefHtml.includes('data-brief-action="rotation"'), 'expected delegated data-brief-action="rotation"');

        // Click pill jumps to #opportunities
        pill.click();
        assert(!doc.getElementById('view-opportunities').hidden, 'clicking rotation pill should open Opportunities');

        // KPI strip & 7-column, 15-row table
        assert(doc.getElementById('rot-kpi-strength-val').textContent.includes('68 / 100'));
        // Merged headline card: size -> direction -> 5D trend; posture folded into the sub-line
        assert(!doc.getElementById('rot-kpi-tilt-val'), 'separate Market posture card should be merged into the headline');
        assert.strictEqual(doc.querySelectorAll('#sector-rotation-kpis .rot-kpi-card').length, 2, 'expected 2 KPI cards (rotation + exposure)');
        assert(doc.getElementById('rot-kpi-direction').textContent.includes('toward Defensives'), `direction: ${doc.getElementById('rot-kpi-direction').textContent}`);
        const kpiTrend = doc.getElementById('rot-kpi-trend');
        assert(!kpiTrend.hidden && kpiTrend.textContent.includes('▲') && kpiTrend.textContent.includes('+16'), `trend chip: ${kpiTrend.textContent}`);
        assert(doc.getElementById('rot-kpi-strength-sub').textContent.includes('Defensive shift'), 'posture should appear in headline sub-line');
        assert(doc.getElementById('rot-kpi-exposure-val').textContent.includes('1 held warning'));
        assert(!doc.getElementById('sector-rotation-ribbon'), 'redundant ribbon element should be removed');
        assert.strictEqual(doc.querySelectorAll('#sector-rotation-table thead th').length, 8, 'expected 8 table columns');
        const tbody = doc.getElementById('sector-rotation-tbody');
        assert.strictEqual(tbody.querySelectorAll('tr[data-rot-sector]').length, 15, 'expected all 15 sector rows');
        // Signed Flow column (default sort, descending): inflows on top, outflows at bottom
        const flowRows = [...tbody.querySelectorAll('tr[data-rot-sector]')];
        assert.strictEqual(flowRows[0].getAttribute('data-rot-sector'), 'Biotech', 'strongest inflow should sort first');
        assert.strictEqual(flowRows[flowRows.length - 1].getAttribute('data-rot-sector'), 'Semiconductors', 'strongest outflow should sort last');
        const smhRow = tbody.querySelector('tr[data-rot-sector="Semiconductors"]');
        assert(smhRow.cells[2].textContent.includes('\u221260'), `outflow must show the signed 3-day average, got: ${smhRow.cells[2].textContent}`);
        assert(smhRow.cells[2].getAttribute('title').includes('3-day avg; today \u221264'), `flow tooltip should show basis + raw: ${smhRow.cells[2].getAttribute('title')}`);
        assert(smhRow.cells[2].querySelector('.rot-flow-fill.outflow'), 'outflow bar should be red/left');
        assert(smhRow.cells[3].querySelector('svg.rot-spark.falling polyline'), 'falling sparkline expected for SMH');
        assert(smhRow.cells[3].textContent.includes('▼') && smhRow.cells[3].textContent.includes('\u221244'), `SMH trend: ${smhRow.cells[3].textContent}`);
        assert.strictEqual(smhRow.cells[3].querySelectorAll('svg polyline').length, 2, 'null history point should split the sparkline');
        // Self-normalised (RRG-style) basis wins over 3-day/raw when present
        const xleRow = tbody.querySelector('tr[data-rot-sector="Energy"]');
        assert(xleRow.cells[2].textContent.includes('\u221212'), `Energy shows flow_scaled: ${xleRow.cells[2].textContent}`);
        const xleTip = xleRow.cells[2].getAttribute('title');
        assert(xleTip.includes('RS-Ratio 99.64') && xleTip.includes('Improving'), `scaled tooltip: ${xleTip}`);
        assert(xleRow.cells[3].textContent.includes('▲') && xleRow.cells[3].textContent.includes('+54'), `Energy momentum: ${xleRow.cells[3].textContent}`);
        assert(xleRow.cells[3].getAttribute('title').includes('RS-Momentum 101.62'), 'momentum tooltip shows RS-Momentum');
        assert(xleRow.cells[3].querySelector('svg.rot-spark.rising polyline'), 'scaled history drives the sparkline');
        const xlcRow = tbody.querySelector('tr[data-rot-sector="Communication Services"]');
        assert(xlcRow.cells[3].textContent.includes('▼') && xlcRow.cells[3].textContent.includes('\u221240'), `XLC momentum: ${xlcRow.cells[3].textContent}`);
        // Rotation map: one series per sector with RRG data, coloured by quadrant, click focuses the table row
        const rrgSvg = doc.querySelector('#sector-rotation-map svg.rrg-chart');
        assert(rrgSvg, 'rotation map SVG should render');
        assert.strictEqual(rrgSvg.querySelectorAll('g.rrg-series').length, 4, 'expected 4 RRG series (sectors with rrg_tail)');
        for (const [sec, cls] of [['Aerospace & Defense', 'rrg-leading'], ['Utilities', 'rrg-weakening'], ['Communication Services', 'rrg-lagging'], ['Energy', 'rrg-improving']]) {
            const g = rrgSvg.querySelector(`g.rrg-series[data-rot-rrg-sector="${sec}"]`);
            assert(g && g.classList.contains(cls), `${sec} should be in ${cls}`);
            assert.strictEqual(g.getAttribute('tabindex'), '0', 'map points must be keyboard focusable');
        }
        assert.strictEqual(rrgSvg.querySelectorAll('g.rrg-series[data-rot-rrg-sector="Energy"] .rrg-tail-dot').length, 2, 'tail dots for prior sessions');
        assert(rrgSvg.getAttribute('aria-label').includes('Improving: Energy'), `map summary: ${rrgSvg.getAttribute('aria-label')}`);
        assert.strictEqual(rrgSvg.querySelectorAll('rect.rrg-quad').length, 4, 'four quadrant backgrounds');
        // Drawn at real pixel size (width attr == viewBox width, no CSS stretch) so 12px labels stay 12px
        const vb = rrgSvg.getAttribute('viewBox').split(' ');
        assert.strictEqual(rrgSvg.getAttribute('width'), vb[2], 'svg width must equal viewBox width (no scaling)');
        assert.strictEqual(rrgSvg.getAttribute('height'), vb[3], 'svg height must equal viewBox height (no scaling)');
        // Default view: dot + direction arrowhead, no lines; the full 10-session trail lives in a hidden .rrg-trail group
        const energyG = rrgSvg.querySelector('g.rrg-series[data-rot-rrg-sector="Energy"]');
        assert(energyG.querySelector(':scope > polygon.rrg-arrow'), 'each moving sector shows a direction arrowhead');
        assert.strictEqual(rrgSvg.querySelectorAll('.rrg-stub').length, 0, 'no stub lines');
        assert.strictEqual(energyG.querySelectorAll(':scope > polyline').length, 0, 'tail polyline must sit inside .rrg-trail');
        // Labels never overlap each other
        const lbox = [...rrgSvg.querySelectorAll('text.rrg-label')].map((t) => {
            const x = Number(t.getAttribute('x')); const y = Number(t.getAttribute('y'));
            const w = t.textContent.length * 7 + 4;
            return { x0: t.getAttribute('text-anchor') === 'end' ? x - w : x, x1: t.getAttribute('text-anchor') === 'end' ? x : x + w, y0: y - 10, y1: y + 3 };
        });
        lbox.forEach((a, i) => lbox.slice(i + 1).forEach((b) => {
            assert(!(a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0), 'map labels must not overlap');
        }));
        assert(energyG.querySelector('g.rrg-trail polyline.rrg-tail'), 'full trail is kept for hover / toggle');
        const trailsToggle = doc.getElementById('sector-rotation-map-trails');
        const mapHost = doc.getElementById('sector-rotation-map');
        assert(trailsToggle && !trailsToggle.checked && !mapHost.classList.contains('show-trails'), 'trails off by default');
        trailsToggle.checked = true;
        trailsToggle.dispatchEvent(new window.Event('change', { bubbles: true }));
        assert(mapHost.classList.contains('show-trails'), 'toggle shows all trails');
        assert.strictEqual(window.localStorage.getItem('gem_rot_map_trails'), '1', 'trail preference persists');
        trailsToggle.checked = false;
        trailsToggle.dispatchEvent(new window.Event('change', { bubbles: true }));
        assert(!mapHost.classList.contains('show-trails'));
        assert.strictEqual(window.localStorage.getItem('gem_rot_map_trails'), '0');
        rrgSvg.querySelector('g.rrg-series[data-rot-rrg-sector="Energy"] .rrg-head').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
        assert.strictEqual(doc.activeElement, xleRow, 'clicking a map point focuses its table row');
        assert(xleRow.classList.contains('rot-row-flash'), 'focused row flashes');
        // Malformed inputs: blank/null tail values are dropped (no bogus point at the edge); unknown quadrant keys fail closed
        const bad = JSON.parse(JSON.stringify(rotWarnPayload));
        const badXle = bad.sectors.find((s) => s.etf === 'XLE');
        badXle.rrg_tail = [[null, '100.10'], ['', '99.90'], ['99.64', '101.62']];
        const badXlc = bad.sectors.find((s) => s.etf === 'XLC');
        badXlc.rrg_quadrant = 'constructor';
        window.renderSectorRotationPanel(bad);
        const badSvg = doc.querySelector('#sector-rotation-map svg.rrg-chart');
        assert.strictEqual(badSvg.querySelectorAll('g.rrg-series[data-rot-rrg-sector="Energy"] .rrg-tail-dot').length, 0, 'blank tail values must be dropped, leaving only the head');
        assert(!badSvg.innerHTML.includes('NaN'), 'no NaN coordinates in the map');
        const ticks = [...badSvg.querySelectorAll('text.rrg-tick')].map((t) => t.textContent);
        assert(!ticks.some((t) => t.includes('0.0') && Number(t) < 50), `axis must not stretch to a bogus 0 point: ${ticks.join(',')}`);
        assert(doc.querySelector('g.rrg-series[data-rot-rrg-sector="Communication Services"]').classList.contains('rrg-neutral'), 'unknown quadrant renders as neutral');
        const badXlcTip = tbody.querySelector('tr[data-rot-sector="Communication Services"]').cells[2].getAttribute('title');
        assert(!badXlcTip.includes('undefined') && badXlcTip.includes('RS-Ratio 98.50 · —'), `unknown quadrant tooltip: ${badXlcTip}`);
        window.renderSectorRotationPanel(rotWarnPayload);
        const xbiRow = tbody.querySelector('tr[data-rot-sector="Biotech"]');
        assert(xbiRow.cells[2].textContent.includes('+72'), 'without flow_score_3d the raw flow_score is shown');
        assert(xbiRow.cells[2].getAttribute('title').includes('today only'), 'raw fallback must be labelled in the tooltip');
        assert(xbiRow.cells[3].textContent.includes('▲') && xbiRow.cells[3].textContent.includes('+32'));
        const xlfRow = tbody.querySelector('tr[data-rot-sector="Financials"]');
        assert(!xlfRow.cells[3].querySelector('svg'), 'rows without history render no sparkline');
        assert(xlfRow.cells[3].textContent.includes('—'), 'rows without history show a dash');
        // Balanced tilt falls back to the top GICS inflow sector
        const balanced = JSON.parse(JSON.stringify(rotWarnPayload));
        balanced.macro_tilt = 'BALANCED';
        balanced.rotation_index_delta_5d = null;
        window.renderSectorRotationPanel(balanced);
        assert(doc.getElementById('rot-kpi-direction').textContent.includes('led by Healthcare'), `balanced direction: ${doc.getElementById('rot-kpi-direction').textContent}`);
        assert(doc.getElementById('rot-kpi-trend').hidden, 'trend chip hidden without prior index');
        window.renderSectorRotationPanel(rotWarnPayload);
        assert.strictEqual(tbody.querySelector('tr[data-rot-sector="Biotech"]').getAttribute('tabindex'), '-1', 'rows need tabindex=-1 for focus');

        // Unavailable held sector shows in Exposure KPI
        const staleStatus = JSON.parse(JSON.stringify(rotWarnPayload));
        staleStatus.held_outflow_warnings = [];
        staleStatus.unavailable_held_sectors = ['Semiconductors'];
        window.renderSectorRotationPanel(staleStatus);
        assert(doc.getElementById('rot-kpi-exposure-val').textContent.includes('stale'), 'expected stale held sector warning');
        assert(doc.getElementById('rot-kpi-exposure-sub').textContent.includes('Semiconductors'), 'expected stale sector name');
        window.renderSectorRotationPanel(rotWarnPayload);

        // In-place sort preserves row identity and sets aria-sort only on active th
        const origRow = tbody.querySelector('tr[data-rot-sector="Biotech"]');
        const secSortBtn = doc.querySelector('#sector-rotation-table button[data-rot-sort="sector"]');
        secSortBtn.click();
        const sortedHeaders = [...doc.querySelectorAll('#sector-rotation-table thead th[aria-sort]')];
        assert.strictEqual(sortedHeaders.length, 1, 'exactly one header should have aria-sort');
        assert.strictEqual(sortedHeaders[0].getAttribute('aria-sort'), 'ascending');
        assert.strictEqual(tbody.querySelector('tr[data-rot-sector="Biotech"]'), origRow, 'sort must move existing TR nodes in place');

        // Filter pills
        doc.querySelector('[data-rot-filter="themes"]').click();
        assert.strictEqual(tbody.querySelectorAll('tr[data-rot-sector]').length, 4, 'Themes filter should show 4 ETFs');
        assert.strictEqual(doc.querySelectorAll('#sector-rotation-map g.rrg-series').length, 1, 'map follows the table filter (only ITA has RRG data among themes)');
        doc.querySelector('[data-rot-filter="signals"]').click();
        const sigRows = tbody.querySelectorAll('tr[data-rot-sector]').length;
        assert(sigRows >= 4 && sigRows < 15, `In/Out filter should show only rotating rows, got ${sigRows}`);
        doc.querySelector('[data-rot-filter="all"]').click();
        assert.strictEqual(tbody.querySelectorAll('tr[data-rot-sector]').length, 15);

        // Filter Finder pre-populates option before setting .value
        window.filterFinderFromRotation('Biotech');
        const scoutSel = doc.getElementById('scout-modal-sector-filter');
        assert.strictEqual(scoutSel.value, 'Biotech', `expected Biotech selected in Stock Finder, got ${scoutSel.value}`);

        // Tuning & 5D alert performance drawer
        assert(doc.getElementById('rot-tuning-summary-perf').textContent.includes('75.0%'), 'missing 5D hit rate in drawer summary');
        assert(doc.getElementById('rot-tuning-mode-badge').textContent.includes('Tuned (1)'), 'missing Tuned badge');
        assert(doc.getElementById('rot-tuning-pending-badge').textContent.includes('1 tuning suggestion'), 'missing pending tuning badge');
        assert.strictEqual(doc.querySelectorAll('#sector-rotation-perf-grid .rot-perf-card').length, 3, 'expected 3 alert performance bucket cards');
        const customChip = doc.querySelector('.rot-threshold-chip.is-custom[data-rot-param="held_outflow_min_strength"]');
        assert(customChip, 'custom threshold chip should be highlighted');
        assert(customChip.textContent.includes('Held outflow min strength'), `expected human-readable label, got: ${customChip.textContent}`);
        assert.strictEqual(doc.getElementById('sector-rotation-reset-thresholds-btn').disabled, false, 'reset button should be enabled when custom thresholds exist');
    });

    // Reset button error re-enables button
    const errFetchOrig = window.fetch;
    window.fetch = async (url, opts = {}) => {
        if (String(url).split('?')[0] === '/api/analytics/sector_rotation/thresholds/reset') {
            return { ok: false, status: 500, json: async () => ({ detail: 'boom' }) };
        }
        return errFetchOrig(url, opts);
    };
    const rotResetBtn = window.document.getElementById('sector-rotation-reset-thresholds-btn');
    if (rotResetBtn) rotResetBtn.click();
    await new Promise((r) => setTimeout(r, 30));
    const resetDisabledAfterErr = rotResetBtn ? rotResetBtn.disabled : true;
    window.fetch = errFetchOrig;

    // Reset thresholds button + AI Council rotation_tuning proposal card lifecycle
    if (rotResetBtn) rotResetBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    const badgeAfterReset = window.document.getElementById('rot-tuning-mode-badge').textContent.trim();
    const rotApplyFetchOrig = window.fetch;
    window.fetch = async (url, opts = {}) => {
        if (String(url).split('?')[0] === '/api/analytics/sector_rotation') {
            const afterData = JSON.parse(JSON.stringify(API['/api/analytics/sector_rotation']));
            afterData.thresholds.custom_keys = [];
            afterData.thresholds.custom_count = 0;
            afterData.pending_tuning_proposals = [];
            return { ok: true, status: 200, json: async () => afterData };
        }
        return rotApplyFetchOrig(url, opts);
    };
    window.chatUI.renderImprovementProposals(API['/api/analytics/sector_rotation'].pending_tuning_proposals);
    const rotCard = window.document.querySelector('.improvement-card[data-improvement-id="imp-rot-1"]');
    if (rotCard) rotCard.querySelector('.proposal-apply').click();
    await new Promise((r) => setTimeout(r, 40));
    window.fetch = rotApplyFetchOrig;

    // ROTATION_TUNE bullet renders pill without spurious Arm button
    const fakeList = window.document.createElement('ul');
    const fakeLi = window.document.createElement('li');
    fakeLi.textContent = '[ROTATION_TUNE] held_outflow_min_strength=60 — Raise NVDA sector threshold above $120.';
    fakeList.appendChild(fakeLi);
    window.chatUI._decorateRecommendationItems(fakeList);

    check('Sector Rotation tuning: Reset error recovery, Defaults badge, plain summary card & ROTATION_TUNE pill without Arm', () => {
        assert.strictEqual(resetDisabledAfterErr, false, 'reset button must re-enable after error');
        assert(calls.includes('POST /api/analytics/sector_rotation/thresholds/reset'), 'reset thresholds endpoint not called');
        assert.strictEqual(badgeAfterReset, 'Defaults');
        assert.strictEqual(window.document.getElementById('rot-tuning-mode-badge').textContent.trim(), 'Defaults');
        assert(rotCard, 'rotation_tuning approval card did not render');
        assert(rotCard.querySelector('.proposal-summary'), 'expected plain .proposal-summary div');
        assert(!rotCard.querySelector('textarea.improvement-text'), 'rotation_tuning card should not render read-only textarea');
        assert(rotCard.textContent.includes('Defensive shift min index: 45 → 55'), `human-readable delta missing: ${rotCard.textContent}`);
        assert.strictEqual(rotCard.dataset.state, 'applied', `expected applied state, got ${rotCard.dataset.state}`);
        assert(calls.includes('POST /api/improvements/imp-rot-1/apply'), 'apply endpoint not called');
        assert(fakeLi.querySelector('.action-pill.action-rule'), 'ROTATION_TUNE pill missing');
        assert(!fakeLi.querySelector('.reco-action-btn.arm-trigger'), 'ROTATION_TUNE must not render spurious Arm button');
    });

    check('Session auth wrapper: attaches X-GEM-Session on same-origin POST only', () => {
        const seen = [];
        const dom2 = new JSDOM('<!DOCTYPE html><html><head><meta name="gem-session-token" content="tok-test-123"></head><body></body></html>', {
            runScripts: 'dangerously',
            url: 'http://127.0.0.1:8000/',
        });
        dom2.window.fetch = (url, init) => {
            seen.push({ url: String(url), init: init || {} });
            return Promise.resolve({ ok: true, json: async () => ({}) });
        };
        const pSrc = read(path.join(staticDir, 'portfolio.js'));
        const s = dom2.window.document.createElement('script');
        s.textContent = pSrc;
        dom2.window.document.body.appendChild(s);
        dom2.window.fetch('/api/basket', { method: 'POST', body: '{}' });
        dom2.window.fetch('/api/basket', { method: 'GET' });
        dom2.window.fetch('https://example.com/api/basket', { method: 'POST', body: '{}' });
        dom2.window.close();
        const getHdr = (entry, name) => {
            const h = entry.init.headers;
            if (!h) return null;
            if (typeof h.get === 'function') return h.get(name);
            const k = Object.keys(h).find((x) => x.toLowerCase() === name.toLowerCase());
            return k ? h[k] : null;
        };
        assert.strictEqual(getHdr(seen[0], 'X-GEM-Session'), 'tok-test-123', 'same-origin POST must carry token');
        assert.strictEqual(getHdr(seen[1], 'X-GEM-Session'), null, 'GET must not carry token');
        assert.strictEqual(getHdr(seen[2], 'X-GEM-Session'), null, 'cross-origin POST must not carry token');
    });

    const nonChatDashboardScripts = dashboardScripts.filter((f) => f !== 'modern_ui.js' && f !== 'portfolio.js');
    check('Delegated actions: dashboard feature modules have zero inline onclick handlers and preserve data-* attributes', () => {
        for (const f of nonChatDashboardScripts) {
            const src = read(path.join(staticDir, f));
            assert(!/\bonclick\s*=\s*["']/i.test(src), `${f} must not emit inline onclick HTML attributes`);
        }
        for (const id of ['market-tbody', 'alerts-content', 'alert-rules-list', 'scout-categories-container', 'execution-plan-modal-body']) {
            const el = window.document.getElementById(id);
            if (el) assert(!/\bonclick\s*=/i.test(el.innerHTML), `#${id} must not contain inline onclick`);
        }
        assert(window.document._gemDelegatedActionsBound === true, 'global delegated click listener must be bound');
    });

    check('Batch 3 invariants: [hidden] CSS rule, first-click settings popover, no 2-arg classList.toggle, chat font floor', () => {
        const cssText = read(path.join(staticDir, 'styles.css'));
        assert(/\[hidden\]\s*\{[^}]*display:\s*none\s*!important/i.test(cssText), 'styles.css must enforce [hidden] { display: none !important; }');

        for (const f of nonChatDashboardScripts) {
            const src = read(path.join(staticDir, f));
            assert(!/\.classList\.toggle\([^,)]+,/.test(src), `${f} must not use 2-arg classList.toggle`);
        }

        const gearBtn = window.document.getElementById('settings-gear-btn');
        const popover = window.document.getElementById('settings-popover');
        assert(gearBtn && popover, 'settings popover elements must exist');
        const st = window.document.createElement('style');
        st.textContent = '.settings-popover { display: none; }';
        window.document.head.appendChild(st);
        popover.style.display = '';
        gearBtn.click();
        assert.strictEqual(popover.style.display, 'block', 'settings popover must open on first click');
        assert.strictEqual(gearBtn.getAttribute('aria-expanded'), 'true', 'aria-expanded must become true');
        gearBtn.click();
        assert.strictEqual(popover.style.display, 'none', 'settings popover must close on second click');
        assert.strictEqual(gearBtn.getAttribute('aria-expanded'), 'false', 'aria-expanded must become false');
        st.remove();

        const modernSrc = read(path.join(staticDir, 'modern_ui.js'));
        assert(/Math\.max\(0\.86,/.test(modernSrc), '_applyChatFontSize must enforce >= 0.86rem floor');
    });

    check('Positions Sector column: renders sector ETF, strength bar/score, unmapped —, 10-cell footer, and sorts by flow_score', () => {
        const hdrBtn = window.document.querySelector('#positions-table thead th button[data-pos-sort="sector"]');
        assert(hdrBtn, 'Sector sortable column button must exist in #positions-table thead');
        assert.strictEqual(hdrBtn.getAttribute('aria-description'), 'Sortable');

        window.eval("localStorage.removeItem('gem_positions_sort'); _posSort = null;");
        window.renderPositionsTable([
            { ticker: 'UMAC', shares: 10, wac: 10, price: 12, market_value_usd: 120, market_value_eur: 110 },
            { ticker: 'REGN', shares: 1, wac: 500, price: 600, market_value_usd: 600, market_value_eur: 550 },
            { ticker: 'AKAM', shares: 2, wac: 90, price: 95, market_value_usd: 190, market_value_eur: 175 },
            { ticker: 'ZZZZ', shares: 5, wac: 20, price: 22, market_value_usd: 110, market_value_eur: 100 },
        ]);
        window.renderSectorRotationPanel({
            available: true,
            state: 'WATCH',
            as_of_date: '2026-12-02',
            rotation_index: 54,
            intensity_label: 'MODERATE',
            spread_5d_pct: '3.20',
            macro_tilt: 'RISK_ON',
            defensive_tilt_5d_pct: '-1.50',
            gics_available: 11,
            gics_total: 11,
            benchmark: { symbol: 'SPY', ret_5d_pct: '0.50' },
            sectors: [
                { etf: 'ITA', sector: 'Aerospace & Defense', short_label: 'Defense', phase: 'ROTATING_IN', strength_score: 74, flow_score: 74, rs_5d_pct: '2.40', rs_20d_pct: '0.10', rvol_5d: '1.35', held_tickers: ['UMAC'], watchlist_tickers: [] },
                { etf: 'XBI', sector: 'Biotech', short_label: 'Biotech', phase: 'ROTATING_OUT', strength_score: 62, flow_score: -62, rs_5d_pct: '-1.80', rs_20d_pct: '1.20', rvol_5d: '1.20', held_tickers: ['REGN'], watchlist_tickers: [] },
            ],
            ticker_sectors: {
                UMAC: { sector: 'Aerospace & Defense', short_label: 'Defense', etf: 'ITA', phase: 'ROTATING_IN', strength_score: 74, flow_score: 74, flow_score_3d: 70, flow_scaled: 66, momentum_scaled: -30, rrg_quadrant: 'WEAKENING', flow_delta_5d: 21, rs_5d_pct: '2.40', rvol_5d: '1.35', available: true },
                REGN: { sector: 'Biotech', short_label: 'Biotech', etf: 'XBI', phase: 'ROTATING_OUT', strength_score: 62, flow_score: -62, rs_5d_pct: '-1.80', rvol_5d: '1.20', available: true },
                AKAM: { sector: 'Technology', short_label: 'Tech', etf: 'XLK', phase: 'LEADING', strength_score: 30, flow_score: 30, flow_score_3d: 24, flow_delta_5d: 9, rs_5d_pct: '0.90', rvol_5d: '1.00', available: true },
                ZZZZ: { sector: 'Other', short_label: 'Other', etf: null, phase: null, strength_score: null, flow_score: null, rs_5d_pct: null, rvol_5d: null, available: false },
            },
        });
        const footCells = window.document.querySelectorAll('#portfolio-positions-foot tr.positions-total-row:first-child td').length;
        assert.strictEqual(footCells, 10, `expected 10 footer cells, got ${footCells}`);

        const umacCell = window.document.querySelector('#portfolio-positions-body tr[data-ticker="UMAC"]').cells[8];
        assert(umacCell.textContent.includes('Defense') && umacCell.textContent.includes('ITA') && umacCell.textContent.includes('+66'), `UMAC sector cell: ${umacCell.textContent}`);
        assert(umacCell.querySelector('.rot-flow-fill.inflow'), 'UMAC should show inflow (right-growing) flow bar');
        assert(umacCell.querySelector('.pos-sector-score').textContent.includes('+66'), `UMAC shows self-normalised flow: ${umacCell.textContent}`);
        assert(umacCell.getAttribute('title').includes('vs own history, Weakening'), `UMAC tooltip: ${umacCell.getAttribute('title')}`);
        const umacTrend = umacCell.querySelector('.pos-sector-trend');
        assert(umacTrend && umacTrend.textContent.includes('▼') && umacTrend.textContent.includes('\u221230'), `UMAC momentum overrides 5D delta: ${umacCell.textContent}`);
        const regnCell = window.document.querySelector('#portfolio-positions-body tr[data-ticker="REGN"]').cells[8];
        assert(regnCell.querySelector('.pos-sector-score').textContent.includes('\u221262'), `REGN outflow must be signed: ${regnCell.textContent}`);
        assert(regnCell.querySelector('.rot-flow-fill.outflow'), 'REGN should show outflow (left-growing) flow bar');
        assert(!regnCell.querySelector('.pos-sector-trend'), 'no trend chip without flow_delta_5d');
        // 3-day-average basis with the flow_delta_5d trend fallback (no flow_scaled / momentum_scaled)
        const akamCell = window.document.querySelector('#portfolio-positions-body tr[data-ticker="AKAM"]').cells[8];
        assert(akamCell.querySelector('.pos-sector-score').textContent.includes('+24'), `AKAM shows 3-day-average flow: ${akamCell.textContent}`);
        assert(akamCell.getAttribute('title').includes('3-day avg, today +30'), `AKAM tooltip: ${akamCell.getAttribute('title')}`);
        const akamTrend = akamCell.querySelector('.pos-sector-trend');
        assert(akamTrend && akamTrend.textContent.includes('▲') && akamTrend.textContent.includes('+9'), `AKAM 5D delta fallback: ${akamCell.textContent}`);
        assert(akamCell.getAttribute('title').includes('5D trend rising +9'), `AKAM tooltip names the 5D trend: ${akamCell.getAttribute('title')}`);
        const zzzCell = window.document.querySelector('#portfolio-positions-body tr[data-ticker="ZZZZ"]').cells[8];
        assert.strictEqual(zzzCell.textContent.trim(), '—', 'unmapped ticker should show —');

        const order = () => [...window.document.querySelectorAll('#portfolio-positions-body tr[data-ticker]')].map((r) => r.dataset.ticker).join(' ');
        hdrBtn.click(); // desc: highest displayed flow first (UMAC +66 scaled, AKAM +24 3-day, REGN -62 raw), unmapped last
        assert.strictEqual(order(), 'UMAC AKAM REGN ZZZZ');
        hdrBtn.click(); // asc: weakest displayed flow first, unmapped last
        assert.strictEqual(order(), 'REGN AKAM UMAC ZZZZ');
        hdrBtn.click(); // reset to own order
        window.eval("localStorage.removeItem('gem_positions_sort'); _posSort = null;");
    });

    await (async () => {
        const banner = window.document.getElementById('daily-review-banner');
        const summary = window.document.getElementById('daily-review-banner-summary');
        const openBtn = window.document.getElementById('daily-review-open-btn');
        const dismissBtn = window.document.getElementById('daily-review-dismiss-btn');
        const initiallyVisible = Boolean(banner && !banner.classList.contains('hidden'));
        const summaryText = summary ? summary.textContent : '';
        if (openBtn) {
            openBtn.click();
            await new Promise((r) => setTimeout(r, 30));
        }
        const chatOpened = Boolean(window.document.getElementById('chat-window')?.classList.contains('active'));
        const digestRendered = Boolean(window.document.getElementById('chat-messages')?.textContent.includes('Tighten UMAC trailing stop.'));
        if (dismissBtn) {
            dismissBtn.click();
            await new Promise((r) => setTimeout(r, 30));
        }
        const dismissedHidden = Boolean(banner && banner.classList.contains('hidden'));
        check('Daily Review Ready banner renders summary, opens digest in AI Council, and dismisses via POST', () => {
            assert.strictEqual(initiallyVisible, true, '#daily-review-banner should be visible when banner_visible=true');
            assert(summaryText.includes('2026-12-22') && summaryText.includes('1 pending proposal'), `Unexpected banner summary: ${summaryText}`);
            assert.strictEqual(chatOpened, true, 'Clicking View Review & Proposals should open docked AI Council');
            assert.strictEqual(digestRendered, true, 'Daily review digest should render inside AI Council chat');
            assert.strictEqual(dismissedHidden, true, 'Clicking dismiss should hide #daily-review-banner');
            assert(calls.includes('POST /api/review/daily/dismiss'), 'Expected POST /api/review/daily/dismiss on dismiss click');
        });
    })();

    await (async () => {
        const tailBtn = window.document.getElementById('colab-run-tail-risk-btn');
        const wfBtn = window.document.getElementById('colab-run-gpu-walk-forward-btn');
        const tailCard = window.document.getElementById('colab-tail-risk-card');
        const tailKpis = window.document.getElementById('colab-tail-risk-kpis');
        const tailTbody = window.document.getElementById('colab-tail-risk-tbody');
        const wfMeta = window.document.getElementById('colab-walk-forward-meta');
        window.renderWalkForwardMeta(null, {
            baseline_metrics: { sharpe_ratio: 0.86 },
            candidate_metrics: { sharpe_ratio: 1.11 },
            statistical_validation: { grid_size: 180, deflated_sharpe_prob: 0.74, bootstrap_p_value: 0.04 },
        });
        if (tailBtn) tailBtn.click();
        if (wfBtn) wfBtn.click();
        await new Promise((r) => setTimeout(r, 30));
        check('GPU Colab prototypes: Tail Risk card, DSR backtest meta, and T4 job triggers wire cleanly', () => {
            assert(tailBtn && wfBtn, 'GPU Colab trigger buttons missing');
            assert(tailCard && !tailCard.hidden, '#colab-tail-risk-card should be visible when tail_risk artifact is loaded');
            assert(tailKpis && tailKpis.textContent.includes('-33.4%') && tailKpis.textContent.includes('-49.8%'), `Missing CVaR KPIs: ${tailKpis && tailKpis.textContent}`);
            assert(tailTbody && tailTbody.textContent.includes('UMAC') && tailTbody.textContent.includes('10.4%'), `Missing UMAC trim-15 reduction: ${tailTbody && tailTbody.textContent}`);
            assert(wfMeta && wfMeta.textContent.includes('180 combos') && wfMeta.textContent.includes('DSR 74%') && wfMeta.textContent.includes('p=0.04'), `Unexpected WF meta: ${wfMeta && wfMeta.textContent}`);
            const trPost = colabJobPosts.find((p) => p.path === '/api/colab/jobs/tail_risk');
            const wfPost = colabJobPosts.find((p) => p.path === '/api/colab/jobs/walk_forward');
            assert(trPost && trPost.body && trPost.body.options && trPost.body.options.n_paths === 100000, 'Expected POST /api/colab/jobs/tail_risk with n_paths=100000');
            assert(wfPost && wfPost.body && wfPost.body.options && wfPost.body.options.gpu_grid === true, 'Expected POST /api/colab/jobs/walk_forward with gpu_grid=true');
        });

        const viewWfBtn = window.document.getElementById('colab-view-walk-forward-btn');
        const wfCard = window.document.getElementById('colab-walk-forward-card');
        const wfTbody = window.document.getElementById('colab-wf-tbody');
        const schedToggle = window.document.getElementById('colab-auto-schedule-toggle');
        const schedStatus = window.document.getElementById('colab-schedule-status-text');
        const hmmBtn = window.document.getElementById('colab-run-regime-hmm-btn');
        const hmmCard = window.document.getElementById('colab-regime-hmm-card');
        const hmmBars = window.document.getElementById('colab-hmm-bars');
        const briefList = window.document.getElementById('action-brief-list');
        if (typeof window.renderActionBrief === 'function') {
            window.renderActionBrief({}, {
                colab_regime_hmm: {
                    loaded: true,
                    fresh: true,
                    current_state: 'HIGH_VOL_STRESS',
                    p_stress_or_crisis_5d_pct: 48.5,
                    avg_corr_20d: 0.76,
                    corr_zscore: 2.3,
                    correlation_spike_warning: true,
                    stress_early_warning: true,
                },
            });
        }
        // Read now: a background poll during the wait below re-renders the brief from the mock API.
        const hmmBriefText = briefList ? briefList.textContent : '';
        if (viewWfBtn) viewWfBtn.click();
        if (hmmBtn) hmmBtn.click();
        if (schedToggle) {
            schedToggle.checked = true;
            schedToggle.dispatchEvent(new window.Event('change', { bubbles: true }));
        }
        await new Promise((r) => setTimeout(r, 40));
        check('Research UI redesign: 7 semantic cards, View Results backtest card, HMM state bars, Today warning, and session auto-schedule', () => {
            const cards = window.document.querySelectorAll('#research-content article.colab-card');
            assert.strictEqual(cards.length, 7, `Expected 7 organized Research cards, got ${cards.length}`);
            ['vol_surface', 'sec_nlp', 'tail_risk', 'regime_hmm', 'quant_scout'].forEach((job) => {
                const cbs = window.document.querySelectorAll(`.colab-sched-job-cb[data-sched-job="${job}"]`);
                assert(cbs.length === 1 && cbs[0].closest(`[data-colab-card="${job}"]`), `${job} should have one Auto checkbox, on its own card`);
            });
            assert(wfCard && !wfCard.hidden, '#colab-walk-forward-card should reveal after clicking View Results');
            assert(wfTbody && wfTbody.textContent.includes('Sharpe Ratio (Stitched OOS)'), `Missing stitched OOS metrics table in backtest card: ${wfTbody && wfTbody.textContent}`);
            assert(wfTbody && wfTbody.textContent.includes('Modal Holdout Sharpe (Untouched)'), `Missing untouched modal holdout row in backtest card: ${wfTbody && wfTbody.textContent}`);
            const wfKpis = window.document.getElementById('colab-wf-kpis');
            assert(wfKpis && wfKpis.textContent.includes('Proposal Gate') && wfKpis.textContent.includes('Modal Holdout Sharpe'), `Missing Proposal Gate / Modal Holdout KPIs: ${wfKpis && wfKpis.textContent}`);
            assert(hmmCard && !hmmCard.hidden, '#colab-regime-hmm-card should be visible when regime_hmm artifact is loaded');
            assert(hmmBars && hmmBars.querySelectorAll('.colab-hmm-bar-item').length === 4, 'Expected 4 HMM state probability bars');
            assert(hmmBriefText.includes('HMM Regime Early Warning'), `Expected HMM early warning in Today brief: ${hmmBriefText}`);
            const hmmPost = colabJobPosts.find((p) => p.path === '/api/colab/jobs/regime_hmm');
            assert(hmmPost, 'Expected POST /api/colab/jobs/regime_hmm on Regime HMM click');
            const schedPost = colabJobPosts.find((p) => p.path === '/api/colab/schedule');
            assert(schedPost && schedPost.body && schedPost.body.enabled === true, 'Expected POST /api/colab/schedule with enabled=true');
            assert(schedStatus && schedStatus.textContent.includes('Active'), `Expected Active schedule status, got: ${schedStatus && schedStatus.textContent}`);
        });

        // ── Trader Workflow, Freshness & Recommendation Clarity (Consolidated Stage) ──
        // 1. Degraded portfolio banner sits outside collapsed holdings editor and surfaces on Today
        window.PortfolioPanel.markPortfolioDegraded('SQLite read error (HTTP 503)');
        const degBanner = window.document.getElementById('portfolio-degraded-banner');
        const collapsedEditor = window.document.getElementById('holdings-editor-panel');
        const cmdDegPill = window.document.getElementById('cmd-degraded-pill');
        const degOutsideCollapsed = Boolean(degBanner && collapsedEditor && !collapsedEditor.contains(degBanner));
        const degVisible = Boolean(degBanner && degBanner.style.display === 'block' && degBanner.textContent.includes('STALE PORTFOLIO DATA'));
        const cmdDegVisible = Boolean(cmdDegPill && !cmdDegPill.hidden && cmdDegPill.textContent.includes('Portfolio stale'));
        window.PortfolioPanel.clearPortfolioDegraded();
        const degCleared = Boolean(degBanner && degBanner.style.display === 'none' && cmdDegPill && cmdDegPill.hidden);
        check('Workflow Clarity (F-01): degraded portfolio banner mounts outside collapsed editor, flags Today, and clears on recovery', () => {
            assert.strictEqual(degOutsideCollapsed, true, '#portfolio-degraded-banner must not live inside collapsed #holdings-editor-panel');
            assert.strictEqual(degVisible, true, 'degraded banner should be visible with stale distinction');
            assert.strictEqual(cmdDegVisible, true, 'Today command strip should show compact degraded warning');
            assert.strictEqual(degCleared, true, 'authoritative recovery should clear degraded indicators');
        });

        // 2. Canonical UTC snapshot timestamp (F-02) & Fail-closed persistence status (F-03)
        const fixedSnapUtc = '2026-11-24T15:59:30Z';
        const origDateNow = window.Date.now;
        const fakeFetchOrig = window.fetch;
        let mockDataPayload = {
            _meta: { reliability: 'DEGRADED', persistence_error: 'SSoT checksum mismatch', timestamp_utc: fixedSnapUtc },
            status: 'DEGRADED - PERSISTENCE FAILURE: SSoT checksum mismatch',
            financial_state_valid: false,
            persistence_error: 'SSoT checksum mismatch',
            tickers: [
                { ticker: 'NVDA', price: 120.5, session_change_pct: 1.2, price_validity: 'STALE', freshness: 'STALE', observation_time: '2026-11-24T15:50:00Z', price_source: 'YAHOO' },
                { ticker: 'PLTR', price: 140.0, session_change_pct: -1.0, price_validity: 'VALID', freshness: 'DELAYED', observation_time: '2026-11-24T15:58:00Z', price_source: 'BATCH_QUOTE' },
                { ticker: 'AMD', price: 165.0, session_change_pct: 0.4, price_validity: 'VALID', freshness: 'HISTORICAL', observation_time: '2026-11-23T21:00:00Z', price_source: 'CLOSE' },
            ],
            local_storage_state: { mutable_state: { portfolio_snapshot: [{ ticker: 'NVDA', shares: 10, wac: 100 }], watched_tickers: ['PLTR', 'AMD'] } },
            alerts: { rules: [], unacknowledged_events: [] },
        };
        window.fetch = async (url, opts = {}) => {
            if (String(url).split('?')[0] === '/api/data') return { ok: true, status: 200, json: async () => mockDataPayload };
            return fakeFetchOrig(url, opts);
        };
        await window.pollData({ refreshLists: false });
        const indDegraded = window.document.getElementById('live-indicator');
        const stDegraded = window.document.getElementById('market-status');
        const persBanner = window.document.getElementById('persistence-degraded-banner');
        const updatedEl = window.document.getElementById('last-updated');
        const snapUtc1 = updatedEl.getAttribute('data-snapshot-utc');
        const isNotGreenLive = !indDegraded.classList.contains('active') && indDegraded.classList.contains('degraded') && stDegraded.style.color === 'var(--red)';
        const globalBannerShown = persBanner && !persBanner.hidden && persBanner.textContent.includes('SSoT checksum mismatch');
        // Poll same snapshot again: snapshot UTC must remain unchanged
        await window.pollData({ refreshLists: false });
        const snapUtc2 = updatedEl.getAttribute('data-snapshot-utc');
        // Missing/naive timestamp must show Unavailable (never Date.now())
        mockDataPayload = {
            ...mockDataPayload,
            _meta: { reliability: 'High' },
            status: 'OPEN',
            financial_state_valid: true,
            persistence_error: null,
            timestamp: '2026-11-24 16:00:00', // naive NY string — must not be treated as UTC or Date.now()
        };
        await window.pollData({ refreshLists: false });
        const missingTsText = updatedEl.textContent;
        const recoveredHealthy = indDegraded.classList.contains('active') && !indDegraded.classList.contains('degraded') && persBanner.hidden;
        // Verify per-row freshness tags in #data-table (F-10)
        const tableFreshHtml = window.document.getElementById('table-body').innerHTML;
        window.fetch = fakeFetchOrig;
        window.Date.now = origDateNow;
        check('Workflow Clarity (F-02/F-03/F-10): UTC snapshot timestamp, fail-closed degraded status & per-row freshness tags', () => {
            assert.strictEqual(isNotGreenLive, true, 'Invalid financial state must never render green/live');
            assert.strictEqual(globalBannerShown, true, 'Global persistence-degraded banner must appear');
            assert.strictEqual(snapUtc1, fixedSnapUtc, `expected ${fixedSnapUtc}, got ${snapUtc1}`);
            assert.strictEqual(snapUtc2, fixedSnapUtc, 're-polling same snapshot must not alter snapshot UTC');
            assert.strictEqual(missingTsText, 'Unavailable', `missing UTC timestamp must show Unavailable, got ${missingTsText}`);
            assert.strictEqual(recoveredHealthy, true, 'authoritative recovery should restore healthy indicator and hide banner');
            assert(tableFreshHtml.includes('price-freshness-tag is-stale') && tableFreshHtml.includes('stale'), 'stale price tag missing');
            assert(tableFreshHtml.includes('price-freshness-tag is-delayed') && tableFreshHtml.includes('delayed'), 'delayed price tag missing');
            assert(tableFreshHtml.includes('price-freshness-tag is-historical') && tableFreshHtml.includes('close'), 'historical close price tag missing');
        });

        // 3. Chat history dedup (.text contract, F-04) & Alert trigger direction (F-05)
        let capturedChatBody = null;
        const origChatFetch = window.fetch;
        window.fetch = async (url, opts = {}) => {
            if (String(url) === '/api/chat') {
                capturedChatBody = JSON.parse(opts.body || '{}');
                return {
                    ok: true,
                    status: 200,
                    json: async () => ({
                        status: 'success',
                        response: [
                            '### 🎯 Actionable Recommendations',
                            '- **[TRIM] NVDA** — Trim 25% if price rallies to $150.00.',
                            '- **[BUY] AMD** — Enter on pullback to $140.00.',
                            '- **[HOLD] PLTR** — Hold steady at $140.00.',
                            '### Red Team Bear Case',
                            'Semiconductor multiple compression could drag NVDA below $110 if hyperscaler capex slows.',
                        ].join('\n'),
                        model: 'gemini-4-hydrogen-high',
                        proposals: [],
                        improvement_proposals: [],
                        recommendation_meta: {
                            as_of_utc: '2026-11-24T16:00:00Z',
                            market_status: 'OPEN',
                            market_freshness: 'CURRENT',
                            status: 'ACTIONABLE',
                            status_reason: 'Live market quotes verified for proposed setup',
                            agreement_score_sa: 0.84,
                            agreement_score_status: 'VALID',
                            agreement_score_note: 'Inter-agent consensus strength (S_A), not a probability of trade success.',
                            deterministic_facts: {
                                regime: 'BULL_QUIET',
                                vix: 15.2,
                                global_vetoes: [{ rule_id: 'IEF_YIELD_ALERT', action: 'YIELDS_RISING_RISK', reason: 'IEF down -0.20%' }],
                                blocking_vetoes: [],
                                informational_warnings: [{ rule_id: 'IEF_YIELD_ALERT', action: 'YIELDS_RISING_RISK', reason: 'IEF down -0.20%' }],
                                macro_shield_active: false,
                                new_buy_limits: null,
                            },
                            recommendations: [
                                { ticker: 'NVDA', action: 'TRIM', level: 150.0, direction_hint: '>=', trigger_state: 'AWAITING_TRIGGER', price: 120.5, price_validity: 'VALID', freshness: 'CURRENT', observation_time: '2026-11-24T15:59:00Z', portfolio_exposure: { held: true, weight_pct: 40.0, unrealized_pnl_pct: 15.8, price_basis: 'LIVE' }, item_status: 'INFORMATIONAL' },
                                { ticker: 'AMD', action: 'BUY', level: 140.0, direction_hint: '<=', trigger_state: 'AWAITING_TRIGGER', price: 165.0, price_validity: 'VALID', freshness: 'CURRENT', observation_time: '2026-11-24T15:59:00Z', portfolio_exposure: null, item_status: 'BLOCKED' },
                                { ticker: 'PLTR', action: 'HOLD', level: 140.0, direction_hint: null, trigger_state: null, price: 140.0, price_validity: 'VALID', freshness: 'CURRENT', observation_time: '2026-11-24T15:59:00Z', portfolio_exposure: null, item_status: 'INFORMATIONAL' },
                            ],
                            conflicts: [],
                        },
                    }),
                };
            }
            if (String(url) === '/api/save_decision_log') {
                return { ok: true, status: 200, json: async () => ({ status: 'success' }) };
            }
            return origChatFetch(url, opts);
        };
        window.localStorage.setItem('gem_chat_history', JSON.stringify([
            { role: 'user', text: 'Prior question' },
            { role: 'ai', text: 'Prior answer' },
        ]));
        window.chatUI.input.value = 'Check NVDA and AMD now';
        await window.chatUI.sendMessage();
        window.fetch = origChatFetch;
        const structuredMsg = [...window.document.querySelectorAll('.modern-message.ai')].slice(-1)[0];
        const armBtns = [...structuredMsg.querySelectorAll('.reco-action-btn.arm-trigger')].map((b) => b.textContent);
        const dirStale = window.chatUI._resolveTriggerDirection('NVDA', 150, { recommendations: [{ ticker: 'NVDA', direction_hint: null }] });
        const dirEqual = window.chatUI._resolveTriggerDirection('PLTR', 140.0, null);
        check('Workflow Clarity (F-04/F-05/F-07): history dedup, structured recommendation cards, Red Team summary & safe trigger direction', () => {
            assert(capturedChatBody && Array.isArray(capturedChatBody.history), 'history payload missing');
            assert(!capturedChatBody.history.some((h) => h.text === 'Check NVDA and AMD now'), 'current user prompt must be excluded from prior history');
            const factsTxt = structuredMsg.querySelector('.reco-facts-strip').textContent;
            assert(factsTxt.includes('Consensus S_A: 84% (consensus, not win probability)'), 'S_A non-probability label missing');
            assert(factsTxt.includes('1 macro headwind') && !factsTxt.includes('active veto'), 'informational IEF warning must not display as a blocking veto');
            const cards = structuredMsg.querySelectorAll('.reco-ticker-card');
            assert.strictEqual(cards.length, 3, `expected 3 per-ticker cards, got ${cards.length}`);
            assert.strictEqual(cards[0].getAttribute('data-item-status'), 'INFORMATIONAL');
            assert(cards[0].textContent.includes('Awaiting trigger'), `unreached conditional setup should show Awaiting trigger, got ${cards[0].textContent}`);
            assert.strictEqual(cards[1].getAttribute('data-item-status'), 'BLOCKED');
            assert.strictEqual(cards[2].getAttribute('data-item-status'), 'INFORMATIONAL');
            assert(cards[0].textContent.includes('40.0% weight') && cards[0].textContent.includes('P&L +15.8%'), 'held exposure/P&L missing on NVDA card');
            assert(structuredMsg.querySelector('.chat-callout-contrary').textContent.includes('hyperscaler capex slows'), 'Red Team contrary evidence summary missing');
            assert(armBtns.some((t) => t.includes('NVDA >= $150.00')), `upside TRIM must arm >=, got ${JSON.stringify(armBtns)}`);
            assert(armBtns.some((t) => t.includes('AMD <= $140.00')), `downside BUY must arm <=, got ${JSON.stringify(armBtns)}`);
            assert(!armBtns.some((t) => t.includes('PLTR')), `equal-to-spot target must not arm, got ${JSON.stringify(armBtns)}`);
            assert.strictEqual(dirStale, null, 'explicit null backend direction_hint must refuse to arm');
            assert.strictEqual(dirEqual, null, 'equal spot/target must refuse to arm');
        });

        // 4. Portfolio Risk metrics (F-13), Analytics Failure + Retry (F-08), Today's Brief multi-peak + overflow (F-15), gemPrompt (F-16)
        window.renderQuantAnalyticsPanel({
            regime: { volatility_state: 'BULL_QUIET', strategy_permissibility: {} },
            global_vetoes: [],
            positions: [
                { ticker: 'NVDA', shares: 10, market_value_usd: 1200, market_value_eur: 1100, valuation: { basis: 'LAST_CLOSE', price: 120, market_value_usd: 1200 } },
                { ticker: 'UNMAP', shares: 5, market_value_usd: 400, market_value_eur: 360, valuation: { basis: 'LAST_CLOSE', price: 80, market_value_usd: 400 } },
            ],
            portfolio_risk: {
                available: true,
                annual_volatility_pct: 28.4,
                average_correlation: 0.62,
                holdings: [{ ticker: 'NVDA', weight_pct: 75, risk_share_pct: 80 }, { ticker: 'UNMAP', weight_pct: 25, risk_share_pct: 20 }],
                most_correlated: [
                    { tickers: ['NVDA', 'AMD'], correlation: 0.81 },
                    { tickers: ['NVDA', 'AVGO'], correlation: 0.74 },
                    { tickers: ['AMD', 'AVGO'], correlation: 0.69 },
                ],
                not_measured: [],
            },
            watchlist_signals: [],
        }, null);
        const riskPanelTxt = window.document.getElementById('quant-portfolio-risk').textContent;
        const secExpEl = window.document.getElementById('quant-sector-exposure');

        // Analytics error state renders Retry button when no analytics loaded
        window.eval('_lastQuantAnalytics = null; window._lastQuantAnalytics = null; _lastAnalyticsError = "HTTP 503"; _renderAnalyticsErrorState("HTTP 503");');
        const errPanelTxt = window.document.getElementById('analytics-quant-panel').textContent;
        const hasRetryBtn = Boolean(window.document.querySelector('#analytics-quant-panel [data-retry-analytics="true"]'));

        // Today's Brief multi-peak grouping & +N more overflow
        window.renderActionBrief({
            tickers: [
                { ticker: 'NVDA', rsi: 82, fib_forecast: { daily_peak_status: 'PEAK_EXHAUSTED' } },
                { ticker: 'AMD', rsi: 78, fib_forecast: { daily_peak_status: 'AT_PEAK_RESISTANCE' } },
            ],
        }, {
            global_vetoes: [{ rule_id: 'ENH_72', reason: 'VIX high' }, { rule_id: 'MANDATE_48', reason: 'SPY short gamma' }],
            macro_calendar: { shield_active: true, next_event: { name: 'CPI', hours_away: 3 } },
            colab_sec_nlp: { tickers: { NVDA: { dilution_risk_score: 75 } } },
            colab_regime_hmm: { loaded: true, stress_early_warning: true, current_state: 'HIGH_VOL_STRESS', p_stress_or_crisis_5d_pct: 55 },
            positions: [{ ticker: 'NVDA' }, { ticker: 'AMD' }],
        });
        const briefMultiText = window.document.getElementById('action-brief-list').textContent;
        const briefOverflowBtn = window.document.querySelector('#action-brief-list .brief-overflow-btn');
        if (briefOverflowBtn) briefOverflowBtn.click();
        const briefExpandedText = window.document.getElementById('action-brief-list').textContent;

        // Accessible gemPrompt validation & Escape cancellation (F-16)
        const promptPromise = window.gemPrompt('Reason?', { required: true });
        const dlgInput = window.document.querySelector('.gem-dialog-input');
        const dlgOk = window.document.querySelector('.gem-dialog-confirm');
        if (dlgOk) dlgOk.click(); // empty submit rejected
        const errShownOnEmpty = Boolean(window.document.querySelector('.gem-dialog-error') && !window.document.querySelector('.gem-dialog-error').hidden);
        if (dlgInput) dlgInput.value = 'Acquisition closed';
        if (dlgOk) dlgOk.click();
        const promptVal = await promptPromise;

        const modernCssText = read(path.join(staticDir, 'modern_ui.css'));
        const noNativePromptScripts = nonChatDashboardScripts.map((f) => [f, read(path.join(staticDir, f))]);
        check('Workflow Clarity (F-08/F-12/F-13/F-15/F-16): risk metrics, analytics retry, brief overflow, tablet scrim & accessible gemPrompt', () => {
            assert(riskPanelTxt.includes('Annualised vol 28.4%') && riskPanelTxt.includes('Avg correlation 0.62'), `missing vol/corr: ${riskPanelTxt}`);
            assert(riskPanelTxt.includes('NVDA and AVGO (correlation 0.74)') && riskPanelTxt.includes('AMD and AVGO (correlation 0.69)'), 'secondary correlated pairs missing');
            assert(secExpEl && secExpEl.textContent.includes('Unmapped sector'), 'explicit unmapped sector row missing');
            assert(errPanelTxt.includes('Portfolio analytics unavailable') && hasRetryBtn, 'analytics error state / Retry button missing');
            assert(briefOverflowBtn && briefOverflowBtn.textContent.includes('more'), `expected +N more button, got ${briefOverflowBtn && briefOverflowBtn.textContent}`);
            assert(briefExpandedText.includes('2 holdings stretched near peak') && briefExpandedText.includes('NVDA') && briefExpandedText.includes('AMD'), `multi-peak grouping missing: ${briefExpandedText}`);
            assert.strictEqual(errShownOnEmpty, true, 'gemPrompt must reject empty required input');
            assert.strictEqual(promptVal, 'Acquisition closed', `gemPrompt returned ${promptVal}`);
            for (const [f, src] of noNativePromptScripts) {
                assert(!/\bwindow\.(prompt|alert)\(/.test(src), `${f} must not call native window.prompt or window.alert`);
            }
            assert(modernCssText.includes('@media (max-width: 1279px)') && modernCssText.includes('backdrop-filter'), 'tablet slide-over backdrop CSS missing');
        });

        // 5. Research Digest critical behaviour checks (meta states, Stock Finder search/sector filter)
        const rdMetaEl = window.document.getElementById('colab-news-digest-meta');
        const prevRdMetaText = rdMetaEl ? rdMetaEl.textContent : '';
        const prevRdMetaCls = rdMetaEl ? rdMetaEl.className : '';
        window.ResearchDigest.renderNewsDigestMeta({ loaded: false });
        const rdMetaNotRun = rdMetaEl ? rdMetaEl.textContent : '';
        window.ResearchDigest.renderNewsDigestMeta({ loaded: true, item_count: 12, freshness: { stale: true, age_hours: 30.5 } });
        const rdMetaStaleText = rdMetaEl ? rdMetaEl.textContent : '';
        const rdMetaStaleCls = rdMetaEl ? rdMetaEl.className : '';
        if (rdMetaEl) { rdMetaEl.textContent = prevRdMetaText; rdMetaEl.className = prevRdMetaCls; }

        const scoutSector = window.document.getElementById('scout-modal-sector-filter');
        const scoutSearch = window.document.getElementById('scout-modal-search');
        const scoutTbody = window.document.getElementById('scout-rankings-tbody');
        let rdSearchHit = '';
        let rdSearchMiss = '';
        if (scoutSearch && scoutTbody) {
            const prevSector = scoutSector ? scoutSector.value : 'ALL';
            if (scoutSector) {
                scoutSector.value = 'ALL';
                scoutSector.dispatchEvent(new window.Event('change', { bubbles: true }));
            }
            scoutSearch.value = 'SMCI';
            scoutSearch.dispatchEvent(new window.Event('input', { bubbles: true }));
            rdSearchHit = scoutTbody.textContent;
            scoutSearch.value = 'NO_SUCH_TICKER_ZZZ';
            scoutSearch.dispatchEvent(new window.Event('input', { bubbles: true }));
            rdSearchMiss = scoutTbody.textContent;
            scoutSearch.value = '';
            scoutSearch.dispatchEvent(new window.Event('input', { bubbles: true }));
            if (scoutSector) {
                scoutSector.value = prevSector;
                scoutSector.dispatchEvent(new window.Event('change', { bubbles: true }));
            }
        }
        check('Research Digest module behaviour: digest meta states and Stock Finder search filtering work end-to-end', () => {
            assert(rdMetaNotRun.includes('Headline summaries'), `unexpected not-run text: ${rdMetaNotRun}`);
            assert(rdMetaStaleText.includes('12 tickers') && !rdMetaStaleText.includes('30.5h'),
                `unexpected stale meta text: ${rdMetaStaleText}`);
            assert(rdMetaStaleCls.includes('is-stale'), `expected is-stale class, got ${rdMetaStaleCls}`);
            assert(rdSearchHit.includes('SMCI') && rdSearchHit.includes('Server demand lifts outlook'),
                `expected SMCI + digest line on search hit, got ${rdSearchHit}`);
            assert(rdSearchMiss.includes('No candidates match'),
                `expected empty-state row on search miss, got ${rdSearchMiss}`);
        });

        // 6. Stage 1 data-integrity & broken-control checks (F-01, F-02, F-03, F-05, F-11, F-13)
        window.setWorkspaceView('research');
        const oppsBtn = window.document.getElementById('colab-open-opportunities-btn');
        if (oppsBtn) oppsBtn.click();
        const oppsTabSelected = window.document.getElementById('nav-opportunities')?.getAttribute('aria-selected');
        check('Stage 1 F-05: Research Opportunities button switches view to opportunities', () => {
            assert.strictEqual(oppsTabSelected, 'true', 'expected nav-opportunities to become active');
        });

        window.ResearchDigest.renderWalkForwardCard({
            universe_count: 18,
            folds: 4,
            stability_score: 0.5,
            friction_hurdle_pct: 0.85,
            baseline_metrics: { sharpe_ratio: -2.62, sortino_ratio: -2.52, max_drawdown_pct: -5.49, hit_rate_pct: 31.46, profit_factor: 0.46 },
            candidate_metrics: { sharpe_ratio: 0.09, sortino_ratio: 0.09, max_drawdown_pct: -4.07, hit_rate_pct: 48.17, profit_factor: 1.2 },
            statistical_validation: {
                device_used: 'cuda:T4',
                grid_size: 180,
                oos_observations: 120,
                deflated_sharpe_prob: 0.0,
                bootstrap_p_value: 0.03,
                bootstrap_sharpe_ci95: [-3.22, 3.93],
                bootstrap_delta_sharpe_ci95: [0.15, 4.90],
            },
            proposed_rule_deltas: [],
            proposal_gate: { eligible: false, reasons: ['stitched_dsr_below_0.95'] },
        });
        const wfKpisText = window.document.getElementById('colab-wf-kpis')?.textContent || '';
        const wfMetaText = window.document.getElementById('colab-wf-detail-meta')?.textContent || '';
        const wfDeltasText = window.document.getElementById('colab-wf-deltas')?.textContent || '';
        check('Stage 1 F-03: Walk-Forward pairs bootstrap_p_value with bootstrap_delta_sharpe_ci95 and discloses friction + EMA-20 proxy', () => {
            assert(wfKpisText.includes('[0.15, 4.90]'), `expected delta Sharpe CI, got ${wfKpisText}`);
            assert(!wfKpisText.includes('[-3.22, 3.93]'), `standalone Sharpe CI should not be paired with delta p-value: ${wfKpisText}`);
            assert(wfMetaText.includes('Friction 0.85% RT'), `expected friction disclosure in meta: ${wfMetaText}`);
            assert(wfDeltasText.includes('EMA-20 proxy'), `expected EMA-20 proxy caveat in deltas: ${wfDeltasText}`);
        });

        window.ResearchDigest.renderRegimeHmmCard({
            sessions_used: 0,
            current_state: 'ROTATION_CHOP',
            state_probs: { CALM_TREND: 0.25, ROTATION_CHOP: 0.25, HIGH_VOL_STRESS: 0.25, CRISIS_CONTAGION: 0.25 },
        });
        const hmmCardHidden = window.document.getElementById('colab-regime-hmm-card')?.hidden;
        const hmmMetaSummary = window.document.getElementById('colab-meta-regime_hmm')?.textContent || '';
        check('Stage 1 F-11: HMM card suppresses synthetic 0-session ROTATION_CHOP fallback', () => {
            assert.strictEqual(hmmCardHidden, true);
            assert(hmmMetaSummary.includes('Insufficient history'), `expected unavailable message, got ${hmmMetaSummary}`);
        });

        window.ResearchDigest.renderTailRiskCard({
            n_paths: 10000,
            device_used: 'cpu_numpy',
            weight_basis: 'MARKET_VALUE',
            unpriced_excluded: ['NOQUOTE'],
            portfolio: { effective_df: 12.5, cvar_95_5d_pct: -10.0, cvar_99_5d_pct: -14.0, stress_vix30_cvar_99_5d_pct: -20.0, cvar_95_1d_pct: -4.5 },
            tickers: { DFTX: { weight_pct: 25.0, marginal_cvar_95_5d_pct: -2.5, trim_15_cvar99_reduction_pct: 3.0, gap_through_2pct_stop_prob_pct: 5.0, gap_through_5pct_stop_prob_pct: 1.0 } },
        });
        const tailMeta = window.document.getElementById('colab-tail-risk-meta')?.textContent || '';
        check('Stage 1 F-01: Tail Risk card displays weight_basis and unpriced exclusions', () => {
            assert(tailMeta.includes('market-value weights'), `expected market-value weights label, got ${tailMeta}`);
            assert(tailMeta.includes('NOQUOTE'), `expected unpriced excluded ticker, got ${tailMeta}`);
        });

        const armDirBad = window.chatUI._resolveTriggerDirection('GOOG', 1887.23, { recommendations: [] });
        const armDirGood = window.chatUI._resolveTriggerDirection('GOOG', 295.0, { recommendations: [] });
        check('Stage 1 F-13: Chat Arm trigger direction rejects targets outside [0.5x, 2.0x] spot', () => {
            window.latestTickersMap = Object.assign(window.latestTickersMap || {}, {
                GOOG: { ticker: 'GOOG', price: 287.81, price_validity: 'VALID', freshness: 'CURRENT' },
            });
            const bad = window.chatUI._resolveTriggerDirection('GOOG', 1887.23, null);
            const good = window.chatUI._resolveTriggerDirection('GOOG', 295.0, null);
            assert.strictEqual(bad, null, `expected null for far-from-spot target, got ${bad}`);
            assert.strictEqual(good, '>=', `expected >= for valid target above spot, got ${good}`);
        });
        void armDirBad; void armDirGood;
    })();

    // 7. Stage 2 analytical clarity, signal consistency & brief routing checks (F-07..F-10, F-14, F-16, F-18)
    (() => {
        // F-07: Sector Rotation horizon disagreement sub-label & 5D outflow badge in Positions
        window.renderSectorRotationPanel({
            available: true,
            as_of_date: '2026-12-24',
            benchmark: { ret_5d_pct: 0.4 },
            rotation_index: 55,
            intensity_label: 'MODERATE',
            macro_tilt: 'BALANCED',
            held_outflow_warnings: [{ sector: 'Biotech', etf: 'XBI', rs_5d_pct: -2.5, strength_score: 62, tickers: ['DFTX'] }],
            sectors: [
                { sector: 'Biotech', short_label: 'Biotech', etf: 'XBI', phase: 'LEADING', rrg_quadrant: 'WEAKENING', flow_scaled: 27, strength_score: 62, rs_5d_pct: -2.5, rs_20d_pct: 3.1, rvol_5d: 1.2, held_tickers: ['DFTX'], watchlist_tickers: [], available: true },
            ],
        });
        window.renderPositionsTable([{ ticker: 'DFTX', shares: 10, price: 20, wac: 10, market_value_usd: 200, market_value_eur: 180 }]);
        const rotRow = window.document.querySelector('#sector-rotation-tbody tr[data-rot-sector="Biotech"]');
        const rotExpSub = window.document.getElementById('rot-kpi-exposure-sub')?.textContent || '';
        const dftxBadge = window.document.querySelector('#portfolio-positions-body .rot-outflow-5d-badge');
        check('Stage 2 F-07: Sector Rotation clarifies 5D/20D phase vs 40D RRG flow and flags 5D outflow on held row', () => {
            assert(rotRow && rotRow.textContent.includes('RRG: Weakening'), `expected RRG: Weakening sub-label, got ${rotRow && rotRow.textContent}`);
            assert(rotExpSub.includes('Outflow (5D):'), `expected Outflow (5D): label, got ${rotExpSub}`);
            assert(dftxBadge && dftxBadge.textContent.includes('5D'), 'expected 5D ↓ badge on held row with positive 40D flow');
        });

        // F-08: IEF_YIELD_ALERT reconciles as Yield warning (not hard veto / Risk guard active)
        window.renderPortfolioCommandStrip({
            positions: [],
            global_vetoes: [{ rule_id: 'IEF_YIELD_ALERT', action: 'YIELDS_RISING_RISK', reason: '10Y yields spiking' }],
        });
        const yieldCmdTxt = window.document.getElementById('cmd-vetoes-val')?.textContent || '';
        window.renderActionBrief({ tickers: [] }, {
            positions: [],
            global_vetoes: [{ rule_id: 'IEF_YIELD_ALERT', action: 'YIELDS_RISING_RISK', reason: '10Y yields spiking' }],
        });
        const yieldBriefTxt = window.document.getElementById('action-brief-list')?.textContent || '';
        check('Stage 2 F-08: IEF_YIELD_ALERT renders as Bond / Yield warning and reconciles with Command Strip', () => {
            assert.strictEqual(yieldCmdTxt.trim(), '0 · Yield warn', `expected 0 · Yield warn, got ${yieldCmdTxt}`);
            assert(yieldBriefTxt.includes('Bond / Yield warning') && !yieldBriefTxt.includes('Risk guard active'), `unexpected brief text: ${yieldBriefTxt}`);
        });

        // F-09: Multi-ticker Filing Risk Notice lists all tickers & routes to Stock Inspector; Inspect macro pre-fills chat
        const s2SavedWatch = window.eval('_currentWatchlistSet');
        window.__s2Watch = s2SavedWatch;
        window.eval('_currentWatchlistSet = new Set(["AKAM"]);');
        window.renderActionBrief({ tickers: [] }, {
            positions: [{ ticker: 'GOOG', shares: 5 }],
            global_vetoes: [],
            macro_calendar: { shield_active: true, next_event: { name: 'FOMC', hours_away: 12 } },
            colab_sec_nlp: {
                tickers: {
                    GOOG: { dilution_risk_score: 75, offering_overhang_flag: true },
                    AKAM: { dilution_risk_score: 65, offering_overhang_flag: true },
                },
            },
        });
        const briefEl = window.document.getElementById('action-brief-list');
        const filingBtn = briefEl.querySelector('button[data-brief-arg="GOOG"]');
        const filingAction = filingBtn ? filingBtn.getAttribute('data-brief-action') : '';
        const filingText = briefEl.textContent || '';
        const macroBtn = Array.from(briefEl.querySelectorAll('button[data-brief-action="chat"]')).find((b) => /Inspect macro/i.test(b.textContent));
        const macroArg = macroBtn ? macroBtn.getAttribute('data-brief-arg') : '';
        if (macroBtn) macroBtn.click();
        const chatPrefilled = (window.document.getElementById('chat-input') || {}).value || '';
        window.eval('_currentWatchlistSet = window.__s2Watch; delete window.__s2Watch;');
        check('Stage 2 F-09: Filing Risk lists all tickers, routes to Stock Inspector, and Inspect macro pre-fills chat', () => {
            assert(filingText.includes('GOOG') && filingText.includes('AKAM'), `expected both tickers in filing notice: ${filingText}`);
            assert.strictEqual(filingAction, 'details', `expected details action for Review GOOG, got ${filingAction}`);
            assert(macroArg.includes('FOMC') && chatPrefilled.includes('FOMC'), `expected FOMC prompt pre-filled in chat, got ${chatPrefilled}`);
        });

        // F-10: Decision Backtest mounts in Research with Neff caution + MFE/MAE & distribution strip + jump button
        window.renderQuantAnalyticsPanel({
            regime: { volatility_state: 'NORMAL', permissions: {} },
            global_vetoes: [],
            positions: [],
            watchlist_signals: [],
        }, {
            evaluated_count: 25,
            total_logged: 30,
            pending_count: 5,
            hit_rate_pct: 48.0,
            avg_directional_vs_spy_5d_pct: -0.5,
            avg_net_directional_ret_5d_pct: -0.84,
            avg_directional_mfe_pct: 3.1,
            avg_directional_mae_pct: -2.4,
            return_distribution: { median_net_directional_5d_pct: -0.4, p10_net_directional_5d_pct: -4.2, p90_net_directional_5d_pct: 3.9, worst_net_directional_5d_pct: -7.1, best_net_directional_5d_pct: 6.3 },
            statistical_summary: { effective_independent_count: 1, overlapping_window_clusters: 1, hit_rate_ci95_pct: null },
            friction_model: { us_round_trip_pct: 0.28, excludes_min_fee_floor: true },
        });
        const btBody2 = window.document.getElementById('research-decision-backtest-body');
        const btJumpBtn = window.document.querySelector('#analytics-quant-panel [data-open-backtest-research]');
        if (btJumpBtn) btJumpBtn.click();
        const researchShown = !window.document.getElementById('view-research').hidden;
        window.setWorkspaceView('today');
        check('Stage 2 F-10: Decision Backtest surfaces Neff=1 caution, distribution strip, and jumps from Portfolio Health to Research', () => {
            const txt = btBody2 ? btBody2.textContent : '';
            assert(txt.includes('Small independent sample (Neff=1'), `expected Neff=1 caution outside details: ${txt}`);
            assert(txt.includes('Avg MFE') && txt.includes('+3.10%') && txt.includes('P10 / P90') && txt.includes('-4.20% / +3.90%'), `expected distribution strip: ${txt}`);
            assert(btJumpBtn && researchShown, 'expected Research jump button to open Research view');
        });

        // F-14: Stock Inspector cleaned SEC snippet, filing date, EDGAR link & gamma_flip
        window.eval(`latestTickersMap['TESTSEC'] = { ticker: 'TESTSEC', price: 50, gamma_flip_price: 48.5, net_gex_total: 0.012 };
            _lastQuantAnalytics = Object.assign({}, _lastQuantAnalytics || {}, {
                colab_sec_nlp: { tickers: { TESTSEC: { dilution_risk_score: 72, latest_filing_date: '2026-12-10', evidence_snippets: ['[S-3] offering of shares may result in dilution to'] } } }
            });`);
        window._renderChartInspector('TESTSEC');
        const inspEl = window.document.getElementById('chart-inspector-strip');
        const edgarA = inspEl ? inspEl.querySelector('a.inspector-edgar-link') : null;
        check('Stage 2 F-14: Stock Inspector shows gamma_flip, filing date, cleaned snippet, and safe SEC EDGAR link', () => {
            const txt = inspEl ? inspEl.textContent : '';
            assert(txt.includes('Flip $48.50'), `expected Flip $48.50 in Stock Inspector: ${txt}`);
            assert(txt.includes('Filed 2026-12-10'), `expected filing date: ${txt}`);
            assert(edgarA && /^https:\/\/www\.sec\.gov\//.test(edgarA.getAttribute('href') || ''), 'expected safe sec.gov EDGAR link');
        });

        // F-16: Command Strip cash order ($USD (€EUR)) with commas, Save changes hint, Trade Journal fee tooltip
        const cIn = window.document.getElementById('cash-input-eur');
        const savedC = cIn ? cIn.value : '';
        const savedR = window.eval('currentEurUsdRate');
        window.eval('currentEurUsdRate = 1.1;');
        if (cIn) cIn.value = '2000';
        window.refreshCommandStripTotals([], true);
        const cashOrderTxt = window.document.getElementById('cmd-cash-val')?.textContent || '';
        window.eval(`currentEurUsdRate = ${JSON.stringify(savedR)};`);
        if (cIn) cIn.value = savedC;
        window.renderTrades([{ trade_id: 'a'.repeat(32), side: 'BUY', ticker: 'NVDA', shares: 1, price_usd: '100', executed_at_utc: '2026-12-01T15:00:00Z', fee: null }]);
        const feeCellTitle = window.document.querySelector('#trades-body td.num[title*="fee"]')?.getAttribute('title') || '';
        check('Stage 2 F-16: Command Strip cash uses $USD (€EUR) with commas and trade journal — fee has tooltip', () => {
            assert.strictEqual(cashOrderTxt, '$2,200.00 (€2,000.00)', `expected $2,200.00 (€2,000.00), got ${cashOrderTxt}`);
            assert(feeCellTitle.includes('No broker fee recorded'), `expected fee tooltip, got ${feeCellTitle}`);
        });

        // F-18: News Digest fallback disclosure & News Monitor hit deduplication + Torque tooltip
        window.ResearchDigest.renderNewsDigestMeta({ loaded: true, item_count: 50, freshness: { fresh: true, stale: false, age_hours: 1.0 } });
        window.eval(`window.ResearchDigest.fetchNewsDigest;`);
        window.renderNewsMonitorStatus({
            config: { enabled: true, interval_sec: 900, use_llm: false },
            api_key_configured: false,
            last_poll: { finished_at_utc: '2026-12-25T12:00:00Z', new: 2, alerts_emitted: 1 },
            recent_hits: [
                { category: 'macro', torque_score: 8, one_line_summary: 'Fed holds rates', url: 'https://example.com/fed', affected_tickers: ['SPY'] },
                { category: 'macro', torque_score: 8, one_line_summary: 'Fed holds rates', url: 'https://example.com/fed', affected_tickers: ['SPY'] },
            ],
        });
        const dupBadge = window.document.querySelector('#news-monitor-hits .news-hit-dup');
        const torqueTip = window.document.querySelector('#news-monitor-hits .news-hit-torque')?.getAttribute('title') || '';
        const scoutMetaTitle = window.document.getElementById('colab-meta-quant_scout')?.getAttribute('title') || '';
        check('Stage 2 F-18: News Monitor deduplicates identical hits with ×2 badge and explains Torque score', () => {
            assert(dupBadge && dupBadge.textContent === '×2', `expected ×2 dup badge, got ${dupBadge && dupBadge.textContent}`);
            assert(torqueTip.includes('7+ triggers high-priority alerts'), `expected expanded Torque tooltip, got ${torqueTip}`);
            assert(scoutMetaTitle.includes('500+ target universe'), `expected 500+ explanation tooltip, got ${scoutMetaTitle}`);
        });
    })();

    // 8. Stage 3 responsive ergonomics, contrast, hierarchy, filter & AI Council checks (F-06, F-12, F-15, F-17, F-19, F-20, F-21)
    (() => {
        const fsMod = require('fs');
        const pathMod = require('path');
        const stylesCss = fsMod.readFileSync(pathMod.join(__dirname, '..', '..', 'static', 'styles.css'), 'utf8');
        const modernCss = fsMod.readFileSync(pathMod.join(__dirname, '..', '..', 'static', 'modern_ui.css'), 'utf8');

        check('Stage 3 Contrast / F-06 / F-12 / F-19: higher box contrast tokens, mobile unstick Signal, @container reflow & full-width mobile model select', () => {
            assert(stylesCss.includes('--panel-bg: #111824;') && stylesCss.includes('--surface-inset: #192233;') && stylesCss.includes('--panel-border: rgba(148, 163, 184, 0.24);'), 'higher box contrast tokens missing');
            assert(stylesCss.includes('#data-table td.score-col') && stylesCss.includes('position: static;'), 'mobile unstick Signal rule missing');
            assert(stylesCss.includes('@container gem-shell (max-width: 1120px)'), 'docked-chat container query missing');
            assert(stylesCss.includes('text-align: left;'), 'left-aligned section header rule missing');
            assert(!/\.open-charts-link\s*\{[^}]*opacity:\s*0\.55/.test(stylesCss), 'open-charts-link opacity dimming should be removed');
            assert(!/\.positions-table\s+\.pos-sub\s*\{[^}]*opacity:\s*0\.7/.test(stylesCss), 'pos-sub opacity dimming should be removed');
            assert(modernCss.includes('.chat-model-select { max-width: 100%; width: 100%; }') && !modernCss.includes('max-width: 130px'), 'mobile chat model selector should be full width');
        });

        // F-17: Strong signals filter includes Overheated (RSI >= 75) and inline RSI appears in pill
        const overSig = window._plainSignalFor({ score: 1, rsi: 78.4 });
        const filterIn = window.document.getElementById('table-filter-input');
        if (filterIn) { filterIn.value = ''; filterIn.dispatchEvent(new window.Event('input', { bubbles: true })); }
        window.eval('_tableFilterQuery = ""; _tableFilterMode = "signals";');
        window.renderTable(
            [
                { ticker: 'HOTRSI', price: 100, rsi: 78.4, score: 1 },
                { ticker: 'FLATLOW', price: 50, rsi: 50, score: 0 },
            ],
            {
                watchlist: ['HOTRSI', 'FLATLOW'],
                local_storage_state: { mutable_state: { portfolio_snapshot: [], watched_tickers: ['HOTRSI', 'FLATLOW'] } },
            }
        );
        const shownSyms = Array.from(window.document.querySelectorAll('#table-body tr[data-ticker]')).map((r) => r.getAttribute('data-ticker'));
        window.eval('_tableFilterMode = "all";');
        check('Stage 3 F-17: Strong signals includes Overheated (RSI >= 75) with inline RSI label and no duplicate Command Strip buttons', () => {
            assert(overSig && overSig.text.includes('RSI 78'), `expected inline RSI in Overheated pill, got ${overSig && overSig.text}`);
            assert(shownSyms.includes('HOTRSI') && !shownSyms.includes('FLATLOW'), `expected HOTRSI only under Strong signals, got ${JSON.stringify(shownSyms)}`);
            assert.strictEqual(window.document.querySelectorAll('#cmd-strip-actions .cmd-plan-btn').length, 0, 'Command Strip should have zero duplicate plan buttons');
        });

        // F-19: Watchlist directional glyphs & global / shortcut switches back to Today
        window.eval(`latestTickersMap['WLUP'] = { ticker: 'WLUP', price: 25, session_change_pct: 1.5 };
            latestTickersMap['WLDN'] = { ticker: 'WLDN', price: 20, session_change_pct: -2.0 };`);
        window.renderWatchlist(['WLUP', 'WLDN']);
        const wlText = window.document.getElementById('watchlist-manager-container')?.textContent || '';
        window.setWorkspaceView('research');
        window.document.dispatchEvent(new window.KeyboardEvent('keydown', { key: '/', bubbles: true }));
        const todayShownAfterSlash = !window.document.getElementById('view-today').hidden;
        check('Stage 3 F-19: Watchlist shows ▲/▼ directional cues and / shortcut switches to Today from any view', () => {
            assert(wlText.includes('▲ +1.50%') && wlText.includes('▼ -2.00%'), `expected ▲/▼ glyphs in watchlist: ${wlText}`);
            assert.strictEqual(todayShownAfterSlash, true, '/ shortcut should return to Today view');
        });

        // F-20: Boot proposals collapse into #chat-pending-proposals-tray
        if (window.chatUI && typeof window.chatUI.renderImprovementProposals === 'function') {
            window.chatUI.renderImprovementProposals(
                [{ id: 'imp-tray-1', kind: 'lesson', text: 'Tray proposal test', source: 'Review Engine', status: 'pending' }],
                { collapseInTray: true }
            );
        }
        const tray = window.document.getElementById('chat-pending-proposals-tray');
        check('Stage 3 F-20: Boot pending proposals collapse into expandable tray', () => {
            assert(tray && tray.tagName.toLowerCase() === 'details' && !tray.open, 'expected collapsed <details> proposal tray');
            assert(tray.querySelector('.improvement-card'), 'expected improvement card inside tray');
        });

        // F-21: Side-by-side Rule Engine vs 4-State HMM advisory comparison
        window.renderQuantAnalyticsPanel({
            regime: { volatility_state: 'ELEVATED_VOLATILITY', permissions: {} },
            global_vetoes: [],
            positions: [],
            watchlist_signals: [],
            colab_regime_hmm: { loaded: true, sessions_used: 120, current_state: 'ROTATION_CHOP', p_stress_or_crisis_5d_pct: 28 },
        }, null);
        const cmpEl = window.document.getElementById('quant-regime-comparison');
        check('Stage 3 F-21: Portfolio Health shows Rule Engine (Authoritative) beside 4-State HMM (Advisory)', () => {
            const txt = cmpEl ? cmpEl.textContent : '';
            assert(txt.includes('Authoritative') && txt.includes('Advisory — rules govern sizing'), `expected authority labels: ${txt}`);
            assert(txt.includes('ROTATION CHOP') && txt.includes('28% 5d stress/crisis odds'), `expected HMM advisory summary: ${txt}`);
        });
    })();

    // F-15 check (re-open Execution Ticket via existing NVDA plan button asynchronously)
    const f15Btn = window.document.querySelector('.quant-plan-btn');
    if (f15Btn) f15Btn.click();
    await new Promise((r) => setTimeout(r, 80));
    check('Stage 3 F-15: Execution Ticket orders Trailing Stop/Targets/Trims before Cost to short & Buy-back checklist, labels Exhaustion Heuristic', () => {
        const html = window.document.getElementById('exec-modal-body')?.innerHTML || '';
        const iStop = html.indexOf('Trailing stop protection');
        const iTargets = html.indexOf('Scale-out profit targets');
        const iTrims = html.indexOf('Defensive trim orders');
        const iShort = html.indexOf('Cost to short');
        const iBuyback = html.indexOf('Buy-back checklist');
        assert(iStop > -1 && iTargets > iStop && iTrims > iTargets && iShort > iTrims && iBuyback > iShort,
            `unexpected section order: stop=${iStop} targets=${iTargets} trims=${iTrims} short=${iShort} buyback=${iBuyback}`);
        assert(html.includes('Exhaustion (Heuristic)'), 'expected Exhaustion (Heuristic) label');
    });

    // Pro (14) Dealer (GEX) stack & non-sticky Signal column regression check
    (() => {
        const fsMod = require('fs');
        const pathMod = require('path');
        const stylesCss = fsMod.readFileSync(pathMod.join(__dirname, '..', '..', 'static', 'styles.css'), 'utf8');
        window.eval(`_lastQuantAnalytics = Object.assign({}, _lastQuantAnalytics || {}, {
            colab_vol_surface: { tickers: { GEXSTACK: { net_gex_multi_expiry: 10.02, vanna_exposure: 0.5, stale: false, dealer_flow_regime: 'POSITIVE_GAMMA' } } }
        });`);
        window.renderTable(
            [{ ticker: 'GEXSTACK', price: 100, session_change_pct: 1.0, net_gex_total: 0, score: 0 }],
            { watchlist: ['GEXSTACK'], local_storage_state: { mutable_state: { portfolio_snapshot: [], watched_tickers: ['GEXSTACK'] } } }
        );
        const stackEl = window.document.querySelector('#table-body tr[data-ticker="GEXSTACK"] .gex-cell-stack');
        const tagRowEl = stackEl ? stackEl.querySelector('.gex-tag-row') : null;
        check('Pro (14) Dealer (GEX): stacks badge above V+/Colab $M tags and unsticks Signal column', () => {
            assert(stackEl && tagRowEl, 'expected .gex-cell-stack with .gex-tag-row for Colab GEX + Vanna');
            assert(tagRowEl.textContent.includes('V+') && tagRowEl.textContent.includes('Colab $M'), `unexpected tag row: ${tagRowEl.textContent}`);
            assert(stylesCss.includes('#main-data-table-container:not(.view-simple) #data-table td.score-col'), 'Pro mode non-sticky Signal rule missing');
        });
    })();

    window.close();
    console.log(results.join('\n'));
    const failed = results.filter((r) => r.startsWith('FAIL')).length;
    console.log(failed ? `${failed} FAILED` : 'ALL PASSED');
    if (errors.length) console.log('Captured errors:\n' + errors.join('\n'));
    process.exit(failed ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
