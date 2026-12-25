import { describe, expect, it } from "vitest";

import { heatSpans } from "./heat";

const cells = [0.2, 0, 0.9, 0.4].map((lost, i) => ({ begin: i * 10, end: i * 10 + 10, lost }));

describe("heatSpans", () => {
  it("leaves no seam between neighbors and skips windows without loss", () => {
    expect(heatSpans(cells, (t) => t * 1.26, 0, 100)).toEqual([
      { x0: 0, x1: 13, lost: 0.2 },
      { x0: 25, x1: 38, lost: 0.9 },
      { x0: 38, x1: 50, lost: 0.4 },
    ]);
  });

  it("keeps the worst window when several share a pixel", () => {
    expect(heatSpans(cells, (t) => t * 0.01, 0, 100)).toEqual([{ x0: 0, x1: 1, lost: 0.9 }]);
  });

  it("drops what is outside the plot", () => {
    expect(heatSpans(cells, (t) => t * 10 - 250, 0, 100)).toEqual([
      { x0: -50, x1: 50, lost: 0.9 },
      { x0: 50, x1: 150, lost: 0.4 },
    ]);
  });
});
