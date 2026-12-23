import { flush } from "solid-js";
import { afterEach, expect, test } from "vitest";
import { tab } from "../testing/fixtures";
import { mount, state, text } from "../testing/testing";
import { addCalls, applyState, clearFocusData, focus } from "./state";
import { ToolCalls } from "./ToolCalls";

afterEach(() => {
  clearFocusData();
  flush();
});

test("tool calls: newest first; only a failed call opens, to the reason the agent got", () => {
  const { el, dispose } = mount(() => <ToolCalls />);
  expect(text(el)).toBe("Pick a tab to see its tool calls.");
  applyState(state([tab({ id: "t1" })]));
  focus("t1");
  addCalls([
    {
      tool: "browse",
      args: { url: "https://a.test/x", tab: "t1" },
      at: 1000,
      ok: true,
      ms: 1800,
      error: null,
    },
    {
      tool: "click",
      args: { ref: 24 },
      at: 2000,
      ok: false,
      ms: 120,
      error: "Element ref 24 is missing or stale",
    },
    { tool: "snapshot", args: { offset: 0 }, at: 3000, ok: null, ms: null, error: null },
  ]);
  flush();
  const rows = [...el.querySelectorAll("li")];
  expect(rows.map((r) => text(r.querySelector("span")))).toEqual([
    "snapshot offset=0",
    "click ref=24",
    "browse a.test/x",
  ]);
  expect(rows.map((r) => r.querySelector("details") !== null)).toEqual([false, true, false]);
  expect(text(rows[1].querySelector("details pre"))).toBe("Element ref 24 is missing or stale");
  dispose();
});
