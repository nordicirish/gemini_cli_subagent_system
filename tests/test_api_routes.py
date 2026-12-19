"""
Route-table regression tests: every (method, path) is registered exactly once on the shared
FastAPI app (fetch_stocks.py + web_server.py), legacy duplicate routes stay removed, and the
canonical watchlist write fails with a real HTTP error status.
"""

import collections
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import web_server
from fastapi.testclient import TestClient

ORIGIN = {"Origin": "http://127.0.0.1:8000"}
REMOVED_LEGACY = [
    ("GET", "/api/get_basket"),
    ("POST", "/api/save_basket"),
    ("GET", "/api/get_watch_list"),
    ("POST", "/api/save_watch_list"),
]


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


def _registrations():
    seen = collections.defaultdict(list)
    for route in web_server.app.routes:
        endpoint = getattr(route, "endpoint", None)
        for method in getattr(route, "methods", None) or ():
            if method != "HEAD" and endpoint is not None:
                seen[(method, route.path)].append(f"{endpoint.__module__}.{endpoint.__name__}")
    return seen


class TestRouteTable(unittest.TestCase):
    def test_no_method_path_registered_twice(self):
        dups = {k: v for k, v in _registrations().items() if len(v) > 1}
        self.assertEqual(dups, {}, f"Duplicate route registrations: {dups}")

    def test_legacy_duplicate_routes_removed(self):
        regs = _registrations()
        for key in REMOVED_LEGACY:
            self.assertNotIn(key, regs, f"{key} should stay removed (use /api/basket or /api/watchlist)")

    def test_canonical_routes_present(self):
        regs = _registrations()
        for key in [("GET", "/api/basket"), ("POST", "/api/basket"), ("GET", "/api/watchlist"),
                    ("POST", "/api/watchlist"), ("GET", "/api/tickers"), ("GET", "/api/get_settings")]:
            self.assertIn(key, regs)
        self.assertEqual(regs[("GET", "/api/tickers")], ["fetch_stocks.get_tickers"])


class TestWatchlistWriteErrors(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(web_server.app, headers=_gem_session_headers())

    def test_persistence_failure_returns_503_not_200(self):
        service = MagicMock()
        service.save_watchlist.side_effect = RuntimeError("disk full api_key=AIzaSyD-secret12345")
        with (
            patch("web_server.get_persistence_service", return_value=service),
            patch("web_server.check_invalid_tickers", return_value=[]),
        ):
            res = self.client.post("/api/watchlist", json=["NVDA"], headers=ORIGIN)
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json(), {"status": "error", "detail": "Failed to persist watchlist"})

    def test_invalid_ticker_returns_400(self):
        with patch("web_server.check_invalid_tickers", return_value=["ZZZZQ"]):
            res = self.client.post("/api/watchlist", json=["ZZZZQ"], headers=ORIGIN)
        self.assertEqual(res.status_code, 400)
        self.assertIn("ZZZZQ", res.json()["detail"])


