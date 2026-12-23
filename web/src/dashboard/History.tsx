import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import { getJson } from "../lib/api";
import { ago, day, plural, secs } from "../lib/format";
import { type TabStatus, type TabSummary, tabHref, tabSummaries } from "../lib/history";
import type { HistorySession, SessionDetail } from "../lib/types";
import { Button } from "../ui/Button";
import { Facts } from "../ui/Facts";
import { Icon, type IconName } from "../ui/Icon";
import { Counter } from "../ui/Label";
import { Header } from "./Header";
import s from "./History.module.css";
import sc from "./SessionCard.module.css";

const PAGE = 50;
const STATUS: Record<TabStatus, [IconName, string]> = {
  open: ["dot-fill", "Still open"],
  failed: ["x-circle-fill", "A tool call failed"],
  ok: ["check-circle-fill", "Closed"],
  unknown: ["circle-slash", "Not known: its early rows were deleted"],
};
function TabLine(props: { t: TabSummary; session: string }) {
  const t = () => props.t;
  return (
    <li class={s.row}>
      <span class={[s.status, s[t().status]]} title={STATUS[t().status][1]}>
        <Icon name={STATUS[t().status][0]} />
        <span class={s.sr}>{STATUS[t().status][1]}</span>
      </span>
      <div class={s.what}>
        <div class={s.title}>
          <a class={s.link} href={tabHref(props.session, t().tab)} title={t().title}>
            {t().title}
          </a>
        </div>
        <div class={s.meta}>
          <Show when={t().url}>
            <span class={s.url} title={t().url}>
              {t().url}
            </span>
          </Show>
          <Show when={t().why}>{(w) => <span>{w()}</span>}</Show>
        </div>
        <Show when={t().error}>{(e) => <div class={s.error}>{e()}</div>}</Show>
      </div>
    </li>
  );
}

/** One session; its tabs load when it is first opened (native <details>). */
function SessionGroup(props: { s: HistorySession; open: boolean; hidden: boolean }) {
  const [detail, setDetail] = createSignal<SessionDetail | null>(null);
  const [error, setError] = createSignal("");
  let asked = false;
  const fetchTabs = () => {
    if (asked) return;
    asked = true;
    getJson<SessionDetail>(`/dashboard/history/${encodeURIComponent(props.s.id)}.json`).then(
      setDetail,
      (e: Error) => setError(e.message),
    );
  };
  onSettled(() => {
    if (props.open) fetchTabs();
  });
  const tabs = createMemo(() => {
    const d = detail();
    return d ? tabSummaries(d) : [];
  });
  return (
    <details
      class={[sc.card, s.group]}
      open={props.open}
      hidden={props.hidden}
      onToggle={(e) => e.currentTarget.open && fetchTabs()}
    >
      <summary class={[sc.head, s.head]}>
        <Icon name="chevron-down" class={`${sc.chev} ${s.chev}`} />
        <h2 class={s.name} title={`session ${props.s.id}`}>
          {props.s.goal ?? "No goal stated"}
          <span class={s.sid}>session {props.s.id.slice(0, 8)}</span>
        </h2>
        <Show when={props.s.failed_calls}>
          <Counter value={props.s.failed_calls} tone="danger" />
        </Show>
        <Facts
          items={[
            ["browser", plural(props.s.tabs, "tab"), "Tabs", 7],
            ["tools", plural(props.s.calls, "tool call"), "Tool calls", 13],
            ["globe", plural(props.s.visits, "page"), "Pages loaded", 9],
            ["file", plural(props.s.files, "file"), "Files saved", 8],
            ["stopwatch", secs(props.s.last_at - props.s.first_at), "First to last call", 7],
            ["calendar", ago(props.s.last_at), "Last call", 12],
          ]}
        />
      </summary>
      <Show when={error()}>
        <p class={s.note}>Could not load its tabs: {error()}</p>
      </Show>
      <Show when={detail() && !tabs().length}>
        <p class={s.note}>No tab rows left for this session.</p>
      </Show>
      <Show when={!detail() && !error()}>
        <p class={s.note}>Loading</p>
      </Show>
      <ul class={s.rows}>
        <For each={tabs()} keyed={(t) => t.tab}>
          {(t) => <TabLine t={t()} session={props.s.id} />}
        </For>
      </ul>
    </details>
  );
}

