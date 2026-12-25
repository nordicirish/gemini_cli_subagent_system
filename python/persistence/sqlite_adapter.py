"""
SQLite-Backed Persistence Adapter for GEM.
Governed by Stage 2 Architecture and Agent Governance Framework.

Integrates application persistence operations with existing SQLite infrastructure:
- python/database/manager.py (DatabaseManager)
- python/database/repositories/unit_of_work.py (UnitOfWork)
- python/database/repositories/financial.py (CashRepository, PositionRepository, WatchlistRepository)
- python/database/repositories/governance.py (ScoutCategoryRepository, TradeLessonRepository, DecisionLogRepository)

Preserves exact UnitOfWork atomicity, transaction poisoning semantics,
and fail-closed authorization boundaries without modifying production databases.
"""

import copy
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple, Union
import uuid

try:
    from python.database.manager import DatabaseManager
    from python.database.repositories.unit_of_work import UnitOfWork
    from python.database.repositories.base import (
        RepositoryError,
        ValidationError,
        TransactionIntegrityError,
        decimal_to_canonical_str,
        validate_timestamp_utc,
    )
    from python.database.repositories.financial import PositionRepository, WatchlistRepository
    from python.database.repositories.governance import TradeLessonRepository
    from python.database.projections import SSoTProjectionGenerator
    from python.tool_registry import authorize_financial_mutation, get_active_caller_role
except ImportError:
    from database.manager import DatabaseManager
    from database.repositories.unit_of_work import UnitOfWork
    from database.repositories.base import (
        RepositoryError,
        ValidationError,
        TransactionIntegrityError,
        decimal_to_canonical_str,
        validate_timestamp_utc,
    )
    from database.repositories.financial import PositionRepository, WatchlistRepository
    from database.repositories.governance import TradeLessonRepository
    from database.projections import SSoTProjectionGenerator
    from tool_registry import authorize_financial_mutation, get_active_caller_role

from .contracts import (
    PersistenceAdapter,
    PersistenceValidationError,
    PersistenceIntegrityError,
    PersistenceError,
    format_financial_decimal,
    validate_financial_decimal,
    validate_finite_float,
)

# Bare import first: fx_rates holds process-wide quote state, so it must resolve to the same
# module instance the web server's refresher updates (not a separate python.fx_rates copy).
try:
    from fx_rates import derive_usd_cash, get_eurusd
except ImportError:
    from python.fx_rates import derive_usd_cash, get_eurusd

try:
    from trade_accounting import FEE_CURRENCIES, SIDES, TradeRejectedError, compute_trade_effect
except ImportError:
    from python.trade_accounting import FEE_CURRENCIES, SIDES, TradeRejectedError, compute_trade_effect

_MARKET_TEXT_FIELDS = ("source", "validity", "freshness", "observed_at", "session")


_UNSET = object()


