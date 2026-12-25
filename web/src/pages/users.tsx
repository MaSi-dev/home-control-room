import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type { Role, SessionUser, User, UserChangeRequest } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { generatePassword } from "../lib/password.ts";
import { api } from "../state/session.ts";
import { Dialog } from "../ui/dialog.tsx";
import { Choices, checkText, Field, Form, SubmitButton, useAction } from "../ui/form.tsx";
import { PlusIcon } from "../ui/icons.tsx";
import { LoadError, Loading, PageTitle } from "../ui/page.tsx";

type Open =
  | { dialog: "add" }
  | { dialog: "edit"; user: User }
  | { dialog: "reset"; user: User }
  | { dialog: "hand-over"; user: User; password: string }
  | null;

export function UsersPage({ me }: { me: SessionUser }) {
  const { t, format } = useLanguage();
  const [users, setUsers] = useState<User[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [open, setOpen] = useState<Open>(null);
  const [message, setMessage] = useState("");

  async function load() {
    try {
      const { items } = await api.users();
      setUsers(items);
      setError(null);
    } catch (reason) {
      setError(reason instanceof ApiError ? reason : new ApiError("unexpected"));
    }
  }
  // Only once, when the page opens.
  useEffect(() => void load(), []);

  const sorted = users?.toSorted(
    (a, b) =>
      Number(b.active) - Number(a.active) ||
      a.display_name.localeCompare(b.display_name, format.locale),
  );
  const close = () => setOpen(null);

  return (
    <>
      <header class="page-head">
        <PageTitle name={t.users.title}>{t.users.title}</PageTitle>
        <p class="page-note">{t.users.intro}</p>
        <button type="button" class="button primary" onClick={() => setOpen({ dialog: "add" })}>
          <PlusIcon />
          {t.users.add}
        </button>
      </header>
      <p class="toast" role="status">
        {message && <span>{message}</span>}
      </p>
      {error && <LoadError error={error} onRetry={load} />}
      {!sorted && !error && <Loading />}
      {sorted && (
        <ul class="list">
          {sorted.map((user) => (
            <li key={user.id} class={user.active ? "" : "inactive"}>
              <div class="list-main">
                <h2>
                  {user.display_name}
                  {user.id === me.id && <span class="quiet"> ({t.users.you})</span>}
                </h2>
                <p>
                  {user.username}
                  <span class={`tag ${user.role}`}>{t.users.roles[user.role]}</span>
                  {!user.active && <span class="tag">{t.users.inactive}</span>}
                </p>
                <p class="quiet">
                  {user.must_change_password && user.active
                    ? t.users.temporary
                    : user.last_login_at
                      ? t.users.lastLogin(format.date(Date.parse(user.last_login_at)))
                      : t.users.neverLoggedIn}
                </p>
              </div>
              <button
                type="button"
                class="button"
                aria-label={t.users.editLabel(user.display_name)}
                onClick={() => setOpen({ dialog: "edit", user })}
              >
                {t.users.edit}
              </button>
            </li>
          ))}
        </ul>
      )}

      {open?.dialog === "add" && (
        <AddDialog
          onClose={close}
          onDone={(user, password) => {
            setOpen({ dialog: "hand-over", user, password });
            void load();
          }}
        />
      )}
      {open?.dialog === "edit" && (
        <EditDialog
          user={open.user}
          own={open.user.id === me.id}
          onClose={close}
          onReset={() => setOpen({ dialog: "reset", user: open.user })}
          onDone={(user) => {
            close();
            setMessage(t.users.saved(user.display_name));
            void load();
          }}
        />
      )}
      {open?.dialog === "reset" && (
        <ResetDialog
          user={open.user}
          onClose={close}
          onDone={(password) => {
            setOpen({ dialog: "hand-over", user: open.user, password });
            void load();
          }}
        />
      )}
      {open?.dialog === "hand-over" && (
        <HandOverDialog
          user={open.user}
          password={open.password}
          onClose={close}
          onActivated={load}
        />
      )}
    </>
  );
}

function AddDialog(props: { onClose: () => void; onDone: (user: User, password: string) => void }) {
  const { t } = useLanguage();
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("resident");
  const [password, setPassword] = useState("");
  const action = useAction();
  const created = useRef<User | null>(null);

  const check = () => ({
    ...checkText(t, "display_name", name.trim()),
    ...checkText(t, "username", username),
    ...checkText(t, "password", password),
  });

  return (
    <Dialog title={t.users.addTitle} onClose={props.onClose}>
      <Form
        action={action}
        check={check}
        send={async () => {
          created.current = await api.createUser({
            username,
            display_name: name.trim(),
            role,
            password,
          });
        }}
        onDone={() => created.current && props.onDone(created.current, password)}
      >
        {(errors) => (
          <>
            <NameField value={name} onValue={setName} error={errors.display_name} />
            <Field
              label={t.users.username}
              hint={t.users.usernameHint}
              name="username"
              autoComplete="off"
              value={username}
              onValue={(value) => setUsername(value.trim().toLowerCase())}
              error={
                errors.username ??
                (action.error?.code === "username_taken" ? t.errors.username_taken : undefined)
              }
            />
            <RoleChoice value={role} onValue={setRole} />
            <TemporaryPassword value={password} onValue={setPassword} error={errors.password} />
            <DialogButtons busy={action.busy} submit={t.users.create} onClose={props.onClose} />
          </>
        )}
      </Form>
    </Dialog>
  );
}

function EditDialog(props: {
  user: User;
  own: boolean;
  onClose: () => void;
  onReset: () => void;
  onDone: (user: User) => void;
}) {
  const { t } = useLanguage();
  const { user, own } = props;
  const [name, setName] = useState(user.display_name);
  const [role, setRole] = useState(user.role);
  const [active, setActive] = useState(user.active);
  const action = useAction();
  const saved = useRef(user);

  async function send() {
    // Only what really changed: someone else could have changed the rest.
    const change: UserChangeRequest = {
      ...(name.trim() !== user.display_name && { display_name: name.trim() }),
      ...(role !== user.role && { role }),
      ...(active !== user.active && { active }),
    };
    if (Object.keys(change).length) saved.current = await api.changeUser(user.id, change);
  }

  return (
    <Dialog title={t.users.editTitle(user.display_name)} onClose={props.onClose}>
      <Form
        action={action}
        check={() => checkText(t, "display_name", name.trim())}
        send={send}
        onDone={() => props.onDone(saved.current)}
      >
        {(errors) => (
          <>
            <NameField value={name} onValue={setName} error={errors.display_name} />
            <RoleChoice value={role} onValue={setRole} />
            <label class="check">
              <input
                type="checkbox"
                checked={active}
                onChange={(event) => setActive(event.currentTarget.checked)}
              />
              <span>
                {t.users.active}
                <small>{t.users.activeHelp}</small>
              </span>
            </label>
            <div class="aside">
              {own ? (
                <p class="hint">
                  {t.users.ownPasswordNote} {t.users.ownRoleNote}
                </p>
              ) : (
                <button type="button" class="button" onClick={props.onReset}>
                  {t.users.reset}
                </button>
              )}
            </div>
            <DialogButtons busy={action.busy} submit={t.save} onClose={props.onClose} />
          </>
        )}
      </Form>
    </Dialog>
  );
}

function ResetDialog(props: {
  user: User;
  onClose: () => void;
  onDone: (password: string) => void;
}) {
  const { t } = useLanguage();
  const [password, setPassword] = useState("");
  const action = useAction();
  return (
    <Dialog title={t.users.resetTitle(props.user.display_name)} onClose={props.onClose}>
      <p class="lead">{t.users.resetText}</p>
      <Form
        action={action}
        check={() => checkText(t, "password", password)}
        send={() => api.resetPassword(props.user.id, { password })}
        onDone={() => props.onDone(password)}
      >
        {(errors) => (
          <>
            <TemporaryPassword value={password} onValue={setPassword} error={errors.password} />
            <DialogButtons
              busy={action.busy}
              submit={t.users.resetSubmit}
              onClose={props.onClose}
            />
          </>
        )}
      </Form>
    </Dialog>
  );
}

/** The only moment in which the password can still be read. */
function HandOverDialog(props: {
  user: User;
  password: string;
  onClose: () => void;
  onActivated: () => void;
}) {
  const { t } = useLanguage();
  const { id, username, display_name: name } = props.user;
  // The password of an inactive user can be reset too, but this alone does not let them in.
  const [active, setActive] = useState(props.user.active);
  const action = useAction();
  const [copied, setCopied] = useState(false);
  const done = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      title={active ? t.users.handOver(name) : t.users.inactiveTitle(name)}
      onClose={props.onClose}
    >
      {!props.user.active && (
        <div class="activate">
          <p role="status">{active ? `${t.users.handOver(name)}.` : t.users.inactiveText(name)}</p>
          {!active && (
            <button
              type="button"
              class="button"
              aria-disabled={action.busy}
              onClick={async () => {
                if (!(await action.run(() => api.changeUser(id, { active: true })))) return;
                setActive(true);
                done.current?.focus(); // this button is gone now
                props.onActivated();
              }}
            >
              {action.busy ? t.saving : t.users.activate}
            </button>
          )}
        </div>
      )}
      <div role="alert">{action.message && <p class="form-error">{action.message}</p>}</div>
      <p class="lead">{t.users.handOverText}</p>
      <dl class="credentials">
        <div>
          <dt>{t.users.username}</dt>
          <dd>{username}</dd>
        </div>
        <div>
          <dt>{t.users.tempPasswordLabel}</dt>
          <dd>{props.password}</dd>
        </div>
      </dl>
      <div class="buttons">
        {"clipboard" in navigator && (
          <button
            type="button"
            class="button"
            onClick={async () => {
              await navigator.clipboard.writeText(props.password);
              setCopied(true);
            }}
          >
            <span role="status">{copied ? t.users.copied : t.users.copy}</span>
          </button>
        )}
        <button ref={done} type="button" class="button primary" onClick={props.onClose}>
          {t.users.done}
        </button>
      </div>
    </Dialog>
  );
}

