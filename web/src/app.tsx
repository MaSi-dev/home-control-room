import type { ComponentChildren } from "preact";
import { useEffect, useLayoutEffect } from "preact/hooks";
import type { Session } from "./api/types.ts";
import { useLanguage } from "./i18n/index.ts";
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
import { checkSession, personOf, sessionState } from "./state/session.ts";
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
  const state = useStore(sessionState);
  switch (state.status) {
    case "loading":
      return (
        <main class="gate">
          <Loading />
        </main>
      );
    case "unreachable":
      return <UnreachablePage unavailable={state.code !== "network"} />;
    case "anonymous":
      return (
        <>
          <UpdateBar />
          <LoginPage expired={state.expired} />
        </>
      );
    case "active": {
      const { user } = state.session;
      // With the key, nothing of one person stays for the next: no list, dialog or typed text.
      return user.must_change_password ? (
        <FirstPasswordPage key={personOf(user)} user={user} />
      ) : (
        <Shell key={personOf(user)} session={state.session} />
      );
    }
  }
}

/** The app opened, but the server does not answer. It tries again by itself. */
function UnreachablePage({ unavailable }: { unavailable: boolean }) {
  const { t } = useLanguage();
  usePolling(checkSession, 10_000);
  const title = unavailable ? t.connection.unavailable : t.connection.offlineTitle;
  useEffect(() => {
    document.title = `${title} – ${t.appName}`;
  }, [title, t]);
  return (
    <main class="gate">
      <div class="notice" role="status">
        <OfflineIcon />
        <h1>{title}</h1>
        <p>{unavailable ? t.connection.unavailableText : t.connection.offlineText}</p>
      </div>
      <button type="button" class="button primary" onClick={checkSession}>
        {t.retry}
      </button>
    </main>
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
