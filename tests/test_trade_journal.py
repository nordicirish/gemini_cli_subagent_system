"""Trade journal: accounting rules, atomic SQLite recording, schema v3 migration."""

from decimal import Decimal
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from python.database.manager import DatabaseManager, PRIMARY_FINANCIAL_PROFILE  # noqa: E402
from python.database.schema import (  # noqa: E402
    CORE_SCHEMA_STATEMENTS,
    CURRENT_SCHEMA_VERSION,
    SchemaError,
    SchemaIntegrityError,
    SchemaMigrator,
)
from persistence import PersistenceError, PersistenceValidationError, SqlitePersistenceAdapter  # noqa: E402
from persistence.contracts import PersistenceAdapter  # noqa: E402
from python.tool_registry import execution_role_context  # noqa: E402
from fx_rates import FxQuote  # noqa: E402
from trade_accounting import TradeRejectedError, compute_trade_effect  # noqa: E402

D = Decimal
OWNER = "Terminal Orchestrator"


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


def _effect(**kw):
    base = dict(side="BUY", shares=D("10"), price_usd=D("110"), eurusd_rate=D("1.10"),
                held_shares=D("0"), held_wac_eur=None, cash_eur=D("5000.00"))
    base.update(kw)
    return compute_trade_effect(**base)


class TestTradeAccounting(unittest.TestCase):
    def test_buy_new_position_with_eur_fee(self):
        e = _effect(fee=D("9.00"), fee_currency="EUR")
        # 10 x $110 = $1100 = EUR 1000; + EUR 9 fee -> WAC 100.9
        self.assertEqual(e.gross_eur, D("1000.00"))
        self.assertEqual(e.shares_after, D("10"))
        self.assertEqual(e.wac_eur_after, D("100.9000"))
        self.assertEqual(e.cash_eur_after, D("3991.00"))
        self.assertIsNone(e.realized_pnl_eur)
        self.assertIsNone(e.cash_shortfall_eur)

    def test_buy_adds_to_position_with_weighted_wac_and_usd_fee(self):
        e = _effect(held_shares=D("10"), held_wac_eur=D("80"), fee=D("11"), fee_currency="USD")
        # prior cost 800 + (1000 + 10) = 1810 over 20 shares
        self.assertEqual(e.fee_eur, D("10.00"))
        self.assertEqual(e.wac_eur_after, D("90.5000"))
        self.assertEqual(e.wac_eur_before, D("80"))

    def test_buy_beyond_recorded_cash_floors_at_zero_and_reports_shortfall(self):
        e = _effect(cash_eur=D("250.00"))
        self.assertEqual(e.cash_eur_after, D("0.00"))
        self.assertEqual(e.cash_shortfall_eur, D("750.00"))
        self.assertEqual(e.shares_after, D("10"))

    def test_partial_sell_realizes_pnl_and_keeps_wac(self):
        e = _effect(side="SELL", shares=D("4"), price_usd=D("132"), held_shares=D("10"),
                    held_wac_eur=D("100"), fee=D("6"), fee_currency="EUR")
        # 4 x 132 = $528 = EUR 480; net 474; cost 400 -> +74
        self.assertEqual(e.shares_after, D("6"))
        self.assertEqual(e.wac_eur_after, D("100"))
        self.assertEqual(e.cash_eur_after, D("5474.00"))
        self.assertEqual(e.realized_pnl_eur, D("74.00"))

    def test_full_sell_closes_position(self):
        e = _effect(side="SELL", shares=D("10"), price_usd=D("88"), held_shares=D("10"), held_wac_eur=D("100"))
        self.assertEqual(e.shares_after, D("0"))
        self.assertIsNone(e.wac_eur_after)
        self.assertEqual(e.realized_pnl_eur, D("-200.00"))  # 800 - 1000

    def test_oversell_and_unheld_sell_are_rejected(self):
        with self.assertRaises(TradeRejectedError):
            _effect(side="SELL", shares=D("11"), held_shares=D("10"), held_wac_eur=D("100"))
        with self.assertRaises(TradeRejectedError):
            _effect(side="SELL", shares=D("1"))

    def test_rejects_floats_bad_side_and_fee_without_currency(self):
        with self.assertRaises(TypeError):
            _effect(price_usd=110.0)
        with self.assertRaises(ValueError):
            _effect(side="SHORT")
        with self.assertRaises(ValueError):
            _effect(fee=D("1"))


