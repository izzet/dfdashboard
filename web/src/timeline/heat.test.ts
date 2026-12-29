import { describe, expect, it } from "vitest";

import { heatAt, heatSpans, type Heat } from "./heat";

const heat: Heat = { begin: 0, end: 40, first: 0, bucketUs: 10, lost: [0.2, 0, 0.9, 0.4] };

describe("heatSpans", () => {
  it("leaves no seam between neighbors and skips buckets without loss", () => {
    expect(heatSpans(heat, (t) => t * 1.26, 0, 100)).toEqual([
      { x0: 0, x1: 13, lost: 0.2 },
      { x0: 25, x1: 38, lost: 0.9 },
      { x0: 38, x1: 50, lost: 0.4 },
    ]);
  });

  it("keeps the worst bucket when several share a pixel", () => {
    expect(heatSpans(heat, (t) => t * 0.01, 0, 100)).toEqual([{ x0: 0, x1: 1, lost: 0.9 }]);
  });

  it("draws one wait as one block, cut to what was measured", () => {
    const wait: Heat = { begin: 7, end: 33, first: 0, bucketUs: 10, lost: [1, 1, 1, 1] };
    expect(heatSpans(wait, (t) => t, 0, 100)).toEqual([{ x0: 7, x1: 33, lost: 1 }]);
  });

  it("drops what is outside the plot", () => {
    expect(heatSpans(heat, (t) => t * 10 - 250, 0, 100)).toEqual([
      { x0: -50, x1: 50, lost: 0.9 },
      { x0: 50, x1: 150, lost: 0.4 },
    ]);
  });
});

describe("heatAt", () => {
  it("tells no loss from not measured", () => {
    const cut: Heat = { ...heat, begin: 5, end: 38 };
    expect([4, 5, 15, 20, 37, 38].map((t) => heatAt(cut, t))).toEqual([
      null,
      0.2,
      0,
      0.9,
      0.4,
      null,
    ]);
  });
});
