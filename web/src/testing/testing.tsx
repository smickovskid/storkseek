// Test helpers for dashboard component tests (imported by *.test.tsx only).

import type { JSX } from "@solidjs/web";
import { render } from "@solidjs/web";
import { flush } from "solid-js";
import { clearFocusData, focus, resetDash } from "../dashboard/state";
import type { DashState, TabRow } from "../lib/types";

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

/** The Fullscreen API that jsdom lacks. `calls`: the elements sent full screen. `refuse`: reject requests and exits. */
export function stubFullscreen() {
  const calls: Element[] = [];
  let current: Element | null = null;
  const change = (el: Element | null) => {
    current = el;
    document.dispatchEvent(new Event("fullscreenchange"));
    flush();
  };
  const define = (target: object, name: string, get: () => unknown) =>
    Object.defineProperty(target, name, { configurable: true, get });
  define(document, "fullscreenEnabled", () => true);
  define(document, "fullscreenElement", () => current);
  define(document, "exitFullscreen", () => async () => {
    if (fs.refuse) throw new TypeError("refused");
    change(null);
  });
  define(
    Element.prototype,
    "requestFullscreen",
    () =>
      async function (this: Element) {
        calls.push(this);
        if (fs.refuse) throw new TypeError("refused");
        change(this);
      },
  );
  const fs = {
    calls,
    change,
    refuse: false,
    restore: () => {
      for (const name of ["fullscreenEnabled", "fullscreenElement", "exitFullscreen"])
        Reflect.deleteProperty(document, name);
      Reflect.deleteProperty(Element.prototype, "requestFullscreen");
    },
  };
  return fs;
}

export const text = (el: Element | null) => el?.textContent?.replace(/\s+/g, " ").trim() ?? "";
export const buttons = (el: Element) => [...el.querySelectorAll("button")];
export const byText = (el: Element, t: string) => buttons(el).find((b) => text(b) === t);
/** An icon button by its aria-label (its tooltip). */
export const byLabel = (el: Element, l: string) =>
  buttons(el).find((b) => b.getAttribute("aria-label") === l);
