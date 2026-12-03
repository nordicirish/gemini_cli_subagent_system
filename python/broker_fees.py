"""Estimated Nordea costs for selling US shares online. Display only: recorded trades use the actual fee.

Prices from nordea.fi, December 2026. The level depends on the fees paid in the previous quarter.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Optional

NORDEA_LEVEL = 1  # the Owner's current level
NORDEA_US_FEES = {  # level: (share of the trade, minimum EUR)
    1: (Decimal("0.0020"), Decimal("8")),
    2: (Decimal("0.0018"), Decimal("8")),
    3: (Decimal("0.0015"), Decimal("5")),
    4: (Decimal("0.0006"), Decimal("3")),
}
CURRENCY_FEE = Decimal("0.003")


def estimate_sale(proceeds_usd: Decimal, eurusd_rate: Optional[Decimal]) -> Optional[Dict[str, float]]:
    """Fees and the amount received in EUR, or None without a live exchange rate."""
    if eurusd_rate is None or eurusd_rate <= 0 or proceeds_usd <= 0:
        return None
    gross = proceeds_usd / eurusd_rate
    rate, minimum = NORDEA_US_FEES[NORDEA_LEVEL]
    fee = max(gross * rate, minimum) + gross * CURRENCY_FEE
    cents = Decimal("0.01")
    return {
        "fee_eur": float(fee.quantize(cents, rounding=ROUND_HALF_UP)),
        "net_eur": float((gross - fee).quantize(cents, rounding=ROUND_HALF_UP)),
        "fee_pct": float((fee / gross * 100).quantize(cents, rounding=ROUND_HALF_UP)),
    }
