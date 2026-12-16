import { flush } from "solid-js";
import { afterEach, expect, test } from "vitest";
import { req, tab } from "../lib/fixtures";
import { hhmmss } from "../lib/format";
import { required } from "../required";
import lb from "../ui/Label.module.css";
import { Inspector } from "./Inspector";
import n from "./NetworkPane.module.css";
import p from "./Pane.module.css";
import { addCon, addEv, addNet, applySnap, applyState, dash, focus, focused } from "./state";
import { mount, reset, state, text } from "./testing";

afterEach(reset);

const panes = (el: Element) => [...el.querySelectorAll<HTMLElement>(`#panes > .${p.pane}`)];
const visiblePane = (el: Element) => required(panes(el).find((x) => !x.hidden));
const switchTo = (el: Element, name: string) => {
  buttons(el, name).click();
  flush();
};
const buttons = (el: Element, name: string) =>
  required([...el.querySelectorAll("button")].find((b) => text(b).startsWith(name)));

test("pane tabs with counts (red when something failed); controls per pane, kept across switches", () => {
  const { el, dispose } = mount(() => <Inspector />);
  expect([...el.querySelectorAll("button")].map(text)).toEqual([
    "Network0",
    "Console0",
    "Events0",
    "Files0",
  ]);
  applyState(state([tab({ id: "t1" })]));
  focus("t1");
  flush();
  addNet(req({ ts: Date.now() / 1000, status: 503 }));
  addCon("[error] a", 1);
  addCon("[pageerror] b", 2);
  addCon("[log] c", 3);
  flush();
  expect([...el.querySelectorAll("button")].map(text)).toEqual([
    "Network1",
    "Console3",
    "Events0",
    "Files0",
  ]);
  expect(el.querySelectorAll(`button .${lb.danger}`)).toHaveLength(1); // console errors only, failed requests are normal
  const search = required(el.querySelector<HTMLInputElement>("input[type=search]"));
  search.value = "zzz";
  search.dispatchEvent(new InputEvent("input", { bubbles: true }));
  const box = required(el.querySelector<HTMLInputElement>("input[type=checkbox]"));
  box.checked = true;
  box.dispatchEvent(new Event("change", { bubbles: true }));
  flush();
  expect(text(visiblePane(el).querySelector("tbody"))).toBe("No requests match the filter.");
  switchTo(el, "Console");
  expect(buttons(el, "Console").getAttribute("aria-pressed")).toBe("true");
  expect(buttons(el, "Network").getAttribute("aria-pressed")).toBe("false");
  expect(el.querySelector("input")).toBeNull();
  const sel = required(el.querySelector("select"));
  expect([...sel.options].map((o) => o.text)).toEqual([
    "All levels",
    "error",
    "warning",
    "log",
    "info",
    "debug",
    "pageerror",
  ]);
  sel.value = "pageerror";
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  flush();
  expect([...visiblePane(el).children].map(text)).toEqual([`${hhmmss(2)}[pageerror] b`]);
  switchTo(el, "Network");
  expect([
    required(el.querySelector<HTMLInputElement>("input[type=search]")).value,
    required(el.querySelector<HTMLInputElement>("input[type=checkbox]")).checked,
  ]).toEqual(["zzz", true]);
  switchTo(el, "Console");
  expect(required(el.querySelector("select")).value).toBe("pageerror");
  dispose();
});

test("network: empty texts, static filter, status colours, Enter/click toggle a detail row kept across updates", () => {
  const { el, dispose } = mount(() => <Inspector />);
  const body = () => required(el.querySelector("tbody"));
  expect(text(body())).toBe("Pick a tab to see its requests.");
  expect(body().querySelector('[aria-hidden="true"]')).not.toBeNull();
  applyState(state([tab({ id: "t1" })]));
  focus("t1");
  flush();
  expect(text(body())).toBe("No requests yet.");
  expect(body().querySelector('[aria-hidden="true"]')).not.toBeNull();
  applyState(state([tab({ id: "t1" })], { network_log: false }));
  flush();
  expect(text(body())).toBe("Network log is off. Turn it on in Settings.");
  applyState(state([tab({ id: "t1" })]));
  flush();
  addNet(req({ ts: 1, url: "https://a.test/logo.png", type: "image" }));
  addNet(req({ ts: 2, url: "https://a.test/x", status: 404, type: "fetch" }));
  addNet(
    req({ ts: 3, url: "https://a.test/y", status: null, type: "script", failure: "NS_ERROR_NET" }),
  );
  flush();
  const rows = () => [...body().querySelectorAll<HTMLElement>(`tr.${n.row}`)];
  expect(body().querySelector('[aria-hidden="true"]')).toBeNull();
  expect(rows().map((r) => text(r.children[3]))).toEqual(["https://a.test/x", "https://a.test/y"]);
  expect(required(rows()[0].querySelector(`.${n.s4}`)).textContent).toBe("404");
  expect(required(rows()[1].querySelector(`.${n.fail}`)).textContent).toBe("failed");
  rows()[1].dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  flush();
  expect(text(body().querySelector(`.${n.detail}`))).toBe(
    `failed: NS_ERROR_NEThttps://a.test/y at ${hhmmss(3)}`,
  ); // two lines split by <br>
  addNet(
    req({
      ts: 3,
      url: "https://a.test/y",
      status: null,
      type: "script",
      failure: "NS_ERROR_NET",
      duration_ms: 5,
    }),
  );
  flush();
  expect(body().querySelector(`.${n.detail}`)).not.toBeNull(); // same key: still open
  rows()[1].click();
  flush();
  expect(body().querySelector(`.${n.detail}`)).toBeNull();
  required(el.querySelector<HTMLInputElement>("input[type=checkbox]")).click();
  flush();
  expect(rows()).toHaveLength(3);
  dispose();
});

