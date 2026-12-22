"""Shared trading thresholds used by the server code.

Each value mirrors an entry in gem_trading_rules/rules.md > System Thresholds or
rules_reference.md > Rule Check Thresholds (whose values rules_integrity ties to each rule's text),
which are the canonical source. RULES_SOURCE names that entry for every constant, and
tests/test_thresholds.py fails if a value here and the rules disagree. To change a value,
change it in rules.md and here together.
"""

from typing import Dict, Tuple

# Volatility regime (VIX levels): market-state classification. The ENH_72 new-risk veto and the
# dashboard fear alert use VIX_FEAR_THRESHOLD.
VOLATILITY_REGIME_HIGH = 20.0
VOLATILITY_REGIME_LOW = 12.0
VIX_BULL_QUIET_CEILING = 18.0      # market state BULL_QUIET needs VIX below this
VIX_FEAR_THRESHOLD = 20.0
VIXY_VELOCITY_CRITICAL = 5.0        # VIXY session change, %
VVIX_SHOCK_THRESHOLD = 105.0

IEF_YIELD_ALERT_THRESHOLD = -0.15   # IEF session change, %
TREND_SCORE_UP_THRESHOLD = 3
TREND_SCORE_DOWN_THRESHOLD = -3

RVOL_CONFIRMATION = 1.5
VWAP_EXECUTION_BLOCK = 3.0          # |distance from VWAP|, %

RISK_FREE_RATE = 0.045              # annual; Black-Scholes GEX and the Merton allocation
MACRO_CALENDAR_TIER1_HOURS = 24     # hours before Tier-1 macro release (ENH_47 full sizing dampener)

# Rule checks the code enforces (rules_reference.md > Rule Check Thresholds). Percentages are
# session or VWAP-distance %, times are HHMM New York.
MANDATE_38_RSI = 75.0
MANDATE_38_HOURS = 4
MANDATE_40_VWAP_EXTENSION_PCT = 12.0
MANDATE_40_RSI = 85.0
ENH_111_RSI = 75.0
MANDATE_54_DRAWDOWN_PCT = -8.0
SSR_DROP_PCT = -10.0                # SEC Rule 201 short sale restriction trigger
ENH_16_F_GAP_PCT = -3.0
ENH_16_F_SHORT_GAMMA_GAP_PCT = -2.5
ENH_115_DROP_PCT = -4.0
MANDATE_52_VWAP_BREACH_PCT = -2.0
MANDATE_47_SHIELD_END_HHMM = 1030
MANDATE_47_OVERRIDE_RVOL = 3.0
ENH_249_START_HHMM = 1030
MANDATE_50_START_HHMM = 1130
MANDATE_50_END_HHMM = 1300
MANDATE_50_SUB_VWAP_PCT = -1.5
MANDATE_50_RVOL = 0.80
ENH_253_RVOL_START = 3.0
ENH_253_RVOL_END = 1.5
ENH_258_RETEST_WITHIN_PCT = 0.5
ENH_258_RVOL = 1.0
ENH_263_TRIM_PCT = 25

# Constant name -> (System Thresholds entry, value key within it)
RULES_SOURCE: Dict[str, Tuple[str, str]] = {
    "VOLATILITY_REGIME_HIGH": ("Volatility Regime Thresholds", "high"),
    "VOLATILITY_REGIME_LOW": ("Volatility Regime Thresholds", "low"),
    "VIX_BULL_QUIET_CEILING": ("Vix Bull Quiet Ceiling", "value"),
    "VIX_FEAR_THRESHOLD": ("Vix Fear Threshold", "value"),
    "VIXY_VELOCITY_CRITICAL": ("Vixy Velocity Critical", "value"),
    "VVIX_SHOCK_THRESHOLD": ("Vvix Shock Threshold", "value"),
    "IEF_YIELD_ALERT_THRESHOLD": ("Ief Yield Alert Threshold", "value"),
    "TREND_SCORE_UP_THRESHOLD": ("Trend Score Up Threshold", "value"),
    "TREND_SCORE_DOWN_THRESHOLD": ("Trend Score Down Threshold", "value"),
    "RVOL_CONFIRMATION": ("Rvol Confirmation", "value"),
    "VWAP_EXECUTION_BLOCK": ("Vwap Execution Block", "value"),
    "RISK_FREE_RATE": ("Risk Free Rate", "value"),
    "MACRO_CALENDAR_TIER1_HOURS": ("Macro Calendar Proximity Hours", "tier 1"),
    "MANDATE_38_RSI": ("Check Mandate 38", "rsi"),
    "MANDATE_38_HOURS": ("Check Mandate 38", "hours"),
    "MANDATE_40_VWAP_EXTENSION_PCT": ("Check Mandate 40", "vwap_extension_pct"),
    "MANDATE_40_RSI": ("Check Mandate 40", "rsi"),
    "ENH_111_RSI": ("Check Enh 111", "rsi"),
    "MANDATE_54_DRAWDOWN_PCT": ("Check Mandate 54", "drawdown_pct"),
    "SSR_DROP_PCT": ("Check Mandate 54", "ssr_pct"),
    "ENH_16_F_GAP_PCT": ("Check Enh 16 F", "gap_pct"),
    "ENH_16_F_SHORT_GAMMA_GAP_PCT": ("Check Enh 16 F", "short_gamma_gap_pct"),
    "ENH_115_DROP_PCT": ("Check Enh 115", "drop_pct"),
    "MANDATE_52_VWAP_BREACH_PCT": ("Check Mandate 52", "vwap_breach_pct"),
    "MANDATE_47_SHIELD_END_HHMM": ("Check Mandate 47", "shield_end_hhmm"),
    "MANDATE_47_OVERRIDE_RVOL": ("Check Mandate 47", "override_rvol"),
    "ENH_249_START_HHMM": ("Check Enh 249", "start_hhmm"),
    "MANDATE_50_START_HHMM": ("Check Mandate 50", "start_hhmm"),
    "MANDATE_50_END_HHMM": ("Check Mandate 50", "end_hhmm"),
    "MANDATE_50_SUB_VWAP_PCT": ("Check Mandate 50", "sub_vwap_pct"),
    "MANDATE_50_RVOL": ("Check Mandate 50", "rvol"),
    "ENH_253_RVOL_START": ("Check Enh 253", "rvol_start"),
    "ENH_253_RVOL_END": ("Check Enh 253", "rvol_end"),
    "ENH_258_RETEST_WITHIN_PCT": ("Check Enh 258", "retest_within_pct"),
    "ENH_258_RVOL": ("Check Enh 258", "rvol"),
    "ENH_263_TRIM_PCT": ("Check Enh 263", "trim_pct"),
}