class _AdapterCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.mgr = DatabaseManager(os.path.join(self.temp_dir.name, "core.db"), profile=PRIMARY_FINANCIAL_PROFILE)
        with self.mgr.connection() as conn:
            SchemaMigrator.initialize_core_schema(conn)
        self.adapter = SqlitePersistenceAdapter(self.mgr)
        mod = sys.modules[SqlitePersistenceAdapter.__module__]
        quote = FxQuote(rate=D("1.10"), as_of_utc="2026-12-01T20:00:00Z", source="test")
        self._fx = patch.object(mod, "get_eurusd", return_value=quote)
        self._fx.start()
        with execution_role_context(OWNER):
            self.adapter.save_portfolio_basket(
                portfolio=[{"ticker": "AAA", "shares": D("10"), "wac": D("100")}],
                unallocated_cash_eur=D("1000.00"),
            )

    def tearDown(self):
        self._fx.stop()
        self.adapter.close()
        self.temp_dir.cleanup()

    def _record(self, **kw):
        trade = {"ticker": "AAA", "side": "SELL", "shares": D("4"), "price_usd": D("132"),
                 "executed_at_utc": "2026-12-01T19:30:00Z"}
        trade.update(kw)
        market = kw.pop("_market", None) if "_market" in kw else None
        trade.pop("_market", None)
        with execution_role_context(OWNER):
            return self.adapter.record_trade(trade, market=market)


class TestRecordTrade(_AdapterCase):
    def test_sell_updates_holding_cash_and_journal_atomically(self):
        market = {"price_usd": D("131.80"), "source": "BATCH_QUOTE", "validity": "VALID",
                  "freshness": "CURRENT", "observed_at": "2026-12-01T19:29:58Z", "session": "OPEN"}
        res = self._record(fee=D("6"), fee_currency="EUR", note="trim into strength", _market=market)
        self.assertEqual(res["warnings"], [])
        t = res["trade"]
        self.assertEqual(len(t["trade_id"]), 32)
        self.assertEqual(t["realized_pnl_eur"], D("74.00"))
        self.assertEqual(t["market_price_usd"], D("131.80"))
        self.assertEqual(t["market_session"], "OPEN")

        basket = self.adapter.get_portfolio_basket()
        self.assertEqual(basket["portfolio"], [{"ticker": "AAA", "shares": D("6"), "wac": D("100")}])
        self.assertEqual(basket["unallocated_cash_eur"], D("1474.00"))
        self.assertEqual(basket["unallocated_cash_usd"], D("1621.40"))  # mirrored at the live rate

        trades = self.adapter.list_trades()
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["shares_before"], D("10"))
        self.assertEqual(trades[0]["note"], "trim into strength")

        # The position and cash changelog rows share the trade id as correlation id.
        with self.mgr.connection() as conn:
            ops = [r[0] for r in conn.execute(
                "SELECT operation_name FROM financial_changelog WHERE correlation_id = ?", (t["trade_id"],))]
        self.assertIn("upsert_position", ops)
        self.assertIn("set_cash_balance", ops)

    def test_buy_over_cash_records_and_warns(self):
        res = self._record(side="BUY", ticker="BBB", shares=D("10"), price_usd=D("220"))
        self.assertEqual(res["trade"]["cash_shortfall_eur"], D("1000.00"))  # EUR 2000 cost vs 1000 cash
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("check your actual cash balance", res["warnings"][0])
        basket = self.adapter.get_portfolio_basket()
        self.assertEqual(basket["unallocated_cash_eur"], D("0.00"))
        self.assertIn({"ticker": "BBB", "shares": D("10"), "wac": D("200.0000")}, basket["portfolio"])

    def test_contract_note_rate_overrides_live_rate(self):
        res = self._record(side="BUY", shares=D("1"), price_usd=D("125"), eurusd_rate=D("1.25"))
        self.assertEqual(res["trade"]["eurusd_rate"], D("1.25"))
        self.assertEqual(res["gross_eur"], D("100.00"))

    def test_full_sell_removes_position(self):
        self._record(shares=D("10"))
        self.assertEqual(self.adapter.get_portfolio_basket()["portfolio"], [])

    def test_rejections_leave_everything_unchanged(self):
        before = self.adapter.get_portfolio_basket()
        bad = (
            dict(shares=D("11")),                              # oversell
            dict(side="SELL", ticker="ZZZ"),                   # not held
            dict(price_usd=132.0),                             # float at financial boundary
            dict(fee=D("5")),                                  # fee without currency
            dict(executed_at_utc="2026-12-01T19:30:00"),       # naive timestamp
            dict(eurusd_rate=D("3")),                          # implausible rate
        )
        for kw in bad:
            with self.subTest(kw=kw):
                with self.assertRaises(PersistenceValidationError):
                    self._record(**kw)
        self.assertEqual(self.adapter.get_portfolio_basket(), before)
        self.assertEqual(self.adapter.list_trades(), [])

    def test_no_live_rate_and_no_contract_rate_fails_closed(self):
        mod = sys.modules[SqlitePersistenceAdapter.__module__]
        with patch.object(mod, "get_eurusd", return_value=None):
            with self.assertRaises(PersistenceValidationError):
                self._record()
        self.assertEqual(self.adapter.list_trades(), [])

    def test_failure_inside_unit_of_work_rolls_back_position_and_cash(self):
        before = self.adapter.get_portfolio_basket()
        repo_mod = sys.modules["python.database.repositories.trade_journal"]
        with patch.object(repo_mod.TradeJournalRepository, "insert_trade", side_effect=RuntimeError("disk full")):
            with self.assertRaises(PersistenceError):
                self._record()
        self.assertEqual(self.adapter.get_portfolio_basket(), before)
        self.assertEqual(self.adapter.list_trades(), [])

    def test_engineering_role_cannot_record(self):
        with execution_role_context("python-engineer-subagent"):
            with self.assertRaises(PermissionError):
                self.adapter.record_trade({"ticker": "AAA", "side": "SELL", "shares": D("1"), "price_usd": D("1")})

    def test_json_backend_fails_closed(self):
        class _Stub(PersistenceAdapter):
            backend_name = "json"
        for name in list(_Stub.__abstractmethods__):
            setattr(_Stub, name, lambda *a, **k: None)
        _Stub.__abstractmethods__ = frozenset()
        with self.assertRaises(PersistenceError):
            _Stub().record_trade({"ticker": "AAA"})
        with self.assertRaises(PersistenceError):
            _Stub().list_trades()


