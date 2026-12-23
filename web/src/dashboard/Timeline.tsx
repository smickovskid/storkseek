import { createMemo, createSignal, For, Show } from "solid-js";
import { callText } from "../lib/format";
import { foldScale } from "../lib/scale";
import type { Shot, ToolCall } from "../lib/types";
import { Button } from "../ui/Button";
import type { IconName } from "../ui/Icon";
import cd from "../ui/Dialog.module.css";
import { Facts } from "../ui/Facts";
import { Counter } from "../ui/Label";
import d from "./Dashboard.module.css";
import s from "./Timeline.module.css";

const SLOTS = 12; // filmstrip frames across the full width, as in Playwright's trace viewer
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200]; // ruler ticks, s
const KIND: Record<string, string> = Object.fromEntries([
  ...["browse", "search", "page_navigation", "back", "forward", "reload", "tab_new"].map((t) => [
    t,
    s.nav,
  ]),
  ...["click", "type", "press", "fill_form", "select_option", "mouse", "upload", "evaluate"].map(
    (t) => [t, s.act],
  ),
]);

/** "12.4s", "4m 05s": time since the tab opened. */
export const rel = (ms: number) => {
  const v = Math.max(0, ms) / 1000;
  if (v < 60) return `${+v.toFixed(1)}s`;
  const m = Math.floor(v / 60);
  return `${m}m ${String(Math.floor(v % 60)).padStart(2, "0")}s`;
};

function barText(c: ToolCall) {
  const { action } = c.args;
  return c.tool === "page_navigation" && typeof action === "string" ? action : c.tool;
}

/** The latest frame at or before `at`, by index; -1 before the first. */
const frameAt = (shots: Shot[], at: number) => shots.findLastIndex((f) => f.at <= at);

/** One tab's run over time: ruler, a bar per tool call, a filmstrip of the screenshots taken after
 *  page-changing calls and loads. Hover shows the frame at that moment; a click opens it full size. */
