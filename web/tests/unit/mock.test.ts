import { beforeEach, describe, expect, it } from "vitest";
import { COOKIE, DEVICE_COOKIE, LOGINS, MockApi } from "../../mock/api.ts";
import { climateOf } from "../../mock/simulation.ts";
import type {
  AuditEntry,
  ErrorBody,
  History,
  Page,
  RoomList,
  Session,
  Ticket,
  UserList,
} from "../../src/api/types.ts";

/** The browser tests trust the mock, so the mock itself must follow docs/api.md. */
const ORIGIN = "http://localhost:1234";
let api: MockApi;

beforeEach(() => {
  api = new MockApi();
});

interface Options {
  cookie?: string;
  device?: string | undefined;
  token?: string;
  origin?: string;
}

async function call(
  method: string,
  path: string,
  body?: unknown,
  { cookie, device, token, origin = ORIGIN }: Options = {},
) {
  const headers = new Headers({ Origin: origin });
  const cookies = Object.entries({ [COOKIE]: cookie, [DEVICE_COOKIE]: device });
  const sent = cookies.filter(([, value]) => value).map(([name, value]) => `${name}=${value}`);
  if (sent.length) headers.set("Cookie", sent.join("; "));
  if (token) headers.set("X-CSRF-Token", token);
  const response = await api.handle(
    new Request(`${ORIGIN}/api${path}`, {
      method,
      headers,
      body: body === undefined ? null : JSON.stringify(body),
    }),
  );
  const text = await response.text();
  return { status: response.status, headers: response.headers, body: text && JSON.parse(text) };
}

async function openAs(name: keyof typeof LOGINS): Promise<{ cookie: string; token: string }> {
  const cookie = api.openSession(name);
  const { body } = await call("GET", "/session", undefined, { cookie });
  return { cookie, token: (body as Session).csrf_token };
}

const refused = (status: number, code: string) => ({
  status,
  body: { error: expect.objectContaining({ code }) as ErrorBody["error"] },
});

