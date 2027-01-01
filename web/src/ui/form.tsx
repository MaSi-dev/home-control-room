import type { ComponentChildren, TargetedSubmitEvent } from "preact";
import { useEffect, useId, useRef, useState } from "preact/hooks";
import { ApiError, type FailureCode } from "../api/client.ts";
import type { Dictionary } from "../i18n/en.ts";
import { useLanguage } from "../i18n/index.ts";
import { breaks } from "../lib/breaks.ts";
import { checkField, kindOf, LENGTHS } from "../lib/fields.ts";
import { createStore, type Store, useStore } from "../lib/store.ts";

/** The problem of each field, as a finished text. */
export type FieldErrors = Record<string, string>;

export function errorText(t: Dictionary, error: ApiError): string {
  if (error.code === "too_many_attempts" && error.retryAfter !== null) {
    return t.tooManyAttempts(Math.max(1, Math.ceil(error.retryAfter / 60)));
  }
  // A newer server could know more codes than we do.
  return Object.hasOwn(t.errors, error.code)
    ? t.errors[error.code as FailureCode]
    : t.errors.unexpected;
}

/** The API only names a code for each field. Where we know the rule, the text says it. */
export function fieldText(t: Dictionary, field: string, code: string): string {
  const kind = kindOf(field);
  switch (code) {
    case "required":
      return t.fields.required;
    case "too_short":
      return kind ? t.fields.at_least(LENGTHS[kind].min) : t.fields.too_short;
    case "too_long":
      return kind ? t.fields.at_most(LENGTHS[kind].max) : t.fields.too_long;
    default:
      return kind === "username" ? t.fields.username : t.fields.invalid;
  }
}

/** Checks a field before anything is sent, with the same texts as for an answer of the API. */
export function checkText(t: Dictionary, field: string, value: string): FieldErrors {
  const kind = kindOf(field);
  const code = kind && checkField(kind, value);
  return code ? { [field]: fieldText(t, field, code) } : {};
}

/** Runs one action at a time and keeps its error, in `kept` also for the next form. */
export function useAction(kept?: Store<ApiError | null>) {
  const { t } = useLanguage();
  const [busy, setBusy] = useState(false);
  const [own] = useState(() => createStore<ApiError | null>(null));
  const problem = kept ?? own;
  const error = useStore(problem);

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    if (busy) return false;
    setBusy(true);
    problem.set(null);
    try {
      await action();
      return true;
    } catch (reason) {
      const next = reason instanceof ApiError ? reason : new ApiError("unexpected");
      // The form after a break does not know what was interrupted.
      if (!kept || next.code !== "interrupted") problem.set(next);
      return false;
    } finally {
      setBusy(false);
    }
  }

  return {
    busy,
    run,
    error,
    message: error && errorText(t, error),
    clear: () => problem.set(null),
  };
}

type Action = ReturnType<typeof useAction>;

interface FormProps {
  action: Action;
  /** Returns the problems of the fields. The form is only sent without any. */
  check: () => FieldErrors;
  send: () => Promise<unknown>;
  onDone?: () => void;
  /** Another text for an error, where the usual one does not fit. */
  explain?: (error: ApiError) => string | null;
  children: (errors: FieldErrors) => ComponentChildren;
}

export function Form({ action, check, send, onDone, explain, children }: FormProps) {
  const { t } = useLanguage();
  const [tried, setTried] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const own = tried ? check() : {};
  const fromServer = Object.fromEntries(
    Object.entries(action.error?.fields ?? {}).map(([name, code]) => [
      name,
      fieldText(t, name, code),
    ]),
  );
  const errors = { ...fromServer, ...own };

  async function submit(event: TargetedSubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setTried(true);
    if (Object.keys(check()).length === 0) {
      if (await action.run(send)) {
        setTried(false); // the form can stay open for the next text
        onDone?.();
        return;
      }
    } else {
      action.clear();
    }
    // After the drawing, the first wrong field has its mark.
    requestAnimationFrame(() => {
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    });
  }

  const text = action.error && (explain?.(action.error) ?? action.message);
  return (
    <form ref={form} class="form" noValidate onSubmit={submit}>
      {children(errors)}
      <div role="alert">{text && <p class="form-error">{text}</p>}</div>
    </form>
  );
}

interface FieldProps {
  label: string;
  name: string;
  type?: "text" | "password";
  /** Whether a break empties the field. A password always is a secret. */
  secret?: boolean;
  value: string;
  onValue: (value: string) => void;
  hint?: string;
  error?: string | undefined;
  autoComplete: "username" | "current-password" | "new-password" | "off";
  autoCapitalize?: "none" | "words";
  inputMode?: "decimal" | "numeric";
  enterkeyhint?: "next" | "go";
}

