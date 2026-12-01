"""Vectorized GEX parity, cached-inventory publication, live-spot recompute, Yahoo 429 cooldown."""

import os
import random
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import fetch_stocks as fs  # noqa: E402
from yahoo_throttle import YAHOO_THROTTLE  # noqa: E402


def _reference_profile(symbol, spot_price, option_inventory, strike_oi_map, avg_vol=0):
    """The original per-contract scalar implementation (pre-vectorization), kept as the oracle."""
    def gamma(S, K, T, r, sigma):
        try:
            if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
                return 0.0
            d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
            g = norm.pdf(d1) / (S * sigma * np.sqrt(T))
            return 0.0 if (np.isnan(g) or np.isinf(g)) else float(g)
        except Exception:
            return 0.0

    def delta(S, K, T, r, sigma, t):
        if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
            return 0.0
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        return float(norm.cdf(d1)) if t == 'call' else (float(norm.cdf(d1) - 1.0) if t == 'put' else 0.0)

    magnet = max(strike_oi_map, key=lambda k: strike_oi_map.get(k, 0.0)) if strike_oi_map else 0.0
    r = 0.045
    net_gex = net_delta = 0.0
    for o in option_inventory:
        term = gamma(spot_price, o['K'], o['T'], r, o['sigma']) * o['oi'] * (spot_price ** 2)
        d = delta(spot_price, o['K'], o['T'], r, o['sigma'], o['type'])
        if o['type'] == 'call':
            net_gex += term
        else:
            net_gex -= term
        net_delta += (-d * o['oi'] * 100)
    final_gex = net_gex / (avg_vol * spot_price) if avg_vol and avg_vol > 0 else net_gex / (100_000_000 * spot_price)
    low, high, steps = spot_price * 0.5, spot_price * 1.5, 100
    step = (high - low) / steps
    prices = [low + i * step for i in range(steps + 1)]
    vals = []
    for p in prices:
        g = 0.0
        for o in option_inventory:
            t = gamma(p, o['K'], o['T'], r, o['sigma']) * o['oi'] * (p ** 2)
            g = g + t if o['type'] == 'call' else g - t
        vals.append(g)
    flip = 0.0
    for i in range(len(vals) - 1):
        if (vals[i] > 0 and vals[i + 1] < 0) or (vals[i] < 0 and vals[i + 1] > 0):
            y1, y2, x1, x2 = vals[i], vals[i + 1], prices[i], prices[i + 1]
            flip = x1 - y1 * (x2 - x1) / (y2 - y1) if (y2 - y1) != 0 else x1
            break
    p_up = spot_price * 1.01
    gex_up = 0.0
    for o in option_inventory:
        t = gamma(p_up, o['K'], o['T'], r, o['sigma']) * o['oi'] * (p_up ** 2)
        gex_up = gex_up + t if o['type'] == 'call' else gex_up - t
    slope = (gex_up - net_gex) / (p_up - spot_price)
    if avg_vol and avg_vol > 0:
        slope = slope / (avg_vol * spot_price)
    bound = 0.05 if symbol in ('SPY', 'QQQ', 'IWM', 'DIA') else 0.15
    if flip > 0 and abs(flip - spot_price) / spot_price > bound:
        flip = 0.0
    prox = (spot_price - flip) / spot_price if flip > 0 else 0.0
    return {'net_gex': final_gex, 'flip_price': flip, 'inventory_velocity_delta': net_delta,
            'gex_slope': slope, 'flip_proximity_percent': prox, 'strike_oi_magnet': magnet}


def _random_inventory(rng, spot, n):
    inv, oi_map = [], {}
    for _ in range(n):
        k = round(spot * rng.uniform(0.6, 1.4), 1)
        oi = float(rng.randint(1, 5000))
        inv.append({'K': k, 'T': rng.choice([0.001, 0.01, 0.05, 0.2]), 'sigma': rng.uniform(0.06, 1.5),
                    'oi': oi, 'type': rng.choice(['call', 'put'])})
        oi_map[k] = oi_map.get(k, 0.0) + oi
    return inv, oi_map


