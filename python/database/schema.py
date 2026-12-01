"""
Database Schema Definitions and Versioned Migration Infrastructure
Governed by Stage 1.3 Directive and Stage 1.2.1 / 1.3.1 / 1.3.1.2 / 1.3.1.3 / 1.3.1.4 / 1.3.1.5 / 1.3.1.5.1 Architecture Corrections.

Provides canonical DDL definitions, table constraints, index definitions,
and versioned schema initialisation for GEM's embedded SQLite persistence layer.
"""

import datetime
import sqlite3
from typing import Optional, Tuple, List, Dict, Any, Set


CURRENT_SCHEMA_VERSION = 3
PREVIOUS_SUPPORTED_CORE_SCHEMA_VERSIONS = frozenset({1, 2})
# The market-data cache schema is versioned independently of the core financial schema
# (core v3 only added trade_journal; the cache schema is unchanged since v2).
CURRENT_CACHE_SCHEMA_VERSION = 2


# ---------------------------------------------------------------------------
# Schema Exception Hierarchy
# ---------------------------------------------------------------------------

class SchemaError(Exception):
    """Base exception for schema management errors."""
    pass


class SchemaVersionMismatchError(SchemaError):
    """Raised when the database schema version is unsupported or newer than code."""
    pass


class SchemaIntegrityError(SchemaError):
    """Raised when an existing database is missing required tables, columns, indexes, or constraints."""
    pass


# ---------------------------------------------------------------------------
# Canonical Core Schema DDL Statements
# ---------------------------------------------------------------------------

CORE_SCHEMA_STATEMENTS = [
    # 1. Database Metadata & Monotonic Revision Counter
    """
    CREATE TABLE IF NOT EXISTS database_metadata (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        schema_version INTEGER NOT NULL,
        db_revision INTEGER NOT NULL DEFAULT 0,
        created_at_utc TEXT NOT NULL,
        last_updated_at_utc TEXT NOT NULL
    );
    """,

    # 2. Portfolio Cash Balances (Exact Decimal TEXT Storage; NO REAL)
    # Scale: at most 2 decimal places. Canonical decimal string:
    # Exactly one period permitted (NOT GLOB '*.*.*' and NOT LIKE '%.%.%'),
    # no leading/trailing dot, no non-canonical leading zeros,
    # strictly non-negative, non-empty, no exponents or whitespace.
    """
    CREATE TABLE IF NOT EXISTS portfolio_cash (
        account_id TEXT NOT NULL DEFAULT 'PRIMARY',
        currency TEXT NOT NULL CHECK (currency IN ('EUR', 'USD')),
        amount TEXT NOT NULL CHECK (
            amount NOT GLOB '*[^0-9.]*'
            AND amount NOT GLOB '*.*.*'
            AND amount NOT LIKE '%.%.%'
            AND amount NOT GLOB '.*'
            AND amount NOT GLOB '*.'
            AND amount NOT GLOB '0[0-9]*'
            AND length(amount) > 0
            AND (
                amount NOT LIKE '%.%'
                OR length(substr(amount, instr(amount, '.') + 1)) <= 2
            )
        ),
        last_updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_id, currency)
    );
    """,

    # 3. Portfolio Positions (Exact Decimal TEXT Storage; NO REAL)
    # Shares: scale <= 4. WAC EUR: scale <= 4. WAC USD: nullable, scale <= 4.
    """
    CREATE TABLE IF NOT EXISTS portfolio_positions (
        account_id TEXT NOT NULL DEFAULT 'PRIMARY',
        ticker TEXT NOT NULL CHECK (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0),
        shares TEXT NOT NULL CHECK (
            shares NOT GLOB '*[^0-9.]*'
            AND shares NOT GLOB '*.*.*'
            AND shares NOT LIKE '%.%.%'
            AND shares NOT GLOB '.*'
            AND shares NOT GLOB '*.'
            AND shares NOT GLOB '0[0-9]*'
            AND length(shares) > 0
            AND (
                shares NOT LIKE '%.%'
                OR length(substr(shares, instr(shares, '.') + 1)) <= 4
            )
        ),
        wac_eur TEXT NOT NULL CHECK (
            wac_eur NOT GLOB '*[^0-9.]*'
            AND wac_eur NOT GLOB '*.*.*'
            AND wac_eur NOT LIKE '%.%.%'
            AND wac_eur NOT GLOB '.*'
            AND wac_eur NOT GLOB '*.'
            AND wac_eur NOT GLOB '0[0-9]*'
            AND length(wac_eur) > 0
            AND (
                wac_eur NOT LIKE '%.%'
                OR length(substr(wac_eur, instr(wac_eur, '.') + 1)) <= 4
            )
        ),
        wac_usd TEXT CHECK (
            wac_usd IS NULL OR (
                wac_usd NOT GLOB '*[^0-9.]*'
                AND wac_usd NOT GLOB '*.*.*'
                AND wac_usd NOT LIKE '%.%.%'
                AND wac_usd NOT GLOB '.*'
                AND wac_usd NOT GLOB '*.'
                AND wac_usd NOT GLOB '0[0-9]*'
                AND length(wac_usd) > 0
                AND (
                    wac_usd NOT LIKE '%.%'
                    OR length(substr(wac_usd, instr(wac_usd, '.') + 1)) <= 4
                )
            )
        ),
        last_updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_id, ticker)
    );
    """,

    # 4. Watched Tickers
    """
    CREATE TABLE IF NOT EXISTS watchlist (
        ticker TEXT PRIMARY KEY NOT NULL CHECK (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0),
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'REMOVED')),
        added_at_utc TEXT NOT NULL,
        notes TEXT
    );
    """,

    # 5. Scout Categories
    """
    CREATE TABLE IF NOT EXISTS scout_categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category_name TEXT NOT NULL UNIQUE CHECK (length(trim(category_name)) > 0),
        description TEXT,
        tickers_json TEXT NOT NULL DEFAULT '[]',
        updated_at_utc TEXT NOT NULL
    );
    """,

    # 6. Codified Trade Lessons & Directives
    """
    CREATE TABLE IF NOT EXISTS trade_lessons (
        rule_code TEXT PRIMARY KEY NOT NULL CHECK (rule_code = UPPER(TRIM(rule_code)) AND length(rule_code) > 0),
        directive_text TEXT NOT NULL CHECK (length(trim(directive_text)) > 0),
        category TEXT NOT NULL CHECK (category IN ('MANDATE', 'EXECUTION', 'STRUCTURAL', 'RISK', 'HEURISTIC')),
        status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DEPRECATED', 'SUSPENDED')),
        created_at_utc TEXT NOT NULL,
        last_reviewed_at_utc TEXT
    );
    """,

    # 7. Investment Council Decision Log
    """
    CREATE TABLE IF NOT EXISTS decision_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL,
        ticker TEXT CHECK (ticker IS NULL OR (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0)),
        action_proposed TEXT NOT NULL,
        decision_outcome TEXT NOT NULL,
        votes_json TEXT NOT NULL DEFAULT '{}',
        transcript_text TEXT,
        timestamp_utc TEXT NOT NULL
    );
    """,

    # 8. Transactional Financial State Changelog
    """
    CREATE TABLE IF NOT EXISTS financial_changelog (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        correlation_id TEXT NOT NULL,
        actor_role TEXT NOT NULL,
        operation_name TEXT NOT NULL,
        target_resource TEXT NOT NULL,
        approval_digest TEXT,
        before_state_json TEXT NOT NULL,
        after_state_json TEXT NOT NULL,
        timestamp_utc TEXT NOT NULL
    );
    """,

    # 9. Owner Approvals Record
    """
    CREATE TABLE IF NOT EXISTS owner_approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        approval_id TEXT UNIQUE NOT NULL,
        operation_name TEXT NOT NULL,
        target_resource TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        granted_by TEXT NOT NULL DEFAULT 'Owner',
        consumed_at_utc TEXT,
        status TEXT NOT NULL CHECK (status IN ('PENDING', 'CONSUMED', 'EXPIRED', 'REVOKED')),
        created_at_utc TEXT NOT NULL
    );
    """,

    # 10. Indexed Audit Events Mirror
    # Requires exactly 32-character lowercase hexadecimal event_id matching uuid.uuid4().hex
    """
    CREATE TABLE IF NOT EXISTS audit_events (
        event_id TEXT PRIMARY KEY NOT NULL CHECK (
            length(event_id) = 32
            AND event_id NOT GLOB '*[^0-9a-f]*'
        ),
        timestamp_utc TEXT NOT NULL,
        action_category TEXT NOT NULL,
        status TEXT NOT NULL,
        agent_role TEXT NOT NULL,
        tool_name TEXT,
        permission_decision TEXT NOT NULL,
        approval_status TEXT NOT NULL,
        payload_hash TEXT,
        raw_event_json TEXT NOT NULL
    );
    """,

    # 11. Trade Journal (v3): owner-recorded buys/sells with the market quote fetched at entry.
    # Decimal values are exact TEXT validated by the repository (validate_financial_decimal).
    """
    CREATE TABLE IF NOT EXISTS trade_journal (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        trade_id TEXT UNIQUE NOT NULL CHECK (
            length(trade_id) = 32
            AND trade_id NOT GLOB '*[^0-9a-f]*'
        ),
        account_id TEXT NOT NULL DEFAULT 'PRIMARY',
        ticker TEXT NOT NULL CHECK (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0),
        side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
        shares TEXT NOT NULL,
        price_usd TEXT NOT NULL,
        fee TEXT,
        fee_currency TEXT CHECK (fee_currency IS NULL OR fee_currency IN ('EUR', 'USD')),
        eurusd_rate TEXT NOT NULL,
        executed_at_utc TEXT NOT NULL,
        recorded_at_utc TEXT NOT NULL,
        market_price_usd TEXT,
        market_price_source TEXT,
        market_price_validity TEXT,
        market_price_freshness TEXT,
        market_price_observed_at TEXT,
        market_session TEXT,
        shares_before TEXT NOT NULL,
        shares_after TEXT NOT NULL,
        wac_eur_before TEXT,
        wac_eur_after TEXT,
        realized_pnl_eur TEXT,
        cash_eur_before TEXT NOT NULL,
        cash_eur_after TEXT NOT NULL,
        cash_shortfall_eur TEXT,
        note TEXT
    );
    """,

    # Core Indexes
    "CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_events(timestamp_utc);",
    "CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_events(action_category);",
    "CREATE INDEX IF NOT EXISTS idx_changelog_corr ON financial_changelog(correlation_id);",
    "CREATE INDEX IF NOT EXISTS idx_decision_session ON decision_log(session_id);",
    "CREATE INDEX IF NOT EXISTS idx_decision_ticker ON decision_log(ticker);",
    "CREATE INDEX IF NOT EXISTS idx_trade_journal_ticker ON trade_journal(ticker);",
    "CREATE INDEX IF NOT EXISTS idx_trade_journal_executed ON trade_journal(executed_at_utc);",
]

