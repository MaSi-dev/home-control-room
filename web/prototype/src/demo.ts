import type { Climate, Heating, Light, Room, Ticket } from "../../src/api/types.ts";
import { type Language, language } from "../../src/lib/settings.ts";
import { createStore } from "../../src/lib/store.ts";

/** What the demo bar can choose. Everything on the pages follows from this and from the rooms. */
export const CHOICES = {
  design: ["house", "ridges"],
  time: ["morning", "midday", "sunset", "night"],
  air: ["fine", "humid", "silent", "lost"],
  lang: ["en", "de"],
} as const;

export type Design = (typeof CHOICES.design)[number];
export type DayTime = (typeof CHOICES.time)[number];
export type Air = (typeof CHOICES.air)[number];

export interface Demo {
  design: Design;
  time: DayTime;
  air: Air;
  lang: Language;
}

function fromAddress(): Demo {
  const query = new URLSearchParams(location.search);
  const pick = <Value extends string>(name: string, values: readonly Value[]): Value =>
    values.find((one) => one === query.get(name)) ?? (values[0] as Value);
  return {
    design: pick("design", CHOICES.design),
    time: pick("time", CHOICES.time),
    air: pick("air", CHOICES.air),
    lang: pick("lang", CHOICES.lang),
  };
}

/** `?bar=off` hides the demo bar, for the screenshots. */
export const showsBar = new URLSearchParams(location.search).get("bar") !== "off";
export const demo = createStore<Demo>(fromAddress());

export function choose(change: Partial<Demo>) {
  demo.set({ ...demo.get(), ...change });
  const { design, time, air, lang } = demo.get();
  history.replaceState(null, "", `?${new URLSearchParams({ design, time, air, lang })}`);
  apply();
}

/** The colours follow the time of day, so CSS has to know it. */
export function apply() {
  const { design, time, air, lang } = demo.get();
  Object.assign(document.documentElement.dataset, { design, time, air });
  document.documentElement.lang = lang;
  language.set(lang);
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;

/** An invented day in June. Invented readings use the years from 2029 to 2039. */
const CLOCK: Record<DayTime, [number, number]> = {
  morning: [7, 10],
  midday: [12, 40],
  sunset: [21, 15],
  night: [23, 5],
};

export interface Home {
  now: number;
  /** When the server answered for the last time. */
  asOf: number;
  /** Nobody knows how the home is now. */
  lost: boolean;
  rooms: Room[];
  ticket: Ticket | null;
}

const iso = (time: number) => new Date(time).toISOString();
const LIMITS = { open_above: 65, close_below: 60, minutes: 30 };

const CLIMATE: Climate = {
  dew_point: 10.8,
  absolute_humidity: 9.6,
  known_hours: 24,
  damp_hours: 0,
  surface_humidity: 62,
  mould_risk: "low",
};

interface Invented {
  id: number;
  name: string;
  temperature: number;
  humidity: number;
  battery: number;
  heating?: [temperature: number, target: number, valve: number];
  lights?: Record<string, Partial<Record<DayTime, number>> | null>;
}

const ROOMS: Invented[] = [
  {
    id: 1,
    name: "living_room",
    temperature: 21.4,
    humidity: 46,
    battery: 92,
    heating: [21.8, 21, 0],
    lights: { "Reading lamp": { sunset: 40, night: 40 }, Shelf: null },
  },
  { id: 2, name: "bedroom", temperature: 18.7, humidity: 51, battery: 77, heating: [18.9, 18, 0] },
  {
    id: 3,
    name: "bathroom",
    temperature: 22.8,
    humidity: 57,
    battery: 88,
    heating: [23.1, 23, 15],
    lights: { Mirror: { morning: 100 } },
  },
  { id: 4, name: "hallway", temperature: 19.9, humidity: 48, battery: 64 },
  {
    id: 5,
    name: "kitchen",
    temperature: 21.9,
    humidity: 53,
    battery: 81,
    lights: { Worktop: { morning: 80, sunset: 80, night: 30 } },
  },
  { id: 6, name: "utility_room", temperature: 19.2, humidity: 55, battery: 70 },
];

/** The home as the server would describe it at this time. */
export function homeAt({ time, air }: Demo): Home {
  const [hour, minute] = CLOCK[time];
  const now = new Date(2030, 5, 15, hour, minute, 20).getTime();
  const lost = air === "lost";
  const asOf = lost ? now - 47 * MINUTE : now;
  const measured = iso(asOf - 20_000);

  const rooms = ROOMS.map((one): Room => {
    const humid = air === "humid" && one.id === 3;
    const silent = air === "silent" && one.id === 4;
    const heating: Heating | null = one.heating
      ? {
          measured_at: measured,
          temperature: one.heating[0],
          target_temperature: one.heating[1],
          valve_position: one.heating[2],
          status: "ok",
        }
      : null;
    const lights = Object.entries(one.lights ?? {}).map(([name, levels]): Light => {
      const brightness = levels?.[time] ?? null;
      const reachable = levels !== null;
      const on = reachable ? brightness !== null : null;
      return { name, measured_at: measured, reachable, on, brightness, status: "ok" };
    });
    return {
      id: one.id,
      name: one.name,
      status: silent ? "silent" : "ok",
      had_sensor: true,
      latest: {
        measured_at: silent ? iso(now - 3.2 * HOUR) : measured,
        temperature: humid ? 24.1 : one.temperature,
        humidity: humid ? 78 : one.humidity,
        battery: one.battery,
        rssi: -68,
      },
      climate: humid
        ? { ...CLIMATE, dew_point: 20, surface_humidity: 74, damp_hours: 3, mould_risk: "medium" }
        : CLIMATE,
      heating,
      lights,
      limits: LIMITS,
      open_ticket: humid ? { id: 57, number: "INC-000057" } : null,
    };
  });

  const opened = now - 18 * MINUTE;
  const ticket: Ticket | null =
    air === "humid"
      ? {
          id: 57,
          number: "INC-000057",
          kind: "humidity",
          room: { id: 3, name: "bathroom" },
          status: "new",
          priority: "high",
          assignee: null,
          opened_at: iso(opened),
          due_at: iso(opened + 8 * HOUR),
          overdue: false,
          reopened_at: null,
          closed_at: null,
          version: 1,
          details: { ...LIMITS, highest_humidity: 81 },
        }
      : null;
  return { now, asOf, lost, rooms, ticket };
}
