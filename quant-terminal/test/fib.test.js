import { test } from "node:test";
import assert from "node:assert/strict";
import { councilTargets, extensionPrice, fibTargets, findSwing, scanStart } from "../public/lib/fib.js";
import { FibTargets, labelled } from "../public/js/fib-targets.js";
import { compute } from "../public/lib/indicators.js";

const OPEN = Date.UTC(2026, 11, 21, 14, 30) / 1000;
const bar = (time, low, high, close = (low + high) / 2) => ({ time, open: close, high, low, close, volume: 1 });
// The UMAC session the dashboard's old fib chart showed: A 11.98, B 12.95, C 11.86, last 12.08.
const umac = [[12, 12.1], [11.98, 12.1], [12.3, 12.95], [12.2, 12.5], [11.86, 12], [12, 12.15]].map(([l, h], i) => bar(OPEN + i * 60, l, h, i === 5 ? 12.08 : undefined));

test("targets match the dashboard's old fib chart", () => {
  const { fibTargets: t, markers } = fibTargets(umac);
  assert.deepEqual(
    Object.fromEntries(t.levels.map((l) => [l.name, l.price.toFixed(2)])),
    { 0.236: "12.09", 0.382: "12.23", 0.5: "12.34", 0.618: "12.46", 0.786: "12.62", 1: "12.83", High: "12.95", 1.272: "13.09", 1.618: "13.43" },
  );
  assert.equal(t.next.name, "0.236", "the next target is the nearest one above the price");
  assert.deepEqual(markers.map((m) => [m.text, m.time]), [["A", umac[1].time], ["B", umac[2].time], ["C", umac[4].time]]);
});

test("the biggest rise is used even when the session low comes after the high", () => {
  const bars = [[10, 11], [10.5, 14], [8, 9], [8.5, 10], [8.2, 9]].map(([l, h], i) => bar(i * 60, l, h));
  assert.deepEqual(findSwing(bars), { a: 0, b: 1, c: 2 });
  assert.equal(findSwing([5, 4, 3].map((p, i) => bar(i, p, p))), null);
});

test("intraday charts scan the latest session only", () => {
  const day1 = Array.from({ length: 50 }, (_, i) => bar(OPEN - 86400 + i * 60, 1, 99));
  assert.equal(scanStart([...day1, ...umac], 120), 50);
  assert.equal(fibTargets([...day1, ...umac]).fibTargets.levels[0].price.toFixed(2), "12.09");
  assert.ok(fibTargets([...day1, ...umac.slice(0, 3)]).error, "waits for enough bars instead of using yesterday");
});

test("a market with no nightly break starts at midnight UTC; slower charts use the last bars", () => {
  const mins = Array.from({ length: 2000 }, (_, i) => bar(OPEN - (1999 - i) * 60, 1, 2));
  assert.equal(mins[scanStart(mins, 120)].time % 86400, 0);
  const days = Array.from({ length: 300 }, (_, i) => bar(i * 86400, 1, 2));
  assert.equal(scanStart(days, 120), 180);
});

test("it runs as an indicator, and copes with no bars", () => {
  assert.equal(compute("fib-targets", umac).fibTargets.next.name, "0.236");
  assert.ok(compute("fib-targets", []).error);
  assert.equal(extensionPrice(10, 12, 11, 0.5), 12);
});

test("the Council's levels are shown as given, with its own next level", () => {
  const levels = [{ ratio: "HOD", price: 12.95 }, { ratio: 0.236, price: 12.21 }, { ratio: 2.618, price: 14 }];
  const { fibTargets: t } = councilTargets(umac, { mode: "EXTENSION", next: 12.95, levels });
  assert.deepEqual(t.levels.map((l) => [l.name, l.price]), [["0.236", 12.21], ["High", 12.95], ["2.618", 14]]);
  assert.equal(t.next.name, "High", "not the nearest: the dashboard's choice");
  assert.equal(t.note, "Council targets");
  assert.equal(councilTargets(umac, { mode: "RETRACEMENT", next: null, levels }).fibTargets.note, "Council recovery levels");
});

test("a level the price has already passed is never called next", () => {
  const { fibTargets: t } = councilTargets(umac, { mode: "EXTENSION", next: 10, levels: [{ ratio: 1, price: 9 }, { ratio: 2.618, price: 10 }] });
  assert.equal(t.next, null);
  assert.equal(t.levels.length, 2);
});

test("the next target only stretches the price scale while the latest bar is on screen", () => {
  const ft = new FibTargets({ shown: new Array(3000) }, { levels: [], next: { price: 97 } });
  assert.equal(ft.autoscaleInfo(0, 100), null);
  assert.deepEqual(ft.autoscaleInfo(2900, 3005), { priceRange: { minValue: 97, maxValue: 97 } });
});

test("crowded labels give way to the next target", () => {
  const [a, b, c] = [{ name: "a" }, { name: "b" }, { name: "c" }];
  const rows = [{ level: a, y: 100 }, { level: b, y: 105 }, { level: c, y: 130 }];
  assert.deepEqual(labelled(rows, b).map((r) => r.level.name), ["b", "c"]);
  assert.deepEqual(labelled([], null), []);
});
