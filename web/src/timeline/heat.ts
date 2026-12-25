export interface HeatCell {
  begin: number;
  end: number;
  lost: number; // 0..1, always on this fixed scale so strips can be compared
}

export interface HeatSpan {
  x0: number;
  x1: number;
  lost: number;
}

/** Cells as whole pixels. Cells that share a pixel keep the worst of them, so a
 * short stall does not vanish when zoomed out. */
export function heatSpans(
  cells: HeatCell[],
  xOf: (t: number) => number,
  minX: number,
  maxX: number,
): HeatSpan[] {
  const out: HeatSpan[] = [];
  for (const c of cells) {
    if (c.lost <= 0) continue;
    const x0 = Math.round(xOf(c.begin));
    const x1 = Math.max(x0 + 1, Math.round(xOf(c.end)));
    if (x1 <= minX || x0 >= maxX) continue;
    const last = out[out.length - 1];
    if (last && x0 < last.x1) {
      last.lost = Math.max(last.lost, c.lost);
      last.x1 = Math.max(last.x1, x1);
    } else out.push({ x0, x1, lost: c.lost });
  }
  return out;
}

/** Draw a strip. Zoomed in, a cell is wider than the events under it, so it
 * says in words that its color is one number for the whole window. */
export function drawHeat(
  ctx: CanvasRenderingContext2D,
  cells: HeatCell[],
  xOf: (t: number) => number,
  box: { minX: number; maxX: number; y: number; h: number },
  color: { rgb: string; onWeak: string; onStrong: string; gap: string },
): void {
  const { minX, maxX, y, h } = box;
  for (const s of heatSpans(cells, xOf, minX, maxX)) {
    const x0 = Math.max(minX, s.x0);
    ctx.fillStyle = `rgba(${color.rgb},${0.06 + 0.94 * s.lost})`;
    ctx.fillRect(x0, y, Math.min(maxX, s.x1) - x0, h);
  }
  ctx.save();
  ctx.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  for (const c of cells) {
    if (c.lost <= 0) continue;
    const x0 = Math.max(minX, Math.round(xOf(c.begin)));
    const w = Math.min(maxX, Math.round(xOf(c.end))) - x0;
    if (w < 40) continue;
    const pct = c.lost < 0.01 ? "<1%" : `${Math.round(c.lost * 100)}%`;
    const secs = (c.end - c.begin) / 1e6;
    ctx.fillStyle = c.lost > 0.75 ? color.onStrong : color.onWeak;
    const text = w < 130 ? pct : `${pct} of these ${Number(secs.toPrecision(2))} s`;
    ctx.fillText(text, x0 + 6, y + h / 2 + 0.5);
    // A gap keeps equal neighbors apart.
    ctx.fillStyle = color.gap;
    ctx.fillRect(x0, y, 1, h);
  }
  ctx.restore();
}
