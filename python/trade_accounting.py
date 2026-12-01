"""
Trade journal accounting (pure functions, exact Decimal).

The Owner records buys and sells they have already executed at their broker. Recording a trade
updates holdings and EUR cash in the same transaction as the journal row (see
`SqlitePersistenceAdapter.record_trade`). This module only computes the effect; it does no I/O.

Conventions
- Prices are USD per share; WAC and cash are EUR. USD amounts convert at `eurusd_rate`
  (USD per 1 EUR): the rate from the Owner's contract note when given, else the live rate.
- Fee: the actual fee from the contract note, in EUR or USD. It is never estimated (broker
  fees vary by tier/volume). A buy fee is added to the cost basis; a sell fee reduces proceeds.
- Buy: shares add up and WAC(EUR) becomes the share-weighted average including the fee. Cash goes
  down by the cost. The journal records transactions the Owner already made, so a buy is never
  refused for lack of recorded cash: cash floors at 0 and the shortfall is reported so the Owner
  can check and correct their cash balance.
- Sell: shares go down, WAC is unchanged, cash goes up by net proceeds, and realized P&L (EUR) =
  net proceeds - shares x WAC. Selling more than the recorded holding is refused (it would leave
  negative shares); the Owner records the missing buy or corrects holdings first.

Rounding (ROUND_HALF_UP): shares <= 4 dp (input), WAC 4 dp, cash and P&L 2 dp.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

CENT = Decimal("0.01")
WAC_QUANT = Decimal("0.0001")
SIDES = ("BUY", "SELL")
FEE_CURRENCIES = ("EUR", "USD")


class TradeRejectedError(ValueError):
    """The trade cannot be applied to the recorded holdings (e.g. selling more than held)."""


@dataclass(frozen=True)
class TradeEffect:
    shares_before: Decimal
    shares_after: Decimal
    wac_eur_before: Optional[Decimal]
    wac_eur_after: Optional[Decimal]
    cash_eur_before: Decimal
    cash_eur_after: Decimal
    cash_shortfall_eur: Optional[Decimal]
    realized_pnl_eur: Optional[Decimal]
    gross_usd: Decimal
    gross_eur: Decimal
    fee_eur: Decimal


def _cents(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def compute_trade_effect(
    *,
    side: str,
    shares: Decimal,
    price_usd: Decimal,
    eurusd_rate: Decimal,
    held_shares: Decimal,
    held_wac_eur: Optional[Decimal],
    cash_eur: Decimal,
    fee: Optional[Decimal] = None,
    fee_currency: Optional[str] = None,
) -> TradeEffect:
    """Compute the new holding and EUR cash for one trade. All inputs are exact Decimals."""
    for name, val in (("shares", shares), ("price_usd", price_usd), ("eurusd_rate", eurusd_rate),
                      ("held_shares", held_shares), ("cash_eur", cash_eur)):
        if not isinstance(val, Decimal) or not val.is_finite():
            raise TypeError(f"{name} must be a finite Decimal")
    if side not in SIDES:
        raise ValueError(f"side must be one of {SIDES}")
    if shares <= 0 or price_usd <= 0 or eurusd_rate <= 0:
        raise ValueError("shares, price_usd and eurusd_rate must be > 0")
    if held_shares < 0 or cash_eur < 0:
        raise ValueError("recorded holdings and cash cannot be negative")

    fee_eur = Decimal("0")
    if fee is not None:
        if not isinstance(fee, Decimal) or not fee.is_finite() or fee < 0:
            raise ValueError("fee must be a non-negative Decimal")
        if fee_currency not in FEE_CURRENCIES:
            raise ValueError(f"fee_currency must be one of {FEE_CURRENCIES} when a fee is given")
        fee_eur = fee if fee_currency == "EUR" else fee / eurusd_rate

    gross_usd = shares * price_usd
    gross_eur = gross_usd / eurusd_rate
    wac_before = held_wac_eur if held_shares > 0 else None
    cash_before = _cents(cash_eur)

    if side == "BUY":
        shares_after = held_shares + shares
        cost_eur = gross_eur + fee_eur
        prior_cost = held_shares * (held_wac_eur or Decimal("0"))
        wac_after = ((prior_cost + cost_eur) / shares_after).quantize(WAC_QUANT, rounding=ROUND_HALF_UP)
        raw_cash = cash_before - _cents(cost_eur)
        realized = None
    else:
        if held_shares <= 0 or held_wac_eur is None or held_wac_eur <= 0:
            raise TradeRejectedError(
                "No recorded holding to sell. Record the earlier buy or add the holding first."
            )
        if shares > held_shares:
            raise TradeRejectedError(
                f"Cannot sell {shares} shares: only {held_shares} recorded. "
                "Record the missing buy or correct your holdings first."
            )
        shares_after = held_shares - shares
        wac_after = held_wac_eur if shares_after > 0 else None
        proceeds_eur = gross_eur - fee_eur
        raw_cash = cash_before + _cents(proceeds_eur)
        realized = _cents(proceeds_eur - shares * held_wac_eur)

    shortfall = None
    if raw_cash < 0:
        shortfall = -raw_cash
        raw_cash = Decimal("0.00")

    return TradeEffect(
        shares_before=held_shares,
        shares_after=shares_after,
        wac_eur_before=wac_before,
        wac_eur_after=wac_after,
        cash_eur_before=cash_before,
        cash_eur_after=_cents(raw_cash),
        cash_shortfall_eur=_cents(shortfall) if shortfall is not None else None,
        realized_pnl_eur=realized,
        gross_usd=_cents(gross_usd),
        gross_eur=_cents(gross_eur),
        fee_eur=_cents(fee_eur),
    )
