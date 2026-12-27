import type { Ticket } from "../../src/api/types.ts";
import {
  AccountIcon,
  LogIcon,
  Mark,
  NoDataIcon,
  RoomsIcon,
  TicketIcon,
  UsersIcon,
} from "../../src/ui/icons.tsx";
import type { DayTime } from "./demo.ts";
import { ClearIcon, FlagIcon, LowSunIcon, MistIcon, MoonIcon, SunIcon } from "./icons.tsx";
import type { HomeView } from "./view.ts";

const TIME_ICONS = {
  morning: LowSunIcon,
  midday: SunIcon,
  sunset: LowSunIcon,
  night: MoonIcon,
} satisfies Record<DayTime, unknown>;

/** The same menu with the same addresses as in the real app. */
export function Menu({ home }: { home: HomeView }) {
  const { t } = home;
  const open = home.ticket ? 1 : 0;
  return (
    <nav class="menu" aria-label={t.nav.label}>
      <a href="#/" aria-current="page">
        <RoomsIcon />
        <span>{t.nav.overview}</span>
      </a>
      <a href="#/tickets">
        <TicketIcon />
        <span>{t.nav.tickets}</span>
        {open > 0 && <b class="menu-count">{open}</b>}
      </a>
      <a href="#/users">
        <UsersIcon />
        <span>{t.nav.users}</span>
      </a>
      <a href="#/audit">
        <LogIcon />
        <span>{t.nav.audit}</span>
      </a>
      <a href="#/account">
        <AccountIcon />
        <span>{t.nav.account}</span>
      </a>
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
export function Legend({ home, sign }: { home: HomeView; sign: "flag" | "beacon" }) {
  const { own, rooms, ticket, lost, time } = home;
  const Time = TIME_ICONS[time];
  const humid = rooms.some((one) => one.humid);
  const clear = !lost && !humid && !rooms.some((one) => one.unknown);
  const count = ticket ? 1 : 0;
  return (
    <ul class="legend" aria-label={own.picture}>
      <li>
        <Time />
        {own.time[time]}
      </li>
      <li class={clear ? "" : "strong"}>
        {clear ? <ClearIcon /> : humid ? <MistIcon /> : <NoDataIcon />}
        {home.air}
      </li>
      {!lost && (
        <li class={count > 0 ? "strong" : ""}>
          {count > 0 ? <FlagIcon /> : <TicketIcon />}
          {count > 0 ? (sign === "flag" ? own.tickets : own.beacons)(count) : own.noTicket}
        </li>
      )}
    </ul>
  );
}

/** "15:00", with the day if it is not today. */
export function dueTime({ format, now }: HomeView, ticket: Ticket): string {
  const due = Date.parse(ticket.due_at);
  const today = format.shortDate(due) === format.shortDate(now);
  return today ? format.time(due) : format.weekdayAndTime(due);
}
