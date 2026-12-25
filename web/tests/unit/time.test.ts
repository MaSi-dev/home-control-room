import { afterEach, describe, expect, it } from "vitest";
import { clockTimes, midnights, startOfDay, startOfHour, timeTicks } from "../../src/lib/time.ts";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

afterEach(() => {
  process.env.TZ = "UTC";
});

const local = (at: number) => {
  const date = new Date(at);
  return `${date.getDate()}. ${date.getHours()}:${String(date.getMinutes()).padStart(2, "0")}`;
};
const at = (text: string) => Date.parse(text);

describe("an ordinary day", () => {
  it("has ticks at 0, 6, 12 and 18 o'clock local time", () => {
    process.env.TZ = "Europe/Berlin";
    const to = at("2030-06-15T12:00:00Z");
    const ticks = timeTicks("24h", to - DAY, to, 5);
    expect(ticks.map((tick) => local(tick.at))).toEqual([
      "14. 18:00",
      "15. 0:00",
      "15. 6:00",
      "15. 12:00",
    ]);
    expect(ticks.map((tick) => tick.kind)).toEqual(["time", "day", "time", "time"]);
  });

  it("gets more ticks with more space", () => {
    const to = at("2030-06-15T12:00:00Z");
    const count = (space: number) => timeTicks("24h", to - DAY, to, space).length;
    expect([count(1), count(4), count(8), count(12)]).toEqual([3, 5, 9, 13]);
  });

  it("works with a zone that is half an hour off", () => {
    process.env.TZ = "Asia/Kolkata";
    const to = at("2030-06-15T12:00:00Z");
    const ticks = timeTicks("24h", to - DAY, to, 4);
    expect(ticks.map((tick) => local(tick.at))).toEqual([
      "14. 18:00",
      "15. 0:00",
      "15. 6:00",
      "15. 12:00",
    ]);
  });
});

describe("when the clocks change", () => {
  it("keeps the hours of the clock in spring, with one hour less", () => {
    process.env.TZ = "Europe/Berlin"; // 31 March 2030: 2:00 becomes 3:00
    const from = at("2030-03-30T23:00:00Z");
    const ticks = clockTimes(from, from + 23 * HOUR, 6);
    expect(ticks.map(local)).toEqual(["31. 0:00", "31. 6:00", "31. 12:00", "31. 18:00", "1. 0:00"]);
    expect(ticks.slice(1).map((tick, index) => (tick - (ticks[index] ?? 0)) / HOUR)).toEqual([
      5, 6, 6, 6,
    ]);
  });

  it("keeps the hours of the clock in autumn, with one hour more", () => {
    process.env.TZ = "Europe/Berlin"; // 27 October 2030: 3:00 becomes 2:00
    const from = at("2030-10-26T22:00:00Z");
    const ticks = clockTimes(from, from + 25 * HOUR, 6);
    expect(ticks.map(local)).toEqual([
      "27. 0:00",
      "27. 6:00",
      "27. 12:00",
      "27. 18:00",
      "28. 0:00",
    ]);
    expect((ticks[1] ?? 0) - (ticks[0] ?? 0)).toBe(7 * HOUR);
  });

  it("finds each midnight of a week once, and never 23:00 or 1:00", () => {
    process.env.TZ = "Europe/Berlin";
    for (const end of ["2030-04-02T09:00:00Z", "2030-10-30T09:00:00Z"]) {
      const days = midnights(at(end) - 7 * DAY, at(end));
      expect(days).toHaveLength(7);
      expect(days.every((day) => new Date(day).getHours() === 0)).toBe(true);
    }
  });

  it("puts the name of a day in the middle of its 23 or 25 hours", () => {
    process.env.TZ = "Europe/Berlin";
    const to = at("2030-04-02T09:00:00Z");
    const sunday = timeTicks("7d", to - 7 * DAY, to, 7).find(
      (tick) => new Date(tick.at).getDate() === 31,
    );
    expect(((sunday?.labelAt ?? 0) - (sunday?.at ?? 0)) / HOUR).toBe(11.5);
  });

  it("works where midnight itself does not exist", () => {
    process.env.TZ = "America/Santiago"; // 8 September 2030: 0:00 becomes 1:00
    const to = at("2030-09-10T12:00:00Z");
    const days = midnights(to - 7 * DAY, to);
    expect(days).toHaveLength(7);
    expect(new Set(days.map((day) => new Date(day).getDate())).size).toBe(7);
  });

  it("keeps the two equal hours apart", () => {
    process.env.TZ = "Europe/Berlin";
    const first = startOfHour(at("2030-10-27T00:40:00Z"));
    const second = startOfHour(at("2030-10-27T01:40:00Z"));
    expect(second - first).toBe(HOUR);
    expect(local(first)).toBe(local(second));
    expect(startOfDay(first)).toBe(startOfDay(second));
  });
});

describe("30 days", () => {
  it("has only as many dates as fit", () => {
    const to = at("2030-06-15T12:00:00Z");
    const count = (space: number) => timeTicks("30d", to - 30 * DAY, to, space).length;
    expect(count(5)).toBeLessThanOrEqual(5);
    expect(count(10)).toBeLessThanOrEqual(10);
    expect(count(40)).toBe(30);
  });
});
