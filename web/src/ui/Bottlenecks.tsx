import { createEffect, createSignal, For, onCleanup, onMount, Show } from "solid-js";

import type { BottleneckPick } from "../app/useBottlenecks";
import type { Bottleneck, BottleneckStrips } from "../data/api";
import { formatTime } from "../timeline/format";
import { drawHeat, heatAt, type Heat } from "../timeline/heat";
import "./bottlenecks.css";

const ROWS = 5;
const ROW_H = 22;

const PATTERN = { steady: "Steady, all through the run", bursts: "In bursts" };
const TOP_ROW = {
  any: "The top row shows when at least one process is waiting, because the others wait for it.",
  mean: "The top row shows the average of all processes, because each loses only its own time.",
};

// 2.5% must not read as 3% next to a 2% one; above 10 the decimal is noise.
const percent = (share: number) => {
  const p = share * 100;
  return `${p > 0 && p < 9.95 ? p.toFixed(1) : Math.round(p)}%`;
};
const seconds = (us: number) => `${(us / 1e6).toFixed(us < 100e6 ? 1 : 0)} s`;

// A time with as many decimals as buckets of this width can tell apart.
const moment = (us: number, bucketUs: number) =>
  `${(us / 1e6).toFixed(Math.min(6, Math.max(1, Math.ceil(6 - Math.log10(bucketUs)))))} s`;

interface Props {
  items: Bottleneck[];
  picked: BottleneckPick | null;
  onPick: (id: number, moment: number | null) => void;
  origin: number; // real time of the plot's zero
}

/** What cost the run time, worst first, in words a non-expert can act on. */
export function BottleneckList(props: Props) {
  return (
    <aside class="bn-panel">
      <div class="bn-head">Bottlenecks</div>
      <For each={props.items}>
        {(b) => {
          const on = () => props.picked?.id === b.id;
          return (
            <section class="bn-item" classList={{ on: on() }}>
              <button
                class="bn-main"
                aria-pressed={on()}
                title={on() ? "clear" : "show on the timeline"}
                onClick={() => props.onPick(b.id, null)}
              >
                <span class="bn-title">
                  <i>{b.rank}</i>
                  {b.title}
                </span>
                <span class="bn-share">
                  <b>{percent(b.share)}</b> of {b.share_of}
                </span>
                <span class="bn-meta">{PATTERN[b.pattern]}</span>
              </button>
              <Show when={on()}>
                <h4>Why</h4>
                <p>{b.why}</p>
                <h4>Try</h4>
                <p>{b.suggestion}</p>
                <p class="bn-note">{TOP_ROW[b.combine]}</p>
                <h4>Worst moments</h4>
                <For each={b.worst}>
                  {(m, i) => (
                    <button
                      class="bn-moment"
                      classList={{ on: props.picked?.moment === i() }}
                      title="zoom to this moment"
                      onClick={() => props.onPick(b.id, i())}
                    >
                      <span>at {seconds(m.begin - props.origin)}</span>
                      <span>for {seconds(m.end - m.begin)}</span>
                      <span>{percent(m.lost)} lost</span>
                    </button>
                  )}
                </For>
              </Show>
            </section>
          );
        }}
      </For>
      <Show when={props.picked}>
        <div class="bn-hint">Click again or press Esc to clear</div>
      </Show>
    </aside>
  );
}

