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
  ], watchlist: ['US:NVDA', '<img>'],
    fib: { 'US:NVDA': { mode: 'EXTENSION', next: 12.5, levels: [{ ratio: 'HOD', price: 12.5 }, { ratio: 0.5, price: 0 }] }, '<b>': { levels: [{ ratio: 1, price: 1 }] }, 'US:NONE': { levels: [] } } }));
  assert.deepEqual(r, { available: true, holdings: [{ symbol: 'US:AAPL', shares: 3, breakEven: 100.5, stop: null }], watchlist: ['US:NVDA'], fib: { 'US:NVDA': { mode: 'EXTENSION', next: 12.5, levels: [{ ratio: 'HOD', price: 12.5 }] } } });
  assert.deepEqual((await from(200, '{"holdings":[]}')).watchlist, [], 'an older dashboard sends no watchlist');
});

test('no dashboard, or a broken reply, means no holdings', async () => {
  const none = { available: false, holdings: [], watchlist: [], fib: {} };
  assert.deepEqual(await from(500, ''), none);
  assert.deepEqual(await from(200, '{}'), none);
  assert.deepEqual(await holdings('http://127.0.0.1:1/'), none);
});

test('the dashboard watchlist is listed below holdings, without the stocks you hold', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({
    holdings: [{ symbol: 'US:AAPL', shares: 3, breakEven: 100, stop: 90 }],
    watchlist: ['US:AAPL', 'US:NVDA', 'US:MU'],
  })));
  const box = {};
  globalThis.document = { querySelector: () => box };
  t.after(() => { delete globalThis.document; });
  const h = new Holdings({ panes: [], prices: { 'US:AAPL': 110 } });
  await h.refresh();
  assert.deepEqual(h.symbols(), ['US:AAPL', 'US:NVDA', 'US:MU']);
  h.drawList(box, { 'US:NVDA': { price: 50, changePct: -2 } });
  const [held, watched] = box.innerHTML.split('My watchlist');
  assert.match(held, /My holdings.*data-sym="US:AAPL".*\+10\.00%/);
  assert.match(watched, /data-sym="US:NVDA".*50\.00.*class="chg down">-2\.00%.*data-sym="US:MU"/);
  assert.doesNotMatch(watched, /US:AAPL/);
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
