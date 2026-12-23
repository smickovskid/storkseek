import { render } from "@solidjs/web";
import { createEffect, createSignal, For, flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import type { DashState, TabRow } from "../lib/types";
import { req, tab } from "../testing/fixtures";
import { required } from "../testing/required";
import { mount } from "../testing/testing";
import { LogPane } from "./ConsolePane";
import {
  addCalls,
  addCon,
  addEv,
  addNet,
  applySnap,
  applyState,
  clearFocusData,
  dash,
  endTakeover,
  focus,
  focused,
  LINE_CAP,
  type Line,
  startTakeover,
} from "./state";

const state = (tabs: TabRow[]): DashState => ({
  browser: "ready",
  last_reason: null,
  launch_stages: {},
  memory: {},
  age: 5,
  anon_mb: 100,
  files_mb: 0,
  viewers: 1,
  tabs,
  files: [],
});

afterEach(() => {
  vi.unstubAllGlobals();
  focus(null);
  clearFocusData();
  flush();
});

test("keyed reconcile keeps each tab's DOM node and updates it in place", () => {
  const root = document.createElement("div");
  const dispose = render(
    () => (
      <For each={dash.tabs} keyed={(t) => t.id}>
        {(t) => (
          <p data-id={t().id}>
            {t().title}
            {t().busy ? " busy" : ""}
          </p>
        )}
      </For>
    ),
    root,
  );
  applyState(
    state([
      tab({ id: "t1", title: "one" }),
      tab({ id: "t2", title: "two" }),
      tab({ id: "t3", title: "three" }),
    ]),
  );
  flush();
  const t2 = root.querySelector('[data-id="t2"]');
  applyState(state([tab({ id: "t2", title: "TWO", busy: true }), tab({ id: "t1", title: "one" })])); // fresh objects, new order
  flush();
  expect(root.querySelector('[data-id="t2"]')).toBe(t2);
  expect(required(t2).textContent).toBe("TWO busy");
  expect(root.querySelector('[data-id="t3"]')).toBeNull();
  expect([...root.querySelectorAll("p")].map((p) => p.dataset.id)).toEqual(["t2", "t1"]);
  expect(dash.info?.browser).toBe("ready");
  expect(dash.link).toBe("ok");
  dispose();
});

test("a state event that changes nothing notifies no one; an unchanged tab keeps its object", () => {
  applyState(state([tab({ id: "t1", title: "one" }), tab({ id: "t2", title: "two" })]));
  flush();
  const [tabs, info, t1] = [dash.tabs, dash.info, dash.tabs[0]];
  let runs = 0;
  const dispose = render(() => {
    createEffect(
      () => [dash.tabs, dash.info],
      () => {
        runs++;
      },
    );
    return null;
  }, document.createElement("div"));
  flush();
  runs = 0;
  applyState(state([tab({ id: "t1", title: "one" }), tab({ id: "t2", title: "two" })]));
  flush(); // fresh, equal objects
  expect([runs, dash.tabs === tabs, dash.info === info]).toEqual([0, true, true]);
  applyState(state([tab({ id: "t1", title: "one" }), tab({ id: "t2", title: "TWO" })]));
  flush();
  expect([runs, dash.tabs[0] === t1, dash.tabs[1].title]).toEqual([1, true, "TWO"]);
  dispose();
});

test("useStick: new lines scroll a reader at the bottom down, never one who scrolled up", () => {
  const [lines, setLines] = createSignal<Line[]>([]);
  const { el, dispose } = mount(() => <LogPane lines={lines()} hidden={false} empty="none" />);
  const pane = required(el.querySelector<HTMLElement>("div"));
  // 100 px per line the DOM holds, a 100 px window: the stick runs after the new rows are in
  Object.defineProperty(pane, "scrollHeight", {
    get: () => pane.querySelectorAll("div").length * 100,
  });
  Object.defineProperty(pane, "clientHeight", { value: 100 });
  Object.defineProperty(pane, "scrollTop", { value: 0, writable: true });
  const add = (...texts: string[]) => {
    setLines((l) => [...l, ...texts.map((text) => ({ ts: null, text, lv: "" }))]);
    flush();
  };
  const scrollTo = (top: number) => {
    pane.scrollTop = top;
    pane.dispatchEvent(new Event("scroll"));
  };
  add("a", "b", "c", "d", "e");
  expect(pane.scrollTop).toBe(500); // starts at the bottom: follows
  scrollTo(200); // the reader scrolls up
  add("f");
  expect(pane.scrollTop).toBe(200); // not moved
  scrollTo(490); // back within 20 px of the bottom
  add("g");
  expect(pane.scrollTop).toBe(700);
  dispose();
});

test("console lines carry their level; equal texts stay distinct rows; cap at 500", () => {
  addCon("[error] x", 1);
  addCon("[error] x", 2);
  addCon("plain", null);
  flush();
  expect(dash.con.map((l) => [l.lv, l.ts])).toEqual([
    ["error", 1],
    ["error", 2],
    ["", null],
  ]);
  for (let i = 0; i < LINE_CAP; i++) addEv(`e${i}`);
  flush();
  expect(dash.ev).toHaveLength(LINE_CAP);
  expect(dash.ev[0].text).toBe("e0");
  addEv("last");
  flush();
  expect(dash.ev[0].text).toBe("e1");
});

test("snap: backlog without timestamps, dialogs prefixed, net upserted", () => {
  addNet(req({ ts: 1, status: null }));
  applySnap({
    net: [req({ ts: 1, status: 200 }), req({ ts: 2 })],
    console: ["[warning] w"],
    dialogs: ["alert: hi"],
  });
  flush();
  expect(dash.net.map((e) => [e.ts, e.status])).toEqual([
    [1, 200],
    [2, 200],
  ]);
  expect(dash.con).toEqual([{ ts: null, text: "[warning] w", lv: "warning" }]);
  expect(dash.ev).toEqual([{ ts: null, text: "dialog alert: hi", lv: "" }]);
});

test("focus change ends the takeover and writes the hash", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    calls.push(url);
    return new Response(JSON.stringify({ url: "/live/t1?k=key" }), { status: 200 });
  });
  focus("t1");
  flush();
  await startTakeover("t1");
  flush();
  expect(dash.live).toBe("http://localhost:3000/live/t1?k=key");
  focus("t2");
  flush();
  expect([dash.live, focused(), location.hash]).toEqual([null, "t2", "#t2"]);
  expect(calls).toEqual(["/dashboard/tab/t1/takeover", "/live/t1/release?k=key"]);
  endTakeover(); // nothing held: no second release
  focus(null);
  flush();
  expect([calls.length, location.hash]).toEqual([2, ""]);
});

