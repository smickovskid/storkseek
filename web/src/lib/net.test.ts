// @vitest-environment node
import { expect, test } from "vitest";
import { req } from "./fixtures";
import { hhmmss } from "./format";
import { detailLines, NET_CAP, netEmptyText, netOk, statusCell, upsertNet } from "./net";

test("upsert replaces by ts+url, appends otherwise, caps at 500", () => {
  const list = [req({ ts: 1 }), req({ ts: 2 })];
  upsertNet(list, req({ ts: 1, status: 404 }));
  expect(list.map((e) => [e.ts, e.status])).toEqual([
    [1, 404],
    [2, 200],
  ]);
  upsertNet(list, req({ ts: 1, url: "https://b.test/" }));
  expect(list).toHaveLength(3);
  for (let i = 0; i < NET_CAP; i++) upsertNet(list, req({ ts: 100 + i }));
  expect(list).toHaveLength(NET_CAP);
  expect(list[0].ts).toBe(100);
});

test("netOk hides static types unless asked, filters URL case-insensitively", () => {
  const img = req({ type: "image", url: "https://a.test/Logo.PNG" });
  expect(netOk(img, { q: "", s: false })).toBe(false);
  expect(netOk(img, { q: "", s: true })).toBe(true);
  expect(netOk(img, { q: "logo", s: true })).toBe(true);
  expect(netOk(req(), { q: "LOGO", s: true })).toBe(false);
  for (const type of ["font", "stylesheet", "media"])
    expect(netOk(req({ type }), { q: "", s: false })).toBe(false);
  expect(netOk(req({ type: "script" }), { q: "", s: false })).toBe(true);
});

test("empty-state text", () => {
  expect(netEmptyText(false, 5, true)).toBe("Pick a tab to see its requests.");
  expect(netEmptyText(true, 5, true)).toBe("No requests match the filter.");
  expect(netEmptyText(true, 0, true)).toBe("No requests yet.");
  expect(netEmptyText(true, 0, false)).toBe("Network log is off. Turn it on in Settings.");
});

test("status cell class by first digit, failed when no status", () => {
  expect(statusCell(req({ status: null }))).toEqual({ text: "failed", cls: "fail" });
  expect(statusCell(req({ status: 302 }))).toEqual({ text: "302", cls: "s3" });
  expect(statusCell(req({ status: 503 }))).toEqual({ text: "503", cls: "s5" });
});

test("detail lines: failure, unfinished, phases with sizes, sizes error, unwatched", () => {
  const tail = `https://a.test/ at ${hhmmss(1000)}`;
  expect(detailLines(req({ failure: "NS_ERROR_X", timing: {} }))).toEqual([
    "failed: NS_ERROR_X",
    tail,
  ]);
  expect(detailLines(req())).toEqual(["no timing yet (request not finished)", tail]);
  const timing = {
    domainLookupStart: 1,
    domainLookupEnd: 3.5,
    connectStart: 4,
    connectEnd: 10,
    secureConnectionStart: -1,
    requestStart: 10,
    responseStart: 30,
    responseEnd: 31.25,
  };
  const sizes = {
    requestHeadersSize: 300,
    requestBodySize: 0,
    responseHeadersSize: 2048,
    responseBodySize: 5_000_000,
  };
  const [phases, size, last] = detailLines(req({ timing, duration_ms: 31, sizes }));
  expect(phases).toBe(
    "DNS 2.5 ms, connect 6.0 ms, TLS -, waiting 20.0 ms, receiving 1.3 ms, total 31 ms",
  );
  expect(size).toBe("request headers 300 B, body 0 B; response headers 2.0 KB, body 4.8 MB");
  expect(last).toBe(tail);
  expect(detailLines(req({ timing: {}, sizes_error: "boom" }))[0]).toContain("total - ms");
  expect(detailLines(req({ timing: {}, sizes_error: "boom" }))[1]).toBe("sizes failed: boom");
  expect(detailLines(req({ timing: {} }))[1]).toBe("sizes not read yet");
});
