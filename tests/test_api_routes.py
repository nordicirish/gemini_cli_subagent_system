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


if __name__ == "__main__":
    unittest.main()