export function Timeline(props: {
  start: number;
  end: number | null;
  calls: ToolCall[];
  shots: Shot[];
}) {
  // tab_new's call starts before its tab row: the earliest of all rows is time 0
  const start = () =>
    Math.min(props.start, ...props.calls.map((c) => c.at), ...props.shots.map((f) => f.at));
  const end = () =>
    Math.max(
      props.end ?? 0,
      start() + 1000,
      ...props.calls.map((c) => c.at + (c.ms ?? 0)),
      ...props.shots.map((f) => f.at),
    );
  // idle gaps (an agent thinking, the 600 s idle close) fold to a narrow band
  const sc = createMemo(() =>
    foldScale(start(), end(), [
      ...props.calls.map((c): [number, number] => [c.at, c.at + (c.ms ?? 0)]),
      ...props.shots.map((f): [number, number] => [f.at, f.at]),
    ]),
  );
  const pct = (at: number) => `${sc().x(at) * 100}%`;
  const ticks = createMemo(() => sc().ticks(STEPS));
  const slots = createMemo(() =>
    Array.from({ length: SLOTS }, (_, i) => frameAt(props.shots, sc().t((i + 1) / SLOTS))),
  );
  const when = (f: Shot) => `+${rel(f.at - start())}`;
  const what = (f: Shot) => {
    const c = props.calls.findLast((x) => x.tool === f.tool && x.at <= f.at);
    if (f.tool === "load") return "page load";
    return c ? callText(c) : f.tool;
  };
  const caption = (f: Shot) => `${when(f)}, ${what(f)}`; // for screen readers
  /** The frame's facts as icon cells, like every stat line on the history pages. */
  const Caption = (p: { f: Shot; url?: boolean }) => (
    <Facts
      items={[
        ["stopwatch", when(p.f), "Since the tab opened", when(p.f).length],
        ["tools", what(p.f), "Tool call", Math.min(what(p.f).length, 48)],
        ...(p.url && p.f.url
          ? [
              ["globe", p.f.url, "Page", Math.min(p.f.url.length, 64)] as [
                IconName,
                string,
                string,
                number,
              ],
            ]
          : []),
      ]}
    />
  );
  const src = (f: Shot) => `/dashboard/shots/${f.id}.webp?v=2`;

  const [hover, setHover] = createSignal<{ x: number; w: number; i: number } | null>(null);
  const move = (e: PointerEvent & { currentTarget: HTMLElement }) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = Math.min(Math.max(e.clientX - r.left, 0), r.width);
    setHover({ x, w: r.width, i: frameAt(props.shots, sc().t(x / r.width)) });
  };

  let dlg!: HTMLDialogElement;
  const [open, setOpen] = createSignal(0);
  const show = (i: number) => {
    if (i < 0) return;
    setOpen(i);
    if (!dlg.open) dlg.showModal();
  };
  const shown = () => props.shots[open()];
  const go = (by: number) => setOpen((i) => Math.min(Math.max(i + by, 0), props.shots.length - 1));

  return (
    <section class={s.card} aria-label="Timeline">
      <h2 class={d.cardHead}>
        Timeline <Counter value={props.shots.length} />
        <span class={s.legend}>
          <span class={s.nav}>Navigate</span>
          <span class={s.act}>Act</span>
          <span>Step</span>
          <span class={s.fail}>Failed</span>
        </span>
      </h2>
      {/* biome-ignore lint/a11y/noStaticElementInteractions lint/a11y/useKeyWithClickEvents: pointer shortcut; keyboard users have the frame buttons */}
      <div
        class={s.body}
        onPointerMove={move}
        onPointerLeave={() => setHover(null)}
        onClick={() => show(hover()?.i ?? -1)}
      >
        <div class={s.ruler}>
          <For each={ticks()}>
            {(t) => (
              <span class={s.tick} style={{ left: pct(start() + t) }}>
                {rel(t)}
              </span>
            )}
          </For>
        </div>
        <div class={s.lane}>
          <For each={props.calls}>
            {(c) => (
              <span
                class={[s.bar, c.ok === false ? s.fail : KIND[c.tool]]}
                style={{
                  left: pct(c.at),
                  width: `${(sc().x(c.at + (c.ms ?? 0)) - sc().x(c.at)) * 100}%`,
                }}
                title={`${callText(c)}, at +${rel(c.at - start())}`}
              >
                {barText(c)}
              </span>
            )}
          </For>
          <For each={sc().folds}>
            {(f) => (
              <span
                class={[s.bar, s.idle]}
                style={{ left: `${f.x0 * 100}%`, width: `${(f.x1 - f.x0) * 100}%` }}
                title={`Idle ${rel(f.b - f.a)}: no tool call, no page change`}
              >
                idle {rel(f.b - f.a)}
              </span>
            )}
          </For>
        </div>
        <Show when={props.shots.length}>
          <div class={s.strip}>
            <For each={slots()}>
              {(i) => (
                <Show when={props.shots[i]} fallback={<span class={s.frame} />}>
                  {(f) => (
                    <button
                      type="button"
                      class={s.frame}
                      aria-label={`Screenshot ${caption(f())}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        show(i);
                      }}
                    >
                      <img src={src(f())} alt="" loading="lazy" decoding="async" />
                    </button>
                  )}
                </Show>
              )}
            </For>
          </div>
        </Show>
        <Show when={hover()}>
          {(h) => (
            <>
              <span class={s.cursor} style={{ left: `${h().x}px` }} />
              <Show when={props.shots[h().i]}>
                {(f) => (
                  <div
                    class={s.preview}
                    style={{
                      left: `${Math.min(Math.max(h().x - 180, 0), Math.max(h().w - 360, 0))}px`,
                    }}
                  >
                    <img src={src(f())} alt="" />
                    <div class={s.facts}>
                      <Caption f={f()} />
                    </div>
                  </div>
                )}
              </Show>
            </>
          )}
        </Show>
      </div>
      <dialog
        ref={dlg}
        class={[cd.dialog, cd.wide]}
        aria-label="Screenshot"
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft") go(-1);
          if (e.key === "ArrowRight") go(1);
        }}
      >
        <Show when={shown()}>
          {(f) => (
            <>
              <header class={cd.head}>
                <h2 class={cd.title}>
                  Screenshot {open() + 1} of {props.shots.length}
                </h2>
                <Button
                  variant="invisible"
                  icon="x"
                  aria-label="Close"
                  class={cd.x}
                  onClick={() => dlg.close()}
                />
              </header>
              <a href={src(f())} target="_blank" rel="noreferrer">
                <img class={s.full} src={src(f())} alt={caption(f())} />
              </a>
              <footer class={cd.foot}>
                <div class={s.facts}>
                  <Caption f={f()} url />
                </div>
                <Button disabled={open() === 0} onClick={() => go(-1)}>
                  ‹ prev
                </Button>
                <Button disabled={open() === props.shots.length - 1} onClick={() => go(1)}>
                  next ›
                </Button>
              </footer>
            </>
          )}
        </Show>
      </dialog>
    </section>
  );
}
