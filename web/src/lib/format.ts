// Text formatting shared by the dashboard. No Solid imports (tested in node).
import type { ToolCall } from "./types";

export const dur = (s: number): string => {
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} d`;
};

export const kb = (n: number | null | undefined): string => {
  if (n == null || n < 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
};

export const hhmmss = (ts: number): string => new Date(ts * 1000).toLocaleTimeString();

/** "1 tab", "3 tabs"; a missing or non-numeric count reads as 0. */
export const plural = (n: number | null | undefined, w: string): string => {
  const c = Number.isFinite(n) ? (n as number) : 0;
  return `${c} ${w}${c === 1 ? "" : "s"}`;
};

/** Console lines start with "[level]"; "" when they do not. */
export const lineLevel = (line: string): string => /^\[(\w+)\]/.exec(line)?.[1] ?? "";

const rel = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
/** "5 minutes ago", "yesterday": a past ms timestamp relative to now. */
export const ago = (ms: number | null | undefined, now = Date.now()): string => {
  if (!Number.isFinite(ms)) return "–";
  const s = Math.round(((ms as number) - now) / 1000);
  const a = Math.abs(s);
  if (a < 60) return rel.format(s, "second");
  if (a < 3600) return rel.format(Math.round(s / 60), "minute");
  if (a < 86400) return rel.format(Math.round(s / 3600), "hour");
  return rel.format(Math.round(s / 86400), "day");
};

/** "Dec 3, 11:03 PM": a short local date and time on one line; "–" when missing. */
export const stamp = (ms: number | null | undefined): string =>
  Number.isFinite(ms)
    ? new Date(ms as number).toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })
    : "–";

/** A day heading for a ms timestamp: "Today", "Yesterday", else the local date. */
export const day = (ms: number | null | undefined, now = Date.now()): string => {
  if (!Number.isFinite(ms)) return "Unknown date";
  const d = new Date(ms as number).toDateString();
  if (d === new Date(now).toDateString()) return "Today";
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (d === yesterday.toDateString()) return "Yesterday";
  return new Date(ms as number).toLocaleDateString(undefined, { dateStyle: "medium" });
};

/** A duration in ms as "7 s", "2 min"; "–" when missing or negative. */
export const secs = (ms: number | null | undefined) =>
  Number.isFinite(ms) && (ms as number) >= 0 ? dur(Math.round((ms as number) / 1000)) : "–";

const argText = ([k, v]: [string, unknown]): string => {
  if (k === "url" || k === "query") return String(v).replace(/^https?:\/\//, "");
  return `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`;
};

/** "browse github.com/x", "click ref=24": url and query bare, the rest key=value; tab is the card's own tab. */
export const callText = (c: ToolCall) =>
  [
    c.tool,
    ...Object.entries(c.args)
      .filter(([k]) => k !== "tab")
      .map(argText),
  ].join(" ");
