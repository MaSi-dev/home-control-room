import { useState } from "preact/hooks";
import type { Session } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { type Appearance, appearance, setAppearance } from "../lib/settings.ts";
import { useStore } from "../lib/store.ts";
import { api } from "../state/session.ts";
import { Choices, useAction } from "../ui/form.tsx";
import { PageTitle } from "../ui/page.tsx";
import { LanguageChoice } from "./login.tsx";
import { PasswordForm } from "./password.tsx";

export function AccountPage({ session }: { session: Session }) {
  const { t } = useLanguage();
  const look = useStore(appearance);
  const [changed, setChanged] = useState(false);
  const logout = useAction();
  const { user } = session;
  return (
    <div class="narrow">
      <header class="page-head">
        <PageTitle name={t.account.title}>{t.account.title}</PageTitle>
      </header>
      <section class="panel person">
        <div>
          <h2>{user.display_name}</h2>
          <p class="quiet">
            {user.username}, {t.users.roles[user.role]}
          </p>
        </div>
        <button
          type="button"
          class="button"
          aria-disabled={logout.busy}
          onClick={async () => {
            // The next person starts at the overview, not at the page of this one.
            if (await logout.run(api.logout)) location.hash = "#/";
          }}
        >
          {logout.busy ? t.login.loggingOut : t.login.logout}
        </button>
        <div role="alert">{logout.message && <p class="form-error">{logout.message}</p>}</div>
      </section>
      <section class="panel stack">
        <LanguageChoice />
        <Choices<Appearance>
          legend={t.account.appearance}
          look="row"
          value={look}
          onValue={setAppearance}
          choices={(["system", "light", "dark"] as const).map((value) => ({
            value,
            label: t.account.appearances[value],
          }))}
        />
        <p class="hint">{t.account.onThisDevice}</p>
      </section>
      <section class="panel stack">
        <h2>{t.password.title}</h2>
        <PasswordForm user={user} onDone={() => setChanged(true)} />
        <div role="status">{changed && <p class="form-done">{t.password.done}</p>}</div>
      </section>
    </div>
  );
}
