import type { Level } from "../lib/types";
import { Icon } from "./Icon";
import s from "./StatusIcon.module.css";

const ICON = { hi: "x-circle-fill", med: "alert-fill" } as const;

/** A high or medium alarm as an Octicon in its colour; low alarms and calm tabs get no icon. */
export function StatusIcon(props: { level: Level | "" }) {
  return (
    <>
      {(props.level === "hi" || props.level === "med") && (
        <Icon name={ICON[props.level]} class={s[props.level]} />
      )}
    </>
  );
}