class TestCorrectTradeCost(_AdapterCase):
    """A sale booked against the wrong average cost can be corrected, with an audit entry."""

    def _sell(self, **kw):
        return self._record(**kw)["trade"]["trade_id"]  # AAA: 10 @ EUR 100; sell 4 @ $132, 1.10

    def _correct(self, trade_id, wac, update_holding=False):
        with execution_role_context(OWNER):
            return self.adapter.correct_trade_cost(trade_id, wac, update_holding=update_holding)

    def _changelog(self, cid):
        with self.mgr.connection() as conn:
            return conn.execute(
                "SELECT operation_name, target_resource, before_state_json, after_state_json "
                "FROM financial_changelog WHERE correlation_id = ? ORDER BY id", (cid,)).fetchall()

    def test_correction_recomputes_realized_pnl_and_logs_old_and_new(self):
        tid = self._sell(fee=D("6"), fee_currency="EUR")
        before_basket = self.adapter.get_portfolio_basket()
        res = self._correct(tid, D("90"))
        # 4 x 132 / 1.10 = EUR 480, less EUR 6 fee = 474; cost 4 x 90 = 360 -> +114
        self.assertEqual(res["trade"]["realized_pnl_eur"], D("114.00"))
        self.assertEqual(res["trade"]["wac_eur_before"], D("90"))
        self.assertEqual(res["trade"]["wac_eur_after"], D("90"))
        self.assertEqual(res["previous"], {"wac_eur_before": D("100"), "realized_pnl_eur": D("74.00")})
        self.assertFalse(res["holding_updated"])
        self.assertEqual(self.adapter.list_trades()[0]["realized_pnl_eur"], D("114.00"))
        # Cash, shares and the holding's cost are untouched.
        self.assertEqual(self.adapter.get_portfolio_basket(), before_basket)

        log = self._changelog(res["correlation_id"])
        self.assertEqual([r[0] for r in log], ["correct_trade_cost"])
        self.assertEqual(log[0][1], f"trade_journal/PRIMARY/{tid}")
        self.assertIn('"realized_pnl_eur": "74.00"', log[0][2])
        self.assertIn('"realized_pnl_eur": "114.00"', log[0][3])

    def test_update_holding_sets_the_holding_cost_in_the_same_transaction(self):
        tid = self._sell()
        res = self._correct(tid, D("90.1234"), update_holding=True)
        self.assertTrue(res["holding_updated"])
        self.assertEqual(self.adapter.get_portfolio_basket()["portfolio"],
                         [{"ticker": "AAA", "shares": D("6"), "wac": D("90.1234")}])
        self.assertEqual([r[0] for r in self._changelog(res["correlation_id"])],
                         ["correct_trade_cost", "upsert_position"])

    def test_full_sale_has_no_cost_after_and_no_holding_to_update(self):
        tid = self._sell(shares=D("10"))
        with self.assertRaises(PersistenceValidationError):
            self._correct(tid, D("90"), update_holding=True)
        res = self._correct(tid, D("90"))
        self.assertIsNone(res["trade"]["wac_eur_after"])
        self.assertEqual(res["trade"]["realized_pnl_eur"], D("300.00"))  # 1200 - 900

    def test_holding_is_not_updated_after_a_later_trade_or_a_hand_edit(self):
        first = self._sell(shares=D("2"))
        self._sell(shares=D("2"), executed_at_utc="2026-12-01T19:45:00Z")
        with self.assertRaises(PersistenceValidationError) as ctx:
            self._correct(first, D("90"), update_holding=True)
        self.assertIn("later AAA trade", str(ctx.exception))

        latest = self.adapter.list_trades()[0]["trade_id"]
        with execution_role_context(OWNER):
            self.adapter.save_portfolio_basket(
                portfolio=[{"ticker": "AAA", "shares": D("5"), "wac": D("100")}],
                unallocated_cash_eur=D("1000.00"),
            )
        with self.assertRaises(PersistenceValidationError) as ctx:
            self._correct(latest, D("90"), update_holding=True)
        self.assertIn("not the 6 this sale left", str(ctx.exception))
        # Nothing changed by the refused corrections.
        self.assertEqual([t["realized_pnl_eur"] for t in self.adapter.list_trades()], [D("40.00"), D("40.00")])

    def test_rejections_change_nothing(self):
        tid = self._sell()
        buy = self._record(side="BUY", shares=D("1"))["trade"]["trade_id"]
        bad = (
            (buy, D("90")),             # a buy sets its own cost
            ("f" * 32, D("90")),        # unknown trade
            ("not-a-trade", D("90")),
            (tid, 90.0),                # float at the financial boundary
            (tid, D("0")),
            (tid, D("90.12345")),       # more than 4 decimal places
        )
        for trade_id, wac in bad:
            with self.subTest(trade_id=trade_id, wac=wac):
                with self.assertRaises(PersistenceValidationError):
                    self._correct(trade_id, wac)
        self.assertEqual(self.adapter.list_trades()[1]["realized_pnl_eur"], D("80.00"))

    def test_engineering_role_cannot_correct(self):
        tid = self._sell()
        with execution_role_context("python-engineer-subagent"):
            with self.assertRaises(PermissionError):
                self.adapter.correct_trade_cost(tid, D("90"))
        self.assertEqual(self.adapter.list_trades()[0]["realized_pnl_eur"], D("80.00"))

    def test_credential_is_only_given_to_the_repository_method(self):
        from python.database.repositories.financial import _acquire_mutation_credential

        def correct_trade_cost():
            return _acquire_mutation_credential()

        with self.assertRaises(PermissionError):
            correct_trade_cost()


