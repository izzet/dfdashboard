import { createSignal } from "solid-js";

import { fetchBottlenecks, type Bottleneck } from "../data/api";
import type { Timeline } from "../timeline/timeline";

export interface BottleneckPick {
  id: number;
  region: number | null; // null: every occurrence
}

/** The bottlenecks found in the open run and which one the reader picked.
 *
 * One owner for `?bottleneck=`: the link picks an item once the tables load,
 * and every later pick is mirrored back to it.
 */
export function useBottlenecks(deps: {
  timeline: () => Timeline | undefined;
  scope: () => string;
  param: () => string | undefined;
  setParam: (id: string | null) => void;
  onFound: () => void;
}) {
  const [list, setList] = createSignal<Bottleneck[]>([]);
  const [picked, setPicked] = createSignal<BottleneckPick | null>(null);
  // Where the reader was before an occurrence was zoomed to, and where that
  // zoom landed: going back is only right while they have not moved since.
  let before: { begin: number; end: number } | null = null;
  let zoomed: { begin: number; end: number } | null = null;

  async function load(): Promise<void> {
    const r = await fetchBottlenecks(deps.scope()).catch(() => null);
    const found = r?.bottlenecks ?? [];
    setList(found);
    deps.timeline()?.setBottlenecks(
      found.flatMap((b) =>
        b.regions.map((g, region) => ({
          id: b.id,
          region,
          begin: g.begin,
          end: g.end,
          pids: new Set(g.pids.map(String)),
        })),
      ),
    );
    setPicked(null);
    if (found.length) deps.onFound();
    const linked = found.find((b) => String(b.id) === deps.param());
    if (linked) show({ id: linked.id, region: null });
  }

  function show(next: BottleneckPick | null): void {
    const tl = deps.timeline();
    const now = tl?.getViewport() ?? null;
    const moved = !zoomed || now?.begin !== zoomed.begin || now?.end !== zoomed.end;
    const region =
      next && next.region !== null
        ? list().find((b) => b.id === next.id)?.regions[next.region]
        : undefined;
    if (tl && region) {
      if (moved) before = now;
      tl.focusRealRange(region.begin - tl.origin, region.end - tl.origin);
      zoomed = tl.getViewport();
    } else {
      if (tl && before && !moved) tl.setViewport(before);
      before = zoomed = null;
    }
    setPicked(next);
    tl?.focusBottleneck(next);
  }

  /** Pick an item (region null) or an occurrence; the same pick again clears. */
  function pick(id: number, region: number | null): void {
    const cur = picked();
    const next = cur?.id === id && cur.region === region ? null : { id, region };
    show(next);
    deps.setParam(next ? String(id) : null);
  }

  function clear(): void {
    show(null);
    deps.setParam(null);
  }

  return { list, picked, load, pick, clear };
}
