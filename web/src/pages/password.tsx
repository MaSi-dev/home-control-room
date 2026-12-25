import { useEffect, useState } from "preact/hooks";
import type { SessionUser } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { api } from "../state/session.ts";
import { checkText, Field, type FieldErrors, Form, SubmitButton, useAction } from "../ui/form.tsx";
import { Mark } from "../ui/icons.tsx";
import { expectNewPage } from "../ui/page.tsx";

/** Used for the temporary password and in the account. */
export function PasswordForm({ user, onDone }: { user: SessionUser; onDone?: () => void }) {
  const { t } = useLanguage();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const action = useAction();

  function check(): FieldErrors {
    const problem = checkText(t, "new_password", next);
    const valid = Object.keys(problem).length === 0;
    return {
      ...problem,
      ...(current === "" && { current_password: t.fields.required }),
      ...(valid && next === current && { new_password: t.password.same }),
      ...(valid && repeat !== next && { repeat: t.password.different }),
    };
  }

  return (
    <Form
      action={action}
      check={check}
      send={() => api.changePassword({ current_password: current, new_password: next })}
      onDone={() => {
        setCurrent("");
        setNext("");
        setRepeat("");
        onDone?.();
      }}
      explain={(error) => (error.code === "wrong_login" ? t.password.wrongCurrent : null)}
    >
      {(errors) => (
        <>
          {/* Tells the password manager whose password this is. */}
          <input
            type="text"
            name="username"
            autoComplete="username"
            value={user.username}
            readOnly
            hidden
          />
          <Field
            label={user.must_change_password ? t.password.temporary : t.password.current}
            name="current_password"
            type="password"
            autoComplete="current-password"
            value={current}
            onValue={setCurrent}
            error={errors.current_password}
          />
          <Field
            label={t.password.next}
            hint={t.password.rule}
            name="new_password"
            type="password"
            autoComplete="new-password"
            value={next}
            onValue={setNext}
            error={errors.new_password}
          />
          <Field
            label={t.password.repeat}
            name="repeat"
            type="password"
            autoComplete="new-password"
            value={repeat}
            onValue={setRepeat}
            error={errors.repeat}
          />
          <SubmitButton busy={action.busy} busyText={t.saving}>
            {t.password.submit}
          </SubmitButton>
        </>
      )}
    </Form>
  );
}

/** Nothing else works before the temporary password is changed. */
export function FirstPasswordPage({ user }: { user: SessionUser }) {
  const { t } = useLanguage();
  const logout = useAction();
  useEffect(expectNewPage, []);
  useEffect(() => {
    document.title = `${t.password.firstTitle} – ${t.appName}`;
  }, [t]);
  return (
    <main class="gate">
      <div class="gate-head">
        <Mark />
        <p class="gate-name">{t.appName}</p>
      </div>
      <div class="panel">
        <h1>{t.password.firstTitle}</h1>
        <p class="lead">{t.password.firstText(user.display_name)}</p>
        <PasswordForm user={user} />
      </div>
      <button type="button" class="button plain" onClick={() => logout.run(api.logout)}>
        {logout.busy ? t.login.loggingOut : t.login.logout}
      </button>
      <div role="alert">{logout.message && <p class="form-error">{logout.message}</p>}</div>
    </main>
  );
}