describe("login", () => {
  it("sets a safe cookie and never stores an answer", async () => {
    const answer = await call("POST", "/session", LOGINS.admin);
    expect(answer.status).toBe(200);
    const attributes = "Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=";
    expect(answer.headers.getSetCookie().map((one) => one.replace(/=[\w-]+;/, "=...;"))).toEqual([
      `__Host-hcr_session=...; ${attributes}2592000`,
      `__Host-hcr_device=...; ${attributes}15552000`,
    ]);
    expect(answer.headers.get("Cache-Control")).toBe("no-store");
  });

  it("replaces the session that this browser had, as a new password does", async () => {
    const { cookie } = await openAs("resident");
    const other = await openAs("admin");
    const login = await call("POST", "/session", LOGINS.admin, { cookie });
    const value = (answer: { headers: Headers }) =>
      /^__Host-hcr_session=([\w-]+);/.exec(answer.headers.getSetCookie()[0] ?? "")?.[1] ?? "";
    const works = async (one: string) =>
      (await call("GET", "/session", undefined, { cookie: one })).status === 200;
    expect([await works(cookie), await works(value(login))]).toEqual([false, true]);

    const words = {
      current_password: LOGINS.admin.password,
      new_password: "invented-better-word",
    };
    const changed = await call("PUT", "/me/password", words, other);
    expect(changed.status).toBe(200);
    const all = [other.cookie, value(login), value(changed)];
    expect(await Promise.all(all.map(works))).toEqual([false, false, true]);
    const next = await call("GET", "/session", undefined, { cookie: value(changed) });
    expect(next.body).toEqual(changed.body);
  });

  it("ends the session that this browser had, also if it fails", async () => {
    const wrong = { username: "sam", password: "wrong" };
    const bodies = [wrong, {}, wrong, wrong, wrong, wrong, LOGINS.resident];
    const watcher = await openAs("admin");
    const statuses: number[] = [];
    for (const body of bodies) {
      const { cookie } = await openAs("temporary");
      const answer = await call("POST", "/session", body, { cookie });
      statuses.push(answer.status);
      expect(answer.headers.get("Set-Cookie")).toMatch(/^__Host-hcr_session=;.*Max-Age=0$/);
      expect((await call("GET", "/session", undefined, { cookie })).status).toBe(401);
      const { items } = (await call("GET", "/audit-log?limit=2", undefined, watcher)).body;
      expect(items).toContainEqual(expect.objectContaining({ action: "logout", target: "user:3" }));
    }
    expect(statuses).toEqual([401, 422, 401, 401, 401, 401, 429]);
    expect((await call("POST", "/session", wrong)).headers.get("Set-Cookie")).toBeNull();
  });

  it("removes at least the cookie if there is no database", async () => {
    const { cookie } = await openAs("admin");
    api.failure = "unavailable";
    const answer = await call("POST", "/session", LOGINS.admin, { cookie });
    expect(answer).toMatchObject(refused(503, "unavailable"));
    expect(answer.headers.get("Set-Cookie")).toMatch(/^__Host-hcr_session=;/);
  });

  it("of another website changes nothing", async () => {
    const { cookie } = await openAs("admin");
    const options = { cookie, origin: "https://invented.example" };
    const answer = await call("POST", "/session", LOGINS.resident, options);
    expect(answer).toMatchObject(refused(403, "csrf"));
    expect(answer.headers.get("Set-Cookie")).toBeNull();
    expect((await call("GET", "/session", undefined, { cookie })).status).toBe(200);
  });

  it("gives the same answer for unknown, wrong and inactive", async () => {
    for (const login of [
      { username: "nobody", password: "wrong" },
      { username: "alex", password: "wrong" },
      LOGINS.inactive,
    ]) {
      expect(await call("POST", "/session", login)).toMatchObject(refused(401, "wrong_login"));
    }
  });

  it("is locked after 5 failures, for 15 minutes", async () => {
    const wrong = { username: "alex", password: "wrong" };
    for (let count = 0; count < 5; count++) await call("POST", "/session", wrong);
    const locked = await call("POST", "/session", LOGINS.admin);
    expect(locked).toMatchObject(refused(429, "too_many_attempts"));
    expect(Number(locked.headers.get("Retry-After"))).toBeGreaterThan(800);
    api.advance(15 * 60_000);
    expect((await call("POST", "/session", LOGINS.admin)).status).toBe(200);
  });

  it("has an own limit for a browser that is known", async () => {
    const deviceOf = (answer: { headers: Headers }) =>
      /__Host-hcr_device=([\w-]+)/.exec(answer.headers.get("Set-Cookie") ?? "")?.[1];
    const guess = async (count: number, device?: string) => {
      for (let number = 0; number < count; number++) {
        const wrong = { username: "alex", password: "wrong" };
        expect((await call("POST", "/session", wrong, { device })).status).toBe(401);
      }
    };
    const locked = refused(429, "too_many_attempts");
    const device = deviceOf(await call("POST", "/session", LOGINS.admin));
    const other = deviceOf(await call("POST", "/session", LOGINS.resident));
    await guess(5);
    expect(await call("POST", "/session", LOGINS.admin, { device: other })).toMatchObject(locked);
    const again = await call("POST", "/session", LOGINS.admin, { device });
    expect(again.status).toBe(200);
    expect(deviceOf(again)).toBe(device);
    await guess(10, device);
    expect(await call("POST", "/session", LOGINS.admin, { device })).toMatchObject(locked);
    api.advance(15 * 60_000);

    // A new password forgets all browsers except this one, which gets a new token.
    const access = await openAs("admin");
    const body = { current_password: LOGINS.admin.password, new_password: "invented-new-word" };
    const changed = await call("PUT", "/me/password", body, access);
    await guess(5);
    const login = { username: "alex", password: body.new_password };
    expect(await call("POST", "/session", login, { device })).toMatchObject(locked);
    const known = { device: deviceOf(changed) };
    expect((await call("POST", "/session", login, known)).status).toBe(200);
  });

  it("ends after 7 days without use", async () => {
    const { cookie } = await openAs("admin");
    api.advance(6 * 86_400_000);
    expect((await call("GET", "/session", undefined, { cookie })).status).toBe(200);
    api.advance(7 * 86_400_000);
    expect(await call("GET", "/session", undefined, { cookie })).toMatchObject(
      refused(401, "not_logged_in"),
    );
  });
});

