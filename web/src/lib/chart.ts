import type { History, HistoryPoint } from "../api/types.ts";
import { startOfDay, startOfHour } from "./time.ts";

/** The geometry of the charts. No drawing here, so everything can be tested with numbers. */

export type Quantity = "temperature" | "humidity";

export interface Sample {
  /** The number of the step since the start of the range. */
  slot: number;
  average: number;
  min: number;
  max: number;
}

export interface Timeline {
  from: number;
  to: number;
  /** Milliseconds */
  step: number;
  slots: number;
}

export function timeline(history: History): Timeline {
  const from = Date.parse(history.from);
  const to = Date.parse(history.to);
  const step = history.step_seconds * 1000;
  return { from, to, step, slots: Math.max(1, Math.ceil((to - from) / step)) };
}

export function slotStart(line: Timeline, slot: number): number {
  return line.from + slot * line.step;
}

export function samples(history: History, quantity: Quantity): Sample[] {
  const line = timeline(history);
  return history.points
    .map((point) => ({
      slot: Math.round((Date.parse(point.time) - line.from) / line.step),
      average: point[quantity],
      min: point[`${quantity}_min`],
      max: point[`${quantity}_max`],
    }))
    .filter((sample) => sample.slot >= 0 && sample.slot < line.slots)
    .sort((a, b) => a.slot - b.slot);
}

/** Cuts the samples where a step is missing, so that no line crosses a gap. */
export function segments(all: readonly Sample[]): Sample[][] {
  const result: Sample[][] = [];
  let previous: Sample | undefined;
  for (const sample of all) {
    if (previous && sample.slot === previous.slot + 1) result.at(-1)?.push(sample);
    else result.push([sample]);
    previous = sample;
  }
  return result;
}

export interface Scale {
  min: number;
  max: number;
  ticks: number[];
}

interface ScaleRules {
  /** A quiet day must look quiet: small changes are not blown up to the full height. */
  minSpan: number;
  /** Values that must be visible, for example the limits. */
  include?: readonly number[];
  floor?: number;
  ceiling?: number;
}

const TICK_STEPS = [0.5, 1, 2, 5, 10, 20, 25, 50];

export function valueScale(all: readonly Sample[], rules: ScaleRules): Scale {
  const floor = rules.floor ?? Number.NEGATIVE_INFINITY;
  const ceiling = rules.ceiling ?? Number.POSITIVE_INFINITY;
  const include = rules.include ?? [];
  let low = Math.min(...all.map((sample) => sample.min), ...include);
  let high = Math.max(...all.map((sample) => sample.max), ...include);
  if (!Number.isFinite(low)) [low, high] = [0, 0];
  const missing = rules.minSpan - (high - low);
  if (missing > 0) {
    low -= missing / 2;
    high += missing / 2;
  }
  low = Math.max(low, floor);
  high = Math.min(high, ceiling);
  const step = TICK_STEPS.find((size) => (high - low) / size <= 5) ?? 100;
  const min = Math.max(Math.floor(low / step) * step, floor);
  const max = Math.min(Math.ceil(high / step) * step, ceiling);
  const ticks: number[] = [];
  for (let tick = Math.ceil(min / step); tick * step <= max; tick++) ticks.push(tick * step);
  return { min, max, ticks };
}

export type Place = (value: number) => number;

/** A straight line from the values `from..to` to the pixels `start..end`. */
export function place(from: number, to: number, start: number, end: number): Place {
  return (value) => start + ((value - from) / (to - from)) * (end - start);
}

const px = (value: number) => Math.round(value * 10) / 10;

export function linePath(segment: readonly Sample[], x: Place, y: Place): string {
  return segment
    .map(({ slot, average }, index) => `${index ? "L" : "M"}${px(x(slot))} ${px(y(average))}`)
    .join("");
}

/** The area between the lowest and the highest value: along the top and back along the bottom. */
export function bandPath(segment: readonly Sample[], x: Place, y: Place): string {
  const top = segment.map(({ slot, max }) => `${px(x(slot))} ${px(y(max))}`);
  const bottom = segment.map(({ slot, min }) => `${px(x(slot))} ${px(y(min))}`).reverse();
  return `M${[...top, ...bottom].join("L")}Z`;
}

/** The side of the chart where a label at this height is farther away from the data. */
export function quietSide(
  all: readonly Sample[],
  slots: number,
  value: number,
  /** The part of the width that the label needs. */
  part: number,
): "start" | "end" {
  const distance = (from: number, to: number) =>
    Math.min(
      ...all
        .filter(({ slot }) => slot >= from && slot <= to)
        .map(({ min, max }) => Math.max(min - value, value - max, 0)),
    );
  return distance(slots * (1 - part), slots) > distance(0, slots * part) ? "end" : "start";
}

/** The next step with a reading in this direction, or the same one at the end. */
export function moveSlot(
  all: readonly Sample[],
  slot: number,
  direction: 1 | -1,
  distance = 1,
): number {
  const target = slot + direction * distance;
  const candidates = all.filter((sample) =>
    direction > 0 ? sample.slot > slot : sample.slot < slot,
  );
  const found =
    direction > 0
      ? (candidates.find((sample) => sample.slot >= target) ?? candidates.at(-1))
      : (candidates.findLast((sample) => sample.slot <= target) ?? candidates[0]);
  return found?.slot ?? slot;
}

export interface Summary {
  average: number;
  min: number;
  max: number;
}

export function summary(all: readonly Omit<Sample, "slot">[]): Summary | null {
  if (all.length === 0) return null;
  return {
    average: all.reduce((sum, sample) => sum + sample.average, 0) / all.length,
    min: Math.min(...all.map((sample) => sample.min)),
    max: Math.max(...all.map((sample) => sample.max)),
  };
}

export interface TableRow {
  /** The start of the local hour or day. */
  start: number;
  temperature: Summary;
  humidity: Summary;
}

/** The chart as a table: a row for each hour of a day, or for each day of a longer time. */
export function tableRows(history: History): TableRow[] {
  const startOf = history.range === "24h" ? startOfHour : startOfDay;
  const groups = new Map<number, HistoryPoint[]>();
  for (const point of history.points) {
    const start = startOf(Date.parse(point.time));
    const group = groups.get(start);
    if (group) group.push(point);
    else groups.set(start, [point]);
  }
  return [...groups]
    .sort(([a], [b]) => b - a)
    .map(([start, points]) => ({
      start,
      temperature: summaryOf(points, "temperature"),
      humidity: summaryOf(points, "humidity"),
    }));
}

function summaryOf(points: readonly HistoryPoint[], quantity: Quantity): Summary {
  const all = points.map((point) => ({
    average: point[quantity],
    min: point[`${quantity}_min`],
    max: point[`${quantity}_max`],
  }));
  return summary(all) as Summary; // a group always has a point
}
