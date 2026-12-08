import { createSignal, Show } from "solid-js";
import * as api from "../lib/api";
import { dur } from "../lib/format";
import { Button } from "../ui/Button";
import { ConfirmDialog } from "../ui/ConfirmDialog";
import { Stat } from "../ui/Stat";
import { report } from "./FocusBar";
import s from "./StatusBar.module.css";
import { dash } from "./state";

const LINK_TEXT = {
  connecting: "connecting",
  reconnecting: "reconnecting",
  paused: "paused while this browser tab is hidden",
  ok: "",
};

/** Browser service health: the numbers of the last state, or the stream's condition while there is none;
 *  at the right end Kill browser, which acts on that whole browser (every session), not on one tab. */
export function StatusBar() {
  const message = () => LINK_TEXT[dash.link] || (dash.info ? "" : "connecting");
  const [killing, setKilling] = createSignal(false); // the Kill browser dialog is open
  const ready = () => dash.info?.browser === "ready";
  return (
    <footer role="contentinfo" class={s.footer} aria-label="Browser service status">
      <dl class={s.grid}>
        <Show
          when={!message() && dash.info}
          fallback={<Stat variant="bar" value={message()} tone="wait" />}
        >
          {(i) => (
            <>
              <Stat variant="bar" label="browser" value={i().browser} />
              <Show when={i().age != null}>
                <Stat
                  variant="bar"
                  label="uptime"
                  value={dur(i().age ?? 0).split(" ")[0]}
                  unit={dur(i().age ?? 0).split(" ")[1]}
                />
              </Show>
              <Stat variant="bar" label="tabs" value={dash.tabs.length} />
              <Stat
                variant="bar"
                label="memory"
                value={i().anon_mb}
                unit={typeof i().anon_mb === "number" ? "MB" : ""}
              />
              <Stat variant="bar" label="files" value={i().files_mb} unit="MB" />
              <Stat variant="bar" label="viewers" value={i().viewers} />
            </>
          )}
        </Show>
      </dl>
      <Button
        variant="danger"
        icon="kill-browser"
        class={s.kill}
        aria-label={ready() ? "Kill browser" : "Kill browser (no browser running)"}
        onClick={() => setKilling(true)}
        disabled={!ready()}
      />
      <ConfirmDialog
        open={killing()}
        title="Kill the browser?"
        confirmLabel="Kill browser"
        onConfirm={async () => report("Kill browser", await api.killBrowser())}
        onClose={() => setKilling(false)}
      >
        Every agent session loses its open tabs. The next tool call starts a new browser.
      </ConfirmDialog>
    </footer>
  );
}