interface InputProps<Value> {
  value: Value;
  onValue: (value: Value) => void;
  error?: string | undefined;
}

function NameField(props: InputProps<string>) {
  const { t } = useLanguage();
  return (
    <Field
      label={t.users.displayName}
      name="display_name"
      autoComplete="off"
      autoCapitalize="words"
      {...props}
    />
  );
}

function RoleChoice({ value, onValue }: InputProps<Role>) {
  const { t } = useLanguage();
  return (
    <Choices<Role>
      legend={t.users.role}
      look="list"
      value={value}
      onValue={onValue}
      choices={(["resident", "admin"] as const).map((role) => ({
        value: role,
        label: t.users.roles[role],
        help: t.users.roleHelp[role],
      }))}
    />
  );
}

/** Readable, because it is made for someone else and is valid only once. */
function TemporaryPassword(props: InputProps<string>) {
  const { t } = useLanguage();
  return (
    <div class="with-action">
      <Field
        label={t.users.tempPasswordLabel}
        hint={t.users.tempPasswordHint}
        name="password"
        autoComplete="off"
        {...props}
      />
      <button type="button" class="button" onClick={() => props.onValue(generatePassword())}>
        {t.users.generate}
      </button>
    </div>
  );
}

function DialogButtons(props: { busy: boolean; submit: string; onClose: () => void }) {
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
