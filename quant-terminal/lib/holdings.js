// Your real holdings, read from the GEM dashboard on this computer when it's running. Display only:
// nothing is saved here, and nothing is sent back.

const DASHBOARD = "http://127.0.0.1:8000/api/chart_holdings";
const positive = (v) => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : null);

export async function holdings(url = DASHBOARD) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(8000) });
    if (!r.ok) return { available: false, holdings: [] };
    const rows = (await r.json()).holdings.map((h) => ({
      symbol: String(h.symbol),
      shares: positive(h.shares),
      breakEven: positive(h.break_even_usd),
      stop: positive(h.stop_usd),
    }));
    return { available: true, holdings: rows.filter((h) => h.shares && /^[A-Z0-9:.^=_-]{1,40}$/.test(h.symbol)) };
  } catch {
    return { available: false, holdings: [] }; // the dashboard isn't running
  }
}
