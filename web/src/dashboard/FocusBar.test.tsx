import { flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import { tab } from "../testing/fixtures";
import { required } from "../testing/required";
import { byLabel, mount, reset, state, text } from "../testing/testing";
import st from "../ui/Stat.module.css";
import { FocusBar, TabControls } from "./FocusBar";
import { LiveView } from "./LiveView";
import { addFrame, addNet, applyState, dash, focus } from "./state";

afterEach(() => {
  reset();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const fetches: string[] = [];
const stubFetch = (status = 200, body: unknown = { url: "/live/t1?k=key" }) => {
  fetches.length = 0;
  vi.stubGlobal("fetch", async (url: string) => {
    fetches.push(url);
    return new Response(JSON.stringify(body), { status });
  });
};

test("focus bar text: nothing, the tab, a closed tab reads as nothing", () => {
  const { el, dispose } = mount(() => (
    <>
      <FocusBar />
      <TabControls />
    </>
  ));
  expect(text(required(el.firstElementChild).children[0])).toBe(
    "No tab selectedPick a tab on the left, or an alarm above, to watch it live.",
  );
  applyState(state([tab({ id: "t1", title: "One", session: "abcd1234" })]));
  focus("t1");
  flush();
  expect(text(required(el.firstElementChild).children[0])).toBe("Onehttps://a.test/"); // no tab id chip
  applyState(state([]));
  flush();
  expect(text(required(el.firstElementChild).children[0])).toBe(
    "No tab selectedPick a tab on the left, or an alarm above, to watch it live.",
  );
  expect(required(byLabel(el, "Take over")).disabled).toBe(true);
  dispose();
});

test("take over shows the VNC view and becomes Release; Open controls when someone else holds it", async () => {
  stubFetch();
  const { el, dispose } = mount(() => (
    <>
      <TabControls />
      <LiveView />
    </>
  ));
  applyState(state([tab({ id: "t1" })]));
  focus("t1");
  flush();
  const icon = (l: string) => required(byLabel(el, l)?.querySelector("path")).getAttribute("d");
  const takeIcon = icon("Take over");
  required(byLabel(el, "Take over")).click();
  await vi.waitFor(() => {
    flush();
    expect(dash.live).not.toBeNull();
  });
  flush();
  expect(icon("Release")).not.toBe(takeIcon); // Release looks different from Take over
  expect(required(el.querySelector("iframe")).getAttribute("src")).toBe(
    "http://localhost:3000/live/t1?k=key#embed",
  );
  expect(required(el.querySelector("iframe")).title).toBe("Control of the selected tab");
  required(byLabel(el, "Release")).click();
  flush();
  expect(el.querySelector("iframe")).toBeNull();
  expect(fetches).toEqual(["/dashboard/tab/t1/takeover", "/live/t1/release?k=key"]);
  applyState(state([tab({ id: "t1", live: true })]));
  flush();
  expect(byLabel(el, "Open controls")).toBeDefined();
  dispose();
});

test("inspector toggle label and aria-expanded", () => {
  const { el, dispose } = mount(() => <TabControls />);
  const b = required(byLabel(el, "Hide inspector"));
  expect([b.getAttribute("aria-expanded"), b.getAttribute("aria-controls")]).toEqual([
    "true",
    "panes",
  ]);
  b.click();
  flush();
  expect([b.getAttribute("aria-label"), b.getAttribute("aria-expanded"), dash.inspector]).toEqual([
    "Show inspector",
    "false",
    false,
  ]);
  dispose();
});

test("Close tab needs a second click; the result lands in Events; focus change disarms", async () => {
  stubFetch(404);
  const { el, dispose } = mount(() => <TabControls />);
  applyState(state([tab({ id: "t1" }), tab({ id: "t2" })]));
  focus("t1");
  flush();
  required(byLabel(el, "Close tab")).click();
  flush();
  required(byLabel(el, "Click again to confirm")).click();
  flush();
  await vi.waitFor(() => {
    flush();
    expect(dash.ev.at(-1)?.text).toBe("Close tab: failed (404)");
  });
  required(byLabel(el, "Close tab")).click();
  flush();
  focus("t2");
  flush();
  expect(byLabel(el, "Close tab")).toBeDefined(); // disarmed by the focus change
  dispose();
});

test("live view: hint texts, latest frame as an image, closed tab", () => {
  const { el, dispose } = mount(() => <LiveView />);
  expect(text(el)).toBe("Pick a tab to watch it live.");
  expect(el.querySelector('[aria-hidden="true"]')).not.toBeNull();
  applyState(state([tab({ id: "t1" })]));
  focus("t1");
  flush();
  expect(text(el)).toBe("Waiting for frames");
  expect(el.querySelector('[aria-hidden="true"]')).toBeNull();
  addFrame({ ts: Date.now() / 1000, jpg: "QUJD" });
  flush();
  const img = required(el.querySelector("img"));
  expect([img.getAttribute("src"), img.alt, text(el)]).toEqual([
    "data:image/jpeg;base64,QUJD",
    "Live view of the selected tab",
    "",
  ]);
  addFrame({ ts: Date.now() / 1000, jpg: "REVG" });
  flush();
  expect(el.querySelector("img")).toBe(img);
  expect(img.getAttribute("src")).toBe("data:image/jpeg;base64,REVG");
  applyState(state([]));
  flush();
  expect([el.querySelector("img"), text(el)]).toEqual([null, "Pick a tab to watch it live."]);
  dispose();
});

test("tab stats: bytes received, failures and errors in red when above zero, closes in", () => {
  const { el, dispose } = mount(() => <FocusBar />);
  expect(el.querySelector("dl")).toBeNull(); // no tab, no stats
  applyState(state([tab({ id: "t1", doc: 200, failed: 2, errors: 0, closes_in: 540 })]));
  focus("t1");
  const sizes = (body: number) => ({
    requestHeadersSize: 9,
    requestBodySize: 9,
    responseHeadersSize: 24,
    responseBodySize: body,
  });
  addNet({
    ts: 1,
    method: "GET",
    status: 200,
    type: "document",
    url: "https://a.test/",
    sizes: sizes(1000),
  });
  addNet({
    ts: 2,
    method: "GET",
    status: 200,
    type: "image",
    url: "https://a.test/x.png",
    sizes: sizes(1000),
  });
  flush();
  const dl = required(el.querySelector<HTMLElement>("dl[aria-label='This tab']"));
  expect(text(dl)).toBe("received2.0 KBfailed2errors0closes in9 min");
  const failed = [...dl.querySelectorAll("dd")][1];
  expect([
    failed.classList.contains(st.bad),
    [...dl.querySelectorAll("dd")][2].classList.contains(st.bad),
  ]).toEqual([true, false]);
  dispose();
});
