import { flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import type { SessionDetail, TabLog } from "../lib/types";
import { required } from "../testing/required";
import { byText, mount, text } from "../testing/testing";
import { TabHistory } from "./TabHistory";
import { Timeline } from "./Timeline";

const T = 1_796_314_900_000;
const detail: SessionDetail = {
  session: { id: "s 1", client: "codex", client_version: null, first_at: T, last_at: T + 9000 },
  tabs: [
    { tab: "t1", opened_at: T, closed_at: T + 9000, why: "closed by tab_close", goal: "audit" },
    { tab: "t2", opened_at: T + 100, closed_at: T + 200, why: null, goal: null },
  ],
  visits: [{ tab: "t1", url: "https://a.test/x", status: 200, title: "A page", at: T + 500 }],
  calls: [
    {
      tab: "t1",
      tool: "browse",
      args: { url: "https://a.test/x" },
      ok: true,
      ms: 1000,
      at: T + 10,
      error: null,
    },
    {
      tab: "t1",
      tool: "click",
      args: { ref: 63 },
      ok: false,
      ms: 15000,
      at: T + 2000,
      error: "Timeout 15000ms",
    },
  ],
  events: [{ tab: "t1", kind: "dialog", text: "alert: hi", at: T + 700 }],
  files: [
    { name: "a.pdf", tab: "t1", size: 2048, at: T + 600, present: true },
    { name: "gone.pdf", tab: "t1", size: 1, at: T + 700, present: false },
  ],
};
const log: TabLog = {
  net: [
    {
      at: T + 400,
      method: "GET",
      status: 200,
      type: "document",
      url: "https://a.test/x",
      ms: 90,
      bytes: 5000,
      failure: null,
    },
    {
      at: T + 450,
      method: "GET",
      status: null,
      type: "image",
      url: "https://a.test/i.png",
      ms: null,
      bytes: null,
      failure: "NS_BINDING_ABORTED",
    },
  ],
  console: [{ at: T + 480, level: "pageerror", text: "boom" }],
  net_truncated: true,
  console_truncated: false,
  shots: [
    { id: 1, at: T + 1100, tool: "browse", url: "https://a.test/x" },
    { id: 2, at: T + 17100, tool: "click", url: "https://a.test/x" },
  ],
};

const urls: string[] = [];
afterEach(() => {
  urls.length = 0;
  vi.unstubAllGlobals();
});

test("one tab: facts, calls, network, console, timeline and files", async () => {
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal("fetch", async (url: string) => {
    urls.push(url);
    return new Response(JSON.stringify(url.endsWith("/t1.json") ? log : detail));
  });
  const { el, dispose } = mount(() => <TabHistory session="s 1" tab="t1" />);
  await vi.waitFor(() => {
    flush();
    expect(el.querySelector("dl")).not.toBeNull();
    expect(text(el.querySelector("dl"))).toContain("Requests2");
  });
  expect(urls.sort()).toEqual([
    "/dashboard/history/s%201.json",
    "/dashboard/history/s%201/t1.json",
  ]);
  expect(text(el.querySelector("h2"))).toBe("A page");
  expect(text(el.querySelector("dl"))).toMatch(
    /^Started\w{3} \d+, \d+:\d\d\s?[AP]M.*Tool calls2Pages1Requests2Files2$/,
  ); // Started on one line, no status tile
  expect(text(el.querySelector("header p"))).toBe("s 1"); // the session id as the subtitle
  expect(el.querySelectorAll("header p")).toHaveLength(1); // no status line, only the subtitle
  expect(text(el.querySelector('nav[aria-label="Other tabs of this session"]'))).toContain(
    "next tab »",
  );

  // the live view's rows: one per call, nothing under them
  const calls = [...el.querySelectorAll("ol > li")].map(text);
  expect(calls).toHaveLength(2);
  expect(calls[0]).toMatch(/^browse a\.test\/x1\.0s/);
  expect(calls[1]).toMatch(/^click ref=6315\.0s.*Timeout 15000ms$/);

  required(byText(el, "Network2")).click();
  flush();
  const rows = () => [...el.querySelectorAll("tbody tr")].map(text);
  expect(rows()).toHaveLength(1); // the image is static, hidden until "Show static"
  required(el.querySelector<HTMLInputElement>("input[type=checkbox]")).click();
  flush();
  expect(rows()[1]).toContain("failed");
  expect(rows()[1]).toContain("NS_BINDING_ABORTED");
  expect(text(el)).toContain("Showing the last 2.");

  required(byText(el, "Console2")).click();
  flush();
  expect(text(el)).toContain("[pageerror] boom");
  expect(text(el)).toContain("[dialog] alert: hi"); // events read with the console, by time

  // the timeline: a bar per call, frames by time, a click opens the frame full size
  const tl = required(el.querySelector('section[aria-label="Timeline"]'));
  expect(text(tl.querySelector("h2"))).toMatch(/^Timeline 2/);
  expect([...tl.querySelectorAll("span[title]")].map((b) => b.getAttribute("title"))).toEqual([
    "browse a.test/x, at +0s",
    "click ref=63, at +2s",
  ]);
  const frames = [...tl.querySelectorAll("button img")].map((i) => i.getAttribute("src"));
  expect(frames).toHaveLength(12); // every slot shows the latest frame before its time
  expect(frames[0]).toBe("/dashboard/shots/1.webp?v=2");
  expect(frames[11]).toBe("/dashboard/shots/2.webp?v=2");
  required(tl.querySelector<HTMLButtonElement>("button[aria-label^=Screenshot]")).click();
  flush();
  const box = required(tl.querySelector("dialog"));
  expect(box.open).toBe(true);
  expect(text(box.querySelector("h2"))).toBe("Screenshot 1 of 2");
  const facts = () => [...box.querySelectorAll("footer li")].map(text);
  expect(facts()).toEqual(["+1.1s", "browse a.test/x", "https://a.test/x"]);
  required(byText(box, "next ›")).click();
  flush();
  expect(facts()).toEqual(["+17.1s", "click ref=63", "https://a.test/x"]);

  const links = [...el.querySelectorAll("a[download]")].map((a) => a.getAttribute("href"));
  expect(links).toEqual(["/dashboard/files/a.pdf"]); // the deleted file has no link
  dispose();
});

test("a tab with only network, console or shot rows left still shows them; prev/next by its time", async () => {
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, removeEventListener() {} }));
  const only = { ...log, net: [{ ...log.net[0], at: T + 5000 }], console: [], shots: [] };
  const empty = { ...only, net: [] };
  vi.stubGlobal(
    "fetch",
    async (url: string) =>
      new Response(
        JSON.stringify(url.endsWith("/t3.json") ? only : url.endsWith("/t9.json") ? empty : detail),
      ),
  );
  const nav = (el: HTMLElement) => el.querySelector('nav[aria-label="Other tabs of this session"]');

  const t3 = mount(() => <TabHistory session="s 1" tab="t3" />);
  await vi.waitFor(() => {
    flush();
    expect(text(t3.el.querySelector("dl"))).toContain("Requests1");
  });
  expect(text(t3.el.querySelector("h2"))).toBe("t3");
  expect(
    [...required(nav(t3.el)).querySelectorAll("a")].map((a) => [text(a), a.getAttribute("href")]),
  ).toEqual([["« previous tab", "/dashboard/history?session=s%201&tab=t2"]]); // opened last, so no next tab
  t3.dispose();

  const t9 = mount(() => <TabHistory session="s 1" tab="t9" />);
  await vi.waitFor(() => {
    flush();
    expect(text(t9.el)).toContain("No rows left for this tab.");
  });
  expect(nav(t9.el)).toBeNull(); // not a "next tab" to the session's first tab
  t9.dispose();
});

test("timeline labels navigation actions from both catalog versions", () => {
  const actions = ["back", "forward", "reload"];
  const calls = actions.flatMap((action, i) => [
    { ...detail.calls[0], at: T + 2 * i, tool: action, args: {} },
    { ...detail.calls[0], at: T + 2 * i + 1, tool: "page_navigation", args: { action } },
  ]);
  const { el, dispose } = mount(() => <Timeline start={T} end={null} calls={calls} shots={[]} />);
  const bars = [...el.querySelectorAll("span[title]")];
  expect(bars.map(text)).toEqual(actions.flatMap((action) => [action, action]));
  for (const [i, bar] of bars.entries()) {
    expect(bar.getAttribute("title")).toContain(
      i % 2 ? `page_navigation action=${text(bar)}, at` : `${text(bar)}, at`,
    );
  }
  dispose();
});
