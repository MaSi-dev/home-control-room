import type {
  History,
  HistoryPoint,
  HistoryRange,
  HumidityLimits,
  Reading,
  Room,
  RoomStatus,
} from "../src/api/types.ts";

/**
 * Invented rooms with invented readings. Each value is calculated from the time, so nothing is
 * stored, and the same time always gives the same value.
 */

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** "Now" when the mock starts. Invented readings use the years from 2029 to 2039. */
export const START = Date.UTC(2030, 5, 15, 12, 0, 30);

export interface SimulatedRoom {
  id: number;
  name: string;
  temperature: number;
  humidity: number;
  battery: number;
  rssi: number;
  /** Time without readings, in milliseconds before `START`. `to: 0` means until today. */
  gaps: { from: number; to: number }[];
  suspicious?: boolean;
  empty?: boolean;
  shower?: boolean;
  /** Only if they are different from the normal ones. */
  limits?: HumidityLimits;
}

export const LIMITS: HumidityLimits = { open_above: 65, close_below: 60, minutes: 30 };

export const ROOMS: readonly SimulatedRoom[] = [
  {
    id: 3,
    name: "bathroom",
    temperature: 22.6,
    humidity: 66,
    battery: 87,
    rssi: -71,
    gaps: [],
    shower: true,
  },
  {
    id: 2,
    name: "bedroom",
    temperature: 18.9,
    humidity: 52,
    battery: 9,
    rssi: -64,
    gaps: [
      { from: 9 * HOUR, to: 6.5 * HOUR },
      { from: 12 * DAY, to: 10.5 * DAY },
    ],
  },
  {
    id: 6,
    name: "guest_room",
    temperature: 0,
    humidity: 0,
    battery: 0,
    rssi: 0,
    gaps: [],
    empty: true,
  },
  {
    id: 4,
    name: "hallway",
    temperature: 19.8,
    humidity: 47,
    battery: 64,
    rssi: -88,
    gaps: [{ from: 3.2 * HOUR, to: 0 }],
  },
  { id: 5, name: "kitchen", temperature: 21.7, humidity: 54, battery: 78, rssi: -58, gaps: [] },
  {
    id: 1,
    name: "living_room",
    temperature: 21.5,
    humidity: 45,
    battery: 92,
    rssi: -66,
    gaps: [{ from: 3 * DAY, to: 2.8 * DAY }],
  },
  {
    id: 7,
    name: "wine_cellar",
    temperature: 13.2,
    humidity: 58,
    battery: 71,
    rssi: -79,
    gaps: [],
    suspicious: true,
  },
];

const STEPS: Record<HistoryRange, { days: number; seconds: number }> = {
  "24h": { days: 1, seconds: 300 },
  "7d": { days: 7, seconds: 1800 },
  "30d": { days: 30, seconds: 7200 },
};

export function isRange(value: string | null): value is HistoryRange {
  return value !== null && Object.hasOwn(STEPS, value);
}

/** Between -1 and 1, looks random but is always the same for the same number. */
function noise(seed: number): number {
  const value = Math.sin(seed * 127.1 + 311.7) * 43758.5453;
  return (value - Math.floor(value)) * 2 - 1;
}

/** Like `noise`, but it moves slowly from one value to the next. */
function drift(time: number, period: number, seed: number): number {
  const position = time / period;
  const index = Math.floor(position);
  const part = position - index;
  const smooth = part * part * (3 - 2 * part);
  const a = noise((index % 9973) + seed * 57);
  const b = noise(((index + 1) % 9973) + seed * 57);
  return a + (b - a) * smooth;
}

const round = (value: number, digits = 1) => Number(value.toFixed(digits));

