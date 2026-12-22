"""Shared trading thresholds used by the server code.

Each value mirrors an entry in gem_trading_rules/rules.md > System Thresholds, which is the
canonical source. RULES_SOURCE names that entry for every constant, and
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
}
