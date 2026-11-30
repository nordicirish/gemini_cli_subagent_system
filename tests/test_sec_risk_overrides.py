"""
Owner dismissals of out-of-context SEC filing-risk flags (`python/sec_risk_overrides.py`):
- dismiss/restore round-trip with atomic storage and input validation
- dismissal is pinned to the sec_nlp run it was made on (a newer run re-arms the flag)
- annotation never changes the raw dilution_risk_score and reaches the analytics bundle and Council tool
"""

from datetime import datetime, timedelta, timezone
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import analytics_engine
import colab_calibration
import sec_risk_overrides
import tools

RUN_A = "2026-11-28T12:00:00Z"
RUN_B = "2026-11-30T12:00:00Z"


def _entry(score=91.0):
    return {
        "dilution_risk_score": score,
        "catalyst_sentiment": -0.2,
        "offering_overhang_flag": True,
        "going_concern_flag": False,
        "earnings_tone_delta": 0.0,
        "filings_analyzed": 4,
        "evidence_snippets": ["[S-4] Shares issued in connection with the merger."],
    }


class TestSecRiskOverrideStore(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._td.name, "sec_risk_overrides.json")

    def tearDown(self):
        self._td.cleanup()

    def test_dismiss_and_restore_round_trip(self):
        rec = sec_risk_overrides.dismiss(" umac ", "  Acquisition   already completed ", RUN_A, path=self.path)
        self.assertEqual(rec["ticker"], "UMAC")
        self.assertEqual(rec["reason"], "Acquisition already completed")
        self.assertTrue(rec["dismissed_at_utc"].endswith("Z"))
        with open(self.path, encoding="utf-8") as fh:
            stored = json.load(fh)
        self.assertEqual(stored["dismissals"]["UMAC"]["artifact_generated_at_utc"], RUN_A)
        self.assertEqual([n for n in os.listdir(self._td.name) if n.endswith(".tmp")], [])

        self.assertTrue(sec_risk_overrides.restore("UMAC", path=self.path))
        self.assertFalse(sec_risk_overrides.restore("UMAC", path=self.path))
        self.assertEqual(sec_risk_overrides.load_overrides(self.path), {})

    def test_rejects_missing_reason_bad_ticker_and_missing_run(self):
        with self.assertRaises(ValueError):
            sec_risk_overrides.dismiss("UMAC", "   ", RUN_A, path=self.path)
        with self.assertRaises(ValueError):
            sec_risk_overrides.dismiss("UMAC", "x" * (sec_risk_overrides.MAX_REASON_CHARS + 1), RUN_A, path=self.path)
        with self.assertRaises(ValueError):
            sec_risk_overrides.dismiss("../etc", "reason", RUN_A, path=self.path)
        with self.assertRaises(ValueError):
            sec_risk_overrides.dismiss("UMAC", "reason", "", path=self.path)
        self.assertFalse(os.path.exists(self.path))

    def test_corrupt_store_reads_as_empty(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(sec_risk_overrides.load_overrides(self.path), {})

    def test_annotation_keeps_raw_score_and_expires_on_newer_run(self):
        sec_risk_overrides.dismiss("UMAC", "Acquisition already completed", RUN_A, path=self.path)
        tickers = {"UMAC": _entry(), "DFTX": _entry(10.0)}

        same_run = sec_risk_overrides.annotate_sec_nlp_tickers(tickers, RUN_A, path=self.path)
        self.assertEqual(same_run["UMAC"]["dilution_risk_score"], 91.0)
        self.assertEqual(same_run["UMAC"]["owner_dismissal"]["reason"], "Acquisition already completed")
        self.assertNotIn("owner_dismissal", same_run["DFTX"])
        self.assertNotIn("owner_dismissal", tickers["UMAC"], "input must not be mutated")

        newer_run = sec_risk_overrides.annotate_sec_nlp_tickers(tickers, RUN_B, path=self.path)
        self.assertNotIn("owner_dismissal", newer_run["UMAC"])


class TestSecRiskOverrideIntegration(unittest.TestCase):
    def test_analytics_bundle_and_council_tool_carry_the_dismissal(self):
        with tempfile.TemporaryDirectory() as td:
            gen_utc = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            colab_calibration.import_colab_artifact(
                "sec_nlp",
                {
                    "schema_version": "2.0",
                    "generated_at_utc": gen_utc,
                    "source": "google_colab_mcp",
                    "model_used": "ProsusAI/finbert",
                    "tickers": {"UMAC": _entry()},
                },
                cache_dir=td,
            )
            overrides_path = os.path.join(td, "sec_risk_overrides.json")
            sec_risk_overrides.dismiss("UMAC", "Acquisition already completed", gen_utc, path=overrides_path)

            orig_load = colab_calibration.load_colab_artifact
            orig_status = colab_calibration.get_artifact_status
            with patch.object(sec_risk_overrides, "DEFAULT_OVERRIDES_PATH", overrides_path), \
                 patch.object(analytics_engine, "load_colab_artifact", side_effect=lambda at: orig_load(at, cache_dir=td)), \
                 patch.object(analytics_engine, "get_artifact_status", side_effect=lambda at: orig_status(at, cache_dir=td)):
                bundle = analytics_engine.AnalyticsEngine().evaluate({"tickers": []}, ssot={"mutable_state": {}})
                council = json.loads(tools.read_colab_quant_signals("sec_nlp", "UMAC", cache_dir=td))

            entry = bundle["colab_sec_nlp"]["tickers"]["UMAC"]
            self.assertEqual(entry["dilution_risk_score"], 91.0)
            self.assertEqual(entry["owner_dismissal"]["reason"], "Acquisition already completed")

            c_entry = council["artifacts"]["sec_nlp"]["data"]["tickers"]["UMAC"]
            self.assertEqual(c_entry["dilution_risk_score"], 91.0)
            self.assertIn("Owner dismissed", c_entry["owner_dismissal"]["note"])

            # The cached artifact itself is never rewritten by a dismissal.
            self.assertNotIn("owner_dismissal", orig_load("sec_nlp", cache_dir=td)["tickers"]["UMAC"])


if __name__ == "__main__":
    unittest.main()
