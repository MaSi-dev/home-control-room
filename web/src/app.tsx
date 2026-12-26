import { type ComponentChildren, Fragment } from "preact";
import { useEffect, useLayoutEffect, useRef } from "preact/hooks";
import type { FailureCode } from "./api/client.ts";
import type { Session } from "./api/types.ts";
import { useLanguage } from "./i18n/index.ts";
import { breaks } from "./lib/breaks.ts";
import { useNow } from "./lib/clock.ts";
import { usePolling } from "./lib/poll.ts";
import { href, type Route, route, scrollPositions } from "./lib/router.ts";
import { useStore } from "./lib/store.ts";
import { loadNewVersion, tryUpdate, updateWaits } from "./lib/update.ts";
import { AccountPage } from "./pages/account.tsx";
import { AuditPage } from "./pages/audit.tsx";
import { LoginPage } from "./pages/login.tsx";
import { Overview } from "./pages/overview.tsx";
import { FirstPasswordPage } from "./pages/password.tsx";
import { RoomPage } from "./pages/room.tsx";
import { TicketPage } from "./pages/ticket.tsx";
import { TicketsPage } from "./pages/tickets.tsx";
import { UsersPage } from "./pages/users.tsx";
import { isOld, loadRooms, REFRESH, roomsState } from "./state/rooms.ts";
import { coverState, personOf, sessionState, uncover } from "./state/session.ts";
import {
  AccountIcon,
  LogIcon,
  Mark,
  OfflineIcon,
  RoomsIcon,
  TicketIcon,
  UsersIcon,
} from "./ui/icons.tsx";
import { Loading, PageTitle } from "./ui/page.tsx";

export function App() {
  return (
    <Covered>
      <Content />
    </Covered>
  );
}

function Content() {
  const state = useStore(sessionState);
  const count = useStore(breaks);
  switch (state.status) {
    case "loading":
      return null; // always covered
    case "anonymous":
      // Nobody can say who typed something here, so each break makes a new form.
      return (
        <Fragment key={`nobody ${count}`}>
          <UpdateBar />
          <LoginPage expired={state.expired} />
        </Fragment>
      );
    case "active": {
      const { user } = state.session;
      // With the key, nothing of one person stays for the next: no list, dialog or typed text.
      return (
        <Fragment key={personOf(user)}>
          {user.must_change_password ? (
            <FirstPasswordPage user={user} />
          ) : (
            <Shell session={state.session} />
          )}
        </Fragment>
      );
    }
  }
}

/**
 * Hides every page at the start and after a break, until the server has said who is logged in.
 * The page stays as it is, with its scroll position, open dialogs and typed text, for the case
 * that nothing changed.
 */
function Covered({ children }: { children: ComponentChildren }) {
  const { t } = useLanguage();
  const state = useStore(coverState);
  const front = useRef<HTMLDialogElement>(null);
  const covered = state !== null;

  // A dialog, because only a dialog can lie on top of another one. It gives the focus back. At the
  // start nothing had it, and then the Tab key goes on after the dialog, so this comes first.
  useLayoutEffect(() => {
    if (!covered) return;
    front.current?.showModal();
    return () => front.current?.close();
  }, [covered]);

  return (
    <>
      <dialog
        ref={front}
        class="cover"
        aria-label={t.appName}
        // Escape twice closes every dialog, whatever the page says.
        onClose={() => coverState.get() !== null && front.current?.showModal()}
      >
        <div class="gate">
          {state === "checking" && <Loading />}
          {covered && state !== "checking" && <Unreachable code={state} />}
        </div>
      </dialog>
      <div class={covered ? "covered" : undefined}>{children}</div>
    </>
  );
}

/** The server does not say who is logged in. This asks it again, also without a click. */
function Unreachable({ code }: { code: FailureCode }) {
  const { t } = useLanguage();
  usePolling(uncover, 10_000);
  const unavailable = code !== "network";
  const title = unavailable ? t.connection.unavailable : t.connection.offlineTitle;
  useEffect(() => {
    const before = document.title;
    const mine = `${title} – ${t.appName}`;
    document.title = mine;
    return () => {
      // A new page can already have its own title.
      if (document.title === mine) document.title = before;
    };
  }, [title, t]);
  return (
    <>
      <div class="notice" role="status">
        <OfflineIcon />
        <h1>{title}</h1>
        <p>{unavailable ? t.connection.unavailableText : t.connection.offlineText}</p>
      </div>
      <button type="button" class="button primary" onClick={uncover}>
        {t.retry}
      </button>
    </>
  );
}

