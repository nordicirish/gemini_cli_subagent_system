"""Opening the Quant Terminal from the dashboard. No real process or network is used."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import chart_terminal as ct
import web_server


class TestChartTerminal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "scripts").mkdir()
        (self.dir / "scripts" / "launch.js").write_text("", encoding="utf-8")
        for target in (patch.object(ct, "TERMINAL_DIR", self.dir), patch.object(ct.shutil, "which", return_value="node")):
            target.start()
            self.addCleanup(target.stop)

    def _health(self, **health):
        return patch.object(ct.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(health).encode()))

    def test_running_copy_is_reused(self):
        with self._health(app="quant-terminal", root=str(self.dir)), patch.object(ct.subprocess, "run") as run:
            self.assertEqual(ct.ensure_running(), "http://localhost:3777")
        run.assert_not_called()

    def test_starts_it_when_port_is_free_or_held_by_something_else(self):
        started = SimpleNamespace(returncode=0, stdout="Quant Terminal is running at http://localhost:3778\n")
        for probe in (
            patch.object(ct.urllib.request, "urlopen", side_effect=OSError),
            self._health(app="quant-terminal", root="C:/another/copy"),
            self._health(other="app"),
        ):
            with probe, patch.object(ct.subprocess, "run", return_value=started) as run:
                self.assertEqual(ct.ensure_running(), "http://localhost:3778")
            self.assertIn("--no-open", run.call_args.args[0])

    def test_failures_are_reported(self):
        with patch.object(ct.urllib.request, "urlopen", side_effect=OSError):
            for outcome in (
                {"return_value": SimpleNamespace(returncode=1, stdout="")},
                {"side_effect": subprocess.TimeoutExpired("node", 60)},
            ):
                with patch.object(ct.subprocess, "run", **outcome), self.assertRaises(ct.ChartTerminalError):
                    ct.ensure_running()
            (self.dir / "scripts" / "launch.js").unlink()
            with self.assertRaisesRegex(ct.ChartTerminalError, "not found"):
                ct.ensure_running()

    def test_holdings_for_charts(self):
        positions = [
            {"ticker": "AKAM", "shares": 71, "wac_usd": None, "valuation": {"cost_basis_usd": 7134.46}},
            {"ticker": "BRK-B", "shares": 2, "valuation": None},
            {"ticker": "SOLD", "shares": 0, "valuation": {"cost_basis_usd": 5}},
        ]
        rows = ct.holdings_for_charts(positions, [{"ticker": "AKAM", "effective_stop_price": 97.71}])
        self.assertEqual(rows, [
            {"symbol": "US:AKAM", "shares": Decimal("71"), "break_even_usd": Decimal("100.4854"), "stop_usd": Decimal("97.71")},
            {"symbol": "BRK-B", "shares": Decimal("2"), "break_even_usd": None, "stop_usd": None},
        ])

    def test_endpoint(self):
        with patch.object(web_server.chart_terminal, "ensure_running", return_value="http://localhost:3777"):
            self.assertEqual(web_server.open_chart_terminal(), {"url": "http://localhost:3777"})
        with patch.object(web_server.chart_terminal, "ensure_running", side_effect=web_server.chart_terminal.ChartTerminalError("nope")):
            res = web_server.open_chart_terminal()
        self.assertEqual((res.status_code, json.loads(res.body)["detail"]), (503, "nope"))


if __name__ == "__main__":
    unittest.main()
