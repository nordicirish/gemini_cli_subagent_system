"""Stage 1 (Use Case 2): Local Semantic Memory over trade_lessons.json & decision_log.json."""

import builtins
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import lesson_memory  # noqa: E402
from lesson_memory import (  # noqa: E402
    MAX_RESULT_CHARS,
    FastEmbedEmbedder,
    LessonMemory,
    build_documents,
)

LESSONS = {
    "trade_lessons": [
        {"id": 1, "rule": "L-219: PRE-MARKET GAP-DOWN CONVICTION THRESHOLD - If gap > 3% and score < 0, emit a 50% trim directive prior to RTH."},
        {"id": 2, "rule": "L-230: GAMMA_WHIPLASH_LOCK - Dealer posture flip LONG_GAMMA to SHORT_GAMMA within 30 minutes forces a 15-minute COOL_DOWN_LOCK."},
        {"id": 3, "rule": "L-234: OVERHEATED NEAR HOD - When RSI > 80 and price is within 0.5% of the high of day, trim into strength instead of adding."},
    ]
}

DECISIONS = {
    "decision_log": [
        {
            "date": "2026-09-22",
            "ticker": "SESSION",
            "lesson": "### Final Council Decision\n**HOLD** — **RKLB** and **PLTR** lead momentum; liquidity reconciled at €2,359.80.",
            "outcome": "AUTO_LOGGED",
            "source": "AI_COUNCIL_AUTO",
        },
        {
            "timestamp": "2026-10-03T15:01:03",
            "trigger_context": "INTRADAY_OVERHEAT",
            "market_context": {"regime": "NORMAL", "unallocated_cash_eur": 2359.8, "portfolio_value_eur": 9999.0},
            "council_debate": {
                "bullish": "NVDA momentum intact above VWAP.",
                "red_team": "NVDA overheated with RSI 84 pinned at the high of day; trim risk elevated.",
            },
            "decisions": [
                {"ticker": "NVDA", "trade_state": "TRIM", "scrutiny_audit": "RSI 84 near HOD, trimmed 25% into strength", "price_at_eval": 182.4},
                {"ticker": "AAPL", "trade_state": "HOLD", "scrutiny_audit": "steady above VWAP"},
            ],
        },
    ]
}


class _FakeDenseEmbedder:
    """Deterministic hashing bag-of-words 'dense' embedder for exercising the vector path."""

    name = "fake:dense-64"
    model_id = "fake-dense"
    load_error = None
    available = True

    def __init__(self):
        self.embedded_texts = []

    def embed(self, texts):
        out = []
        for t in texts:
            self.embedded_texts.append(t)
            vec = [0.0] * 64
            for tok in lesson_memory.tokenize(t):
                vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % 64] += 1.0
            out.append(vec)
        return out


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _snapshot(dir_path):
    snap = {}
    for name in sorted(os.listdir(dir_path)):
        p = os.path.join(dir_path, name)
        with open(p, "rb") as f:
            snap[name] = (hashlib.sha256(f.read()).hexdigest(), os.stat(p).st_mtime_ns)
    return snap


class LessonMemoryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gem_lesson_mem_")
        self.ctx = os.path.join(self.tmp, "context")
        self.cache = os.path.join(self.tmp, "cache")
        os.makedirs(self.ctx)
        self._write("trade_lessons.json", LESSONS)
        self._write("decision_log.json", DECISIONS)
        self.index_path = os.path.join(self.cache, "lesson_memory_index.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, data):
        with open(os.path.join(self.ctx, name), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def _memory(self, **kw):
        kw.setdefault("use_dense", False)
        return LessonMemory(self.index_path, context_dir=self.ctx, **kw)


class TestDocumentNormalization(unittest.TestCase):
    def test_indexes_both_shapes(self):
        docs = build_documents(LESSONS["trade_lessons"], DECISIONS["decision_log"])
        kinds = [d["kind"] for d in docs]
        self.assertEqual(kinds.count("lesson"), 3)
        self.assertEqual(kinds.count("decision_note"), 1)
        self.assertEqual(kinds.count("decision_turn"), 1)
        self.assertEqual(kinds.count("decision"), 2)

        lesson = next(d for d in docs if d["kind"] == "lesson" and d["id"] == 3)
        self.assertEqual(lesson["rule_code"], "L-234")

        note = next(d for d in docs if d["kind"] == "decision_note")
        self.assertEqual(note["date"], "2026-09-22")
        self.assertIn("RKLB", note["tickers"])
        self.assertIn("PLTR", note["tickers"])
        self.assertNotIn("SESSION", note["tickers"])

        turn = next(d for d in docs if d["kind"] == "decision_turn")
        self.assertEqual(turn["date"], "2026-10-03")
        self.assertEqual(set(turn["tickers"]), {"NVDA", "AAPL"})
        nvda = next(d for d in docs if d["kind"] == "decision" and d["tickers"] == ["NVDA"])
        self.assertEqual(nvda["trade_state"], "TRIM")

    def test_market_context_balances_never_indexed(self):
        docs = build_documents([], DECISIONS["decision_log"])
        blob = json.dumps(docs)
        self.assertNotIn("2359.8", blob.replace(",", ""))
        self.assertNotIn("9999", blob)

    def test_balance_redaction_keeps_stock_prices(self):
        txt = "RKLB ($72.33, +3.49%) leads. Total unallocated liquidity is reconciled at €2,359.80 EUR ($2,548.58 USD)."
        out = lesson_memory.redact_balances(txt)
        self.assertIn("$72.33", out)
        self.assertNotIn("2,359.80", out)
        self.assertNotIn("2,548.58", out)


class TestLexicalSearch(LessonMemoryTestBase):
    def test_ticker_boosted_recall(self):
        mem = self._memory()
        res = mem.search("last time it was overheated near HOD", ticker="NVDA", top_k=3)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["backend"], "lexical_tfidf")
        top = res["results"][0]
        self.assertIn("NVDA", top.get("tickers", []))
        self.assertEqual(top["source"], "decision_log")

        # Without the ticker the generic lesson can win; with ticker the NVDA decision outranks it.
        no_tk = mem.search("overheated near HOD", top_k=5)
        nvda_score_plain = max(r["score"] for r in no_tk["results"] if "NVDA" in r.get("tickers", []))
        nvda_score_boosted = max(r["score"] for r in res["results"] if "NVDA" in r.get("tickers", []))
        self.assertGreater(nvda_score_boosted, nvda_score_plain)

    def test_rule_code_exact_match(self):
        res = self._memory().search("what does L-230 say?", top_k=1)
        self.assertEqual(res["results"][0]["rule_code"], "L-230")

    def test_include_decisions_false_returns_only_lessons(self):
        res = self._memory().search("NVDA overheated HOD", include_decisions=False, top_k=5)
        self.assertTrue(res["results"])
        self.assertTrue(all(r["source"] == "trade_lessons" for r in res["results"]))

    def test_results_bounded_to_budget(self):
        big = {"trade_lessons": [{"id": i, "rule": f"L-{300 + i}: overheated HOD trim " + ("lorem ipsum " * 200)} for i in range(15)]}
        self._write("trade_lessons.json", big)
        res = self._memory().search("overheated HOD trim", top_k=10)
        size = len(json.dumps(res, separators=(",", ":"), ensure_ascii=False))
        self.assertLessEqual(size, MAX_RESULT_CHARS)
        self.assertTrue(res["truncated"])
        self.assertTrue(res["results"])

    def test_empty_query_rejected(self):
        res = self._memory().search("   ")
        self.assertEqual(res["status"], "error")


class TestIncrementalRebuild(LessonMemoryTestBase):
    def test_rebuild_on_file_change_reuses_vectors(self):
        emb = _FakeDenseEmbedder()
        mem = self._memory(use_dense=True, embedder=emb)
        first = mem.ensure_index()
        self.assertTrue(first["changed"])
        initial_embedded = first["embedded"]
        self.assertEqual(initial_embedded, 7)

        again = mem.ensure_index()
        self.assertFalse(again["changed"])

        updated = json.loads(json.dumps(LESSONS))
        updated["trade_lessons"].append({"id": 4, "rule": "L-240: TARIFF SHOCK - Halve exposure to importers on new tariff headlines."})
        time.sleep(0.01)
        self._write("trade_lessons.json", updated)
        delta = mem.ensure_index()
        self.assertTrue(delta["changed"])
        self.assertEqual(delta["embedded"], 1)
        self.assertEqual(delta["reused"], 7)

        res = mem.search("tariff shock importers", top_k=1)
        self.assertEqual(res["results"][0]["rule_code"], "L-240")
        self.assertTrue(res["backend"].startswith("fake:"))

    def test_index_persisted_atomically_and_reloaded(self):
        emb = _FakeDenseEmbedder()
        self._memory(use_dense=True, embedder=emb).ensure_index()
        with open(self.index_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["doc_count"], 7)
        self.assertTrue(all(":" in k for k in data["items"]))
        self.assertTrue(any(k.startswith("trade_lessons.json:") for k in data["items"]))
        self.assertTrue(all("vector" in v for v in data["items"].values()))

        emb2 = _FakeDenseEmbedder()
        stats = self._memory(use_dense=True, embedder=emb2).ensure_index()
        self.assertEqual(stats["embedded"], 0)
        self.assertEqual(stats["reused"], 7)
        self.assertEqual(emb2.embedded_texts, [])


class TestReadOnlyInvariance(LessonMemoryTestBase):
    def test_context_files_never_mutated(self):
        before = _snapshot(self.ctx)
        mem = self._memory(use_dense=True, embedder=_FakeDenseEmbedder())
        mem.ensure_index(force=True)
        mem.search("NVDA overheated", ticker="NVDA")
        mem.search("L-219 gap down")
        self.assertEqual(_snapshot(self.ctx), before)  # no new files (no .lock), no content/mtime change
        self.assertTrue(os.path.exists(self.index_path))

    def test_repo_context_untouched_by_module_api(self):
        repo_ctx = os.path.join(os.path.dirname(__file__), "..", "context")
        targets = [os.path.join(repo_ctx, n) for n in ("trade_lessons.json", "decision_log.json") if os.path.exists(os.path.join(repo_ctx, n))]
        before = {p: _sha(p) for p in targets}
        mem = LessonMemory(
            os.path.join(self.cache, "idx.json"),
            source_loader=lambda: (LESSONS["trade_lessons"], DECISIONS["decision_log"]),
            use_dense=False,
        )
        self.assertEqual(mem.search("gap down trim")["status"], "ok")
        after = {p: _sha(p) for p in targets}
        self.assertEqual(before, after)


class TestDeterministicFallback(LessonMemoryTestBase):
    def test_fastembed_absent_falls_back_to_lexical(self):
        real_import = builtins.__import__

        def _block(name, *args, **kwargs):
            if name == "fastembed" or name.startswith("fastembed."):
                raise ImportError("blocked for test")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=_block):
            emb = FastEmbedEmbedder("BAAI/bge-small-en-v1.5", allow_download=False)
            self.assertFalse(emb.available)
            self.assertIn("fastembed unavailable", emb.load_error)
            mem = self._memory(use_dense=True, embedder=emb)
            res1 = mem.search("overheated near HOD", ticker="NVDA")
        self.assertEqual(res1["backend"], "lexical_tfidf")
        res2 = self._memory().search("overheated near HOD", ticker="NVDA")
        self.assertEqual(
            [(r["source"], r["id"], r["score"]) for r in res1["results"]],
            [(r["source"], r["id"], r["score"]) for r in res2["results"]],
        )

    def test_embedder_failure_mid_build_degrades(self):
        class _Broken(_FakeDenseEmbedder):
            def embed(self, texts):
                raise RuntimeError("onnx session crashed")

        mem = self._memory(use_dense=True, embedder=_Broken())
        res = mem.search("gap down")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["backend"], "lexical_tfidf")
        self.assertIn("lexical fallback", mem.status()["last_error"])


