// Draws the Fib targets indicator (lib/fib.js): a line per target from the swing high to the right edge.
import { fmtPct, fmtPrice } from "./api.js";

const GAP = 13; // pixels between labels

// Labels that fit without overlapping. The next target always gets one, then the nearest to it.
export function labelled(rows, next) {
  const kept = [];
  const nextY = rows.find((r) => r.level === next)?.y ?? rows[0]?.y;
  for (const r of [...rows].sort((p, q) => Math.abs(p.y - nextY) - Math.abs(q.y - nextY)))
    if (kept.every((k) => Math.abs(k.y - r.y) >= GAP)) kept.push(r);
  return kept;
}

export class FibTargets {
  constructor(pane, targets) {
    this.pane = pane;
    this.t = targets;
    this._view = {
      zOrder: () => "normal",
      renderer: () => ({
        draw: (target) => target.useMediaCoordinateSpace(({ context, mediaSize }) => this.draw(context, mediaSize)),
      }),
    };
  }
  attached({ series }) {
    this.series = series;
  }
  detached() {
    this.series = null;
  }
  updateAllViews() {}
  paneViews() {
    return [this._view];
  }
  // Keeps the next target in view while the latest bar is on screen, not when scrolled back in history.
  autoscaleInfo(start, end) {
    const p = this.t.next?.price;
    return p && end >= this.pane.shown.length - 1 ? { priceRange: { minValue: p, maxValue: p } } : null;
  }

  draw(ctx, size) {
    if (!this.series) return;
    const x = Math.max(0, this.pane.timeToX(this.t.from) ?? 0);
    const rows = this.t.levels
      .map((level) => ({ level, y: this.series.priceToCoordinate(level.price) }))
      .filter((r) => r.y != null && r.y >= 0 && r.y <= size.height);
    ctx.save();
    for (const { level, y } of rows) {
      const next = level === this.t.next;
      ctx.strokeStyle = level.color;
      ctx.lineWidth = next ? 2 : 1;
      ctx.setLineDash(next ? [] : [4, 3]);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(size.width, y);
      ctx.stroke();
    }
    ctx.textAlign = "right";
    ctx.textBaseline = "bottom";
    for (const { level, y } of labelled(rows, this.t.next)) {
      const next = level === this.t.next;
      ctx.font = `${next ? "700 " : ""}11px -apple-system, Segoe UI, Roboto, sans-serif`;
      ctx.fillStyle = level.color;
      ctx.fillText(`${next ? "Next: " : ""}${level.name}  ${fmtPrice(level.price)}  ${fmtPct(level.pct)}`, size.width - 6, y - 1);
    }
    ctx.restore();
  }
}
