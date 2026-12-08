import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import { getJson } from "../lib/api";
import { secs, stamp } from "../lib/format";
import { tabHref, tabLines, tabSummaries } from "../lib/history";
import type { SessionDetail, TabLog } from "../lib/types";
import { PaneTab } from "./InspectorControls";
import { Stat } from "../ui/Stat";
import d from "./Dashboard.module.css";
import { Empty } from "./Empty";
import { Header } from "./Header";
import hs from "./History.module.css";
import { HistoryConsole, HistoryFiles, HistoryNetwork } from "./HistoryPanes";
import p from "./Pane.module.css";
import s from "./TabHistory.module.css";
import { Timeline } from "./Timeline";
import { CallRow } from "./ToolCalls";
import tc from "./ToolCalls.module.css";

type PaneId = "net" | "con" | "files";
/** One past tab: its facts, its timeline, then its tool calls (the live view's card) beside Network, Console, Files. */
export function TabHistory(props: { session: string; tab: string }) {
  const [detail, setDetail] = createSignal<SessionDetail | null>(null);
  const [log, setLog] = createSignal<TabLog | null>(null);
  const [error, setError] = createSignal("");
  const [pane, setPane] = createSignal<PaneId>("net");
  onSettled(() => {
    const sid = encodeURIComponent(props.session);
    const fail = (e: Error) => setError(e.message);
    getJson<SessionDetail>(`/dashboard/history/${sid}.json`).then(setDetail, fail);
    getJson<TabLog>(`/dashboard/history/${sid}/${encodeURIComponent(props.tab)}.json`).then(
      setLog,
      fail,
    );
  });
  // this tab's network, console and shots count as its rows: retention may have left only those
  const all = createMemo(() => {
    const d = detail();
    const l = log();
    const more = l
      ? [...l.net, ...l.console, ...l.shots].map((r) => ({ tab: props.tab, at: r.at }))
      : [];
    return d ? tabSummaries(d, more) : [];
  });
  const at = () => all().findIndex((t) => t.tab === props.tab);
  const sum = () => all()[at()];
  const files = () => detail()?.files.filter((f) => f.tab === props.tab) ?? [];
  const calls = () => detail()?.calls.filter((c) => c.tab === props.tab) ?? [];
  const lines = createMemo(() => tabLines(detail(), log(), props.tab));
  const errors = () => lines().filter((l) => l.lv === "error" || l.lv === "pageerror").length;
  const failedReqs = () => (log()?.net ?? []).filter((e) => e.failure || (e.status ?? 0) >= 400);
  const near = (d: number) => (at() < 0 ? undefined : all()[at() + d]);

  return (
    <>
      <Header />
      <main class={[hs.main, s.page]}>
        <Show when={near(-1) || near(1)}>
          <nav class={s.crumbs} aria-label="Other tabs of this session">
            <span class={s.step}>
              <Show when={near(-1)}>
                {(t) => <a href={tabHref(props.session, t().tab)}>« previous tab</a>}
              </Show>
              <Show when={near(1)}>
                {(t) => <a href={tabHref(props.session, t().tab)}>next tab »</a>}
              </Show>
            </span>
          </nav>
        </Show>
        <Show when={error()}>
          <p class={hs.empty}>Could not load this tab: {error()}</p>
        </Show>
        <Show
          when={sum()}
          fallback={
            <Show when={!error()}>
              <p class={hs.empty}>{detail() && log() ? "No rows left for this tab." : "Loading"}</p>
            </Show>
          }
        >
          {(t) => (
            <>
              <header class={s.head}>
                <h2 class={s.title}>{t().title}</h2>
                <p class={s.subtitle} title={`session ${props.session}`}>
                  {props.session.slice(0, 8)}
                </p>
                <Show when={t().url}>
                  <a class={s.url} href={t().url} target="_blank" rel="noreferrer">
                    {t().url}
                  </a>
                </Show>
              </header>
              <dl class={s.stats}>
                <Stat
                  variant="tile"
                  label="Started"
                  value={
                    <time
                      datetime={new Date(t().opened).toISOString()}
                      title={new Date(t().opened).toLocaleString()}
                    >
                      {stamp(t().opened)}
                    </time>
                  }
                />
                <Stat
                  variant="tile"
                  label="Duration"
                  value={
                    t().ms == null ? (t().status === "open" ? "open" : "–") : secs(t().ms ?? 0)
                  }
                />
                <Stat
                  variant="tile"
                  label="Tool calls"
                  value={t().calls}
                  tone={t().failed ? "bad" : undefined}
                />
                <Stat variant="tile" label="Pages" value={t().visits} />
                <Stat
                  variant="tile"
                  label="Requests"
                  value={log()?.net.length ?? "…"}
                  tone={failedReqs().length ? "bad" : undefined}
                />
                <Stat variant="tile" label="Files" value={t().files} />
              </dl>
              <Timeline
                start={t().opened}
                end={t().ms == null ? null : t().opened + (t().ms ?? 0)}
                calls={calls()}
                shots={log()?.shots ?? []}
              />
              <div class={s.work}>
                <section class={[d.card, s.calls]} aria-label="Tool calls">
                  <h2 class={d.cardHead}>Tool calls</h2>
                  <ol class={tc.list}>
                    <For
                      each={calls()}
                      fallback={
                        <li>
                          <Empty art="calls">No tool calls left for this tab.</Empty>
                        </li>
                      }
                    >
                      {(c) => (
                        <li>
                          <CallRow c={c} />
                        </li>
                      )}
                    </For>
                  </ol>
                </section>
                <div class={[p.panes, s.inspect]}>
                  <div class={p.tabs}>
                    <PaneTab
                      selected={pane() === "net"}
                      onClick={() => setPane("net")}
                      count={log()?.net.length ?? 0}
                      bad={failedReqs().length}
                    >
                      Network
                    </PaneTab>
                    <PaneTab
                      selected={pane() === "con"}
                      onClick={() => setPane("con")}
                      count={lines().length}
                      bad={errors()}
                    >
                      Console
                    </PaneTab>
                    <PaneTab
                      selected={pane() === "files"}
                      onClick={() => setPane("files")}
                      count={files().length}
                    >
                      Files
                    </PaneTab>
                  </div>
                  <HistoryNetwork log={log()} hidden={pane() !== "net"} />
                  <HistoryConsole log={log()} lines={lines()} hidden={pane() !== "con"} />
                  <HistoryFiles files={files()} hidden={pane() !== "files"} />
                </div>
              </div>
            </>
          )}
        </Show>
      </main>
    </>
  );
}
