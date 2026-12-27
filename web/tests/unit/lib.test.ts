import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Page, Room, Ticket, User } from "../../src/api/types.ts";
import { de } from "../../src/i18n/de.ts";
import { en } from "../../src/i18n/en.ts";
import { fieldName, personName, valueText } from "../../src/lib/changes.ts";
import { checkField, readLimits } from "../../src/lib/fields.ts";
import { createFormat } from "../../src/lib/format.ts";
import { createNewest } from "../../src/lib/newest.ts";
import { generatePassword } from "../../src/lib/password.ts";
import { startPolling } from "../../src/lib/poll.ts";
import {
  hasOnlyHeating,
  heatingStatusOf,
  isFresh,
  issuesOf,
  isTooHumid,
  lightStatusOf,
  mouldRiskOf,
  onlyLightOf,
  roomName,
  statusOf,
} from "../../src/lib/rooms.ts";
import { href, parseRoute } from "../../src/lib/router.ts";
import { chooseAppearance, chooseLanguage } from "../../src/lib/settings.ts";
import { createStore } from "../../src/lib/store.ts";
import { loadAgain } from "../../src/lib/tickets.ts";
import { fieldText } from "../../src/ui/form.tsx";

describe("router", () => {
  it.each([
    ["", { page: "overview" }],
    ["#/", { page: "overview" }],
    ["#/rooms/3", { page: "room", id: 3, range: "24h" }],
    ["#/rooms/3?range=30d", { page: "room", id: 3, range: "30d" }],
    ["#/rooms/3?range=1y", { page: "room", id: 3, range: "24h" }],
    ["#/tickets", { page: "tickets", state: "open" }],
    ["#/tickets?state=closed", { page: "tickets", state: "closed" }],
    ["#/tickets?state=new", { page: "tickets", state: "open" }],
    ["#/tickets/7", { page: "ticket", id: 7 }],
    ["#/tickets/x", { page: "not_found" }],
    ["#/tickets/7/comments", { page: "not_found" }],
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

  it.each([
    "#/",
    "#/rooms/3",
    "#/rooms/12?range=7d",
    "#/tickets",
    "#/tickets?state=all",
    "#/tickets/7",
    "#/users",
    "#/audit",
    "#/account",
  ])("writes %s as it reads it", (hash) => {
    expect(href(parseRoute(hash))).toBe(hash);
  });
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
    had_sensor: true,
    latest: { measured_at: "2030-01-01T12:00:00Z", temperature: 21, humidity, battery, rssi: -60 },
    climate: {
      dew_point: 10.2,
      absolute_humidity: 9.1,
      known_hours: 24,
      damp_hours: 20,
      surface_humidity: 85,
      mould_risk: "high",
    },
    heating: null,
    lights: [],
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

  it("shows the risk of mould only with current and trustworthy readings", () => {
    expect(mouldRiskOf(room({}), OLD - 1)).toBe("high");
    expect(mouldRiskOf(room({}), OLD)).toBeNull(); // silent, also without a new answer
    expect(mouldRiskOf(room({ status: "suspicious" }), NOW)).toBeNull();
    // It is an estimate, and not a problem that someone must handle.
    expect(issuesOf(room({}), NOW)).toEqual([]);
  });

  it("does not miss a sensor in a room that has only heating", () => {
    const heating = {
      measured_at: "2030-01-01T12:00:00Z",
      temperature: 19.5,
      target_temperature: 21,
      valve_position: 35,
      status: "ok",
    } as const;
    const none = { status: "no_data", latest: null } as const;
    const only = room({ ...none, had_sensor: false, heating });
    expect(hasOnlyHeating(only)).toBe(true);
    expect(hasOnlyHeating(room({ heating }))).toBe(false);
    expect(hasOnlyHeating(room({ ...none, had_sensor: false }))).toBe(false);
    // The readings of a broken sensor are deleted some day, but it is still a fault.
    expect(hasOnlyHeating(room({ ...none, heating }))).toBe(false);
    expect(issuesOf(room({ ...none, heating }), NOW)).toEqual(["no_data"]);
    expect(issuesOf(only, NOW)).toEqual([]);
    // But then nothing in the room says anything about now.
    expect(issuesOf(only, OLD)).toEqual(["no_data"]);
    // The heating can be old without a new answer of the server, and never hides the sensor.
    expect(heatingStatusOf(only, OLD - 1)).toBe("ok");
    expect(heatingStatusOf(only, OLD)).toBe("silent");
    expect(heatingStatusOf(room({ heating: { ...heating, status: "silent" } }), NOW)).toBe(
      "silent",
    );
    expect(heatingStatusOf(room({}), NOW)).toBeNull();
    expect(issuesOf(room({ status: "silent", heating }), NOW)).toEqual(["silent"]);
  });

  it("does not miss a sensor in a room that has only lights", () => {
    const light = {
      name: "Ceiling",
      measured_at: "2030-01-01T12:00:00Z",
      reachable: true,
      on: true,
      brightness: 60,
      status: "ok",
    } as const;
    const older = { ...light, measured_at: "2030-01-01T11:00:00Z", status: "silent" } as const;
    const none = { status: "no_data", latest: null, had_sensor: false } as const;
    const only = room({ ...none, lights: [older, light] });
    expect(onlyLightOf(only)).toBe(light); // the newest one says how old the plate is
    expect(issuesOf(only, NOW)).toEqual([]);
    expect(issuesOf(only, OLD)).toEqual(["no_data"]);
    // A light without power is normal.
    const unreachable = { ...light, reachable: false, on: null, brightness: null };
    expect(issuesOf({ ...only, lights: [unreachable] }, NOW)).toEqual([]);
    expect(onlyLightOf(room({ lights: [light] }))).toBeNull();
    expect(onlyLightOf(room(none))).toBeNull();
    // The readings of a sensor that broke long ago are deleted.
    const broken = room({ ...none, had_sensor: true, lights: [light] });
    expect([onlyLightOf(broken), issuesOf(broken, NOW)]).toEqual([null, ["no_data"]]);
    expect(issuesOf(room({ status: "silent", lights: [light] }), NOW)).toEqual(["silent"]);
    // A state can become old without a new answer of the server.
    expect(lightStatusOf(light, OLD - 1)).toBe("ok");
    expect(lightStatusOf(light, OLD)).toBe("silent");
    expect(lightStatusOf(older, Date.parse(older.measured_at))).toBe("silent");
  });

  it("puts the most important first", () => {
    expect(issuesOf(room({ status: "suspicious" }, 90, 5), NOW)).toEqual([
      "suspicious",
      "too_humid",
      "low_battery",
    ]);
    expect(issuesOf(room({}), NOW)).toEqual([]);
  });

  it("knows an open ticket, also of a silent sensor", () => {
    const open_ticket = { id: 7, number: "INC-000007" };
    expect(issuesOf(room({ open_ticket }, 90, 5), NOW)).toEqual([
      "too_humid",
      "ticket",
      "low_battery",
    ]);
    expect(issuesOf(room({ open_ticket }), OLD)).toEqual(["silent", "ticket"]);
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

describe("limits", () => {
  const typed = (open_above: string, close_below = "60", minutes = "30") =>
    readLimits({ open_above, close_below, minutes });

  it("reads numbers with a point or a comma", () => {
    expect(typed("65")).toEqual({ open_above: 65, close_below: 60, minutes: 30 });
    expect(typed(" 65,5 ", "59.5").open_above).toBe(65.5);
    expect(typed("65", "59.5").close_below).toBe(59.5);
  });

  it("refuses everything else", () => {
    for (const text of ["", "x", "65.55", "6 5", "-65", "1e1", "95.1", "29.9", "65%", "65,"]) {
      expect(typed(text).open_above, text).toBeNull();
      expect(typed("65", text).close_below, text).toBeNull();
    }
    for (const text of ["", "4", "241", "30.5"]) expect(typed("65", "60", text).minutes).toBeNull();
    expect(typed("95", "30", "240")).toEqual({ open_above: 95, close_below: 30, minutes: 240 });
  });
});

describe("changes", () => {
  const show = (t: typeof en, locale: string, key: string, value: unknown) =>
    `${fieldName(t, key)}: ${valueText(t, createFormat(locale), key, value)}`;

  it("are written with the words of the app", () => {
    const english = (key: string, value: unknown) => show(en, "en-GB", key, value);
    expect(english("status", ["new", "in_progress"])).toBe("Status: New → In progress");
    expect(english("priority", ["medium", "high"])).toBe("Priority: Medium → High");
    expect(english("assignee", [null, "Sam"])).toBe("Assignee: Nobody → Sam");
    expect(english("minutes", [30, 45])).toBe("Minutes: 30 → 45");
    expect(english("active", [true, false])).toBe("Can log in: yes → no");
    expect(show(de, "de-DE", "open_above", [65, 67.5])).toMatch(
      /^Zu feucht über: 65\s% → 67,5\s%$/,
    );
    expect(show(de, "de-DE", "room", "bathroom")).toBe("Raum: Bad");
  });

  it("show unknown fields and values as they are", () => {
    expect(show(en, "en-GB", "status", ["new", "constructor"])).toBe("Status: New → constructor");
    expect(show(en, "en-GB", "constructor", 5)).toBe("constructor: 5");
    // Nobody can choose this name, but a person can have it.
    expect(show(en, "en-GB", "assignee", "closed")).toBe("Assignee: closed");
  });
});

describe("list of tickets", () => {
  const page = (ids: number[], next: string | null = null) =>
    ({ items: ids.map((id) => ({ id })), next }) as unknown as Page<Ticket>;

  /** A server with these tickets and two on each page. */
  const server = (...ids: number[]) =>
    vi.fn(async (before: string | null) => {
      const left = ids.filter((id) => before === null || id < Number(before));
      return page(left.slice(0, 2), left.length > 2 ? String(left[1]) : null);
    });

  it("is loaded again as far as it was shown", async () => {
    const load = server(9, 7, 6, 5, 4, 2, 1);
    expect(await loadAgain(load, null)).toEqual(page([9, 7], "7"));
    expect(await loadAgain(load, page([7, 6], "6"))).toEqual(page([9, 7, 6, 5], "5"));
    expect(await loadAgain(load, page([7, 6, 5, 4], "4"))).toEqual(page([9, 7, 6, 5, 4, 2], "2"));
    load.mockClear();
    expect(await loadAgain(load, page([9, 7], "7"))).toEqual(page([9, 7], "7"));
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("can become shorter", async () => {
    expect(await loadAgain(server(4), page([5, 4, 3]))).toEqual(page([4]));
    expect(await loadAgain(server(), page([5]))).toEqual(page([]));
    expect(await loadAgain(server(6, 5, 4), page([]))).toEqual(page([6, 5], "5"));
  });
});

describe("newest request", () => {
  it("is only the last one", () => {
    const start = createNewest();
    const first = start();
    expect(first()).toBe(true);
    const second = start();
    expect([first(), second()]).toEqual([false, true]);
  });
});

describe("names of people", () => {
  const user = (id: number, username: string, display_name: string) =>
    ({ id, username, display_name }) as User;

  it("get the user name if they do not say who it is", () => {
    const users = [user(1, "alex", "Alex"), user(2, "sam", "Sam"), user(3, "sam2", "Sam")];
    expect(personName(users, 1, "Alex")).toBe("Alex");
    expect(personName(users, 2, "Sam")).toBe("Sam (sam)");
    expect(personName(users, 3, "Sam")).toBe("Sam (sam2)");
    // At that time, this person had another name.
    expect(personName(users, 1, "Kim")).toBe("Kim (alex)");
    expect(personName([], 1, "Alex")).toBe("Alex");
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
