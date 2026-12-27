import type { ComponentChildren } from "preact";
import { useEffect, useRef } from "preact/hooks";
import type { ApiError } from "../api/client.ts";
import { useLanguage } from "../i18n/index.ts";
import { errorText } from "./form.tsx";

/** The page whose title was shown last, and whether that title got the focus. */
let shown: { page: string | null; focused: boolean } | null = null;

/** After a login, the next title gets the focus, because the form with the focus is gone. */
export function expectNewPage() {
  shown = { page: null, focused: false };
}

function takeFocus(heading: HTMLElement | null) {
  const page = location.hash.split("?")[0] ?? "";
  // The title of a page appears again when its data arrives. Then the focus only moves if it was
  // on the title before, and not if the person is already somewhere else.
  const again = shown?.page === page;
  const focus = again ? shown?.focused && document.activeElement === document.body : shown !== null;
  if (focus) heading?.focus({ preventScroll: true });
  if (!again) shown = { page, focused: Boolean(focus) };
}

/**
 * The title of a page. It gets the focus when the page changes, so that a screen reader reads
 * the new page and the Tab key starts at its top. Not at the first page after the start.
 *
 * `name` goes into the history of the browser, which others can see after the logout. So it only
 * says which kind of page this is.
 */
export function PageTitle({ children, name }: { children: ComponentChildren; name: string }) {
  const { t } = useLanguage();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${name} – ${t.appName}`;
  }, [name, t]);
  useEffect(() => takeFocus(heading.current), []);
  return (
    <h1 ref={heading} tabIndex={-1}>
      {children}
    </h1>
  );
}

/** Appears only after a moment, because a flash of "Loading" is worse than nothing. */
export function Loading() {
  const { t } = useLanguage();
  return (
    <p class="loading" role="status">
      {t.loading}
    </p>
  );
}

/** A large, quiet message in the place of the content. */
export function Notice(props: {
  icon?: ComponentChildren;
  title: string;
  text?: string;
  children?: ComponentChildren;
}) {
  return (
    <div class="notice">
      {props.icon}
      <h2>{props.title}</h2>
      {props.text && <p>{props.text}</p>}
      {props.children}
    </div>
  );
}

interface LoadErrorProps {
  error: ApiError;
  onRetry: () => void;
  /** What the page shows in the meantime. */
  children?: ComponentChildren;
}

export function LoadError({ error, onRetry, children }: LoadErrorProps) {
  const { t } = useLanguage();
  return (
    <div class="load-error" role="alert">
      <p>
        {errorText(t, error)} {children}
      </p>
      <button type="button" class="button" onClick={onRetry}>
        {t.retry}
      </button>
    </div>
  );
}
