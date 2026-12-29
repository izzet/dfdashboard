/** How much of each time bucket was lost, 0..1. The scale is always the same,
 * so strips can be compared. */
export interface Heat {
  begin: number; // what was measured; the outer two buckets are cut to it
  end: number;
  first: number; // where bucket 0 starts
  bucketUs: number;
  lost: number[];
}

export interface HeatSpan {
  x0: number;
  x1: number;
  lost: number;
}

/** The loss at a time, or null where nothing was measured. */
export function heatAt(h: Heat, t: number): number | null {
  if (t < h.begin || t >= h.end) return null;
  return h.lost[Math.floor((t - h.first) / h.bucketUs)] ?? null;
}

/** The buckets with a loss as whole pixels. Buckets that share a pixel keep the
 * worst of them, so a short stall does not vanish when zoomed out. */
export function heatSpans(
  h: Heat,
  xOf: (t: number) => number,
  minX: number,
  maxX: number,
): HeatSpan[] {
  const out: HeatSpan[] = [];
  h.lost.forEach((lost, i) => {
    if (lost <= 0) return;
    const at = h.first + i * h.bucketUs;
    const x0 = Math.round(xOf(Math.max(at, h.begin)));
    const x1 = Math.max(x0 + 1, Math.round(xOf(Math.min(at + h.bucketUs, h.end))));
    if (x1 <= minX || x0 >= maxX) return;
    const last = out[out.length - 1];
    if (last && x0 < last.x1) {
      last.lost = Math.max(last.lost, lost);
      last.x1 = Math.max(last.x1, x1);
    } else if (last && x0 === last.x1 && last.lost === lost) last.x1 = x1;
    else out.push({ x0, x1, lost });
  });
  return out;
}

export function drawHeat(
  ctx: CanvasRenderingContext2D,
  h: Heat,
  xOf: (t: number) => number,
  box: { minX: number; maxX: number; y: number; h: number },
  rgb: string,
): void {
  for (const s of heatSpans(h, xOf, box.minX, box.maxX)) {
    const x0 = Math.max(box.minX, s.x0);
    ctx.fillStyle = `rgba(${rgb},${0.06 + 0.94 * s.lost})`;
    ctx.fillRect(x0, box.y, Math.min(box.maxX, s.x1) - x0, box.h);
  }
}
