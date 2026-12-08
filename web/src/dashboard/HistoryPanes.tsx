import { createMemo, createSignal, For, Show } from "solid-js";
import { hhmmss, kb } from "../lib/format";
import { netOk } from "../lib/net";
import type { SessionDetail, TabLog } from "../lib/types";
import { LogPane } from "./ConsolePane";
import { Empty } from "./Empty";
import s from "./HistoryPanes.module.css";
import { NetworkFilters } from "./InspectorControls";
import { NetHead, StatusBadge } from "./NetworkPane";
import p from "./Pane.module.css";
import type { Line } from "./state";

/** A past tab's requests with the live view's filters (kept across pane switches: it stays mounted). */
export function HistoryNetwork(props: { log: TabLog | null; hidden: boolean }) {
  const [query, setQuery] = createSignal("");
  const [showStatic, setShowStatic] = createSignal(false);
  const net = createMemo(() =>
    (props.log?.net ?? []).filter((e) => netOk(e, { q: query(), s: showStatic() })),
  );
  return (
    <div class={s.scroll} hidden={props.hidden}>
      <div class={p.ctl}>
        <NetworkFilters
          query={query()}
          showStatic={showStatic()}
          setQuery={setQuery}
          setShowStatic={setShowStatic}
        />
        <Show when={props.log?.net_truncated}>
          <span>Showing the last {props.log?.net.length}.</span>
        </Show>
      </div>
      <table class={s.net}>
        <NetHead time />
        <tbody>
          <For
            each={net()}
            fallback={
              <tr>
                <td colspan="7" class={s.emptyCell}>
                  <Empty art="requests">
                    {props.log?.net.length
                      ? "No requests match the filter."
                      : "No requests recorded."}
                  </Empty>
                </td>
              </tr>
            }
          >
            {(e) => (
              <tr title={e.failure ?? undefined}>
                <td>{hhmmss(e.at / 1000)}</td>
                <td>{e.method}</td>
                <td>
                  <StatusBadge status={e.status} />
                </td>
                <td>{e.type}</td>
                <td class={p.url} title={e.url}>
                  {e.url}
                  <Show when={e.failure}>{(f) => <div class={s.failure}>{f()}</div>}</Show>
                </td>
                <td class={p.n}>{e.ms ?? ""}</td>
                <td class={p.n}>{kb(e.bytes)}</td>
              </tr>
            )}
          </For>
        </tbody>
      </table>
    </div>
  );
}

/** A past tab's console with its events (lib/history tabLines). */
export function HistoryConsole(props: { log: TabLog | null; lines: Line[]; hidden: boolean }) {
  return (
    <div class={[s.scroll, s.log]} hidden={props.hidden}>
      <Show when={props.log?.console_truncated}>
        <div class={p.note}>Showing the last {props.log?.console.length}.</div>
      </Show>
      <LogPane
        lines={props.lines}
        hidden={false}
        empty={<Empty art="console">No console output recorded.</Empty>}
      />
    </div>
  );
}

/** The files a past tab saved; a deleted one keeps its name without a link. */
export function HistoryFiles(props: { files: SessionDetail["files"]; hidden: boolean }) {
  return (
    <ul class={[s.files, s.scroll]} hidden={props.hidden}>
      <For
        each={props.files}
        fallback={
          <li class={s.emptyItem}>
            <Empty art="files">No files saved in this tab.</Empty>
          </li>
        }
      >
        {(f) => (
          <li>
            <Show when={f.present} fallback={<span class={s.muted}>{f.name}</span>}>
              <a href={`/dashboard/files/${encodeURIComponent(f.name)}`} download>
                {f.name}
              </a>
            </Show>
            <span class={s.muted}>{kb(f.size)}</span>
            <span class={s.muted}>{hhmmss(f.at / 1000)}</span>
            <Show when={!f.present}>
              <span class={s.muted}>deleted from the exchange dir</span>
            </Show>
          </li>
        )}
      </For>
    </ul>
  );
}