test("console colours by level, snapshot lines have no time; events; files groups", () => {
  const { el, dispose } = mount(() => <Inspector />);
  applyState(
    state([tab({ id: "t1", session: "s1" })], {
      files: [
        { name: "a b.pdf", size: 2048, session: "s1", expires_in: 7200, mtime: 0 },
        { name: "old.txt", size: 5, session: "", expires_in: -1, mtime: 0 },
      ],
    }),
  );
  focus("t1");
  flush();
  applySnap({ net: [], console: ["[warning] old"], dialogs: ["alert: hi"] });
  addCon("[error] new", 5);
  addEv("Close tab: done", 6);
  flush();
  switchTo(el, "Console");
  const lines = [...visiblePane(el).children];
  expect(lines.map(text)).toEqual(["[warning] old", `${hhmmss(5)}[error] new`]);
  expect([lines[0].classList.contains(p.warning), lines[1].classList.contains(p.error)]).toEqual([
    true,
    true,
  ]);
  switchTo(el, "Events");
  expect([...visiblePane(el).children].map(text)).toEqual([
    "dialog alert: hi",
    `${hhmmss(6)}Close tab: done`,
  ]);
  switchTo(el, "Files");
  const files = visiblePane(el);
  expect([...files.querySelectorAll("tr")].map(text)).toEqual([
    "session s1 (focused tab)",
    "a b.pdf2.0 KBexpires in 2 h",
    "earlier sessions",
    "old.txt5 Bexpires in 0 s",
  ]);
  const a = required(files.querySelector("a"));
  expect([a.getAttribute("href"), a.hasAttribute("download")]).toEqual([
    "/dashboard/files/a%20b.pdf",
    true,
  ]);
  applyState(state([tab({ id: "t1", session: "s1" })]));
  flush();
  expect(text(files.querySelector(`.${p.empty}`))).toBe("No files saved yet."); // art + line
  dispose();
});

test("focused tab closes: panes and counts clear, files hide until a tab is picked", () => {
  const { el, dispose } = mount(() => <Inspector />);
  const files = [{ name: "a.pdf", size: 1, session: "s1", expires_in: 9, mtime: 0 }];
  applyState(state([tab({ id: "t1", session: "s1" })], { files }));
  focus("t1");
  flush();
  addCon("[error] x", 1);
  addEv("e", 2);
  flush();
  applyState(state([], { files }));
  flush();
  expect([focused(), dash.con.length, dash.ev.length]).toEqual([null, 0, 0]);
  expect([...el.querySelectorAll("button")].map(text)).toEqual([
    "Network0",
    "Console0",
    "Events0",
    "Files0",
  ]);
  switchTo(el, "Files");
  expect(visiblePane(el).querySelectorAll("tr")).toHaveLength(0);
  expect(text(visiblePane(el).querySelector(`.${p.empty}`))).toBe("Pick a tab to see its files.");
  dispose();
});

test("console keeps at most 500 lines", () => {
  const { el, dispose } = mount(() => <Inspector />);
  for (let i = 0; i < 510; i++) addCon(`[log] ${i}`, i);
  flush();
  switchTo(el, "Console");
  expect(visiblePane(el).children).toHaveLength(500);
  expect(text(visiblePane(el).firstElementChild)).toBe(`${hhmmss(10)}[log] 10`);
  expect(el.querySelector(`.${lb.danger}`)).toBeNull(); // log lines only: the count is not red
  dispose();
});
