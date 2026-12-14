import { createSignal, For, Match, Show, Switch } from "solid-js";
import { PaneTab, NetworkFilters } from "./InspectorControls";
import { ConsolePane } from "./ConsolePane";
import { EventsPane } from "./EventsPane";
import { FilesPane } from "./FilesPane";
import p from "./Pane.module.css";
import { NetworkPane } from "./NetworkPane";
import { dash, focusedTab } from "./state";

type PaneId = "net" | "con" | "ev" | "files";
const LEVELS = ["error", "warning", "log", "info", "debug", "pageerror"];

/** Network, Console, Events and Files. Filters live here, so they survive pane switches. */
export function Inspector(props: { class?: string }) {
  const [pane, setPane] = createSignal<PaneId>("net");
  const [query, setQuery] = createSignal("");
  const [showStatic, setShowStatic] = createSignal(false);
  const [level, setLevel] = createSignal("");
  const errors = () => dash.con.filter((l) => l.lv === "error" || l.lv === "pageerror").length;
  return (
    <div id="panes" class={[p.panes, props.class]}>
      <div class={p.tabs}>
        <PaneTab selected={pane() === "net"} onClick={() => setPane("net")} count={dash.net.length}>
          Network
        </PaneTab>
        <PaneTab
          selected={pane() === "con"}
          onClick={() => setPane("con")}
          count={dash.con.length}
          bad={errors()}
        >
          Console
        </PaneTab>
        <PaneTab selected={pane() === "ev"} onClick={() => setPane("ev")} count={dash.ev.length}>
          Events
        </PaneTab>
        <PaneTab
          selected={pane() === "files"}
          onClick={() => setPane("files")}
          count={focusedTab() ? dash.files.length : 0}
        >
          Files
        </PaneTab>
      </div>
      <Show when={pane() === "net" || pane() === "con"}>
        <div class={p.ctl}>
          <Switch>
            <Match when={pane() === "net"}>
              <NetworkFilters
                query={query()}
                showStatic={showStatic()}
                setQuery={setQuery}
                setShowStatic={setShowStatic}
                size={24}
              />
            </Match>
            <Match when={pane() === "con"}>
              <select aria-label="Console level" onChange={(e) => setLevel(e.currentTarget.value)}>
                <option value="" selected={level() === ""}>
                  All levels
                </option>
                <For each={LEVELS}>{(l) => <option selected={level() === l}>{l}</option>}</For>
              </select>
            </Match>
          </Switch>
        </div>
      </Show>
      <NetworkPane hidden={pane() !== "net"} query={query()} showStatic={showStatic()} />
      <ConsolePane hidden={pane() !== "con"} level={level()} />
      <EventsPane hidden={pane() !== "ev"} />
      <FilesPane hidden={pane() !== "files"} />
    </div>
  );
}
