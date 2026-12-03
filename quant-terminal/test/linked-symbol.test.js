import { test } from 'node:test';
import assert from 'node:assert/strict';
import { linkedSymbol } from '../public/js/api.js';

test('a link names the symbol to open', () => {
  assert.equal(linkedSymbol('?symbol=US:AAPL'), 'US:AAPL');
  assert.equal(linkedSymbol('?symbol=us%3Abrk.b'), 'US:BRK.B');
  assert.equal(linkedSymbol('?symbol=YAHOO%3A%5EFTSE'), 'YAHOO:^FTSE');
});

test('no symbol, or one with unexpected characters, opens nothing', () => {
  for (const s of ['', '?symbol=', '?symbol=%3Cb%3E', '?symbol=A%20B', '?symbol=A/B', `?symbol=${'A'.repeat(41)}`]) assert.equal(linkedSymbol(s), null, s);
});
