import { useEffect, useState } from "preact/hooks";
import type { Language } from "../../src/lib/settings.ts";
import { Choices, Field, Form, SubmitButton, useAction } from "../../src/ui/form.tsx";
import { expectNewPage, PageTitle } from "../../src/ui/page.tsx";
import { choose } from "./demo.ts";
import { LOGIN, login, ME, signedIn } from "./desk.ts";
import { ClosedHouse } from "./house-scene.tsx";
import { Brand } from "./shared.tsx";
import { useHome } from "./view.ts";

function LanguageChoice({ hideLegend = false }: { hideLegend?: boolean }) {
  const { t, chosen } = useHome();
  return (
    <Choices<Language>
      legend={t.account.language}
      hideLegend={hideLegend}
      look="row"
      value={chosen.lang}
      onValue={(lang) => choose({ lang })}
      choices={[
        { value: "en", label: t.account.languages.en, lang: "en" },
        { value: "de", label: t.account.languages.de, lang: "de" },
      ]}
    />
  );
}

/** Before the login, the page says nothing about the home: no room, no value, no ticket. */
export function LoginPage() {
  const home = useHome();
  const { t, own, chosen } = home;
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const action = useAction();
  useEffect(expectNewPage, []);
  useEffect(() => {
    document.title = `${t.login.title} – ${t.appName}`;
  }, [t]);
  return (
    <div class="gate">
      <header class="hero">
        <ClosedHouse time={chosen.time} />
        <div class="hero-bar">
          <Brand home={home} />
        </div>
      </header>
      <main class="gate-main" id="content">
        <h1>{t.login.title}</h1>
        <Form
          action={action}
          check={() => ({
            ...(username.trim() === "" && { username: t.fields.required }),
            ...(password === "" && { password: t.fields.required }),
          })}
          send={async () => {
            await login(username.trim(), password);
            location.hash = "#/";
          }}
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
        <LanguageChoice hideLegend />
        <p class="demo-note">
          {own.demo.login} <b>{LOGIN.username}</b>, <b>{LOGIN.password}</b>
        </p>
      </main>
    </div>
  );
}

export function AccountPage() {
  const { t } = useHome();
  return (
    <div class="narrow stack">
      <header class="page-head">
        <PageTitle name={t.account.title}>{t.account.title}</PageTitle>
        <p class="quiet">
          {ME.display_name}, {t.users.roles[ME.role]}
        </p>
      </header>
      <section class="panel">
        <LanguageChoice />
      </section>
      <button type="button" class="button" onClick={() => signedIn.set(false)}>
        {t.login.logout}
      </button>
    </div>
  );
}
