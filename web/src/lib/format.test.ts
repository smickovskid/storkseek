// @vitest-environment node
import { expect, test } from "vitest";
import { ago, callText, day, dur, hhmmss, kb, lineLevel, plural, secs, stamp } from "./format";

test("dur picks s, min, h, d at each boundary", () => {
  expect([0, 59, 60, 89, 90, 3599, 3600, 172799, 172800, 259200].map(dur)).toEqual([
    "0 s",
    "59 s",
    "1 min",
    "1 min",
    "2 min",
    "60 min",
    "1 h",
    "48 h",
    "2 d",
    "3 d",
  ]);
});

test("kb: empty for missing or negative, then B, KB, MB", () => {
  expect([null, undefined, -1, 0, 1023, 1024, 1536, 1048575, 1048576].map(kb)).toEqual([
    "",
    "",
    "",
    "0 B",
    "1023 B",
    "1.0 KB",
    "1.5 KB",
    "1024.0 KB",
    "1.0 MB",
  ]);
});

test("hhmmss is the local time of a unix timestamp", () => {
  expect(hhmmss(1700000000)).toBe(new Date(1700000000000).toLocaleTimeString());
});

test("plural adds s except for one", () => {
  expect([0, 1, 2].map((n) => plural(n, "tab"))).toEqual(["0 tabs", "1 tab", "2 tabs"]);
});

test("lineLevel reads the [level] prefix only at the start", () => {
  expect(lineLevel("[error] boom")).toBe("error");
  expect(lineLevel("[pageerror] x")).toBe("pageerror");
  expect(lineLevel("plain [error] later")).toBe("");
  expect(lineLevel("")).toBe("");
});

test("ago picks seconds, minutes, hours, days; day names today and yesterday", () => {
  const now = new Date(2026, 11, 3, 12).getTime();
  expect([5e3, 6e4, 3e5, 7.2e6, 1.728e8].map((d) => ago(now - d, now))).toEqual([
    "5 seconds ago",
    "1 minute ago",
    "5 minutes ago",
    "2 hours ago",
    "2 days ago",
  ]);
  expect([day(now - 3.6e6, now), day(now - 8.64e7, now)]).toEqual(["Today", "Yesterday"]);
});

test("missing numbers and times read as 0 and –, never undefined or NaN", () => {
  expect([plural(undefined, "file"), plural(null, "file"), plural(Number.NaN, "tab")]).toEqual([
    "0 files",
    "0 files",
    "0 tabs",
  ]);
  expect([ago(undefined), ago(Number.NaN), day(null), stamp(undefined)]).toEqual([
    "–",
    "–",
    "Unknown date",
    "–",
  ]);
});

test("day follows local calendar dates across a short spring day", () => {
  const previous = new Date(2026, 2, 29, 12).getTime();
  const after = new Date(2026, 2, 30, 0, 30).getTime();
  expect(day(previous, after)).toBe("Yesterday");
  expect(day(new Date(2026, 2, 28, 12).getTime(), after)).not.toBe("Yesterday");
});

test("secs: ms as dur, – when missing or negative", () => {
  expect([secs(7400), secs(120_000), secs(0), secs(-1), secs(null), secs(Number.NaN)]).toEqual([
    "7 s",
    "2 min",
    "0 s",
    "–",
    "–",
    "–",
  ]);
});

test("callText: url and query bare, the rest key=value, tab left out", () => {
  const c = (tool: string, args: Record<string, unknown>) =>
    callText({ tool, args, at: 0, ok: true, ms: 1, error: null });
  expect(c("browse", { url: "https://github.com/x", tab: "t1" })).toBe("browse github.com/x");
  expect(c("search", { query: "a b" })).toBe("search a b");
  expect(c("click", { ref: 24, button: "left" })).toBe("click ref=24 button=left");
});
