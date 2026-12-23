import { Show } from "solid-js";
import s from "./LiveView.module.css";
import { dash, focusedTab, frame } from "./state";

/** The screencast picture, or, while this window has taken the tab over, its control view. */
export function LiveView() {
  const hint = () => {
    if (!focusedTab()) return "Pick a tab to watch it live.";
    return frame() ? "" : "Waiting for frames";
  };
  return (
    <div class={s.view}>
      <Show
        when={dash.live}
        fallback={
          <>
            <Show when={focusedTab() && frame()}>
              {(src) => <img class={s.img} alt="Live view of the selected tab" src={src()} />}
            </Show>
            <Show when={hint()}>
              <span class={s.hint}>
                <Show when={!focusedTab()}>
                  <span class={s.art} aria-hidden="true" />
                </Show>
                {hint()}
              </span>
            </Show>
          </>
        }
      >
        {(url) => (
          <iframe class={s.control} src={`${url()}#embed`} title="Control of the selected tab" />
        )}
      </Show>
    </div>
  );
}
