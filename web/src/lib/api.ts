import type { Setting } from "./types";
// Dashboard reads and actions. Each action returns what the caller reports: ok and the HTTP status.
export const nav = { go: (url: string) => location.assign(url) }; // replaced in tests (jsdom cannot navigate)

/** GET a dashboard JSON. 401 (session expired) sends the page to /login and never settles;
 *  other failures throw "<status> <error>". */
export async function getJson<T>(url: string): Promise<T> {
  const r = await fetch(url, { cache: "no-store" });
  if (r.status === 401) {
    nav.go(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
    return new Promise<T>(() => {});
  }
  if (!r.ok)
    throw new Error(`${r.status} ${(await r.json().catch(() => ({}))).error ?? ""}`.trim());
  return r.json();
}

/** A rejected fetch (server unreachable) becomes a failed Response: ok false, status 0. */
const post = (url: string, init: RequestInit = {}) =>
  fetch(url, { method: "POST", ...init }).catch(() => Response.error());

export interface Result {
  ok: boolean;
  status: number;
}

export const closeTab = async (id: string): Promise<Result> => {
  const r = await post(`/dashboard/tab/${encodeURIComponent(id)}/close`);
  return { ok: r.ok, status: r.status };
};

export const killBrowser = async (): Promise<Result> => {
  const r = await post("/dashboard/browser/kill");
  return { ok: r.ok, status: r.status };
};

/** On success, `url` is the tab's live page (/live/{tab}?k=...), resolved against this page. */
export const takeover = async (id: string): Promise<Result & { url?: URL }> => {
  const r = await post(`/dashboard/tab/${encodeURIComponent(id)}/takeover`);
  if (!r.ok) return { ok: false, status: r.status };
  try {
    return { ok: true, status: r.status, url: new URL((await r.json()).url, location.href) };
  } catch {
    return { ok: false, status: r.status };
  }
};

/** Hands the tab back to automation. keepalive: also sent from pagehide. */
export const release = (live: URL): Promise<Response> =>
  post(`${live.pathname}/release${live.search}`, { keepalive: true });

/** Saves some settings; on success `rows` is every setting as the server now has it. */
export const saveSettings = async (
  values: Record<string, number>,
): Promise<Result & { rows?: Setting[]; error?: string }> => {
  const r = await post("/dashboard/settings", {
    headers: { "content-type": "application/json" },
    body: JSON.stringify(values),
  });
  const body = await r.json().catch(() => ({}));
  if (r.ok) return { ok: true, status: r.status, rows: body };
  return { ok: false, status: r.status, error: body.error ?? String(r.status) };
};
