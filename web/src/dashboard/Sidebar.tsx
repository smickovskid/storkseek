import { createMemo, For, Show } from "solid-js";
import { alarmsOf, levelOf } from "../lib/alarms";
import { plural } from "../lib/format";
import type { TabRow } from "../lib/types";
import { Icon } from "../ui/Icon";
import { Counter, Label } from "../ui/Label";
import { StatusIcon } from "../ui/StatusIcon";
import p from "./Pane.module.css";
import sc from "./SessionCard.module.css";
import s from "./Sidebar.module.css";
import { dash, focused } from "./state";
import { TabCard } from "./TabCard";

const emptyText = () => (dash.info ? "No active agents" : "Loading"); // the status bar shows the browser state

/** One agent session: its facts on the card, its tabs inside (native <details>, open by default). */
function SessionCard(props: { id: string; tabs: TabRow[] }) {
  const level = () => levelOf(props.tabs.flatMap(alarmsOf));
  const working = () => props.tabs.filter((t) => t.busy && !t.live).length;
  const files = () => dash.files.filter((f) => f.session === props.id).length;
  // the first tab's goal names the session; a session with several goals shows only that one
  const goal = () => props.tabs.find((t) => t.goal)?.goal;
  const agent = () => props.tabs.find((t) => t.agent)?.agent;
  return (
    <details class={sc.card} open>
      <summary class={sc.head}>
        <h2 class={s.session} title={`agent ${props.id}`}>
          {goal() ?? `agent ${props.id}`}
        </h2>
        <Icon name="chevron-down" class={sc.chev} />
        <Show when={agent()}>{(a) => <Label>{a()}</Label>}</Show>
        <Show when={level()}>{(l) => <StatusIcon level={l()} />}</Show>
        <Counter value={props.tabs.length} />
      </summary>
      <div class={s.facts}>
        <Show when={working()}>
          <Label tone="accent">{working()} working</Label>
        </Show>
        <Show when={files()}>
          <span>{plural(files(), "file")}</span>
        </Show>
      </div>
      <div class={s.tabs}>
        <For each={props.tabs} keyed={(t) => t.id}>
          {(t) => <TabCard tab={t()} on={t().id === focused()} />}
        </For>
      </div>
    </details>
  );
}

/** Session cards; tab cards are keyed by tab, so a refresh updates them in place. */
export function Sidebar() {
  const sessions = createMemo(() => [...new Set(dash.tabs.map((t) => t.session))]);
  return (
    <aside class={s.aside} aria-label="Agents and tabs">
      <div class={s.title}>
        Agents
        <Show when={dash.info}>
          <Counter value={sessions().length} tone="emphasis" />
        </Show>
      </div>
      <Show when={!dash.tabs.length}>
        <p class={[p.empty, s.empty]}>
          <Show when={dash.info}>
            <span class={[p.art, s.art]} aria-hidden="true" />
          </Show>
          {emptyText()}
        </p>
      </Show>
      <For each={sessions()}>
        {(session) => (
          <SessionCard id={session} tabs={dash.tabs.filter((t) => t.session === session)} />
        )}
      </For>
    </aside>
  );
}
