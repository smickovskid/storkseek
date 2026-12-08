import { For, Show } from "solid-js";
import { callText, hhmmss } from "../lib/format";
import type { ToolCall } from "../lib/types";
import { Icon } from "../ui/Icon";
import { Empty } from "./Empty";
import { callKey, dash, focusedTab } from "./state";
import s from "./ToolCalls.module.css";

const took = (ms: number) => (ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`);

/** One call: status icon, call text, duration, start time. A failed call opens to the reason the agent
 *  was given (native <details>: click, Enter, Space). */
export function CallRow(props: { c: ToolCall }) {
  const c = () => props.c;
  const row = (
    <>
      <Show when={c().ok !== null} fallback={<Icon name="clock" class={s.run} />}>
        <Icon name={c().ok ? "check-circle-fill" : "x-circle-fill"} class={c().ok ? s.ok : s.bad} />
      </Show>
      <span class={s.text} title={callText(c())}>
        {callText(c())}
      </span>
      <span class={c().ok === null ? s.run : s.ms}>
        {c().ms === null ? "Running" : took(c().ms ?? 0)}
      </span>
      <span class={s.at}>{hhmmss(c().at / 1000)}</span>
    </>
  );
  return (
    <Show when={c().ok === false} fallback={<div class={s.row}>{row}</div>}>
      <details>
        <summary class={[s.row, s.failed]} title="Show why it failed">
          {row}
        </summary>
        <pre class={s.error}>
          {c().error ?? "No reason recorded (a call from before errors were stored)."}
        </pre>
      </details>
    </Show>
  );
}

/** The focused tab's tool calls, newest first: running, done or failed. */
export function ToolCalls() {
  const newest = () => (focusedTab() ? dash.calls.slice().reverse() : []);
  return (
    <ol class={s.list}>
      <For
        each={newest()}
        keyed={callKey}
        fallback={
          <li class={s.empty}>
            <Empty art="calls">
              {focusedTab()
                ? "No tool calls on this tab yet."
                : "Pick a tab to see its tool calls."}
            </Empty>
          </li>
        }
      >
        {(c) => (
          <li>
            <CallRow c={c()} />
          </li>
        )}
      </For>
    </ol>
  );
}
