import { Show } from "solid-js";
import { closesSoon } from "../lib/alarms";
import * as api from "../lib/api";
import { dur, kb } from "../lib/format";
import type { TabRow } from "../lib/types";
import { Button } from "../ui/Button";
import { ConfirmButton } from "../ui/ConfirmButton";
import { Stat } from "../ui/Stat";
import s from "./FocusBar.module.css";
import {
  addEv,
  dash,
  endTakeover,
  focused,
  focusedTab,
  startTakeover,
  toggleInspector,
} from "./state";

export const report = (label: string, r: api.Result) =>
  addEv(`${label}: ${r.ok ? "done" : `failed (${r.status})`}`);

/** The focused tab's title and url. Its controls sit in the screen card's address row (TabControls). */
export function FocusBar() {
  // a focused tab that has closed reads as no tab selected
  return (
    <div class={s.bar}>
      <div class={s.text}>
        <Show
          when={focusedTab()}
          fallback={
            <>
              <b>No tab selected</b>
              <span>Pick a tab on the left, or an alarm above, to watch it live.</span>
            </>
          }
        >
          {(t) => (
            <>
              <b>{t().title || "(no title)"}</b>
              <span>{t().url}</span>
            </>
          )}
        </Show>
      </div>
      <Show when={focusedTab()}>{(t) => <TabStats tab={t()} />}</Show>
    </div>
  );
}

// bytes received by the focused tab, over the requests the dashboard holds (the last 500)
const received = () =>
  dash.net.reduce(
    (n, e) => n + (e.sizes ? e.sizes.responseHeadersSize + e.sizes.responseBodySize : 0),
    0,
  );

/** The focused tab's own numbers, in the status bar's style (that bar is the whole browser). */
function TabStats(props: { tab: TabRow }) {
  return (
    <dl class={s.stats} aria-label="This tab">
      <Stat variant="bar" label="received" value={kb(received()) || "0 B"} />
      <Stat
        variant="bar"
        label="failed"
        value={props.tab.failed ?? "off"}
        tone={props.tab.failed ? "bad" : undefined}
      />
      <Stat
        variant="bar"
        label="errors"
        value={props.tab.errors}
        tone={props.tab.errors ? "bad" : undefined}
      />
      <Stat
        variant="bar"
        label="closes in"
        value={dur(Math.max(0, props.tab.closes_in))}
        tone={closesSoon(props.tab) ? "stale" : undefined}
      />
    </dl>
  );
}

/** Icon buttons for the focused tab, in the screen card's address row; each names itself in a tooltip. */
export function TabControls() {
  const take = () => {
    const id = focused();
    if (dash.live) endTakeover();
    else if (id) startTakeover(id);
  };
  return (
    <>
      {/* while this window holds control the button hands it back: own icon and no green, so the state shows */}
      <Button
        variant={dash.live ? undefined : "accent"}
        class={s.take}
        icon={dash.live ? "release" : "take-over"}
        aria-label={dash.live ? "Release" : focusedTab()?.live ? "Open controls" : "Take over"}
        disabled={!focusedTab()}
        onClick={take}
      />
      <Button
        icon={dash.inspector ? "hide-inspector" : "show-inspector"}
        aria-label={dash.inspector ? "Hide inspector" : "Show inspector"}
        aria-expanded={dash.inspector ? "true" : "false"}
        aria-controls="panes"
        onClick={toggleInspector}
      />
      <ConfirmButton
        icon="close-tab"
        label="Close tab"
        disabled={!focusedTab()}
        resetKey={focused()}
        onConfirm={async () => {
          const id = focused();
          if (id) report("Close tab", await api.closeTab(id));
        }}
      />
    </>
  );
}
