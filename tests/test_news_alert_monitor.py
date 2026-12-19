"""Stage 2 (Use Case 4): Local real-time macro / political / stock news alert monitor.

All feed payloads are mocked — zero live network in these tests.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import news_alert_monitor as nam  # noqa: E402
from alert_monitor import AlertMonitor  # noqa: E402
from news_alert_monitor import (  # noqa: E402
    NewsAlertMonitor,
    item_hash,
    parse_feed_xml,
    parse_finnhub_json,
    parse_tier2_response,
    severity_for_torque,
    tier1_score,
)

NY = ZoneInfo("America/New_York")
# Tuesday 2026-11-24 10:30 ET (inside the 04:00-20:00 extended session)
IN_SESSION_TS = datetime(2026, 11, 24, 10, 30, tzinfo=NY).timestamp()
# Saturday
WEEKEND_TS = datetime(2026, 11, 28, 11, 0, tzinfo=NY).timestamp()

FED_RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Fed</title>
<item><title>Federal Reserve issues FOMC statement announcing emergency rate cut</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261124a.htm</link>
<description>&lt;p&gt;The Federal Open Market Committee decided to lower the federal funds rate.&lt;/p&gt;</description>
<pubDate>Tue, 24 Nov 2026 15:00:00 GMT</pubDate></item>
<item><title>Board announces staff appointment</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/other20261124a.htm</link>
<description>Routine personnel update.</description></item>
</channel></rss>"""

SEC_ATOM = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Latest Filings</title>
<entry><title>8-K - NVIDIA CORP (0001045810) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1045810/000104581026000099-index.htm"/>
<summary type="html">Item 2.02 Results of Operations; guidance update</summary>
<updated>2026-11-24T10:01:02-05:00</updated></entry>
<entry><title>8-K - RANDOM SMALLCAP INC (0009999999) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/9999999/x-index.htm"/>
<summary type="html">Item 8.01 Other Events</summary></entry>
</feed>"""

YAHOO_NVDA = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Analyst downgrade hits NVDA as export controls tighten</title>
<link>https://finance.yahoo.com/news/nvda-downgrade-123.html?utm_source=rss</link>
<description>Broker cuts rating citing new export controls on AI chips.</description></item>
</channel></rss>"""

YAHOO_EMPTY = """<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>"""

FINNHUB_GENERAL = json.dumps([
    {"headline": "White House weighs new tariffs on semiconductor imports", "url": "https://example.com/tariffs",
     "summary": "Officials discussed an executive order.", "datetime": 1795999999, "related": ""},
])


def _gem_session_headers():
    import fetch_stocks
    return {fetch_stocks.LOCAL_SESSION_TOKEN_HEADER: fetch_stocks.get_local_session_token()}


class FakeFetcher:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        for needle, resp in self.routes.items():
            if needle in url:
                return resp
        return 404, ""


def _routes():
    return {
        "federalreserve.gov": (200, FED_RSS),
        "sec.gov/cgi-bin/browse-edgar": (200, SEC_ATOM),
        "headline?s=NVDA": (200, YAHOO_NVDA),
        "headline?s=": (200, YAHOO_EMPTY),
        "finnhub.io/api/v1/news": (200, FINNHUB_GENERAL),
        "company-news": (200, "[]"),
    }


def _ctx():
    return {"held": ["NVDA"], "watch": ["PLTR", "ON"], "names": {"NVDA": "NVIDIA CORP"}, "ciks": {"0001045810": "NVDA"}}


class NewsMonitorTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gem_news_")
        self.alerts = AlertMonitor(state_path=os.path.join(self.tmp, "alert_triggers.json"))
        self.state_path = os.path.join(self.tmp, "news_alert_state.json")
        self.prompts = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _monitor(self, *, api_key=None, invoker=None, routes=None, finnhub=None, ctx=None, clock_ts=IN_SESSION_TS):
        self.fetcher = FakeFetcher(routes or _routes())

        def _default_invoker(model, prompt, key):
            self.prompts.append(prompt)
            ids = json.loads(prompt.split("NEWS_ITEMS_JSON:\n", 1)[1])
            return json.dumps({"items": [
                {"id": it["id"], "torque_score": 9, "affected_tickers": ["NVDA"], "affected_sectors": ["Semiconductors"],
                 "direction": "bearish", "one_line_summary": f"LLM: {it['headline'][:60]}"} for it in ids
            ]})

        mon = NewsAlertMonitor(
            alert_monitor=self.alerts,
            state_path=self.state_path,
            fetcher=self.fetcher,
            gemini_invoker=invoker or _default_invoker,
            api_key_loader=lambda: api_key,
            finnhub_key_loader=lambda: finnhub,
            watch_context_provider=lambda: (ctx or _ctx()),
            clock=lambda: clock_ts,
        )
        mon.update_config({"feeds": {"trade_policy": False, "presidential": False, "whitehouse": False, "fda_press": False}}, persist=False)
        return mon


class TestFeedParsing(unittest.TestCase):
    def test_rss_atom_and_finnhub_shapes(self):
        rss = parse_feed_xml(FED_RSS, {"id": "fed_press", "label": "Fed", "category": "macro"})
        self.assertEqual(len(rss), 2)
        self.assertIn("FOMC", rss[0]["title"])
        self.assertNotIn("<p>", rss[0]["snippet"])
        self.assertEqual(rss[0]["published_utc"], "2026-11-24T15:00:00Z")

        atom = parse_feed_xml(SEC_ATOM, {"id": "sec_8k", "label": "SEC 8-K", "category": "sec_filing"})
        self.assertEqual(atom[0]["url"], "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000099-index.htm")
        self.assertEqual(atom[0]["published_utc"], "2026-11-24T15:01:02Z")

        fh = parse_finnhub_json(FINNHUB_GENERAL, {"id": "finnhub_general", "label": "Finnhub", "category": "macro"})
        self.assertEqual(fh[0]["url"], "https://example.com/tariffs")

    def test_encodings_bom_and_declared_charset(self):
        feed = {"id": "x", "label": "X", "category": "macro"}
        bom = b"\xef\xbb\xbf" + '<?xml version="1.0" encoding="utf-8"?><rss><channel><item><title>Fed’s statement</title></item></channel></rss>'.encode("utf-8")
        self.assertEqual(parse_feed_xml(bom, feed)[0]["title"], "Fed’s statement")
        latin = '<?xml version="1.0" encoding="ISO-8859-1"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Société Générale 8-K</title></entry></feed>'.encode("latin-1")
        self.assertEqual(parse_feed_xml(latin, feed)[0]["title"], "Société Générale 8-K")
        as_str = '<?xml version="1.0" encoding="ISO-8859-1"?><rss><channel><item><title>Café tariff</title></item></channel></rss>'
        self.assertEqual(parse_feed_xml(as_str, feed)[0]["title"], "Café tariff")
        self.assertEqual(parse_finnhub_json(b'\xef\xbb\xbf[{"headline": "Caf\xc3\xa9"}]', feed)[0]["title"], "Café")
        evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>'
        with self.assertRaises(ValueError):
            parse_feed_xml(evil, feed)

    def test_dtd_and_entities_rejected(self):
        evil = '<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title></item></channel></rss>'
        with self.assertRaises(ValueError):
            parse_feed_xml(evil, {"id": "x"})

    def test_unsafe_links_dropped_and_tokens_stripped(self):
        bad = '<rss><channel><item><title>T</title><link>javascript:alert(1)</link></item></channel></rss>'
        self.assertIsNone(parse_feed_xml(bad, {"id": "x"})[0]["url"])
        tok = json.dumps([{"headline": "H", "url": "https://a.example/x?token=SECRET123&b=1"}])
        self.assertNotIn("SECRET123", parse_finnhub_json(tok, {"id": "f"})[0]["url"])

    def test_dedupe_hash_ignores_tracking_params(self):
        a = item_hash("https://finance.yahoo.com/news/x.html?utm_source=rss", "A")
        b = item_hash("https://FINANCE.yahoo.com/news/x.html?utm_source=email#top", "B")
        self.assertEqual(a, b)