class TestLocalSessionSecurity(unittest.TestCase):
    """Regression checks for C3: per-process session token, fetch-site check, and role gating."""

    def test_mutating_routes_reject_missing_and_wrong_session_token(self):
        import fetch_stocks

        unauth = TestClient(web_server.app)
        wrong = TestClient(web_server.app, headers={fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: "wrong-token"})
        for path, body in (
            ("/api/clear_decision_log", {}),
            ("/api/watchlist", ["NVDA"]),
            ("/api/basket", {"portfolio": [], "unallocated_cash_eur": "0"}),
            ("/api/proposals/prop-1/apply", {}),
        ):
            self.assertEqual(unauth.post(path, json=body).status_code, 403, f"unauth {path}")
            self.assertEqual(wrong.post(path, json=body).status_code, 403, f"wrong token {path}")

    def test_cross_site_fetch_rejected_even_with_valid_token(self):
        client = TestClient(web_server.app, headers=_gem_session_headers())
        res = client.post("/api/clear_decision_log", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(res.status_code, 403)

    def test_html_pages_inject_session_token_with_no_store(self):
        import fetch_stocks

        client = TestClient(web_server.app)
        token = fetch_stocks.get_local_session_token()
        for path in ("/", "/index.html", "/open_charts.html"):
            res = client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertEqual(res.headers.get("cache-control"), "no-store", path)
            self.assertIn(f'<meta name="gem-session-token" content="{token}">', res.text, path)

    def test_agent_caller_cannot_escalate_to_owner_on_apply_proposal(self):
        from tool_registry import execution_role_context

        client = TestClient(web_server.app, headers=_gem_session_headers())
        with execution_role_context("Python Engineer"):
            res = client.post("/api/proposals/prop-nope/apply")
        self.assertEqual(res.status_code, 403)
        self.assertIn("Agent callers", res.json()["detail"])

    def test_get_routes_run_under_read_only_http_role(self):
        from tool_registry import READ_ONLY_HTTP_ROLE, get_active_caller_role

        captured = []

        @web_server.app.get("/api/_test_role_probe_noop")
        def _probe():
            captured.append(get_active_caller_role())
            return {"ok": True}

        try:
            client = TestClient(web_server.app)
            res = client.get("/api/_test_role_probe_noop")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(captured, [READ_ONLY_HTTP_ROLE])
        finally:
            web_server.app.router.routes = [
                r for r in web_server.app.router.routes if getattr(r, "path", None) != "/api/_test_role_probe_noop"
            ]


class TestBatch2SafetyRegressions(unittest.TestCase):
    def test_safe_yf_get_records_429_without_fallback_retry(self):
        import fetch_stocks

        resp_429 = MagicMock(status_code=429)
        mock_throttle = MagicMock()
        mock_throttle.cooling_down.return_value = False
        with (
            patch.object(fetch_stocks, "YAHOO_THROTTLE", mock_throttle),
            patch.object(fetch_stocks.yf_data, "get", return_value=resp_429) as yf_get,
            patch.object(fetch_stocks.session, "get") as sess_get,
        ):
            out = fetch_stocks.safe_yf_get("https://query1.finance.yahoo.com/v8/finance/chart/SPY", timeout=2)
        self.assertEqual(out.status_code, 429)
        yf_get.assert_called_once()
        sess_get.assert_not_called()
        mock_throttle.record_rate_limited.assert_called_once()

    def test_scout_config_rejects_bool_and_preserves_existing_keys(self):
        import json
        import tempfile
        import fetch_stocks

        client = TestClient(web_server.app, headers=_gem_session_headers())
        self.assertEqual(client.post("/api/scout_config", json={"scout_limit": True}).status_code, 422)
        self.assertEqual(client.post("/api/scout_config", json={"scout_max_rsi": "abc"}).status_code, 422)
        self.assertEqual(client.post("/api/scout_config", json=["bad"]).status_code, 422)

        with tempfile.TemporaryDirectory() as tmp:
            ctx_dir = os.path.join(tmp, "context")
            os.makedirs(ctx_dir, exist_ok=True)
            cfg_path = os.path.join(ctx_dir, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump({"GEMINI_API_KEY": "preserve-me", "SCOUT_LIMIT": 2, "SCOUT_MAX_RSI": 75}, fh)
            orig_limit, orig_rsi = fetch_stocks.SCOUT_LIMIT, fetch_stocks.SCOUT_MAX_RSI
            orig_cfg = dict(fetch_stocks.config)
            try:
                with patch.object(fetch_stocks, "BASE_DIR", tmp):
                    res = client.post("/api/scout_config", json={"scout_limit": 4, "scout_max_rsi": 65})
                self.assertEqual(res.status_code, 200)
                with open(cfg_path, "r", encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.assertEqual(saved["GEMINI_API_KEY"], "preserve-me")
                self.assertEqual(saved["SCOUT_LIMIT"], 4)
                self.assertEqual(saved["SCOUT_MAX_RSI"], 65)
            finally:
                fetch_stocks.SCOUT_LIMIT = orig_limit
                fetch_stocks.SCOUT_MAX_RSI = orig_rsi
                fetch_stocks.config = orig_cfg


class TestBatch3And4Regressions(unittest.TestCase):
    def test_watchlist_rejects_malformed_and_non_list_payloads_with_422(self):
        client = TestClient(web_server.app, headers=_gem_session_headers())
        service = MagicMock()
        with patch("web_server.get_persistence_service", return_value=service):
            self.assertEqual(client.post("/api/watchlist", content=b"{bad", headers={"Content-Type": "application/json"}).status_code, 422)
            self.assertEqual(client.post("/api/watchlist", json="AAPL").status_code, 422)
            self.assertEqual(client.post("/api/watchlist", json=123).status_code, 422)
            self.assertEqual(client.post("/api/watchlist", json={"watchlist": "AAPL"}).status_code, 422)
        service.save_watchlist.assert_not_called()

    def test_ai_scout_and_sentinel_config_validate_inputs(self):
        client = TestClient(web_server.app, headers=_gem_session_headers())
        self.assertEqual(client.post("/api/ai_scout", json={"limit": True}).status_code, 422)
        self.assertEqual(client.post("/api/ai_scout", json={"max_rsi": "nope"}).status_code, 422)
        self.assertEqual(client.post("/api/ai_scout", json=["bad"]).status_code, 422)
        self.assertEqual(client.post("/api/alert_sentinel/config", json=["bad"]).status_code, 422)

    def test_macro_endpoint_blocks_agent_callers(self):
        from tool_registry import execution_role_context

        client = TestClient(web_server.app, headers=_gem_session_headers())
        with execution_role_context("Python Engineer"):
            res = client.post("/api/macro", json={"macro": ["^VIX", "SPY"]})
        self.assertEqual(res.status_code, 403)

    def test_backtester_action_extraction_uses_word_boundaries(self):
        from decision_backtester import _extract_action_from_entry

        self.assertEqual(_extract_action_from_entry({"action_proposed": "THRESHOLD WATCH"}), "HOLD")
        self.assertEqual(_extract_action_from_entry({"action_proposed": "BUYBACK CHECK"}), "HOLD")
        self.assertEqual(_extract_action_from_entry({"action_proposed": "TRIM POSITION"}), "TRIM")
        self.assertEqual(_extract_action_from_entry({"action_proposed": "BUY ON DIP"}), "BUY")

    def test_portfolio_risk_handles_zero_variance_without_nan(self):
        import pandas as pd
        from portfolio_risk import compute_portfolio_risk

        dates = pd.date_range("2026-01-01", periods=60, freq="B", tz="UTC")
        # Perfectly negatively correlated moves with equal weights -> zero portfolio variance
        a_prices = [100.0 * (1.01 if i % 2 == 0 else 0.99) for i in range(60)]
        b_prices = [100.0 * (0.99 if i % 2 == 0 else 1.01) for i in range(60)]
        # Make exact opposite returns
        a_ret = [0.01 if i % 2 == 0 else -0.01 for i in range(59)]
        b_ret = [-r for r in a_ret]
        a, b = [100.0], [100.0]
        for ra, rb in zip(a_ret, b_ret):
            a.append(a[-1] * (1.0 + ra))
            b.append(b[-1] * (1.0 + rb))
        hist = {
            "AAA": pd.DataFrame({"Close": a}, index=dates),
            "BBB": pd.DataFrame({"Close": b}, index=dates),
        }
        positions = [
            {"ticker": "AAA", "valuation": {"market_value_usd": "1000"}},
            {"ticker": "BBB", "valuation": {"market_value_usd": "1000"}},
        ]
        res = compute_portfolio_risk(positions, hist)
        self.assertFalse(res["available"])


if __name__ == "__main__":
    unittest.main()