describe("protection", () => {
  it("checks the origin and the CSRF token", async () => {
    const { cookie, token } = await openAs("admin");
    const change = (options: Options) => call("PATCH", "/users/2", { active: true }, options);
    expect(await change({ cookie })).toMatchObject(refused(403, "csrf"));
    expect(await change({ cookie, token: "wrong" })).toMatchObject(refused(403, "csrf"));
    expect(await change({ cookie, token, origin: "http://other.example" })).toMatchObject(
      refused(403, "csrf"),
    );
    expect((await change({ cookie, token })).status).toBe(200);
  });

  it("keeps residents away from the pages of the admins", async () => {
    const { cookie } = await openAs("resident");
    for (const path of ["/users", "/audit-log"]) {
      expect(await call("GET", path, undefined, { cookie })).toMatchObject(
        refused(403, "forbidden"),
      );
    }
  });

  it("allows nothing else with a temporary password", async () => {
    const access = await openAs("temporary");
    expect(await call("GET", "/rooms", undefined, access)).toMatchObject(
      refused(403, "password_change_required"),
    );
    const next = { current_password: LOGINS.temporary.password, new_password: "invented-new-word" };
    const changed = await call("PUT", "/me/password", next, access);
    expect(changed.status).toBe(200);
    const cookie = /=([\w-]+);/.exec(changed.headers.get("Set-Cookie") ?? "")?.[1] ?? "";
    expect((await call("GET", "/rooms", undefined, { cookie })).status).toBe(200);
  });
});

describe("users", () => {
  const jo = {
    username: "Jo.W",
    display_name: "Jo",
    role: "resident",
    password: "invented-jo-word",
  };

  it("are created with a temporary password and never show it", async () => {
    const answer = await call("POST", "/users", jo, await openAs("admin"));
    expect(answer).toMatchObject({
      status: 201,
      body: { username: "jo.w", must_change_password: true, last_login_at: null },
    });
    expect(JSON.stringify(answer.body)).not.toContain(jo.password);
  });

  it("follow all rules", async () => {
    const access = await openAs("admin");
    const post = (change: object) => call("POST", "/users", { ...jo, ...change }, access);
    expect(await post({ username: "SAM" })).toMatchObject(refused(409, "username_taken"));
    expect((await post({ username: "x", password: "short" })).body.error).toMatchObject({
      code: "invalid",
      fields: { username: "too_short", password: "too_short" },
    });
    expect((await post({ admin: true })).body.error.fields).toEqual({ admin: "invalid" });
    for (const change of [{ role: "resident" }, { active: false }]) {
      expect(await call("PATCH", "/users/1", change, access)).toMatchObject(
        refused(409, "last_admin"),
      );
    }
    expect(await call("PATCH", "/users/99", {}, access)).toMatchObject(refused(404, "not_found"));
  });

  it("lose their sessions when they become inactive or get another role", async () => {
    const access = await openAs("admin");
    for (const change of [{ role: "admin" }, { active: false }]) {
      const cookie = api.openSession("resident");
      await call("PATCH", "/users/2", change, access);
      expect((await call("GET", "/session", undefined, { cookie })).status).toBe(401);
      await call("PATCH", "/users/2", { active: true, role: "resident" }, access);
    }
    const { items } = (await call("GET", "/users", undefined, access)).body as UserList;
    expect(items).toHaveLength(4);
  });
});