export function Field({
  label,
  hint,
  error,
  onValue,
  type = "text",
  secret = type === "password",
  ...input
}: FieldProps) {
  const { t } = useLanguage();
  const id = useId();
  const [shown, setShown] = useState(false);
  const hidden = type === "password" && !shown;
  const element = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!secret) return;
    return breaks.subscribe(() => {
      onValue("");
      setShown(false);
      // The browser can have filled the field without telling us.
      if (element.current) element.current.value = "";
    });
  });
  const described = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ");
  return (
    <div class="field">
      <label for={id}>{label}</label>
      {hint && (
        <p class="hint" id={`${id}-hint`}>
          {hint}
        </p>
      )}
      <div class="input">
        <input
          autoCapitalize="none"
          autoCorrect="off"
          spellcheck={false}
          {...input}
          ref={element}
          id={id}
          // The types of Preact allow only one fixed type here.
          type={(hidden ? "password" : "text") as "text"}
          onInput={(event) => onValue(event.currentTarget.value)}
          aria-invalid={error ? "true" : undefined}
          aria-describedby={described || undefined}
        />
        {type === "password" && (
          <button
            type="button"
            class="reveal"
            aria-pressed={shown}
            aria-label={t.password.showLabel}
            onClick={() => setShown(!shown)}
          >
            {shown ? t.password.hide : t.password.show}
          </button>
        )}
      </div>
      {error && (
        <p class="field-error" id={`${id}-error`}>
          {error}
        </p>
      )}
    </div>
  );
}

interface SelectProps {
  label: string;
  value: string;
  onValue: (value: string) => void;
  options: readonly { value: string; label: string }[];
  error?: string | undefined;
}

/** The list of the device itself, which everybody knows and which works with every keyboard. */
export function Select({ label, value, onValue, options, error }: SelectProps) {
  const id = useId();
  return (
    <div class="field">
      <label for={id}>{label}</label>
      <div class="input select">
        <select
          id={id}
          value={value}
          onChange={(event) => onValue(event.currentTarget.value)}
          aria-invalid={error ? "true" : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <p class="field-error" id={`${id}-error`}>
          {error}
        </p>
      )}
    </div>
  );
}

interface TextAreaProps {
  label: string;
  name: string;
  value: string;
  onValue: (value: string) => void;
  error?: string | undefined;
  readOnly?: boolean;
}

export function TextArea({ label, name, value, onValue, error, readOnly }: TextAreaProps) {
  const id = useId();
  return (
    <div class="field">
      <label for={id}>{label}</label>
      <div class="input">
        <textarea
          id={id}
          name={name}
          rows={3}
          readOnly={readOnly}
          value={value}
          onInput={(event) => onValue(event.currentTarget.value)}
          aria-invalid={error ? "true" : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
        />
      </div>
      {error && (
        <p class="field-error" id={`${id}-error`}>
          {error}
        </p>
      )}
    </div>
  );
}

export function SubmitButton({
  busy,
  busyText,
  children,
}: {
  busy: boolean;
  busyText: string;
  children: ComponentChildren;
}) {
  // Not `disabled`: this would throw the focus away while the request runs.
  return (
    <button type="submit" class="button primary" aria-disabled={busy}>
      {busy ? busyText : children}
    </button>
  );
}

interface Choice<Value extends string> {
  value: Value;
  label: string;
  help?: string;
  /** The language of the label, if it is not the language of the page. */
  lang?: string;
}

interface ChoicesProps<Value extends string> {
  legend: string;
  hideLegend?: boolean;
  choices: readonly Choice<Value>[];
  value: Value;
  onValue: (value: Value) => void;
  /** `row`: short words side by side. `list`: one below the other, with an explanation. */
  look: "row" | "list";
}

/** Radio buttons: one stop for the Tab key, and the arrow keys change the choice. */
export function Choices<Value extends string>(props: ChoicesProps<Value>) {
  const name = useId();
  return (
    <fieldset class={`choices ${props.look}`}>
      <legend class={props.hideLegend ? "sr-only" : undefined}>{props.legend}</legend>
      <div class="options">
        {props.choices.map(({ value, label, help, lang }) => (
          <label key={value} lang={lang}>
            <input
              type="radio"
              name={name}
              value={value}
              checked={value === props.value}
              onChange={() => props.onValue(value)}
            />
            <span>
              {label}
              {help && <small>{help}</small>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
