import type { ComponentChildren } from "preact";
import { useLayoutEffect } from "preact/hooks";
import { type Route, route, startRouter } from "../../src/lib/router.ts";
import { useStore } from "../../src/lib/store.ts";
import { Notice, PageTitle } from "../../src/ui/page.tsx";
import { AccountPage, LoginPage } from "./account.tsx";
import { AuditPage } from "./audit.tsx";
import { apply, showsBar } from "./demo.ts";
import { DemoBar } from "./demo-bar.tsx";
import { signedIn } from "./desk.ts";
import { HomePage } from "./home.tsx";
import { RoomPage } from "./room.tsx";
import { Brand, Menu, type Section } from "./shared.tsx";
import { TicketPage, TicketsPage } from "./tickets.tsx";
import { useHome } from "./view.ts";

apply();
startRouter();

export function App() {
  const current = useStore(route);
  const inside = useStore(signedIn);
  const { t } = useHome();
  const place = `${current.page} ${"id" in current ? current.id : ""} ${inside}`;
  useLayoutEffect(() => scrollTo(0, 0), [place]);
  return (
    <>
      <button
        type="button"
        class="skip"
        onClick={() => document.querySelector<HTMLElement>("h1")?.focus()}
      >
        {t.skipToContent}
      </button>
      {showsBar && <DemoBar />}
      {!inside ? (
        <LoginPage />
      ) : current.page === "overview" ? (
        <HomePage />
      ) : (
        <Shell section={sectionOf(current)}>
          <Page current={current} />
        </Shell>
      )}
    </>
  );
}

function sectionOf({ page }: Route): Section {
  if (page === "ticket" || page === "tickets") return "tickets";
  return page === "users" || page === "audit" || page === "account" ? page : "overview";
}

function Page({ current }: { current: Route }) {
  const { t, own } = useHome();
  switch (current.page) {
    case "room":
      return <RoomPage key={current.id} id={current.id} range={current.range} />;
    case "tickets":
      return <TicketsPage state={current.state} />;
    case "ticket":
      return <TicketPage key={current.id} id={current.id} />;
    case "audit":
      return <AuditPage />;
    case "account":
      return <AccountPage />;
    case "users":
      return (
        <div class="narrow stack">
          <PageTitle name={t.users.title}>{t.users.title}</PageTitle>
          <p class="demo-note">{own.demo.users}</p>
        </div>
      );
    default:
      return (
        <div class="narrow stack">
          <PageTitle name={t.notFound.title}>{t.notFound.title}</PageTitle>
          <Notice title={t.notFound.text} />
        </div>
      );
  }
}

/** All pages except the home screen: the sky is only a thin strip, and the content comes first. */
function Shell({ section, children }: { section: Section; children: ComponentChildren }) {
  const home = useHome();
  return (
    <>
      <header class="top">
        <Brand home={home} />
        <Menu home={home} current={section} />
      </header>
      <main class="page" id="content">
        {children}
      </main>
    </>
  );
}
