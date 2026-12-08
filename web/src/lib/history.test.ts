// @vitest-environment node
import { expect, test } from "vitest";
import { tabLines, tabSummaries } from "./history";
import type { SessionDetail } from "./types";

const call = (tab: string | null, ok: boolean, at: number, error: string | null = null) => ({
  tab,
  tool: "browse",
  args: {},
  ok,
  ms: 5,
  at,
  error,
});

test("tab rows: status, last title, counts; a pruned tab row still lists its later rows", () => {
  const d: SessionDetail = {
    session: { id: "s", client: "cc", client_version: null, first_at: 0, last_at: 9 },
    tabs: [
      { tab: "t1", opened_at: 10, closed_at: 70, why: "closed by tab_close", goal: "read" },
      { tab: "t2", opened_at: 20, closed_at: null, why: null, goal: null },
    ],
    visits: [
      { tab: "t1", url: "https://a.test/x", status: 200, title: "A", at: 11 },
      { tab: "t1", url: "https://b.test/y", status: 200, title: null, at: 12 },
      { tab: "t3", url: "https://c.test/", status: 200, title: null, at: 5 },
    ],
    calls: [
      call("t1", false, 13, "first"),
      call("t1", false, 14, "TimeoutError"),
      call("t2", true, 21),
      call(null, false, 1),
      call("t4", true, 30),
    ],
    events: [{ tab: "t5", kind: "dialog", text: "alert", at: 31 }],
    files: [{ name: "f.pdf", tab: "t1", size: 1, at: 15, present: true }],
  };
  const rows = tabSummaries(d);
  expect(rows.map((r) => [r.tab, r.status, r.title, r.opened, r.ms])).toEqual([
    ["t3", "unknown", "https://c.test/", 5, null],
    ["t1", "failed", "A", 10, 60],
    ["t2", "open", "t2", 20, null],
    ["t4", "unknown", "t4", 30, null],
    ["t5", "unknown", "t5", 31, null],
  ]);
  expect(rows[1]).toMatchObject({
    url: "https://b.test/y",
    calls: 2,
    failed: 2,
    visits: 2,
    files: 1,
  });
  expect(rows[1].error).toBe("TimeoutError");
});

test("tabLines: console and the tab's events by time, browser events only while it was open", () => {
  const d: SessionDetail = {
    session: { id: "s", client: null, client_version: null, first_at: 0, last_at: 9 },
    tabs: [{ tab: "t1", opened_at: 1000, closed_at: 5000, why: null, goal: null }],
    visits: [],
    calls: [],
    files: [],
    events: [
      { tab: "t1", kind: "dialog", text: "alert: hi", at: 3000 },
      { tab: "t2", kind: "dialog", text: "other tab", at: 3000 },
      { tab: null, kind: "browser", text: "crashed", at: 4000 },
      { tab: null, kind: "browser", text: "before", at: 500 },
    ],
  };
  const log = {
    net: [],
    console: [{ at: 2000, level: "error", text: "boom" }],
    net_truncated: false,
    console_truncated: false,
    shots: [],
  };
  expect(tabLines(d, log, "t1")).toEqual([
    { ts: 2, lv: "error", text: "[error] boom" },
    { ts: 3, lv: "dialog", text: "[dialog] alert: hi" },
    { ts: 4, lv: "browser", text: "[browser] crashed" },
  ]);
});
