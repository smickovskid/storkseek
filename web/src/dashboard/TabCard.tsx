import { Show } from "solid-js";
import { alarmsOf, closesSoon, levelOf } from "../lib/alarms";
import { dur } from "../lib/format";
import type { TabRow } from "../lib/types";
import { focus } from "./state";
import s from "./TabCard.module.css";

type Driver = "human" | "live" | "idle";
const LABEL: Record<Driver, string> = { human: "Human", live: "Live", idle: "Idle" };
const TITLE: Record<Driver, string> = {
  human: "Human control: agent paused",
  live: "Agent working",
  idle: "Agent idle",
};

function driver(tab: TabRow): Driver {
  if (tab.live) return "human";
  return tab.busy ? "live" : "idle";
}

/** Who drives the tab right now, as a state pill (dot + capitals): HUMAN, LIVE or IDLE.
 *  Shared by the tab list and the screen. */
export function TabState(props: { tab: TabRow; class?: string }) {
  const k = () => driver(props.tab);
  return (
    <span class={[s.state, s[k()], props.class]} title={TITLE[k()]}>
      {LABEL[k()]}
    </span>
  );
}

const host = (url: string) => {
  try {
    return new URL(url).host || url;
  } catch {
    return url;
  }
};

export function TabCard(props: { tab: TabRow; on: boolean }) {
  const title = () => props.tab.title || "(no title)";
  // the leading dot: error (a high alarm) wins, then working, human control, idle
  const dot = () => (levelOf(alarmsOf(props.tab)) === "hi" ? "error" : driver(props.tab));
  return (
    <button
      type="button"
      class={[s.tab, { [s.on]: props.on }]}
      aria-pressed={props.on ? "true" : "false"}
      title={`${props.tab.id}\n${title()}\n${props.tab.url}`}
      onClick={() => focus(props.tab.id)}
    >
      <span class={s.head}>
        <i class={[s.dot, s[dot()]]} title={dot()} />
        <b>{title()}</b>
        <Show when={!props.tab.live && !props.tab.busy}>
          <span
            class={[s.expiry, { [s.soon]: closesSoon(props.tab) }]}
            title="Closes in, unless an agent uses it"
          >
            {dur(Math.max(0, props.tab.closes_in))}
          </span>
        </Show>
      </span>
      <span class={s.url}>{host(props.tab.url)}</span>
      <span class={s.meta}>
        <span class={s.id}>{props.tab.id}</span>
      </span>
    </button>
  );
}
