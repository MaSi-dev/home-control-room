import { useEffect, useState } from "preact/hooks";
import { useLanguage } from "../i18n/index.ts";
import { type Language, setLanguage } from "../lib/settings.ts";
import { api, loginProblem } from "../state/session.ts";
import { Choices, Field, Form, SubmitButton, useAction } from "../ui/form.tsx";
import { Mark } from "../ui/icons.tsx";
import { expectNewPage } from "../ui/page.tsx";

export function LanguageChoice({ hideLegend = false }: { hideLegend?: boolean }) {
  const { t, language } = useLanguage();
  return (
    <Choices<Language>
      legend={t.account.language}
      hideLegend={hideLegend}
      look="row"
      value={language}
      onValue={setLanguage}
      choices={[
        { value: "en", label: t.account.languages.en, lang: "en" },
        { value: "de", label: t.account.languages.de, lang: "de" },
      ]}
    />
  );
}

export function LoginPage({ expired }: { expired: boolean }) {
  const { t } = useLanguage();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const action = useAction(loginProblem);

  useEffect(expectNewPage, []);
  useEffect(() => {
    document.title = `${t.login.title} – ${t.appName}`;
  }, [t]);

  return (
    <main class="gate">
      <div class="gate-head">
        <Mark />
        <p class="gate-name">{t.appName}</p>
      </div>
      <div class="panel">
        <h1>{t.login.title}</h1>
        <div role="status">{expired && <p class="explain">{t.login.expired}</p>}</div>
        <Form
          action={action}
          check={() => ({
            ...(username.trim() === "" && { username: t.fields.required }),
            ...(password === "" && { password: t.fields.required }),
          })}
          send={() => api.login({ username: username.trim(), password })}
        >
          {(errors) => (
            <>
              <Field
                label={t.login.username}
                name="username"
                autoComplete="username"
                value={username}
                onValue={setUsername}
                error={errors.username}
                enterkeyhint="next"
              />
              <Field
                label={t.login.passwordLabel}
                name="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onValue={setPassword}
                error={errors.password}
                enterkeyhint="go"
              />
              <SubmitButton busy={action.busy} busyText={t.login.busy}>
                {t.login.submit}
              </SubmitButton>
            </>
          )}
        </Form>
      </div>
      <LanguageChoice hideLegend />
    </main>
  );
}
