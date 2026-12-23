// @vitest-environment node
import { expect, test } from "vitest";
import { tab } from "../testing/fixtures";
import { alarmsOf, closesSoon, levelOf, quietText, sortedAlarms } from "./alarms";

test("each alarm rule, with its level and text", () => {
  expect(alarmsOf(tab())).toEqual([]);
  expect(alarmsOf(tab({ doc_bad: true, doc: "failed" }))).toEqual([["hi", "page failed to load"]]);
  expect(alarmsOf(tab({ doc_bad: true, doc: 404 }))).toEqual([["hi", "page returned 404"]]);
  expect(alarmsOf(tab({ live: true, closes_in: 0 }))).toEqual([["med", "taken over"]]);
  expect(alarmsOf(tab({ busy: true, idle: 59 }))).toEqual([]);
  expect(alarmsOf(tab({ busy: true, idle: 60, closes_in: 0 }))).toEqual([
    ["med", "tool call running 1 min"],
  ]);
  expect(alarmsOf(tab({ errors: 1, failed: 2 }))).toEqual([["lo", "1 page error"]]); // failed requests are normal: no alarm
  expect(alarmsOf(tab({ closes_in: 121 }))).toEqual([]);
  expect(alarmsOf(tab({ closes_in: 120 }))).toEqual([["lo", "closes in 2 min"]]);
  expect(alarmsOf(tab({ closes_in: -5 }))).toEqual([["lo", "closes in 0 s"]]);
});

test("closesSoon only for idle tabs nobody holds", () => {
  expect(closesSoon(tab({ closes_in: 100 }))).toBe(true);
  expect(closesSoon(tab({ closes_in: 100, busy: true }))).toBe(false);
  expect(closesSoon(tab({ closes_in: 100, live: true }))).toBe(false);
});

test("levelOf is the highest level, empty without alarms", () => {
  expect(levelOf([])).toBe("");
  expect(levelOf([["lo", "a"]])).toBe("lo");
  expect(
    levelOf([
      ["lo", "a"],
      ["med", "b"],
    ]),
  ).toBe("med");
  expect(
    levelOf([
      ["med", "b"],
      ["hi", "c"],
      ["lo", "a"],
    ]),
  ).toBe("hi");
});

test("sortedAlarms: level first, then numeric id; quiet tabs left out", () => {
  const rows = sortedAlarms([
    tab({ id: "t10", errors: 1 }),
    tab({ id: "t2", errors: 1 }),
    tab({ id: "t3" }),
    tab({ id: "t9", live: true }),
    tab({ id: "t11", doc_bad: true, doc: 500 }),
  ]);
  expect(rows.map((r) => [r.t.id, r.p])).toEqual([
    ["t11", "hi"],
    ["t9", "med"],
    ["t2", "lo"],
    ["t10", "lo"],
  ]);
});

test("quietText variants", () => {
  const ready = (n: number) => ({
    browser: "ready",
    tabs: Array.from({ length: n }, (_, i) => tab({ id: `t${i}` })),
  });
  expect(quietText({ browser: "stopped", tabs: [] }, 0)).toBe("Browser stopped");
  expect(quietText(ready(2), 1)).toBe("1 other tab quiet");
  expect(quietText(ready(3), 1)).toBe("2 other tabs quiet");
  expect(quietText(ready(2), 2)).toBe("");
});