function valuesAt(room: SimulatedRoom, time: number): { temperature: number; humidity: number } {
  const hour = (time % DAY) / HOUR;
  const daily = Math.sin(((hour - 9) / 24) * 2 * Math.PI); // warmest at 15 o'clock UTC
  let temperature =
    room.temperature +
    daily * 0.9 +
    drift(time, 5 * HOUR, room.id) * 0.5 +
    drift(time, 4 * DAY, room.id + 20) * 0.9;
  let humidity =
    room.humidity -
    daily * 2.5 +
    drift(time, 3 * HOUR, room.id + 40) * 2.5 +
    drift(time, 3 * DAY, room.id + 60) * 4;
  if (room.shower) {
    // A shower in the morning and one before noon: it rises fast and falls slowly.
    for (const start of [5.2, 11.4]) {
      const since = hour - start;
      if (since > 0) {
        const rise = Math.min(since / 0.25, 1) * Math.exp(-Math.max(0, since - 0.25) / 1.4);
        humidity += rise * 17;
        temperature += rise * 1.6;
      }
    }
  }
  // Someone opens a window for some minutes: about every third hour, never at the same minute.
  const period = Math.floor(time / (3 * HOUR));
  const opened = (time % (3 * HOUR)) / MINUTE - 60 - noise(period + room.id * 31) * 55;
  if (noise(period + room.id * 17) > -0.2 && opened > 0) {
    const open = Math.min(opened / 6, 1) * Math.exp(-Math.max(0, opened - 6) / 14);
    temperature -= open * 1.3;
    humidity -= open * 5;
  }
  temperature += noise(time / 1000 + room.id) * 0.08;
  humidity += noise(time / 1000 + room.id + 0.5) * 0.5;
  return { temperature, humidity: Math.min(99, humidity) };
}

/** The gaps move with the fixed start time, not with the running clock. */
function hasReading(room: SimulatedRoom, time: number): boolean {
  if (room.empty) return false;
  return !room.gaps.some(
    (gap) => time > START - gap.from && (gap.to === 0 || time < START - gap.to),
  );
}

function latestReading(room: SimulatedRoom, now: number): Reading | null {
  let time = Math.floor(now / MINUTE) * MINUTE;
  const oldest = time - 40 * DAY;
  while (time > oldest && !hasReading(room, time)) time -= MINUTE;
  if (time <= oldest) return null;
  const { temperature, humidity } = valuesAt(room, time);
  return {
    measured_at: iso(time),
    temperature: round(temperature),
    humidity: round(humidity),
    battery: room.battery,
    rssi: room.rssi,
  };
}

function statusOf(room: SimulatedRoom, latest: Reading | null, now: number): RoomStatus {
  if (room.suspicious) return "suspicious";
  if (!latest) return "no_data";
  return now - Date.parse(latest.measured_at) >= 10 * MINUTE ? "silent" : "ok";
}

export function iso(time: number): string {
  return new Date(time).toISOString().replace(/\.\d+Z$/, "Z");
}

export function simulatedRooms(rooms: readonly SimulatedRoom[], now: number): Room[] {
  return rooms.map((room) => {
    const latest = latestReading(room, now);
    return {
      id: room.id,
      name: room.name,
      status: statusOf(room, latest, now),
      latest,
      limits: room.limits ?? LIMITS,
      open_ticket: null,
    };
  });
}

export function simulatedHistory(room: SimulatedRoom, range: HistoryRange, now: number): History {
  const { days, seconds } = STEPS[range];
  const step = seconds * 1000;
  // Full steps in UTC, and the last one is the step that is running now.
  const to = (Math.floor(now / step) + 1) * step;
  const from = to - days * DAY;
  const points: HistoryPoint[] = [];
  for (let start = from; start < to; start += step) {
    const values = [];
    for (let time = start; time < start + step && time <= now; time += MINUTE) {
      if (hasReading(room, time)) values.push(valuesAt(room, time));
    }
    if (values.length === 0) continue;
    const temperature = spread(values.map((value) => value.temperature));
    const humidity = spread(values.map((value) => value.humidity));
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
  return { range, from: iso(from), to: iso(to), step_seconds: seconds, points };
}

function spread(values: number[]) {
  const sum = values.reduce((total, value) => total + value, 0);
  return {
    average: round(sum / values.length),
    min: round(Math.min(...values)),
    max: round(Math.max(...values)),
  };
}