class TestTier1(unittest.TestCase):
    def _score(self, title, snippet="", feed_cat="stock", feed_id="x", hint=None, **kw):
        item = {"title": title, "snippet": snippet, "feed_category": feed_cat, "feed_id": feed_id, "ticker_hint": hint}
        ctx = _ctx()
        return tier1_score(item, held=set(ctx["held"]), watch=set(ctx["watch"]), names=ctx["names"], ciks=ctx["ciks"], **kw)

    def test_held_ticker_and_keywords_score_high(self):
        res = self._score("Analyst downgrade hits NVDA as export controls tighten")
        self.assertTrue(res["held_hit"])
        self.assertIn("NVDA", res["tickers"])
        self.assertIn("downgrade", res["keywords"])
        self.assertGreaterEqual(res["pre_score"], 8)
        self.assertEqual(res["category"], "political")  # export controls dominate

    def test_short_common_word_tickers_not_false_matched(self):
        res = self._score("Markets turn on news of the day", feed_cat="sector")
        self.assertNotIn("ON", res["tickers"])
        self.assertLess(res["pre_score"], 6)

    def test_company_name_and_cashtag_matching(self):
        self.assertIn("NVDA", self._score("NVIDIA Corp unveils new chip")["tickers"])
        self.assertIn("PLTR", self._score("Retail piles into $PLTR")["tickers"])

    def test_sec_8k_matched_by_cik_and_firehose_capped(self):
        held = self._score("8-K - NVIDIA CORP (0001045810) (Filer)", "guidance update", feed_cat="sec_filing", feed_id="sec_8k")
        self.assertEqual(held["category"], "sec_filing")
        self.assertIn("NVDA", held["tickers"])
        other = self._score("8-K - RANDOM SMALLCAP INC (0009999999) (Filer)", "offering", feed_cat="sec_filing", feed_id="sec_8k")
        self.assertEqual(other["tickers"], [])
        self.assertLessEqual(other["pre_score"], 3)

    def test_custom_keywords(self):
        base = self._score("Company hit by cyberattack", feed_cat="sector")["pre_score"]
        boosted = self._score("Company hit by cyberattack", feed_cat="sector", custom_keywords=["cyberattack"])
        self.assertIn("cyberattack", boosted["keywords"])
        self.assertGreater(boosted["pre_score"], base)

    def test_severity_mapping(self):
        self.assertEqual(severity_for_torque(9), "critical")
        self.assertEqual(severity_for_torque(8), "critical")
        self.assertEqual(severity_for_torque(7), "warning")
        self.assertEqual(severity_for_torque(6), "warning")
        self.assertEqual(severity_for_torque(5), "info")


