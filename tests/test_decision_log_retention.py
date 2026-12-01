"""Rolling 90-day delete of decision_log rows."""

from datetime import datetime, timezone
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from python.database.manager import DatabaseManager, PRIMARY_FINANCIAL_PROFILE  # noqa: E402
from python.database.schema import SchemaMigrator  # noqa: E402
from persistence import PersistenceError, PersistenceValidationError, SqlitePersistenceAdapter  # noqa: E402
from persistence.contracts import PersistenceAdapter  # noqa: E402
from python.tool_registry import execution_role_context  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class TestDecisionLogPrune(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.mgr = DatabaseManager(os.path.join(self.temp_dir.name, "core.db"), profile=PRIMARY_FINANCIAL_PROFILE)
        with self.mgr.connection() as conn:
            SchemaMigrator.initialize_core_schema(conn)
            rows = [
                ("old-z", "2026-08-01T10:00:00Z"),              # 122 days -> deleted
                ("old-offset", "2026-09-01T11:59:00+00:00"),    # just past 90 days -> deleted
                ("edge", "2026-09-02T12:00:01+00:00"),          # just inside 90 days -> kept
                ("recent", "2026-11-27T16:09:30.163814+00:00"),  # kept
                ("naive", "2026-01-01T00:00:00"),               # ambiguous (no zone) -> kept
                ("garbage", "not-a-date"),                      # unparseable -> kept
            ]
            for sid, ts in rows:
                conn.execute(
                    "INSERT INTO decision_log (session_id, ticker, action_proposed, decision_outcome, votes_json, "
                    "transcript_text, timestamp_utc) VALUES (?, 'UMAC', 'HOLD', 'RECOMMENDED', '{}', '', ?)",
                    (sid, ts),
                )
        self.adapter = SqlitePersistenceAdapter(self.mgr)

    def tearDown(self):
        self.adapter.close()
        self.temp_dir.cleanup()

    def _sessions(self):
        with self.mgr.connection() as conn:
            return sorted(r[0] for r in conn.execute("SELECT session_id FROM decision_log"))

    def test_deletes_only_rows_older_than_cutoff(self):
        with execution_role_context("Terminal Orchestrator"):
            deleted = self.adapter.prune_decision_log(older_than_days=90, now_utc=NOW)
        self.assertEqual(deleted, 2)
        self.assertEqual(self._sessions(), ["edge", "garbage", "naive", "recent"])
        with execution_role_context("Terminal Orchestrator"):
            self.assertEqual(self.adapter.prune_decision_log(older_than_days=90, now_utc=NOW), 0)  # idempotent

    def test_runs_from_a_background_thread_like_the_server(self):
        result = {}

        def _run():
            try:
                result["deleted"] = self.adapter.prune_decision_log(older_than_days=90, now_utc=NOW)
            except Exception as exc:  # surfaced below
                result["error"] = exc

        t = threading.Thread(target=_run)
        t.start()
        t.join(10)
        self.assertNotIn("error", result, result.get("error"))
        self.assertEqual(result["deleted"], 2)

    def test_engineering_role_cannot_prune(self):
        with execution_role_context("python-engineer-subagent"):
            with self.assertRaises(PermissionError):
                self.adapter.prune_decision_log(older_than_days=90, now_utc=NOW)
        self.assertEqual(len(self._sessions()), 6)

    def test_rejects_bad_arguments(self):
        with execution_role_context("Terminal Orchestrator"):
            for bad in (0, -5, True, 1.5, "90"):
                with self.subTest(bad=bad):
                    with self.assertRaises(PersistenceValidationError):
                        self.adapter.prune_decision_log(older_than_days=bad, now_utc=NOW)
            with self.assertRaises(PersistenceValidationError):
                self.adapter.prune_decision_log(older_than_days=90, now_utc=datetime(2026, 12, 1))
        self.assertEqual(len(self._sessions()), 6)

    def test_failure_in_a_later_batch_rolls_back_earlier_batches(self):
        # 600 stale rows -> two DELETE batches; a trigger aborts the second one.
        with self.mgr.connection() as conn:
            for i in range(599):
                conn.execute(
                    "INSERT INTO decision_log (session_id, ticker, action_proposed, decision_outcome, votes_json, "
                    "transcript_text, timestamp_utc) VALUES (?, 'UMAC', 'HOLD', 'X', '{}', '', '2026-07-01T00:00:00Z')",
                    (f"filler-{i}",),
                )
            conn.execute(
                "INSERT INTO decision_log (session_id, ticker, action_proposed, decision_outcome, votes_json, "
                "transcript_text, timestamp_utc) VALUES ('boom', 'UMAC', 'HOLD', 'X', '{}', '', '2026-07-01T00:00:00Z')"
            )
            conn.execute(
                "CREATE TRIGGER boom BEFORE DELETE ON decision_log WHEN OLD.session_id = 'boom' "
                "BEGIN SELECT RAISE(ABORT, 'injected failure'); END;"
            )
        before = len(self._sessions())
        with execution_role_context("Terminal Orchestrator"):
            with self.assertRaises(PersistenceError):
                self.adapter.prune_decision_log(older_than_days=90, now_utc=NOW)
        self.assertEqual(len(self._sessions()), before, "first batch must be rolled back too")

    def test_non_sqlite_backend_fails_closed(self):
        class _Stub(PersistenceAdapter):
            backend_name = "json"
        for name in list(_Stub.__abstractmethods__):
            setattr(_Stub, name, lambda *a, **k: None)
        _Stub.__abstractmethods__ = frozenset()
        with self.assertRaises(PersistenceError):
            _Stub().prune_decision_log(90)


class TestRetentionSetting(unittest.TestCase):
    def test_env_parsing(self):
        import web_server
        f = web_server._decision_log_retention_days
        self.assertEqual(f({}), 90)
        self.assertEqual(f({"DECISION_LOG_RETENTION_DAYS": "30"}), 30)
        self.assertEqual(f({"DECISION_LOG_RETENTION_DAYS": "0"}), 0)
        for bad in ("-1", "abc", "1.5"):
            self.assertEqual(f({"DECISION_LOG_RETENTION_DAYS": bad}), 90, bad)


if __name__ == "__main__":
    unittest.main()
