import { flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import type { HistorySession, SessionDetail } from "../lib/types";
import { required } from "../testing/required";
import { mount, text } from "../testing/testing";
import { History } from "./History";

const sess = (id: string, last: number, o: Partial<HistorySession> = {}): HistorySession => ({
  id,
  client: "claude-code",
  client_version: null,
  first_at: last - 60_000,
  last_at: last,
  calls: 3,
  failed_calls: 0,
  tabs: 1,
  visits: 1,
  files: 0,
  goal: `goal of ${id}`,
  ...o,
});
const detail = (id: string): SessionDetail => ({
  session: { id, client: "claude-code", client_version: null, first_at: 0, last_at: 0 },
  tabs: [
    {
      tab: "t1",
      opened_at: Date.now() - 5000,
      closed_at: Date.now(),
      why: "closed by tab_close",
      goal: "research",
    },
  ],
  visits: [
    { tab: "t1", url: "https://github.com/x", status: 200, title: "GitHub", at: Date.now() - 4000 },
  ],
  calls: [],
  events: [],
  files: [],
});

const urls: string[] = [];
function serve(pages: HistorySession[][]) {
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, removeEventListener() {} })); // ThemeToggle
  vi.stubGlobal("fetch", async (url: string) => {
    urls.push(url);
    const m = url.match(/^\/dashboard\/history\/(.+)\.json$/);
    const body = m ? detail(decodeURIComponent(m[1])) : { sessions: pages.shift() ?? [] };
    return new Response(JSON.stringify(body));
  });
}
const settle = async () => {
  await vi.waitFor(() => expect(urls.length).toBeGreaterThan(0));
  for (let i = 0; i < 5; i++) {
    await new Promise((r) => setTimeout(r));
    flush();
  }
};
afterEach(() => {
  urls.length = 0;
  vi.unstubAllGlobals();
});

test("lists sessions by day, opens the newest with its tabs, filters errored, pages on demand", async () => {
  const now = Date.now();
  const first = Array.from({ length: 50 }, (_, i) =>
    sess(`s${i}`, now - i * 1000, i === 1 ? { failed_calls: 2 } : {}),
  );
  serve([first, [sess("old one", now - 2 * 86_400_000)]]);
  const { el, dispose } = mount(() => <History />);
  await settle();
  expect(urls).toEqual(["/dashboard/history.json?limit=50", "/dashboard/history/s0.json"]);
  const groups = el.querySelectorAll("details");
  expect(groups).toHaveLength(50);
  expect(groups[0].open && !groups[1].open).toBe(true);
  expect(text(el.querySelector("section h2"))).toBe("Today50 sessions50 tabs");
  const row = text(groups[0].querySelector("details > ul > li")); // a tab row, not a summary fact
  expect(row).toMatch(/^Closed\s*GitHub ?https:\/\/github\.com\/x/); // no host bubble
  expect(row).not.toContain("tool call"); // the numbers are on the session head only
  expect(text(groups[0].querySelector("summary ul"))).toBe(
    "1 tab3 tool calls1 page0 files1 min" +
      text(groups[0].querySelector("summary ul li:last-child")),
  );
  expect(text(groups[0].querySelector("summary h2"))).toBe("goal of s0session s0"); // no client name

  const errored = required([...el.querySelectorAll("fieldset button")].at(1)) as HTMLButtonElement;
  errored.click();
  flush();
  expect([...el.querySelectorAll("details:not([hidden]) summary h2")].map(text)).toEqual([
    "goal of s1session s1",
  ]);
  expect(text(el.querySelector("section h2"))).toBe("Today1 session1 tab");
  (el.querySelector("fieldset button") as HTMLButtonElement).click();
  flush();
  expect(groups[0].open).toBe(true); // still open, its tabs not fetched again

  required(
    [...el.querySelectorAll("button")].find((b) => text(b) === "Load older sessions"),
  ).click();
  await settle();
  expect(urls[2]).toBe(`/dashboard/history.json?limit=50&before=${now - 49_000}&before_id=s49`);
  expect(el.querySelectorAll("details")).toHaveLength(51);
  expect([...el.querySelectorAll("button")].some((b) => text(b) === "Load older sessions")).toBe(
    false,
  );
  dispose();
});