class TestSchemaV3Migration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.mgr = DatabaseManager(os.path.join(self.temp_dir.name, "v2.db"), profile=PRIMARY_FINANCIAL_PROFILE)

    def tearDown(self):
        try:
            self.mgr.close()
        except Exception:
            pass
        self.temp_dir.cleanup()

    def _create_v2_database(self, conn):
        for stmt in CORE_SCHEMA_STATEMENTS:
            if "trade_journal" not in stmt:
                conn.execute(stmt)
        conn.execute(
            "INSERT INTO database_metadata (id, schema_version, db_revision, created_at_utc, last_updated_at_utc) "
            "VALUES (1, 2, 7, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');"
        )
        conn.execute(
            "INSERT INTO portfolio_positions (account_id, ticker, shares, wac_eur, wac_usd, last_updated_at_utc) "
            "VALUES ('PRIMARY', 'AAA', '10', '100', NULL, '2026-01-01T00:00:00Z');"
        )

    def _tables(self, conn):
        return set(SchemaMigrator.get_table_names(conn))

    def test_v2_upgrades_to_v3_preserving_data(self):
        self.assertEqual(CURRENT_SCHEMA_VERSION, 3)
        with self.mgr.connection() as conn:
            self._create_v2_database(conn)
            with self.assertRaises(SchemaIntegrityError):
                SchemaMigrator.verify_core_schema_integrity(conn)  # v2 shape is not v3
            self.assertEqual(SchemaMigrator.initialize_core_schema(conn), 3)
            self.assertEqual(conn.execute("SELECT schema_version, db_revision FROM database_metadata").fetchone(), (3, 7))
            self.assertEqual(conn.execute("SELECT ticker, shares, wac_eur FROM portfolio_positions").fetchall(),
                             [("AAA", "10", "100")])
            self.assertIn("trade_journal", self._tables(conn))
            self.assertTrue(SchemaMigrator.verify_core_schema_integrity(conn))
            self.assertEqual(SchemaMigrator.initialize_core_schema(conn), 3)  # idempotent

    def test_failed_v3_upgrade_rolls_back_to_v2(self):
        with self.mgr.connection() as conn:
            self._create_v2_database(conn)
            with patch.object(SchemaMigrator, "verify_core_schema_integrity",
                              side_effect=SchemaIntegrityError("injected")):
                with self.assertRaises(SchemaError):
                    SchemaMigrator.initialize_core_schema(conn)
            self.assertEqual(conn.execute("SELECT schema_version FROM database_metadata").fetchone()[0], 2)
            self.assertNotIn("trade_journal", self._tables(conn))

    def test_trade_journal_check_constraints(self):
        with self.mgr.connection() as conn:
            SchemaMigrator.initialize_core_schema(conn)
            cols = ("trade_id, ticker, side, shares, price_usd, eurusd_rate, executed_at_utc, recorded_at_utc, "
                    "shares_before, shares_after, cash_eur_before, cash_eur_after, fee_currency")
            ok = ("a" * 32, "AAA", "BUY", "1", "1", "1.1", "t", "t", "0", "1", "0", "0", None)
            conn.execute(f"INSERT INTO trade_journal ({cols}) VALUES ({', '.join('?' * 13)})", ok)
            for idx, bad in ((0, "XYZ"), (1, "aaa"), (2, "SHORT"), (12, "GBP")):
                row = list(ok)
                row[0] = "b" * 32 if idx != 0 else bad
                row[idx] = bad
                with self.subTest(column=idx):
                    with self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(f"INSERT INTO trade_journal ({cols}) VALUES ({', '.join('?' * 13)})", row)