# Objects introduced by core schema v3 (applied by the v2 -> v3 migration).
CORE_V3_TRADE_JOURNAL_STATEMENTS = [
    stmt for stmt in CORE_SCHEMA_STATEMENTS
    if "trade_journal" in stmt
]


CACHE_SCHEMA_STATEMENTS = [
    # 1. Market Data Cache Metadata
    """
    CREATE TABLE IF NOT EXISTS cache_metadata (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        schema_version INTEGER NOT NULL,
        created_at_utc TEXT NOT NULL,
        last_updated_at_utc TEXT NOT NULL
    );
    """,

    # 2. Historical Daily Bars (OHLCV & Indicators)
    """
    CREATE TABLE IF NOT EXISTS daily_bars (
        ticker TEXT NOT NULL CHECK (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0),
        bar_date TEXT NOT NULL CHECK (length(bar_date) = 10), -- YYYY-MM-DD
        open TEXT NOT NULL CHECK (
            open NOT GLOB '*[^0-9.]*'
            AND open NOT GLOB '*.*.*'
            AND open NOT LIKE '%.%.%'
            AND open NOT GLOB '.*'
            AND open NOT GLOB '*.'
            AND open NOT GLOB '0[0-9]*'
            AND length(open) > 0
            AND (
                open NOT LIKE '%.%'
                OR length(substr(open, instr(open, '.') + 1)) <= 4
            )
        ),
        high TEXT NOT NULL CHECK (
            high NOT GLOB '*[^0-9.]*'
            AND high NOT GLOB '*.*.*'
            AND high NOT LIKE '%.%.%'
            AND high NOT GLOB '.*'
            AND high NOT GLOB '*.'
            AND high NOT GLOB '0[0-9]*'
            AND length(high) > 0
            AND (
                high NOT LIKE '%.%'
                OR length(substr(high, instr(high, '.') + 1)) <= 4
            )
        ),
        low TEXT NOT NULL CHECK (
            low NOT GLOB '*[^0-9.]*'
            AND low NOT GLOB '*.*.*'
            AND low NOT LIKE '%.%.%'
            AND low NOT GLOB '.*'
            AND low NOT GLOB '*.'
            AND low NOT GLOB '0[0-9]*'
            AND length(low) > 0
            AND (
                low NOT LIKE '%.%'
                OR length(substr(low, instr(low, '.') + 1)) <= 4
            )
        ),
        close TEXT NOT NULL CHECK (
            close NOT GLOB '*[^0-9.]*'
            AND close NOT GLOB '*.*.*'
            AND close NOT LIKE '%.%.%'
            AND close NOT GLOB '.*'
            AND close NOT GLOB '*.'
            AND close NOT GLOB '0[0-9]*'
            AND length(close) > 0
            AND (
                close NOT LIKE '%.%'
                OR length(substr(close, instr(close, '.') + 1)) <= 4
            )
        ),
        volume INTEGER NOT NULL CHECK (volume >= 0),
        indicators_json TEXT NOT NULL DEFAULT '{}',
        updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (ticker, bar_date)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_bars_ticker ON daily_bars(ticker);",
    "CREATE INDEX IF NOT EXISTS idx_bars_date ON daily_bars(bar_date);",
]


# ---------------------------------------------------------------------------
# Expected Structural Definitions for Integrity Verification
# ---------------------------------------------------------------------------

# Expected columns: {table_name: {column_name: (declared_type, notnull_bool, pk_order, default_value)}}
EXPECTED_CORE_TABLE_DEFS: Dict[str, Dict[str, Tuple[str, bool, int, Optional[str]]]] = {
    "database_metadata": {
        "id": ("INTEGER", False, 1, None),
        "schema_version": ("INTEGER", True, 0, None),
        "db_revision": ("INTEGER", True, 0, "0"),
        "created_at_utc": ("TEXT", True, 0, None),
        "last_updated_at_utc": ("TEXT", True, 0, None),
    },
    "portfolio_cash": {
        "account_id": ("TEXT", True, 1, "'PRIMARY'"),
        "currency": ("TEXT", True, 2, None),
        "amount": ("TEXT", True, 0, None),
        "last_updated_at_utc": ("TEXT", True, 0, None),
    },
    "portfolio_positions": {
        "account_id": ("TEXT", True, 1, "'PRIMARY'"),
        "ticker": ("TEXT", True, 2, None),
        "shares": ("TEXT", True, 0, None),
        "wac_eur": ("TEXT", True, 0, None),
        "wac_usd": ("TEXT", False, 0, None),
        "last_updated_at_utc": ("TEXT", True, 0, None),
    },
    "watchlist": {
        "ticker": ("TEXT", True, 1, None),
        "status": ("TEXT", True, 0, "'ACTIVE'"),
        "added_at_utc": ("TEXT", True, 0, None),
        "notes": ("TEXT", False, 0, None),
    },
    "scout_categories": {
        "id": ("INTEGER", False, 1, None),
        "category_name": ("TEXT", True, 0, None),
        "description": ("TEXT", False, 0, None),
        "tickers_json": ("TEXT", True, 0, "'[]'"),
        "updated_at_utc": ("TEXT", True, 0, None),
    },
    "trade_lessons": {
        "rule_code": ("TEXT", True, 1, None),
        "directive_text": ("TEXT", True, 0, None),
        "category": ("TEXT", True, 0, None),
        "status": ("TEXT", True, 0, "'ACTIVE'"),
        "created_at_utc": ("TEXT", True, 0, None),
        "last_reviewed_at_utc": ("TEXT", False, 0, None),
    },
    "decision_log": {
        "id": ("INTEGER", False, 1, None),
        "session_id": ("TEXT", True, 0, None),
        "ticker": ("TEXT", False, 0, None),
        "action_proposed": ("TEXT", True, 0, None),
        "decision_outcome": ("TEXT", True, 0, None),
        "votes_json": ("TEXT", True, 0, "'{}'"),
        "transcript_text": ("TEXT", False, 0, None),
        "timestamp_utc": ("TEXT", True, 0, None),
    },
    "financial_changelog": {
        "id": ("INTEGER", False, 1, None),
        "correlation_id": ("TEXT", True, 0, None),
        "actor_role": ("TEXT", True, 0, None),
        "operation_name": ("TEXT", True, 0, None),
        "target_resource": ("TEXT", True, 0, None),
        "approval_digest": ("TEXT", False, 0, None),
        "before_state_json": ("TEXT", True, 0, None),
        "after_state_json": ("TEXT", True, 0, None),
        "timestamp_utc": ("TEXT", True, 0, None),
    },
    "owner_approvals": {
        "id": ("INTEGER", False, 1, None),
        "approval_id": ("TEXT", True, 0, None),
        "operation_name": ("TEXT", True, 0, None),
        "target_resource": ("TEXT", True, 0, None),
        "payload_digest": ("TEXT", True, 0, None),
        "granted_by": ("TEXT", True, 0, "'Owner'"),
        "consumed_at_utc": ("TEXT", False, 0, None),
        "status": ("TEXT", True, 0, None),
        "created_at_utc": ("TEXT", True, 0, None),
    },
    "audit_events": {
        "event_id": ("TEXT", True, 1, None),
        "timestamp_utc": ("TEXT", True, 0, None),
        "action_category": ("TEXT", True, 0, None),
        "status": ("TEXT", True, 0, None),
        "agent_role": ("TEXT", True, 0, None),
        "tool_name": ("TEXT", False, 0, None),
        "permission_decision": ("TEXT", True, 0, None),
        "approval_status": ("TEXT", True, 0, None),
        "payload_hash": ("TEXT", False, 0, None),
        "raw_event_json": ("TEXT", True, 0, None),
    },
    "trade_journal": {
        "id": ("INTEGER", False, 1, None),
        "trade_id": ("TEXT", True, 0, None),
        "account_id": ("TEXT", True, 0, "'PRIMARY'"),
        "ticker": ("TEXT", True, 0, None),
        "side": ("TEXT", True, 0, None),
        "shares": ("TEXT", True, 0, None),
        "price_usd": ("TEXT", True, 0, None),
        "fee": ("TEXT", False, 0, None),
        "fee_currency": ("TEXT", False, 0, None),
        "eurusd_rate": ("TEXT", True, 0, None),
        "executed_at_utc": ("TEXT", True, 0, None),
        "recorded_at_utc": ("TEXT", True, 0, None),
        "market_price_usd": ("TEXT", False, 0, None),
        "market_price_source": ("TEXT", False, 0, None),
        "market_price_validity": ("TEXT", False, 0, None),
        "market_price_freshness": ("TEXT", False, 0, None),
        "market_price_observed_at": ("TEXT", False, 0, None),
        "market_session": ("TEXT", False, 0, None),
        "shares_before": ("TEXT", True, 0, None),
        "shares_after": ("TEXT", True, 0, None),
        "wac_eur_before": ("TEXT", False, 0, None),
        "wac_eur_after": ("TEXT", False, 0, None),
        "realized_pnl_eur": ("TEXT", False, 0, None),
        "cash_eur_before": ("TEXT", True, 0, None),
        "cash_eur_after": ("TEXT", True, 0, None),
        "cash_shortfall_eur": ("TEXT", False, 0, None),
        "note": ("TEXT", False, 0, None),
    },
}

# Expected foreign keys: {table_name: List[Dict[str, Any]]}
# Core schema intentionally contains zero foreign keys in Stage 1.3
EXPECTED_CORE_FOREIGN_KEYS: Dict[str, List[Dict[str, Any]]] = {
    tbl: [] for tbl in EXPECTED_CORE_TABLE_DEFS
}

# Expected indexes: {index_name: (target_table, indexed_columns, is_unique, is_partial)}
EXPECTED_CORE_INDEX_DEFS: Dict[str, Tuple[str, List[str], bool, bool]] = {
    "idx_audit_timestamp": ("audit_events", ["timestamp_utc"], False, False),
    "idx_audit_action": ("audit_events", ["action_category"], False, False),
    "idx_changelog_corr": ("financial_changelog", ["correlation_id"], False, False),
    "idx_decision_session": ("decision_log", ["session_id"], False, False),
    "idx_decision_ticker": ("decision_log", ["ticker"], False, False),
    "idx_trade_journal_ticker": ("trade_journal", ["ticker"], False, False),
    "idx_trade_journal_executed": ("trade_journal", ["executed_at_utc"], False, False),
}

EXPECTED_CACHE_TABLE_DEFS: Dict[str, Dict[str, Tuple[str, bool, int, Optional[str]]]] = {
    "cache_metadata": {
        "id": ("INTEGER", False, 1, None),
        "schema_version": ("INTEGER", True, 0, None),
        "created_at_utc": ("TEXT", True, 0, None),
        "last_updated_at_utc": ("TEXT", True, 0, None),
    },
    "daily_bars": {
        "ticker": ("TEXT", True, 1, None),
        "bar_date": ("TEXT", True, 2, None),
        "open": ("TEXT", True, 0, None),
        "high": ("TEXT", True, 0, None),
        "low": ("TEXT", True, 0, None),
        "close": ("TEXT", True, 0, None),
        "volume": ("INTEGER", True, 0, None),
        "indicators_json": ("TEXT", True, 0, "'{}'"),
        "updated_at_utc": ("TEXT", True, 0, None),
    },
}

# Cache schema intentionally contains zero foreign keys in Stage 1.3
EXPECTED_CACHE_FOREIGN_KEYS: Dict[str, List[Dict[str, Any]]] = {
    tbl: [] for tbl in EXPECTED_CACHE_TABLE_DEFS
}

EXPECTED_CACHE_INDEX_DEFS: Dict[str, Tuple[str, List[str], bool, bool]] = {
    "idx_bars_ticker": ("daily_bars", ["ticker"], False, False),
    "idx_bars_date": ("daily_bars", ["bar_date"], False, False),
}

# Complete mandatory constraint patterns that must be present in table DDL
MANDATORY_CORE_TABLE_CONSTRAINTS: Dict[str, List[str]] = {
    "database_metadata": [
        "id = 1",
    ],
    "portfolio_cash": [
        "currency IN ('EUR', 'USD')",
        "amount NOT GLOB '*[^0-9.]*'",
        "amount NOT GLOB '*.*.*'",
        "amount NOT LIKE '%.%.%'",
        "amount NOT GLOB '.*'",
        "amount NOT GLOB '*.'",
        "amount NOT GLOB '0[0-9]*'",
        "length(amount) > 0",
        "amount NOT LIKE '%.%' OR length(substr(amount, instr(amount, '.') + 1)) <= 2",
    ],
    "portfolio_positions": [
        "ticker = UPPER(TRIM(ticker))",
        "length(ticker) > 0",
        "shares NOT GLOB '*[^0-9.]*'",
        "shares NOT GLOB '*.*.*'",
        "shares NOT LIKE '%.%.%'",
        "shares NOT GLOB '.*'",
        "shares NOT GLOB '*.'",
        "shares NOT GLOB '0[0-9]*'",
        "length(shares) > 0",
        "shares NOT LIKE '%.%' OR length(substr(shares, instr(shares, '.') + 1)) <= 4",
        "wac_eur NOT GLOB '*[^0-9.]*'",
        "wac_eur NOT GLOB '*.*.*'",
        "wac_eur NOT LIKE '%.%.%'",
        "wac_eur NOT GLOB '.*'",
        "wac_eur NOT GLOB '*.'",
        "wac_eur NOT GLOB '0[0-9]*'",
        "length(wac_eur) > 0",
        "wac_eur NOT LIKE '%.%' OR length(substr(wac_eur, instr(wac_eur, '.') + 1)) <= 4",
        "wac_usd IS NULL OR",
        "wac_usd NOT GLOB '*[^0-9.]*'",
        "wac_usd NOT GLOB '*.*.*'",
        "wac_usd NOT LIKE '%.%.%'",
        "wac_usd NOT GLOB '.*'",
        "wac_usd NOT GLOB '*.'",
        "wac_usd NOT GLOB '0[0-9]*'",
        "length(wac_usd) > 0",
        "wac_usd NOT LIKE '%.%' OR length(substr(wac_usd, instr(wac_usd, '.') + 1)) <= 4",
    ],
    "watchlist": [
        "ticker = UPPER(TRIM(ticker))",
        "length(ticker) > 0",
        "status IN ('ACTIVE', 'PAUSED', 'REMOVED')",
    ],
    "scout_categories": [
        "length(trim(category_name)) > 0",
    ],
    "trade_lessons": [
        "rule_code = UPPER(TRIM(rule_code))",
        "length(rule_code) > 0",
        "length(trim(directive_text)) > 0",
        "category IN ('MANDATE', 'EXECUTION', 'STRUCTURAL', 'RISK', 'HEURISTIC')",
        "status IN ('ACTIVE', 'DEPRECATED', 'SUSPENDED')",
    ],
    "decision_log": [
        "ticker IS NULL OR (ticker = UPPER(TRIM(ticker)) AND length(ticker) > 0)",
    ],
    "owner_approvals": [
        "status IN ('PENDING', 'CONSUMED', 'EXPIRED', 'REVOKED')",
    ],
    "audit_events": [
        "length(event_id) = 32",
        "event_id NOT GLOB '*[^0-9a-f]*'",
    ],
}

MANDATORY_CACHE_TABLE_CONSTRAINTS: Dict[str, List[str]] = {
    "cache_metadata": [
        "id = 1",
    ],
    "daily_bars": [
        "ticker = UPPER(TRIM(ticker))",
        "length(ticker) > 0",
        "length(bar_date) = 10",
        "open NOT GLOB '*[^0-9.]*'",
        "open NOT GLOB '*.*.*'",
        "open NOT LIKE '%.%.%'",
        "open NOT GLOB '.*'",
        "open NOT GLOB '*.'",
        "open NOT GLOB '0[0-9]*'",
        "length(open) > 0",
        "open NOT LIKE '%.%' OR length(substr(open, instr(open, '.') + 1)) <= 4",
        "high NOT GLOB '*[^0-9.]*'",
        "high NOT GLOB '*.*.*'",
        "high NOT LIKE '%.%.%'",
        "high NOT GLOB '.*'",
        "high NOT GLOB '*.'",
        "high NOT GLOB '0[0-9]*'",
        "length(high) > 0",
        "high NOT LIKE '%.%' OR length(substr(high, instr(high, '.') + 1)) <= 4",
        "low NOT GLOB '*[^0-9.]*'",
        "low NOT GLOB '*.*.*'",
        "low NOT LIKE '%.%.%'",
        "low NOT GLOB '.*'",
        "low NOT GLOB '*.'",
        "low NOT GLOB '0[0-9]*'",
        "length(low) > 0",
        "low NOT LIKE '%.%' OR length(substr(low, instr(low, '.') + 1)) <= 4",
        "close NOT GLOB '*[^0-9.]*'",
        "close NOT GLOB '*.*.*'",
        "close NOT LIKE '%.%.%'",
        "close NOT GLOB '.*'",
        "close NOT GLOB '*.'",
        "close NOT GLOB '0[0-9]*'",
        "length(close) > 0",
        "close NOT LIKE '%.%' OR length(substr(close, instr(close, '.') + 1)) <= 4",
        "volume >= 0",
    ],
}

# Authoritative canonical CHECK constraints for exact expression verification
# Each entry is the normalized token string of the canonical expression
EXPECTED_CORE_CHECK_CONSTRAINTS: Dict[str, List[str]] = {
    "database_metadata": [
        "id = 1",
    ],
    "portfolio_cash": [
        "currency IN ( 'EUR' , 'USD' )",
        "amount NOT GLOB '*[^0-9.]*' AND amount NOT GLOB '*.*.*' AND amount NOT LIKE '%.%.%' AND amount NOT GLOB '.*' AND amount NOT GLOB '*.' AND amount NOT GLOB '0[0-9]*' AND LENGTH ( amount ) > 0 AND ( amount NOT LIKE '%.%' OR LENGTH ( SUBSTR ( amount , INSTR ( amount , '.' ) + 1 ) ) <= 2 )",
    ],
    "portfolio_positions": [
        "ticker = UPPER ( TRIM ( ticker ) ) AND LENGTH ( ticker ) > 0",
        "shares NOT GLOB '*[^0-9.]*' AND shares NOT GLOB '*.*.*' AND shares NOT LIKE '%.%.%' AND shares NOT GLOB '.*' AND shares NOT GLOB '*.' AND shares NOT GLOB '0[0-9]*' AND LENGTH ( shares ) > 0 AND ( shares NOT LIKE '%.%' OR LENGTH ( SUBSTR ( shares , INSTR ( shares , '.' ) + 1 ) ) <= 4 )",
        "wac_eur NOT GLOB '*[^0-9.]*' AND wac_eur NOT GLOB '*.*.*' AND wac_eur NOT LIKE '%.%.%' AND wac_eur NOT GLOB '.*' AND wac_eur NOT GLOB '*.' AND wac_eur NOT GLOB '0[0-9]*' AND LENGTH ( wac_eur ) > 0 AND ( wac_eur NOT LIKE '%.%' OR LENGTH ( SUBSTR ( wac_eur , INSTR ( wac_eur , '.' ) + 1 ) ) <= 4 )",
        "wac_usd IS NULL OR ( wac_usd NOT GLOB '*[^0-9.]*' AND wac_usd NOT GLOB '*.*.*' AND wac_usd NOT LIKE '%.%.%' AND wac_usd NOT GLOB '.*' AND wac_usd NOT GLOB '*.' AND wac_usd NOT GLOB '0[0-9]*' AND LENGTH ( wac_usd ) > 0 AND ( wac_usd NOT LIKE '%.%' OR LENGTH ( SUBSTR ( wac_usd , INSTR ( wac_usd , '.' ) + 1 ) ) <= 4 ) )",
    ],
    "watchlist": [
        "ticker = UPPER ( TRIM ( ticker ) ) AND LENGTH ( ticker ) > 0",
        "status IN ( 'ACTIVE' , 'PAUSED' , 'REMOVED' )",
    ],
    "scout_categories": [
        "LENGTH ( TRIM ( category_name ) ) > 0",
    ],
    "trade_lessons": [
        "rule_code = UPPER ( TRIM ( rule_code ) ) AND LENGTH ( rule_code ) > 0",
        "LENGTH ( TRIM ( directive_text ) ) > 0",
        "category IN ( 'MANDATE' , 'EXECUTION' , 'STRUCTURAL' , 'RISK' , 'HEURISTIC' )",
        "status IN ( 'ACTIVE' , 'DEPRECATED' , 'SUSPENDED' )",
    ],
    "decision_log": [
        "ticker IS NULL OR ( ticker = UPPER ( TRIM ( ticker ) ) AND LENGTH ( ticker ) > 0 )",
    ],
    "financial_changelog": [],
    "owner_approvals": [
        "status IN ( 'PENDING' , 'CONSUMED' , 'EXPIRED' , 'REVOKED' )",
    ],
    "audit_events": [
        "LENGTH ( event_id ) = 32 AND event_id NOT GLOB '*[^0-9a-f]*'",
    ],
    "trade_journal": [
        "LENGTH ( trade_id ) = 32 AND trade_id NOT GLOB '*[^0-9a-f]*'",
        "ticker = UPPER ( TRIM ( ticker ) ) AND LENGTH ( ticker ) > 0",
        "side IN ( 'BUY' , 'SELL' )",
        "fee_currency IS NULL OR fee_currency IN ( 'EUR' , 'USD' )",
    ],
}

EXPECTED_CACHE_CHECK_CONSTRAINTS: Dict[str, List[str]] = {
    "cache_metadata": [
        "id = 1",
    ],
    "daily_bars": [
        "ticker = UPPER ( TRIM ( ticker ) ) AND LENGTH ( ticker ) > 0",
        "LENGTH ( bar_date ) = 10",
        "open NOT GLOB '*[^0-9.]*' AND open NOT GLOB '*.*.*' AND open NOT LIKE '%.%.%' AND open NOT GLOB '.*' AND open NOT GLOB '*.' AND open NOT GLOB '0[0-9]*' AND LENGTH ( open ) > 0 AND ( open NOT LIKE '%.%' OR LENGTH ( SUBSTR ( open , INSTR ( open , '.' ) + 1 ) ) <= 4 )",
        "high NOT GLOB '*[^0-9.]*' AND high NOT GLOB '*.*.*' AND high NOT LIKE '%.%.%' AND high NOT GLOB '.*' AND high NOT GLOB '*.' AND high NOT GLOB '0[0-9]*' AND LENGTH ( high ) > 0 AND ( high NOT LIKE '%.%' OR LENGTH ( SUBSTR ( high , INSTR ( high , '.' ) + 1 ) ) <= 4 )",
        "low NOT GLOB '*[^0-9.]*' AND low NOT GLOB '*.*.*' AND low NOT LIKE '%.%.%' AND low NOT GLOB '.*' AND low NOT GLOB '*.' AND low NOT GLOB '0[0-9]*' AND LENGTH ( low ) > 0 AND ( low NOT LIKE '%.%' OR LENGTH ( SUBSTR ( low , INSTR ( low , '.' ) + 1 ) ) <= 4 )",
        "close NOT GLOB '*[^0-9.]*' AND close NOT GLOB '*.*.*' AND close NOT LIKE '%.%.%' AND close NOT GLOB '.*' AND close NOT GLOB '*.' AND close NOT GLOB '0[0-9]*' AND LENGTH ( close ) > 0 AND ( close NOT LIKE '%.%' OR LENGTH ( SUBSTR ( close , INSTR ( close , '.' ) + 1 ) ) <= 4 )",
        "volume >= 0",
    ],
}

# Unconditional bypass patterns that must be rejected fail-closed
UNCONDITIONAL_BYPASS_PATTERNS: List[str] = [
    "OR 1 = 1",
    "OR TRUE",
    "OR 1",
    "OR ( 1 = 1 )",
    "OR ( TRUE )",
    "OR ( 1 )",
    "OR 0 = 0",
    "OR ( 0 = 0 )",
    "OR 'A' = 'A'",
    "OR ( 'A' = 'A' )",
]


# ---------------------------------------------------------------------------
# SchemaMigrator
# ---------------------------------------------------------------------------

class SchemaMigrator:
    """
    Installs, validates, and reports on versioned database schemas.
    All schema initialisations execute transactionally and are strictly idempotent.
    """

    @staticmethod
    def get_current_version(conn: sqlite3.Connection) -> Optional[int]:
        """
        Returns the recorded schema_version from database_metadata,
        or None if database_metadata does not exist.
        """
        cursor = conn.cursor()
        cursor.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='database_metadata';"
        )
        if cursor.fetchone()[0] == 0:
            return None

        cursor.execute("SELECT schema_version FROM database_metadata WHERE id = 1;")
        row = cursor.fetchone()
        return row[0] if row else None

    @classmethod
    def _verify_schema_structural_integrity(
        cls,
        conn: sqlite3.Connection,
        profile: str,
        expected_tables: Dict[str, Dict[str, Tuple[str, bool, int, Optional[str]]]],
        expected_indexes: Dict[str, Tuple[str, List[str], bool, bool]],
        mandatory_constraints: Dict[str, List[str]],
        expected_fks: Dict[str, List[Dict[str, Any]]],
        expected_checks: Dict[str, List[str]],
    ) -> bool:
        """
        Shared fail-closed structural schema verifier for core and cache database profiles.
        Performs exhaustive structural verification across:
        0. Exact user table inventory (no missing required tables, no unexpected tables).
        1. Exact table existence, column sets, column ordering, declared types,
           nullability, primary key ordinals, and default values.
        2. Authoritative foreign-key definitions, referenced tables/columns, and actions.
        3. Mandatory financial and market-data CHECK constraint DDL patterns.
        4. Authoritative canonical CHECK constraints (exact expression matching and anti-bypass scanning).
        5. Complete index specifications (target table, indexed columns, ordering,
           uniqueness, partial status, and absence of unexpected user indexes).
        """
        cursor = conn.cursor()

        # 0. Verify exact database user table inventory (no missing and no unexpected user tables)
        actual_user_tables = set(cls.get_table_names(conn))
        expected_user_tables = set(expected_tables.keys())

        missing_tables = expected_user_tables - actual_user_tables
        if missing_tables:
            raise SchemaIntegrityError(
                f"{profile} schema integrity failure: missing required table(s): {sorted(missing_tables)}."
            )

        unexpected_tables = actual_user_tables - expected_user_tables
        if unexpected_tables:
            raise SchemaIntegrityError(
                f"{profile} schema integrity failure: unexpected additional user table(s) detected: {sorted(unexpected_tables)}."
            )

        # 1. Verify exact tables, columns, ordering, types, nullability, PKs, and defaults
        for table_name, expected_cols in expected_tables.items():
            actual_cols_info = cls.get_column_info(conn, table_name)
            if not actual_cols_info:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: missing required table '{table_name}'."
                )

            actual_col_names = [col["name"] for col in actual_cols_info]
            expected_col_names = list(expected_cols.keys())

            # Check for missing columns
            missing_cols = set(expected_col_names) - set(actual_col_names)
            if missing_cols:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' is missing column(s): {sorted(missing_cols)}."
                )

            # Check for unexpected additional columns (exact column set enforcement)
            unexpected_cols = set(actual_col_names) - set(expected_col_names)
            if unexpected_cols:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' has unexpected column(s): {sorted(unexpected_cols)}."
                )

            # Check exact column ordering
            if actual_col_names != expected_col_names:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' column ordering mismatch: "
                    f"expected {expected_col_names}, found {actual_col_names}."
                )

            # Check declared types first across all columns
            for col in actual_cols_info:
                col_name = col["name"]
                exp_type = expected_cols[col_name][0]
                if col["type"] != exp_type:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: column '{table_name}.{col_name}' declared type mismatch: "
                        f"expected '{exp_type}', found '{col['type']}'."
                    )

            # Check NOT NULL flags across all columns
            for col in actual_cols_info:
                col_name = col["name"]
                exp_notnull = expected_cols[col_name][1]
                if col["notnull"] != exp_notnull:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: column '{table_name}.{col_name}' NOT NULL mismatch: "
                        f"expected {exp_notnull}, found {col['notnull']}."
                    )

            # Check primary key ordinals across all columns
            for col in actual_cols_info:
                col_name = col["name"]
                exp_pk = expected_cols[col_name][2]
                if col["pk"] != exp_pk:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: column '{table_name}.{col_name}' primary key mismatch: "
                        f"expected pk={exp_pk}, found pk={col['pk']}."
                    )

            # Check default values across all columns
            for col in actual_cols_info:
                col_name = col["name"]
                exp_default = expected_cols[col_name][3]
                if col["default_value"] != exp_default:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: column '{table_name}.{col_name}' default value mismatch: "
                        f"expected {exp_default}, found {col['default_value']}."
                    )

        # 2. Verify foreign keys via PRAGMA foreign_key_list
        for table_name, expected_fk_list in expected_fks.items():
            cursor.execute(f"PRAGMA foreign_key_list({table_name});")
            actual_fks = []
            for r in cursor.fetchall():
                # PRAGMA foreign_key_list returns: (id, seq, table, from, to, on_update, on_delete, match)
                actual_fks.append({
                    "from": r[3],
                    "table": r[2],
                    "to": r[4],
                    "on_update": r[5].upper() if r[5] else "NO ACTION",
                    "on_delete": r[6].upper() if r[6] else "NO ACTION",
                })
            act_sorted = sorted(actual_fks, key=lambda x: (x["from"], x["table"], str(x["to"])))
            exp_sorted = sorted(expected_fk_list, key=lambda x: (x["from"], x["table"], str(x["to"])))
            if act_sorted != exp_sorted:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' foreign-key mismatch: "
                    f"expected {exp_sorted}, found {act_sorted}."
                )

        # 3. Verify mandatory CHECK constraints in table DDL
        for table_name, required_patterns in mandatory_constraints.items():
            cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;",
                (table_name,),
            )
            row = cursor.fetchone()
            if not row or not row[0]:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: cannot read DDL for table '{table_name}'."
                )
            ddl_sql = " ".join(row[0].split())
            for pattern in required_patterns:
                if pattern not in ddl_sql:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: table '{table_name}' is missing mandatory constraint pattern: '{pattern}'."
                    )

        # 4. Verify authoritative canonical CHECK constraints and anti-bypass scanning
        for table_name, expected_canonical_checks in expected_checks.items():
            cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;",
                (table_name,),
            )
            row = cursor.fetchone()
            if not row or not row[0]:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: cannot read DDL for table '{table_name}'."
                )
            ddl_sql = row[0]
            actual_raw_checks = cls.extract_check_expressions(ddl_sql)
            actual_normalized_checks = [cls.normalize_check_expression(c) for c in actual_raw_checks]

            # Anti-bypass scan across all actual check expressions
            for raw_check in actual_raw_checks:
                tokens = cls.tokenize_sql_expression(raw_check)
                token_str = " ".join(tokens)
                for bypass_pattern in UNCONDITIONAL_BYPASS_PATTERNS:
                    if bypass_pattern in token_str:
                        raise SchemaIntegrityError(
                            f"{profile} schema integrity failure: table '{table_name}' contains "
                            f"unconditional CHECK constraint bypass: '{bypass_pattern}'."
                        )

            # Exact count comparison
            if len(actual_normalized_checks) != len(expected_canonical_checks):
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' CHECK constraint count mismatch: "
                    f"expected {len(expected_canonical_checks)}, found {len(actual_normalized_checks)}."
                )

            # Exact canonical set equivalence
            missing_checks = set(expected_canonical_checks) - set(actual_normalized_checks)
            if missing_checks:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' missing expected CHECK constraint(s): "
                    f"{sorted(missing_checks)}."
                )

            unexpected_checks = set(actual_normalized_checks) - set(expected_canonical_checks)
            if unexpected_checks:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: table '{table_name}' has unexpected or altered CHECK constraint(s): "
                    f"{sorted(unexpected_checks)}."
                )

        # 5. Verify indexes: existence, target table, columns, ordering, uniqueness, and partial status
        for index_name, (expected_tbl, expected_cols, exp_unique, exp_partial) in expected_indexes.items():
            cursor.execute(
                "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?;",
                (index_name,),
            )
            row = cursor.fetchone()
            if not row:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: missing required index '{index_name}'."
                )
            act_tbl = row[0]
            if act_tbl != expected_tbl:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: index '{index_name}' target table mismatch: "
                    f"expected '{expected_tbl}', found '{act_tbl}'."
                )

            cursor.execute(f"PRAGMA index_list({expected_tbl});")
            idx_rows = cursor.fetchall()
            matching = [r for r in idx_rows if r[1] == index_name]
            if not matching:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: index '{index_name}' not listed in PRAGMA index_list for '{expected_tbl}'."
                )
            entry = matching[0]
            # entry: (seq, name, unique, origin, partial)
            act_unique = bool(entry[2])
            act_partial = bool(entry[4])
            if act_unique != exp_unique:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: index '{index_name}' uniqueness mismatch: "
                    f"expected unique={exp_unique}, found unique={act_unique}."
                )
            if act_partial != exp_partial:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: index '{index_name}' partial status mismatch: "
                    f"expected partial={exp_partial}, found partial={act_partial}."
                )

            cursor.execute(f"PRAGMA index_info({index_name});")
            act_cols = [r[2] for r in cursor.fetchall()]
            if act_cols != expected_cols:
                raise SchemaIntegrityError(
                    f"{profile} schema integrity failure: index '{index_name}' column mismatch: "
                    f"expected {expected_cols}, found {act_cols}."
                )

        # 6. Verify no unexpected user-created indexes exist on expected tables
        for table_name in expected_tables:
            cursor.execute(f"PRAGMA index_list({table_name});")
            for r in cursor.fetchall():
                idx_name = r[1]
                origin = r[3]
                if origin == "c" and idx_name not in expected_indexes:
                    raise SchemaIntegrityError(
                        f"{profile} schema integrity failure: table '{table_name}' has unexpected user index '{idx_name}'."
                    )

        return True

    @classmethod
    def verify_core_schema_integrity(cls, conn: sqlite3.Connection) -> bool:
        """
        Verifies that all required core tables, exact column structures, default values,
        ordering, foreign-key inventories, indexes (uniqueness and partial status),
        and critical financial validation constraints exist and match expected definitions.
        Fails closed with SchemaIntegrityError if any discrepancy is found.
        """
        return cls._verify_schema_structural_integrity(
            conn=conn,
            profile="Core",
            expected_tables=EXPECTED_CORE_TABLE_DEFS,
            expected_indexes=EXPECTED_CORE_INDEX_DEFS,
            mandatory_constraints=MANDATORY_CORE_TABLE_CONSTRAINTS,
            expected_fks=EXPECTED_CORE_FOREIGN_KEYS,
            expected_checks=EXPECTED_CORE_CHECK_CONSTRAINTS,
        )

    @classmethod
    def verify_cache_schema_integrity(cls, conn: sqlite3.Connection) -> bool:
        """
        Verifies that all required cache tables, exact column structures, default values,
        ordering, foreign-key inventories, indexes (uniqueness and partial status),
        and critical market-data validation constraints exist and match expected definitions.
        Fails closed with SchemaIntegrityError if any discrepancy is found.
        """
        return cls._verify_schema_structural_integrity(
            conn=conn,
            profile="Cache",
            expected_tables=EXPECTED_CACHE_TABLE_DEFS,
            expected_indexes=EXPECTED_CACHE_INDEX_DEFS,
            mandatory_constraints=MANDATORY_CACHE_TABLE_CONSTRAINTS,
            expected_fks=EXPECTED_CACHE_FOREIGN_KEYS,
            expected_checks=EXPECTED_CACHE_CHECK_CONSTRAINTS,
        )

    @classmethod
    def initialize_core_schema(cls, conn: sqlite3.Connection) -> int:
        """
        Installs the core financial and governance schema transactionally.
        If already installed at CURRENT_SCHEMA_VERSION, verifies existing schema integrity
        before returning current version idempotently.
        If existing_version is in PREVIOUS_SUPPORTED_CORE_SCHEMA_VERSIONS, transactionally upgrades
        the database to CURRENT_SCHEMA_VERSION and verifies resulting schema integrity.
        If the database version is newer or unsupported, raises SchemaVersionMismatchError.
        """
        existing_version = cls.get_current_version(conn)
        if existing_version is not None:
            if existing_version > CURRENT_SCHEMA_VERSION:
                raise SchemaVersionMismatchError(
                    f"Database schema version {existing_version} is newer than supported code version {CURRENT_SCHEMA_VERSION}."
                )
            if existing_version == CURRENT_SCHEMA_VERSION:
                cls.verify_core_schema_integrity(conn)
                return existing_version
            if existing_version in PREVIOUS_SUPPORTED_CORE_SCHEMA_VERSIONS:
                cls._migrate_core_schema(conn, from_version=existing_version, to_version=CURRENT_SCHEMA_VERSION)
                return CURRENT_SCHEMA_VERSION
            raise SchemaVersionMismatchError(
                f"Database schema version {existing_version} is unsupported and cannot be migrated."
            )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        # Execute DDL statements transactionally
        try:
            conn.execute("BEGIN IMMEDIATE;")
            for statement in CORE_SCHEMA_STATEMENTS:
                conn.execute(statement)

            conn.execute(
                """
                INSERT INTO database_metadata (
                    id, schema_version, db_revision, created_at_utc, last_updated_at_utc
                ) VALUES (1, ?, 0, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    last_updated_at_utc = excluded.last_updated_at_utc;
                """,
                (CURRENT_SCHEMA_VERSION, now_iso, now_iso),
            )
            # Verify integrity of newly initialized schema before commit
            cls.verify_core_schema_integrity(conn)
            conn.execute("COMMIT;")
        except Exception as e:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise SchemaError(f"Failed to initialize core database schema: {e}") from e

        return CURRENT_SCHEMA_VERSION

    @classmethod
    def _migrate_core_schema(cls, conn: sqlite3.Connection, from_version: int, to_version: int) -> None:
        """
        Migrates an existing core database from a supported previous schema version
        to the target schema version transactionally and fail-closed (Stage 1.5-D.1.1.2 R1).
        """
        if from_version not in PREVIOUS_SUPPORTED_CORE_SCHEMA_VERSIONS or to_version != CURRENT_SCHEMA_VERSION:
            raise SchemaVersionMismatchError(
                f"No migration path available from core schema version {from_version} to {to_version}."
            )
        # All steps run inside ONE transaction and the final schema is verified once before
        # commit, so a failure at any step leaves the database exactly at from_version.
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            if from_version <= 1:
                cls._apply_core_v1_to_v2(conn)
            if from_version <= 2:
                cls._apply_core_v2_to_v3(conn)
            conn.execute(
                """
                UPDATE database_metadata
                SET schema_version = ?,
                    last_updated_at_utc = ?
                WHERE id = 1;
                """,
                (to_version, now_iso),
            )
            cls.verify_core_schema_integrity(conn)
            conn.execute("COMMIT;")
        except Exception as e:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise SchemaError(
                f"Failed to migrate core schema from version {from_version} to version {to_version}: {e}"
            ) from e

    @classmethod
    def _apply_core_v1_to_v2(cls, conn: sqlite3.Connection) -> None:
        """
        v1 -> v2 step (runs inside the caller's transaction):
        Rebuilds trade_lessons to relax last_reviewed_at_utc NOT NULL to nullable, preserving all
        records, column types, ordering, primary keys, and CHECK constraints.
        """
        # 1. Create replacement table matching canonical v2 definition with nullable last_reviewed_at_utc
        conn.execute("""
            CREATE TABLE trade_lessons_migration_v2 (
                rule_code TEXT PRIMARY KEY NOT NULL CHECK (rule_code = UPPER(TRIM(rule_code)) AND length(rule_code) > 0),
                directive_text TEXT NOT NULL CHECK (length(trim(directive_text)) > 0),
                category TEXT NOT NULL CHECK (category IN ('MANDATE', 'EXECUTION', 'STRUCTURAL', 'RISK', 'HEURISTIC')),
                status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DEPRECATED', 'SUSPENDED')),
                created_at_utc TEXT NOT NULL,
                last_reviewed_at_utc TEXT
            );
        """)

        # 2. Copy all existing records enumerating every column explicitly
        conn.execute("""
            INSERT INTO trade_lessons_migration_v2 (
                rule_code, directive_text, category, status, created_at_utc, last_reviewed_at_utc
            )
            SELECT
                rule_code, directive_text, category, status, created_at_utc, last_reviewed_at_utc
            FROM trade_lessons;
        """)

        # 3. Drop old table and rename replacement table
        conn.execute("DROP TABLE trade_lessons;")
        conn.execute("ALTER TABLE trade_lessons_migration_v2 RENAME TO trade_lessons;")

    @classmethod
    def _apply_core_v2_to_v3(cls, conn: sqlite3.Connection) -> None:
        """v2 -> v3 step (runs inside the caller's transaction): adds trade_journal and its indexes."""
        for statement in CORE_V3_TRADE_JOURNAL_STATEMENTS:
            conn.execute(statement)

    @classmethod
    def initialize_cache_schema(cls, conn: sqlite3.Connection) -> int:
        """
        Installs the market-data cache schema transactionally.
        Rejects future schema versions and verifies integrity of existing schemas.
        """
        cursor = conn.cursor()
        cursor.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='cache_metadata';"
        )
        if cursor.fetchone()[0] > 0:
            cursor.execute("SELECT schema_version FROM cache_metadata WHERE id = 1;")
            row = cursor.fetchone()
            if row:
                existing_version = row[0]
                if existing_version > CURRENT_CACHE_SCHEMA_VERSION:
                    raise SchemaVersionMismatchError(
                        f"Cache database schema version {existing_version} is newer than supported code version {CURRENT_CACHE_SCHEMA_VERSION}."
                    )
                if existing_version == CURRENT_CACHE_SCHEMA_VERSION:
                    cls.verify_cache_schema_integrity(conn)
                    return existing_version
                if existing_version == 1:
                    cls.verify_cache_schema_integrity(conn)
                    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    try:
                        conn.execute("BEGIN IMMEDIATE;")
                        conn.execute(
                            "UPDATE cache_metadata SET schema_version = ?, last_updated_at_utc = ? WHERE id = 1;",
                            (CURRENT_CACHE_SCHEMA_VERSION, now_iso),
                        )
                        cls.verify_cache_schema_integrity(conn)
                        conn.execute("COMMIT;")
                    except Exception as e:
                        try:
                            conn.execute("ROLLBACK;")
                        except Exception:
                            pass
                        raise SchemaError(f"Failed to advance cache schema metadata: {e}") from e
                    return CURRENT_CACHE_SCHEMA_VERSION
                raise SchemaVersionMismatchError(
                    f"Cache database schema version {existing_version} is unsupported."
                )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            for statement in CACHE_SCHEMA_STATEMENTS:
                conn.execute(statement)

            conn.execute(
                """
                INSERT INTO cache_metadata (id, schema_version, created_at_utc, last_updated_at_utc)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    last_updated_at_utc = excluded.last_updated_at_utc;
                """,
                (CURRENT_CACHE_SCHEMA_VERSION, now_iso, now_iso),
            )
            # Verify integrity of newly initialized schema before commit
            cls.verify_cache_schema_integrity(conn)
            conn.execute("COMMIT;")
        except Exception as e:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise SchemaError(f"Failed to initialize cache database schema: {e}") from e

        return CURRENT_CACHE_SCHEMA_VERSION

    @staticmethod
    def get_table_names(conn: sqlite3.Connection) -> List[str]:
        """Returns sorted list of user table names in the database."""
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        return [row[0] for row in cursor.fetchall()]

    @staticmethod
    def get_index_names(conn: sqlite3.Connection) -> List[str]:
        """Returns sorted list of user index names in the database."""
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        return [row[0] for row in cursor.fetchall()]

    @staticmethod
    def get_column_info(conn: sqlite3.Connection, table_name: str) -> List[Dict[str, Any]]:
        """
        Returns column metadata for table_name via PRAGMA table_info.
        Each entry contains cid, name, type, notnull, dflt_value, pk.
        """
        cursor = conn.cursor()
        cursor.execute(f"PRAGMA table_info({table_name});")
        columns = []
        for row in cursor.fetchall():
            columns.append({
                "cid": row[0],
                "name": row[1],
                "type": row[2].upper(),
                "notnull": bool(row[3]),
                "default_value": row[4],
                "pk": row[5],
            })
        return columns

    @staticmethod
    def extract_check_expressions(ddl_sql: str) -> List[str]:
        """
        Hardened SQL lexical scanner for SQLite CREATE TABLE DDL statements.
        Extracts all genuine, unquoted CHECK (...) expressions.
        Correctly recognizes and skips:
        - Single-quoted string literals ('...') including escaped single quotes ('')
        - Double-quoted identifiers ("...") including escaped double quotes ("")
        - Backtick-quoted identifiers (`...`) including escaped backticks (``)
        - Bracket-quoted identifiers ([...])
        - Single-line SQL comments (-- ...)
        - Block comments (/* ... */)

        Strictly fail-closed: raises SchemaIntegrityError on unterminated quotes,
        unterminated comments, unbalanced parentheses, or malformed DDL.
        """
        n = len(ddl_sql)
        i = 0

        # Phase 1: Locate outermost table body parentheses: CREATE TABLE name ( <body> )
        table_body_start = -1
        table_body_end = -1
        depth = 0

        while i < n:
            ch = ddl_sql[i]

            if ch.isspace():
                i += 1
                continue

            # Single-line comment: -- ...
            if ch == '-' and i + 1 < n and ddl_sql[i + 1] == '-':
                newline_pos = ddl_sql.find('\n', i + 2)
                if newline_pos == -1:
                    i = n
                else:
                    i = newline_pos + 1
                continue

            # Block comment: /* ... */
            if ch == '/' and i + 1 < n and ddl_sql[i + 1] == '*':
                end_comment = ddl_sql.find('*/', i + 2)
                if end_comment == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated block comment.")
                i = end_comment + 2
                continue

            # Single-quoted string literal: '...'
            if ch == "'":
                i += 1
                while i < n:
                    if ddl_sql[i] == "'":
                        if i + 1 < n and ddl_sql[i + 1] == "'":
                            i += 2  # Escaped single quote ''
                        else:
                            i += 1
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated string literal.")
                continue

            # Double-quoted identifier: "..."
            if ch == '"':
                i += 1
                while i < n:
                    if ddl_sql[i] == '"':
                        if i + 1 < n and ddl_sql[i + 1] == '"':
                            i += 2  # Escaped double quote ""
                        else:
                            i += 1
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated double-quoted identifier.")
                continue

            # Backtick-quoted identifier: `...`
            if ch == '`':
                i += 1
                while i < n:
                    if ddl_sql[i] == '`':
                        if i + 1 < n and ddl_sql[i + 1] == '`':
                            i += 2  # Escaped backtick ``
                        else:
                            i += 1
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated backtick identifier.")
                continue

            # Bracket-quoted identifier: [...]
            if ch == '[':
                close_bracket = ddl_sql.find(']', i + 1)
                if close_bracket == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated bracket identifier.")
                i = close_bracket + 1
                continue

            # Parentheses
            if ch == '(':
                if depth == 0:
                    table_body_start = i
                depth += 1
                i += 1
                continue

            if ch == ')':
                if depth <= 0:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unbalanced closing parenthesis.")
                depth -= 1
                if depth == 0:
                    table_body_end = i
                    i += 1
                    break
                i += 1
                continue

            i += 1

        if table_body_start == -1 or table_body_end == -1 or depth != 0:
            raise SchemaIntegrityError("DDL lexical analysis failure: malformed CREATE TABLE body.")

        # Check trailing DDL for unterminated quotes/comments or unbalanced parens
        while i < n:
            ch = ddl_sql[i]
            if ch.isspace() or ch == ';' or ch.isalnum() or ch == '_':
                i += 1
                continue
            if ch == '-' and i + 1 < n and ddl_sql[i + 1] == '-':
                newline_pos = ddl_sql.find('\n', i + 2)
                if newline_pos == -1:
                    break
                i = newline_pos + 1
                continue
            if ch == '/' and i + 1 < n and ddl_sql[i + 1] == '*':
                end_comment = ddl_sql.find('*/', i + 2)
                if end_comment == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated block comment in trailing DDL.")
                i = end_comment + 2
                continue
            if ch == "'":
                raise SchemaIntegrityError("DDL lexical analysis failure: unexpected or unterminated string literal in trailing DDL.")
            if ch == '"':
                raise SchemaIntegrityError("DDL lexical analysis failure: unexpected or unterminated double-quoted identifier in trailing DDL.")
            if ch == '`':
                i += 1
                while i < n:
                    if ddl_sql[i] == '`':
                        if i + 1 < n and ddl_sql[i + 1] == '`':
                            i += 2  # Escaped backtick ``
                        else:
                            i += 1
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated backtick identifier in trailing DDL.")
                continue
            if ch == '[':
                close_bracket = ddl_sql.find(']', i + 1)
                if close_bracket == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated bracket identifier in trailing DDL.")
                i = close_bracket + 1
                continue
            if ch in '()':
                raise SchemaIntegrityError("DDL lexical analysis failure: unbalanced parenthesis in trailing DDL.")
            i += 1

        # Phase 2: Scan the table body for genuine unquoted CHECK keywords and extract their expressions
        checks: List[str] = []
        body = ddl_sql[table_body_start + 1:table_body_end]
        bn = len(body)
        bi = 0

        while bi < bn:
            ch = body[bi]

            if ch.isspace():
                bi += 1
                continue

            # Single-line comment: -- ...
            if ch == '-' and bi + 1 < bn and body[bi + 1] == '-':
                newline_pos = body.find('\n', bi + 2)
                if newline_pos == -1:
                    break
                bi = newline_pos + 1
                continue

            # Block comment: /* ... */
            if ch == '/' and bi + 1 < bn and body[bi + 1] == '*':
                end_comment = body.find('*/', bi + 2)
                if end_comment == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated block comment inside table body.")
                bi = end_comment + 2
                continue

            # Single-quoted string: '...'
            if ch == "'":
                bi += 1
                while bi < bn:
                    if body[bi] == "'":
                        if bi + 1 < bn and body[bi + 1] == "'":
                            bi += 2
                        else:
                            bi += 1
                            break
                    else:
                        bi += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated string literal inside table body.")
                continue

            # Double-quoted identifier: "..."
            if ch == '"':
                bi += 1
                while bi < bn:
                    if body[bi] == '"':
                        if bi + 1 < bn and body[bi + 1] == '"':
                            bi += 2
                        else:
                            bi += 1
                            break
                    else:
                        bi += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated double-quoted identifier inside table body.")
                continue

            # Backtick-quoted identifier: `...`
            if ch == '`':
                bi += 1
                while bi < bn:
                    if body[bi] == '`':
                        if bi + 1 < bn and body[bi + 1] == '`':
                            bi += 2
                        else:
                            bi += 1
                            break
                    else:
                        bi += 1
                else:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated backtick identifier inside table body.")
                continue

            # Bracket-quoted identifier: [...]
            if ch == '[':
                close_bracket = body.find(']', bi + 1)
                if close_bracket == -1:
                    raise SchemaIntegrityError("DDL lexical analysis failure: unterminated bracket identifier inside table body.")
                bi = close_bracket + 1
                continue

            # Unquoted word / identifier
            if ch.isalpha() or ch == '_':
                start_word = bi
                while bi < bn and (body[bi].isalnum() or body[bi] == '_'):
                    bi += 1
                word = body[start_word:bi]

                if word.upper() == "CHECK":
                    # Must be followed by optional whitespace / comments, then '('
                    check_pos = bi
                    while check_pos < bn:
                        c = body[check_pos]
                        if c.isspace():
                            check_pos += 1
                            continue
                        if c == '-' and check_pos + 1 < bn and body[check_pos + 1] == '-':
                            nl = body.find('\n', check_pos + 2)
                            if nl == -1:
                                check_pos = bn
                                break
                            check_pos = nl + 1
                            continue
                        if c == '/' and check_pos + 1 < bn and body[check_pos + 1] == '*':
                            ec = body.find('*/', check_pos + 2)
                            if ec == -1:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated block comment after CHECK keyword.")
                            check_pos = ec + 2
                            continue
                        break

                    if check_pos >= bn or body[check_pos] != '(':
                        raise SchemaIntegrityError("DDL lexical analysis failure: CHECK keyword not followed by opening parenthesis '('.")

                    # Found opening paren of CHECK constraint
                    open_paren = check_pos
                    expr_depth = 1
                    ei = open_paren + 1

                    while ei < bn and expr_depth > 0:
                        ech = body[ei]

                        # Single-line comment inside check
                        if ech == '-' and ei + 1 < bn and body[ei + 1] == '-':
                            nl = body.find('\n', ei + 2)
                            if nl == -1:
                                ei = bn
                                break
                            ei = nl + 1
                            continue

                        # Block comment inside check
                        if ech == '/' and ei + 1 < bn and body[ei + 1] == '*':
                            ec = body.find('*/', ei + 2)
                            if ec == -1:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated block comment inside CHECK expression.")
                            ei = ec + 2
                            continue

                        # String literal inside check
                        if ech == "'":
                            ei += 1
                            while ei < bn:
                                if body[ei] == "'":
                                    if ei + 1 < bn and body[ei + 1] == "'":
                                        ei += 2
                                    else:
                                        ei += 1
                                        break
                                else:
                                    ei += 1
                            else:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated string literal inside CHECK expression.")
                            continue

                        # Double-quoted identifier inside check
                        if ech == '"':
                            ei += 1
                            while ei < bn:
                                if body[ei] == '"':
                                    if ei + 1 < bn and body[ei + 1] == '"':
                                        ei += 2
                                    else:
                                        ei += 1
                                        break
                                else:
                                    ei += 1
                            else:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated double-quoted identifier inside CHECK expression.")
                            continue

                        # Backtick identifier inside check
                        if ech == '`':
                            ei += 1
                            while ei < bn:
                                if body[ei] == '`':
                                    if ei + 1 < bn and body[ei + 1] == '`':
                                        ei += 2
                                    else:
                                        ei += 1
                                        break
                                else:
                                    ei += 1
                            else:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated backtick identifier inside CHECK expression.")
                            continue

                        # Bracket identifier inside check
                        if ech == '[':
                            cb = body.find(']', ei + 1)
                            if cb == -1:
                                raise SchemaIntegrityError("DDL lexical analysis failure: unterminated bracket identifier inside CHECK expression.")
                            ei = cb + 1
                            continue

                        # Parentheses inside check
                        if ech == '(':
                            expr_depth += 1
                            ei += 1
                            continue

                        if ech == ')':
                            expr_depth -= 1
                            if expr_depth == 0:
                                raw_expr = body[open_paren + 1:ei].strip()
                                checks.append(raw_expr)
                                bi = ei + 1
                                break
                            ei += 1
                            continue

                        ei += 1

                    if expr_depth != 0:
                        raise SchemaIntegrityError("DDL lexical analysis failure: unbalanced parentheses inside CHECK expression.")
                    continue

                continue

            bi += 1

        return checks

    @staticmethod
    def tokenize_sql_expression(expr: str) -> List[str]:
        """
        Hardened tokenizer for SQL CHECK expressions.
        Preserves string literals verbatim. Standardizes SQL keywords to uppercase.
        Standardizes identifiers (including quoted identifiers) to lowercase.
        Strips single-line and block comments.
        Strictly fail-closed: raises SchemaIntegrityError on unterminated quotes,
        unterminated block comments, or unbalanced parentheses.
        """
        SQL_KEYWORDS = {
            "AND", "OR", "NOT", "GLOB", "LIKE", "IN", "IS", "NULL",
            "CHECK", "UPPER", "TRIM", "LENGTH", "SUBSTR", "INSTR",
            "TRUE", "FALSE"
        }

        tokens: List[str] = []
        i = 0
        n = len(expr)
        paren_depth = 0

        while i < n:
            ch = expr[i]

            # Whitespace
            if ch.isspace():
                i += 1
                continue

            # Single-line comment: -- ...
            if ch == '-' and i + 1 < n and expr[i + 1] == '-':
                newline_pos = expr.find('\n', i + 2)
                if newline_pos == -1:
                    break
                i = newline_pos + 1
                continue

            # Block comment: /* ... */
            if ch == '/' and i + 1 < n and expr[i + 1] == '*':
                end_comment = expr.find('*/', i + 2)
                if end_comment == -1:
                    raise SchemaIntegrityError("CHECK expression lexical failure: unterminated block comment.")
                i = end_comment + 2
                continue

            # Single-quoted string literal: '...'
            if ch == "'":
                start = i
                i += 1
                while i < n:
                    if expr[i] == "'":
                        if i + 1 < n and expr[i + 1] == "'":
                            i += 2  # Escaped single quote
                        else:
                            i += 1
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("CHECK expression lexical failure: unterminated string literal.")
                tokens.append(expr[start:i])
                continue

            # Double-quoted identifier: "..."
            if ch == '"':
                start = i + 1
                i += 1
                while i < n:
                    if expr[i] == '"':
                        if i + 1 < n and expr[i + 1] == '"':
                            i += 2  # Escaped double quote
                        else:
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("CHECK expression lexical failure: unterminated double-quoted identifier.")
                ident = expr[start:i].replace('""', '"')
                i += 1
                tokens.append(ident.lower())
                continue

            # Backtick-quoted identifier: `...`
            if ch == '`':
                start = i + 1
                i += 1
                while i < n:
                    if expr[i] == '`':
                        if i + 1 < n and expr[i + 1] == '`':
                            i += 2
                        else:
                            break
                    else:
                        i += 1
                else:
                    raise SchemaIntegrityError("CHECK expression lexical failure: unterminated backtick identifier.")
                ident = expr[start:i].replace('``', '`')
                i += 1
                tokens.append(ident.lower())
                continue

            # Bracket-quoted identifier: [...]
            if ch == '[':
                start = i + 1
                close_bracket = expr.find(']', i + 1)
                if close_bracket == -1:
                    raise SchemaIntegrityError("CHECK expression lexical failure: unterminated bracket identifier.")
                ident = expr[start:close_bracket]
                i = close_bracket + 1
                tokens.append(ident.lower())
                continue

            # Multi-character operators
            if i + 1 < n and expr[i:i + 2] in ("<=", ">=", "!=", "<>"):
                tokens.append(expr[i:i + 2])
                i += 2
                continue

            # Single-character operators and punctuation
            if ch in "()=<>+-*/,":
                if ch == '(':
                    paren_depth += 1
                elif ch == ')':
                    paren_depth -= 1
                    if paren_depth < 0:
                        raise SchemaIntegrityError("CHECK expression lexical failure: unbalanced closing parenthesis.")
                tokens.append(ch)
                i += 1
                continue

            # Identifiers, keywords, numbers
            if ch.isalnum() or ch == '_':
                start = i
                while i < n and (expr[i].isalnum() or expr[i] == '_'):
                    i += 1
                word = expr[start:i]
                upper_word = word.upper()
                if upper_word in SQL_KEYWORDS:
                    tokens.append(upper_word)
                else:
                    tokens.append(word.lower())
                continue

            # Unexpected character
            tokens.append(ch)
            i += 1

        if paren_depth != 0:
            raise SchemaIntegrityError("CHECK expression lexical failure: unbalanced parentheses.")

        return tokens

    @staticmethod
    def normalize_check_expression(expr: str) -> str:
        """
        Returns a canonical, whitespace-normalized string representation of an SQL CHECK expression.
        """
        return " ".join(SchemaMigrator.tokenize_sql_expression(expr))
