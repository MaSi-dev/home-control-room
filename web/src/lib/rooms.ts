import type { Room } from "../api/types.ts";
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

export type Issue = "suspicious" | "no_data" | "silent" | "too_humid" | "low_battery";

/** Everything that needs a look, the most important first. */
export function issuesOf(room: Room): Issue[] {
  const issues: Issue[] = [];
  if (room.status !== "ok") issues.push(room.status);
  if (isTooHumid(room)) issues.push("too_humid");
  if (room.latest && room.latest.battery <= LOW_BATTERY) issues.push("low_battery");
  return issues;
}

/** Only with a fresh value: nobody knows how humid the room of a silent sensor is now. */
export function isTooHumid(room: Room): boolean {
  if (!room.latest || room.status === "silent" || room.status === "no_data") return false;
  return room.latest.humidity > room.limits.open_above;
}

export type Signal = "good" | "medium" | "weak";

/** Rough steps for the signal strength of Bluetooth, in dBm. */
export function signalOf(rssi: number): Signal {
  if (rssi >= -70) return "good";
  return rssi >= -85 ? "medium" : "weak";
}
