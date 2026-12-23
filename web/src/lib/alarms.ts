// Alarms derived from the state the server sends every 5 s.
import { dur, plural } from "./format";
import type { DashState, Level, TabRow } from "./types";

export type Alarm = [Level, string];
const RANK: Record<Level, number> = { hi: 0, med: 1, lo: 2 };

/** Idle and about to be reaped (the window the alarm and the sidebar highlight use). */
export const closesSoon = (t: TabRow): boolean => !t.busy && !t.live && t.closes_in <= 120;

export function alarmsOf(t: TabRow): Alarm[] {
  const a: Alarm[] = [];
  if (t.doc_bad)
    a.push(["hi", t.doc === "failed" ? "page failed to load" : `page returned ${t.doc}`]);
  if (t.live) a.push(["med", "taken over"]);
  if (t.busy && t.idle >= 60) a.push(["med", `tool call running ${dur(t.idle)}`]);
  if (t.errors) a.push(["lo", plural(t.errors, "page error")]);
  if (closesSoon(t)) a.push(["lo", `closes in ${dur(Math.max(0, t.closes_in))}`]);
  return a;
}

export const levelOf = (a: Alarm[]): Level | "" =>
  a.length ? a.reduce<Level>((m, [p]) => (RANK[p] < RANK[m] ? p : m), "lo") : "";

export interface AlarmRow {
  t: TabRow;
  a: Alarm[];
  p: Level;
}

/** Tabs with alarms, highest level first, then by id in numeric order (t2 before t10). */
export const sortedAlarms = (tabs: TabRow[]): AlarmRow[] =>
  tabs
    .map((t) => ({ t, a: alarmsOf(t) }))
    .filter((r) => r.a.length)
    .map((r) => ({ ...r, p: levelOf(r.a) as Level }))
    .sort(
      (x, y) => RANK[x.p] - RANK[y.p] || x.t.id.localeCompare(y.t.id, undefined, { numeric: true }),
    );

/** The grey text after the alarm buttons; the bar shows only while `alarmed` is at least 1. */
export function quietText(d: Pick<DashState, "browser" | "tabs">, alarmed: number): string {
  if (d.browser !== "ready") return `Browser ${d.browser}`;
  const quiet = d.tabs.length - alarmed;
  if (!quiet) return "";
  return `${quiet} other ${quiet === 1 ? "tab" : "tabs"} quiet`;
}
