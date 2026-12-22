"""Estimated Nordea costs for trading US shares online. Recorded trades use the actual fee instead.

Prices from nordea.fi, December 2026. The level depends on the fees paid in the previous quarter.
"""

import json
import os
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Optional

LEVEL_PATH = os.path.join("cache", "nordea_level.json")  # chosen in the dashboard's Settings
DEFAULT_LEVEL = 1
NORDEA_US_FEES = {  # level: (share of the trade, minimum EUR)
    1: (Decimal("0.0020"), Decimal("8")),
    2: (Decimal("0.0018"), Decimal("8")),
    3: (Decimal("0.0015"), Decimal("5")),
    4: (Decimal("0.0006"), Decimal("3")),
}
CURRENCY_FEE = Decimal("0.003")
ROUND_TRIP_SPREAD = Decimal("0.0013")
EUR_OMXH_ROUND_TRIP_PCT = 0.25
# Nordea level-4 US round-trip floor (0.85%); used as baseline default in historical studies/backtests.
DEFAULT_US_FRICTION_HURDLE_PCT = round(
    float((2 * (NORDEA_US_FEES[4][0] + CURRENCY_FEE) + ROUND_TRIP_SPREAD) * 100),
    4,
)


def get_level() -> int:
    """The Owner's Nordea level; the most expensive one when none is saved."""
    try:
        with open(LEVEL_PATH, "r", encoding="utf-8") as f:
            level = json.load(f)["level"]
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_LEVEL
    return level if level in NORDEA_US_FEES else DEFAULT_LEVEL


def set_level(level: int) -> None:
    if level not in NORDEA_US_FEES:
        raise ValueError("level must be 1, 2, 3 or 4")
    os.makedirs(os.path.dirname(LEVEL_PATH), exist_ok=True)
    tmp = f"{LEVEL_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"level": level}, f)
    os.replace(tmp, LEVEL_PATH)


def round_trip_costs() -> Dict[str, Any]:
    """What buying and later selling a US stock costs, for the Council's minimum-gain check."""
    level = get_level()
    rate, minimum = NORDEA_US_FEES[level]
    return {
        "nordea_level": level,
        "us_round_trip_pct": float((2 * (rate + CURRENCY_FEE) + ROUND_TRIP_SPREAD) * 100),
        "min_fee_eur_per_trade": float(minimum),
    }


def estimate_sale(proceeds_usd: Decimal, eurusd_rate: Optional[Decimal]) -> Optional[Dict[str, float]]:
    """Fees and the amount received in EUR, or None without a live exchange rate."""
    if eurusd_rate is None or eurusd_rate <= 0 or proceeds_usd <= 0:
        return None
    gross = proceeds_usd / eurusd_rate
    rate, minimum = NORDEA_US_FEES[get_level()]
    fee = max(gross * rate, minimum) + gross * CURRENCY_FEE
    cents = Decimal("0.01")
    return {
        "fee_eur": float(fee.quantize(cents, rounding=ROUND_HALF_UP)),
        "net_eur": float((gross - fee).quantize(cents, rounding=ROUND_HALF_UP)),
        "fee_pct": float((fee / gross * 100).quantize(cents, rounding=ROUND_HALF_UP)),
    }
