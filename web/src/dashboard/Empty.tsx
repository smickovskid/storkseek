import type { JSX } from "@solidjs/web";
import e from "./Empty.module.css";
import p from "./Pane.module.css";

export type Art = "calls" | "requests" | "console" | "events" | "files";

/** An empty pane: its section's line drawing above one muted line, as the sidebar and network do. */
export function Empty(props: { art: Art; children: JSX.Element }) {
  return (
    <div class={p.empty}>
      <span class={[p.art, e[props.art]]} aria-hidden="true" />
      {props.children}
    </div>
  );
}