class TestCyclesAndDedupe(NewsMonitorTestBase):
    def test_dedup_across_cycles_and_restart(self):
        mon = self._monitor()
        first = mon.run_once()
        self.assertEqual(first["status"], "OK")
        self.assertGreater(first["new"], 0)
        second = mon.run_once()
        self.assertEqual(second["new"], 0)
        self.assertEqual(second["alerts_emitted"], 0)

        with open(self.state_path, "r", encoding="utf-8") as f:
            state = json.load(f)
        self.assertEqual(state["version"], 1)
        self.assertGreater(len(state["seen"]), 0)
        restarted = self._monitor()
        self.assertEqual(restarted.run_once()["new"], 0)

    def test_seen_hashes_expire_after_72h(self):
        mon = self._monitor()
        mon.run_once()
        later = self._monitor(clock_ts=IN_SESSION_TS + 73 * 3600)  # Friday 11:30 ET, past the 72h TTL
        self.assertGreater(later.run_once()["new"], 0)

    def test_extended_session_gate(self):
        mon = self._monitor(clock_ts=WEEKEND_TS)
        res = mon.run_once()
        self.assertEqual(res["status"], "SKIPPED")
        self.assertEqual(self.fetcher.calls, [])
        self.assertEqual(mon.run_once(force=True)["status"], "OK")
        mon.update_config({"session_filter": "always"}, persist=False)
        self.assertEqual(mon.run_once()["status"], "OK")

    def test_finnhub_feeds_only_when_keyed_and_key_never_persisted(self):
        mon = self._monitor()
        mon.run_once()
        self.assertFalse(any("finnhub" in u for u in self.fetcher.calls))

        mon2 = self._monitor(finnhub="FH_TEST_KEY_123", routes={**_routes(), "finnhub.io/api/v1/news": (500, "")})
        res = mon2.run_once(force=True)
        self.assertTrue(any("finnhub.io/api/v1/news" in u for u in self.fetcher.calls))
        with open(self.state_path, "r", encoding="utf-8") as f:
            self.assertNotIn("FH_TEST_KEY_123", f.read())
        self.assertNotIn("FH_TEST_KEY_123", json.dumps(res))
        self.assertNotIn("FH_TEST_KEY_123", json.dumps(mon2.get_status()))


class TestTier2AndEgress(NewsMonitorTestBase):
    def test_llm_scoring_and_alert_emission(self):
        mon = self._monitor(api_key="AIza-test")
        res = mon.run_once()
        self.assertEqual(res["scored_by"], "llm")
        self.assertEqual(res["model_used"], nam.DEFAULT_GEMINI_FREE_MODEL_CHAIN[0])
        self.assertGreater(res["alerts_emitted"], 0)
        payload = self.alerts.get_dashboard_payload()
        news_events = [e for e in payload["events"] if e["source"] == "news_monitor"]
        self.assertTrue(news_events)
        ev = news_events[0]
        self.assertEqual(ev["severity"], "critical")  # torque 9
        self.assertIn(ev["news_category"], ("macro", "political", "sec_filing", "stock", "sector"))
        self.assertTrue(ev["url"].startswith("https://"))
        self.assertTrue(ev["message"].startswith("NVDA: LLM:") or "LLM:" in ev["message"])

    def test_fallback_without_api_key(self):
        called = []
        mon = self._monitor(api_key=None, invoker=lambda *a: called.append(a) or "{}")
        res = mon.run_once()
        self.assertEqual(res["scored_by"], "deterministic")
        self.assertEqual(called, [])
        hits = mon.get_status()["recent_hits"]
        self.assertTrue(all(h["scored_by"] == "deterministic" for h in hits))
        nvda = next(h for h in hits if "downgrade" in h["title"].lower())
        self.assertEqual(nvda["direction"], "bearish")
        self.assertTrue(nvda["held_hit"])
        self.assertTrue(nvda["alerted"])  # held ticker + torque >= 5

    def test_model_failure_falls_through_chain_then_deterministic(self):
        attempts = []

        def flaky(model, prompt, key):
            attempts.append(model)
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota")

        mon = self._monitor(api_key="AIza-test", invoker=flaky)
        res = mon.run_once()
        self.assertEqual(res["scored_by"], "deterministic")
        self.assertEqual(attempts, list(nam.DEFAULT_GEMINI_FREE_MODEL_CHAIN))
        mon.run_once(force=True)  # all models now in cooldown -> no new attempts
        self.assertEqual(len(attempts), len(nam.DEFAULT_GEMINI_FREE_MODEL_CHAIN))

    def test_zero_holdings_egress(self):
        ctx = {"held": ["NVDA", "SECRETHOLD"], "watch": ["ZZWATCH"], "names": {}, "ciks": {}}
        mon = self._monitor(api_key="AIza-test", ctx=ctx)
        mon.run_once()
        self.assertTrue(self.prompts)
        for prompt in self.prompts:
            low = prompt.lower()
            self.assertNotIn("SECRETHOLD", prompt)
            self.assertNotIn("ZZWATCH", prompt)
            for forbidden in ("shares", "wac", "unallocated", "cash_eur", "portfolio", "watchlist", "held"):
                self.assertNotIn(forbidden, low)
            items = json.loads(prompt.split("NEWS_ITEMS_JSON:\n", 1)[1])
            self.assertTrue(all(set(it) == {"id", "source", "headline", "snippet"} for it in items))
        for url in self.fetcher.calls:
            self.assertNotRegex(url.lower(), r"shares|wac|cash")

    def test_parse_tier2_response_is_strict(self):
        valid = {"abc"}
        raw = 'noise {"items":[{"id":"abc","torque_score":42,"direction":"to the moon","affected_tickers":["nvda","bad ticker!"],"one_line_summary":"x"},{"id":"zzz","torque_score":5}]}'
        out = parse_tier2_response(raw, valid)
        self.assertEqual(list(out), ["abc"])
        self.assertEqual(out["abc"]["torque_score"], 10)
        self.assertEqual(out["abc"]["direction"], "mixed")
        self.assertEqual(out["abc"]["affected_tickers"], ["NVDA"])
        self.assertEqual(parse_tier2_response("not json", valid), {})


