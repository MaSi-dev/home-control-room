import type { ComponentChildren } from "preact";
import type { Ticket } from "../../src/api/types.ts";
import { roomName } from "../../src/lib/rooms.ts";
import { href } from "../../src/lib/router.ts";
import {
  AccountIcon,
  BackIcon,
  LogIcon,
  Mark,
  NoDataIcon,
  RoomsIcon,
  TicketIcon,
  UsersIcon,
} from "../../src/ui/icons.tsx";
import type { DayTime } from "./demo.ts";
import {
  ClearIcon,
  FlagIcon,
  LowSunIcon,
  MistIcon,
  MoonIcon,
  NextIcon,
  SunIcon,
} from "./icons.tsx";
import type { HomeView } from "./view.ts";

const TIME_ICONS = {
  morning: LowSunIcon,
  midday: SunIcon,
  sunset: LowSunIcon,
  night: MoonIcon,
} satisfies Record<DayTime, unknown>;

export type Section = "overview" | "tickets" | "users" | "audit" | "account";

const SECTIONS = [
  { section: "overview", link: "#/", Sign: RoomsIcon },
  { section: "tickets", link: "#/tickets", Sign: TicketIcon },
  { section: "users", link: "#/users", Sign: UsersIcon },
  { section: "audit", link: "#/audit", Sign: LogIcon },
  { section: "account", link: "#/account", Sign: AccountIcon },
] as const;

/** The same menu with the same addresses as in the real app. */
export function Menu({ home, current }: { home: HomeView; current: Section }) {
  const { t, open } = home;
  return (
    <nav class="menu" aria-label={t.nav.label}>
      {SECTIONS.map(({ section, link, Sign }) => (
        <a key={section} href={link} aria-current={section === current ? "page" : undefined}>
          <Sign />
          <span>{t.nav[section]}</span>
          {section === "tickets" && open.length > 0 && <b class="menu-count">{open.length}</b>}
        </a>
      ))}
    </nav>
  );
}

export function Brand({ home }: { home: HomeView }) {
  return (
    <p class="brand">
      <Mark />
      {home.t.appName}
    </p>
  );
}

/** Says in words what the picture says with light, weather and flags. */
export function Legend({ home }: { home: HomeView }) {
  const { own, rooms, open, lost, chosen } = home;
  const Time = TIME_ICONS[chosen.time];
  const humid = rooms.filter((one) => one.humid).length;
  const unknown = rooms.filter((one) => one.unknown).length;
  return (
    <section class="picture">
      <h2>{own.picture}</h2>
      <ul>
        <li>
          <Time />
          {own.sky(own.time[chosen.time])}
        </li>
        {!lost && (
          <li>
            {humid > 0 ? <MistIcon /> : <ClearIcon />}
            {humid > 0 ? own.mist(humid) : own.clear}
          </li>
        )}
        {unknown > 0 && (
          <li>
            <NoDataIcon />
            {lost ? own.sketch : own.dashed(unknown)}
          </li>
        )}
        {!lost && (
          <li>
            <FlagIcon />
            {open.length > 0 ? own.flag(open.length) : own.noFlag}
          </li>
        )}
      </ul>
    </section>
  );
}

/** Room, reason and target time. The whole card is one link to the ticket. */
export function TicketCard(props: {
  ticket: Ticket;
  home: HomeView;
  title: (link: ComponentChildren) => ComponentChildren;
}) {
  const { ticket, home, title } = props;
  const { t, clock, left } = home;
  const link = (
    <a href={href({ page: "ticket", id: ticket.id })}>
      {t.tickets.subject(roomName(ticket.room.name, t.roomNames))}
    </a>
  );
  return (
    <div class="ticket-card">
      <FlagIcon />
      <div>
        {title(link)}
        <p class="ticket-due">{t.tickets.dueAt(clock(ticket.due_at))}</p>
        <p>
          {left(ticket)}, {ticket.number}
        </p>
      </div>
      <NextIcon />
    </div>
  );
}

export function Back({ link, children }: { link: string; children: ComponentChildren }) {
  return (
    <a class="back" href={link}>
      <BackIcon />
      {children}
    </a>
  );
}

/** On every page with data: the server does not answer, and since when. */
export function LostNote({ home }: { home: HomeView }) {
  const { t, lost, summary } = home;
  if (!lost) return null;
  return (
    <p class="explain lost">
      <NoDataIcon />
      <span>
        <strong>{t.connection.lost}.</strong> {summary}
      </span>
    </p>
  );
}
