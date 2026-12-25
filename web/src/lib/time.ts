import type { HistoryRange } from "../api/types.ts";

/**
 * Time axes in local time. The days are made with `new Date(year, month, day)` and never by
 * adding 24 hours, because a day has 23 or 25 hours when the clocks change.
 */

export type TickKind = "time" | "day" | "date";

export interface Tick {
  /** The place of the grid line. */
  at: number;
  /** The place of the label. The name of a day stands in the middle of the day. */
  labelAt: number;
  kind: TickKind;
}

/** All local midnights after `from` and up to `to`. */
export function midnights(from: number, to: number): number[] {
  const start = new Date(from);
  const result: number[] = [];
  for (let day = 0; ; day++) {
    const at = new Date(start.getFullYear(), start.getMonth(), start.getDate() + day).getTime();
    if (at > to) return result;
    if (at >= from) result.push(at);
  }
}

/** Every `step` hours of the local clock: 0, 6, 12 and 18 o'clock for 6 hours. */
export function clockTimes(from: number, to: number, step: number): number[] {
  const start = new Date(from);
  const result: number[] = [];
  for (let hour = 0; ; hour += step) {
    const at = new Date(
      start.getFullYear(),
      start.getMonth(),
      start.getDate(),
      hour, // values over 23 are in the next days
    ).getTime();
    if (at > to) return result;
    if (at >= from) result.push(at);
  }
}

/** `space` is the number of labels that fit side by side. */
export function timeTicks(range: HistoryRange, from: number, to: number, space: number): Tick[] {
  if (range === "24h") {
    const step = [2, 3, 4, 6, 12].find((hours) => 24 / hours <= space) ?? 12;
    return clockTimes(from, to, step).map((at) => ({
      at,
      labelAt: at,
      kind: isMidnight(at) ? "day" : "time",
    }));
  }
  const days = midnights(from, to);
  if (range === "7d") {
    return days.map((at, index) => ({
      at,
      labelAt: (at + (days[index + 1] ?? nextMidnight(at))) / 2,
      kind: "day",
    }));
  }
  const step = [1, 2, 3, 5, 7, 10, 15].find((count) => days.length / count <= space) ?? 15;
  return days
    .filter((_, index) => index % step === 0)
    .map((at) => ({ at, labelAt: at, kind: "date" }));
}

export function isMidnight(at: number): boolean {
  const date = new Date(at);
  return date.getHours() === 0 && date.getMinutes() === 0;
}

function nextMidnight(at: number): number {
  const date = new Date(at);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1).getTime();
}

/** The start of the local hour, for hours that exist twice also with a different result. */
export function startOfHour(at: number): number {
  const date = new Date(at);
  // Not with `setMinutes(0)`: this could jump to the other one of two equal hours.
  return at - (date.getMinutes() * 60 + date.getSeconds()) * 1000 - date.getMilliseconds();
}

export function startOfDay(at: number): number {
  const date = new Date(at);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}
