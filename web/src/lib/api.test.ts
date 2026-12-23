// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { required } from "../testing/required";
import { closeTab, getJson, killBrowser, nav, release, saveSettings, takeover } from "./api";

const calls: [string, RequestInit][] = [];
const answer = (status: number, body: unknown = {}) =>
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    calls.push([url, init]);
    return new Response(JSON.stringify(body), { status });
  });
afterEach(() => {
  calls.length = 0;
  vi.unstubAllGlobals();
});

test("closeTab and killBrowser POST and report the status", async () => {
  answer(200);
  expect(await closeTab("t 1")).toEqual({ ok: true, status: 200 });
  answer(404);
  expect(await killBrowser()).toEqual({ ok: false, status: 404 });
  expect(calls.map(([u, i]) => [u, i.method])).toEqual([
    ["/dashboard/tab/t%201/close", "POST"],
    ["/dashboard/browser/kill", "POST"],
  ]);
});

test("a rejected fetch (server unreachable) reports failed with status 0", async () => {
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
  expect(await closeTab("t1")).toEqual({ ok: false, status: 0 });
  expect(await takeover("t1")).toEqual({ ok: false, status: 0 });
  expect(await saveSettings({ a: 1 })).toEqual({ ok: false, status: 0, error: "0" });
});

test("takeover resolves the live URL; failure carries the status only", async () => {
  answer(200, { url: "/live/t1?k=abc" });
  const ok = await takeover("t1");
  expect(ok.ok && ok.url?.pathname + required(ok.url).search).toBe("/live/t1?k=abc");
  answer(409);
  expect(await takeover("t1")).toEqual({ ok: false, status: 409 });
});

test("release POSTs to /release with the key, keepalive", async () => {
  answer(200);
  await release(new URL("http://x.test/live/t1?k=abc"));
  expect(calls[0][0]).toBe("/live/t1/release?k=abc");
  expect(calls[0][1]).toMatchObject({ method: "POST", keepalive: true });
});

test("getJson: body on 200, '<status> <error>' thrown otherwise, /login on 401", async () => {
  answer(200, { a: 1 });
  expect(await getJson("/x")).toEqual({ a: 1 });
  expect(calls[0][1]).toMatchObject({ cache: "no-store" });
  answer(404, { error: "unknown session" });
  await expect(getJson("/x")).rejects.toThrow("404 unknown session");
  const go = vi.spyOn(nav, "go").mockImplementation(() => {});
  answer(401);
  void getJson("/x");
  await vi.waitFor(() =>
    expect(go).toHaveBeenCalledWith(`/login?next=${encodeURIComponent(location.pathname)}`),
  );
});
