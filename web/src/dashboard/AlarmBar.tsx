import { createMemo, For, Show } from "solid-js";
import { quietText, sortedAlarms } from "../lib/alarms";
import { StatusIcon } from "../ui/StatusIcon";
import s from "./AlarmBar.module.css";
import { dash, focus } from "./state";

/** One button per tab that needs attention, highest level first; hidden while there is none. */
export function AlarmBar() {
  const rows = createMemo(() => sortedAlarms(dash.tabs));
  return (
    <Show when={rows().length}>
      <nav class={s.bar} aria-label="Tabs that need you">
        <For each={rows()} keyed={(r) => r.t.id}>
          {(r) => (
            <button type="button" class={[s.alarm, s[r().p]]} onClick={() => focus(r().t.id)}>
              <StatusIcon level={r().p} />
              <b>{r().t.id}</b>
              <q>{r().t.title || r().t.url}</q>
              {r()
                .a.map((x) => x[1])
                .join(", ")}
            </button>
          )}
        </For>
        <span class={s.quiet}>
          {quietText({ browser: dash.info?.browser ?? "", tabs: dash.tabs }, rows().length)}
        </span>
      </nav>
    </Show>
  );
}
