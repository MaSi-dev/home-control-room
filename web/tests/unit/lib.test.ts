import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Room } from "../../src/api/types.ts";
import { de } from "../../src/i18n/de.ts";
import { en } from "../../src/i18n/en.ts";
import { checkField } from "../../src/lib/fields.ts";
import { generatePassword } from "../../src/lib/password.ts";
import { startPolling } from "../../src/lib/poll.ts";
import { isFresh, issuesOf, isTooHumid, roomName, statusOf } from "../../src/lib/rooms.ts";
import { href, parseRoute } from "../../src/lib/router.ts";
import { chooseAppearance, chooseLanguage } from "../../src/lib/settings.ts";
import { createStore } from "../../src/lib/store.ts";
import { fieldText } from "../../src/ui/form.tsx";

describe("router", () => {
  it.each([
    ["", { page: "overview" }],
    ["#/", { page: "overview" }],
    ["#/rooms/3", { page: "room", id: 3, range: "24h" }],
    ["#/rooms/3?range=30d", { page: "room", id: 3, range: "30d" }],
    ["#/rooms/3?range=1y", { page: "room", id: 3, range: "24h" }],
    ["#/users", { page: "users" }],
    ["#/audit", { page: "audit" }],
    ["#/account", { page: "account" }],
    ["#/rooms", { page: "not_found" }],
    ["#/rooms/0", { page: "not_found" }],
    ["#/rooms/3/more", { page: "not_found" }],
    ["#/rooms/../users", { page: "not_found" }],
    ["#/constructor", { page: "not_found" }],
  ])("reads %j", (hash, expected) => {
    expect(parseRoute(hash)).toEqual(expected);
  });

  it.each(["#/", "#/rooms/3", "#/rooms/12?range=7d", "#/users", "#/audit", "#/account"])(
    "writes %s as it reads it",
    (hash) => {
      expect(href(parseRoute(hash))).toBe(hash);
    },
  );
});

describe("settings", () => {
  it("takes the saved language, then the browser, then English", () => {
    expect(chooseLanguage("de", ["en-US"])).toBe("de");
    expect(chooseLanguage(null, ["fr-FR", "de-CH", "en-US"])).toBe("de");
    expect(chooseLanguage("invented", ["EN-us"])).toBe("en");
    expect(chooseLanguage(null, ["fr"])).toBe("en");
  });

  it("follows the device without a valid choice", () => {
    expect(chooseAppearance("dark")).toBe("dark");
    expect(chooseAppearance("invented")).toBe("system");
    expect(chooseAppearance(null)).toBe("system");
  });
});

describe("room names", () => {
  it.each([
    ["bedroom", "Bedroom", "Schlafzimmer"],
    ["living_room", "Living room", "Wohnzimmer"],
    ["Living Room", "Living room", "Wohnzimmer"],
    ["children's room", "Children's room", "Kinderzimmer"],
    ["children’s_room", "Children's room", "Kinderzimmer"],
    ["bedroom_2", "Bedroom 2", "Schlafzimmer 2"],
    ["wine_cellar", "Wine cellar", "Wine cellar"],
    ["übungsraum", "Übungsraum", "Übungsraum"],
    ["constructor", "Constructor", "Constructor"],
    ["7", "7", "7"],
  ])("%s", (name, english, german) => {
    expect(roomName(name, en.roomNames)).toBe(english);
    expect(roomName(name, de.roomNames)).toBe(german);
  });
});

describe("issues", () => {
  const NOW = Date.parse("2030-01-01T12:01:00Z");
  const OLD = Date.parse("2030-01-01T12:10:00Z"); // exactly 10 minutes, like in the contract
  const room = (change: Partial<Room>, humidity = 50, battery = 80): Room => ({
    id: 1,
    name: "bathroom",
    status: "ok",
    latest: { measured_at: "2030-01-01T12:00:00Z", temperature: 21, humidity, battery, rssi: -60 },
    limits: { open_above: 65, close_below: 60, minutes: 30 },
    open_ticket: null,
    ...change,
  });

  it("finds a humid room only above the limit", () => {
    expect(isTooHumid(room({}, 65), NOW)).toBe(false);
    expect(isTooHumid(room({}, 65.1), NOW)).toBe(true);
  });

  it("does not claim anything about the room of a silent sensor", () => {
    expect(issuesOf(room({ status: "silent" }, 90), OLD)).toEqual(["silent"]);
    expect(issuesOf(room({ status: "no_data", latest: null }), NOW)).toEqual(["no_data"]);
  });

  it("looks at the age of the reading, whatever the status is", () => {
    const { latest } = room({});
    expect(isFresh(latest, OLD - 1)).toBe(true);
    expect(isFresh(latest, OLD)).toBe(false);
    expect(isFresh(null, NOW)).toBe(false);
    expect(issuesOf(room({ status: "suspicious" }, 90), OLD - 1)).toContain("too_humid");
    expect(issuesOf(room({ status: "suspicious" }, 90), OLD)).toEqual(["suspicious"]);
    expect(statusOf(room({}), OLD - 1)).toBe("ok");
    expect(statusOf(room({}), OLD)).toBe("silent");
    expect(statusOf(room({ status: "suspicious" }), OLD)).toBe("suspicious");
  });

  it("puts the most important first", () => {
    expect(issuesOf(room({ status: "suspicious" }, 90, 5), NOW)).toEqual([
      "suspicious",
      "too_humid",
      "low_battery",
    ]);
    expect(issuesOf(room({}), NOW)).toEqual([]);
  });
});

