import { createSignal } from "solid-js";

import { fetchBottlenecks, type Bottleneck } from "../data/api";
import type { Timeline } from "../timeline/timeline";

export interface BottleneckPick {
  id: number;
  moment: number | null; // index into its worst moments; null: the whole run
}

/** The bottlenecks found in the open run and which one the reader picked.
 *
 * One owner for `?bottleneck=`: the link picks an item once the tables load,
 * the worst one is picked without a link, and every later pick is mirrored
 * back to the link.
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
  // Where the reader was before a moment was zoomed to, and where that zoom
  // landed: going back is only right while they have not moved since.
  let before: { begin: number; end: number } | null = null;
  let zoomed: { begin: number; end: number } | null = null;

  async function load(): Promise<void> {
    const r = await fetchBottlenecks(deps.scope()).catch(() => null);
    const found = r?.bottlenecks ?? [];
    setList(found);
    setPicked(null);
    deps.timeline()?.setBottlenecks(found);
    if (!found.length) return;
    deps.onFound();
    const first = found.find((b) => String(b.id) === deps.param()) ?? found[0];
    show({ id: first.id, moment: null });
  }

  function show(next: BottleneckPick | null): void {
    const tl = deps.timeline();
    const now = tl?.getViewport() ?? null;
    const moved = !zoomed || now?.begin !== zoomed.begin || now?.end !== zoomed.end;
    const moment =
      next && next.moment !== null
        ? list().find((b) => b.id === next.id)?.worst[next.moment]
        : undefined;
    if (tl && moment) {
      if (moved) before = now;
      // Several windows on each side show what normal looks like.
      const around = moment.end - moment.begin;
      tl.focusRealRange(moment.begin - around - tl.origin, moment.end + around - tl.origin);
      zoomed = tl.getViewport();
    } else {
      if (tl && before && !moved) tl.setViewport(before);
      before = zoomed = null;
    }
    setPicked(next);
    tl?.focusBottleneck(next?.id ?? null);
  }

  /** Pick a bottleneck (moment null) or a moment; the same pick again clears. */
  function pick(id: number, moment: number | null): void {
    const cur = picked();
    const next = cur?.id === id && cur.moment === moment ? null : { id, moment };
    show(next);
    deps.setParam(next ? String(id) : null);
  }

  function clear(): void {
    show(null);
    deps.setParam(null);
  }

  return { list, picked, load, pick, clear };
}
