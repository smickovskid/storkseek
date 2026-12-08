import type { JSX } from "@solidjs/web";
import { createEffect } from "solid-js";
import { Button } from "./Button";
import s from "./Dialog.module.css";

/** A modal question before a destructive action, on the native <dialog>: showModal puts it in the top layer
 *  over a backdrop and makes the page inert; Esc, the x and Cancel close it without confirming. `onClose` runs on every close,
 *  so the owner resets `open` there. */
export function ConfirmDialog(props: {
  open: boolean;
  title: string;
  children: JSX.Element;
  confirmLabel: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  let d: HTMLDialogElement | undefined;
  createEffect(
    () => props.open,
    (open) => {
      if (open && !d?.open) d?.showModal();
      else if (!open && d?.open) d.close();
    },
  );
  const decline = () => d?.close();
  const confirm = () => {
    d?.close();
    props.onConfirm();
  };
  return (
    <dialog
      ref={(el) => (d = el)}
      class={s.dialog}
      aria-label={props.title}
      onClose={() => props.onClose()}
    >
      <header class={s.head}>
        <h2 class={s.title}>{props.title}</h2>
        <Button variant="invisible" icon="x" aria-label="Close" class={s.x} onClick={decline} />
      </header>
      <div class={s.body}>{props.children}</div>
      <footer class={s.foot}>
        <Button onClick={decline}>Cancel</Button>
        <Button variant="danger" onClick={confirm}>
          {props.confirmLabel}
        </Button>
      </footer>
    </dialog>
  );
}
