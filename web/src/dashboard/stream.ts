// The dashboard's one EventSource: opened for the focused tab, reopened when focus changes,
// closed while this browser tab is hidden, retried after 5 s on error (or sent to /login on 401).
import { createEffect, createSignal } from "solid-js";
import { nav } from "../lib/api";
import {
  addCalls,
  addCon,
  addEv,
  addFrame,
  addNet,
  applySnap,
  applyState,
  clearFocusData,
  focused,
  setLink,
} from "./state";

const [visible, setOn] = createSignal(true);
/** Wired to document.visibilitychange: hidden closes the stream, visible reopens it from empty panes. */
export function setVisible(on: boolean) {
  if (on) clearFocusData();
  else setLink("paused");
  setOn(on);
}
const [attempt, setAttempt] = createSignal(0);

const data = (e: Event) => JSON.parse((e as MessageEvent).data);
const now = () => Date.now() / 1000;

export function useStream() {
  createEffect(
    () => ({ tab: focused(), on: visible(), n: attempt() }),
    ({ tab, on }) => {
      if (!on) return;
      let disposed = false;
      let retry: ReturnType<typeof setTimeout> | undefined;
      const query = tab ? `?tab=${encodeURIComponent(tab)}` : "";
      const es = new EventSource(`/dashboard/events${query}`);
      es.addEventListener("open", clearFocusData);
      es.addEventListener("state", (e) => applyState(data(e)));
      es.addEventListener("snap", (e) => applySnap(data(e)));
      es.addEventListener("net", (e) => addNet(data(e)));
      es.addEventListener("calls", (e) => addCalls(data(e)));
      es.addEventListener("call", (e) => addCalls([data(e)]));
      es.addEventListener("console", (e) => addCon(data(e), now()));
      es.addEventListener("event", (e) => addEv(data(e), now()));
      es.addEventListener("life", (e) => addEv(data(e), now()));
      es.addEventListener("dropped", (e) =>
        addEv(`${data(e)} events skipped (this window fell behind)`, now()),
      );
      es.addEventListener("frame", (e) => addFrame(data(e)));
      es.onerror = async () => {
        setLink("reconnecting");
        if (es.readyState !== EventSource.CLOSED) return; // the browser retries by itself
        const r = await fetch("/dashboard/state.json", { cache: "no-store" }).catch(() => null);
        if (disposed) return;
        const here = `/dashboard${location.hash}`;
        if (r?.status === 401) nav.go(`/login?next=${encodeURIComponent(here)}`);
        else
          retry = setTimeout(() => {
            clearFocusData();
            setAttempt((n) => n + 1);
          }, 5000);
      };
      return () => {
        disposed = true;
        clearTimeout(retry);
        es.close();
      };
    },
  );
}