/** Past sessions, newest first, grouped by day; older pages load on demand. */
export function History() {
  const [sessions, setSessions] = createSignal<HistorySession[]>([]);
  const [more, setMore] = createSignal(false);
  const [busy, setBusy] = createSignal(true);
  const [error, setError] = createSignal("");
  const [query, setQuery] = createSignal("");
  const [errored, setErrored] = createSignal(false);

  const load = async (before?: HistorySession) => {
    setBusy(true);
    setError("");
    try {
      const q = new URLSearchParams({ limit: String(PAGE) });
      if (before) {
        q.set("before", String(before.last_at));
        q.set("before_id", before.id);
      }
      const r = await getJson<{ sessions: HistorySession[] }>(`/dashboard/history.json?${q}`);
      setSessions((old) => [...old, ...r.sessions]);
      setMore(r.sessions.length === PAGE);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  onSettled(() => {
    void load();
  });

  const match = (x: HistorySession) => {
    const q = query().trim().toLowerCase();
    return (
      (!errored() || x.failed_calls > 0) &&
      (!q || `${x.goal ?? ""} ${x.client ?? ""} ${x.id}`.toLowerCase().includes(q))
    );
  };
  // filtered sessions are hidden, not removed: their open state and loaded tabs stay
  const days = createMemo(() => {
    const out: { day: string; sessions: HistorySession[] }[] = [];
    for (const x of sessions()) {
      const d = day(x.last_at);
      if (out.at(-1)?.day !== d) out.push({ day: d, sessions: [] });
      out.at(-1)?.sessions.push(x);
    }
    return out;
  });
  const shown = createMemo(() => sessions().filter(match).length);
  const failedCount = () => sessions().filter((x) => x.failed_calls > 0).length;

  return (
    <>
      <Header />
      <main class={s.main}>
        <div class={s.bar}>
          <label class={s.search}>
            <Icon name="search" />
            <input
              type="search"
              placeholder="Filter loaded sessions by goal, agent or session id"
              aria-label="Filter sessions"
              value={query()}
              onInput={(e) => setQuery(e.currentTarget.value)}
            />
          </label>
          <fieldset class={s.segments}>
            <legend class={s.sr}>Show</legend>
            <button
              type="button"
              aria-pressed={errored() ? "false" : "true"}
              onClick={() => setErrored(false)}
            >
              All <Counter value={sessions().length} />
            </button>
            <button
              type="button"
              aria-pressed={errored() ? "true" : "false"}
              onClick={() => setErrored(true)}
            >
              Errored <Counter value={failedCount()} tone={failedCount() ? "danger" : undefined} />
            </button>
          </fieldset>
        </div>
        <For each={days()} keyed={(g) => g.day}>
          {(g) => {
            const vis = () => g().sessions.filter(match);
            return (
              <section class={s.day} aria-label={g().day} hidden={!vis().length}>
                <h2 class={s.dayHead}>
                  <span>{g().day}</span>
                  <span>{plural(vis().length, "session")}</span>
                  <span>
                    {plural(
                      vis().reduce((n, x) => n + (Number.isFinite(x.tabs) ? x.tabs : 0), 0),
                      "tab",
                    )}
                  </span>
                </h2>
                <For each={g().sessions} keyed={(x) => x.id}>
                  {(x) => (
                    <SessionGroup
                      s={x()}
                      open={x().id === sessions()[0]?.id}
                      hidden={!match(x())}
                    />
                  )}
                </For>
              </section>
            );
          }}
        </For>
        <Show when={!busy() && !error() && !shown()}>
          <p class={s.empty}>
            {sessions().length ? "No session matches." : "No past sessions yet."}
          </p>
        </Show>
        <Show when={error()}>
          <p class={s.empty}>Could not load the history: {error()}</p>
        </Show>
        <Show when={more() || busy()}>
          <Button class={s.more} disabled={busy()} onClick={() => load(sessions().at(-1))}>
            {busy() ? "Loading" : "Load older sessions"}
          </Button>
        </Show>
      </main>
    </>
  );
}
