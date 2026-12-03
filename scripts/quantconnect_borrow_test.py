"""Does a high or rising cost to borrow a stock come before a short squeeze?

Paste this into a new Python project on quantconnect.com (free account) and run a backtest. It places no
trades. The answer is a short table in the backtest's Logs tab. It only prints averages, because
QuantConnect's terms do not allow exporting the underlying data.
"""

from AlgorithmImports import *

from array import array
from zlib import crc32

import numpy as np
import pandas as pd

SAMPLE = 5  # follow 1 in 5 eligible stocks, always the same ones
FIELDS = ["open", "high", "low", "close", "volume", "fee"]


def stock_days(days, values, last_day):
    """One row per volatile day of a stock, using only fees known the day before."""
    x = pd.DataFrame(np.array(values, dtype="float64").reshape(-1, len(FIELDS)), index=list(days), columns=FIELDS)
    x = x[~x.index.duplicated(keep="last")]
    if len(x) < 100:
        return None
    o, h, l, c = x["open"], x["high"], x["low"], x["close"]
    prev = c.shift()
    true_range = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    atr = (true_range.rolling(14).mean() / c * 100).shift()
    fee = x["fee"].where(x["fee"] > 0).ffill(limit=5).shift()  # zero means no data
    usual = fee.rolling(20, min_periods=10).median().shift()
    jumped = (fee >= 2 * usual) & (fee - usual >= 3)
    target = o * (1 + (h / o - 1).rolling(60).median().shift())

    def later(n):
        price = c.shift(-n)
        # A stock that stopped trading keeps its last price. The newest days have no outcome yet.
        return price if x.index[-1] >= last_day - 10 else price.fillna(c.iloc[-1])

    out = pd.DataFrame({
        "day": x.index, "atr": atr, "fee": fee, "jump": jumped.rolling(5, min_periods=1).max() > 0,
        "hit": h >= target, "past": (h / target - 1) * 100 / atr, "close": (c / target - 1) * 100,
        "hold5": (later(5) / target - 1) * 100,
        "surge": ((c / prev - 1) * 100 >= atr) & (x["volume"] >= 2 * x["volume"].rolling(20).mean().shift()),
        "f5": (later(5) / c - 1) * 100,
        "up": (h[::-1].rolling(5).max()[::-1].shift(-1) / c - 1) * 100 / atr,
        "down": (l[::-1].rolling(5).min()[::-1].shift(-1) / c - 1) * 100 / atr,
    }, index=x.index)
    return out[(out["atr"] > 4) & (out["atr"] < 40) & out["fee"].notna() & out["f5"].notna()]


def average(rows, column):
    """Average and its margin of error, counting each week once because stocks move together."""
    values = rows[column].clip(-60, 150)
    weeks = values.groupby(rows["day"] // 7).mean()
    margin = 2 * weeks.std() / np.sqrt(len(weeks)) if len(weeks) > 1 else np.nan
    return f"{values.mean():+.2f} (+/-{margin:.2f})"


def report(rows):
    rows = rows.copy()
    rows["f5"] = rows["f5"].clip(-60, 150)
    rows["extra5"] = rows["f5"] - rows.groupby("day")["f5"].transform("median")
    middle = rows["day"].median()
    groups = [("fee under 1%", rows["fee"] < 1), ("fee 1-5%", rows["fee"].between(1, 5, inclusive="left")),
              ("fee 5-20%", rows["fee"].between(5, 20, inclusive="left")), ("fee 20%+", rows["fee"] >= 20),
              ("fee just jumped", rows["jump"]), ("no jump", ~rows["jump"])]
    lines = []
    for title, part in (("1 SELL TARGET HIT", rows["hit"]), ("2 SURGE ON 2X VOLUME", rows["surge"]), ("3 ANY DAY", rows["day"] > 0)):
        lines.append(title)
        for name, group in groups:
            g = rows[part & group]
            if len(g) < 30:
                lines.append(f"{name}: only {len(g)} days")
            elif title.startswith("1"):
                lines.append(f"{name}: n={len(g)} ran 1+ ATR past target {(g['past'] > 1).mean() * 100:.1f}% | close vs target "
                             f"{average(g, 'close')} | held 5 days vs target {average(g, 'hold5')}")
            else:
                halves = [g.loc[h, "extra5"].mean() for h in (g["day"] < middle, g["day"] >= middle)]
                lines.append(f"{name}: n={len(g)} next 5 days vs typical {average(g, 'extra5')} | halves {halves[0]:+.2f} {halves[1]:+.2f} | "
                             f"rose 3+ ATR {(g['up'] >= 3).mean() * 100:.1f}% | fell 3+ ATR {(g['down'] <= -3).mean() * 100:.1f}%")
    return lines


class BorrowCostTest(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2018, 1, 1)
        self.set_cash(100000)
        self._picked = set()
        self._days = {}
        self._values = {}
        self.universe_settings.resolution = Resolution.DAILY
        self.universe_settings.fill_forward = False
        self.universe_settings.data_normalization_mode = DataNormalizationMode.SPLIT_ADJUSTED
        self.universe_settings.schedule.on(self.date_rules.month_start())
        self.add_universe(self._select)

    def _select(self, fundamental):
        chosen = []
        for f in fundamental:
            key = str(f.symbol.id)
            if key in self._picked or (
                crc32(key.encode()) % SAMPLE == 0 and f.price > 3 and f.dollar_volume > 5e6 and 0 < f.market_cap < 2e10
            ):
                self._picked.add(key)  # stays in, so a later collapse is counted too
                chosen.append(f.symbol)
        return chosen

    def on_securities_changed(self, changes):
        for security in changes.added_securities:
            security.set_shortable_provider(InteractiveBrokersShortableProvider())

    def on_data(self, data):
        for symbol, bar in data.bars.items():
            security = self.securities[symbol]
            fee = float(security.shortable_provider.fee_rate(security.symbol, bar.time)) * 100
            key = str(symbol.id)
            self._days.setdefault(key, array("i")).append(bar.time.toordinal())
            self._values.setdefault(key, array("f")).extend(
                [float(bar.open), float(bar.high), float(bar.low), float(bar.close), float(bar.volume), fee])

    def on_end_of_algorithm(self):
        if not self._days:
            self.log("No prices were received.")
            return
        last_day = max(d[-1] for d in self._days.values())
        parts = [stock_days(self._days[k], self._values[k], last_day) for k in self._days]
        parts = [p for p in parts if p is not None and len(p)]
        if not parts:
            self.log(f"No borrowing costs found for {len(self._days)} stocks.")
            return
        rows = pd.concat(parts, ignore_index=True)
        first, last = (pd.Timestamp.fromordinal(int(d)).date() for d in (rows["day"].min(), rows["day"].max()))
        self.log(f"{len(parts)} of {len(self._days)} stocks, {len(rows)} volatile days, {first} to {last}")
        for line in report(rows):
            self.log(line)
