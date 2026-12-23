import { render } from "@solidjs/web";
import { flush } from "solid-js";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { nav } from "../lib/api";
import { tab } from "../testing/fixtures";
import { required } from "../testing/required";
import { dash, focus, frame } from "./state";
import { setVisible, useStream } from "./stream";

class FakeES {
  static all: FakeES[] = [];
  static CLOSED = 2;
  readyState = 1;
  listeners: Record<string, (e: MessageEvent) => void> = {};
  onerror: (() => Promise<void>) | null = null;
  constructor(public url: string) {
    FakeES.all.push(this);
  }
  addEventListener(kind: string, fn: (e: MessageEvent) => void) {
    this.listeners[kind] = fn;
  }
  close() {
    this.readyState = FakeES.CLOSED;
  }
  emit(kind: string, data: unknown) {
    this.listeners[kind](new MessageEvent(kind, { data: JSON.stringify(data) }));
  }
}
const open = () => FakeES.all.filter((s) => s.readyState !== FakeES.CLOSED);
const mount = () =>
  render(() => {
    useStream();
    return null;
  }, document.createElement("div"));

beforeEach(() => {
  FakeES.all = [];
  vi.stubGlobal("EventSource", FakeES);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("one stream; focus reopens it for the tab; hidden closes it; dispose closes the last", () => {
  const dispose = mount();
  flush();
  expect(open().map((s) => s.url)).toEqual(["/dashboard/events"]);
  open()[0].emit("state", { browser: "ready", tabs: [tab({ id: "t 1" })], files: [] });
  open()[0].emit("console", "[error] boom");
  flush();
  expect(dash.tabs.map((t) => t.id)).toEqual(["t 1"]);
  expect(dash.con.map((l) => l.text)).toEqual(["[error] boom"]);
  focus("t 1");
  flush();
  expect(open().map((s) => s.url)).toEqual(["/dashboard/events?tab=t%201"]);
  expect(dash.con).toEqual([]); // panes cleared for the new stream
  setVisible(false);
  flush();
  expect([open().length, dash.link]).toEqual([0, "paused"]);
  setVisible(true);
  flush();
  expect(open()).toHaveLength(1);
  dispose();
  expect(open()).toHaveLength(0);
  expect(FakeES.all).toHaveLength(3);
  focus(null);
  flush();
});

test("every SSE kind reaches the store", () => {
  const dispose = mount();
  flush();
  const es = open()[0];
  es.emit("snap", { net: [], console: [], dialogs: ["confirm: ok?"] });
  es.emit("open", null);
  es.emit("snap", { net: [], console: ["line"], dialogs: ["confirm: ok?"] });
  es.emit("calls", [{ tool: "browse", at: 1, ok: true }]);
  es.emit("call", { tool: "click", at: 2, ok: true });
  es.emit("net", { ts: 1, method: "GET", status: 404, type: "document", url: "https://a.test/" });
  es.emit("event", "navigated");
  es.emit("life", "tab t1 closed");
  es.emit("dropped", 3);
  es.emit("frame", { ts: Date.now() / 1000, jpg: "AA" });
  flush();
  expect(dash.ev.map((l) => l.text)).toEqual([
    "dialog confirm: ok?",
    "navigated",
    "tab t1 closed",
    "3 events skipped (this window fell behind)",
  ]);
  expect(dash.con.map((line) => line.text)).toEqual(["line"]);
  expect(dash.calls.map((call) => call.tool)).toEqual(["browse", "click"]);
  expect(frame()).toBe("data:image/jpeg;base64,AA");
  expect(dash.net[0].status).toBe(404);
  dispose();
});

test("error: reconnecting; closed + 401 goes to login; closed + other retries after 5 s", async () => {
  vi.useFakeTimers();
  const go = vi.spyOn(nav, "go").mockImplementation(() => {});
  let status = 401;
  vi.stubGlobal("fetch", async () => new Response("", { status }));
  const dispose = mount();
  flush();
  const es = open()[0];
  es.readyState = 0;
  await required(es.onerror)();
  flush();
  expect([dash.link, go.mock.calls.length]).toEqual(["reconnecting", 0]); // still connecting: the browser retries
  es.readyState = FakeES.CLOSED;
  await required(es.onerror)();
  expect(go).toHaveBeenCalledWith("/login?next=%2Fdashboard");
  status = 503;
  await required(es.onerror)();
  expect(FakeES.all).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(5000);
  flush();
  expect(FakeES.all).toHaveLength(2);
  expect(open()).toHaveLength(1);
  dispose();
});

test("retiring a stream during the status check cancels its retry", async () => {
  vi.useFakeTimers();
  const reply = Promise.withResolvers<Response>();
  vi.stubGlobal("fetch", () => reply.promise);
  const dispose = mount();
  flush();
  const es = open()[0];
  es.readyState = FakeES.CLOSED;
  const done = required(es.onerror)();
  focus("new");
  flush();
  reply.resolve(new Response("", { status: 503 }));
  await done;
  await vi.advanceTimersByTimeAsync(5000);
  flush();
  expect(FakeES.all).toHaveLength(2);
  dispose();
  focus(null);
  flush();
});
