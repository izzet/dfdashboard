import { For, Show } from "solid-js";

import type { BottleneckPick } from "../app/useBottlenecks";
import type { Bottleneck } from "../data/api";
import { formatSeconds, formatTime } from "../timeline/format";
import "./bottlenecks.css";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const processes = (b: Bottleneck) => new Set(b.regions.flatMap((r) => r.pids)).size;

// One unit for a whole column, so its rows compare at a glance.
const inSeconds = (us: number, b: Bottleneck) =>
  b.regions.some((r) => r.end - r.begin >= 1_000_000)
    ? `${(us / 1_000_000).toFixed(1)} s`
    : formatTime(us);

interface Props {
  items: Bottleneck[];
  picked: BottleneckPick | null;
  onPick: (id: number, region: number | null) => void;
}

/** What cost the run time, worst first, in words a non-expert can act on. */
export function BottleneckList(props: Props & { origin: number }) {
  return (
    <aside class="bn-panel">
      <div class="bn-head">Bottlenecks</div>
      <For each={props.items}>
        {(b) => (
          <section class="bn-item" classList={{ on: props.picked?.id === b.id }}>
            <button
              class="bn-main"
              aria-pressed={props.picked?.id === b.id}
              title="highlight on the timeline"
              onClick={() => props.onPick(b.id, null)}
            >
              <span class="bn-title">
                <i>{b.rank}</i>
                {b.title}
              </span>
              <span class="bn-share">
                <b>{Math.round(b.share * 100)}%</b> of training time
              </span>
              <span class="bn-meta">
                {plural(b.regions.length, "time", "times")} ·{" "}
                {plural(processes(b), "process", "processes")}
              </span>
              <span class="bn-meta" title="Added up over all processes, so it is not elapsed time">
                {formatSeconds(b.lost_us)} of process time lost
              </span>
            </button>
            <h4>Why</h4>
            <p>{b.why}</p>
            <h4>Suggestion</h4>
            <p>{b.suggestion}</p>
            <div class="bn-occ-head">
              <span>When it starts</span>
              <span>How long</span>
            </div>
            <For each={b.regions}>
              {(r, i) => (
                <button
                  class="bn-occ"
                  classList={{ on: props.picked?.id === b.id && props.picked.region === i() }}
                  title="zoom to this occurrence"
                  onClick={() => props.onPick(b.id, i())}
                >
                  <span>{inSeconds(r.begin - props.origin, b)}</span>
                  <span>{inSeconds(r.end - r.begin, b)}</span>
                </button>
              )}
            </For>
          </section>
        )}
      </For>
      <Show when={props.picked}>
        <div class="bn-hint">Click again or press Esc to clear</div>
      </Show>
    </aside>
  );
}

/** One labeled tab per occurrence, on top of its band in the timeline. */
export function BottleneckStrip(
  props: Props & { gutter: number; frac: (begin: number) => number },
) {
  const tabs = () => props.items.flatMap((b) => b.regions.map((r, region) => ({ b, r, region })));
  const pct = (v: number) => `${Math.min(1, Math.max(0, v)) * 100}%`;
  return (
    <div class="bn-strip">
      <span class="bn-strip-label" style={{ width: `${props.gutter}px` }}>
        Bottlenecks
      </span>
      <div class="bn-strip-plot">
        <For each={tabs()}>
          {({ b, r, region }) => {
            const on = () =>
              props.picked?.id === b.id && (props.picked.region ?? region) === region;
            const x0 = () => props.frac(r.begin);
            const x1 = () => props.frac(r.end);
            return (
              <Show when={x1() > 0 && x0() < 1}>
                <button
                  class="bn-tab"
                  classList={{ on: on(), off: props.picked !== null && !on() }}
                  style={{ left: pct(x0()), width: `calc(${pct(x1())} - ${pct(x0())})` }}
                  title={`${b.title}: ${inSeconds(r.end - r.begin, b)}`}
                  onClick={() => props.onPick(b.id, region)}
                >
                  {b.rank} {b.title}
                </button>
              </Show>
            );
          }}
        </For>
      </div>
    </div>
  );
}