class SqlitePersistenceAdapter(PersistenceAdapter):
    """
    SQLite persistence adapter utilizing existing UnitOfWork and repository infrastructure.
    Used in controlled integration and automated testing environments.
    """

    def __init__(self, db_manager: DatabaseManager, base_ssot_path: Union[str, None, object] = _UNSET):
        if db_manager is None:
            raise ValueError("db_manager cannot be None")
        self._db_manager = db_manager
        if base_ssot_path is _UNSET:
            self._base_ssot_path = "context/ssot.json"
        elif base_ssot_path is None:
            self._base_ssot_path = None
        else:
            self._base_ssot_path = str(base_ssot_path)
        self._base_doc_lock = threading.Lock()
        self._base_doc_cache_key: Optional[Tuple[str, int, int]] = None
        self._base_doc_cache_value: Optional[Dict[str, Any]] = None

    @property
    def backend_name(self) -> str:
        return "sqlite"

    @property
    def db_manager(self) -> DatabaseManager:
        return self._db_manager

    # -----------------------------------------------------------------------
    # Portfolio State & SSoT Operations
    # -----------------------------------------------------------------------

    def _load_base_ssot_document(self) -> Optional[Dict[str, Any]]:
        """Loads and mtime-caches the non-tabular base SSoT JSON template."""
        if self._base_ssot_path is None:
            return None
        try:
            abs_path = os.path.abspath(self._base_ssot_path)
            stat = os.stat(abs_path)
            cache_key = (abs_path, int(stat.st_mtime_ns), int(stat.st_size))
            with self._base_doc_lock:
                if self._base_doc_cache_key == cache_key and self._base_doc_cache_value is not None:
                    return copy.deepcopy(self._base_doc_cache_value)

            with open(self._base_ssot_path, "r", encoding="utf-8") as source:
                base_doc = json.load(source)

            if not isinstance(base_doc, dict):
                raise PersistenceValidationError(
                    f"Base SSoT document at '{self._base_ssot_path}' must have a dictionary root."
                )

            with self._base_doc_lock:
                self._base_doc_cache_key = cache_key
                self._base_doc_cache_value = copy.deepcopy(base_doc)
            return base_doc
        except (OSError, json.JSONDecodeError, UnicodeError, PersistenceValidationError) as exc:
            raise PersistenceIntegrityError(
                f"Cannot generate canonical SSoT projection: base document at '{self._base_ssot_path}' is unavailable or invalid: {exc}"
            ) from exc

    def _generate_ssot_projection(self, *, include_history: bool = True) -> Dict[str, Any]:
        base_doc = self._load_base_ssot_document()
        try:
            with self._db_manager.connection() as conn:
                generator = SSoTProjectionGenerator(self._db_manager)
                return generator.generate(conn, base_document=base_doc, include_history=include_history)
        except (PersistenceValidationError, PersistenceIntegrityError):
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to retrieve canonical SSoT projection from SQLite: {e}") from e

    def get_ssot_data(self) -> Dict[str, Any]:
        """Projects current SQLite state into a canonical SSoT dictionary using SSoTProjectionGenerator."""
        return self._generate_ssot_projection(include_history=True)

    def get_ssot_data_slim(self) -> Dict[str, Any]:
        """Projects SQLite state without decision_log or trade_lessons history arrays."""
        return self._generate_ssot_projection(include_history=False)

    def get_daemon_cycle_snapshot(self) -> Dict[str, Any]:
        """Reads slim SSoT projection, trade lessons, and active tickers on one consistent connection."""
        base_doc = self._load_base_ssot_document()
        try:
            with self._db_manager.connection() as conn:
                caller_in_tx = bool(conn.in_transaction)
                we_started_tx = False
                if not caller_in_tx:
                    conn.execute("BEGIN;")
                    we_started_tx = True
                try:
                    generator = SSoTProjectionGenerator(self._db_manager)
                    ssot_slim = generator.generate(conn, base_document=base_doc, include_history=False)

                    lessons = TradeLessonRepository(conn).list_lessons()
                    trade_lessons = [
                        {
                            "id": idx + 1,
                            "rule_code": l.rule_code,
                            "rule": f"{l.rule_code}: {l.directive_text}",
                            "directive_text": l.directive_text,
                            "category": l.category,
                            "status": l.status,
                        }
                        for idx, l in enumerate(lessons)
                    ]

                    ssot_tickers: List[str] = []
                    for p in PositionRepository(conn).list_positions("PRIMARY"):
                        if p.shares > Decimal("0") and p.ticker not in ssot_tickers:
                            ssot_tickers.append(p.ticker)
                    for item in WatchlistRepository(conn).list_watchlist():
                        if item.status == "ACTIVE" and item.ticker not in ssot_tickers:
                            ssot_tickers.append(item.ticker)

                    return {
                        "ssot_slim": ssot_slim,
                        "trade_lessons": trade_lessons,
                        "ssot_tickers": ssot_tickers,
                        "held_and_watched": {t.upper() for t in ssot_tickers},
                    }
                finally:
                    if we_started_tx and conn.in_transaction:
                        conn.rollback()
        except (PersistenceValidationError, PersistenceIntegrityError):
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to retrieve daemon cycle snapshot from SQLite: {e}") from e

    def _normalize_portfolio_items(self, portfolio: Any) -> Dict[str, Dict[str, Decimal]]:
        if not isinstance(portfolio, list):
            raise PersistenceValidationError("Portfolio must be a list of position dictionaries")

        new_map: Dict[str, Dict[str, Decimal]] = {}
        for item in portfolio:
            if not isinstance(item, dict):
                raise PersistenceValidationError("Portfolio item must be a dictionary")
            t_raw = item.get("ticker", "")
            if not isinstance(t_raw, str) or not t_raw.strip():
                raise PersistenceValidationError("Portfolio item missing ticker")
            t = t_raw.strip().upper()
            shares_val = item["shares"] if "shares" in item else Decimal("0")
            wac_val = item["wac"] if "wac" in item else Decimal("0")
            shares_dec = validate_financial_decimal(
                shares_val, f"shares for {t}", max_scale=4, allow_zero=True, non_negative=True
            )
            wac_dec = validate_financial_decimal(
                wac_val, f"wac for {t}", max_scale=4, allow_zero=True, non_negative=True
            )
            if shares_dec > Decimal("0"):
                if wac_dec == Decimal("0"):
                    raise PersistenceValidationError(
                        f"Cost basis (WAC) must be greater than 0 for active position {t}"
                    )
                new_map[t] = {
                    "shares": shares_dec,
                    "wac": wac_dec,
                }
        return new_map

    def _reconcile_portfolio_and_cash_in_uow(
        self,
        uow: UnitOfWork,
        new_map: Optional[Dict[str, Dict[str, Decimal]]],
        eur_dec: Optional[Decimal],
        usd_dec: Optional[Decimal],
        caller_role: Optional[str] = None,
    ) -> None:
        if eur_dec is not None:
            uow.cash.set_cash_balance(
                account_id="PRIMARY",
                currency="EUR",
                amount=eur_dec,
                caller_role=caller_role,
            )

        if usd_dec is not None:
            uow.cash.set_cash_balance(
                account_id="PRIMARY",
                currency="USD",
                amount=usd_dec,
                caller_role=caller_role,
            )

        if new_map is not None:
            existing_positions = uow.positions.list_positions("PRIMARY")
            existing_map = {p.ticker: p for p in existing_positions}

            for t in existing_map:
                if t not in new_map:
                    uow.positions.delete_position("PRIMARY", t, caller_role=caller_role)

            for t, data in new_map.items():
                uow.positions.upsert_position(
                    account_id="PRIMARY",
                    ticker=t,
                    shares=data["shares"],
                    wac_eur=data["wac"],
                    caller_role=caller_role,
                )

    @staticmethod
    def _resolve_usd_cash(eur_dec: Decimal, usd_dec: Optional[Decimal]) -> Optional[Decimal]:
        """
        Explicit positive USD cash is kept. Otherwise USD is the EUR equivalent at the live
        EUR/USD rate (cents, ROUND_HALF_UP). Returns None (leave stored USD unchanged) when EUR
        cash is positive but no fresh rate exists; zero EUR cash maps to zero USD.
        """
        if usd_dec is not None and (usd_dec > Decimal("0") or eur_dec == Decimal("0")):
            return usd_dec
        if eur_dec == Decimal("0"):
            return Decimal("0.00")
        quote = get_eurusd()
        return derive_usd_cash(eur_dec, quote) if quote else None

    def _parse_payload_input(self, payload: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, str):
            clean_str = payload.strip()
            if "```" in clean_str:
                m = re.search(r"```(?:json)?\s*(.*?)\s*```", clean_str, re.IGNORECASE | re.DOTALL)
                if m:
                    clean_str = m.group(1).strip()
            clean_str = re.sub(r"\[cite_start\]", "", clean_str)
            clean_str = re.sub(r"\[cite:\s*\d+(?:,\s*\d+)*\]", "", clean_str).strip()
            if not (clean_str.startswith("{") or clean_str.startswith("[")):
                sb = clean_str.find("{")
                eb = clean_str.rfind("}")
                if sb != -1 and eb != -1 and eb > sb:
                    clean_str = clean_str[sb : eb + 1]
            try:
                parsed = json.loads(clean_str, parse_float=Decimal)
            except json.JSONDecodeError as jde:
                raise PersistenceValidationError(f"Invalid JSON payload: {jde}") from jde
            if not isinstance(parsed, dict):
                raise PersistenceValidationError("Payload must resolve to a dictionary.")
            return parsed
        raise PersistenceValidationError(f"Unsupported payload type: {type(payload).__name__}")

    def _extract_lessons_from_payload(self, data: Dict[str, Any]) -> List[Any]:
        extracted: List[Any] = []
        ms = data.get("mutable_state") if isinstance(data.get("mutable_state"), dict) else {}
        ep = data.get("EXECUTION_PAYLOAD") if isinstance(data.get("EXECUTION_PAYLOAD"), dict) else {}
        for scope in (data, ms, ep):
            for key in ("trade_lessons", "new_trade_lessons", "compressed_trade_lessons"):
                if key not in scope:
                    continue
                val = scope.get(key)
                if val is None:
                    continue
                if isinstance(val, list):
                    extracted.extend(val)
                elif isinstance(val, (dict, str)):
                    extracted.append(val)
                else:
                    raise PersistenceValidationError(
                        f"Invalid trade lessons structure for key '{key}': got {type(val).__name__}"
                    )
        return extracted

    def _save_lessons_in_uow(
        self,
        uow: UnitOfWork,
        raw_lessons: List[Any],
        caller_role: Optional[str] = None,
    ) -> None:
        for idx, item in enumerate(raw_lessons):
            if isinstance(item, str):
                code = f"L-{idx + 1}"
                directive = item
                category = "RISK"
                status = "ACTIVE"
            elif isinstance(item, dict):
                rule_text = item.get("rule", item.get("directive_text", ""))
                if not isinstance(rule_text, str):
                    raise PersistenceValidationError("Trade lesson rule/directive_text must be a string")
                if ":" in rule_text:
                    parts = rule_text.split(":", 1)
                    code = parts[0].strip()
                    directive = parts[1].strip()
                else:
                    code = item.get("rule_code", f"L-{idx + 1}")
                    directive = rule_text
                if not isinstance(directive, str) or not directive.strip():
                    raise PersistenceValidationError(f"Trade lesson at index {idx} has empty directive text")
                category = str(item.get("category", "RISK"))
                status = str(item.get("status", "ACTIVE"))
            else:
                raise PersistenceValidationError(
                    f"Unsupported trade lesson entry type at index {idx}: {type(item).__name__}"
                )

            clean_code = re.sub(r"[^A-Za-z0-9_-]", "", str(code)).upper() or f"L-{idx + 1}"
            uow.trade_lessons.upsert_lesson(
                rule_code=clean_code,
                directive_text=directive,
                category=category,
                status=status,
                caller_role=caller_role,
            )

    def _extract_decision_params_from_payload(
        self,
        data: Dict[str, Any],
        portfolio_source: Any = None,
    ) -> Optional[Dict[str, Any]]:
        ms = data.get("mutable_state") if isinstance(data.get("mutable_state"), dict) else {}
        ep = data.get("EXECUTION_PAYLOAD") if isinstance(data.get("EXECUTION_PAYLOAD"), dict) else {}

        explicit_entry = data.get("decision_log_entry") or ms.get("decision_log_entry") or ep.get("decision_log_entry")
        if explicit_entry is not None and not isinstance(explicit_entry, dict):
            raise PersistenceValidationError("decision_log_entry must be a dictionary")

        has_portfolio_decision = isinstance(portfolio_source, list) and any(
            isinstance(item, dict) and (item.get("trade_state") or item.get("action") or item.get("scrutiny_audit"))
            for item in portfolio_source
        )
        decision_keys = (
            "decision",
            "council_decision",
            "council_debate",
            "decisions",
            "recommendation",
            "final_decision",
            "action",
            "outcome",
            "trigger_context",
        )
        has_decision_key = any(k in data or k in ms or k in ep for k in decision_keys)

        if explicit_entry is None and not has_decision_key and not has_portfolio_decision:
            return None

        entry = explicit_entry or {}
        first_decision_item = None
        if isinstance(portfolio_source, list):
            for item in portfolio_source:
                if isinstance(item, dict) and (item.get("trade_state") or item.get("action") or item.get("scrutiny_audit")):
                    first_decision_item = item
                    break

        session_id = entry.get("session_id") or data.get("session_id") or uuid.uuid4().hex
        # A whole-portfolio payload is a session record, not a decision about its first holding (amendment A-4).
        ticker = entry.get("ticker") or "SESSION"
        action_proposed = (
            entry.get("action_proposed")
            or entry.get("outcome")
            or data.get("action")
            or data.get("final_decision")
            or data.get("recommendation")
            or (first_decision_item.get("trade_state") or first_decision_item.get("action") if first_decision_item else None)
            or "HOLD"
        )
        decision_outcome = (
            entry.get("decision_outcome")
            or entry.get("outcome")
            or data.get("decision")
            or data.get("council_decision")
            or "AUTO_LOGGED"
        )
        raw_votes = entry.get("votes", entry.get("council_debate", data.get("council_debate", {})))
        if isinstance(raw_votes, dict):
            votes = raw_votes
        elif raw_votes is None:
            votes = {}
        else:
            votes = {"summary": raw_votes}

        transcript_text = entry.get(
            "transcript_text",
            entry.get("lesson", json.dumps(data, default=decimal_to_canonical_str)),
        )
        ts = entry.get("timestamp_utc") or data.get("timestamp_utc")
        if ts is None:
            cand_ts = entry.get("timestamp")
            if isinstance(cand_ts, str) and (cand_ts.endswith("Z") or cand_ts.endswith("+00:00")):
                ts = cand_ts
            else:
                ts = datetime.now(timezone.utc).isoformat()

        return {
            "session_id": session_id,
            "ticker": ticker,
            "action_proposed": action_proposed,
            "decision_outcome": decision_outcome,
            "votes": votes,
            "transcript_text": transcript_text,
            "timestamp_utc": ts,
        }

    def get_portfolio_basket(self) -> Dict[str, Any]:
        """Retrieves active holdings and cash balances from SQLite as exact Decimals."""
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                cash_eur_rec = uow.cash.get_cash("PRIMARY", "EUR")
                cash_usd_rec = uow.cash.get_cash("PRIMARY", "USD")
                positions_recs = uow.positions.list_positions("PRIMARY")

                portfolio = []
                for p in positions_recs:
                    shares_val = validate_financial_decimal(
                        p.shares, f"shares for {p.ticker}", max_scale=4, allow_zero=True, non_negative=True
                    )
                    wac_val = validate_financial_decimal(
                        p.wac_eur, f"wac for {p.ticker}", max_scale=4, allow_zero=True, non_negative=True
                    )
                    if shares_val > Decimal("0"):
                        portfolio.append({
                            "ticker": p.ticker,
                            "shares": shares_val,
                            "wac": wac_val,
                        })

                eur_raw = cash_eur_rec.amount if cash_eur_rec else Decimal("0.00")
                usd_raw = cash_usd_rec.amount if cash_usd_rec else Decimal("0.00")
                eur_amount = validate_financial_decimal(
                    eur_raw, "unallocated_cash_eur", max_scale=2, allow_zero=True, non_negative=True
                )
                usd_amount = validate_financial_decimal(
                    usd_raw, "unallocated_cash_usd", max_scale=2, allow_zero=True, non_negative=True
                )
                quote = get_eurusd()

                return {
                    "portfolio": portfolio,
                    "unallocated_cash_eur": eur_amount,
                    "unallocated_cash_usd": usd_amount,
                    # Live rate, or None when no fresh quote exists (never a default rate)
                    "eurusd_rate": quote.rate if quote else None,
                    "eurusd_rate_as_of": quote.as_of_utc if quote else None,
                }
        except (PersistenceValidationError, PersistenceIntegrityError):
            raise
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except Exception as e:
            raise PersistenceError(f"Failed to retrieve portfolio basket from SQLite: {e}") from e

    def save_portfolio_basket(
        self,
        portfolio: List[Dict[str, Any]],
        unallocated_cash_eur: Union[Decimal, int, str],
        unallocated_cash_usd: Optional[Union[Decimal, int, str]] = None,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Atomically updates cash and position records inside a single UnitOfWork transaction.
        Enforces exact Decimal validation, authorization, and automatic rollback on failure.

        USD cash omitted (or 0 while EUR cash > 0) is derived from EUR at the live EUR/USD rate;
        with no fresh rate the stored USD cash is left unchanged rather than guessed.
        """
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="portfolio_basket",
            payload={"portfolio": portfolio, "cash_eur": unallocated_cash_eur},
            caller_role=caller_role,
        )

        new_map = self._normalize_portfolio_items(portfolio)
        eur_dec = validate_financial_decimal(
            unallocated_cash_eur, "unallocated_cash_eur", max_scale=2, allow_zero=True, non_negative=True
        )
        usd_dec = (
            validate_financial_decimal(
                unallocated_cash_usd, "unallocated_cash_usd", max_scale=2, allow_zero=True, non_negative=True
            )
            if unallocated_cash_usd is not None
            else None
        )
        usd_dec = self._resolve_usd_cash(eur_dec, usd_dec)

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                self._reconcile_portfolio_and_cash_in_uow(
                    uow=uow,
                    new_map=new_map,
                    eur_dec=eur_dec,
                    usd_dec=usd_dec,
                    caller_role=caller_role,
                )
                if usd_dec is None:
                    stored_usd = uow.cash.get_cash("PRIMARY", "USD")
                    usd_dec = stored_usd.amount if stored_usd else Decimal("0.00")

            return {
                "status": "success",
                "portfolio": [
                    {"ticker": t, "shares": d["shares"], "wac": d["wac"]}
                    for t, d in new_map.items()
                ],
                "unallocated_cash_eur": eur_dec,
                "unallocated_cash_usd": usd_dec,
            }
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except Exception as e:
            raise PersistenceError(f"Failed to save portfolio basket in SQLite: {e}") from e

    def record_trade(
        self,
        trade: Dict[str, Any],
        market: Optional[Dict[str, Any]] = None,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Records one executed buy/sell in trade_journal and applies it to the position and EUR cash
        in a single UnitOfWork (all-or-nothing). See python/trade_accounting.py for the rules.

        `trade`: ticker, side (BUY/SELL), shares, price_usd, optional fee + fee_currency,
        optional eurusd_rate (from the contract note; else the live rate is required),
        optional executed_at_utc (default now) and note.
        `market`: the quote the app had when the trade was recorded (price_usd, source, validity,
        freshness, observed_at, session); stored as-is for analysis, never used for the math.
        """
        if not isinstance(trade, dict):
            raise PersistenceValidationError("Trade must be an object")
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="trade_journal",
            payload=trade,
            caller_role=caller_role,
        )

        ticker_raw = trade.get("ticker")
        if not isinstance(ticker_raw, str) or not ticker_raw.strip():
            raise PersistenceValidationError("Trade ticker is required")
        ticker = ticker_raw.strip().upper()
        side = str(trade.get("side") or "").strip().upper()
        if side not in SIDES:
            raise PersistenceValidationError(f"Trade side must be one of {SIDES}")
        shares = validate_financial_decimal(trade.get("shares"), "shares", max_scale=4, allow_zero=False)
        price_usd = validate_financial_decimal(trade.get("price_usd"), "price_usd", max_scale=6, allow_zero=False)

        fee = None
        fee_currency = None
        if trade.get("fee") is not None:
            fee = validate_financial_decimal(trade.get("fee"), "fee", max_scale=4, allow_zero=True)
            fee_currency = str(trade.get("fee_currency") or "").strip().upper()
            if fee_currency not in FEE_CURRENCIES:
                raise PersistenceValidationError(f"fee_currency must be one of {FEE_CURRENCIES} when a fee is given")

        if trade.get("eurusd_rate") is not None:
            rate = validate_financial_decimal(trade.get("eurusd_rate"), "eurusd_rate", max_scale=6, allow_zero=False)
            if not (Decimal("0.5") <= rate <= Decimal("2.0")):
                raise PersistenceValidationError("eurusd_rate must be between 0.5 and 2.0 USD per EUR")
        else:
            quote = get_eurusd()
            if quote is None:
                raise PersistenceValidationError(
                    "No live EUR/USD rate available: enter the rate from your contract note"
                )
            rate = quote.rate

        try:
            executed_at = validate_timestamp_utc(trade.get("executed_at_utc"))
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        note = trade.get("note")
        if note is not None:
            note = str(note).strip()[:500] or None

        mkt = market if isinstance(market, dict) else {}
        mkt_price = mkt.get("price_usd")
        if mkt_price is not None:
            try:
                mkt_price = validate_financial_decimal(mkt_price, "market_price_usd", max_scale=6, allow_zero=False)
            except PersistenceValidationError:
                mkt_price = None  # a bad snapshot quote is dropped, never coerced
        mkt_text = {k: (str(mkt[k])[:64] if mkt.get(k) is not None else None) for k in _MARKET_TEXT_FIELDS}

        trade_id = uuid.uuid4().hex
        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                pos = uow.positions.get_position("PRIMARY", ticker)
                cash_rec = uow.cash.get_cash("PRIMARY", "EUR")
                held_shares = Decimal(pos.shares) if pos else Decimal("0")
                held_wac = Decimal(pos.wac_eur) if pos else None
                cash_eur = Decimal(cash_rec.amount) if cash_rec else Decimal("0.00")

                effect = compute_trade_effect(
                    side=side,
                    shares=shares,
                    price_usd=price_usd,
                    eurusd_rate=rate,
                    held_shares=held_shares,
                    held_wac_eur=held_wac,
                    cash_eur=cash_eur,
                    fee=fee,
                    fee_currency=fee_currency,
                )

                if effect.shares_after > Decimal("0"):
                    uow.positions.upsert_position(
                        account_id="PRIMARY",
                        ticker=ticker,
                        shares=effect.shares_after,
                        wac_eur=effect.wac_eur_after,
                        correlation_id=trade_id,
                        caller_role=caller_role,
                    )
                else:
                    uow.positions.delete_position("PRIMARY", ticker, correlation_id=trade_id, caller_role=caller_role)

                uow.cash.set_cash_balance(
                    account_id="PRIMARY", currency="EUR", amount=effect.cash_eur_after,
                    correlation_id=trade_id, caller_role=caller_role,
                )
                # USD cash mirrors EUR at the live rate; left unchanged when no fresh rate exists.
                usd_after = self._resolve_usd_cash(effect.cash_eur_after, None)
                if usd_after is not None:
                    uow.cash.set_cash_balance(
                        account_id="PRIMARY", currency="USD", amount=usd_after,
                        correlation_id=trade_id, caller_role=caller_role,
                    )

                row = uow.trade_journal.insert_trade({
                    "trade_id": trade_id,
                    "account_id": "PRIMARY",
                    "ticker": ticker,
                    "side": side,
                    "shares": shares,
                    "price_usd": price_usd,
                    "fee": fee,
                    "fee_currency": fee_currency,
                    "eurusd_rate": rate,
                    "executed_at_utc": executed_at,
                    "market_price_usd": mkt_price,
                    "market_price_source": mkt_text["source"],
                    "market_price_validity": mkt_text["validity"],
                    "market_price_freshness": mkt_text["freshness"],
                    "market_price_observed_at": mkt_text["observed_at"],
                    "market_session": mkt_text["session"],
                    "shares_before": effect.shares_before,
                    "shares_after": effect.shares_after,
                    "wac_eur_before": effect.wac_eur_before,
                    "wac_eur_after": effect.wac_eur_after,
                    "realized_pnl_eur": effect.realized_pnl_eur,
                    "cash_eur_before": effect.cash_eur_before,
                    "cash_eur_after": effect.cash_eur_after,
                    "cash_shortfall_eur": effect.cash_shortfall_eur,
                    "note": note,
                }, caller_role=caller_role)
        except TradeRejectedError as tre:
            raise PersistenceValidationError(str(tre)) from tre
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except Exception as e:
            raise PersistenceError(f"Failed to record trade in SQLite: {e}") from e

        warnings: List[str] = []
        if effect.cash_shortfall_eur is not None:
            warnings.append(
                f"This buy cost EUR {effect.cash_shortfall_eur} more than your recorded cash, so cash was set "
                "to EUR 0.00. Please check your actual cash balance and adjust it under Edit holdings & cash."
            )
        return {
            "status": "success",
            "trade": self._trade_public(row),
            "fee_eur": effect.fee_eur,
            "gross_usd": effect.gross_usd,
            "gross_eur": effect.gross_eur,
            "warnings": warnings,
        }

    @staticmethod
    def _trade_public(row: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(row)
        for k, v in list(out.items()):
            if isinstance(v, str) and k in (
                "shares", "price_usd", "fee", "eurusd_rate", "market_price_usd", "shares_before", "shares_after",
                "wac_eur_before", "wac_eur_after", "realized_pnl_eur", "cash_eur_before", "cash_eur_after",
                "cash_shortfall_eur",
            ):
                out[k] = Decimal(v)
        return out

    def correct_trade_cost(
        self,
        trade_id: str,
        wac_eur: Any,
        update_holding: bool = False,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Corrects the average cost (EUR) a recorded sale was booked against and recomputes its
        realized P&L with the same rules as record_trade. Shares, prices, FX, fee and cash are
        unchanged: a sale's proceeds do not depend on the average cost.

        `update_holding`: also set the holding's average cost to `wac_eur`, in the same
        transaction. Allowed only when this sale is the stock's latest trade and the holding still
        has the shares the sale left.
        """
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="trade_journal",
            payload={"trade_id": trade_id, "wac_eur": wac_eur, "update_holding": update_holding},
            caller_role=caller_role,
        )
        tid = str(trade_id or "").strip().lower()
        if len(tid) != 32 or any(c not in "0123456789abcdef" for c in tid):
            raise PersistenceValidationError("Unknown trade")
        if not isinstance(update_holding, bool):
            raise PersistenceValidationError("update_holding must be true or false")
        wac = validate_financial_decimal(wac_eur, "wac_eur", max_scale=4, allow_zero=False)

        cid = uuid.uuid4().hex
        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                row = uow.trade_journal.get_trade("PRIMARY", tid)
                if row is None:
                    raise PersistenceValidationError("Unknown trade")
                if row["side"] != "SELL":
                    raise PersistenceValidationError("Only a sale can be corrected: a buy sets the average cost itself.")
                ticker = row["ticker"]
                effect = compute_trade_effect(
                    side="SELL",
                    shares=row["shares"],
                    price_usd=row["price_usd"],
                    eurusd_rate=row["eurusd_rate"],
                    held_shares=row["shares_before"],
                    held_wac_eur=wac,
                    cash_eur=row["cash_eur_before"],
                    fee=row["fee"],
                    fee_currency=row["fee_currency"],
                )
                # The recomputed sale must reproduce what was recorded apart from the cost.
                if effect.shares_after != row["shares_after"] or effect.cash_eur_after != row["cash_eur_after"]:
                    raise PersistenceIntegrityError(
                        "This sale's recorded figures don't add up, so it was not changed."
                    )

                holding_updated = False
                if update_holding:
                    latest = uow.trade_journal.list_trades("PRIMARY", ticker=ticker, limit=1)
                    if not latest or latest[0]["trade_id"] != tid:
                        raise PersistenceValidationError(
                            f"There is a later {ticker} trade, so the holding was not changed. "
                            "Untick the holding option, or set the cost under Edit holdings & cash."
                        )
                    pos = uow.positions.get_position("PRIMARY", ticker)
                    if pos is None or effect.shares_after <= 0:
                        raise PersistenceValidationError(f"You no longer hold {ticker}, so there is no holding to update.")
                    if Decimal(pos.shares) != effect.shares_after:
                        raise PersistenceValidationError(
                            f"Your {ticker} holding is {pos.shares} shares, not the {effect.shares_after} this sale "
                            "left, so it was not changed. Set the cost under Edit holdings & cash."
                        )

                change = uow.trade_journal.correct_trade_cost(
                    "PRIMARY",
                    tid,
                    wac_eur_before=wac,
                    wac_eur_after=effect.wac_eur_after,
                    realized_pnl_eur=effect.realized_pnl_eur,
                    correlation_id=cid,
                    caller_role=caller_role,
                )
                if update_holding:
                    uow.positions.upsert_position(
                        account_id="PRIMARY",
                        ticker=ticker,
                        shares=pos.shares,
                        wac_eur=wac,
                        correlation_id=cid,
                        caller_role=caller_role,
                    )
                    holding_updated = True
                updated = uow.trade_journal.get_trade("PRIMARY", tid)
        except TradeRejectedError as tre:
            raise PersistenceValidationError(str(tre)) from tre
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError, PersistenceIntegrityError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except Exception as e:
            raise PersistenceError(f"Failed to correct trade in SQLite: {e}") from e

        before = change["before"]
        return {
            "status": "success",
            "trade": self._trade_public(updated),
            "previous": {
                "wac_eur_before": Decimal(before["wac_eur_before"]) if before.get("wac_eur_before") else None,
                "realized_pnl_eur": Decimal(before["realized_pnl_eur"]) if before.get("realized_pnl_eur") else None,
            },
            "holding_updated": holding_updated,
            "correlation_id": cid,
        }

    def edit_trade(
        self,
        trade_id: str,
        patch: Dict[str, Any],
        apply_to_portfolio: bool = True,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Edits a recorded BUY or SELL (shares, price_usd, fee, fee_currency, eurusd_rate, wac_eur_before, note)
        and recomputes its shares_after, wac_eur_after, realized_pnl_eur, and cash_eur_after.

        When `apply_to_portfolio=True`:
        - Adjusts EUR cash (and mirrored USD cash) by the exact cash delta `(new_cash_after - old_cash_after)`.
        - Updates the holding (shares and/or WAC) if affected and this trade is the stock's latest trade.
        """
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="trade_journal",
            payload={"trade_id": trade_id, "patch": patch, "apply_to_portfolio": apply_to_portfolio},
            caller_role=caller_role,
        )
        tid = str(trade_id or "").strip().lower()
        if len(tid) != 32 or any(c not in "0123456789abcdef" for c in tid):
            raise PersistenceValidationError("Unknown trade")
        if not isinstance(apply_to_portfolio, bool):
            raise PersistenceValidationError("apply_to_portfolio must be true or false")
        if not isinstance(patch, dict) or not patch:
            raise PersistenceValidationError("At least one field to edit is required")

        cid = uuid.uuid4().hex
        warnings: List[str] = []
        holding_updated = False
        cash_updated = False
        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                row = uow.trade_journal.get_trade("PRIMARY", tid)
                if row is None:
                    raise PersistenceValidationError("Unknown trade")
                ticker = row["ticker"]
                side = row["side"]

                shares = (
                    validate_financial_decimal(patch["shares"], "shares", max_scale=4, allow_zero=False)
                    if "shares" in patch and patch["shares"] is not None
                    else row["shares"]
                )
                price_usd = (
                    validate_financial_decimal(patch["price_usd"], "price_usd", max_scale=4, allow_zero=False)
                    if "price_usd" in patch and patch["price_usd"] is not None
                    else row["price_usd"]
                )
                rate = (
                    validate_financial_decimal(patch["eurusd_rate"], "eurusd_rate", max_scale=6, allow_zero=False)
                    if "eurusd_rate" in patch and patch["eurusd_rate"] is not None
                    else row["eurusd_rate"]
                )

                if "fee" in patch:
                    raw_fee = patch["fee"]
                    if raw_fee is None or str(raw_fee).strip() == "":
                        fee = None
                        fee_currency = None
                    else:
                        fee = validate_financial_decimal(raw_fee, "fee", max_scale=2, allow_zero=True)
                        if fee == Decimal("0"):
                            fee = None
                            fee_currency = None
                        else:
                            fc = str(patch.get("fee_currency") or row.get("fee_currency") or "EUR").strip().upper()
                            if fc not in ("EUR", "USD"):
                                raise PersistenceValidationError("fee_currency must be EUR or USD")
                            fee_currency = fc
                else:
                    fee = row["fee"]
                    fee_currency = row["fee_currency"]
                    if fee is not None and "fee_currency" in patch and patch["fee_currency"] is not None:
                        fc = str(patch["fee_currency"]).strip().upper()
                        if fc not in ("EUR", "USD"):
                            raise PersistenceValidationError("fee_currency must be EUR or USD")
                        fee_currency = fc

                if "wac_eur_before" in patch and patch["wac_eur_before"] is not None:
                    if side != "SELL":
                        raise PersistenceValidationError("Average cost before trade can only be edited on a sale")
                    wac_before = validate_financial_decimal(
                        patch["wac_eur_before"], "wac_eur_before", max_scale=4, allow_zero=False
                    )
                else:
                    wac_before = row["wac_eur_before"]

                if "note" in patch:
                    raw_note = patch["note"]
                    note = (str(raw_note).strip()[:500] or None) if raw_note is not None else None
                else:
                    note = row["note"]

                effect = compute_trade_effect(
                    side=side,
                    shares=shares,
                    price_usd=price_usd,
                    eurusd_rate=rate,
                    held_shares=row["shares_before"],
                    held_wac_eur=wac_before,
                    cash_eur=row["cash_eur_before"],
                    fee=fee,
                    fee_currency=fee_currency,
                )
                cash_delta = (effect.cash_eur_after - row["cash_eur_after"]).quantize(Decimal("0.01"))
                holding_changed = (
                    effect.shares_after != row["shares_after"]
                    or effect.wac_eur_after != row["wac_eur_after"]
                )

                if apply_to_portfolio:
                    if holding_changed:
                        latest = uow.trade_journal.list_trades("PRIMARY", ticker=ticker, limit=1)
                        if not latest or latest[0]["trade_id"] != tid:
                            raise PersistenceValidationError(
                                f"There is a later {ticker} trade, so the holding cannot be updated automatically. "
                                "Untick 'Also update holdings & cash' to edit the journal entry only, then adjust holdings manually."
                            )
                        pos = uow.positions.get_position("PRIMARY", ticker)
                        cur_shares = Decimal(pos.shares) if pos else Decimal("0")
                        if cur_shares != row["shares_after"]:
                            raise PersistenceValidationError(
                                f"Your {ticker} holding is {cur_shares} shares, not the {row['shares_after']} this trade left. "
                                "Untick 'Also update holdings & cash' to edit the journal entry only, then adjust holdings manually."
                            )
                        if effect.shares_after > Decimal("0"):
                            uow.positions.upsert_position(
                                account_id="PRIMARY",
                                ticker=ticker,
                                shares=effect.shares_after,
                                wac_eur=effect.wac_eur_after,
                                correlation_id=cid,
                                caller_role=caller_role,
                            )
                        elif pos is not None:
                            uow.positions.delete_position(
                                "PRIMARY", ticker, correlation_id=cid, caller_role=caller_role
                            )
                        holding_updated = True

                    if cash_delta != Decimal("0.00"):
                        cash_rec = uow.cash.get_cash("PRIMARY", "EUR")
                        cur_eur = Decimal(cash_rec.amount) if cash_rec else Decimal("0.00")
                        new_eur = (cur_eur + cash_delta).quantize(Decimal("0.01"))
                        if new_eur < Decimal("0.00"):
                            shortfall = -new_eur
                            new_eur = Decimal("0.00")
                            warnings.append(
                                f"Adjusted cash fell below EUR 0.00 by EUR {shortfall}, so cash was set to EUR 0.00. "
                                "Please check your actual cash balance under Edit holdings & cash."
                            )
                        uow.cash.set_cash_balance(
                            account_id="PRIMARY", currency="EUR", amount=new_eur,
                            correlation_id=cid, caller_role=caller_role,
                        )
                        usd_after = self._resolve_usd_cash(new_eur, None)
                        if usd_after is not None:
                            uow.cash.set_cash_balance(
                                account_id="PRIMARY", currency="USD", amount=usd_after,
                                correlation_id=cid, caller_role=caller_role,
                            )
                        cash_updated = True

                change = uow.trade_journal.update_trade(
                    "PRIMARY",
                    tid,
                    {
                        "shares": shares,
                        "price_usd": price_usd,
                        "fee": fee,
                        "fee_currency": fee_currency,
                        "eurusd_rate": rate,
                        "shares_after": effect.shares_after,
                        "wac_eur_before": effect.wac_eur_before,
                        "wac_eur_after": effect.wac_eur_after,
                        "realized_pnl_eur": effect.realized_pnl_eur,
                        "cash_eur_after": effect.cash_eur_after,
                        "cash_shortfall_eur": effect.cash_shortfall_eur,
                        "note": note,
                    },
                    correlation_id=cid,
                    caller_role=caller_role,
                )
                updated = uow.trade_journal.get_trade("PRIMARY", tid)
        except TradeRejectedError as tre:
            raise PersistenceValidationError(str(tre)) from tre
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError, PersistenceIntegrityError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except Exception as e:
            raise PersistenceError(f"Failed to edit trade in SQLite: {e}") from e

        return {
            "status": "success",
            "trade": self._trade_public(updated),
            "previous": change["before"],
            "cash_delta_eur": cash_delta,
            "cash_updated": cash_updated,
            "holding_updated": holding_updated,
            "warnings": warnings,
            "correlation_id": cid,
        }

    def delete_trade(
        self,
        trade_id: str,
        reverse_portfolio: bool = True,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Deletes a recorded BUY or SELL and, when `reverse_portfolio=True`, reverses its exact
        holdings and EUR/USD cash effect atomically (only allowed on the stock's latest trade).
        """
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="trade_journal",
            payload={"trade_id": trade_id, "reverse_portfolio": reverse_portfolio},
            caller_role=caller_role,
        )
        tid = str(trade_id or "").strip().lower()
        if len(tid) != 32 or any(c not in "0123456789abcdef" for c in tid):
            raise PersistenceValidationError("Unknown trade")
        if not isinstance(reverse_portfolio, bool):
            raise PersistenceValidationError("reverse_portfolio must be true or false")

        cid = uuid.uuid4().hex
        warnings: List[str] = []
        holding_updated = False
        cash_updated = False
        cash_delta = Decimal("0.00")
        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                row = uow.trade_journal.get_trade("PRIMARY", tid)
                if row is None:
                    raise PersistenceValidationError("Unknown trade")
                ticker = row["ticker"]
                cash_delta = (row["cash_eur_before"] - row["cash_eur_after"]).quantize(Decimal("0.01"))

                if reverse_portfolio:
                    latest = uow.trade_journal.list_trades("PRIMARY", ticker=ticker, limit=1)
                    if not latest or latest[0]["trade_id"] != tid:
                        raise PersistenceValidationError(
                            f"There is a later {ticker} trade, so holdings cannot be reversed automatically. "
                            "Untick 'Also update holdings & cash' to delete the journal entry only, then adjust holdings manually."
                        )
                    pos = uow.positions.get_position("PRIMARY", ticker)
                    cur_shares = Decimal(pos.shares) if pos else Decimal("0")
                    if cur_shares != row["shares_after"]:
                        raise PersistenceValidationError(
                            f"Your {ticker} holding is {cur_shares} shares, not the {row['shares_after']} this trade left. "
                            "Untick 'Also update holdings & cash' to delete the journal entry only, then adjust holdings manually."
                        )
                    if row["shares_before"] > Decimal("0"):
                        if row["wac_eur_before"] is None or row["wac_eur_before"] <= Decimal("0"):
                            raise PersistenceValidationError(
                                f"Cannot restore {ticker} average cost before this trade automatically. "
                                "Untick 'Also update holdings & cash' to delete the journal entry only."
                            )
                        uow.positions.upsert_position(
                            account_id="PRIMARY",
                            ticker=ticker,
                            shares=row["shares_before"],
                            wac_eur=row["wac_eur_before"],
                            correlation_id=cid,
                            caller_role=caller_role,
                        )
                    elif pos is not None:
                        uow.positions.delete_position(
                            "PRIMARY", ticker, correlation_id=cid, caller_role=caller_role
                        )
                    holding_updated = True

                    if cash_delta != Decimal("0.00"):
                        cash_rec = uow.cash.get_cash("PRIMARY", "EUR")
                        cur_eur = Decimal(cash_rec.amount) if cash_rec else Decimal("0.00")
                        new_eur = (cur_eur + cash_delta).quantize(Decimal("0.01"))
                        if new_eur < Decimal("0.00"):
                            shortfall = -new_eur
                            new_eur = Decimal("0.00")
                            warnings.append(
                                f"Reversed cash fell below EUR 0.00 by EUR {shortfall}, so cash was set to EUR 0.00. "
                                "Please check your actual cash balance under Edit holdings & cash."
                            )
                        uow.cash.set_cash_balance(
                            account_id="PRIMARY", currency="EUR", amount=new_eur,
                            correlation_id=cid, caller_role=caller_role,
                        )
                        usd_after = self._resolve_usd_cash(new_eur, None)
                        if usd_after is not None:
                            uow.cash.set_cash_balance(
                                account_id="PRIMARY", currency="USD", amount=usd_after,
                                correlation_id=cid, caller_role=caller_role,
                            )
                        cash_updated = True

                uow.trade_journal.delete_trade(
                    "PRIMARY",
                    tid,
                    correlation_id=cid,
                    caller_role=caller_role,
                )
        except TradeRejectedError as tre:
            raise PersistenceValidationError(str(tre)) from tre
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError, PersistenceIntegrityError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except Exception as e:
            raise PersistenceError(f"Failed to delete trade from SQLite: {e}") from e

        return {
            "status": "success",
            "deleted_trade_id": tid,
            "deleted_trade": self._trade_public(row),
            "holding_updated": holding_updated,
            "cash_updated": cash_updated,
            "cash_delta_eur": cash_delta if cash_updated else Decimal("0.00"),
            "warnings": warnings,
            "correlation_id": cid,
        }

    def list_trades(self, ticker: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                return uow.trade_journal.list_trades("PRIMARY", ticker=ticker, limit=limit)
        except ValidationError as ve:
            raise PersistenceValidationError(str(ve)) from ve
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except Exception as e:
            raise PersistenceError(f"Failed to list trades from SQLite: {e}") from e

    def update_ssot_payload(
        self,
        payload: Union[str, Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Atomically merges portfolio/cash updates, decision log entries, and extracted
        trade lessons inside a single SQLite UnitOfWork transaction.
        """
        data = self._parse_payload_input(payload)

        ms = data.get("mutable_state")
        if ms is not None and not isinstance(ms, dict):
            raise PersistenceValidationError("mutable_state in payload must be a dictionary")
        ms_dict = ms if isinstance(ms, dict) else {}

        ep = data.get("EXECUTION_PAYLOAD")
        if ep is not None and not isinstance(ep, dict):
            raise PersistenceValidationError("EXECUTION_PAYLOAD in payload must be a dictionary")
        ep_dict = ep if isinstance(ep, dict) else {}

        raw_portfolio = None
        has_portfolio = False
        for scope in (ms_dict, data, ep_dict):
            if "portfolio_snapshot" in scope:
                raw_portfolio = scope["portfolio_snapshot"]
                has_portfolio = True
                break
            if "portfolio" in scope:
                raw_portfolio = scope["portfolio"]
                has_portfolio = True
                break

        raw_eur = None
        has_eur = False
        for scope in (ms_dict, data, ep_dict):
            if "unallocated_cash_eur" in scope:
                raw_eur = scope["unallocated_cash_eur"]
                has_eur = True
                break

        raw_usd = None
        has_usd = False
        for scope in (ms_dict, data, ep_dict):
            if "unallocated_cash_usd" in scope:
                raw_usd = scope["unallocated_cash_usd"]
                has_usd = True
                break

        new_map = self._normalize_portfolio_items(raw_portfolio) if has_portfolio else None
        eur_dec = (
            validate_financial_decimal(
                raw_eur, "unallocated_cash_eur", max_scale=2, allow_zero=True, non_negative=True
            )
            if has_eur
            else None
        )
        usd_dec = (
            validate_financial_decimal(
                raw_usd, "unallocated_cash_usd", max_scale=2, allow_zero=True, non_negative=True
            )
            if has_usd
            else None
        )
        if eur_dec is not None and not has_usd:
            usd_dec = self._resolve_usd_cash(eur_dec, None)

        extracted_lessons = self._extract_lessons_from_payload(data)
        decision_params = self._extract_decision_params_from_payload(data, portfolio_source=raw_portfolio)

        # Pre-authorize all applicable mutations before opening the transaction
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="ssot_payload",
            payload=data,
            caller_role=caller_role,
        )
        if decision_params is not None:
            authorize_financial_mutation(
                operation_name="update_decision_log",
                target_resource="decision_log",
                payload=decision_params,
                caller_role=caller_role,
            )
        if extracted_lessons:
            authorize_financial_mutation(
                operation_name="update_trade_lessons",
                target_resource="trade_lessons",
                payload=extracted_lessons,
                caller_role=caller_role,
            )

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                if has_portfolio or has_eur or has_usd:
                    self._reconcile_portfolio_and_cash_in_uow(
                        uow=uow,
                        new_map=new_map,
                        eur_dec=eur_dec,
                        usd_dec=usd_dec,
                        caller_role=caller_role,
                    )

                if decision_params is not None:
                    uow.decision_log.append_decision(
                        session_id=decision_params["session_id"],
                        action_proposed=decision_params["action_proposed"],
                        decision_outcome=decision_params["decision_outcome"],
                        ticker=decision_params["ticker"],
                        votes=decision_params["votes"],
                        transcript_text=decision_params["transcript_text"],
                        caller_role=caller_role,
                        timestamp_utc=validate_timestamp_utc(decision_params["timestamp_utc"]),
                    )

                if extracted_lessons:
                    self._save_lessons_in_uow(
                        uow=uow,
                        raw_lessons=extracted_lessons,
                        caller_role=caller_role,
                    )

            return {"status": "success"}
        except TransactionIntegrityError as tie:
            raise PersistenceIntegrityError(f"Transaction integrity failure: {tie}") from tie
        except (PermissionError, PersistenceValidationError, PersistenceIntegrityError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(f"Validation failed during composite SSoT update: {ve}") from ve
        except Exception as e:
            raise PersistenceError(f"Failed composite SSoT payload update in SQLite: {e}") from e

    def get_ssot_tickers(self) -> List[str]:
        """Returns all monitored tickers from active positions and watchlist."""
        combined: List[str] = []
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                positions = uow.positions.list_positions("PRIMARY")
                for p in positions:
                    if p.shares > Decimal("0") and p.ticker not in combined:
                        combined.append(p.ticker)

                wl = uow.watchlist.list_watchlist()
                for item in wl:
                    if item.status == "ACTIVE" and item.ticker not in combined:
                        combined.append(item.ticker)
        except Exception:
            pass
        return combined

    def reconcile_ssot_format(self) -> None:
        """No-op for relational SQLite backend."""
        pass

    # -----------------------------------------------------------------------
    # Watchlist & Scout Operations
    # -----------------------------------------------------------------------

    def get_watchlist(self) -> List[str]:
        """Reads active watched tickers from watchlist table."""
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                items = uow.watchlist.list_watchlist()
                return [i.ticker for i in items if i.status == "ACTIVE"]
        except Exception as e:
            raise PersistenceError(f"Failed to read watchlist from SQLite: {e}") from e

    def save_watchlist(
        self,
        watchlist: Union[List[str], Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> List[str]:
        """Atomically synchronizes watchlist records."""
        if isinstance(watchlist, dict):
            raw_list = watchlist.get("watchlist", [])
        elif isinstance(watchlist, list):
            raw_list = watchlist
        else:
            raw_list = []

        clean_list = [w.strip().upper() for w in raw_list if isinstance(w, str) and w.strip()]

        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="watchlist",
            payload={"watchlist": clean_list},
            caller_role=caller_role,
        )

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                existing = uow.watchlist.list_watchlist()
                existing_map = {i.ticker: i for i in existing}

                # Remove tickers no longer in watchlist
                for t in existing_map:
                    if t not in clean_list:
                        uow.watchlist.remove_watchlist_item(t, caller_role=caller_role)

                # Upsert current tickers
                for t in clean_list:
                    uow.watchlist.upsert_watchlist_item(
                        ticker=t,
                        status="ACTIVE",
                        notes="Stage 2 Synchronized",
                        caller_role=caller_role,
                    )
            return clean_list
        except PermissionError:
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to save watchlist in SQLite: {e}") from e

    def get_scout_categories(self) -> Dict[str, Any]:
        """Reads scout category definitions from SQLite."""
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                cats = uow.scout_categories.list_categories()
                return {c.category_name: c.tickers for c in cats}
        except Exception:
            return {}

    def save_scout_categories(
        self,
        categories: Union[Dict[str, Any], List[Any]],
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Replaces scout category definitions in SQLite atomically."""
        authorize_financial_mutation(
            operation_name="update_ssot",
            target_resource="scout_categories",
            payload=categories,
            caller_role=caller_role,
        )
        desired: Dict[str, Optional[List[str]]] = {}
        if isinstance(categories, dict):
            for name, tickers in categories.items():
                clean_name = str(name).strip()
                if not clean_name:
                    continue
                if isinstance(tickers, list):
                    desired[clean_name] = [str(t).strip() for t in tickers if str(t).strip()]
                elif tickers is None:
                    desired[clean_name] = []
                else:
                    desired[clean_name] = [str(tickers).strip()] if str(tickers).strip() else []
        elif isinstance(categories, list):
            for item in categories:
                if isinstance(item, str):
                    clean_name = item.strip()
                    if clean_name:
                        desired.setdefault(clean_name, None)
                elif isinstance(item, dict):
                    clean_name = str(item.get("category_name") or item.get("name") or "").strip()
                    if not clean_name:
                        continue
                    raw_tickers = item.get("tickers")
                    desired[clean_name] = (
                        [str(t).strip() for t in raw_tickers if str(t).strip()]
                        if isinstance(raw_tickers, list)
                        else None
                    )

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                existing_cats = uow.scout_categories.list_categories()
                existing_by_name = {c.category_name: c for c in existing_cats}

                for cat in existing_cats:
                    if cat.category_name not in desired:
                        uow.scout_categories.delete_category(
                            category_id=cat.id,
                            caller_role=caller_role,
                        )

                for cat_name, tick_list in desired.items():
                    resolved_tickers = (
                        list(existing_by_name[cat_name].tickers)
                        if tick_list is None and cat_name in existing_by_name
                        else (tick_list or [])
                    )
                    uow.scout_categories.upsert_category(
                        category_name=cat_name,
                        description="Stage 2 Scout Category",
                        tickers=resolved_tickers,
                        caller_role=caller_role,
                    )
            return self.get_scout_categories()
        except PermissionError:
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to save scout categories in SQLite: {e}") from e

    # -----------------------------------------------------------------------
    # Trade Lessons Operations
    # -----------------------------------------------------------------------

    def get_trade_lessons(self) -> List[Dict[str, Any]]:
        """Reads all trade lessons from trade_lessons table."""
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                lessons = uow.trade_lessons.list_lessons()
                return [
                    {
                        "id": idx + 1,
                        "rule_code": l.rule_code,
                        "rule": f"{l.rule_code}: {l.directive_text}",
                        "directive_text": l.directive_text,
                        "category": l.category,
                        "status": l.status,
                    }
                    for idx, l in enumerate(lessons)
                ]
        except Exception as e:
            raise PersistenceError(f"Failed to read trade lessons from SQLite: {e}") from e

    def save_trade_lessons(
        self,
        lessons: Union[List[Dict[str, Any]], Dict[str, Any], str],
        caller_role: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Upserts trade lessons into SQLite."""
        if isinstance(lessons, str):
            try:
                raw = json.loads(lessons)
            except Exception:
                raw = [{"rule": lessons}]
        elif isinstance(lessons, dict):
            raw = lessons.get("trade_lessons", [lessons])
        else:
            raw = lessons

        authorize_financial_mutation(
            operation_name="update_trade_lessons",
            target_resource="trade_lessons",
            payload=raw,
            caller_role=caller_role,
        )

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                self._save_lessons_in_uow(uow=uow, raw_lessons=raw, caller_role=caller_role)
            return self.get_trade_lessons()
        except (PermissionError, PersistenceValidationError):
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(f"Invalid trade lesson: {ve}") from ve
        except Exception as e:
            raise PersistenceError(f"Failed to save trade lessons in SQLite: {e}") from e

    # -----------------------------------------------------------------------
    # Decision Log Operations
    # -----------------------------------------------------------------------

    def get_decision_log(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Reads retained decision records from decision_log table, oldest first like the JSON adapter.

        When ``limit`` is ``None`` (default), returns the complete retained log without
        truncation. When an explicit positive integer ``limit`` is provided, returns the
        newest ``limit`` records ordered oldest first.
        """
        eff_limit: Optional[int] = None
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
                raise PersistenceValidationError("Decision log limit must be a positive integer")
            eff_limit = limit
        try:
            with UnitOfWork(self._db_manager, auto_commit=False) as uow:
                recs = uow.decision_log.list_decisions(limit=eff_limit)
                return [
                    {
                        "session_id": r.session_id,
                        "ticker": r.ticker,
                        "action_proposed": r.action_proposed,
                        "decision_outcome": r.decision_outcome,
                        "votes": r.votes,
                        "transcript_text": r.transcript_text,
                        "timestamp": r.timestamp_utc,
                    }
                    for r in reversed(recs)
                ]
        except PersistenceError:
            raise
        except ValidationError as ve:
            raise PersistenceValidationError(f"Invalid decision log query: {ve}") from ve
        except Exception as e:
            raise PersistenceError(f"Failed to read decision log from SQLite: {e}") from e

    def append_decision_log(
        self,
        entry: Dict[str, Any],
        prepend: bool = False,
        caller_role: Optional[str] = None,
    ) -> None:
        """Appends a decision log record into SQLite."""
        authorize_financial_mutation(
            operation_name="update_decision_log",
            target_resource="decision_log",
            payload=entry,
            caller_role=caller_role,
        )

        session_id = entry.get("session_id") or uuid.uuid4().hex
        ticker = entry.get("ticker", "SESSION")
        action = entry.get("action_proposed", entry.get("outcome", "HOLD"))
        outcome = entry.get("decision_outcome", entry.get("outcome", "AUTO_LOGGED"))
        votes = entry.get("votes", entry.get("council_debate", {}))
        transcript = entry.get("transcript_text", entry.get("lesson", json.dumps(entry)))
        ts = entry.get("timestamp", entry.get("timestamp_utc", datetime.now(timezone.utc).isoformat()))

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                uow.decision_log.append_decision(
                    session_id=session_id,
                    action_proposed=action,
                    decision_outcome=outcome,
                    ticker=ticker,
                    votes=votes,
                    transcript_text=transcript,
                    caller_role=caller_role,
                    timestamp_utc=validate_timestamp_utc(ts),
                )
        except PermissionError:
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to append decision log to SQLite: {e}") from e

    def append_decision_log_from_payload(
        self,
        payload: Union[str, Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> bool:
        """Extracts turn decisions from incoming council payload and logs them into SQLite."""
        entry = {
            "session_id": uuid.uuid4().hex,
            "ticker": "SESSION",
            "action_proposed": "HOLD",
            "decision_outcome": "AUTO_LOGGED",
            "transcript_text": (
                json.dumps(payload, default=decimal_to_canonical_str)
                if isinstance(payload, dict)
                else str(payload)
            ),
        }
        self.append_decision_log(entry, caller_role=caller_role)
        return True

    def clear_decision_log(self, caller_role: Optional[str] = None) -> None:
        """Clears all decision log entries."""
        authorize_financial_mutation(
            operation_name="update_decision_log",
            target_resource="decision_log",
            payload={"action": "clear"},
            caller_role=caller_role,
        )

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                uow.connection.execute("DELETE FROM decision_log")
        except PermissionError:
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to clear decision log in SQLite: {e}") from e

    def prune_decision_log(
        self,
        older_than_days: int = 90,
        now_utc: Optional[datetime] = None,
        caller_role: Optional[str] = None,
    ) -> int:
        """Rolling delete: removes decision_log rows whose timestamp is older than the cutoff.

        Rows with a missing or unparseable timestamp are kept (never deleted on a guess).
        Returns the number of rows deleted.
        """
        if isinstance(older_than_days, bool) or not isinstance(older_than_days, int) or older_than_days < 1:
            raise PersistenceValidationError("older_than_days must be a positive integer")
        authorize_financial_mutation(
            operation_name="update_decision_log",
            target_resource="decision_log",
            payload={"action": "prune", "older_than_days": older_than_days},
            caller_role=caller_role,
        )
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise PersistenceValidationError("now_utc must be timezone-aware")
        from datetime import timedelta
        cutoff = now - timedelta(days=older_than_days)

        def _parse(ts: Any) -> Optional[datetime]:
            if not isinstance(ts, str) or not ts.strip():
                return None
            try:
                dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
            except ValueError:
                return None
            return dt if dt.tzinfo is not None else None  # naive timestamps are ambiguous: keep

        try:
            with UnitOfWork(self._db_manager, auto_commit=True) as uow:
                rows = uow.connection.execute("SELECT id, timestamp_utc FROM decision_log").fetchall()
                stale = [row[0] for row in rows if (_parse(row[1]) is not None and _parse(row[1]) < cutoff)]
                for start in range(0, len(stale), 500):
                    chunk = stale[start:start + 500]
                    uow.connection.execute(
                        f"DELETE FROM decision_log WHERE id IN ({', '.join('?' for _ in chunk)})", chunk
                    )
                return len(stale)
        except PermissionError:
            raise
        except Exception as e:
            raise PersistenceError(f"Failed to prune decision log in SQLite: {e}") from e

    def close(self) -> None:
        """Disposes resources and connections cleanly."""
        if hasattr(self._db_manager, "close"):
            self._db_manager.close()
