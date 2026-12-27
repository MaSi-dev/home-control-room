import { climateOf } from "../../mock/simulation.ts";
import type {
  Heating,
  History,
  HistoryPoint,
  HistoryRange,
  Light,
  Room,
  TicketWithHistory,
} from "../../src/api/types.ts";
import { type Language, language } from "../../src/lib/settings.ts";
import { createStore } from "../../src/lib/store.ts";

/** What the demo bar can choose. Everything on the pages follows from this and from the rooms. */
export const CHOICES = {
  time: ["morning", "midday", "sunset", "night"],
  air: ["fine", "humid", "silent", "lost"],
  rooms: ["three", "six"],
  lang: ["en", "de"],
} as const;

export type DayTime = (typeof CHOICES.time)[number];
export type Air = (typeof CHOICES.air)[number];
export type RoomCount = (typeof CHOICES.rooms)[number];

export interface Demo {
  time: DayTime;
  air: Air;
  rooms: RoomCount;
  lang: Language;
}

function fromAddress(): Demo {
  const query = new URLSearchParams(location.search);
  const pick = <Value extends string>(name: string, values: readonly Value[]): Value =>
    values.find((one) => one === query.get(name)) ?? (values[0] as Value);
  return {
    time: pick("time", CHOICES.time),
    air: pick("air", CHOICES.air),
    rooms: pick("rooms", CHOICES.rooms),
    lang: pick("lang", CHOICES.lang),
  };
}

/** `?bar=off` hides the demo bar, for the screenshots. */
export const showsBar = new URLSearchParams(location.search).get("bar") !== "off";
export const demo = createStore<Demo>(fromAddress());

export function choose(change: Partial<Demo>) {
  demo.set({ ...demo.get(), ...change });
  const { time, air, rooms, lang } = demo.get();
  const query = new URLSearchParams({ time, air, rooms, lang });
  history.replaceState(null, "", `?${query}${location.hash}`);
  apply();
}

/** The colours follow the time of day, so CSS has to know it. */
export function apply() {
  const { time, air, lang } = demo.get();
  Object.assign(document.documentElement.dataset, { time, air });
  document.documentElement.lang = lang;
  language.set(lang);
}

export const MINUTE = 60_000;
export const HOUR = 60 * MINUTE;
export const DAY = 24 * HOUR;

/** An invented day in June. Invented readings use the years from 2029 to 2039. */
const CLOCK: Record<DayTime, [number, number]> = {
  morning: [7, 10],
  midday: [12, 40],
  sunset: [21, 15],
  night: [23, 5],
};

export function nowAt(time: DayTime): number {
  const [hour, minute] = CLOCK[time];
  return new Date(2030, 5, 15, hour, minute, 20).getTime();
}

export const iso = (time: number) => new Date(time).toISOString();
export const LIMITS = { open_above: 65, close_below: 60, minutes: 30 };

interface Invented {
  id: number;
  name: string;
  temperature: number;
  humidity: number;
  battery: number;
  heating?: [temperature: number, target: number, valve: number];
  /** Null: not reachable. People choose the names, so they are in their language. */
  lights?: { en: string; de: string; on: Partial<Record<DayTime, number>> | null }[];
  /** Hours of the day. */
  showers?: number[];
}

/** All rooms and readings are invented. */
const ROOMS: Invented[] = [
  {
    id: 1,
    name: "living_room",
    temperature: 21.4,
    humidity: 46,
    battery: 92,
    heating: [21.8, 21, 0],
    lights: [
      { en: "Reading lamp", de: "Leselampe", on: { sunset: 40, night: 40 } },
      { en: "Shelf", de: "Regal", on: null },
    ],
  },
  { id: 2, name: "bedroom", temperature: 18.7, humidity: 51, battery: 77, heating: [18.9, 18, 0] },
  {
    id: 3,
    name: "bathroom",
    temperature: 22.8,
    humidity: 47,
    battery: 88,
    heating: [23.1, 23, 15],
    lights: [{ en: "Mirror", de: "Spiegel", on: { morning: 100 } }],
    showers: [6.4, 19.5],
  },
  { id: 4, name: "hallway", temperature: 19.9, humidity: 48, battery: 64 },
  {
    id: 5,
    name: "kitchen",
    temperature: 21.9,
    humidity: 53,
    battery: 81,
    lights: [{ en: "Worktop", de: "Arbeitsplatte", on: { morning: 80, sunset: 80, night: 30 } }],
  },
  { id: 6, name: "utility_room", temperature: 19.2, humidity: 55, battery: 70 },
];

/** In the state "humid", the air in the bathroom gets humid this long before now. */
const STEAM = 31 * MINUTE;
export const HUMID_ROOM = 3;
const SILENT_ROOM = 2;

/** When this room was measured for the last time. */
function lastReading(id: number, { time, air }: Demo): number {
  const now = nowAt(time);
  if (air === "lost") return now - 47 * MINUTE;
  if (air === "silent" && id === SILENT_ROOM) return now - 3.2 * HOUR;
  return now - 20_000;
}

/** Between -1 and 1, moves slowly, and is the same every time. */
function drift(time: number, period: number, seed: number): number {
  const noise = (index: number) => {
    const value = Math.sin((index % 9973) * 127.1 + seed * 311.7) * 43758.5453;
    return (value - Math.floor(value)) * 2 - 1;
  };
  const index = Math.floor(time / period);
  const part = time / period - index;
  const smooth = part * part * (3 - 2 * part);
  return noise(index) + (noise(index + 1) - noise(index)) * smooth;
}

