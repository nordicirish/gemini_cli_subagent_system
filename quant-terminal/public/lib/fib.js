// Trend-based Fibonacci extension targets: the up-move A (low) to B (high), projected from the
// pullback low C. Pure functions, shared by the Fib targets indicator and the drawing tool.
// councilTargets() shows the levels the GEM dashboard gives its Council instead.

export const FIB_TARGETS = [
  { ratio: 0.236, color: "#4fc3f7" },
  { ratio: 0.382, color: "#ffb74d" },
  { ratio: 0.5, color: "#fbc02d" },
  { ratio: 0.618, color: "#4caf50" },
  { ratio: 0.786, color: "#26a69a" },
  { ratio: 1, color: "#40c4ff" },
  { ratio: 1.272, color: "#e040fb" },
  { ratio: 1.618, color: "#ff5252" },
];
const DAY = 86400;
const MIN_BARS = 5;

export const extensionPrice = (a, b, c, ratio) => c + ratio * (b - a);

// Index of the first bar to scan. Charts up to 1h use the latest session, pre-market included: back
// to the last gap of 6 hours or more, or to midnight UTC in markets that never close that long.
// Slower charts use the last `length` bars.
export function scanStart(bars, length) {
  const n = bars.length;
  let step = Infinity;
  for (let i = Math.max(1, n - 20); i < n; i++) step = Math.min(step, bars[i].time - bars[i - 1].time);
  if (step > 3600) return Math.max(0, n - Math.max(MIN_BARS, length));
  const last = bars[n - 1].time;
  let i = n - 1;
  while (i > 0 && bars[i].time - bars[i - 1].time < 6 * 3600) {
    i--;
    if (last - bars[i].time >= DAY) return bars.findIndex((b) => b.time >= last - (last % DAY));
  }
  return i;
}

// The biggest rise from a low to a later high, then the lowest low since. Indexes into `bars`.
export function findSwing(bars, from = 0) {
  let low = from, a = -1, b = -1, best = 0;
  for (let i = from + 1; i < bars.length; i++) {
    const rise = bars[i].high - bars[low].low;
    if (rise > best) [a, b, best] = [low, i, rise];
    if (bars[i].low < bars[low].low) low = i;
  }
  if (b < 0) return null;
  let c = b;
  for (let i = b; i < bars.length; i++) if (bars[i].low < bars[c].low) c = i;
  return { a, b, c };
}

// Prices as a sorted list with their distance from the last close.
function measured(levels, last) {
  for (const l of levels) l.pct = (l.price / last - 1) * 100;
  return levels.sort((x, y) => x.price - y.price);
}

// `council` is { mode, next, levels: [{ ratio, price }] } from the dashboard. Its choice of next level is kept,
// unless the price has already passed it (the dashboard names the last level once every one is exceeded).
export function councilTargets(bars, council) {
  const last = bars.at(-1).close;
  const levels = measured(
    council.levels.map(({ ratio, price }) => ({
      name: ratio === "HOD" ? "High" : String(ratio),
      color: ratio === "HOD" ? "#ff5252" : FIB_TARGETS.find((t) => t.ratio === ratio)?.color || "#ab47bc",
      price,
    })),
    last,
  );
  const note = council.mode === "RETRACEMENT" ? "Council recovery levels" : "Council targets";
  return { fibTargets: { levels, next: levels.find((l) => l.price === council.next && l.price > last) || null, from: bars[scanStart(bars, 20)].time, note } };
}

export function fibTargets(bars, length = 120) {
  const from = bars.length ? scanStart(bars, length) : 0;
  if (bars.length - from < MIN_BARS) return { error: `needs ${MIN_BARS} bars in this session` };
  const s = findSwing(bars, from);
  if (!s) return { error: "no up-move to project yet" };
  const A = bars[s.a].low, B = bars[s.b].high, C = bars[s.c].low;
  const last = bars.at(-1).close;
  const levels = FIB_TARGETS.map(({ ratio, color }) => ({ name: String(ratio), color, price: extensionPrice(A, B, C, ratio) }));
  if (B > last) levels.push({ name: "High", color: "#ff5252", price: B });
  measured(levels, last);
  const next = levels.find((l) => l.price > last) || null;
  const mark = (i, text, below, color) => ({ time: bars[i].time, position: below ? "belowBar" : "aboveBar", shape: below ? "arrowUp" : "arrowDown", color, text });
  return {
    fibTargets: { levels, next, from: bars[s.b].time, note: "Automatic" },
    markers: [mark(s.a, "A", true, "#4caf50"), mark(s.b, "B", false, "#ff5252"), mark(s.c, "C", true, "#2962ff")],
  };
}
