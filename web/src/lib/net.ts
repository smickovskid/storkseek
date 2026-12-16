// Network pane logic: one row per request, keyed by (ts, url).
import { hhmmss, kb } from "./format";
import type { NetEvent } from "./types";

export const NET_CAP = 500;
const STATIC = new Set(["image", "font", "stylesheet", "media"]);

/** Replace the entry with the same ts+url, else append and drop the oldest past the cap. Mutates `list`. */
export function upsertNet(list: NetEvent[], e: NetEvent): void {
  const i = list.findIndex((x) => x.ts === e.ts && x.url === e.url);
  if (i >= 0) list[i] = e;
  else {
    list.push(e);
    if (list.length > NET_CAP) list.shift();
  }
}

export interface NetFilter {
  q: string;
  s: boolean;
}

/** `q` is matched case-insensitively against the URL; static types only with `s`. */
export const netOk = (e: Pick<NetEvent, "type" | "url">, f: NetFilter): boolean =>
  (f.s || !STATIC.has(e.type)) && (!f.q || e.url.toLowerCase().includes(f.q.toLowerCase()));

export const netEmptyText = (focused: boolean, total: number, log: boolean): string =>
  !focused
    ? "Pick a tab to see its requests."
    : total
      ? "No requests match the filter."
      : log
        ? "No requests yet."
        : "Network log is off. Turn it on in Settings.";

/** Status cell: "failed" or the code, with the class that colours it (s2..s5, fail). */
export const statusCell = (e: Pick<NetEvent, "status">): { text: string; cls: string } =>
  e.status == null
    ? { text: "failed", cls: "fail" }
    : { text: String(e.status), cls: `s${String(e.status)[0]}` };

/** The lines of an expanded row: phases, sizes (or why not), URL and time. */
export function detailLines(e: NetEvent): string[] {
  const t = e.timing || {};
  const ph = (a: string, b: string) =>
    t[a] >= 0 && t[b] >= 0 ? `${(t[b] - t[a]).toFixed(1)} ms` : "-";
  const s = e.sizes;
  const tail = `${e.url} at ${hhmmss(e.ts)}`;
  if (e.failure) return [`failed: ${e.failure}`, tail];
  if (!e.timing) return ["no timing yet (request not finished)", tail];
  return [
    `DNS ${ph("domainLookupStart", "domainLookupEnd")}, connect ${ph("connectStart", "connectEnd")}, TLS ${ph("secureConnectionStart", "connectEnd")}` +
      `, waiting ${ph("requestStart", "responseStart")}, receiving ${ph("responseStart", "responseEnd")}, total ${e.duration_ms ?? "-"} ms`,
    s
      ? `request headers ${kb(s.requestHeadersSize)}, body ${kb(s.requestBodySize)}; response headers ${kb(s.responseHeadersSize)}, body ${kb(s.responseBodySize)}`
      : e.sizes_error
        ? `sizes failed: ${e.sizes_error}`
        : "sizes not read yet",
    tail,
  ];
}
