// Your real holdings, watchlist and the Council's fib levels, read from the GEM dashboard on this computer when it's running. Display only:
// nothing is saved here, and nothing is sent back.

const DASHBOARD = "http://127.0.0.1:8000/api/chart_holdings";
const NONE = { available: false, holdings: [], watchlist: [], fib: {} };
const usable = (symbol) => /^[A-Z0-9:.^=_-]{1,40}$/.test(symbol);
const positive = (v) => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : null);

// { symbol: { mode, next, levels: [{ ratio, price }] } }, keeping only usable prices.
function fibLevels(fib) {
  const out = {};
  for (const [symbol, f] of Object.entries(fib || {})) {
    const levels = (f.levels || []).map((l) => ({ ratio: l.ratio === "HOD" ? "HOD" : positive(l.ratio), price: positive(l.price) })).filter((l) => l.ratio && l.price);
    if (usable(symbol) && levels.length) out[symbol] = { mode: f.mode === "RETRACEMENT" ? "RETRACEMENT" : "EXTENSION", next: positive(f.next), levels };
  }
  return out;
}

export async function holdings(url = DASHBOARD) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(8000) });
    if (!r.ok) return NONE;
    const body = await r.json();
    const rows = body.holdings.map((h) => ({
      symbol: String(h.symbol),
      shares: positive(h.shares),
      breakEven: positive(h.break_even_usd),
      stop: positive(h.stop_usd),
    }));
    return { available: true, holdings: rows.filter((h) => h.shares && usable(h.symbol)), watchlist: (body.watchlist || []).map(String).filter(usable), fib: fibLevels(body.fib) };
  } catch {
    return NONE; // the dashboard isn't running
  }
}