/** One heat row per bottleneck above the timeline, on the timeline's own axis. */
export function BottleneckStrip(
  props: Props & {
    strips: BottleneckStrips | null; // of the loaded window; null before the first
    gutter: number;
    tick: () => number; // changes with every frame the timeline draws
    frac: (t: number) => number;
    realAtFrac: (f: number) => number;
  },
) {
  let root!: HTMLDivElement;
  let canvas!: HTMLCanvasElement;
  const [size, setSize] = createSignal({ w: 0, dpr: 1 });
  const [hover, setHover] = createSignal<{ x: number; left: number; top: number } | null>(null);

  const [all, setAll] = createSignal(false);

  // The worst five, but never without the picked one.
  const rows = () => {
    if (all()) return props.items;
    const top = props.items.slice(0, ROWS);
    const extra = props.items.slice(ROWS).find((b) => b.id === props.picked?.id);
    return extra ? [...top.slice(0, ROWS - 1), extra] : top;
  };
  const hidden = () => props.items.length - rows().length;
  const heatOf = (b: Bottleneck): Heat | null => {
    const s = props.strips;
    const run = s?.runs.find((r) => r.id === b.id);
    return s && run ? { ...s, bucketUs: s.bucket_us, lost: run.lost } : null;
  };

  onMount(() => {
    const ro = new ResizeObserver(() =>
      setSize({ w: root.clientWidth - props.gutter, dpr: window.devicePixelRatio || 1 }),
    );
    ro.observe(root);
    onCleanup(() => ro.disconnect());
  });

  createEffect(() => {
    props.tick();
    const { w, dpr } = size();
    if (w <= 0) return;
    const h = rows().length * ROW_H;
    // Setting the size clears the canvas, so do it on every draw.
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d")!;
    ctx.scale(dpr, dpr);
    const css = getComputedStyle(root);
    const v = (name: string) => css.getPropertyValue(name).trim();
    rows().forEach((b, i) => {
      const on = props.picked?.id === b.id;
      const heat = heatOf(b);
      if (!heat) return;
      drawHeat(
        ctx,
        heat,
        (t) => props.frac(t - props.origin) * w,
        { minX: 0, maxX: w, y: i * ROW_H + 3, h: ROW_H - 6 },
        v(on ? "--bn" : "--bn-off"),
      );
    });
  });

  const at = () => {
    const h = hover();
    if (!h) return null;
    props.tick();
    const t = props.realAtFrac(h.x / size().w) + props.origin;
    const lost = props.items.map((b) => {
      const heat = heatOf(b);
      return { b, lost: heat && heatAt(heat, t) };
    });
    return { t: t - props.origin, lost, bucketUs: props.strips?.bucket_us ?? 1e6 };
  };

  return (
    <div
      class="bn-strip"
      ref={root}
      onMouseMove={(e) => {
        const box = root.getBoundingClientRect();
        const x = e.clientX - box.left - props.gutter;
        setHover(
          x < 0
            ? null
            : { x, left: Math.min(e.clientX + 14, window.innerWidth - 330), top: box.bottom + 6 },
        );
      }}
      onMouseLeave={() => setHover(null)}
    >
      <For each={rows()}>
        {(b) => (
          <button
            class="bn-row"
            classList={{ on: props.picked?.id === b.id }}
            aria-pressed={props.picked?.id === b.id}
            onClick={() => props.onPick(b.id, null)}
          >
            <span class="bn-row-label" style={{ width: `${props.gutter}px` }}>
              <i>{b.rank}</i>
              <span>{b.title}</span>
              <b>{percent(b.share)}</b>
            </span>
          </button>
        )}
      </For>
      <canvas ref={canvas} style={{ left: `${props.gutter}px`, width: `${size().w}px` }} />
      <Show when={hidden() > 0}>
        <button class="bn-more" onClick={() => setAll(true)}>
          {hidden()} more
        </button>
      </Show>
      <Show when={all()}>
        <button class="bn-more" onClick={() => setAll(false)}>
          Show fewer
        </button>
      </Show>
      <Show when={hover()}>
        {(h) => (
          <div class="bn-cursor" style={{ left: `${props.gutter + h().x}px` }} aria-hidden="true" />
        )}
      </Show>
      <Show when={hover() && at()}>
        {(a) => (
          <div
            class="tooltip bn-tip"
            style={{ left: `${hover()!.left}px`, top: `${hover()!.top}px` }}
          >
            <div class="tt-name">at {moment(a().t, a().bucketUs)}</div>
            <For each={a().lost}>
              {(l) => (
                <div class="tt-row" classList={{ on: props.picked?.id === l.b.id }}>
                  <span>
                    {l.b.rank} {l.b.title}
                  </span>
                  <b>{l.lost === null ? "loading" : `${percent(l.lost)} lost`}</b>
                </div>
              )}
            </For>
            <div class="bn-tip-note">of the {formatTime(a().bucketUs)} under the cursor</div>
          </div>
        )}
      </Show>
    </div>
  );
}
