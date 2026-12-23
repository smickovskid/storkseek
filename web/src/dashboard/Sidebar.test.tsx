import { flush } from "solid-js";
import { afterEach, expect, test } from "vitest";
import { tab } from "../testing/fixtures";
import { required } from "../testing/required";
import { mount, reset, state, text } from "../testing/testing";
import { AlarmBar } from "./AlarmBar";
import { Sidebar } from "./Sidebar";
import sb from "./Sidebar.module.css";
import { applyState, focused, resetDash } from "./state";
import t from "./TabCard.module.css";

afterEach(reset);

test("alarm bar: hidden without alarms, sorted by level then numeric id, quiet text, click focuses", () => {
  const { el, dispose } = mount(() => <AlarmBar />);
  applyState(state([tab({ id: "t1" })]));
  flush();
  expect(el.querySelector("nav")).toBeNull();
  applyState(
    state([
      tab({ id: "t10", errors: 1, title: "Ten" }),
      tab({ id: "t2", failed: 3, title: "", url: "https://two.test/" }),
      tab({ id: "t3", live: true }),
      tab({ id: "t4", doc_bad: true, doc: 404, busy: true, idle: 90 }),
      tab({ id: "t5" }),
    ]),
  );
  flush();
  const nav = required(el.querySelector("nav"));
  expect(nav.getAttribute("aria-label")).toBe("Tabs that need you");
  expect([...nav.querySelectorAll("button")].map(text)).toEqual([
    "t4Apage returned 404, tool call running 2 min",
    "t3Ataken over",
    "t10Ten1 page error",
  ]);
  expect(text(nav.lastElementChild)).toBe("2 other tabs quiet"); // t2: failed requests are no alarm
  nav.querySelectorAll("button")[1].click();
  flush();
  expect(focused()).toBe("t3");
  dispose();
});

test("sidebar: groups by session, keyed cards, state dot, countdown, host, id, pressed state, tooltip, count", () => {
  const { el, dispose } = mount(() => <Sidebar />);
  expect(text(el.querySelector("p"))).toBe("Loading");
  applyState(
    state([
      tab({ id: "t1", session: "aaaa1111", title: "One", closes_in: 90 }),
      tab({ id: "t2", session: "bbbb2222", busy: true, title: "" }),
      tab({ id: "t3", session: "aaaa1111", live: true, errors: 2 }),
    ]),
  );
  flush();
  expect([...el.querySelectorAll("h2")].map(text)).toEqual(["agent aaaa1111", "agent bbbb2222"]);
  expect(text(el.querySelector("div"))).toBe("Agents2");
  expect(el.querySelector("p")).toBeNull();
  const cards = () => [...el.querySelectorAll("button")];
  const one = cards()[0];
  expect(text(one)).toBe("One2 mina.testt1");
  expect(one.querySelector(`.${t.idle}`)).not.toBeNull();
  expect(one.querySelector(`.${t.soon}`)).not.toBeNull();
  expect(cards().map((c) => required(c.querySelector(`.${t.id}`)).textContent)).toEqual([
    "t1",
    "t3",
    "t2",
  ]);
  expect(text(cards()[1])).toBe("Aa.testt3");
  expect(cards()[1].querySelector(`.${t.human}`)).not.toBeNull();
  expect(text(cards()[2])).toBe("(no title)a.testt2");
  expect(cards()[2].querySelector(`.${t.live}`)).not.toBeNull();
  expect(one.title).toBe("t1\nOne\nhttps://a.test/");
  expect(one.getAttribute("aria-pressed")).toBe("false");
  one.click();
  flush();
  expect([focused(), one.getAttribute("aria-pressed"), one.classList.contains(t.on)]).toEqual([
    "t1",
    "true",
    true,
  ]);
  applyState(state([tab({ id: "t1", session: "aaaa1111", title: "Renamed", closes_in: 500 })]));
  flush();
  expect(cards()[0]).toBe(one); // same node, updated in place
  expect(text(one)).toBe("Renamed8 mina.testt1");
  expect([...el.querySelectorAll("h2")].map(text)).toEqual(["agent aaaa1111"]);
  dispose();
});

test("sidebar empty text: Loading, then No active agents whatever the browser state", () => {
  const { el, dispose } = mount(() => <Sidebar />);
  applyState(state([]));
  flush();
  expect(text(el.querySelector("p"))).toBe("No active agents");
  applyState(state([], { browser: "stopped", last_reason: "idle: no tabs" }));
  flush();
  expect(text(el.querySelector("p"))).toBe("No active agents");
  resetDash();
  flush();
  expect(text(el.querySelector("p"))).toBe("Loading");
  dispose();
});

test("session card: tab count, worst alarm, working / human / files", () => {
  const { el, dispose } = mount(() => <Sidebar />);
  applyState(
    state(
      [
        tab({ id: "t1", session: "aaaa1111", idle: 40 }),
        tab({ id: "t2", session: "aaaa1111", idle: 5, busy: true }),
        tab({ id: "t3", session: "aaaa1111", idle: 90, live: true }),
        tab({ id: "t4", session: "bbbb2222", idle: 7 }),
      ],
      { files: [{ name: "a.pdf", size: 1, session: "aaaa1111", expires_in: 9, mtime: 0 }] },
    ),
  );
  flush();
  const [a, b] = [...el.querySelectorAll("details")];
  expect([text(a.querySelector("summary")), text(a.querySelector(`.${sb.facts}`))]).toEqual([
    "agent aaaa11113",
    "1 working1 file", // human control shows as the tab's dot and alert, no label
  ]);
  expect(a.querySelector("summary h2 + svg + svg")).not.toBeNull(); // chevron, then the live tab's med alarm icon
  expect([
    text(b.querySelector(`.${sb.facts}`)),
    b.querySelector("summary h2 + svg + svg"),
    b.open,
  ]).toEqual(["", null, true]);
  dispose();
});

test("session card: the first stated goal is its title, the agent its label; no goal falls back to the id", () => {
  const { el, dispose } = mount(() => <Sidebar />);
  applyState(
    state([
      tab({ id: "t1", session: "aaaa1111" }),
      tab({ id: "t2", session: "aaaa1111", goal: "primer design tokens", agent: "claude-code" }),
      tab({ id: "t3", session: "bbbb2222" }),
    ]),
  );
  flush();
  const [a, b] = [...el.querySelectorAll("summary")];
  expect([
    text(a.querySelector("h2")),
    required(a.querySelector("h2")).title,
    text(a.querySelector("h2 + svg + span")),
  ]).toEqual(["primer design tokens", "agent aaaa1111", "claude-code"]);
  expect([text(b.querySelector("h2")), b.querySelector("h2 + svg + span")]).toEqual([
    "agent bbbb2222",
    null,
  ]);
  dispose();
});
