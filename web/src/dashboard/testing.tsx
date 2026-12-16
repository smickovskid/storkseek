// Test helpers for dashboard component tests (imported by *.test.tsx only).

import type { JSX } from "@solidjs/web";
import { render } from "@solidjs/web";
import { flush } from "solid-js";
import type { DashState, TabRow } from "../lib/types";
import { clearFocusData, focus, resetDash } from "./state";

// jsdom reflects <dialog open> but has no showModal/close (its HTMLDialogElement-impl.js is empty): the two the
// app calls, with close firing "close" like a browser (synchronously here, a queued task in a browser)
HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
  this.setAttribute("open", "");
};
HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
  if (!this.open) return;
  this.removeAttribute("open");
  this.dispatchEvent(new Event("close"));
};

export const state = (tabs: TabRow[], o: Partial<DashState> = {}): DashState => ({
  browser: "ready",
  last_reason: null,
  launch_stages: {},
  memory: {},
  age: 125,
  anon_mb: 100,
  files_mb: 3,
  viewers: 2,
  network_log: true,
  tabs,
  files: [],
  ...o,
});

export function reset() {
  focus(null);
  clearFocusData();
  resetDash();
  flush();
}

/** Renders into a connected element; call the returned dispose in the test. */
export function mount(fn: () => JSX.Element) {
  const el = document.createElement("div");
  document.body.append(el);
  const dispose = render(fn, el);
  flush();
  return {
    el,
    dispose: () => {
      dispose();
      el.remove();
    },
  };
}

export const text = (el: Element | null) => el?.textContent?.replace(/\s+/g, " ").trim() ?? "";
export const buttons = (el: Element) => [...el.querySelectorAll("button")];
export const byText = (el: Element, t: string) => buttons(el).find((b) => text(b) === t);
/** An icon button by its aria-label (its tooltip). */
export const byLabel = (el: Element, l: string) =>
  buttons(el).find((b) => b.getAttribute("aria-label") === l);