describe("rooms", () => {
  it("show every status", async () => {
    const { items, server_time } = (
      await call("GET", "/rooms", undefined, await openAs("resident"))
    ).body as RoomList;
    expect(server_time).toMatch(/^2030-06-15T12:00:3\dZ$/);
    expect(items.map((room) => room.name)).toEqual(items.map((room) => room.name).sort());
    expect(new Set(items.map((room) => room.status))).toEqual(
      new Set(["ok", "silent", "suspicious", "no_data"]),
    );
    expect(items.find((room) => room.status === "no_data")?.latest).toBeNull();
    // The risk of mould has every level, and is missing without trustworthy readings.
    for (const { status, climate, latest } of items) {
      expect(climate.mould_risk !== null, status).toBe(status === "ok");
      expect(climate.surface_humidity !== null, status).toBe(status === "ok");
      expect(climate.known_hours !== null, status).toBe(status === "ok");
      expect(climate.damp_hours !== null, status).toBe(status === "ok");
      expect(climate.dew_point !== null, status).toBe(latest !== null);
    }
    // Current heating, old heating, and rooms without.
    expect(new Set(items.map((room) => room.heating?.status))).toEqual(
      new Set(["ok", "silent", undefined]),
    );
    expect(new Set(items.map((room) => room.climate.mould_risk))).toEqual(
      new Set(["low", "medium", "high", null]),
    );
  });

  it.each([
    // The same examples as in tests/server/api/test_mould_risk.py
    [45, "low", 60, 7.7],
    [55, "medium", 73, 10.7],
    [65, "high", 86, 13.2],
  ])("have the same climate as in the server: 20 °C and %s %%", (humidity, risk, surface, dew) => {
    const reading = { temperature: 20, humidity };
    expect(climateOf(reading, Array(12).fill(reading))).toMatchObject({
      mould_risk: risk,
      surface_humidity: surface,
      dew_point: dew,
    });
    expect(climateOf(reading, Array(11).fill(reading))).toMatchObject({
      mould_risk: null,
      known_hours: 11,
      damp_hours: null,
    });
  });

  it.each([
    // The same examples as in tests/server/test_climate.py: long damp times, and mixed hours.
    [
      [20, 63, 13],
      [20, 36, 11],
      [67, 13, "high"],
    ],
    [
      [20, 63, 6],
      [20, 36, 18],
      [57, 6, "medium"],
    ],
    [
      [20, 63, 5],
      [20, 36, 19],
      [55, 5, "low"],
    ],
    [
      [16, 64, 12],
      [24, 55, 12],
      [79, 0, "medium"],
    ],
  ] as const)("look at each hour alone: %s and %s", (first, second, expected) => {
    const hours = [first, second].flatMap(([temperature, humidity, count]) =>
      Array(count).fill({ temperature, humidity }),
    );
    const climate = climateOf(null, hours);
    expect([climate.surface_humidity, climate.damp_hours, climate.mould_risk]).toEqual(expected);
  });

  it.each([
    ["24h", 300, 288],
    ["7d", 1800, 336],
    ["30d", 7200, 360],
  ])("have a history of %s with gaps", async (range, seconds, slots) => {
    const access = await openAs("resident");
    const history = (await call("GET", `/rooms/2/history?range=${range}`, undefined, access))
      .body as History;
    expect(history.step_seconds).toBe(seconds);
    expect((Date.parse(history.to) - Date.parse(history.from)) / seconds / 1000).toBe(slots);
    expect(history.points.length).toBeLessThan(slots);
    expect(history.points.length).toBeGreaterThan(slots * 0.8);
    for (const point of history.points) {
      expect(point.temperature_min).toBeLessThanOrEqual(point.temperature);
      expect(point.temperature_max).toBeGreaterThanOrEqual(point.temperature);
    }
  });

  it("have full steps in UTC, with the step that is running now", async () => {
    const access = await openAs("resident");
    // Exactly at the start of a step, and in the middle of one.
    for (const [now, to] of [
      ["2030-06-16T14:00:00Z", "2030-06-16T16:00:00Z"],
      ["2030-06-16T15:17:00Z", "2030-06-16T16:00:00Z"],
    ] as const) {
      api.advance(Date.parse(now) - api.now());
      const history = (await call("GET", "/rooms/5/history?range=30d", undefined, access))
        .body as History;
      expect(history.to).toBe(to);
      expect(history.from).toBe("2030-05-17T16:00:00Z");
      expect(history.points.at(-1)?.time).toBe("2030-06-16T14:00:00Z");
    }
  });

  it("refuse an unknown room or range", async () => {
    const access = await openAs("resident");
    const get = (path: string) => call("GET", path, undefined, access);
    expect(await get("/rooms/99/history?range=24h")).toMatchObject(refused(404, "not_found"));
    expect(await get("/rooms/2/history?range=1y")).toMatchObject(refused(422, "invalid"));
  });
});

