"""
Dashboard script integration: tests/js/dashboard_load.test.js loads static/index.html with
portfolio.js, research_digest.js, app.js, sector_rotation.js and modern_ui.js as real classic
scripts in jsdom (mocked API) and checks they load cleanly together, the portfolio panel,
research digest module, and sector rotation monitor each have a single implementation, and the
chat controller holds no portfolio code.
Requires `npm install`; skipped with a hint otherwise.
"""

import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class TestDashboardScripts(unittest.TestCase):
    def test_script_order_in_index(self):
        with open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8") as f:
            html = f.read()
        order = re.findall(
            r'<script src="(portfolio|alerts_monitor|positions_analytics|execution_ticket|stock_inspector|watchlist_scout|macro_analytics|action_brief|research_digest|market_table|app|sector_rotation|modern_ui)\.js\?v=',
            html,
        )
        self.assertEqual(
            order,
            [
                "portfolio",
                "alerts_monitor",
                "positions_analytics",
                "execution_ticket",
                "stock_inspector",
                "watchlist_scout",
                "macro_analytics",
                "action_brief",
                "research_digest",
                "market_table",
                "app",
                "sector_rotation",
                "modern_ui",
            ],
        )

    def test_market_table_module_extracted(self):
        self._assert_module_extracted(
            "market_table.js",
            "MarketTable",
            (
                "function _applyTableView(",
                "function _applyTableDensity(",
                "function _initRowDragging(",
                "function _initTableToolbarAndShortcuts(",
                "function _displayGexFor(",
                "function _plainSignalFor(",
                "function _renderSnapshotTimestamp(",
                "function _priceFreshnessMeta(",
                "function renderTable(",
                "function _writeTableBody(",
            ),
        )

    def test_watchlist_scout_module_extracted(self):
        self._assert_module_extracted(
            "watchlist_scout.js",
            "WatchlistScout",
            (
                "function fetchWatchlist(",
                "function renderWatchlist(",
                "function addToWatchlist(",
                "function deleteFromWatchlist(",
                "function saveWatchlist(",
                "function fetchScoutCategories(",
                "function renderScoutCategories(",
                "function toggleScoutCategory(",
                "function saveScoutCategories(",
                "function fetchScoutConfig(",
                "function saveScoutConfig(",
                "function runScout(",
            ),
        )

    def test_macro_analytics_module_extracted(self):
        self._assert_module_extracted(
            "macro_analytics.js",
            "MacroAnalytics",
            (
                "function updateVolatilityRegimePill(",
                "function updateMacroCalendarPill(",
                "function updateBondStressPill(",
                "function refreshBondStressPill(",
                "function prefetchSecDilutionBadges(",
                "function refreshQuantAnalyticsLive(",
                "function fetchAnalyticsAndBacktest(",
                "function _renderAnalyticsErrorState(",
            ),
        )

    def test_action_brief_module_extracted(self):
        self._assert_module_extracted(
            "action_brief.js",
            "ActionBrief",
            (
                "function _briefActionClick(",
                "function renderActionBrief(",
                "function showStockIdeas(",
            ),
        )

    def _assert_module_extracted(self, filename, namespace, functions):
        mod_path = os.path.join(ROOT, "static", filename)
        app_path = os.path.join(ROOT, "static", "app.js")
        self.assertTrue(os.path.isfile(mod_path), f"static/{filename} must exist")
        with open(mod_path, encoding="utf-8") as f:
            mod_src = f.read()
        with open(app_path, encoding="utf-8") as f:
            app_src = f.read()
        for fn in functions:
            self.assertIn(fn, mod_src, f"{fn} missing from static/{filename}")
            self.assertNotIn(fn, app_src, f"{fn} should not remain in static/app.js")
        self.assertIn(f"window.{namespace} = Object.freeze(", mod_src)

    def test_alerts_monitor_module_extracted(self):
        self._assert_module_extracted(
            "alerts_monitor.js",
            "AlertsMonitor",
            (
                "function renderNewsMonitorStatus(",
                "function saveNewsMonitorConfig(",
                "function runNewsMonitorNow(",
                "function renderAlertRules(",
                "function renderSentinelStatus(",
                "function fetchAlertsAndSentinel(",
                "function addManualAlertRule(",
                "function ackAlertEvent(",
                "function renderAlertTicker(",
                "function saveSentinelConfig(",
                "function runSentinelNow(",
            ),
        )

    def test_positions_analytics_module_extracted(self):
        self._assert_module_extracted(
            "positions_analytics.js",
            "PositionsAnalytics",
            (
                "function refreshCommandStripTotals(",
                "function renderPortfolioCommandStrip(",
                "function cyclePositionsSort(",
                "function renderPositionsTable(",
                "function renderQuantAnalyticsPanel(",
            ),
        )

    def test_execution_ticket_module_extracted(self):
        self._assert_module_extracted(
            "execution_ticket.js",
            "ExecutionTicket",
            (
                "function copyExecutionOrderText(",
                "function armQuickTriggerFromPlan(",
                "function closeExecutionPlanModal(",
                "function openExecutionPlanModal(",
            ),
        )

    def test_stock_inspector_module_extracted(self):
        self._assert_module_extracted(
            "stock_inspector.js",
            "StockInspector",
            (
                "function _renderChartInspector(",
                "function _rhythmInspectorHtml(",
                "function _filingRiskInspectorHtml(",
                "function _filingRiskDismissAction(",
                "function openStockDetails(",
                "function closeStockDetails(",
            ),
        )

    def test_research_digest_module_extracted(self):
        rd_path = os.path.join(ROOT, "static", "research_digest.js")
        app_path = os.path.join(ROOT, "static", "app.js")
        self.assertTrue(os.path.isfile(rd_path), "static/research_digest.js must exist")
        with open(rd_path, encoding="utf-8") as f:
            rd_src = f.read()
        with open(app_path, encoding="utf-8") as f:
            app_src = f.read()
        for fn in (
            "function fetchNewsDigest(",
            "function renderNewsDigestMeta(",
            "function renderUniverseCatalysts(",
            "function fetchQuantScoutCandidates(",
            "function renderScoutRankingsModal(",
            "function openScoutRankingsModal(",
            "function promoteQuantScoutTicker(",
            "function renderColabProgressAndSetup(",
            "function fetchColabMcpStatus(",
            "function renderWalkForwardCard(",
            "function renderWalkForwardMeta(",
            "function renderRegimeHmmCard(",
            "function renderTailRiskCard(",
            "function launchColabJob(",
            "function launchAllColabJobs(",
        ):
            self.assertIn(fn, rd_src, f"{fn} missing from static/research_digest.js")
            self.assertNotIn(fn, app_src, f"{fn} should not remain in static/app.js")
        self.assertIn("window.ResearchDigest = Object.freeze(", rd_src)

    def test_sector_rotation_module_extracted(self):
        rot_path = os.path.join(ROOT, "static", "sector_rotation.js")
        app_path = os.path.join(ROOT, "static", "app.js")
        self.assertTrue(os.path.isfile(rot_path), "static/sector_rotation.js must exist")
        with open(rot_path, encoding="utf-8") as f:
            rot_src = f.read()
        with open(app_path, encoding="utf-8") as f:
            app_src = f.read()
        for fn in (
            "function renderSectorRotationPanel(",
            "function renderSectorRotationMap(",
            "function renderSectorRotationTuningDrawer(",
            "function updateSectorRotationPill(",
            "function fetchSectorRotation(",
            "function openSectorRotationView(",
        ):
            self.assertIn(fn, rot_src, f"{fn} missing from static/sector_rotation.js")
            self.assertNotIn(fn, app_src, f"{fn} should not remain in static/app.js")
        self.assertIn("window.SectorRotation = Object.freeze(", rot_src)

    def test_dashboard_loads_in_jsdom(self):
        node_bin = shutil.which("node")
        if node_bin is None:
            self.skipTest("node not found on PATH")
        if not os.path.isdir(os.path.join(ROOT, "node_modules", "jsdom")):
            self.skipTest("JS test dependencies not installed; run `npm install` in the repo root")
        proc = subprocess.run(
            [node_bin, os.path.join(ROOT, "tests", "js", "dashboard_load.test.js")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(proc.returncode, 0, f"Dashboard load checks failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("ALL PASSED", proc.stdout)


if __name__ == "__main__":
    unittest.main()
