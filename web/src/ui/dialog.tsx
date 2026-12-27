import type { ComponentChildren } from "preact";
import { useId, useLayoutEffect, useRef } from "preact/hooks";
import { useLanguage } from "../i18n/index.ts";
import { SubmitButton } from "./form.tsx";

interface DialogProps {
  title: string;
  /** While a request runs, nobody knows what a cancel would mean. So the dialog stays. */
  busy?: boolean;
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
export function Dialog({ title, busy = false, onClose, children }: DialogProps) {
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
        if (!busy) onClose();
      }}
      onClose={({ currentTarget }) => {
        // The browser does not ask with `cancel` again after a second Escape, or "back" on a phone.
        if (!currentTarget.isConnected) return;
        if (busy) currentTarget.showModal();
        else onClose();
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
      <button
        type="button"
        class="button"
        aria-disabled={props.busy}
        onClick={() => {
          if (!props.busy) props.onClose();
        }}
      >
        {t.cancel}
      </button>
      <SubmitButton busy={props.busy} busyText={t.saving}>
        {props.submit}
      </SubmitButton>
    </div>
  );
}
