"""Daily target check: suggests only what holds up on unseen days; only the Owner can apply it."""

import os
import random
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import target_tuner as tt
from improvement_proposals import ImprovementProposalStore

NY = ZoneInfo("America/New_York")
DAY = date(2026, 12, 2)


class TestTargetTuner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = patch.object(tt, "SETTINGS_PATH", os.path.join(tmp.name, "targets.json"))
        settings.start()
        self.addCleanup(settings.stop)
        self.store = ImprovementProposalStore(store_path=os.path.join(tmp.name, "proposals.json"))
        rng = random.Random(7)
        self.steady = [rng.uniform(1, 5) for _ in range(200)]

    def test_good_targets_are_left_alone_and_wrong_ones_are_corrected(self):
        self.assertIsNone(tt.suggest_scale(self.steady, 1.0))
        self.assertIsNone(tt.suggest_scale(self.steady[:50], 0.6), "too few days to judge")
        found = tt.suggest_scale(self.steady, 0.6)
        self.assertIn(found["scale"], (0.9, 1.0, 1.1))

    def test_nothing_changes_until_the_owner_applies_it(self):
        tt.set_scale("UMAC", 0.6)
        run = lambda: tt.run(["UMAC"], self.store, DAY, climbs=lambda *_: self.steady)
        self.assertEqual(run(), ["UMAC"])
        self.assertEqual(run(), ["UMAC"])
        pending = self.store.list()
        self.assertEqual(len(pending), 1, "a newer suggestion replaces the old one")
        self.assertEqual(tt.get_scale("UMAC"), 0.6)
        with patch("improvement_proposals.is_agent_caller", return_value=True), self.assertRaises(PermissionError):
            self.store.apply(pending[0]["id"])
        self.store.apply(pending[0]["id"])
        self.assertEqual(tt.get_scale("UMAC"), pending[0]["scale"])
        self.assertEqual(run(), [])

    def test_a_discarded_suggestion_is_not_repeated(self):
        tt.set_scale("UMAC", 0.6)
        run = lambda: tt.run(["UMAC"], self.store, DAY, climbs=lambda *_: self.steady)
        run()
        self.store.discard(self.store.list()[0]["id"])
        self.assertEqual(run(), [])

    def test_out_of_range_changes_are_refused(self):
        with self.assertRaises(ValueError):
            tt.set_scale("UMAC", 5.0)

    def test_runs_for_the_last_finished_session(self):
        self.assertEqual(tt.last_session(datetime(2026, 12, 3, 16, 20, tzinfo=NY)), date(2026, 12, 3))
        self.assertEqual(tt.last_session(datetime(2026, 12, 3, 11, 0, tzinfo=NY)), date(2026, 12, 2))
        self.assertEqual(tt.last_session(datetime(2026, 12, 7, 9, 0, tzinfo=NY)), date(2026, 12, 4))  # Monday


if __name__ == "__main__":
    unittest.main()