class TestVectorizedGexParity(unittest.TestCase):
    def test_matches_original_scalar_implementation_exactly(self):
        rng = random.Random(20261201)
        for case in range(12):  # the scalar oracle is slow by design; 12 mixed cases suffice
            spot = rng.uniform(5, 600)
            inv, oi_map = _random_inventory(rng, spot, rng.randint(1, 60))
            sym = rng.choice(['SPY', 'NVDA'])
            avg_vol = rng.choice([0, 3_000_000])
            with self.subTest(case=case):
                self.assertEqual(
                    fs._compute_gex_profile_from_inventory(sym, spot, inv, oi_map, avg_vol),
                    _reference_profile(sym, spot, inv, oi_map, avg_vol),
                )

    def test_invalid_contracts_and_empty_inventory(self):
        inv = [{'K': 0.0, 'T': 0.1, 'sigma': 0.3, 'oi': 10.0, 'type': 'call'},
               {'K': 100.0, 'T': 0.0, 'sigma': 0.3, 'oi': 10.0, 'type': 'put'},
               {'K': 100.0, 'T': 0.1, 'sigma': 0.3, 'oi': 10.0, 'type': 'other'}]
        self.assertEqual(fs._compute_gex_profile_from_inventory('X', 100.0, inv, {100.0: 20.0}),
                         _reference_profile('X', 100.0, inv, {100.0: 20.0}))
        self.assertEqual(fs._compute_gex_profile_from_inventory('X', 100.0, [], {}),
                         _reference_profile('X', 100.0, [], {}))


class _GexTicker:
    ticker = "IWM"
    options = ["2026-12-18"]
    fast_info = SimpleNamespace(three_month_average_volume=30_000_000)

    def __init__(self, fail=None):
        self.fail = fail
        self.calls = 0

    def option_chain(self, exp):
        self.calls += 1
        if self.fail:
            raise self.fail
        calls = pd.DataFrame([{"strike": 200.0, "openInterest": 500, "volume": 1, "impliedVolatility": 0.3},
                              {"strike": 205.0, "openInterest": 800, "volume": 1, "impliedVolatility": 0.28}])
        puts = pd.DataFrame([{"strike": 195.0, "openInterest": 400, "volume": 1, "impliedVolatility": 0.32}])
        return SimpleNamespace(calls=calls, puts=puts)


class _CacheCase(unittest.TestCase):
    def setUp(self):
        fs.cache.clear()
        YAHOO_THROTTLE.reset()
        self._tickers = patch.object(fs, "ALL_TICKERS", ["IWM"])
        self._tickers.start()
        self._seed_spot(200.0)

    def tearDown(self):
        self._tickers.stop()
        fs.cache.clear()
        YAHOO_THROTTLE.reset()

    def _seed_spot(self, price, freshness="CURRENT"):
        fs.cache.prices["IWM"] = price
        fs.cache.price_validity["IWM"] = "VALID"
        fs.cache.freshness["IWM"] = freshness
        fs.cache.observation_times["IWM"] = "2026-12-01T16:00:00Z"
        fs.cache.retrieval_times["IWM"] = "2026-12-01T16:00:01Z"

    def _acquire(self, ticker=None):
        snap = {"price": fs.cache.prices["IWM"], "observation_time": fs.cache.observation_times["IWM"],
                "retrieval_time": fs.cache.retrieval_times["IWM"]}
        return fs._acquire_options_gex_raw("IWM", ticker_obj=ticker or _GexTicker(),
                                           spot_price=fs.cache.prices["IWM"], spot_snapshot=snap)