class TestAlertMonitorIntegration(NewsMonitorTestBase):
    def test_record_external_event_idempotent_ack_and_sanitized(self):
        ev = self.alerts.record_external_event(
            source="news_monitor", dedupe_key="abc123", ticker="nvda", severity="warning",
            message="NVDA: export controls tighten", label="News · political · torque 7",
            extra={"news_category": "political", "url": "https://example.com/a", "torque_score": 7,
                   "direction": "bearish", "feed": "Yahoo", "headline": "H", "shares": 100},
        )
        self.assertIsNotNone(ev)
        self.assertEqual(ev["ticker"], "NVDA")
        self.assertEqual(ev["source"], "news_monitor")
        self.assertNotIn("shares", ev)
        self.assertIsNone(self.alerts.record_external_event(source="news_monitor", dedupe_key="abc123", message="dup"))

        payload = self.alerts.get_dashboard_payload()
        self.assertEqual(payload["unacknowledged_count"], 1)
        self.assertTrue(self.alerts.acknowledge_event(ev["event_id"]))
        self.assertEqual(self.alerts.get_dashboard_payload()["unacknowledged_count"], 0)

        reloaded = AlertMonitor(state_path=self.alerts.state_path)
        stored = [e for e in reloaded.get_dashboard_payload()["events"] if e["rule_id"] == "news_monitor:abc123"]
        self.assertTrue(stored and stored[0]["acknowledged"])

    def test_record_external_event_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            self.alerts.record_external_event(source="manual", dedupe_key="x", message="m")
        ev = self.alerts.record_external_event(source="news_monitor", dedupe_key="y", message="m",
                                               extra={"url": "javascript:alert(1)", "news_category": "<script>"})
        self.assertNotIn("url", ev)
        self.assertNotIn("news_category", ev)
        import alert_monitor

        self.assertIn("news_monitor", alert_monitor.VALID_SOURCES)


