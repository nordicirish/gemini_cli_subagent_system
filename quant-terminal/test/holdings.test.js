import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { holdings } from '../lib/holdings.js';
import { Holdings } from '../public/js/holdings.js';

async function from(status, body) {
  const s = http.createServer((q, r) => { r.statusCode = status; r.end(body); });
  await new Promise((ok) => s.listen(0, '127.0.0.1', ok));
  try { return await holdings(`http://127.0.0.1:${s.address().port}/`); } finally { s.close(); s.closeAllConnections(); }
}

test('holdings come from the dashboard; unusable values are dropped', async () => {
  const r = await from(200, JSON.stringify({ holdings: [
    { symbol: 'US:AAPL', shares: 3, break_even_usd: 100.5, stop_usd: null },
    { symbol: 'US:ZERO', shares: 0, break_even_usd: 1, stop_usd: 1 },
    { symbol: '<img>', shares: 1, break_even_usd: 1, stop_usd: 1 },
  ] }));
  assert.deepEqual(r, { available: true, holdings: [{ symbol: 'US:AAPL', shares: 3, breakEven: 100.5, stop: null }] });
});

test('no dashboard, or a broken reply, means no holdings', async () => {
  const none = { available: false, holdings: [] };
  assert.deepEqual(await from(500, ''), none);
  assert.deepEqual(await from(200, '{}'), none);
  assert.deepEqual(await holdings('http://127.0.0.1:1/'), none);
});

test('only live US paper trades can be sent to the dashboard form', () => {
  const app = { panes: [], prices: {}, active: {} };
  const h = new Holdings(app);
  const t = { symbol: 'US:AAPL', side: 'buy', qty: 10.123456, price: 98.5 };
  assert.match(h.tradeButton(t), /side=BUY&amp;ticker=AAPL&amp;shares=10.1235&amp;price=98.5"/);
  assert.equal(h.tradeButton({ ...t, symbol: 'BINANCE:BTCUSDT' }), '');
  app.active.replay = {};
  assert.equal(h.tradeButton(t), '');
});

test('lines follow the chart symbol and are replaced, not stacked', () => {
  const live = new Set();
  const series = () => ({ createPriceLine: (o) => { live.add(o); return o; }, removePriceLine: (o) => live.delete(o) });
  const h = new Holdings({ panes: [], prices: {} });
  h.rows = [{ symbol: 'US:AAPL', shares: 3, breakEven: 100, stop: 90 }];
  const pane = { main: series(), cfg: { symbol: 'US:AAPL' } };
  h.drawLines(pane);
  h.drawLines(pane);
  assert.deepEqual([...live].map((l) => l.title), ['Break-even', 'Stop']);
  pane.replay = {};
  h.drawLines(pane);
  assert.equal(live.size, 0, 'today\'s levels are hidden in bar replay');
  pane.replay = null;
  pane.cfg.symbol = 'US:MSFT';
  h.drawLines(pane);
  assert.equal(live.size, 0);
});
