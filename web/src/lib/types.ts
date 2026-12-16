// Mirrors the payloads of app.py dash_state() (with browser.py vitals()) and the SSE events.

export type Level = "hi" | "med" | "lo";

export interface TabRow {
  id: string;
  session: string; // first 8 chars
  goal: string; // what the agent is doing in this tab, "" until its first browse/search
  agent: string; // the MCP client's name, "" until a tool call names it
  url: string;
  title: string;
  idle: number; // s since last tool call
  busy: boolean; // a tool call holds the tab
  live: boolean; // taken over by a human
  closes_in: number; // s until the idle reaper closes it
  failed: number | null; // failed requests, last 5 min; null: the network log is off
  errors: number; // page errors, last 5 min
  doc: number | "failed" | null;
  doc_bad: boolean;
}

export interface FileEntry {
  name: string;
  size: number;
  session: string; // first 8 chars, "" when unknown
  expires_in: number;
  mtime: number;
}

export interface DashState {
  browser: string;
  last_reason: string | null;
  launch_stages: Record<string, number>;
  memory: Record<string, unknown>;
  age: number | null;
  anon_mb: number | "unknown";
  files_mb: number;
  viewers: number;
  network_log: boolean; // the dashboard setting: requests are recorded
  tabs: TabRow[];
  files: FileEntry[];
}

export interface NetEvent {
  ts: number;
  method: string;
  status: number | null;
  type: string;
  url: string;
  timing?: Record<string, number>;
  duration_ms?: number | null;
  sizes?: {
    requestHeadersSize: number;
    requestBodySize: number;
    responseHeadersSize: number;
    responseBodySize: number;
  };
  sizes_error?: string;
  failure?: string;
}

/** One tool call on the focused tab: from the history backlog, or live (ok and ms null while it runs). */
export interface ToolCall {
  tool: string;
  args: Record<string, unknown>; // the allowlisted arguments (db.py ARG_KEYS)
  at: number; // start, ms since the epoch
  ok: boolean | null;
  ms: number | null;
  error: string | null; // a failure's reason as the agent got it; null when ok, running or not recorded
}

export interface Snap {
  net: NetEvent[];
  console: string[];
  dialogs: string[];
}
export interface Frame {
  ts: number;
  jpg: string;
}

// Session history: app.py dashboard_history*. Times are ms since the epoch.
export interface HistorySession {
  id: string;
  client: string | null;
  client_version: string | null;
  first_at: number;
  last_at: number; // start of the last tool call
  calls: number;
  failed_calls: number;
  tabs: number;
  visits: number;
  files: number;
  goal: string | null; // the first goal an agent stated in the session
}

export interface SessionDetail {
  session: Omit<HistorySession, "calls" | "failed_calls" | "tabs" | "visits" | "files" | "goal">;
  tabs: {
    tab: string;
    opened_at: number;
    closed_at: number | null;
    why: string | null;
    goal: string | null;
  }[];
  visits: { tab: string; url: string; status: number | null; title: string | null; at: number }[];
  calls: (ToolCall & { tab: string | null; ok: boolean })[];
  events: { tab: string | null; kind: string; text: string; at: number }[];
  files: { name: string; tab: string | null; size: number; at: number; present: boolean }[];
}

/** app.py dashboard_history_tab: the newest 5000 of each list, oldest first. */
export interface TabLog {
  net: {
    at: number;
    method: string;
    status: number | null;
    type: string;
    url: string;
    ms: number | null;
    bytes: number | null;
    failure: string | null;
  }[];
  console: { at: number; level: string; text: string }[];
  net_truncated: boolean;
  console_truncated: boolean;
  shots: Shot[]; // every screenshot of the tab, oldest first
}

/** A screenshot taken after a page-changing tool call (tool) or a page load ("load"). */
export interface Shot {
  id: number; // /dashboard/shots/<id>.webp
  at: number;
  tool: string;
  url: string | null;
}

/** app.py settings_rows: one dashboard setting, a whole number in `unit`. */
export interface Setting {
  key: string;
  group: string;
  label: string;
  unit: string;
  value: number;
  default: number;
  min: number;
  max: number;
  help: string; // what it does, for the tooltip
  toggle: boolean; // 0/1: a checkbox, off/on
}
