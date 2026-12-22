import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_DIR = os.path.join(ROOT_DIR, "python")
if PY_DIR not in sys.path:
    sys.path.insert(0, PY_DIR)

import agent_framework
from agent_framework import (
    AgentFramework,
    build_snapshot_fingerprint,
    build_subagent_prehydration_json,
    reset_active_council_context,
    set_active_council_context,
)
import agent_factory


def _make_stub_framework():
    fw = AgentFramework.__new__(AgentFramework)
    fw._local_config = {}
    fw.log_callback = None
    fw.agents = {}
    fw._usage_lock = agent_framework.threading.Lock()
    fw.session_cost = 0.0
    fw.reset_turn_usage()
    fw._subagent_cache_lock = agent_framework.threading.Lock()
    fw._subagent_cache = {}
    fw.backend = "antigravity"
    fw.antigravity_runner = SimpleNamespace(is_available=True, agy_path="agy")
    fw.cancel_check = lambda: False
    fw.log = lambda _msg: None
    return fw


class TestCouncilSpeedups(unittest.TestCase):
    def test_snapshot_fingerprint_buckets_small_ticks_and_invalidates_on_moves_or_ssot(self):
        tickers_base = [{"ticker": "AAPL", "price": 200.00}]
        tickers_tiny = [{"ticker": "AAPL", "price": 200.10}]  # 0.05% jitter -> same 0.5% bin
        tickers_move = [{"ticker": "AAPL", "price": 203.00}]  # 1.5% move -> new bin
        ssot_a = {"cash": "1000", "currency": "EUR", "watchlist": ["AAPL"], "positions": []}
        ssot_b = {"cash": "500", "currency": "EUR", "watchlist": ["AAPL"], "positions": [{"ticker": "AAPL", "shares": "2", "avg_cost": "200"}]}

        fp_base = build_snapshot_fingerprint(tickers_base, ssot_a, "OPEN")
        fp_tiny = build_snapshot_fingerprint(tickers_tiny, ssot_a, "OPEN")
        fp_move = build_snapshot_fingerprint(tickers_move, ssot_a, "OPEN")
        fp_ssot = build_snapshot_fingerprint(tickers_base, ssot_b, "OPEN")
        fp_status = build_snapshot_fingerprint(tickers_base, ssot_a, "CLOSED")

        self.assertEqual(fp_base, fp_tiny)
        self.assertNotEqual(fp_base, fp_move)
        self.assertNotEqual(fp_base, fp_ssot)
        self.assertNotEqual(fp_base, fp_status)

    def test_prehydration_json_compact_and_respects_budget(self):
        tickers = [{"ticker": "NVDA", "price": 120.5, "rsi": 58.2, "unused_blob": "x" * 500}]
        ssot = {"cash": "1000", "positions": []}
        raw = build_subagent_prehydration_json(tickers, ssot, "OPEN", fx_snapshot={"eurusd": 1.1})
        parsed = json.loads(raw)
        self.assertEqual(parsed["market_status"], "OPEN")
        self.assertEqual(parsed["tickers"][0]["ticker"], "NVDA")
        self.assertNotIn("unused_blob", parsed["tickers"][0])

        huge_sec = {"NVDA": "F" * (agent_framework.SUBAGENT_PREHYDRATE_MAX_BYTES + 1000)}
        bounded = build_subagent_prehydration_json(tickers, ssot, "OPEN", sec_filings=huge_sec)
        self.assertNotIn("cached_sec_filings", json.loads(bounded))

    def test_prehydration_and_ttl_cache_for_readonly_subagent(self):
        fw = _make_stub_framework()
        calls = []

        def fake_generate(prompt, instruction, mode, tools=None, timeout=None, model_name=None, runner=None):
            calls.append({"prompt": prompt, "mode": mode})
            return SimpleNamespace(text=f"analysis #{len(calls)}")

        fw.generate_response_with_fallback = fake_generate
        subagent = fw.create_agent_tool(
            name="Macro Sentinel",
            file_path="engine_instructions/macro_sentinel.md",
            mode="FAST",
            agent_tools=None,
        )

        snapshot_json = json.dumps({"market_status": "OPEN", "tickers": [{"ticker": "SPY", "price": 500.0}]})
        token = set_active_council_context({
            "snapshot_fingerprint": "fp_v1",
            "market_snapshot_json": snapshot_json,
            "council_mode": "full",
        })
        try:
            r1 = subagent("Check macro regime")
            r2 = subagent("Check macro regime")
            self.assertEqual(r1, "analysis #1")
            self.assertEqual(r2, "analysis #1")
            self.assertEqual(len(calls), 1)
            self.assertIn("[PREHYDRATED_CONTEXT", calls[0]["prompt"])
            self.assertEqual(calls[0]["mode"], "FAST")
        finally:
            reset_active_council_context(token)

        # Fingerprint change invalidates cache
        token2 = set_active_council_context({
            "snapshot_fingerprint": "fp_v2",
            "market_snapshot_json": snapshot_json,
            "council_mode": "full",
        })
        try:
            r3 = subagent("Check macro regime")
            self.assertEqual(r3, "analysis #2")
            self.assertEqual(len(calls), 2)
        finally:
            reset_active_council_context(token2)

        # Explicit clear evicts cache
        evicted = fw.clear_subagent_cache()
        self.assertEqual(evicted, 2)

    def test_error_and_mutating_subagent_not_cached(self):
        fw = _make_stub_framework()
        calls = []

        def fake_generate(prompt, instruction, mode, tools=None, timeout=None, model_name=None, runner=None):
            calls.append(mode)
            return SimpleNamespace(text="Error: transient failure")

        fw.generate_response_with_fallback = fake_generate
        macro = fw.create_agent_tool("Macro Sentinel", "engine_instructions/macro_sentinel.md", mode="FAST")
        ctx_engine = fw.create_agent_tool("Context Engine", "engine_instructions/context_engine.md", mode="GEMMA")

        token = set_active_council_context({
            "snapshot_fingerprint": "fp_err",
            "market_snapshot_json": "",
            "council_mode": "full",
        })
        try:
            macro("check")
            macro("check")
            self.assertEqual(len(calls), 2)  # Error response not cached

            fw.generate_response_with_fallback = lambda *a, **kw: (calls.append("ctx") or SimpleNamespace(text="ok"))
            ctx_engine("update")
            ctx_engine("update")
            self.assertEqual(calls.count("ctx"), 2)  # Non-read-only role never cached
        finally:
            reset_active_council_context(token)

    def test_parallel_batch_propagates_council_context_and_quick_mode_overrides_tier(self):
        fw = _make_stub_framework()
        seen_modes = []

        def fake_generate(prompt, instruction, mode, tools=None, timeout=None, model_name=None, runner=None):
            seen_modes.append(mode)
            return SimpleNamespace(text=f"mode={mode}")

        fw.generate_response_with_fallback = fake_generate
        red_team = fw.create_agent_tool("Red Team Pessimist", "engine_instructions/red_team_gem.md", mode="THINKING")

        import functools
        token = set_active_council_context({
            "snapshot_fingerprint": "fp_quick",
            "market_snapshot_json": '{"market_status":"OPEN","tickers":[]}',
            "council_mode": "quick",
        })
        try:
            res = fw.execute_ephemeral_batch(
                {"red_team_pessimist": functools.partial(red_team, "stress test")}
            )
            self.assertEqual(res["red_team_pessimist"], "mode=FAST")
            self.assertEqual(seen_modes, ["FAST"])
        finally:
            reset_active_council_context(token)

    def test_agent_factory_model_tiering(self):
        fw = _make_stub_framework()
        recorded_modes = {}
        orig_create = fw.create_agent_tool

        def spy_create(name, file_path, mode="PRO", agent_tools=None):
            recorded_modes[name] = mode
            return orig_create(name, file_path, mode=mode, agent_tools=agent_tools)

        fw.create_agent_tool = spy_create
        agent_factory.build_agent_runtime(fw)

        for fast_role in ("Macro Sentinel", "Macro Narrative Engine", "Data Analyst"):
            self.assertEqual(recorded_modes.get(fast_role), "FAST", f"{fast_role} should use FAST tier")
        for high_role in ("Research Engine", "Review Engine", "Post-Trade Review Engine"):
            self.assertEqual(recorded_modes.get(high_role), "PRO", f"{high_role} should use PRO (high) tier")
        self.assertEqual(recorded_modes.get("Bullish Advocate"), "THINKING")
        self.assertEqual(recorded_modes.get("Red Team Pessimist"), "THINKING")

    def test_quick_mode_contract_and_allowed_tools(self):
        import web_server
        req_default = web_server.ChatRequest(message="status")
        req_quick = web_server.ChatRequest(message="status", quick_mode=True)
        self.assertFalse(req_default.quick_mode)
        self.assertTrue(req_quick.quick_mode)
        self.assertIn("refresh_analytics", web_server.QUICK_MODE_ALLOWED_TOOLS)
        self.assertIn("ask_state_validation_router", web_server.QUICK_MODE_ALLOWED_TOOLS)
        self.assertNotIn("ask_council", web_server.QUICK_MODE_ALLOWED_TOOLS)
        self.assertNotIn("ask_red_team_pessimist", web_server.QUICK_MODE_ALLOWED_TOOLS)


if __name__ == "__main__":
    unittest.main()