class TestStartupSchemaUpgrade(unittest.TestCase):
    """get_persistence_service() brings an existing context/gem.db to the current schema."""

    def setUp(self):
        from persistence.service import reset_persistence_service
        self._reset = reset_persistence_service
        self._reset()
        self.temp_dir = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.temp_dir.name, "context"))
        self.db_path = os.path.join(self.temp_dir.name, "context", "gem.db")
        self.mgr = DatabaseManager(self.db_path, profile=PRIMARY_FINANCIAL_PROFILE)
        with self.mgr.connection() as conn:
            TestSchemaV3Migration._create_v2_database(self, conn)

    def tearDown(self):
        self._reset()
        self.temp_dir.cleanup()

    def _version(self):
        with self.mgr.connection() as conn:
            return conn.execute("SELECT schema_version FROM database_metadata").fetchone()[0]

    def test_v2_database_is_upgraded_on_service_start(self):
        from persistence.service import get_persistence_service
        service = get_persistence_service(repo_root=self.temp_dir.name)
        self.assertEqual(self._version(), CURRENT_SCHEMA_VERSION)
        self.assertEqual(service.list_trades(), [])
        self.assertEqual(service.get_portfolio_basket()["portfolio"][0]["ticker"], "AAA")

    def test_future_version_fails_closed_without_changes(self):
        from persistence.service import get_persistence_service
        with self.mgr.connection() as conn:
            conn.execute("UPDATE database_metadata SET schema_version = ?", (CURRENT_SCHEMA_VERSION + 1,))
        with self.assertRaises(PersistenceError):
            get_persistence_service(repo_root=self.temp_dir.name)
        self.assertEqual(self._version(), CURRENT_SCHEMA_VERSION + 1)