class TestInventoryAndLiveRecompute(_CacheCase):
    def test_publication_path_stores_inventory_for_live_recompute(self):
        res = self._acquire()
        work = fs.WorkResult(key=fs.WorkKey(fs.WorkType.OPTIONS_GEX.value, "IWM"), sequence=1, data=res.data)
        sym, updates = fs._build_gex_cache_candidate(work, now_ts=res.data["fetched_at"])
        fs._publish_market_data_candidate(sym, updates)
        stored = fs.cache.gex_inventory["IWM"]
        self.assertEqual(len(stored["options"]), res.data["contract_count"])
        self.assertEqual(stored["fetched_at"], fs.cache.last_gex_fetch["IWM"])

    def test_candidate_publishes_validated_inventory(self):
        res = self._acquire()
        inv = res.data["inventory"]
        self.assertEqual(len(inv["options"]), res.data["contract_count"])
        self.assertTrue(all("exp_ts" in o for o in inv["options"]))
        clean = fs._validate_gex_inventory(inv, res.data["contract_count"], res.data["fetched_at"])
        self.assertEqual(len(clean["options"]), 3)
        self.assertEqual(clean["avg_vol"], 30_000_000.0)
        for bad in ({"options": inv["options"][:1], "strike_oi_map": {}, "avg_vol": 0},
                    {"options": [dict(inv["options"][0], sigma=float("nan"))] + inv["options"][1:],
                     "strike_oi_map": {}, "avg_vol": 0},
                    {"options": [dict(inv["options"][0], type="future")] + inv["options"][1:],
                     "strike_oi_map": {}, "avg_vol": 0}):
            with self.assertRaises(ValueError):
                fs._validate_gex_inventory(bad, res.data["contract_count"], res.data["fetched_at"])
        self.assertIsNone(fs._validate_gex_inventory(None, 3, 1.0))

    def _seed_inventory(self, fetched_at):
        res = self._acquire()
        fs.cache.gex_inventory["IWM"] = fs._validate_gex_inventory(
            res.data["inventory"], res.data["contract_count"], fetched_at)
        fs.cache.gex["IWM"] = dict(res.data["gex_profile"])
        fs.cache.gex_cache["IWM"] = dict(res.data["gex_profile"])
        fs.cache.last_gex_fetch["IWM"] = fetched_at
        return res.data["gex_profile"]

    def test_recompute_tracks_live_spot_without_requests(self):
        t0 = fs.t_time.time()
        before = self._seed_inventory(t0)
        self._seed_spot(208.0)
        with patch.object(_GexTicker, "option_chain", side_effect=AssertionError("no network")):
            self.assertEqual(fs.recompute_live_gex(["IWM"], now_ts=t0 + 60.0), 1)
        after = fs.cache.gex["IWM"]
        self.assertEqual(after, fs.cache.gex_cache["IWM"])
        self.assertNotEqual(after["net_gex"], before["net_gex"], "GEX moves with spot")
        self.assertEqual(fs.cache.last_gex_fetch["IWM"], t0, "chain fetch time unchanged")

    def test_recompute_skips_unactionable_inactive_or_old(self):
        t0 = fs.t_time.time()
        before = self._seed_inventory(t0)
        self._seed_spot(208.0, freshness="HISTORICAL")  # after hours: keep last published GEX
        self.assertEqual(fs.recompute_live_gex(["IWM"], now_ts=t0 + 60.0), 0)
        self._seed_spot(208.0)
        self.assertEqual(fs.recompute_live_gex(["IWM"], now_ts=t0 + fs.GEX_REFRESH_TTL_SECONDS), 0)
        with patch.object(fs, "ALL_TICKERS", ["SPY"]):
            self.assertEqual(fs.recompute_live_gex(["IWM"], now_ts=t0 + 60.0), 0)
        self.assertEqual(fs.cache.gex["IWM"], before)

    def test_chain_refetch_interval_is_15_minutes(self):
        self.assertEqual(fs.GEX_CHAIN_REFRESH_SECONDS, 900)
        self.assertLess(fs.GEX_CHAIN_REFRESH_SECONDS, fs.GEX_REFRESH_TTL_SECONDS)


class TestGexYahooCooldown(_CacheCase):
    def test_429_starts_cooldown_and_blocks_further_requests(self):
        rate_err = type("YFRateLimitError", (Exception,), {})("Too Many Requests. Rate limited.")
        with self.assertRaises(Exception):
            self._acquire(_GexTicker(fail=rate_err))
        self.assertTrue(YAHOO_THROTTLE.cooling_down())
        quiet = _GexTicker()
        with self.assertRaises(Exception):
            self._acquire(quiet)
        self.assertEqual(quiet.calls, 0, "no Yahoo request while cooling down")

    def test_generic_errors_do_not_start_cooldown(self):
        with self.assertRaises(ValueError):
            self._acquire(_GexTicker(fail=RuntimeError("options rate limit")))
        self.assertFalse(YAHOO_THROTTLE.cooling_down())


if __name__ == "__main__":
    unittest.main()
