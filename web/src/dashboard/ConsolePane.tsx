import type { JSX } from "@solidjs/web";
import { createMemo, For, Show } from "solid-js";
import { hhmmss } from "../lib/format";
import { Empty } from "./Empty";
import p from "./Pane.module.css";
import { dash, focusedTab, type Line } from "./state";
import { useStick } from "./stick";

/** Console lines of the focused tab; backlog lines (from the snapshot) have no time. */
export function ConsolePane(props: { hidden: boolean; level: string }) {
  const lines = createMemo(() => dash.con.filter((l) => !props.level || l.lv === props.level));
  return (
    <LogPane
      lines={lines()}
      hidden={props.hidden}
      empty={
        <Empty art="console">
          {!focusedTab()
            ? "Pick a tab to see its console."
            : dash.con.length
              ? "No lines at this level."
              : "No console output yet."}
        </Empty>
      }
    />
  );
}

/** Log lines; `empty` shows while there are none. */
export function LogPane(props: { lines: Line[]; hidden: boolean; empty: JSX.Element }) {
  const stick = useStick(() => [props.lines, props.hidden]);
  return (
    <div class={p.pane} hidden={props.hidden} ref={stick.ref} onScroll={stick.onScroll}>
      <For each={props.lines} fallback={props.empty}>
        {(l) => (
          <div
            class={[
              p.line,
              {
                [p.error]: l.lv === "error" || l.lv === "pageerror",
                [p.warning]: l.lv === "warning",
              },
            ]}
          >
            <Show when={l.ts}>{(ts) => <span class={p.t}>{hhmmss(ts())}</span>}</Show>
            {l.text}
          </div>
        )}
      </For>
    </div>
  );
}