function valuesAt(room: Invented, time: number, chosen: Demo) {
  const now = nowAt(chosen.time);
  const last = lastReading(room.id, chosen);
  const steamed = chosen.air === "humid" && room.id === HUMID_ROOM;

  const wander = (at: number) => {
    const hour = (at - new Date(2030, 5, 15).getTime()) / HOUR;
    const daily = Math.sin((((hour % 24) + 24 - 9) / 24) * 2 * Math.PI);
    let humidity =
      drift(at, 3 * HOUR, room.id) * 2 + drift(at, 3 * DAY, room.id + 9) * 3 - daily * 1.5;
    let temperature = drift(at, 5 * HOUR, room.id + 20) * 0.4 + daily * 0.7;
    for (const shower of room.showers ?? []) {
      const since = (((hour - shower) % 24) + 24) % 24;
      if (steamed && now - at < 5 * HOUR) continue;
      const rise = Math.min(since / 0.2, 1) * Math.exp(-Math.max(0, since - 0.2) / 1.1);
      humidity += rise * (steamed ? 14 : 5);
      temperature += rise * 1.2;
    }
    return { temperature, humidity };
  };

  // The line ends exactly at the value that the pages show.
  const [here, end] = [wander(time), wander(last)];
  const near = Math.exp(-Math.abs(last - time) / (1.5 * HOUR));
  const base = steamed ? 54 : room.humidity;
  let humidity = base + here.humidity - end.humidity * near;
  let temperature = room.temperature + here.temperature - end.temperature * near;
  const since = time - (now - STEAM);
  if (steamed && since > 0) {
    const steam = Math.min(since / (7 * MINUTE), 1) * (27 - 3 * (since / STEAM) ** 2);
    humidity += steam;
    temperature += (steam / 27) * 1.4;
  }
  return { temperature, humidity: Math.min(humidity, 99) };
}

const round = (value: number) => Number(value.toFixed(1));

export interface Home {
  now: number;
  /** When the server answered for the last time. */
  asOf: number;
  /** The server does not answer, so nobody knows how the home is now. */
  lost: boolean;
  rooms: Room[];
}

/** The home as the server would describe it at this time. */
export function homeAt(chosen: Demo, open: readonly TicketWithHistory[]): Home {
  const { time, air, rooms, lang } = chosen;
  const now = nowAt(time);
  const lost = air === "lost";
  const asOf = lost ? now - 47 * MINUTE : now;
  const measured = iso(asOf - 20_000);

  const shown = ROOMS.slice(0, rooms === "three" ? 3 : undefined).map((one): Room => {
    const last = lastReading(one.id, chosen);
    const silent = asOf - last > 10 * MINUTE;
    const values = valuesAt(one, last, chosen);
    const latest = {
      measured_at: iso(last),
      temperature: round(values.temperature),
      humidity: Math.round(values.humidity),
      battery: one.battery,
      rssi: -68,
    };
    const heating: Heating | null = one.heating
      ? {
          measured_at: measured,
          temperature: one.heating[0],
          target_temperature: one.heating[1],
          valve_position: one.heating[2],
          status: "ok",
        }
      : null;
    const lights = (one.lights ?? []).map((light): Light => {
      const brightness = light.on?.[time] ?? null;
      const reachable = light.on !== null;
      const on = reachable ? brightness !== null : null;
      return { name: light[lang], measured_at: measured, reachable, on, brightness, status: "ok" };
    });
    // The server estimates the mould risk from the averages of the last 24 hours.
    const hours = Array.from({ length: 24 }, (_, index) =>
      valuesAt(one, last - (index + 0.5) * HOUR, chosen),
    );
    const ticket = open.find((ticket) => ticket.room.id === one.id);
    return {
      id: one.id,
      name: one.name,
      status: silent ? "silent" : "ok",
      had_sensor: true,
      latest,
      climate: climateOf(latest, silent ? null : hours),
      heating,
      lights,
      limits: LIMITS,
      open_ticket: ticket ? { id: ticket.id, number: ticket.number } : null,
    };
  });
  return { now, asOf, lost, rooms: shown };
}

const STEPS: Record<HistoryRange, { days: number; minutes: number }> = {
  "24h": { days: 1, minutes: 5 },
  "7d": { days: 7, minutes: 30 },
  "30d": { days: 30, minutes: 120 },
};

/** The time axis always ends now. Where nobody measured, the line ends too. */
export function historyOf(id: number, range: HistoryRange, chosen: Demo): History {
  const { days, minutes } = STEPS[range];
  const step = minutes * MINUTE;
  const to = (Math.floor(nowAt(chosen.time) / step) + 1) * step;
  const from = to - days * DAY;
  const room = ROOMS.find((one) => one.id === id);
  const last = lastReading(id, chosen);
  const points: HistoryPoint[] = [];
  for (let start = from; room && start <= last; start += step) {
    const values = Array.from({ length: 10 }, (_, index) =>
      valuesAt(room, Math.min(start + ((index + 0.5) * step) / 10, last), chosen),
    );
    const spread = (all: number[], width: number) => ({
      average: round(all.reduce((sum, value) => sum + value, 0) / all.length),
      min: round(Math.min(...all) - width),
      max: round(Math.max(...all) + width),
    });
    const temperature = spread(
      values.map((one) => one.temperature),
      0.1,
    );
    const humidity = spread(
      values.map((one) => one.humidity),
      0.4,
    );
    points.push({
      time: iso(start),
      temperature: temperature.average,
      temperature_min: temperature.min,
      temperature_max: temperature.max,
      humidity: humidity.average,
      humidity_min: humidity.min,
      humidity_max: humidity.max,
    });
  }
  return { range, from: iso(from), to: iso(to), step_seconds: step / 1000, points };
}
