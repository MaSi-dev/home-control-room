import { beforeAll, describe, expect, it } from "vitest";
import { chooseLocale, createFormat } from "../../src/lib/format.ts";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;

beforeAll(() => {
  process.env.TZ = "Europe/Berlin";
});

/** Intl uses several kinds of spaces. */
const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, " ");

describe("chooseLocale", () => {
  it("takes the region of the browser", () => {
    expect(chooseLocale("en", ["de-DE", "en-US"])).toBe("en-US");
    expect(chooseLocale("de", ["en-US", "de-AT"])).toBe("de-AT");
  });

  it("takes a region from Europe if the browser does not know the language", () => {
    expect(chooseLocale("en", ["de-DE"])).toBe("en-GB");
    expect(chooseLocale("de", [])).toBe("de-DE");
  });
});

describe("numbers and units", () => {
  it("follow the language", () => {
    const de = createFormat("de-DE");
    const en = createFormat("en-GB");
    expect(plain(de.temperature(21.5).text)).toBe("21,5 °C");
    expect(plain(en.temperature(21.5).text)).toBe("21.5°C");
    expect(plain(de.humidity(45.4).text)).toBe("45 %");
    expect(plain(en.humidity(45.4).text)).toBe("45%");
  });

  it("gives value and unit apart, and always one digit for the temperature", () => {
    expect(createFormat("de-DE").temperature(-3)).toMatchObject({ value: "-3,0", unit: "°C" });
    expect(createFormat("en-GB").humidity(7)).toMatchObject({ value: "7", unit: "%" });
  });
});

describe("times", () => {
  const at = Date.parse("2030-06-15T12:05:00Z");

  it("are local and follow the region", () => {
    expect(createFormat("de-DE").time(at)).toBe("14:05");
    expect(createFormat("en-GB").time(at)).toBe("14:05");
    expect(plain(createFormat("en-US").time(at))).toBe("2:05 PM");
  });

  it("name the time zone only for the hour that exists twice", () => {
    const { time } = createFormat("de-DE");
    // The clocks go back at 3:00 on 27 October 2030.
    const first = Date.parse("2030-10-27T00:30:00Z");
    expect(time(first - HOUR)).toBe("01:30");
    expect(time(first)).toBe("02:30 MESZ");
    expect(time(first + HOUR)).toBe("02:30 MEZ");
    expect(time(first + 2 * HOUR)).toBe("03:30");
  });

  it("are short on the axis", () => {
    expect(createFormat("de-DE").weekdayAndDay(at)).toBe("Sa 15");
    expect(createFormat("en-GB").weekdayAndDay(at)).toBe("Sat 15");
  });
});

describe("age", () => {
  const { age } = createFormat("en-GB");
  it.each([
    [0, "1 min ago"],
    [MINUTE, "1 min ago"],
    [59.9 * MINUTE, "59 min ago"],
    [HOUR, "1 hr ago"],
    [47.9 * HOUR, "47 hr ago"],
    [48 * HOUR, "2 days ago"],
  ])("%d ms", (milliseconds, text) => {
    expect(age(milliseconds)).toBe(text);
  });

  it("speaks German", () => {
    expect(plain(createFormat("de-DE").age(3 * MINUTE))).toBe("vor 3 Min.");
  });
});
