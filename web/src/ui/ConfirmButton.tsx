import { createEffect, createSignal, onSettled } from "solid-js";
import { Button } from "./Button";
import type { IconName } from "./Icon";

const CONFIRM_MS = 4000;

/** A destructive button: the first click arms it, a second click within 4 s confirms.
 *  Any change of `resetKey` disarms it (e.g. the thing it acts on changed).
 *  With `icon`: an icon button whose tooltip (aria-label) carries the label, then the confirm prompt. */
export function ConfirmButton(props: {
  label: string;
  icon?: IconName;
  onConfirm: () => void;
  disabled?: boolean;
  resetKey?: unknown;
}) {
  const [armed, setArmed] = createSignal(false);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const disarm = () => {
    clearTimeout(timer);
    setArmed(false);
  };
  createEffect(
    () => props.resetKey,
    () => disarm(),
    { defer: true },
  );
  onSettled(() => () => clearTimeout(timer));
  const click = () => {
    if (!armed()) {
      setArmed(true);
      timer = setTimeout(() => setArmed(false), CONFIRM_MS);
      return;
    }
    disarm();
    props.onConfirm();
  };
  const text = () => (armed() ? "Click again to confirm" : props.label);
  return (
    <Button
      variant="danger"
      armed={armed()}
      disabled={props.disabled}
      icon={props.icon}
      aria-label={props.icon ? text() : undefined}
      onClick={click}
    >
      {props.icon ? undefined : text()}
    </Button>
  );
}
