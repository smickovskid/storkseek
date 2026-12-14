import { For, Show } from "solid-js";
import { groupFiles } from "../lib/files";
import { dur, kb } from "../lib/format";
import { Empty } from "./Empty";
import p from "./Pane.module.css";
import { dash, focused, focusedTab } from "./state";

/** The exchange dir, grouped by the focused tab's session, other open sessions and earlier ones. */
export function FilesPane(props: { hidden: boolean }) {
  return (
    <div class={p.pane} hidden={props.hidden}>
      <table>
        <tbody>
          <For each={focusedTab() ? groupFiles(dash.files, dash.tabs, focused()) : []}>
            {(g) => (
              <>
                <tr>
                  <th colspan="3">{g.title}</th>
                </tr>
                <For each={g.files} keyed={(f) => f.name}>
                  {(f) => (
                    <tr>
                      <td class={p.url}>
                        <a href={`/dashboard/files/${encodeURIComponent(f().name)}`} download>
                          {f().name}
                        </a>
                      </td>
                      <td class={p.n}>{kb(f().size)}</td>
                      <td>expires in {dur(Math.max(0, f().expires_in))}</td>
                    </tr>
                  )}
                </For>
              </>
            )}
          </For>
        </tbody>
      </table>
      <Show when={!focusedTab() || !dash.files.length}>
        <Empty art="files">
          {focusedTab() ? "No files saved yet." : "Pick a tab to see its files."}
        </Empty>
      </Show>
    </div>
  );
}
