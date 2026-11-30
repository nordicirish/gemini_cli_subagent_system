"""Stage 3 (Use Case 1): Colab Pro L4 News & Earnings-Call Digest (500+ tickers)."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import colab_calibration  # noqa: E402
import colab_jobs  # noqa: E402
import colab_mcp_client  # noqa: E402
from colab_workers import news_digest_worker as ndw  # noqa: E402

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def _snap(path):
    with open(path, "rb") as f:
        return os.stat(path).st_mtime_ns, f.read()


def _headline_fetcher(sym):
    fresh = NOW - timedelta(hours=3)
    old = NOW - timedelta(hours=200)
    if sym == "NVDA":
        return [
            {"title": "NVIDIA beats Q3 earnings estimates, raises guidance", "summary": "", "published": fresh},
            {"title": "Ancient NVDA story", "summary": "", "published": old},
        ]
    if sym == "QUIET":
        return []
    if sym.startswith("U"):
        return [{"title": f"{sym} plunges after downgrade", "summary": "", "published": fresh}]
    return [{"title": f"{sym} trades flat", "summary": "", "published": fresh}]


def _scorer(texts):
    out = []
    for t in texts:
        low = t.lower()
        if "beats" in low:
            out.append({"label": "positive", "score": 0.9})
        elif "plunges" in low:
            out.append({"label": "negative", "score": 0.8})
        else:
            out.append({"label": "neutral", "score": 0.7})
    return out


class _FakeDigester:
    model_id = "google/gemma-4-26b-a4b-it"
    available = True

    def __init__(self, clock=None, step=0.0):
        self.calls = []
        self._clock = clock
        self._step = step

    def __call__(self, batch):
        self.calls.append(batch)
        if self._clock is not None:
            self._clock.t += self._step
        out = []
        for msgs in batch:
            sym = msgs[1]["content"].split("\n", 1)[0].replace("Ticker: ", "")
            out.append({"one_line_summary": f"{sym} digest", "sentiment_score": 0.5,
                        "catalyst_type": "earnings", "earnings_call_tone": "bullish"})
        return out


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _inputs(n_universe=30, **opts):
    return {
        "symbols": ["NVDA", "PLTR", "QUIET"],
        "priority_symbols": ["NVDA", "PLTR"],
        "options": {"universe_size": n_universe, **opts},
    }


def _universe(n):
    return [f"U{i:03d}" for i in range(n)] + [f"T{i:03d}" for i in range(n)]


def _run(**kw):
    kw.setdefault("universe_fetcher", _universe)
    kw.setdefault("headline_fetcher", _headline_fetcher)
    kw.setdefault("sentiment_scorer", _scorer)
    kw.setdefault("sec_snippet_fetcher", lambda s: "Revenue rose 40% year over year." if s == "NVDA" else None)
    kw.setdefault("now", NOW)
    inputs = kw.pop("inputs", _inputs())
    return ndw.run_news_digest_job(inputs, **kw)


def _valid_artifact(n=3):
    tickers = {f"T{i:03d}": {"finbert_sentiment": 0.1, "headline_count": 2, "top_headline": f"T{i:03d} headline"} for i in range(n)}
    tickers["NVDA"] = {"finbert_sentiment": 0.9, "headline_count": 1, "top_headline": "NVIDIA beats",
                       "one_line_summary": "NVIDIA beat estimates.", "sentiment_score": 0.7,
                       "catalyst_type": "earnings", "earnings_call_tone": "bullish", "llm_reviewed": True}
    return {"schema_version": "2.0", "generated_at_utc": "2026-11-24T15:00:00Z", "source": "google_colab_mcp",
            "model_used": "google/gemma-4-26b-a4b-it+ProsusAI/finbert", "universe_size": 550, "lookback_hours": 48,
            "tickers": tickers}


class TestPipeline(unittest.TestCase):
    def test_stage_a_and_b_end_to_end(self):
        dig = _FakeDigester()
        out = _run(llm_digester=dig, inputs=_inputs(n_universe=30, max_llm_tickers=5))
        validated = colab_calibration.validate_news_digest_artifact(out)  # worker output passes the gate
        t = validated["tickers"]
        self.assertNotIn("QUIET", t)  # no headlines -> omitted
        self.assertEqual(t["NVDA"]["headline_count"], 1)  # 200h-old headline outside 48h lookback
        self.assertGreater(t["NVDA"]["finbert_sentiment"], 0.5)
        self.assertTrue(t["NVDA"]["llm_reviewed"])
        self.assertEqual(t["NVDA"]["one_line_summary"], "NVDA digest")
        self.assertEqual(validated["model_used"], "google/gemma-4-26b-a4b-it+ProsusAI/finbert")
        self.assertGreaterEqual(validated["universe_size"], 30)
        # Stage A only rows carry no LLM fields
        stage_a_only = [s for s, e in t.items() if "llm_reviewed" not in e]
        self.assertTrue(stage_a_only)
        # Earnings release snippet reached the NVDA prompt as delimited untrusted data
        nvda_msgs = next(m for b in dig.calls for m in b if "Ticker: NVDA" in m[1]["content"])
        self.assertIn("<release>Revenue rose 40%", nvda_msgs[1]["content"])
        self.assertIn("untrusted", nvda_msgs[0]["content"])

    def test_stage_b_selection_priority_then_earnings_then_movers(self):
        headlines = {"NVDA": [{"title": "x"}], "AAA": [{"title": "AAA Q3 earnings results"}], "BBB": [{"title": "b"}], "CCC": [{"title": "c"}]}
        stage_a = {"NVDA": {"finbert_sentiment": 0.0, "headline_count": 1},
                   "AAA": {"finbert_sentiment": 0.1, "headline_count": 1},
                   "BBB": {"finbert_sentiment": -0.9, "headline_count": 5},
                   "CCC": {"finbert_sentiment": 0.2, "headline_count": 1}}
        self.assertEqual(ndw.select_stage_b(stage_a, headlines, ["NVDA", "MISSING"], 3), ["NVDA", "AAA", "BBB"])

    def test_max_llm_tickers_respected(self):
        dig = _FakeDigester()
        out = _run(llm_digester=dig, inputs=_inputs(n_universe=60, max_llm_tickers=10))
        reviewed = [s for s, e in out["tickers"].items() if e.get("llm_reviewed")]
        self.assertEqual(len(reviewed), 10)
        self.assertIn("NVDA", reviewed)
        self.assertIn("PLTR", reviewed)

    def test_time_budget_truncates_llm_stage(self):
        clock = _Clock()
        dig = _FakeDigester(clock=clock, step=200.0)  # each 8-ticker batch "takes" 200s
        out = _run(llm_digester=dig, clock=clock, inputs=_inputs(n_universe=60, max_llm_tickers=40))
        reviewed = [s for s, e in out["tickers"].items() if e.get("llm_reviewed")]
        self.assertEqual(len(dig.calls), 2)  # 0s ok, 200s ok, 400s > 360s budget -> stop
        self.assertEqual(len(reviewed), 16)
        self.assertIn("time budget", out["notes"])
        fallback = [s for s, e in out["tickers"].items() if e.get("llm_reviewed") is False]
        self.assertEqual(len(fallback), 40 - 16)
        colab_calibration.validate_news_digest_artifact(out)

    def test_finbert_fallback_when_no_gpu_llm(self):
        class _NoGpu:
            model_id = None
            available = False

            def __call__(self, batch):
                raise AssertionError("must not be called")

        out = _run(llm_digester=_NoGpu())
        self.assertEqual(out["model_used"], "ProsusAI/finbert (fallback)")
        nvda = out["tickers"]["NVDA"]
        self.assertFalse(nvda["llm_reviewed"])
        self.assertEqual(nvda["one_line_summary"], "NVIDIA beats Q3 earnings estimates, raises guidance")
        self.assertEqual(nvda["sentiment_score"], nvda["finbert_sentiment"])
        self.assertEqual(nvda["catalyst_type"], "earnings")
        self.assertEqual(nvda["earnings_call_tone"], "n/a")
        self.assertIn("FinBERT fallback", out["notes"])
        colab_calibration.validate_news_digest_artifact(out)

    def test_gpu_model_candidates(self):
        self.assertEqual(ndw.model_candidates_for_gpu("google/gemma-4-26b-a4b-it", 24.0)[0], "google/gemma-4-26b-a4b-it")
        t4 = ndw.model_candidates_for_gpu("google/gemma-4-26b-a4b-it", 15.0)
        self.assertNotIn("google/gemma-4-26b-a4b-it", t4)
        self.assertEqual(t4[0], "google/gemma-4-e4b-it")
        self.assertEqual(ndw.model_candidates_for_gpu("google/gemma-4-26b-a4b-it", 0.0), [])
        self.assertEqual(ndw.parse_job_inputs({"options": {"llm_model_id": "evil/model"}})["llm_model_id"], "google/gemma-4-26b-a4b-it")

    def test_parse_digest_reply_strict(self):
        good = ndw.parse_digest_reply('x {"summary":"Beat and raise.","sentiment":3,"catalyst_type":"weird","earnings_call_tone":"ecstatic"} y')
        self.assertEqual(good["sentiment_score"], 1.0)
        self.assertEqual(good["catalyst_type"], "none")
        self.assertEqual(good["earnings_call_tone"], "n/a")
        self.assertIsNone(ndw.parse_digest_reply('{"summary":"","sentiment":0.1}'))
        self.assertIsNone(ndw.parse_digest_reply('{"summary":"ok","sentiment":"high"}'))
        self.assertIsNone(ndw.parse_digest_reply("no json"))

    def test_yfinance_news_shapes(self):
        legacy = ndw._parse_yf_news_item({"title": "Old shape", "providerPublishTime": 1795999999})
        nested = ndw._parse_yf_news_item({"content": {"title": "New shape", "summary": "<b>s</b>", "pubDate": "2026-11-24T10:00:00Z"}})
        self.assertEqual(legacy["title"], "Old shape")
        self.assertIsNotNone(legacy["published"])
        self.assertEqual(nested["summary"], "s")
        self.assertIsNone(ndw._parse_yf_news_item({"content": {"title": ""}}))


class TestValidator(unittest.TestCase):
    def test_accepts_and_sanitizes(self):
        art = _valid_artifact()
        art["tickers"]["NVDA"]["one_line_summary"] = "NVIDIA\x00 beat\n\n estimates " + "x" * 200
        out = colab_calibration.validate_news_digest_artifact(art)
        summary = out["tickers"]["NVDA"]["one_line_summary"]
        self.assertLessEqual(len(summary), 160)
        self.assertNotIn("\x00", summary)
        self.assertNotIn("\n", summary)

    def _assert_rejects(self, mutate):
        art = _valid_artifact()
        mutate(art)
        with self.assertRaises(ValueError):
            colab_calibration.validate_news_digest_artifact(art)

    def test_rejects_bad_sentiment(self):
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(sentiment_score=1.5))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(finbert_sentiment=float("nan")))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(sentiment_score=True))

    def test_rejects_oversized_strings(self):
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(one_line_summary="x" * 5000))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(top_headline="y" * 401))

    def test_rejects_unknown_keys_and_bad_enums(self):
        self._assert_rejects(lambda a: a.update(portfolio_value_eur=1))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(shares=10))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(catalyst_type="moonshot"))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(earnings_call_tone="ecstatic"))
        self._assert_rejects(lambda a: a["tickers"].update({"bad ticker!": {"finbert_sentiment": 0, "headline_count": 0}}))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].pop("headline_count"))
        self._assert_rejects(lambda a: a["tickers"]["NVDA"].update(headline_count=True))
        self._assert_rejects(lambda a: a.update(schema_version="1.0"))

    def test_registry_and_import_roundtrip(self):
        self.assertEqual(colab_calibration.ARTIFACT_REGISTRY["news_digest"], ("colab_news_digest.json", 24.0))
        td = tempfile.mkdtemp()
        try:
            summary = colab_calibration.import_colab_artifact("news_digest", _valid_artifact(), cache_dir=td)
            self.assertEqual(summary["item_count"], 4)
            self.assertTrue(os.path.exists(os.path.join(td, "colab_news_digest.json")))
            st = colab_calibration.get_artifact_status("news_digest", cache_dir=td)
            self.assertTrue(st["loaded"])
            self.assertEqual(st["freshness"]["ttl_hours"], 24.0)
        finally:
            shutil.rmtree(td, ignore_errors=True)


class _Svc:
    def get_portfolio_basket(self):
        return {"portfolio": [{"ticker": "NVDA", "shares": 12, "wac": 7777.0}], "unallocated_cash_eur": 2359.8}

    def get_watchlist(self):
        return ["PLTR"]

    def get_decision_log(self):
        return []

    def get_ssot_data(self):
        return {}


class TestJobsAndEgress(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        colab_calibration.import_colab_artifact("quant_scout", {
            "schema_version": "2.0", "generated_at_utc": "2026-11-24T15:00:00Z", "universe_size": 500,
            "candidates": [{"ticker": "RKLB", "composite_score": 10, "rs_3m_pct": 5, "corr_to_portfolio": 0.1,
                            "vol_regime": "NORMAL", "cluster_label": "Momentum"}],
        }, cache_dir=self.td)

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_job_spec_l4_and_not_in_startup_pipeline(self):
        spec = colab_jobs.JOB_SPEC["news_digest"]
        self.assertEqual(spec["default_accelerator"], "L4")
        self.assertEqual(spec["worker_filename"], "news_digest_worker.py")
        self.assertEqual(spec["label"], "News & Earnings Digest (500+)")
        self.assertNotIn("news_digest", colab_jobs.STARTUP_PIPELINE_ORDER)
        src = colab_jobs._default_worker_loader("news_digest")
        self.assertIn("<<<GEM_COLAB_JSON_START>>>", src)
        self.assertIn("GEM_JOB_INPUTS", src)

    def test_zero_secret_job_inputs(self):
        mgr = colab_jobs.ColabJobManager(cache_dir=self.td, service_provider=lambda: _Svc(),
                                         config_loader=lambda: colab_mcp_client.ColabMCPConfig(mode="stdio"),
                                         client_factory=lambda cfg: MagicMock())
        inputs = mgr._build_job_inputs("news_digest", {"max_llm_tickers": 40}, None)
        blob = json.dumps(inputs)
        self.assertEqual(inputs["priority_symbols"], ["NVDA", "PLTR"])
        self.assertEqual(inputs["symbols"][:3], ["NVDA", "PLTR", "RKLB"])
        self.assertNotIn("portfolio_weights_pct", inputs)
        for forbidden in ("7777", "2359", "shares", "wac", "unallocated"):
            self.assertNotIn(forbidden, blob)
        with self.assertRaises(ValueError):
            colab_mcp_client.sanitize_job_inputs({**inputs, "shares": {"NVDA": 12}})

    def _mgr(self, svc):
        return colab_jobs.ColabJobManager(cache_dir=self.td, service_provider=lambda: svc,
                                          config_loader=lambda: colab_mcp_client.ColabMCPConfig(mode="stdio"),
                                          client_factory=lambda cfg: MagicMock())

    def _stale_bundle(self, service=None):
        # Bundle symbols as export_colab_bundle builds them: holdings, watchlist, then every
        # daily-history cache symbol (stale tickers, reference ETFs, ^ indices).
        return {"symbols": ["NVDA", "PLTR", "GOOG", "AMZN", "UUP", "^VIX"], "portfolio_weights_pct": {"NVDA": 100.0}}

    def test_sec_nlp_inputs_only_held_and_watched(self):
        with patch.object(colab_jobs, "export_colab_bundle", side_effect=self._stale_bundle):
            inputs = self._mgr(_Svc())._build_job_inputs("sec_nlp", {}, None)
        self.assertEqual(inputs["symbols"], ["NVDA", "PLTR"])
        # Ticker strings only: no holding weights, shares, cash or WAC leave the machine.
        self.assertNotIn("portfolio_weights_pct", inputs)
        blob = json.dumps(inputs)
        for forbidden in ("7777", "2359", "shares", "wac", "unallocated", "weights"):
            self.assertNotIn(forbidden, blob)

    def test_sec_nlp_explicit_tickers_win(self):
        with patch.object(colab_jobs, "export_colab_bundle", side_effect=self._stale_bundle):
            inputs = self._mgr(_Svc())._build_job_inputs("sec_nlp", {"tickers": ["TSLA"]}, None)
        self.assertEqual(inputs["symbols"], ["TSLA"])

    def test_sec_nlp_fails_closed_without_stale_fallback(self):
        class _Broken(_Svc):
            def get_watchlist(self):
                raise RuntimeError("persistence unavailable")

        with patch.object(colab_jobs, "export_colab_bundle", side_effect=self._stale_bundle):
            inputs = self._mgr(_Broken())._build_job_inputs("sec_nlp", {}, None)
        self.assertEqual(inputs["symbols"], [])

    def test_other_jobs_keep_full_bundle_symbols(self):
        with patch.object(colab_jobs, "export_colab_bundle", side_effect=self._stale_bundle):
            inputs = self._mgr(_Svc())._build_job_inputs("vol_surface", {}, None)
        self.assertEqual(inputs["symbols"], ["NVDA", "PLTR", "GOOG", "AMZN", "UUP", "^VIX"])

    def test_quant_scout_keeps_portfolio_weights(self):
        # Stock Finder's portfolio-correlation score needs the weights; only sec_nlp/news_digest drop them.
        with patch.object(colab_jobs, "export_colab_bundle", side_effect=self._stale_bundle):
            inputs = self._mgr(_Svc())._build_job_inputs("quant_scout", {}, None)
        self.assertEqual(inputs["portfolio_weights_pct"], {"NVDA": 100.0})

    def test_option_validation(self):
        ok = colab_jobs._sanitize_options({"max_llm_tickers": 60, "lookback_hours": 48, "universe_size": 550,
                                           "llm_model_id": "google/gemma-4-e4b-it"})
        self.assertEqual(ok["llm_model_id"], "google/gemma-4-e4b-it")
        for bad in ({"llm_model_id": "attacker/model"}, {"max_llm_tickers": 0}, {"max_llm_tickers": 500},
                    {"lookback_hours": True}, {"universe_size": 5000}):
            with self.assertRaises(ValueError):
                colab_jobs._sanitize_options(bad)


class TestCouncilProjection(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        art = _valid_artifact(n=600)
        for i in range(30):
            art["tickers"][f"T{i:03d}"].update(one_line_summary=f"mover {i}", sentiment_score=-0.9 + i * 0.01,
                                               catalyst_type="analyst", earnings_call_tone="n/a", llm_reviewed=True)
        art["tickers"]["PLTR"] = {"finbert_sentiment": -0.3, "headline_count": 3, "top_headline": "PLTR wins contract"}
        colab_calibration.import_colab_artifact("news_digest", art, cache_dir=self.td)
        self.path = os.path.join(self.td, "colab_news_digest.json")

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def test_read_colab_quant_signals_compact_read_only(self):
        import tools

        before = _snap(self.path)
        with patch.object(tools, "get_persistence_service", return_value=_Svc()):
            res = json.loads(tools.read_colab_quant_signals("news_digest", cache_dir=self.td))
        nd = res["artifacts"]["news_digest"]["data"]
        self.assertEqual(nd["tickers_total"], 602)
        self.assertLessEqual(len(nd["tickers"]), tools.NEWS_DIGEST_COUNCIL_MAX)
        self.assertEqual(list(nd["tickers"])[:2], ["NVDA", "PLTR"])  # held, then watchlist
        self.assertEqual(nd["tickers"]["PLTR"]["one_line_summary"], "PLTR wins contract")  # Stage-A fallback text
        self.assertEqual(nd["tickers"]["PLTR"]["sentiment_score"], -0.3)
        self.assertTrue(any(t.startswith("T0") for t in nd["tickers"]))  # strongest LLM movers appended
        self.assertNotIn("7777", json.dumps(res))

        with patch.object(tools, "get_persistence_service", return_value=_Svc()):
            one = json.loads(tools.read_colab_quant_signals("news_digest", ticker="nvda", cache_dir=self.td))
        self.assertEqual(list(one["artifacts"]["news_digest"]["data"]["tickers"]), ["NVDA"])

        with patch.object(tools, "get_persistence_service", return_value=_Svc()):
            allres = json.loads(tools.read_colab_quant_signals("all", cache_dir=self.td))
        self.assertIn("news_digest", allres["artifacts"])
        self.assertLess(len(json.dumps(allres["artifacts"]["news_digest"])), 12_000)

        after = _snap(self.path)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
