import type {
  HeatingStatus,
  Light,
  LightStatus,
  MouldRisk,
  Reading,
  Room,
  RoomStatus,
} from "../api/types.ts";
import type { Dictionary } from "../i18n/en.ts";

/** Below this, the battery should be changed soon. */
export const LOW_BATTERY = 15;

/**
 * Known names like `living_room` are translated, also with a number behind them. Others are
 * shown readable: `wine_cellar` becomes "Wine cellar".
 */
export function roomName(name: string, known: Dictionary["roomNames"]): string {
  const words = name
    .trim()
    .replace(/[\s_-]+/g, " ")
    .trim();
  const [, base = words, number = ""] = /^(.*?)( \d+)?$/.exec(words) ?? [];
  const key = base.toLowerCase().replace(/['’]/g, "").replaceAll(" ", "_");
  const translated = Object.hasOwn(known, key) ? known[key as keyof typeof known] : undefined;
  if (translated) return translated + number;
  return words.charAt(0).toLocaleUpperCase() + words.slice(1);
}

export type Issue = "suspicious" | "no_data" | "silent" | "too_humid" | "ticket" | "low_battery";

/** Like in the contract: from this age on, a reading says nothing about now. */
const SILENT_AFTER = 10 * 60_000;

/** `now` is always the time of the server. */
export function isFresh(reading: Pick<Reading, "measured_at"> | null, now: number): boolean {
  return reading !== null && now - Date.parse(reading.measured_at) < SILENT_AFTER;
}

/** A reading can become too old between two answers of the server. */
export function statusOf(room: Room, now: number): RoomStatus {
  return room.status === "ok" && !isFresh(room.latest, now) ? "silent" : room.status;
}

/** Null: this room has no thermostat that we know. */
export function heatingStatusOf({ heating }: Room, now: number): HeatingStatus | null {
  if (!heating) return null;
  return heating.status === "ok" && !isFresh(heating, now) ? "silent" : heating.status;
}

/** There has never been a humidity sensor in this room, and this is no fault. */
export function hasOnlyHeating(room: Room): boolean {
  return room.status === "no_data" && room.heating !== null;
}

export function lightStatusOf(light: Light, now: number): LightStatus {
  return light.status === "ok" && !isFresh(light, now) ? "silent" : light.status;
}

/** The light with the newest message, if this room has nothing but lights. */
export function onlyLightOf({ status, heating, lights }: Room): Light | null {
  if (status !== "no_data" || heating !== null) return null;
  const time = (light: Light) => Date.parse(light.measured_at);
  return lights.toSorted((a, b) => time(b) - time(a))[0] ?? null;
}

/** A room without a sensor is no fault, as long as something else in it reports. */
function isMissingNothing(room: Room, now: number): boolean {
  return (
    room.status === "no_data" &&
    (heatingStatusOf(room, now) === "ok" ||
      room.lights.some((light) => lightStatusOf(light, now) === "ok"))
  );
}

/** Everything that needs attention, the most important first. */
export function issuesOf(room: Room, now: number): Issue[] {
  const issues: Issue[] = [];
  const status = statusOf(room, now);
  if (status !== "ok" && !isMissingNothing(room, now)) issues.push(status);
  if (isTooHumid(room, now)) issues.push("too_humid");
  if (room.open_ticket) issues.push("ticket");
  if (room.latest && room.latest.battery <= LOW_BATTERY) issues.push("low_battery");
  return issues;
}

/**
 * Only with a fresh value, and not only for a silent sensor: a suspicious one can also have a
 * `latest` that is hours old.
 */
export function isTooHumid({ latest, limits }: Room, now: number): boolean {
  return latest !== null && isFresh(latest, now) && latest.humidity > limits.open_above;
}

/** The estimate of the server, only while the readings behind it still say something about now. */
export function mouldRiskOf(room: Room, now: number): MouldRisk | null {
  return statusOf(room, now) === "ok" ? room.climate.mould_risk : null;
}

export type Signal = "good" | "medium" | "weak";

/** Rough steps for the signal strength of Bluetooth, in dBm. */
export function signalOf(rssi: number): Signal {
  if (rssi >= -70) return "good";
  return rssi >= -85 ? "medium" : "weak";
}
