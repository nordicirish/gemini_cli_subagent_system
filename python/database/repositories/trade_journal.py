"""
Trade Journal Repository (core schema v3).

Record of Owner-entered buys/sells. Rows are written inside the same UnitOfWork as the resulting
position and cash mutations (see SqlitePersistenceAdapter.record_trade) and share their changelog
correlation_id as `trade_id`. Rows are never deleted. The one change the app makes afterwards is
`correct_trade_cost`: the average cost a sale was booked against and its realized P&L, with the
old and new values written to financial_changelog in the same transaction.
All decimal values are stored as exact canonical TEXT.
"""

import sqlite3
import uuid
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
from python.database.repositories.financial import _FinancialMutationCapability, _acquire_mutation_credential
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
_COST_FIELDS = ("wac_eur_before", "wac_eur_after", "realized_pnl_eur")
_EDITABLE_FIELDS = (
    "shares", "price_usd", "fee", "fee_currency", "eurusd_rate",
    "shares_after", "wac_eur_before", "wac_eur_after",
    "realized_pnl_eur", "cash_eur_after", "cash_shortfall_eur", "note",
)


def _validate_trade_id(trade_id: Any) -> str:
    if not isinstance(trade_id, str) or len(trade_id) != 32 or any(c not in "0123456789abcdef" for c in trade_id):
        raise ValidationError("trade_id must be 32 lowercase hex characters")
    return trade_id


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

    def get_trade(self, account_id: str, trade_id: str) -> Optional[Dict[str, Any]]:
        """One recorded trade, or None. Decimal columns come back as exact Decimals."""
        self._check_active()
        norm_account = validate_identifier(account_id, "account_id")
        norm_id = _validate_trade_id(trade_id)
        raw = self._conn.execute(
            f"SELECT {', '.join(TRADE_JOURNAL_COLUMNS)} FROM trade_journal WHERE account_id = ? AND trade_id = ?",
            (norm_account, norm_id),
        ).fetchone()
        if raw is None:
            return None
        item = dict(zip(TRADE_JOURNAL_COLUMNS, raw))
        for c in _DECIMAL_COLUMNS:
            if item.get(c) is not None:
                item[c] = Decimal(item[c])
        return item

    def correct_trade_cost(
        self,
        account_id: str,
        trade_id: str,
        wac_eur_before: Decimal,
        wac_eur_after: Optional[Decimal],
        realized_pnl_eur: Decimal,
        correlation_id: Optional[str] = None,
        caller_role: Optional[str] = None,
        timestamp_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Rewrites a recorded SELL's average cost and realized P&L (computed by the caller).

        Only those three columns change; the old and new values go to financial_changelog
        (operation `correct_trade_cost`) inside the same transaction.
        """
        self._check_active()
        norm_account = validate_identifier(account_id, "account_id")
        norm_id = _validate_trade_id(trade_id)
        if wac_eur_before is None or realized_pnl_eur is None:
            raise ValidationError("A corrected sale needs an average cost and a realized P&L")
        after_state = {"trade_id": norm_id}
        for col, val in zip(_COST_FIELDS, (wac_eur_before, wac_eur_after, realized_pnl_eur)):
            after_state[col] = _to_text(col, val)
        if Decimal(after_state["wac_eur_before"]) <= 0:
            raise ValidationError("trade_journal.wac_eur_before must be > 0")
        valid_ts = validate_timestamp_utc(timestamp_utc)
        cid = correlation_id or uuid.uuid4().hex
        effective_actor = _resolve_effective_actor(caller_role)
        target_resource = f"trade_journal/{norm_account}/{norm_id}"
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource=target_resource,
            payload=after_state,
            caller_role=effective_actor,
        )

        from python.database.repositories.audit import FinancialChangelogRepository

        with repository_transaction(self._conn, uow=self._uow):
            found = self._conn.execute(
                "SELECT side, wac_eur_before, wac_eur_after, realized_pnl_eur FROM trade_journal "
                "WHERE account_id = ? AND trade_id = ?",
                (norm_account, norm_id),
            ).fetchone()
            if found is None:
                raise ValidationError("No recorded trade with that id")
            if found[0] != "SELL":
                raise ValidationError("Only a sale's average cost can be corrected")
            before_state = {"trade_id": norm_id, **dict(zip(_COST_FIELDS, found[1:]))}
            self._conn.execute(
                "UPDATE trade_journal SET wac_eur_before = ?, wac_eur_after = ?, realized_pnl_eur = ? "
                "WHERE account_id = ? AND trade_id = ?",
                (after_state["wac_eur_before"], after_state["wac_eur_after"], after_state["realized_pnl_eur"],
                 norm_account, norm_id),
            )
            increment_db_revision(self._conn, valid_ts)
            cap = _FinancialMutationCapability(
                credential=_acquire_mutation_credential(),
                connection=self._conn,
                correlation_id=cid,
                actor_role=effective_actor,
                operation_name="correct_trade_cost",
                target_resource=target_resource,
                before_state=before_state,
                after_state=after_state,
                approval_digest=None,
                timestamp_utc=valid_ts,
            )
            FinancialChangelogRepository(self._conn).append_entry(mutation_capability=cap)
        return {"before": before_state, "after": after_state, "correlation_id": cid}

    def update_trade(
        self,
        account_id: str,
        trade_id: str,
        fields: Dict[str, Any],
        correlation_id: Optional[str] = None,
        caller_role: Optional[str] = None,
        timestamp_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Updates an existing trade_journal row's editable fill/computed fields atomically with changelog."""
        self._check_active()
        norm_account = validate_identifier(account_id, "account_id")
        norm_id = _validate_trade_id(trade_id)
        if not isinstance(fields, dict) or not fields:
            raise ValidationError("fields must be a non-empty dictionary")
        unknown = set(fields) - set(_EDITABLE_FIELDS)
        if unknown:
            raise ValidationError(f"Non-editable trade_journal field(s): {sorted(unknown)}")

        cols = [c for c in _EDITABLE_FIELDS if c in fields]
        after_state: Dict[str, Any] = {"trade_id": norm_id}
        for col in cols:
            after_state[col] = _to_text(col, fields[col])

        valid_ts = validate_timestamp_utc(timestamp_utc)
        cid = correlation_id or uuid.uuid4().hex
        effective_actor = _resolve_effective_actor(caller_role)
        target_resource = f"trade_journal/{norm_account}/{norm_id}"
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource=target_resource,
            payload=after_state,
            caller_role=effective_actor,
        )

        from python.database.repositories.audit import FinancialChangelogRepository

        with repository_transaction(self._conn, uow=self._uow):
            found = self._conn.execute(
                f"SELECT {', '.join(cols)} FROM trade_journal WHERE account_id = ? AND trade_id = ?",
                (norm_account, norm_id),
            ).fetchone()
            if found is None:
                raise ValidationError("No recorded trade with that id")
            before_state: Dict[str, Any] = {"trade_id": norm_id, **dict(zip(cols, found))}
            assignments = ", ".join(f"{col} = ?" for col in cols)
            self._conn.execute(
                f"UPDATE trade_journal SET {assignments} WHERE account_id = ? AND trade_id = ?",
                tuple(after_state[col] for col in cols) + (norm_account, norm_id),
            )
            increment_db_revision(self._conn, valid_ts)
            cap = _FinancialMutationCapability(
                credential=_acquire_mutation_credential(),
                connection=self._conn,
                correlation_id=cid,
                actor_role=effective_actor,
                operation_name="edit_trade",
                target_resource=target_resource,
                before_state=before_state,
                after_state=after_state,
                approval_digest=None,
                timestamp_utc=valid_ts,
            )
            FinancialChangelogRepository(self._conn).append_entry(mutation_capability=cap)
        return {"before": before_state, "after": after_state, "correlation_id": cid}

    def delete_trade(
        self,
        account_id: str,
        trade_id: str,
        correlation_id: Optional[str] = None,
        caller_role: Optional[str] = None,
        timestamp_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Deletes a recorded trade row and appends a verified delete_trade audit entry."""
        self._check_active()
        norm_account = validate_identifier(account_id, "account_id")
        norm_id = str(trade_id or "").strip().lower()
        if len(norm_id) != 32 or any(c not in "0123456789abcdef" for c in norm_id):
            raise ValidationError("Invalid trade_id")
        valid_ts = validate_timestamp_utc(timestamp_utc)
        cid = correlation_id or uuid.uuid4().hex
        effective_actor = _resolve_effective_actor(caller_role)
        target_resource = f"trade_journal/{norm_account}/{norm_id}"
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource=target_resource,
            payload={"trade_id": norm_id, "action": "delete"},
            caller_role=effective_actor,
        )

        from python.database.repositories.audit import FinancialChangelogRepository

        with repository_transaction(self._conn, uow=self._uow):
            found = self._conn.execute(
                f"SELECT {', '.join(TRADE_JOURNAL_COLUMNS)} FROM trade_journal WHERE account_id = ? AND trade_id = ?",
                (norm_account, norm_id),
            ).fetchone()
            if found is None:
                raise ValidationError("No recorded trade with that id")
            before_state: Dict[str, Any] = dict(zip(TRADE_JOURNAL_COLUMNS, found))
            self._conn.execute(
                "DELETE FROM trade_journal WHERE account_id = ? AND trade_id = ?",
                (norm_account, norm_id),
            )
            increment_db_revision(self._conn, valid_ts)
            cap = _FinancialMutationCapability(
                credential=_acquire_mutation_credential(),
                connection=self._conn,
                correlation_id=cid,
                actor_role=effective_actor,
                operation_name="delete_trade",
                target_resource=target_resource,
                before_state=before_state,
                after_state=None,
                approval_digest=None,
                timestamp_utc=valid_ts,
            )
            FinancialChangelogRepository(self._conn).append_entry(mutation_capability=cap)
        return {"before": before_state, "correlation_id": cid}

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
