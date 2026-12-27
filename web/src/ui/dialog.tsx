import type { ComponentChildren } from "preact";
import { useId, useLayoutEffect, useRef } from "preact/hooks";
import { useLanguage } from "../i18n/index.ts";
import { SubmitButton } from "./form.tsx";

interface DialogProps {
  title: string;
  onClose: () => void;
  children: ComponentChildren;
}

/** Safari does not give the focus to a button that is clicked. So this remembers it. */
let clicked: Element | null = null;
document.addEventListener(
  "click",
  ({ target }) => {
    clicked = target instanceof Element ? target.closest("button") : null;
  },
  { capture: true },
);

/** The browser keeps the focus inside, closes with Escape and blocks the page behind. */
export function Dialog({ title, onClose, children }: DialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();

  useLayoutEffect(() => {
    // A dialog can also follow another one. Then its button is gone.
    const isThere = clicked?.isConnected && !clicked.closest("dialog");
    const before = isThere ? clicked : document.activeElement;
    const element = dialog.current;
    element?.showModal();
    return () => {
      element?.close();
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);

  return (
    <dialog
      ref={dialog}
      class="dialog"
      aria-labelledby={heading}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <h2 id={heading}>{title}</h2>
      {children}
    </dialog>
  );
}

export function DialogButtons(props: { busy: boolean; submit: string; onClose: () => void }) {
  const { t } = useLanguage();
  return (
    <div class="buttons">
      <button type="button" class="button" onClick={props.onClose}>
        {t.cancel}
      </button>
      <SubmitButton busy={props.busy} busyText={t.saving}>
        {props.submit}
      </SubmitButton>
    </div>
  );
}
