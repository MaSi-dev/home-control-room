import type { Language } from "./settings.ts";

/**
 * The full locale: the language of the app with the region of the browser. So English can show
 * 14:00 or 2 PM, as the person is used to.
 */
export function chooseLocale(language: Language, browser: readonly string[]): string {
  const match = browser.find((tag) => tag.toLowerCase().split("-")[0] === language);
  // English on a device without English: most likely in Europe, so with a 24-hour clock.
  return match ?? { en: "en-GB", de: "de-DE" }[language];
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export interface Measure {
  value: string;
  unit: string;
  /** Both together, with the right space for the language. */
  text: string;
}

export function createFormat(locale: string) {
  const temperature = new Intl.NumberFormat(locale, {
    style: "unit",
    unit: "celsius",
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  const percent = new Intl.NumberFormat(locale, {
    style: "unit",
    unit: "percent",
    maximumFractionDigits: 0,
  });
  /** Limits can have one digit behind the point. */
  const exactPercent = new Intl.NumberFormat(locale, {
    style: "unit",
    unit: "percent",
    maximumFractionDigits: 1,
  });
  const oneDigit = new Intl.NumberFormat(locale, {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  const degrees = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
  const time = new Intl.DateTimeFormat(locale, { timeStyle: "short" });
  const timeWithZone = new Intl.DateTimeFormat(locale, {
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  });
  const weekday = new Intl.DateTimeFormat(locale, { weekday: "short" });
  const shortDate = new Intl.DateTimeFormat(locale, { day: "numeric", month: "short" });
  const day = new Intl.DateTimeFormat(locale, { weekday: "short", day: "numeric", month: "short" });
  const longDay = new Intl.DateTimeFormat(locale, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium" });
  const relative = new Intl.RelativeTimeFormat(locale, { numeric: "always", style: "short" });

  /** Adds the time zone if this time exists twice, in the night when summer time ends. */
  function timeText(at: number): string {
    const text = time.format(at);
    const twice = time.format(at - HOUR) === text || time.format(at + HOUR) === text;
    return twice ? timeWithZone.format(at) : text;
  }

  return {
    locale,
    temperature: (value: number) => measure(temperature, value),
    humidity: (value: number) => measure(percent, value),
    percent: (value: number) => percent.format(value),
    limit: (value: number) => exactPercent.format(value),
    /** Intl does not know this unit. */
    waterInAir: (value: number) => `${oneDigit.format(value)}\u00a0g/m³`,
    axisNumber: (value: number) => degrees.format(value),
    time: timeText,
    /** Short, for the axis. */
    clock: (at: number) => time.format(at),
    weekday: (at: number) => weekday.format(at),
    /** "Sat 15", without the comma and the dots of Intl, because the axis has little space. */
    weekdayAndDay: (at: number) => `${weekday.format(at)} ${new Date(at).getDate()}`,
    /** "Sat 14:00". The last 24 hours have the same time twice, but never the same day. */
    weekdayAndTime: (at: number) => `${weekday.format(at)} ${timeText(at)}`,
    shortDate: (at: number) => shortDate.format(at),
    day: (at: number) => day.format(at),
    longDay: (at: number) => longDay.format(at),
    date: (at: number) => date.format(at),
    dateTime: (at: number) => `${day.format(at)}, ${timeText(at)}`,
    /** From one minute on. Younger than that is "just now", which is a text and not a number. */
    age(milliseconds: number): string {
      const age = Math.max(milliseconds, MINUTE);
      if (age < HOUR) return relative.format(-Math.floor(age / MINUTE), "minute");
      if (age < 2 * DAY) return relative.format(-Math.floor(age / HOUR), "hour");
      return relative.format(-Math.floor(age / DAY), "day");
    },
  };
}

export type Format = ReturnType<typeof createFormat>;

function measure(format: Intl.NumberFormat, value: number): Measure {
  const parts = format.formatToParts(value);
  const pick = (unit: boolean) =>
    parts
      .filter((part) => (part.type === "unit") === unit && part.type !== "literal")
      .map((part) => part.value)
      .join("");
  return { value: pick(false), unit: pick(true), text: format.format(value) };
}
