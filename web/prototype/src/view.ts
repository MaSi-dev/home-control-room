import type { Room, Ticket } from "../../src/api/types.ts";
import { useLanguage } from "../../src/i18n/index.ts";
import {
  heatingStatusOf,
  issuesOf,
  isTooHumid,
  lightStatusOf,
  roomName,
  statusOf,
} from "../../src/lib/rooms.ts";
import { useStore } from "../../src/lib/store.ts";
import { demo, homeAt } from "./demo.ts";
import { texts } from "./texts.ts";

export interface RoomView {
  room: Room;
  name: string;
  humid: boolean;
  /** No fresh reading. This must never look like good air. */
  unknown: boolean;
  lit: boolean;
  ticket: Ticket | null;
}

/** Everything that both directions show, from the same rules as the real app. */
export function useHome() {
  const { t, format, language } = useLanguage();
  const chosen = useStore(demo);
  const home = homeAt(chosen);
  const { now, lost } = home;
  const own = texts[language];

  const rooms: RoomView[] = home.rooms
    .map((room) => ({
      room,
      name: roomName(room.name, t.roomNames),
      humid: !lost && isTooHumid(room, now),
      unknown: lost || statusOf(room, now) !== "ok",
      lit: !lost && room.lights.some((light) => light.on && lightStatusOf(light, now) === "ok"),
      ticket: home.ticket?.room.id === room.id ? home.ticket : null,
    }))
    .sort((a, b) => a.name.localeCompare(b.name, format.locale));

  const troubled = rooms.filter(({ room }) => issuesOf(room, now).length > 0);
  const first = troubled[0];
  let verdict = t.overview.allFine;
  if (lost) verdict = t.overview.notCurrent;
  else if (troubled.length > 1) verdict = t.overview.attention(troubled.length);
  else if (first) {
    const [issue] = issuesOf(first.room, now);
    if (issue) verdict = t.overview.oneIssue(first.name, t.issues[issue]);
  }

  const humid = rooms.filter((one) => one.humid).length;
  const unknown = rooms.filter((one) => one.unknown).length;
  let air = own.clear;
  if (lost) air = own.sketch;
  else if (humid > 0) air = own.mist(humid);
  else if (unknown > 0) air = own.unknown(unknown);

  const heatings = home.rooms.filter((room) => heatingStatusOf(room, now) !== null);
  const open = heatings.filter((room) => (room.heating?.valve_position ?? 0) > 0).length;
  const lights = home.rooms.flatMap((room) => room.lights);
  const on = lights.filter((light) => light.on).length;
  const away = lights.filter((light) => !light.reachable).length;

  return {
    ...home,
    t,
    own,
    format,
    time: chosen.time,
    rooms,
    verdict,
    air,
    summary: `${t.overview.rooms(rooms.length)}, ${t.overview.asOf(format.time(home.asOf))}`,
    heating: {
      reports: own.thermostats(heatings.length),
      valves: open > 0 ? own.valves(open) : own.valvesClosed,
    },
    lights: {
      on: on > 0 ? own.lightsOn(on) : own.lightsOff,
      away: away > 0 ? own.unreachable(away) : null,
    },
  };
}

export type HomeView = ReturnType<typeof useHome>;