describe("passwords", () => {
  it("counts characters like the server", () => {
    const check = (value: string) => checkField("password", value);
    expect(check("")).toBe("required");
    expect(check("x".repeat(11))).toBe("too_short");
    expect(check("x".repeat(12))).toBeNull();
    expect(check("🙂".repeat(6))).toBe("too_short");
    expect(check("🙂".repeat(128))).toBeNull();
    expect(check("x".repeat(129))).toBe("too_long");
  });

  it("suggests strong ones that are easy to read", () => {
    const made = Array.from({ length: 300 }, () => generatePassword());
    for (const one of made) {
      expect(one).toMatch(/^[a-hjkmnp-z2-9]{5}(-[a-hjkmnp-z2-9]{5}){3}$/);
      expect(checkField("password", one)).toBeNull();
    }
    expect(new Set(made).size).toBe(300);
    expect(new Set(made.join("").replaceAll("-", "")).size).toBe(31);
  });

  it("throws away bytes that would make some letters more likely", () => {
    let round = 0;
    const made = generatePassword((bytes) => bytes.fill(round++ === 0 ? 255 : 0));
    expect(made).toBe("aaaaa-aaaaa-aaaaa-aaaaa");
  });
});

describe("problems of fields", () => {
  it.each([
    ["username", "required", "This is missing."],
    ["username", "too_short", "Use at least 3 characters."],
    ["username", "too_long", "Use at most 32 characters."],
    ["username", "invalid", "Use only a to z, 0 to 9, dot, dash and underscore."],
    ["display_name", "too_long", "Use at most 60 characters."],
    ["new_password", "too_short", "Use at least 12 characters."],
    ["password", "too_long", "Use at most 128 characters."],
    ["role", "invalid", "This is not valid."],
    ["minutes", "too_short", "This is too short."],
    ["minutes", "too_long", "This is too long."],
    ["minutes", "a_new_code", "This is not valid."],
  ])("%s: %s", (field, code, text) => {
    expect(fieldText(en, field, code)).toBe(text);
  });

  it("follow the rules for user names", () => {
    expect(checkField("username", "jo.w_2-x")).toBeNull();
    for (const wrong of ["Jo1", "j o", "jörg"]) {
      expect(checkField("username", wrong)).toBe("invalid");
    }
  });
});

describe("store", () => {
  it("tells about changes, and only about changes", () => {
    const store = createStore(1);
    const listener = vi.fn();
    const stop = store.subscribe(listener);
    store.set(1);
    expect(listener).not.toHaveBeenCalled();
    store.set(2);
    stop();
    store.set(3);
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe("polling", () => {
  let page: EventTarget & { hidden: boolean };

  beforeEach(() => {
    vi.useFakeTimers();
    page = Object.assign(new EventTarget(), { hidden: false });
    const events = new EventTarget();
    vi.stubGlobal("document", page);
    for (const name of ["addEventListener", "removeEventListener", "dispatchEvent"] as const) {
      vi.stubGlobal(name, events[name].bind(events));
    }
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  function show(visible: boolean) {
    page.hidden = !visible;
    page.dispatchEvent(new Event("visibilitychange"));
  }

  it("asks at once and then every 30 seconds", async () => {
    const load = vi.fn(async () => {});
    const stop = startPolling(load, 30_000);
    expect(load).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(29_999);
    expect(load).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(60_001);
    expect(load).toHaveBeenCalledTimes(4);
    stop();
    await vi.advanceTimersByTimeAsync(90_000);
    expect(load).toHaveBeenCalledTimes(4);
  });

  it("asks sooner if the answer says so", async () => {
    const load = vi.fn(async () => (load.mock.calls.length === 1 ? 5_000 : undefined));
    const stop = startPolling(load, 30_000);
    await vi.advanceTimersByTimeAsync(4_999);
    expect(load).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(load).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(29_999);
    expect(load).toHaveBeenCalledTimes(2);
    stop();
  });

  it("rests while the app is hidden, and asks at once when it comes back", async () => {
    const load = vi.fn(async () => {});
    const stop = startPolling(load, 30_000);
    show(false);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(load).toHaveBeenCalledTimes(1);
    show(true);
    expect(load).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(load).toHaveBeenCalledTimes(3);
    stop();
  });

  it("asks at once when the connection is back, but never twice at the same time", async () => {
    let answer = () => {};
    const load = vi.fn(() => new Promise<void>((resolve) => (answer = resolve)));
    const stop = startPolling(load, 30_000);
    dispatchEvent(new Event("online"));
    expect(load).toHaveBeenCalledTimes(1);
    answer();
    await vi.advanceTimersByTimeAsync(0);
    dispatchEvent(new Event("online"));
    expect(load).toHaveBeenCalledTimes(2);
    stop();
  });
});
