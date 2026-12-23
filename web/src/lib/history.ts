// One past session's tabs as list rows (no Solid imports: tested in node).
import type { SessionDetail, TabLog } from "./types";

/** open: still open when read; failed: a tool call on it failed; ok: closed cleanly;
 *  unknown: retention dropped its tab row, so open/closed is not known. */
export type TabStatus = "open" | "failed" | "ok" | "unknown";

export interface TabSummary {
  tab: string;
  title: string; // last page title, else last URL, else the goal, else the tab id
  url: string; // last page visited, "" when none is left
  status: TabStatus;
  why: string | null; // why it closed, as the server wrote it
  opened: number; // ms; the first row seen when the tab row is gone
  ms: number | null; // open to close; null while open or unknown
  calls: number;
  failed: number;
  visits: number;
  files: number;
  error: string | null; // the last failed call's message
}

/** The history page of one tab. */
export const tabHref = (session: string, tab: string): string =>
  `/dashboard/history?session=${encodeURIComponent(session)}&tab=${encodeURIComponent(tab)}`;

function statusOf(row: SessionDetail["tabs"][number] | undefined, failed: number): TabStatus {
  if (row?.closed_at === null) return "open";
  if (failed) return "failed";
  return row ? "ok" : "unknown";
}

/** Every tab the session's rows name, oldest first. Retention prunes each table by its own clock and
 *  can drop a tab's early rows (even its tab row) while later ones remain, so the ids come from all
 *  lists; `more` adds rows the session detail does not hold (a tab's network, console, shots). */
export function tabSummaries(
  d: SessionDetail,
  more: { tab: string; at: number }[] = [],
): TabSummary[] {
  const ids = new Set<string>();
  for (const r of [...d.tabs, ...d.visits, ...d.calls, ...d.files, ...d.events, ...more])
    if (r.tab) ids.add(r.tab);
  return [...ids]
    .map((id): TabSummary => {
      const row = d.tabs.find((t) => t.tab === id);
      const visits = d.visits.filter((v) => v.tab === id);
      const calls = d.calls.filter((c) => c.tab === id);
      const bad = calls.filter((c) => !c.ok);
      const last = visits.at(-1);
      const titled = visits.findLast((v) => v.title)?.title;
      const files = d.files.filter((f) => f.tab === id);
      const events = d.events.filter((e) => e.tab === id);
      const seen = [...visits, ...calls, ...files, ...events, ...more.filter((r) => r.tab === id)];
      return {
        tab: id,
        title: titled || last?.url || row?.goal || id,
        url: last?.url ?? "",
        status: statusOf(row, bad.length),
        why: row?.why ?? null,
        opened: row?.opened_at ?? Math.min(...seen.map((r) => r.at)),
        ms: row?.closed_at != null ? row.closed_at - row.opened_at : null,
        calls: calls.length,
        failed: bad.length,
        visits: visits.length,
        files: files.length,
        error: bad.at(-1)?.error ?? null,
      };
    })
    .sort((a, b) => a.opened - b.opened);
}

/** A past tab's console lines with its events and the browser's (tab null) while it was open, by
 *  time, as "[level] text" log lines. */
export function tabLines(d: SessionDetail | null, log: TabLog | null, tab: string) {
  const row = d?.tabs.find((r) => r.tab === tab);
  const [open, shut] = [row?.opened_at ?? -Infinity, row?.closed_at ?? Infinity];
  const events = (d?.events ?? [])
    .filter((e) => e.tab === tab || (e.tab === null && e.at >= open && e.at <= shut))
    .map((e) => ({ at: e.at, level: e.kind, text: e.text }));
  return [...(log?.console ?? []), ...events]
    .sort((a, b) => a.at - b.at)
    .map((l) => ({ ts: l.at / 1000, lv: l.level, text: `[${l.level}] ${l.text}` }));
}
