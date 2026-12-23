import { flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import type { Setting } from "../lib/types";
import { required } from "../testing/required";
import { byText, mount, text } from "../testing/testing";
import { Settings } from "./Settings";

const row = (key: string, group: string, value: number): Setting => ({
  key,
  group,
  label: `label ${key}`,
  unit: "s",
  value,
  default: value,
  min: 1,
  max: 1000,
  help: `what ${key} does`,
});
const ROWS = [row("a", "Retention", 30), row("b", "Lifecycle", 600)];

const posts: unknown[] = [];
const settle = async () => {
  for (let i = 0; i < 5; i++) {
    await new Promise((r) => setTimeout(r));
    flush();
  }
};
afterEach(() => {
  posts.length = 0;
  vi.unstubAllGlobals();
});

test("groups the settings, saves only the changed one, shows what the server kept", async () => {
  vi.stubGlobal("matchMedia", () => ({ addEventListener() {}, removeEventListener() {} })); // ThemeToggle
  vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
    if (init?.method !== "POST") return new Response(JSON.stringify(ROWS));
    const sent = JSON.parse(String(init.body));
    posts.push(sent);
    return new Response(JSON.stringify(ROWS.map((r) => ({ ...r, value: sent[r.key] ?? r.value }))));
  });
  const { el, dispose } = mount(() => <Settings />);
  await settle();
  expect([...el.querySelectorAll("legend")].map(text)).toEqual(["Retention", "Lifecycle"]);
  // each input is named by its label and described by its "?" tooltip
  const a = required(el.querySelector<HTMLInputElement>("input[name=a]"));
  expect(text(el.querySelector(`label[for="${a.id}"]`))).toBe("label a");
  const tip = required(document.getElementById(required(a.getAttribute("aria-describedby"))));
  expect(tip.getAttribute("role")).toBe("tooltip");
  expect(text(tip)).toBe("what a does");
  const save = required(byText(el, "Save"));
  expect(save.disabled).toBe(true); // nothing changed yet
  const b = required(el.querySelector<HTMLInputElement>("input[name=b]"));
  b.value = "60";
  b.dispatchEvent(new Event("input", { bubbles: true }));
  flush();
  expect(save.disabled).toBe(false);
  required(el.querySelector("form")).requestSubmit();
  await settle();
  expect(posts).toEqual([{ b: 60 }]);
  expect(required(el.querySelector<HTMLInputElement>("input[name=b]")).value).toBe("60");
  expect(text(el.querySelector("[role=status]"))).toMatch(/^Saved/);
  expect(save.disabled).toBe(true);
  dispose();
});
