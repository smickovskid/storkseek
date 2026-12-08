import { createEffect } from "solid-js";

/** Keeps a scroll box at the bottom when `track` changes, but only if the reader left it at the bottom.
 *  The scroll handler records where the reader is; the effect's apply runs after the DOM holds the new rows. */
export function useStick(track: () => unknown) {
  let el: HTMLElement | undefined;
  let atEnd = true;
  createEffect(track, () => {
    if (atEnd && el) el.scrollTop = el.scrollHeight;
  });
  return {
    ref: (e: HTMLElement) => {
      el = e;
    },
    onScroll: () => {
      if (el) atEnd = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
    },
  };
}