test("a failed takeover is reported in Events", async () => {
  vi.stubGlobal("fetch", async () => new Response("busy", { status: 409 }));
  await startTakeover("t1");
  flush();
  expect(dash.live).toBeNull();
  expect(dash.ev.at(-1)?.text).toBe("Take over failed (409)");
});

test("tool calls: an end replaces its running row, a backlog repeat replaces itself, never back to running", () => {
  const run = { tool: "click", args: { ref: 3 }, at: 2000, ok: null, ms: null, error: null };
  const done = { ...run, ok: true, ms: 120 };
  addCalls([{ tool: "browse", args: {}, at: 1000, ok: true, ms: 900, error: null }]);
  addCalls([run]);
  addCalls([done]);
  addCalls([done, { ...run, at: 1500 }]); // backlog after the live event, and an older call arriving late
  addCalls([run]);
  flush();
  expect(dash.calls.map((c) => [c.at, c.ok])).toEqual([
    [1000, true],
    [1500, null],
    [2000, true],
  ]);
  clearFocusData();
  flush();
  expect(dash.calls).toEqual([]);
});

test("a takeover resolving after a focus change releases its lease", async () => {
  const reply = Promise.withResolvers<Response>();
  const fetch = vi.fn().mockReturnValueOnce(reply.promise).mockResolvedValue(new Response());
  vi.stubGlobal("fetch", fetch);
  focus("t1");
  const done = startTakeover("t1");
  await Promise.resolve();
  focus("t2");
  reply.resolve(Response.json({ url: "/live/t1?k=old" }));
  await done;
  flush();
  expect(dash.live).toBeNull();
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    "/dashboard/tab/t1/takeover",
    "/live/t1/release?k=old",
  ]);
});

test("a takeover reply that cannot be read after a focus change adds no event", async () => {
  const reply = Promise.withResolvers<Response>();
  vi.stubGlobal("fetch", vi.fn().mockReturnValueOnce(reply.promise));
  focus("t1");
  const done = startTakeover("t1");
  await Promise.resolve();
  focus("t2");
  reply.resolve(new Response("{", { status: 200 }));
  await done;
  flush();
  expect([dash.live, dash.ev]).toEqual([null, []]);
});
