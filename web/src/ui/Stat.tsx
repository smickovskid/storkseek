import type { JSX } from "@solidjs/web";
import { Show } from "solid-js";
import s from "./Stat.module.css";

/** One labelled number as a <dt>/<dd> pair (inside a <dl>). `bar`: a status bar cell; `tile`: a cell of
 *  a stat strip, label above a large value. */
export function Stat(props: {
  label?: string;
  value: JSX.Element;
  unit?: string;
  tone?: "bad" | "stale" | "wait";
  variant: "bar" | "tile";
}) {
  return (
    <div class={s[props.variant]}>
      <Show when={props.label}>
        <dt class={s.lab}>{props.label}</dt>
      </Show>
      <dd class={[s.num, props.tone && s[props.tone]]}>
        {props.value}
        <Show when={props.unit}>
          <i>{props.unit}</i>
        </Show>
      </dd>
    </div>
  );
}
