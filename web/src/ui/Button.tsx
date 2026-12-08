import type { JSX } from "@solidjs/web";
import { omit } from "solid-js";
import s from "./Button.module.css";
import { Icon, type IconName } from "./Icon";

type Props = JSX.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "accent" | "danger" | "invisible";
  armed?: boolean;
  icon?: IconName;
};

/** Primer Button. `armed`: a danger button waiting for its confirming click.
 *  Icon only (an icon, no children): Primer IconButton, square; its aria-label shows as a tooltip on hover and focus. */
export function Button(props: Props) {
  const rest = omit(props, "variant", "armed", "icon", "class", "children");
  return (
    <button
      {...rest}
      class={[
        s.btn,
        props.variant && s[props.variant],
        props.class,
        { [s.armed]: !!props.armed, [s.iconOnly]: !!props.icon && !props.children },
      ]}
    >
      {props.icon && <Icon name={props.icon} />}
      {props.children}
    </button>
  );
}
