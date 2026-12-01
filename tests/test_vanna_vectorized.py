"""Vectorized vanna/charm/GEX exposures match the original per-contract loop exactly."""

import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from colab_workers import vol_surface_worker as w  # noqa: E402


def _oracle_totals(s, chains, r=w.DEFAULT_RISK_FREE_RATE):
    """The original scalar exposure loop (pre-vectorization) as the reference."""
    selected = sorted((ex for ex in chains if 0.5 <= float(ex.get("dte") or 0.0) <= w.MAX_DTE),
                      key=lambda x: float(x.get("dte") or 999.0))[:w.MAX_EXPIRIES]
    gex = vanna = charm = 0.0
    strike_gex = {}
    for ex in selected:
        t_years = max(float(ex["dte"]) / 365.0, 1.0 / 365.0)
        for opt_type, sign in (("calls", 1.0), ("puts", -1.0)):
            for row in ex.get(opt_type) or ():
                k = float(row.get("strike") or 0.0)
                iv_raw = float(row.get("impliedVolatility") or 0.0)
                oi = float(row.get("openInterest") or 0.0)
                if k <= 0.0 or iv_raw <= 0.0 or not (math.isfinite(k) and math.isfinite(iv_raw) and math.isfinite(oi)):
                    continue
                iv = max(0.01, min(5.0, iv_raw / 100.0 if iv_raw > 5.0 else iv_raw))
                if oi <= 0.0:
                    continue
                g = w.black_scholes_greeks(s, k, t_years, iv, r=r, option_type=opt_type[:-1])
                gc = sign * g["gamma"] * oi * 100.0 * (s * s) * 0.01 / 1_000_000.0
                gex += gc
                vanna += sign * g["vanna"] * oi * 100.0 * s * 0.01 / 1_000_000.0
                charm += sign * g["charm"] * oi * 100.0 / 1_000_000.0
                strike_gex[k] = strike_gex.get(k, 0.0) + gc
    return gex, vanna, charm, strike_gex


def _random_chains(rng, spot):
    chains = []
    for dte in sorted(rng.sample([1, 3, 7, 14, 30, 45, 60, 89, 120], 5)):
        legs = {}
        for side in ("calls", "puts"):
            legs[side] = [{
                "strike": round(spot * rng.uniform(0.5, 1.5), 1),
                "impliedVolatility": rng.choice([rng.uniform(0.05, 2.0), rng.uniform(6, 150), 0.0]),
                "openInterest": rng.choice([0, rng.randint(1, 9000)]),
            } for _ in range(rng.randint(0, 25))]
        chains.append({"dte": float(dte), **legs})
    return chains


class TestVectorizedExposures(unittest.TestCase):
    def test_totals_match_scalar_loop_exactly(self):
        rng = random.Random(1201)
        for case in range(40):
            spot = rng.uniform(3, 900)
            chains = _random_chains(rng, spot)
            selected = w._select_expiries(chains)
            slices = [w._parse_slice(ex, spot) for ex in selected]
            parts = [w._greeks_vec(spot, sl["k"], sl["t_years"], sl["iv"], w.DEFAULT_RISK_FREE_RATE)
                     for sl in slices if sl["k"]]
            with self.subTest(case=case):
                gex, vanna, charm, strike_gex = _oracle_totals(spot, chains)
                exp = w._dealer_exposures(spot, slices, w.DEFAULT_RISK_FREE_RATE)
                self.assertEqual(exp["net_gex_multi_expiry"], round(max(-1e6, min(1e6, gex)), 4))
                self.assertEqual(exp["vanna_exposure"], round(max(-1e6, min(1e6, vanna)), 4))
                self.assertEqual(exp["charm_decay_bias"], round(max(-1e6, min(1e6, charm)), 4))
                self.assertEqual(len(parts), sum(1 for sl in slices if sl["k"]))

    def test_per_contract_greeks_match_scalar_function(self):
        rng = random.Random(7)
        ks = [rng.uniform(1, 500) for _ in range(200)] + [0.0, -5.0]
        ivs = [rng.uniform(0.01, 5.0) for _ in range(len(ks))]
        for t_years in (1.0 / 365.0, 0.05, 0.3):
            g, v, c = w._greeks_vec(150.0, ks, t_years, ivs, w.DEFAULT_RISK_FREE_RATE)
            for i, (k, iv) in enumerate(zip(ks, ivs)):
                ref = w.black_scholes_greeks(150.0, k, t_years, iv)
                self.assertEqual((g[i], v[i], c[i]), (ref["gamma"], ref["vanna"], ref["charm"]))

    def test_live_exposures_equal_full_surface_fields(self):
        rng = random.Random(99)
        spot = 210.0
        chains = _random_chains(rng, spot)
        for live_spot in (spot, spot * 1.03, spot * 0.97):
            full = w.compute_ticker_vol_surface(live_spot, chains)
            live = w.compute_dealer_exposures(live_spot, chains)
            if full is None:
                continue
            for key, value in live.items():
                self.assertEqual(full[key], value, key)
        self.assertIsNone(w.compute_dealer_exposures(0.0, chains))
        self.assertIsNone(w.compute_dealer_exposures(spot, []))


if __name__ == "__main__":
    unittest.main()
