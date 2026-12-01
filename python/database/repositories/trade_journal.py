"""
Trade Journal Repository (core schema v3).

Append-only record of Owner-entered buys/sells. Rows are written inside the same UnitOfWork as
the resulting position and cash mutations (see SqlitePersistenceAdapter.record_trade), share
their changelog correlation_id as `trade_id`, and are never updated or deleted by the app.
All decimal values are stored as exact canonical TEXT.
"""

import sqlite3
from decimal import Decimal
from typing import Any, Dict, List, Optional

from python.database.repositories.base import (
    BaseRepository,
    IntegrityConflictError,
    ValidationError,
    _resolve_effective_actor,
    decimal_to_canonical_str,
    increment_db_revision,
    repository_transaction,
    validate_identifier,
    validate_timestamp_utc,
)
from python.tool_registry import authorize_financial_mutation

__all__ = ["TradeJournalRepository", "TRADE_JOURNAL_COLUMNS"]

TRADE_JOURNAL_COLUMNS = (
    "trade_id",
    "account_id",
    "ticker",
    "side",
    "shares",
    "price_usd",
    "fee",
    "fee_currency",
    "eurusd_rate",
    "executed_at_utc",
    "recorded_at_utc",
    "market_price_usd",
    "market_price_source",
    "market_price_validity",
    "market_price_freshness",
    "market_price_observed_at",
    "market_session",
    "shares_before",
    "shares_after",
    "wac_eur_before",
    "wac_eur_after",
    "realized_pnl_eur",
    "cash_eur_before",
    "cash_eur_after",
    "cash_shortfall_eur",
    "note",
)

_DECIMAL_COLUMNS = frozenset({
    "shares", "price_usd", "fee", "eurusd_rate", "market_price_usd", "shares_before", "shares_after",
    "wac_eur_before", "wac_eur_after", "realized_pnl_eur", "cash_eur_before", "cash_eur_after",
    "cash_shortfall_eur",
})
_REQUIRED_COLUMNS = frozenset({
    "trade_id", "ticker", "side", "shares", "price_usd", "eurusd_rate", "executed_at_utc",
    "shares_before", "shares_after", "cash_eur_before", "cash_eur_after",
})
_MAX_TEXT = 500


def _to_text(col: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if col in _DECIMAL_COLUMNS:
        if isinstance(value, bool) or not isinstance(value, Decimal) or not value.is_finite():
            raise ValidationError(f"trade_journal.{col} must be a finite Decimal")
        return decimal_to_canonical_str(value)
    text = str(value)
    if len(text) > _MAX_TEXT:
        raise ValidationError(f"trade_journal.{col} exceeds {_MAX_TEXT} characters")
    return text


class TradeJournalRepository(BaseRepository):
    """Append-only trade journal bound to a core-database connection / UnitOfWork."""

    def insert_trade(self, record: Dict[str, Any], caller_role: Optional[str] = None) -> Dict[str, Any]:
        self._check_active()
        unknown = set(record) - set(TRADE_JOURNAL_COLUMNS)
        if unknown:
            raise ValidationError(f"Unknown trade_journal field(s): {sorted(unknown)}")
        missing = [c for c in _REQUIRED_COLUMNS if record.get(c) is None]
        if missing:
            raise ValidationError(f"Missing required trade_journal field(s): {sorted(missing)}")

        row = {c: _to_text(c, record.get(c)) for c in TRADE_JOURNAL_COLUMNS}
        row["account_id"] = validate_identifier(row.get("account_id") or "PRIMARY", "account_id")
        row["ticker"] = validate_identifier(row["ticker"], "ticker").upper()
        row["executed_at_utc"] = validate_timestamp_utc(row["executed_at_utc"])
        row["recorded_at_utc"] = validate_timestamp_utc(row.get("recorded_at_utc"))

        effective_actor = _resolve_effective_actor(caller_role)
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource=f"trade_journal/{row['account_id']}/{row['ticker']}",
            payload=row,
            caller_role=effective_actor,
        )

        cols = ", ".join(TRADE_JOURNAL_COLUMNS)
        marks = ", ".join("?" for _ in TRADE_JOURNAL_COLUMNS)
        with repository_transaction(self._conn, uow=self._uow):
            try:
                self._conn.execute(
                    f"INSERT INTO trade_journal ({cols}) VALUES ({marks})",
                    tuple(row[c] for c in TRADE_JOURNAL_COLUMNS),
                )
                increment_db_revision(self._conn, row["recorded_at_utc"])
            except sqlite3.IntegrityError as e:
                raise IntegrityConflictError(f"Integrity constraint violation recording trade: {e}") from e
        return row

    def list_trades(
        self,
        account_id: str = "PRIMARY",
        ticker: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """Newest first. Decimal columns come back as exact Decimals."""
        self._check_active()
        norm_account = validate_identifier(account_id, "account_id")
        lim = max(1, min(int(limit), 5000))
        sql = f"SELECT {', '.join(TRADE_JOURNAL_COLUMNS)} FROM trade_journal WHERE account_id = ?"
        params: List[Any] = [norm_account]
        if ticker:
            sql += " AND ticker = ?"
            params.append(validate_identifier(ticker, "ticker").upper())
        sql += " ORDER BY executed_at_utc DESC, id DESC LIMIT ?"
        params.append(lim)
        out: List[Dict[str, Any]] = []
        for raw in self._conn.execute(sql, params).fetchall():
            item = dict(zip(TRADE_JOURNAL_COLUMNS, raw))
            for c in _DECIMAL_COLUMNS:
                if item.get(c) is not None:
                    item[c] = Decimal(item[c])
            out.append(item)
        return out
