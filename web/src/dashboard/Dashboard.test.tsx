import { flush } from "solid-js";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { tab } from "../testing/fixtures";
import { required } from "../testing/required";
import { byLabel, byText, mount, reset, state, stubFullscreen, text } from "../testing/testing";
import { Dashboard } from "./Dashboard";
import { StatusBar } from "./StatusBar";
import { applyState, dash, setLink } from "./state";

class FakeES {
  static all: FakeES[] = [];
  static CLOSED = 2;
  readyState = 1;
  onerror = null;
  constructor(public url: string) {
    FakeES.all.push(this);
  }
  addEventListener() {}
  close() {
    this.readyState = FakeES.CLOSED;
  }
}
const fetches: [string, RequestInit][] = [];

beforeEach(() => {
  FakeES.all = [];
  fetches.length = 0;
  vi.stubGlobal("EventSource", FakeES);
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    fetches.push([url, init]);
    return new Response(JSON.stringify({ url: "/live/t1?k=key" }), { status: 200 });
  });
});
afterEach(() => {
  reset();
  vi.unstubAllGlobals();
});

test("header: logo, name, account menu holding theme toggle and log out", () => {
  const { el, dispose } = mount(() => <Dashboard />);
  const h = required(el.querySelector("header"));
  expect([!!h.querySelector("h1 img"), text(h.querySelector("h1"))]).toEqual([true, "Storkseek"]);
  const menu = required(h.querySelector("[popover]"));
  expect(
    required(h.querySelector("button[aria-label=Account]")).getAttribute("popovertarget"),
  ).toBe(menu.id);
  expect(required(menu.querySelector("button")).textContent).toMatch(/^(Light|Dark) mode$/);
  expect(required(menu.querySelector("a")).getAttribute("href")).toBe("/logout");
  dispose();
});

test("status bar: connecting, numbers, reconnecting, paused", () => {
  const { el, dispose } = mount(() => <StatusBar />);
  const stats = () => text(el.querySelector("dl")); // the numbers, not the Kill browser dialog
  expect(stats()).toBe("connecting");
  applyState(state([tab()], { age: 7200 }));
  flush();
  expect(stats()).toBe("browserreadyuptime2htabs1memory100MBfiles3MBviewers2");
  applyState(state([], { age: null, anon_mb: "unknown" }));
  flush();
  expect(stats()).toBe("browserreadytabs0memoryunknownfiles3MBviewers2");
  setLink("reconnecting");
  flush();
  expect(stats()).toBe("reconnecting");
  setLink("paused");
  flush();
  expect(stats()).toBe("paused while this browser tab is hidden");
  dispose();
});

test("hidden browser tab closes the stream; pagehide releases a takeover with keepalive", async () => {
  const { el, dispose } = mount(() => <Dashboard />);
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  flush();
  expect([FakeES.all.every((s) => s.readyState === FakeES.CLOSED), dash.link]).toEqual([
    true,
    "paused",
  ]);
  Object.defineProperty(document, "hidden", { value: false, configurable: true });
  document.dispatchEvent(new Event("visibilitychange"));
  flush();
  expect(FakeES.all.filter((s) => s.readyState !== FakeES.CLOSED)).toHaveLength(1);
  applyState(state([tab({ id: "t1" })]));
  location.hash = "#t1";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  flush();
  required(byLabel(el, "Take over")).click();
  await vi.waitFor(() => {
    flush();
    expect(dash.live).not.toBeNull();
  });
  window.dispatchEvent(new Event("pagehide"));
  flush();
  expect(fetches.at(-1)).toEqual(["/live/t1/release?k=key", { method: "POST", keepalive: true }]);
  dispose();
});

test("the Full screen button controls the Screen card, and that card goes full screen", async () => {
  const fs = stubFullscreen();
  try {
    const { el, dispose } = mount(() => <Dashboard />);
    applyState(state([tab({ id: "t1" })]));
    location.hash = "#t1";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    flush();
    const button = required(byLabel(el, "Full screen"));
    const card = required(el.querySelector("section[aria-label=Screen]"));
    expect(button.getAttribute("aria-controls")).toBe(card.id);
    button.click();
    await vi.waitFor(() => expect(byLabel(el, "Exit full screen")).toBeDefined());
    expect(fs.calls).toEqual([card]);
    dispose();
  } finally {
    fs.restore();
  }
});

test("hiding the inspector marks the focus section", () => {
  const { el, dispose } = mount(() => <Dashboard />);
  const section = required(el.querySelector<HTMLElement>("#focus"));
  const before = section.className;
  required(byLabel(el, "Hide inspector")).click();
  flush();
  expect(section.className).not.toBe(before);
  required(byLabel(el, "Show inspector")).click();
  flush();
  expect(section.className).toBe(before);
  dispose();
});

test("address bar: lock for https and the url; Kill browser (status bar) asks in a dialog first", async () => {
  const { el, dispose } = mount(() => <Dashboard />);
  applyState(state([tab({ id: "t1", url: "https://example.com/" })]));
  location.hash = "#t1";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  flush();
  const bar = required(el.querySelector("[aria-label=Screen] div"));
  expect([!!bar.querySelector("span svg"), text(bar.querySelector("span"))]).toEqual([
    true,
    "https://example.com/",
  ]);
  const d = required(el.querySelector("dialog"));
  const x = required(el.querySelector<HTMLButtonElement>("button[aria-label='Kill browser']"));
  for (const browser of ["stopped", "starting", "retiring", "failed"]) {
    // only a running browser can be killed
    applyState(state([tab({ id: "t1", url: "https://example.com/" })], { browser }));
    flush();
    expect([x.disabled, x.getAttribute("aria-label")]).toEqual([
      true,
      "Kill browser (no browser running)",
    ]);
  }
  applyState(state([tab({ id: "t1", url: "https://example.com/" })]));
  flush(); // ready
  expect([x.disabled, x.getAttribute("aria-label")]).toEqual([false, "Kill browser"]);
  x.click();
  flush();
  expect(d.open).toBe(true);
  required(byText(d, "Cancel")).click();
  flush();
  expect([d.open, fetches]).toEqual([false, []]);
  required(el.querySelector<HTMLButtonElement>("button[aria-label='Kill browser']")).click();
  flush();
  required([...d.querySelectorAll("button")].find((b) => text(b) === "Kill browser")).click();
  flush();
  await vi.waitFor(() => {
    flush();
    expect(dash.ev.at(-1)?.text).toBe("Kill browser: done");
  });
  expect([d.open, fetches.map((f) => f[0])]).toEqual([false, ["/dashboard/browser/kill"]]);
  dispose();
});
