import { afterEach, describe, expect, it } from "vitest";
import type { History, HistoryPoint, HistoryRange } from "../../src/api/types.ts";
import {
  bandPath,
  linePath,
  moveSlot,
  place,
  quietSide,
  type Sample,
  samples,
  segments,
  summary,
  tableRows,
  timeline,
  valueScale,
} from "../../src/lib/chart.ts";

afterEach(() => {
  process.env.TZ = "UTC";
});

const sample = (slot: number, average = 20, spread = 1): Sample => ({
  slot,
  average,
  min: average - spread,
  max: average + spread,
});

function history(range: HistoryRange, from: string, seconds: number, slots: number[]): History {
  const start = Date.parse(from);
  const days = { "24h": 1, "7d": 7, "30d": 30 }[range];
  return {
    range,
    from,
    to: new Date(start + days * 86_400_000).toISOString(),
    step_seconds: seconds,
    points: slots.map(
      (slot): HistoryPoint => ({
        time: new Date(start + slot * seconds * 1000).toISOString(),
        temperature: 20 + slot,
        temperature_min: 19 + slot,
        temperature_max: 21 + slot,
        humidity: 50,
        humidity_min: 45,
        humidity_max: 55,
      }),
    ),
  };
}

describe("samples", () => {
  it.each([
    ["24h", 300, 288],
    ["7d", 1800, 336],
    ["30d", 7200, 360],
  ] as const)("%s has the steps of the contract", (range, seconds, slots) => {
    const data = history(range, "2030-06-14T12:00:00Z", seconds, [0, 5]);
    expect(timeline(data).slots).toBe(slots);
    expect(samples(data, "temperature").map((one) => one.slot)).toEqual([0, 5]);
  });

  it("ignores points outside of the range and sorts the others", () => {
    const data = history("24h", "2030-06-14T12:00:00Z", 300, [7, 3, -1, 288]);
    expect(samples(data, "humidity").map((one) => one.slot)).toEqual([3, 7]);
  });
});

describe("gaps", () => {
  it("cut the line where a step is missing", () => {
    const parts = segments([1, 2, 3, 5, 8, 9].map((slot) => sample(slot)));
    expect(parts.map((part) => part.map((one) => one.slot))).toEqual([[1, 2, 3], [5], [8, 9]]);
  });

  it("does not need any data", () => {
    expect(segments([])).toEqual([]);
    expect(summary([])).toBeNull();
  });
});

describe("paths", () => {
  const same = (value: number) => value;

  it("draws the line through the averages", () => {
    expect(linePath([sample(0, 10), sample(1, 12.34)], same, same)).toBe("M0 10L1 12.3");
  });

  it("draws the band along the top and back along the bottom", () => {
    expect(bandPath([sample(0, 10), sample(1, 12)], same, same)).toBe("M0 11L1 13L1 11L0 9Z");
  });

  it("places values, also upside down like on a screen", () => {
    const y = place(10, 20, 100, 0);
    expect([y(10), y(15), y(20)]).toEqual([100, 50, 0]);
  });
});

describe("valueScale", () => {
  it("does not blow up a quiet day", () => {
    const scale = valueScale([sample(0, 21, 0.1)], { minSpan: 4 });
    expect(scale.max - scale.min).toBeGreaterThanOrEqual(4);
    expect(scale.min).toBeLessThan(20.9);
  });

  it("contains all values and has round ticks inside", () => {
    const scale = valueScale([sample(0, -3.3), sample(1, 27.8)], { minSpan: 4 });
    expect(scale.min).toBeLessThanOrEqual(-4.3);
    expect(scale.max).toBeGreaterThanOrEqual(28.8);
    expect(scale.ticks).toEqual([-10, 0, 10, 20, 30]);
  });

  it("shows the limits, even if the values are far away", () => {
    const scale = valueScale([sample(0, 40)], { minSpan: 20, include: [65, 60], ceiling: 100 });
    expect(scale.max).toBeGreaterThanOrEqual(65);
  });

  it("never goes over 100 % or under 0 %", () => {
    const rules = { minSpan: 20, floor: 0, ceiling: 100 };
    expect(valueScale([sample(0, 98)], rules).max).toBe(100);
    expect(valueScale([sample(0, 2)], rules).min).toBe(0);
  });

  it("works without values", () => {
    const scale = valueScale([], { minSpan: 4 });
    expect(scale.ticks.length).toBeGreaterThan(1);
  });
});

describe("quietSide", () => {
  it("puts the label where the data is not", () => {
    const rising = Array.from({ length: 10 }, (_, slot) => sample(slot, 50 + slot * 2));
    expect(quietSide(rising, 10, 66, 0.4)).toBe("start");
    expect(quietSide(rising, 10, 51, 0.4)).toBe("end");
  });
});

describe("moveSlot", () => {
  const all = [2, 3, 7, 8].map((slot) => sample(slot));

  it("jumps over gaps", () => {
    expect(moveSlot(all, 3, 1)).toBe(7);
    expect(moveSlot(all, 7, -1)).toBe(3);
  });

  it("stays at the ends", () => {
    expect(moveSlot(all, 8, 1)).toBe(8);
    expect(moveSlot(all, 2, -1)).toBe(2);
    expect(moveSlot(all, 3, 1, 50)).toBe(8);
    expect(moveSlot(all, 7, -1, 50)).toBe(2);
  });
});

describe("tableRows", () => {
  it("has a row for each hour, the newest first", () => {
    const rows = tableRows(history("24h", "2030-06-14T12:00:00Z", 300, [0, 1, 12]));
    expect(rows.map((row) => new Date(row.start).toISOString())).toEqual([
      "2030-06-14T13:00:00.000Z",
      "2030-06-14T12:00:00.000Z",
    ]);
    expect(rows[1]?.temperature).toEqual({ average: 20.5, min: 19, max: 22 });
  });

  it("has a row for each local day of a longer time", () => {
    process.env.TZ = "Europe/Berlin";
    // 21:30 and 22:00 UTC are on two different days in Berlin.
    const rows = tableRows(history("7d", "2030-06-10T21:00:00Z", 1800, [1, 2]));
    expect(rows.map((row) => new Date(row.start).getDate())).toEqual([11, 10]);
  });

  it("keeps the two equal hours apart when summer time ends", () => {
    process.env.TZ = "Europe/Berlin";
    const rows = tableRows(history("24h", "2030-10-27T00:00:00Z", 300, [0, 12]));
    expect(rows).toHaveLength(2);
  });
});
