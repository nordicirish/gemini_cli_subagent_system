"""Unit tests for automated post-close Daily Review and extracted prompt_budget/options_gex modules."""

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "python")))

import agent_framework
import daily_review
import fetch_stocks
import options_gex
import prompt_budget
import web_server

NY_TZ = ZoneInfo("America/New_York")


class TestDailyReviewScheduler(unittest.TestCase):
    def test_last_review_session_boundaries_and_weekends(self):
        # Tuesday 16:29 ET -> previous trading day (Monday)
        tue_before = dt.datetime(2026, 12, 22, 16, 29, tzinfo=NY_TZ)
        self.assertEqual(daily_review.last_review_session(tue_before), dt.date(2026, 12, 21))

        # Tuesday 16:30 ET -> Tuesday itself
        tue_at = dt.datetime(2026, 12, 22, 16, 30, tzinfo=NY_TZ)
        self.assertEqual(daily_review.last_review_session(tue_at), dt.date(2026, 12, 22))

        # Saturday -> Friday
        sat = dt.datetime(2026, 12, 26, 18, 0, tzinfo=NY_TZ)
        self.assertEqual(daily_review.last_review_session(sat), dt.date(2026, 12, 25))

        # Monday morning 09:00 ET -> previous Friday (startup catch-up)
        mon_am = dt.datetime(2026, 12, 28, 9, 0, tzinfo=NY_TZ)
        self.assertEqual(daily_review.last_review_session(mon_am), dt.date(2026, 12, 25))

    def test_run_daily_review_persists_atomically_is_idempotent_and_dismissible(self):
        with tempfile.TemporaryDirectory() as td:
            latest_path = os.path.join(td, "daily_review_latest.json")
            archive_dir = os.path.join(td, "daily_reviews")
            now_tue = dt.datetime(2026, 12, 22, 17, 0, tzinfo=NY_TZ)
            calls = []
            notified = []

            def fake_review(turn_id: str):
                calls.append(turn_id)
                return {
                    "status": "success",
                    "response": "### Daily Digest\nTrim oversized winners.",
                    "turn_id": turn_id,
                    "evidence": {"decision_log_rows": 12, "scored_against_price_history": 4},
                    "improvement_proposals": [{"id": "imp-daily-1", "kind": "rule", "status": "pending"}],
                }

            res1 = daily_review.run_daily_review(
                fake_review,
                source="scheduled",
                now=now_tue,
                notify=notified.append,
                latest_path=latest_path,
                archive_dir=archive_dir,
            )
            self.assertEqual(res1["status"], "ready")
            self.assertFalse(res1["skipped"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(notified), 1)
            self.assertTrue(os.path.exists(latest_path))
            self.assertTrue(os.path.exists(os.path.join(archive_dir, "2026-12-22.md")))

            # Second run same trading day without force -> skipped (idempotent)
            res2 = daily_review.run_daily_review(
                fake_review,
                source="scheduled",
                now=now_tue,
                latest_path=latest_path,
                archive_dir=archive_dir,
            )
            self.assertTrue(res2["skipped"])
            self.assertTrue(res2.get("already_completed"))
            self.assertEqual(len(calls), 1)

            # Status view shows banner visible and cross-checks live pending store
            fake_store = MagicMock()
            fake_store.list.return_value = [{"id": "imp-daily-1", "kind": "rule", "status": "pending"}]
            status = daily_review.get_daily_review_status(store=fake_store, latest_path=latest_path, now=now_tue)
            self.assertTrue(status["banner_visible"])
            self.assertEqual(status["pending_proposal_count"], 1)
            self.assertEqual(status["last_review_ny_date"], "2026-12-22")

            # Dismiss hides the banner until next trading day
            daily_review.dismiss_daily_review(latest_path=latest_path)
            status_after = daily_review.get_daily_review_status(store=fake_store, latest_path=latest_path, now=now_tue)
            self.assertFalse(status_after["banner_visible"])
            self.assertEqual(status_after["dismissed_ny_date"], "2026-12-22")

            # Force re-run resets dismissal and executes again
            res3 = daily_review.run_daily_review(
                fake_review,
                source="manual",
                force=True,
                now=now_tue,
                latest_path=latest_path,
                archive_dir=archive_dir,
            )
            self.assertFalse(res3["skipped"])
            self.assertEqual(len(calls), 2)
            status_re = daily_review.get_daily_review_status(store=fake_store, latest_path=latest_path, now=now_tue)
            self.assertTrue(status_re["banner_visible"])

    def test_auto_scheduler_respects_env_opt_out(self):
        with patch.dict(os.environ, {"DAILY_REVIEW_AUTO": "0"}):
            self.assertFalse(daily_review.is_auto_enabled())
            self.assertIsNone(daily_review.start(lambda tid: {"status": "success"}))

    def test_web_server_daily_review_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            latest_path = os.path.join(td, "daily_review_latest.json")
            archive_dir = os.path.join(td, "daily_reviews")
            with (
                patch.object(daily_review, "LATEST_PATH", latest_path),
                patch.object(daily_review, "ARCHIVE_DIR", archive_dir),
                patch.object(
                    web_server,
                    "_execute_review_turn",
                    return_value={
                        "status": "success",
                        "response": "### Daily Review\nAll stops respected.",
                        "turn_id": "daily-test-1",
                        "evidence": {"decision_log_rows": 5, "scored_against_price_history": 2},
                        "improvement_proposals": [],
                    },
                ),
                patch.object(web_server, "_notify_daily_review_ready"),
            ):
                run_res = web_server.run_daily_review_endpoint(web_server.DailyReviewRequest(force=True))
                self.assertEqual(run_res["status"], "ready")
                self.assertTrue(run_res["daily_review"]["banner_visible"])

                get_res = web_server.get_daily_review_endpoint()
                self.assertTrue(get_res["banner_visible"])
                self.assertIn("All stops respected.", get_res["digest"])

                web_server.dismiss_daily_review_endpoint()
                get_after = web_server.get_daily_review_endpoint()
                self.assertFalse(get_after["banner_visible"])


class TestExtractedModuleParity(unittest.TestCase):
    def test_prompt_budget_reexports_match_agent_framework(self):
        self.assertIs(agent_framework._truncate_utf8_lines, prompt_budget._truncate_utf8_lines)
        self.assertIs(agent_framework._compact_rules_for_budget, prompt_budget._compact_rules_for_budget)
        self.assertIs(agent_framework._shed_data_packet_sections, prompt_budget._shed_data_packet_sections)
        self.assertIs(agent_framework.describe_prompt_budget, prompt_budget.describe_prompt_budget)
        self.assertIs(agent_framework.describe_data_packet, prompt_budget.describe_data_packet)
        self.assertIs(agent_framework.single_message_bytes, prompt_budget.single_message_bytes)
        self.assertEqual(agent_framework.MAX_AGY_STDIN_BYTES, prompt_budget.MAX_AGY_STDIN_BYTES)

    def test_options_gex_reexports_match_fetch_stocks(self):
        self.assertIs(fetch_stocks.calculate_gamma, options_gex.calculate_gamma)
        self.assertIs(fetch_stocks.calculate_delta, options_gex.calculate_delta)
        self.assertIs(fetch_stocks._default_gex_profile, options_gex._default_gex_profile)
        inv = [{"K": 100.0, "T": 0.25, "sigma": 0.30, "oi": 200.0, "type": "call"}]
        self.assertEqual(
            fetch_stocks._compute_gex_profile_from_inventory("SPY", 100.0, inv, {100.0: 200.0}, 1_000_000),
            options_gex._compute_gex_profile_from_inventory("SPY", 100.0, inv, {100.0: 200.0}, 1_000_000),
        )
        self.assertGreater(options_gex.calculate_gamma(100.0, 100.0, 0.25, 0.04, 0.30), 0.0)
        self.assertGreater(options_gex.calculate_delta(100.0, 100.0, 0.25, 0.04, 0.30, "call"), 0.5)
        self.assertLess(options_gex.calculate_delta(100.0, 100.0, 0.25, 0.04, 0.30, "put"), 0.0)


if __name__ == "__main__":
    unittest.main()
