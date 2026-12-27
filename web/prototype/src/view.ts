import type { Room, Ticket } from "../../src/api/types.ts";
import { useLanguage } from "../../src/i18n/index.ts";
import {
  heatingStatusOf,
  issuesOf,
  isTooHumid,
  lightStatusOf,
  mouldRiskOf,
  roomName,
  statusOf,
} from "../../src/lib/rooms.ts";
import { useStore } from "../../src/lib/store.ts";
import { DAY, demo, HOUR, homeAt, MINUTE } from "./demo.ts";
import { desk } from "./desk.ts";
import { texts } from "./texts.ts";

export interface RoomView {
  room: Room;
  name: string;
  humid: boolean;
  /** No fresh reading. This must never look like good air, and its old value is not shown. */
  unknown: boolean;
  lit: boolean;
  hasTicket: boolean;
  /** The time of the last reading, for example "03:58". */
  last: string;
  /** For example "3 hr ago". */
  age: string;
  /** Always words. `null`: nobody knows it now. */
  temperature: string | null;
  humidity: string | null;
  mould: string | null;
  heating: string | null;
  lights: string | null;
}

/** Everything that the pages show, from the same rules as the real app. */
export function useHome() {
  const { t, format, language } = useLanguage();
  const chosen = useStore(demo);
  const { tickets } = useStore(desk);
  const own = texts[language];
  const open = tickets
    .filter((ticket) => ticket.status !== "closed")
    .sort((a, b) => a.due_at.localeCompare(b.due_at));
  const home = homeAt(chosen, open);
  const { now, lost } = home;

  /** "15:00", with the weekday in the same week, and otherwise with the date. */
  const clock = (time: string | number) => {
    const at = typeof time === "number" ? time : Date.parse(time);
    const today = format.shortDate(at) === format.shortDate(now);
    if (today) return format.time(at);
    return Math.abs(now - at) < 6 * DAY ? format.weekdayAndTime(at) : format.dateTime(at);
  };

  const viewOf = (room: Room): RoomView => {
    const { latest, heating, lights } = room;
    const unknown = lost || statusOf(room, now) !== "ok";
    const measured = latest ? Date.parse(latest.measured_at) : now;
    const risk = lost ? null : mouldRiskOf(room, now);

    let warmth: string | null = own.none;
    if (heating) {
      const parts = [
        heating.target_temperature !== null &&
          own.target(format.temperature(heating.target_temperature).text),
        heating.valve_position ? own.valve(format.percent(heating.valve_position)) : null,
      ];
      const fresh = !lost && heatingStatusOf(room, now) === "ok";
      warmth = fresh ? parts.filter(Boolean).join(", ") : null;
    }

    const on = lights.filter((light) => light.on).length;
    const away = lights.filter((light) => !light.reachable).length;
    let shine: string | null = own.none;
    if (lights.length > 0) {
      const fresh = !lost && lights.every((light) => lightStatusOf(light, now) === "ok");
      const parts = [on > 0 ? own.lightsOn(on) : own.lightsOff, away > 0 && own.away(away)];
      shine = fresh ? parts.filter(Boolean).join(", ") : null;
    }

    return {
      room,
      name: roomName(room.name, t.roomNames),
      humid: !lost && isTooHumid(room, now),
      unknown,
      lit: !lost && on > 0,
      hasTicket: room.open_ticket !== null,
      last: clock(measured),
      age: format.age(now - measured),
      temperature: unknown || !latest ? null : format.temperature(latest.temperature).text,
      humidity: unknown || !latest ? null : format.percent(latest.humidity),
      mould: risk && t.mould.levels[risk],
      heating: warmth,
      lights: shine,
    };
  };
  const rooms = home.rooms.map(viewOf).sort((a, b) => a.name.localeCompare(b.name, format.locale));

  const troubled = rooms.filter(({ room }) => issuesOf(room, now).length > 0);
  const [first] = troubled;
  let verdict = t.overview.allFine;
  if (lost) verdict = t.overview.notCurrent;
  else if (troubled.length > 1) verdict = t.overview.attention(troubled.length);
  else if (first) {
    const [issue] = issuesOf(first.room, now);
    if (issue) verdict = t.overview.oneIssue(first.name, t.issues[issue]);
  }

  /** "7 h 42 min left" */
  const left = (ticket: Ticket) => {
    const rest = Date.parse(ticket.due_at) - now;
    if (rest <= 0) return t.tickets.overdue;
    return own.left(Math.floor(rest / HOUR), Math.floor((rest % HOUR) / MINUTE));
  };

  return {
    ...home,
    t,
    own,
    format,
    chosen,
    rooms,
    open,
    verdict,
    clock,
    left,
    summary: lost
      ? own.lastAnswer(clock(home.asOf), format.age(now - home.asOf))
      : `${t.overview.rooms(rooms.length)}, ${t.overview.asOf(format.time(home.asOf))}`,
  };
}

export type HomeView = ReturnType<typeof useHome>;