function Shell({ session }: { session: Session }) {
  const { t } = useLanguage();
  const current = useStore(route);
  const admin = session.user.role === "admin";
  usePolling(loadRooms, REFRESH);

  // Only when the page changes.
  useLayoutEffect(() => {
    // Back at the overview, the same rooms are visible as before.
    const top = current.page === "overview" ? (scrollPositions.get("overview") ?? 0) : 0;
    scrollTo({ top, behavior: "instant" });
    tryUpdate();
  }, [current.page]);

  return (
    <div class="shell">
      {/* Not a link, because the part after # in the address says which page is open. */}
      <button
        type="button"
        class="skip"
        onClick={() => document.getElementById("content")?.focus()}
      >
        {t.skipToContent}
      </button>
      <Navigation page={current.page} admin={admin} />
      <main id="content" tabIndex={-1}>
        <UpdateBar />
        <ConnectionBar />
        <Page current={current} session={session} admin={admin} />
      </main>
    </div>
  );
}

function Page({ current, session, admin }: { current: Route; session: Session; admin: boolean }) {
  const { t } = useLanguage();
  switch (current.page) {
    case "overview":
      return <Overview />;
    case "room":
      return <RoomPage key={current.id} id={current.id} range={current.range} admin={admin} />;
    case "tickets":
      return <TicketsPage state={current.state} />;
    case "ticket":
      return <TicketPage key={current.id} id={current.id} me={session.user} />;
    case "account":
      return <AccountPage session={session} />;
    case "users":
      return admin ? <UsersPage me={session.user} /> : <Dead {...t.forbidden} />;
    case "audit":
      return admin ? <AuditPage /> : <Dead {...t.forbidden} />;
    case "not_found":
      return <Dead {...t.notFound} />;
  }
}

function Dead({ title, text }: { title: string; text: string }) {
  const { t } = useLanguage();
  return (
    <>
      <PageTitle name={title}>{title}</PageTitle>
      <p class="page-note">{text}</p>
      <a class="button" href="#/">
        {t.toOverview}
      </a>
    </>
  );
}

function Navigation({ page, admin }: { page: Route["page"]; admin: boolean }) {
  const { t } = useLanguage();
  // Five entries still fit on a small phone.
  const entries: { page: Route["page"]; to: Route; text: string; icon: ComponentChildren }[] = [
    { page: "overview", to: { page: "overview" }, text: t.nav.overview, icon: <RoomsIcon /> },
    {
      page: "tickets",
      to: { page: "tickets", state: "open" },
      text: t.nav.tickets,
      icon: <TicketIcon />,
    },
  ];
  if (admin) {
    entries.push(
      { page: "users", to: { page: "users" }, text: t.nav.users, icon: <UsersIcon /> },
      { page: "audit", to: { page: "audit" }, text: t.nav.audit, icon: <LogIcon /> },
    );
  }
  entries.push({
    page: "account",
    to: { page: "account" },
    text: t.nav.account,
    icon: <AccountIcon />,
  });
  const active = page === "room" ? "overview" : page === "ticket" ? "tickets" : page;
  return (
    <nav aria-label={t.nav.label}>
      <p class="brand">
        <Mark />
        <span>{t.appName}</span>
      </p>
      <ul>
        {entries.map((entry) => (
          <li key={entry.page}>
            <a href={href(entry.to)} aria-current={entry.page === active ? "page" : undefined}>
              {entry.icon}
              <span>{entry.text}</span>
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function ConnectionBar() {
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const now = useNow();
  const { problem, rooms } = state;
  let text: { title: string; more: string } | null = null;
  if (problem === "network") text = { title: t.connection.lost, more: t.connection.lostText };
  else if (problem) text = { title: t.connection.unavailable, more: t.connection.unavailableText };
  else if (isOld(state, now)) text = { title: t.connection.old, more: "" };
  return (
    <div role="status">
      {text && (
        <div class="bar warn">
          <OfflineIcon />
          <p>
            <strong>{text.title}.</strong> {text.more}{" "}
            {rooms && t.connection.asOf(format.dateTime(state.serverTime))}
          </p>
        </div>
      )}
    </div>
  );
}

function UpdateBar() {
  const { t } = useLanguage();
  const waits = useStore(updateWaits);
  return (
    <div role="status">
      {waits && (
        <div class="bar">
          <p>{t.update.text}</p>
          <button type="button" class="button" onClick={loadNewVersion}>
            {t.update.action}
          </button>
        </div>
      )}
    </div>
  );
}
