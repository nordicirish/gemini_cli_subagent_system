// "My holdings" and "My watchlist" above the terminal's own lists, plus break-even and stop lines on the charts. Read-only: the
// data comes from the GEM dashboard (lib/holdings.js) and is never saved with your layout.
// "To dashboard" on a paper trade opens the dashboard's trade form filled in; you record it there.
import { api, esc, fmtPct, fmtPrice, ticker } from "./api.js";

const DASHBOARD = "http://127.0.0.1:8000/";
const DASHED = 2; // LightweightCharts.LineStyle.Dashed

export class Holdings {
  constructor(app) {
    this.app = app;
    this.rows = [];
    this.watchlist = [];
    this.quotes = {};
    this.fib = {};
  }

  start() {
    document.addEventListener("click", (e) => {
      const trade = e.target.closest("[data-to-dashboard]")?.dataset.toDashboard;
      if (trade) this.toDashboard(trade);
    });
    this.refresh();
    setInterval(() => this.refresh(), 30000);
  }

  async refresh() {
    try {
      const { holdings, watchlist = [], fib = {} } = await api.get("/api/holdings");
      this.rows = holdings;
      this.fib = fib;
      // A stock you hold is already listed under "My holdings".
      this.watchlist = watchlist.filter((s) => !holdings.some((h) => h.symbol === s));
    } catch {
      this.rows = [];
      this.watchlist = [];
      this.fib = {};
    }
    this.drawList(document.querySelector("#holdRows"));
    for (const pane of this.app.panes) {
      this.drawLines(pane);
      pane.refreshFib();
    }
  }

  symbols() {
    return [...this.rows.map((h) => h.symbol), ...this.watchlist];
  }

  drawList(box, quotes = this.quotes) {
    this.quotes = quotes;
    if (!box) return;
    const current = this.app.active?.cfg.symbol;
    const line = (symbol, tip, price, pct) =>
      `<div class="wl-row ${symbol === current ? "current" : ""}" data-sym="${esc(symbol)}" title="${esc(tip)}"><span class="sym">${esc(ticker(symbol))}</span><span class="px">${fmtPrice(price)}</span><span class="chg ${pct == null ? "" : pct >= 0 ? "up" : "down"}">${fmtPct(pct)}</span></div>`;
    const held = (h) => {
      const price = this.app.prices[h.symbol];
      const gain = price && h.breakEven ? (price / h.breakEven - 1) * 100 : null;
      const tip = `${h.shares} shares, break-even ${fmtPrice(h.breakEven)}, stop ${fmtPrice(h.stop)}`;
      return line(h.symbol, tip, price, gain);
    };
    const watched = (symbol) => {
      const q = this.quotes[symbol];
      return line(symbol, "On your GEM dashboard watchlist", this.app.prices[symbol] ?? q?.price, q?.changePct);
    };
    const section = (title, note, tip, rows) =>
      rows.length ? `<div class="wl-list-head" title="${tip}">${title} <span class="muted">${note}</span></div>${rows.join("")}` : "";
    box.innerHTML =
      section("My holdings", "gain / loss", "From the GEM dashboard. The percentage is your gain or loss against break-even.", this.rows.map(held)) +
      section("My watchlist", "day change", "From the GEM dashboard. Edit it there. Stocks you hold are listed above.", this.watchlist.map(watched));
    box.onclick = (e) => {
      const sym = e.target.closest(".wl-row")?.dataset.sym;
      if (sym) this.app.setSymbol(sym);
    };
  }

  // US stocks only (the dashboard's trades are in USD), and never replay practice trades.
  tradeButton(t) {
    if (this.app.active?.replay || !t.symbol.startsWith("US:")) return "";
    const num = (v) => String(Number(v.toFixed(4)));
    const trade = new URLSearchParams({ side: t.side.toUpperCase(), ticker: ticker(t.symbol), shares: num(t.qty), price: num(t.price) });
    return `<button class="btn small" data-to-dashboard="${esc(trade)}" title="Fill in the dashboard's trade form. Nothing is recorded until you confirm it there.">To dashboard</button>`;
  }

  toDashboard(trade) {
    // Reuses the dashboard tab that opened this one. Only the part after # changes, so it doesn't reload.
    window.open(`${DASHBOARD}#trade?${trade}`, "gem-dashboard");
    this.app.toast("Trade form filled in on the dashboard tab. Check it there, then record it.");
  }

  drawLines(pane) {
    // A rebuilt series has already dropped its lines.
    if (pane.holdingSeries === pane.main) for (const l of pane.holdingLines) pane.main.removePriceLine(l);
    pane.holdingSeries = pane.main;
    pane.holdingLines = [];
    const h = !pane.replay && this.rows.find((r) => r.symbol === pane.cfg.symbol);
    if (!h || !pane.main) return;
    for (const [price, title, color] of [[h.breakEven, "Break-even", "#2962ff"], [h.stop, "Stop", "#f23645"]])
      if (price) pane.holdingLines.push(pane.main.createPriceLine({ price, title, color, lineWidth: 1, lineStyle: DASHED, axisLabelVisible: true }));
  }
}