class TestConfigAndEndpoints(NewsMonitorTestBase):
    def test_config_validation(self):
        mon = self._monitor()
        self.assertEqual(mon.update_config({"interval_sec": 10}, persist=False)["config"]["interval_sec"], 300)
        self.assertEqual(mon.update_config({"interval_sec": 99999}, persist=False)["config"]["interval_sec"], 1800)
        with self.assertRaises(ValueError):
            mon.update_config({"bogus": 1}, persist=False)
        with self.assertRaises(ValueError):
            mon.update_config({"session_filter": "sometimes"}, persist=False)
        cfg = mon.update_config({"custom_keywords": ["  Cyberattack ", "x", "cyberattack"]}, persist=False)["config"]
        self.assertEqual(cfg["custom_keywords"], ["cyberattack"])
        self.assertFalse(cfg["enabled"])  # opt-in by default

    def test_endpoints(self):
        from fastapi.testclient import TestClient
        import web_server

        client = TestClient(web_server.app, headers=_gem_session_headers())
        res = client.get("/api/news_alerts")
        self.assertEqual(res.status_code, 200)
        self.assertIn("config", res.json()["news_monitor"])
        self.assertIn("news_monitor", client.get("/api/alerts").json())

        with patch.object(web_server.NEWS_ALERT_MONITOR, "update_config", return_value={"config": {"enabled": True, "interval_sec": 900}}) as up:
            ok = client.post("/api/news_alerts/config", json={"enabled": True})
        self.assertEqual(ok.status_code, 200)
        up.assert_called_once_with({"enabled": True}, persist=True)
        with patch.object(web_server.NEWS_ALERT_MONITOR, "update_config", side_effect=ValueError("Unknown news alert config key(s): ['x']")):
            self.assertEqual(client.post("/api/news_alerts/config", json={"x": 1}).status_code, 422)
        self.assertEqual(client.post("/api/news_alerts/config", content=b"not json").status_code, 422)

        with patch.object(web_server.NEWS_ALERT_MONITOR, "run_once", return_value={"status": "OK", "new": 2}) as run:
            out = client.post("/api/news_alerts/run")
        self.assertEqual(out.status_code, 200)
        self.assertEqual(out.json()["outcome"]["new"], 2)
        run.assert_called_once_with(force=True)

    def test_watch_context_has_no_financial_fields(self):
        import web_server

        class _Svc:
            def get_portfolio_basket(self):
                return {"portfolio": [{"ticker": "NVDA", "shares": 10, "wac": 100}, {"ticker": "OLD", "shares": 0, "wac": 5}]}

            def get_watchlist(self):
                return ["PLTR"]

        with patch.object(web_server, "get_persistence_service", return_value=_Svc()):
            ctx = web_server._news_watch_context()
        self.assertEqual(ctx["held"], ["NVDA"])
        self.assertEqual(ctx["watch"], ["PLTR"])
        self.assertEqual(set(ctx), {"held", "watch", "names", "ciks"})
        self.assertNotIn("100", json.dumps(ctx))


def _rss(*titles):
    items = "".join(
        f"<item><title>{t}</title><link>https://news.example.com/{abs(hash(t))}</link></item>" for t in titles
    )
    return f'<?xml version="1.0"?><rss><channel>{items}</channel></rss>'


