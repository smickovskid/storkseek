import type { JSX } from "@solidjs/web";
import s from "./Label.module.css";

export type Tone = "accent" | "danger";

/** Primer Label: a small pill naming a state or a category. */
export function Label(props: { tone?: Tone; children: JSX.Element }) {
  return <span class={[s.label, props.tone && s[props.tone]]}>{props.children}</span>;
}

/** Primer CounterLabel: a count next to a tab or title. `danger` when the count is of failures, `emphasis` on a gray header. */
export function Counter(props: { value: number; tone?: "danger" | "emphasis" }) {
  return <em class={[s.counter, props.tone && s[props.tone]]}>{props.value}</em>;
}