describe("audit log", () => {
  it("comes in pages, newest first, without a gap", async () => {
    const access = await openAs("admin");
    const first = (await call("GET", "/audit-log", undefined, access)).body;
    const second = (await call("GET", `/audit-log?before=${first.next}`, undefined, access)).body;
    expect(first.items).toHaveLength(50);
    expect(second.next).toBeNull();
    const ids = [...first.items, ...second.items].map((entry) => entry.id);
    expect(ids).toEqual(Array.from({ length: ids.length }, (_, index) => ids.length - index));
  });

  it("names a user in a failed login only if there is one", async () => {
    const access = await openAs("admin");
    await call("POST", "/session", { username: "sam", password: "wrong" });
    await call("POST", "/session", { username: "nobody", password: "wrong" });
    await call("PATCH", "/users/2", { role: "admin" }, access);
    const { items } = (await call("GET", "/audit-log?limit=3", undefined, access)).body;
    expect(items).toMatchObject([
      {
        action: "user.changed",
        target: "user:2",
        details: { username: "sam", changes: { role: ["resident", "admin"] } },
      },
      { action: "login.failed", actor: null, target: null, details: {} },
      { action: "login.failed", actor: null, target: "user:2", details: { username: "sam" } },
    ]);
  });
});

describe("tickets", () => {
  const list = async (query = "") => {
    const answer = await call("GET", `/tickets${query}`, undefined, await openAs("resident"));
    return answer.body as Page<Ticket>;
  };

  it("have pages for each state", async () => {
    expect((await list()).items.map((one) => one.id)).toEqual([57, 56]);
    const first = await list("?state=closed");
    expect(first.items).toHaveLength(50);
    const second = await list(`?state=closed&before=${first.next}`);
    expect(second).toMatchObject({ next: null });
    expect(second.items).toHaveLength(5);
    expect(second.items[0]).not.toHaveProperty("history");
  });

  it("belong to the room", async () => {
    const { body } = await call("GET", "/rooms", undefined, await openAs("resident"));
    const open = (body as RoomList).items.flatMap(({ name, open_ticket }) =>
      open_ticket ? [[name, open_ticket.number]] : [],
    );
    expect(open).toEqual([
      ["bathroom", "INC-000057"],
      ["wine_cellar", "INC-000056"],
    ]);
  });

  it("change with the right version, and the log knows it", async () => {
    const access = await openAs("resident");
    const change = (body: unknown) => call("PATCH", "/tickets/57", body, access);
    expect(await change({ version: 2, priority: "high" })).toMatchObject(refused(409, "conflict"));
    expect(await change({ priority: "high" })).toMatchObject(refused(422, "invalid"));
    expect(await change({ version: 3, priority: "urgent" })).toMatchObject(refused(422, "invalid"));
    expect(await change({ version: 3, assignee_id: 4 })).toMatchObject(refused(422, "invalid"));
    expect(await change({ version: 3 })).toMatchObject({ status: 200, body: { version: 3 } });
    const answer = await change({ version: 3, priority: "high", assignee_id: null });
    expect(answer.body).toMatchObject({ version: 4, priority: "high", assignee: null });
    expect(answer.body.history.at(-1)).toMatchObject({
      kind: "changed",
      actor: { id: 2 },
      changes: { priority: ["medium", "high"], assignee: ["Sam", null] },
    });
    const log = await call("GET", "/audit-log", undefined, await openAs("admin"));
    expect((log.body as Page<AuditEntry>).items[0]).toMatchObject({
      action: "ticket.changed",
      target: "ticket:57",
      details: { number: "INC-000057", room: "bathroom" },
    });
  });

  it("can be reopened with a reason, if the room has no other", async () => {
    const access = await openAs("resident");
    const reopen = (id: number, body: unknown) =>
      call("POST", `/tickets/${id}/reopen`, body, access);
    const body = { version: 2, reason: " Still damp " };
    expect(await reopen(54, body)).toMatchObject(refused(409, "room_has_open_ticket"));
    expect(await reopen(55, { ...body, version: 1 })).toMatchObject(refused(409, "conflict"));
    const { status, body: ticket } = await reopen(55, body);
    expect(status).toBe(200);
    expect(ticket).toMatchObject({ status: "in_progress", closed_at: null, version: 3 });
    expect(Date.parse(ticket.due_at) - Date.parse(ticket.reopened_at)).toBe(24 * 3600_000);
    const changes = { status: ["closed", "in_progress"] };
    expect(ticket.history.at(-1)).toMatchObject({ kind: "reopened", changes, text: "Still damp" });
    expect(await reopen(55, { ...body, version: 3 })).toMatchObject(refused(409, "conflict"));
    const log = await call("GET", "/audit-log", undefined, await openAs("admin"));
    expect((log.body as Page<AuditEntry>).items[0]).toMatchObject({
      action: "ticket.reopened",
      details: { number: "INC-000055", room: "kitchen", changes },
    });
  });

  // The same examples as in tests/server/api/test_tickets.py, `test_wrong_reopenings`.
  it.each([
    [{}, { version: "required", reason: "required" }],
    [{ version: 2 }, { reason: "required" }],
    [{ version: "2", reason: "x" }, { version: "invalid" }],
    [{ version: 2, reason: " \n " }, { reason: "too_short" }],
    [{ version: 2, reason: "x".repeat(2001) }, { reason: "too_long" }],
    [{ version: 2, reason: null }, { reason: "invalid" }],
    [{ version: 2, reason: "a\u0000b" }, { reason: "invalid" }],
    [{ version: 2, reason: "a\rb" }, { reason: "invalid" }],
    [{ version: 2, reason: "x", status: "new" }, { status: "invalid" }],
  ])("refuse a wrong reopening: %j", async (body, fields) => {
    const answer = await call("POST", "/tickets/55/reopen", body, await openAs("resident"));
    expect(answer).toMatchObject(refused(422, "invalid"));
    expect(answer.body.error.fields).toEqual(fields);
  });

  it.each([0, -1, 2 ** 40])("treat the version %i as an old one", async (version) => {
    const access = await openAs("resident");
    const body = { version, reason: "x" };
    const conflict = refused(409, "conflict");
    expect(await call("POST", "/tickets/55/reopen", body, access)).toMatchObject(conflict);
    const change = { version, priority: "low" };
    expect(await call("PATCH", "/tickets/57", change, access)).toMatchObject(conflict);
  });

  it("keep lines and tabs of a text", async () => {
    const access = await openAs("resident");
    const text = "\r\nOne\r\n\tTwo\n";
    const { body } = await call("POST", "/tickets/57/comments", { text }, access);
    expect(body.history.at(-1).text).toBe("One\n\tTwo");
    const reason = { version: 2, reason: text };
    // Only one ticket of a room can be open, and the kitchen has none.
    const reopened = await call("POST", "/tickets/55/reopen", reason, access);
    expect(reopened.body.history.at(-1).text).toBe("One\n\tTwo");
  });

  it("have their highest humidity in the audit log when they are closed", async () => {
    const access = await openAs("resident");
    await call("PATCH", "/tickets/57", { version: 3, status: "closed" }, access);
    const log = await call("GET", "/audit-log", undefined, await openAs("admin"));
    expect((log.body as Page<AuditEntry>).items[0]).toMatchObject({
      action: "ticket.closed",
      details: { highest_humidity: 81.7, changes: { status: ["in_progress", "closed"] } },
    });
  });

  it("can only get comments when they are closed", async () => {
    const access = await openAs("resident");
    await call("PATCH", "/tickets/57", { version: 3, status: "closed" }, access);
    const again = { version: 4, status: "new" };
    expect(await call("PATCH", "/tickets/57", again, access)).toMatchObject(
      refused(409, "conflict"),
    );
    const comment = await call("POST", "/tickets/57/comments", { text: " Hello " }, access);
    expect(comment).toMatchObject({ status: 201, body: { version: 5, status: "closed" } });
    expect(comment.body.history.at(-1).text).toBe("Hello");
    expect(await call("POST", "/tickets/57/comments", { text: " " }, access)).toMatchObject(
      refused(422, "invalid"),
    );
  });
});

describe("limits", () => {
  const limits = { open_above: 70.5, close_below: 55, minutes: 45 };

  it("are changed by admins only", async () => {
    expect(await call("PUT", "/rooms/3/limits", limits, await openAs("resident"))).toMatchObject(
      refused(403, "forbidden"),
    );
    const access = await openAs("admin");
    expect(await call("PUT", "/rooms/3/limits", limits, access)).toMatchObject({
      status: 200,
      body: { id: 3, limits },
    });
  });

  it("follow the rules", async () => {
    const access = await openAs("admin");
    for (const wrong of [
      { open_above: 95.1 },
      { open_above: 70.55 },
      { close_below: 70.5 },
      { close_below: "55" },
      { minutes: 4 },
      { minutes: 30.5 },
    ]) {
      expect(
        await call("PUT", "/rooms/3/limits", { ...limits, ...wrong }, access),
        JSON.stringify(wrong),
      ).toMatchObject(refused(422, "invalid"));
    }
  });
});