class TestTradeRoutes(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        import web_server
        from persistence.service import configure_persistence, reset_persistence_service

        self.web_server = web_server
        self._reset = reset_persistence_service
        self.temp_dir = tempfile.TemporaryDirectory()
        self.mgr = DatabaseManager(os.path.join(self.temp_dir.name, "api.db"), profile=PRIMARY_FINANCIAL_PROFILE)
        with self.mgr.connection() as conn:
            SchemaMigrator.initialize_core_schema(conn)
        configure_persistence(backend="sqlite", db_manager=self.mgr)

        mod = sys.modules[SqlitePersistenceAdapter.__module__]
        quote = FxQuote(rate=D("1.10"), as_of_utc="2026-12-01T20:00:00Z", source="test")
        snapshot = {"status": "AFTER-HOURS", "tickers": [
            {"ticker": "AAA", "price": 131.8, "price_source": "BATCH_QUOTE", "price_validity": "VALID",
             "freshness": "HISTORICAL", "observation_time": "2026-12-01T21:00:00Z"},
        ]}
        import fetch_stocks
        self._patches = [
            patch.object(mod, "get_eurusd", return_value=quote),
            patch.object(web_server, "check_invalid_tickers", return_value=[]),
            patch.object(web_server, "_refresh_live_state_after_portfolio_change"),
            patch.object(fetch_stocks, "get_global_state_snapshot", return_value=snapshot),
        ]
        for p in self._patches:
            p.start()
        with execution_role_context(OWNER):
            from persistence.service import get_persistence_service
            get_persistence_service().save_portfolio_basket(
                portfolio=[{"ticker": "AAA", "shares": D("10"), "wac": D("100")}],
                unallocated_cash_eur=D("1000.00"),
                unallocated_cash_usd=None,
            )
        self.client = TestClient(web_server.app, headers=_gem_session_headers())

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._reset()
        self.temp_dir.cleanup()

    def test_post_then_get_trade_records_market_quote(self):
        r = self.client.post("/api/trades", json={
            "ticker": "aaa", "side": "SELL", "shares": 4, "price_usd": "132",
            "fee": "6", "fee_currency": "EUR", "executed_at_utc": "2026-12-01T19:30:00Z",
        })
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(D(str(body["trade"]["realized_pnl_eur"])), D("74.00"))
        self.assertEqual(D(str(body["trade"]["market_price_usd"])), D("131.8"))
        self.assertEqual(body["trade"]["market_session"], "AFTER-HOURS")
        self.web_server._refresh_live_state_after_portfolio_change.assert_called_once()

        g = self.client.get("/api/trades?ticker=AAA")
        self.assertEqual(g.status_code, 200)
        self.assertEqual(len(g.json()["trades"]), 1)

    def test_correct_cost_route(self):
        r = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "SELL", "shares": 4, "price_usd": "132", "executed_at_utc": "2026-12-01T19:30:00Z",
        })
        tid = r.json()["trade"]["trade_id"]
        for payload in ({"wac_eur": True}, {"wac_eur": "90", "bogus": 1}, {"wac_eur": "90", "update_holding": "yes"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post(f"/api/trades/{tid}/correct_cost", json=payload).status_code, 422)
        self.assertEqual(self.client.post(f"/api/trades/{'f' * 32}/correct_cost", json={"wac_eur": "90"}).status_code, 422)

        ok = self.client.post(f"/api/trades/{tid}/correct_cost", json={"wac_eur": "90", "update_holding": True})
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertEqual(D(str(body["trade"]["realized_pnl_eur"])), D("120.00"))
        self.assertEqual(D(str(body["previous"]["realized_pnl_eur"])), D("80.00"))
        self.assertTrue(body["holding_updated"])
        self.assertEqual(self.web_server._refresh_live_state_after_portfolio_change.call_count, 2)

    def test_post_rejects_float_unknown_keys_and_oversell(self):
        # JSON numbers parse as exact Decimals (parse_float=Decimal), so 1.5 is valid input;
        # booleans and over-precise shares are not.
        cases = (
            {"ticker": "AAA", "side": "SELL", "shares": True, "price_usd": "1"},
            {"ticker": "AAA", "side": "SELL", "shares": "1.00001", "price_usd": "1"},
            {"ticker": "AAA", "side": "SELL", "shares": 1, "price_usd": "1", "bogus": 1},
            {"ticker": "AAA", "side": "SELL", "shares": 50, "price_usd": "1"},
        )
        for payload in cases:
            with self.subTest(payload=payload):
                r = self.client.post("/api/trades", json=payload)
                self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.client.get("/api/trades").json()["trades"], [])

    def test_edit_trade_route_sell_price_and_buy_reconcile(self):
        # 1. Record a SELL with a typo price ($19.10 instead of $119.10)
        r = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "SELL", "shares": "4", "price_usd": "19.10",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-01T19:30:00Z",
        })
        self.assertEqual(r.status_code, 200, r.text)
        sell_id = r.json()["trade"]["trade_id"]

        # Reject bad payloads / unknown trade id
        for payload in ({"price_usd": True}, {"price_usd": "119.10", "bogus": 1}, {}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.put(f"/api/trades/{sell_id}", json=payload).status_code, 422)
        self.assertEqual(self.client.put(f"/api/trades/{'f' * 32}", json={"price_usd": "119.10"}).status_code, 422)

        # Fix the sell price to $119.10 -> cash delta = +400 USD / 1.10 = +363.64 EUR
        ed = self.client.put(f"/api/trades/{sell_id}", json={
            "price_usd": "119.10", "note": "Fixed typo", "apply_to_portfolio": True,
        })
        self.assertEqual(ed.status_code, 200, ed.text)
        body = ed.json()
        self.assertEqual(D(str(body["trade"]["price_usd"])), D("119.10"))
        self.assertEqual(body["trade"]["note"], "Fixed typo")
        self.assertEqual(D(str(body["cash_delta_eur"])), D("363.64"))
        self.assertTrue(body["cash_updated"])
        self.assertFalse(body["holding_updated"])

        # 2. Record a BUY and edit its shares & price -> holding + cash both update
        rb = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "BUY", "shares": "2", "price_usd": "110.00",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-01T20:00:00Z",
        })
        self.assertEqual(rb.status_code, 200, rb.text)
        buy_id = rb.json()["trade"]["trade_id"]

        eb = self.client.put(f"/api/trades/{buy_id}", json={
            "shares": "3", "price_usd": "121.00", "apply_to_portfolio": True,
        })
        self.assertEqual(eb.status_code, 200, eb.text)
        bbody = eb.json()
        self.assertTrue(bbody["holding_updated"])
        self.assertTrue(bbody["cash_updated"])
        self.assertEqual(D(str(bbody["trade"]["shares"])), D("3"))
        self.assertEqual(D(str(bbody["trade"]["shares_after"])), D("9"))

        # 3. Editing an older trade's shares with apply_to_portfolio=True is blocked fail-closed;
        #    with apply_to_portfolio=False it updates journal-only.
        blocked = self.client.put(f"/api/trades/{sell_id}", json={"shares": "3", "apply_to_portfolio": True})
        self.assertEqual(blocked.status_code, 422)
        journal_only = self.client.put(f"/api/trades/{sell_id}", json={"shares": "3", "apply_to_portfolio": False})
        self.assertEqual(journal_only.status_code, 200, journal_only.text)
        self.assertFalse(journal_only.json()["holding_updated"])
        self.assertFalse(journal_only.json()["cash_updated"])

    def test_delete_trade_route_reverses_holding_cash_and_audits(self):
        # 1. Record a SELL on AAA (starts at 10sh @ 100 EUR, cash 1000 EUR)
        rs = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "SELL", "shares": "4", "price_usd": "110.00",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-01T19:30:00Z",
        })
        self.assertEqual(rs.status_code, 200, rs.text)
        sell_id = rs.json()["trade"]["trade_id"]

        # Record a newer BUY on AAA (6 -> 9sh)
        rb = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "BUY", "shares": "3", "price_usd": "110.00",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-01T20:00:00Z",
        })
        self.assertEqual(rb.status_code, 200, rb.text)
        buy_id = rb.json()["trade"]["trade_id"]

        # Deleting unknown ID fails 422
        self.assertEqual(self.client.delete(f"/api/trades/{'e' * 32}").status_code, 422)

        # Deleting the older SELL with reverse_portfolio=True is blocked fail-closed
        blocked = self.client.delete(f"/api/trades/{sell_id}?reverse_portfolio=true")
        self.assertEqual(blocked.status_code, 422)

        # Deleting the latest BUY with reverse_portfolio=True reverses holding (9 -> 6) and cash (+300 EUR)
        db = self.client.delete(f"/api/trades/{buy_id}?reverse_portfolio=true")
        self.assertEqual(db.status_code, 200, db.text)
        bdata = db.json()
        self.assertTrue(bdata["holding_updated"])
        self.assertTrue(bdata["cash_updated"])
        self.assertEqual(D(str(bdata["cash_delta_eur"])), D("300.00"))
        pos_after_buy_del = self.client.get("/api/basket").json()
        aaa = next(p for p in pos_after_buy_del["portfolio"] if p["ticker"] == "AAA")
        self.assertEqual(D(str(aaa["shares"])), D("6"))
        self.assertEqual(D(str(pos_after_buy_del["unallocated_cash_eur"])), D("1400.00"))

        # Now SELL is latest; deleting with reverse_portfolio=True restores 10sh @ 100 EUR and cash 1000 EUR
        ds = self.client.delete(f"/api/trades/{sell_id}?reverse_portfolio=true")
        self.assertEqual(ds.status_code, 200, ds.text)
        basket = self.client.get("/api/basket").json()
        aaa2 = next(p for p in basket["portfolio"] if p["ticker"] == "AAA")
        self.assertEqual(D(str(aaa2["shares"])), D("10"))
        self.assertEqual(D(str(aaa2["wac"])), D("100.00"))
        self.assertEqual(D(str(basket["unallocated_cash_eur"])), D("1000.00"))
        self.assertEqual(self.client.get("/api/trades").json()["trades"], [])

        # Deleting an opening BUY removes the position and refunds cash
        ro = self.client.post("/api/trades", json={
            "ticker": "NEW", "side": "BUY", "shares": "5", "price_usd": "110.00",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-02T15:00:00Z",
        })
        self.assertEqual(ro.status_code, 200, ro.text)
        open_id = ro.json()["trade"]["trade_id"]
        do = self.client.delete(f"/api/trades/{open_id}?reverse_portfolio=true")
        self.assertEqual(do.status_code, 200, do.text)
        basket3 = self.client.get("/api/basket").json()
        self.assertFalse(any(p["ticker"] == "NEW" for p in basket3["portfolio"]))
        self.assertEqual(D(str(basket3["unallocated_cash_eur"])), D("1000.00"))

        # Journal-only delete leaves holdings & cash untouched
        rj = self.client.post("/api/trades", json={
            "ticker": "AAA", "side": "BUY", "shares": "1", "price_usd": "110.00",
            "eurusd_rate": "1.10", "executed_at_utc": "2026-12-02T16:00:00Z",
        })
        self.assertEqual(rj.status_code, 200, rj.text)
        jid = rj.json()["trade"]["trade_id"]
        dj = self.client.delete(f"/api/trades/{jid}?reverse_portfolio=false")
        self.assertEqual(dj.status_code, 200, dj.text)
        self.assertFalse(dj.json()["holding_updated"])
        self.assertFalse(dj.json()["cash_updated"])
        basket4 = self.client.get("/api/basket").json()
        aaa4 = next(p for p in basket4["portfolio"] if p["ticker"] == "AAA")
        self.assertEqual(D(str(aaa4["shares"])), D("11"))
        self.assertEqual(D(str(basket4["unallocated_cash_eur"])), D("900.00"))

        # Confirm delete_trade audit entries exist in financial_changelog
        with self.mgr.connection() as conn:
            ops = [r[0] for r in conn.execute(
                "SELECT operation_name FROM financial_changelog WHERE operation_name = 'delete_trade'"
            ).fetchall()]
        self.assertEqual(len(ops), 4)


if __name__ == "__main__":
    unittest.main()