class TestStoryGrouping(NewsMonitorTestBase):
    """Near-duplicate grouping: one alert per ticker per story within the window; escalations re-alert."""

    def _grouping_monitor(self, torque_by_word, clock):
        self.feed = {"NVDA": _rss(), "macro": _rss()}

        def fetch(url, headers):
            if "headline?s=NVDA" in url:
                return 200, self.feed["NVDA"]
            if "federalreserve" in url:
                return 200, self.feed["macro"]
            return 200, _rss()

        def invoker(model, prompt, key):
            items = json.loads(prompt.split("NEWS_ITEMS_JSON:\n", 1)[1])
            out = []
            for it in items:
                torque = next((v for w, v in torque_by_word.items() if w in it["headline"]), 7)
                tickers = ["NVDA"] if "NVIDIA" in it["headline"] else []
                out.append({"id": it["id"], "torque_score": torque, "affected_tickers": tickers,
                            "direction": "bullish", "one_line_summary": it["headline"][:80]})
            return json.dumps({"items": out})

        mon = NewsAlertMonitor(
            alert_monitor=self.alerts, state_path=self.state_path, fetcher=fetch, gemini_invoker=invoker,
            api_key_loader=lambda: "AIza-test", finnhub_key_loader=lambda: None,
            watch_context_provider=lambda: {"held": ["NVDA"], "watch": []}, clock=lambda: clock[0],
        )
        mon.update_config({"feeds": {f: False for f in ("whitehouse", "fda_press", "sec_8k", "trade_policy", "presidential")},
                           "tier2_threshold": 1}, persist=False)
        return mon

    def _news_events(self):
        return [e for e in self.alerts.get_dashboard_payload()["events"] if e["source"] == "news_monitor"]

    def test_burst_on_one_ticker_raises_one_alert_with_related_count(self):
        clock = [IN_SESSION_TS]
        mon = self._grouping_monitor({"Phase 3": 9, "filing": 7, "runway": 6}, clock)
        self.feed["NVDA"] = _rss("NVIDIA reports positive Phase 3 data", "NVIDIA targets FDA filing",
                                 "NVIDIA cash runway into 2030")
        res = mon.run_once()
        self.assertEqual(res["alerts_emitted"], 1)
        self.assertEqual(res["grouped"], 2)
        events = self._news_events()
        self.assertEqual(len(events), 1)
        self.assertIn("Phase 3", events[0]["message"])  # strongest item of the burst becomes the alert
        self.assertEqual(events[0]["related_count"], 2)
        hits = mon.get_status()["recent_hits"]
        self.assertEqual(sum(1 for h in hits if h.get("grouped")), 2)
        self.assertEqual(len({h["story_id"] for h in hits}), 1)

    def test_later_cycle_groups_into_story_even_after_ack(self):
        clock = [IN_SESSION_TS]
        mon = self._grouping_monitor({"Phase 3": 9}, clock)
        self.feed["NVDA"] = _rss("NVIDIA reports positive Phase 3 data")
        mon.run_once()
        ev = self._news_events()[0]
        self.assertTrue(self.alerts.acknowledge_event(ev["event_id"]))

        clock[0] += 2 * 3600
        self.feed["NVDA"] = _rss("NVIDIA analysts react to trial data")
        res = mon.run_once()
        self.assertEqual(res["alerts_emitted"], 0)
        self.assertEqual(res["grouped"], 1)
        events = self._news_events()
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["acknowledged"])  # grouping never un-acknowledges
        self.assertEqual(events[0]["related_count"], 1)

        # Story state survives a restart.
        restarted = self._grouping_monitor({}, clock)
        self.feed["NVDA"] = _rss("NVIDIA shares extend gains")
        clock[0] += 600
        self.assertEqual(restarted.run_once()["grouped"], 1)

    def test_escalation_and_window_expiry_raise_new_alerts(self):
        clock = [IN_SESSION_TS]
        mon = self._grouping_monitor({"upgrade": 6, "acquisition": 9, "contract": 7}, clock)
        self.feed["NVDA"] = _rss("NVIDIA broker upgrade")
        mon.run_once()
        clock[0] += 3600
        self.feed["NVDA"] = _rss("NVIDIA agrees acquisition")  # 9 >= 6 + 2 -> escalation
        self.assertEqual(mon.run_once()["alerts_emitted"], 1)
        self.assertEqual(len(self._news_events()), 2)

        clock[0] += 7 * 3600  # past the default 6h window
        self.feed["NVDA"] = _rss("NVIDIA wins contract")
        self.assertEqual(mon.run_once(force=True)["alerts_emitted"], 1)
        self.assertEqual(len(self._news_events()), 3)

        mon.update_config({"story_window_hours": 24}, persist=False)
        clock[0] += 8 * 3600
        self.feed["NVDA"] = _rss("NVIDIA contract details emerge")
        self.assertEqual(mon.run_once(force=True)["grouped"], 1)

    def test_untickered_items_group_only_on_strong_headline_overlap(self):
        clock = [IN_SESSION_TS]
        mon = self._grouping_monitor({}, clock)
        self.feed["macro"] = _rss("Fed announces emergency rate cut of 50 basis points",
                                  "Fed announces emergency rate cut of 50 bps today",
                                  "Treasury unveils new sanctions on chip exporters")
        res = mon.run_once()
        self.assertEqual(res["alerts_emitted"], 2)
        self.assertEqual(res["grouped"], 1)

    def test_story_window_config_validation(self):
        mon = self._monitor()
        self.assertEqual(mon.update_config({"story_window_hours": 0}, persist=False)["config"]["story_window_hours"], 1)
        self.assertEqual(mon.update_config({"story_window_hours": 99}, persist=False)["config"]["story_window_hours"], 24)
        self.assertEqual(nam.story_tokens("Fed's rates cuts and the Fed"), ["fed", "rate", "cut"])

    def test_bump_external_event(self):
        ev = self.alerts.record_external_event(source="news_monitor", dedupe_key="k1", message="m")
        self.assertTrue(self.alerts.bump_external_event(source="news_monitor", dedupe_key="k1", related_count=3))
        self.assertEqual(self._news_events()[0]["related_count"], 3)
        self.assertFalse(self.alerts.bump_external_event(source="news_monitor", dedupe_key="missing", related_count=1))
        self.assertFalse(self._news_events()[0]["acknowledged"])
        self.assertEqual(ev["severity"], "info")

    def test_stale_articles_skipped_while_fresh_and_dateless_alert(self):
        from datetime import timezone
        now_dt = datetime.fromtimestamp(IN_SESSION_TS, tz=timezone.utc)
        fresh_pub = datetime.fromtimestamp(IN_SESSION_TS - 30 * 60, tz=timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        stale_pub = datetime.fromtimestamp(IN_SESSION_TS - 18 * 3600, tz=timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
        mixed_rss = f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Fed</title>
<item><title>Old tariff headline from yesterday</title>
<link>https://example.com/old-tariff</link>
<description>Stale tariff story.</description>
<pubDate>{stale_pub}</pubDate></item>
<item><title>Fresh FOMC emergency rate cut statement</title>
<link>https://example.com/fresh-fomc</link>
<description>Federal funds rate lowered.</description>
<pubDate>{fresh_pub}</pubDate></item>
<item><title>Dateless tariff executive order update</title>
<link>https://example.com/dateless-tariff</link>
<description>No pubDate element.</description></item>
</channel></rss>"""
        self.assertTrue(now_dt.tzinfo is not None)
        mon = self._monitor(routes={
            "federalreserve.gov": (200, mixed_rss),
            "sec.gov/cgi-bin/browse-edgar": (200, '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"></feed>'),
            "headline?s=": (200, YAHOO_EMPTY),
        })
        mon.update_config({"tier2_threshold": 1, "alert_threshold": 5}, persist=False)
        res = mon.run_once()
        self.assertEqual(res["stale_skipped"], 1)
        self.assertEqual(res["new"], 2)
        titles = {h["title"] for h in mon.get_status()["recent_hits"]}
        self.assertNotIn("Old tariff headline from yesterday", titles)
        self.assertIn("Fresh FOMC emergency rate cut statement", titles)
        self.assertIn("Dateless tariff executive order update", titles)
        # Re-running sees the stale hash as already seen so it is never re-processed
        res2 = mon.run_once()
        self.assertEqual(res2["stale_skipped"], 0)
        self.assertEqual(res2["new"], 0)
        # Config validation clamps max_article_age_hours to 1..48
        self.assertEqual(mon.update_config({"max_article_age_hours": 0}, persist=False)["config"]["max_article_age_hours"], 1)
        self.assertEqual(mon.update_config({"max_article_age_hours": 99}, persist=False)["config"]["max_article_age_hours"], 48)


if __name__ == "__main__":
    unittest.main()