class TestToolAndEndpointWiring(unittest.TestCase):
    def test_tool_registered_read_only_and_on_agents(self):
        import tools
        from tool_registry import GLOBAL_TOOL_REGISTRY

        reg = GLOBAL_TOOL_REGISTRY.get("search_trade_memory")
        self.assertIsNotNone(reg)
        self.assertEqual(reg.classification, "READ")
        self.assertFalse(reg.affects_financial_state)

        import web_server

        terminal_names = {getattr(t, "__name__", "") for t in web_server.terminal_tools}
        self.assertIn("search_trade_memory", terminal_names)
        self.assertIn("read_trade_lessons", terminal_names)
        review_names = {t.__name__ for t in web_server.review_log_engine._agent_tools}
        self.assertIn("search_trade_memory", review_names)
        self.assertNotIn("update_trade_lessons", review_names)

        fake = {"status": "ok", "backend": "lexical_tfidf", "results": [{"source": "trade_lessons", "id": 1}]}
        with patch("lesson_memory.search_trade_memory", return_value=fake) as m:
            out = json.loads(tools.search_trade_memory("gap down", ticker="nvda", top_k=3))
        self.assertEqual(out["results"][0]["id"], 1)
        m.assert_called_once_with("gap down", ticker="nvda", top_k=3)

    def test_parallel_council_members_still_validate(self):
        import web_server
        from agent_framework import _validate_parallel_agent_callable

        for key in ("ask_red_team_pessimist", "ask_neutral_structuralist"):
            fn = web_server.council_members[key] if hasattr(web_server, "council_members") else None
            if fn is None:
                self.skipTest("council_members not exposed on web_server")
            names = {getattr(t, "__name__", "") for t in fn._agent_tools}
            self.assertIn("search_trade_memory", names)
            _validate_parallel_agent_callable(key[4:], key, fn)  # raises if a write tool slipped in

    def test_memory_search_endpoint(self):
        from fastapi.testclient import TestClient
        import web_server

        client = TestClient(web_server.app)
        self.assertEqual(client.get("/api/memory/search").status_code, 422)
        fake = {"status": "ok", "backend": "lexical_tfidf", "results": []}
        with patch("lesson_memory.search_trade_memory", return_value=fake) as m:
            res = client.get("/api/memory/search", params={"q": "overheated HOD", "ticker": "NVDA", "k": 3})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["backend"], "lexical_tfidf")
        m.assert_called_once_with("overheated HOD", ticker="NVDA", top_k=3, include_decisions=True)


if __name__ == "__main__":
    unittest.main()
