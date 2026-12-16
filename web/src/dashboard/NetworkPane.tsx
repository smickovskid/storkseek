import { createMemo, createSignal, For, Show } from "solid-js";
import { kb } from "../lib/format";
import { detailLines, netEmptyText, netOk, statusCell } from "../lib/net";
import type { NetEvent } from "../lib/types";
import { Empty } from "./Empty";
import s from "./NetworkPane.module.css";
import p from "./Pane.module.css";
import { dash, focusedTab } from "./state";
import { useStick } from "./stick";

export function StatusBadge(props: Pick<NetEvent, "status">) {
  const cell = createMemo(() => statusCell(props));
  return <span class={s[cell().cls]}>{cell().text}</span>;
}

/** The request table's header; the tab history's table has a time column first. */
export function NetHead(props: { time?: boolean }) {
  return (
    <thead>
      <tr>
        {props.time && <th>time</th>}
        <th>method</th>
        <th>status</th>
        <th>type</th>
        <th>URL</th>
        <th>ms</th>
        <th>size</th>
      </tr>
    </thead>
  );
}

function Row(props: { e: NetEvent }) {
  const [open, setOpen] = createSignal(false);
  const toggle = () => setOpen((o) => !o);
  return (
    <>
      <tr
        class={s.row}
        tabindex="0"
        onClick={toggle}
        onKeyDown={(ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            toggle();
          }
        }}
      >
        <td>{props.e.method}</td>
        <td>
          <StatusBadge status={props.e.status} />
        </td>
        <td>{props.e.type}</td>
        <td class={p.url} title={props.e.url}>
          {props.e.url}
        </td>
        <td class={p.n}>{props.e.duration_ms ?? ""}</td>
        <td class={p.n}>{props.e.sizes ? kb(props.e.sizes.responseBodySize) : ""}</td>
      </tr>
      <Show when={open()}>
        <tr class={s.detail}>
          <td colspan="6">
            <For each={detailLines(props.e)} keyed={false}>
              {(line, i) => (
                <>
                  {i ? <br /> : null}
                  {line()}
                </>
              )}
            </For>
          </td>
        </tr>
      </Show>
    </>
  );
}

/** Requests of the focused tab. A row's key is ts+url, so an update (timing, sizes) keeps its open detail. */
export function NetworkPane(props: { hidden: boolean; query: string; showStatic: boolean }) {
  const rows = createMemo(() =>
    focusedTab() ? dash.net.filter((e) => netOk(e, { q: props.query, s: props.showStatic })) : [],
  );
  const stick = useStick(() => [rows(), props.hidden]);
  const log = () => !!dash.info?.network_log;
  return (
    <div class={p.pane} hidden={props.hidden} ref={stick.ref} onScroll={stick.onScroll}>
      <table class={s.table}>
        <NetHead />
        <tbody>
          <For
            each={rows()}
            keyed={(e) => `${e.ts} ${e.url}`}
            fallback={
              <tr>
                <td colspan="6" class={p.note}>
                  <Show
                    when={!focusedTab() || !dash.net.length}
                    fallback={netEmptyText(true, dash.net.length, log())}
                  >
                    <Empty art="requests">
                      {netEmptyText(!!focusedTab(), dash.net.length, log())}
                    </Empty>
                  </Show>
                </td>
              </tr>
            }
          >
            {(e) => <Row e={e()} />}
          </For>
        </tbody>
      </table>
    </div>
  );
}
