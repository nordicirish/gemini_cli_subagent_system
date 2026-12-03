"""Borrow fee recorder: one complete list per trading day, never a partial or old one."""

import gzip
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import borrow_fees as bf

NOW = datetime(2026, 12, 3, 9, 30, tzinfo=ZoneInfo("America/New_York"))


def listing(day="2026.12.03", count=None):
    syms = [a + b + c for a in "ABCDEFGHIJ" for b in "ABCDEFGHIJ" for c in "ABCDEFGHIJKL"]
    rows = [f"{s}|USD|NAME|1|ISIN|3.2|0.6673|200000|FIGI|" for s in syms] + ["049323AB4|USD|A BOND|1|ISIN|3.6|0.25|300000|FIGI|"]
    return "\r\n".join([f"#BOF|{day}|09:29:01", "#SYM|CUR|NAME|CON|ISIN|REBATERATE|FEERATE|AVAILABLE|FIGI|", *rows,
                        f"#EOF|{len(rows) if count is None else count}"]) + "\r\n"


class TestBorrowFees(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = patch.object(bf, "FOLDER", os.path.join(tmp.name, "fees"))
        folder.start()
        self.addCleanup(folder.stop)

    def test_saves_stocks_once_per_day(self):
        self.assertTrue(bf.record(NOW, listing))
        self.assertFalse(bf.record(NOW, lambda: self.fail("must not download twice")))
        with gzip.open(os.path.join(bf.FOLDER, "2026-12-03.csv.gz"), "rt", encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "# 2026-12-03 09:29:01 New York")
        self.assertEqual(lines[2], "AAA,0.6673,200000")
        self.assertEqual(len(lines), 1202)  # the bond is left out

    def test_incomplete_or_old_list_is_not_saved(self):
        for bad in (listing(count=5), listing(day="2026.12.02"), ""):
            with self.assertRaises(ValueError):
                bf.record(NOW, lambda: bad)
        self.assertFalse(os.path.exists(bf.FOLDER))

    def test_latest_fee(self):
        bf.record(NOW, listing)
        self.assertEqual(bf.latest("AAA", NOW.date()), {"fee_pct": 0.6673, "day": "2026-12-03"})
        self.assertIsNone(bf.latest("ZZZ", NOW.date()))
        self.assertIsNone(bf.latest("AAA", NOW.replace(day=20).date()))  # too old

    def test_waits_for_the_trading_day(self):
        for when in (NOW.replace(hour=8), NOW.replace(day=5)):
            self.assertFalse(bf.record(when, lambda: self.fail("must not download")))


if __name__ == "__main__":
    unittest.main()
