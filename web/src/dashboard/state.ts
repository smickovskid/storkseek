// The dashboard's state as plain signals, its write functions, and the focused tab (kept in location.hash).
// No store: createStore/reconcile were ~25 KB of the 102 KB bundle. keep() gives the part of reconcile we used:
// unchanged rows keep their object, and an update that changes nothing notifies no one.
import { createSignal } from "solid-js";
import * as api from "../lib/api";
import { lineLevel } from "../lib/format";
import { upsertNet } from "../lib/net";
import type { DashState, FileEntry, Frame, NetEvent, Snap, TabRow, ToolCall } from "../lib/types";

export const LINE_CAP = 500;
export interface Line {
  ts: number | null;
  text: string;
  lv: string;
}
export type Link = "connecting" | "reconnecting" | "paused" | "ok";
type Info = Omit<DashState, "tabs" | "files">;

const [info, setInfo] = createSignal<Info | null>(null); // null until the first state event
const [tabs, setTabs] = createSignal<TabRow[]>([]);
const [files, setFiles] = createSignal<FileEntry[]>([]);
const [net, setNet] = createSignal<NetEvent[]>([]);
const [con, setCon] = createSignal<Line[]>([]);
const [ev, setEv] = createSignal<Line[]>([]);
const [calls, setCalls] = createSignal<ToolCall[]>([]); // oldest first
const [link, setLinkTo] = createSignal<Link>("connecting");
const [live, setLive] = createSignal<string | null>(null); // this window's takeover: the tab's /live/... URL while shown here
const [inspector, setInspector] = createSignal(true); // inspector panes shown

/** Read-only view of the state; each field reads (and tracks) its signal. Write through the functions below. */
export const dash = {
  get info() {
    return info();
  },
  get tabs() {
    return tabs();
  },
  get files() {
    return files();
  },
  get net() {
    return net();
  },
  get con() {
    return con();
  },
  get ev() {
    return ev();
  },
  get calls() {
    return calls();
  },
  get link() {
    return link();
  },
  get live() {
    return live();
  },
  get inspector() {
    return inspector();
  },
};

const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b);

/** `next` with each row equal to the old row of the same key replaced by that old object; the old array itself
 *  when nothing changed. Lists render keyed by id, so a changed row updates its node in place. */
export function keep<T>(old: T[], next: T[], key: (x: T) => string): T[] {
  const byKey = new Map(old.map((x) => [key(x), x]));
  const out = next.map((x) => {
    const o = byKey.get(key(x));
    return o !== undefined && same(o, x) ? o : x;
  });
  return out.length === old.length && out.every((x, i) => x === old[i]) ? old : out;
}

const [focused, setFocused] = createSignal<string | null>(location.hash.slice(1) || null);
export { focused };
export const focusedTab = () => dash.tabs.find((t) => t.id === focused());

// High-frequency values that replace wholesale: plain signals, not store fields.
const [frame, setFrame] = createSignal<string | null>(null); // data: URL of the latest JPEG
export { frame };

export function applyState(d: DashState) {
  const { tabs: t, files: f, ...i } = d;
  setTabs((old) => keep(old, t, (x) => x.id));
  // the focused tab closed: drop its panes' data instead of showing a dead session's
  if (focused() && !t.some((x) => x.id === focused())) focus(null);
  setFiles((old) => keep(old, f, (x) => x.name));
  if (!same(info(), i)) setInfo(i); // any info change re-runs all info readers (a few text nodes)
  setLinkTo("ok");
}

const capped = (list: Line[]) => (list.length > LINE_CAP ? list.slice(-LINE_CAP) : list);
const conLine = (text: string, ts: number | null): Line => ({ ts, text, lv: lineLevel(text) });
const upserted = (list: NetEvent[], es: NetEvent[]) => {
  const n = list.slice();
  for (const e of es) upsertNet(n, e);
  return n;
};
export const addCon = (text: string, ts: number | null) =>
  setCon((l) => capped([...l, conLine(text, ts)]));
export const addEv = (text: string, ts: number | null = Date.now() / 1000) =>
  setEv((l) => capped([...l, { ts, text, lv: "" }]));
export const addNet = (e: NetEvent) => setNet((l) => upserted(l, [e]));

// a call is its start ms and tool; two calls of one tool starting in the same ms on one tab merge
export const callKey = (c: ToolCall) => c.at + c.tool;
/** Backlog and live events both land here: a call's end replaces its running row, a repeat replaces itself. */
export function addCalls(cs: ToolCall[]) {
  setCalls((l) => {
    const n = l.slice();
    for (const c of cs) {
      const i = n.findLastIndex((x) => callKey(x) === callKey(c));
      if (i < 0) n.push(c);
      else if (n[i].ok === null || c.ok !== null) n[i] = c; // never back to running
    }
    n.sort((a, b) => a.at - b.at);
    return n.length > LINE_CAP ? n.slice(-LINE_CAP) : n;
  });
}

export function applySnap(d: Snap) {
  setNet((l) => upserted(l, d.net));
  setCon((l) => capped([...l, ...d.console.map((text) => conLine(text, null))]));
  setEv((l) =>
    capped([...l, ...d.dialogs.map((text) => ({ ts: null, text: `dialog ${text}`, lv: "" }))]),
  );
}

export const addFrame = (f: Frame) => setFrame(`data:image/jpeg;base64,${f.jpg}`);

/** A new stream re-sends the focused tab's backlog: start from empty. Called by whatever reopens the
 *  stream (focus change, becoming visible, the retry timer), so it lands in the same flush as that write. */
export function clearFocusData() {
  setNet([]);
  setCon([]);
  setEv([]);
  setCalls([]);
  setFrame(null);
}

export const setLink = setLinkTo;
export const toggleInspector = () => setInspector((v) => !v);

/** Back to the state before the first event (tests). */
export function resetDash() {
  setInfo(null);
  setTabs([]);
  setFiles([]);
  setLinkTo("connecting");
  setLive(null);
  setInspector(true);
}

let takeoverGeneration = 0;
// The server reuses an active lease key. Finish stale releases before acquiring again.
let takeoverWork: Promise<unknown> = Promise.resolve();

/** Ends this window's takeover: the view goes back to the screencast and the tab back to automation. */
export function endTakeover() {
  takeoverGeneration++;
  const url = live();
  if (!url) return;
  setLive(null);
  takeoverWork = api.release(new URL(url));
}

export async function startTakeover(id: string) {
  const generation = ++takeoverGeneration;
  const acquire = async () => {
    if (generation !== takeoverGeneration) return;
    const r = await api.takeover(id);
    if (generation !== takeoverGeneration) {
      if (r.url) await api.release(r.url);
      return;
    }
    if (!r.ok || !r.url) return addEv(`Take over failed (${r.status})`);
    setLive(r.url.href);
  };
  takeoverWork = takeoverWork.then(acquire, acquire);
  await takeoverWork;
}

/** Focus change: ends the takeover, clears the panes; the stream then reopens for the new tab.
 *  The Close tab button disarms itself when the focused id changes (ConfirmButton resetKey). */
export function focus(id: string | null) {
  if (id === focused()) return;
  endTakeover();
  clearFocusData();
  setFocused(id);
  history.replaceState(null, "", id ? `#${id}` : location.pathname);
}
