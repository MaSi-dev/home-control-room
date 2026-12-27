import { randomUUID } from "node:crypto";
import type {
  AuditEntry,
  ErrorCode,
  HumidityLimits,
  ReopenRequest,
  Role,
  Session,
  TicketChangeRequest,
  TicketEntry,
  TicketWithHistory,
  User,
} from "../src/api/types.ts";
import type { FieldCode } from "../src/lib/fields.ts";
import { PRIORITIES, STATUSES } from "../src/lib/tickets.ts";
import {
  iso,
  isRange,
  LIMITS,
  ROOMS,
  type SimulatedRoom,
  START,
  simulatedHistory,
  simulatedRooms,
} from "./simulation.ts";
import { inventedTickets, TARGET_HOURS } from "./tickets.ts";

/**
 * The API of docs/api.md in memory, for development and tests. It never becomes part of the app:
 * it runs in Node.js, and nothing in src/ imports it.
 */

export const COOKIE = "__Host-hcr_session";
export const DEVICE_COOKIE = "__Host-hcr_device";

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;

interface Account extends User {
  password: string;
}

interface OpenSession {
  user: number;
  csrf: string;
  created: number;
  used: number;
}

/** The invented users. The passwords are invented too and work only here. */
export const LOGINS = {
  admin: { username: "alex", password: "invented-admin-word" },
  resident: { username: "sam", password: "invented-resident-word" },
  temporary: { username: "kim", password: "invented-temporary-word" },
  inactive: { username: "robin", password: "invented-inactive-word" },
};

class Refusal extends Error {
  readonly status: number;
  readonly code: ErrorCode;
  readonly fields: Record<string, string> | undefined;
  readonly headers: Record<string, string>;

  constructor(
    status: number,
    code: ErrorCode,
    fields?: Record<string, FieldCode>,
    headers: Record<string, string> = {},
  ) {
    super(code);
    this.status = status;
    this.code = code;
    this.fields = fields;
    this.headers = headers;
  }
}

const invalid = (fields: Record<string, FieldCode>) => new Refusal(422, "invalid", fields);

type Rule = (value: unknown) => FieldCode | null;

const text =
  (min: number, max: number): Rule =>
  (value) => {
    if (typeof value !== "string") return "invalid";
    const length = [...value].length;
    if (length < min) return "too_short";
    return length > max ? "too_long" : null;
  };
const password = text(12, 128);
const displayName: Rule = (value) => text(1, 60)(typeof value === "string" ? value.trim() : value);
const role: Rule = (value) => (value === "admin" || value === "resident" ? null : "invalid");
const flag: Rule = (value) => (typeof value === "boolean" ? null : "invalid");
const anyText = text(0, 1000);
/** The comment as it is stored. */
const commentText = (typed: string) => typed.trim().replaceAll("\r\n", "\n");
const comment: Rule = (value) => {
  if (typeof value !== "string") return "invalid";
  // Lines and tabs are allowed, but no other control characters.
  const wrong = /(?![\n\t])[\p{Cc}\p{Cs}]/u.test(commentText(value));
  return text(1, 2000)(value.trim()) ?? (wrong ? "invalid" : null);
};
const integer: Rule = (value) => (Number.isInteger(value) ? null : "invalid");
const oneOf =
  (values: readonly string[]): Rule =>
  (value) =>
    values.includes(value as string) ? null : "invalid";
const number =
  (min: number, max: number, step: number): Rule =>
  (value) => {
    const fits = typeof value === "number" && value >= min && value <= max;
    return fits && Number.isInteger(Math.round((value / step) * 1e6) / 1e6) ? null : "invalid";
  };
const username: Rule = (value) =>
  text(3, 32)(value) ?? (/^[a-z0-9._-]+$/i.test(value as string) ? null : "invalid");

export class MockApi {
  /** Set this in a test, and every request gets this answer: 503, or no answer at all. */
  failure: "unavailable" | null = null;
  /** For example `/api/rooms`. Requests for it get no answer, like from a very slow server. */
  silentPath: string | null = null;
  /** For example `GET /api/rooms`, in the order of the requests. */
  readonly requests: string[] = [];
  /** A test can change these rooms, for example make a sensor silent. */
  rooms: SimulatedRoom[] = [];
  /** Sorted by ID, the newest first. */
  tickets: TicketWithHistory[] = [];

  #shift = START - Date.now();
  #users: Account[] = [];
  #sessions = new Map<string, OpenSession>();
  /** The users who have logged in with each browser, by the token of the browser. */
  #devices = new Map<string, Set<number>>();
  #failedLogins: { name: string; device: string | null; time: number }[] = [];
  #audit: AuditEntry[] = [];

  constructor() {
    this.reset();
  }

  /** Everything as at the start. */
  reset() {
    this.failure = null;
    this.silentPath = null;
    this.requests.length = 0;
    this.rooms = structuredClone([...ROOMS]);
    this.#shift = START - Date.now();
    this.#sessions.clear();
    this.#devices.clear();
    this.#failedLogins = [];
    const user = (id: number, login: keyof typeof LOGINS, name: string, change = {}): Account => ({
      id,
      ...LOGINS[login],
      display_name: name,
      role: "resident",
      active: true,
      must_change_password: false,
      created_at: iso(START - (40 - id) * DAY),
      last_login_at: iso(START - id * 5 * 60 * MINUTE),
      ...change,
    });
    this.#users = [
      user(1, "admin", "Alex", { role: "admin" }),
      user(2, "resident", "Sam"),
      user(3, "temporary", "Kim", { must_change_password: true, last_login_at: null }),
      user(4, "inactive", "Robin", { active: false, last_login_at: iso(START - 21 * DAY) }),
    ];
    this.#audit = inventedAudit();
    this.tickets = inventedTickets();
  }

  ticket(id: number): TicketWithHistory {
    return this.tickets.find((one) => one.id === id) as TicketWithHistory;
  }

  /** As if the worker had closed the ticket, because the room is dry again. */
  closeBySystem(id: number) {
    this.#change(this.ticket(id), null, { version: 0, status: "closed" });
  }

  /** As if this person had done it somewhere else. */
  reopen(id: number, name: keyof typeof LOGINS, reason: string) {
    const user = this.#users.find((one) => one.username === LOGINS[name].username) as Account;
    this.#reopen(this.ticket(id), user, { version: this.ticket(id).version, reason });
  }

  room(name: string): SimulatedRoom {
    return this.rooms.find((one) => one.name === name) as SimulatedRoom;
  }

  now() {
    return Date.now() + this.#shift;
  }

  /** Lets time pass, without waiting. */
  advance(milliseconds: number) {
    this.#shift += milliseconds;
  }

  /** For tests that do not test the login itself. Returns the value of the cookie. */
  openSession(name: keyof typeof LOGINS): string {
    const user = this.#users.find((one) => one.username === LOGINS[name].username) as Account;
    return this.#startSession(user, "").token;
  }

  /** The browser gets a new cookie for its device, unless it already has one from us. */
  #startSession(user: Account, oldDevice: string) {
    const token = randomUUID();
    const users = this.#devices.get(oldDevice);
    const device = users ? oldDevice : randomUUID();
    this.#devices.set(device, new Set(users).add(user.id));
    const time = this.now();
    const session = { user: user.id, csrf: randomUUID(), created: time, used: time };
    this.#sessions.set(token, session);
    return {
      token,
      answer: {
        body: sessionBody(user, session),
        cookies: [cookie(COOKIE, token, 30 * DAY), cookie(DEVICE_COOKIE, device, 180 * DAY)],
      },
    };
  }

  endAllSessions() {
    this.#sessions.clear();
  }

  /** As if another tab had logged in again. */
  renewCsrfTokens() {
    for (const session of this.#sessions.values()) session.csrf = randomUUID();
  }

  async handle(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const route = `${request.method} ${url.pathname}`;
    this.requests.push(route);
    if (url.pathname === this.silentPath) await new Promise(() => {});
    try {
      if (this.failure) throw new Refusal(503, this.failure);
      const { status = 200, body, cookies = [] } = await this.#answer(request, url);
      const headers = new Headers(COMMON_HEADERS);
      for (const one of cookies) headers.append("Set-Cookie", one);
      return new Response(body === undefined ? null : JSON.stringify(body), { status, headers });
    } catch (error) {
      if (!(error instanceof Refusal)) throw error;
      const { code, fields } = error;
      const body = { error: { code, message: `Mock: ${code}`, ...(fields && { fields }) } };
      const headers: Record<string, string> = { ...COMMON_HEADERS, ...error.headers };
      // After a login that failed, nobody is logged in. Other websites cannot do this.
      const failedLogin = route === "POST /api/session" && code !== "csrf";
      if (failedLogin && readCookie(request, COOKIE)) headers["Set-Cookie"] = cookie(COOKIE, "", 0);
      return new Response(JSON.stringify(body), { status: error.status, headers });
    }
  }

  async #answer(request: Request, url: URL): Promise<Answer> {
    const { method } = request;
    const path = url.pathname.replace(/^\/api/, "");
    const route = `${method} ${path}`;
    if (route === "GET /health") return { body: { status: "ok" } };
    if (method !== "GET" && request.headers.get("Origin") !== url.origin) {
      throw new Refusal(403, "csrf");
    }
    if (route === "POST /session") {
      const old = this.#sessionOf(request);
      if (old) this.#endSession(old);
      return this.#login(request, await readBody(request, LOGIN));
    }

    const current = this.#sessionOf(request);
    if (!current) throw new Refusal(401, "not_logged_in");
    const { user, session } = current;
    if (method !== "GET" && request.headers.get("X-CSRF-Token") !== session.csrf) {
      throw new Refusal(403, "csrf");
    }
    if (route === "GET /session") return { body: sessionBody(user, session) };
    if (route === "DELETE /session") {
      this.#endSession(current);
      return { status: 204, cookies: [cookie(COOKIE, "", 0)] };
    }
    if (route === "PUT /me/password") {
      const body = await readBody(request, OWN_PASSWORD);
      if (body.current_password !== user.password) throw new Refusal(401, "wrong_login");
      const field = "new_password";
      if (body[field] === user.password) throw invalid({ [field]: "invalid" });
      user.password = body.new_password;
      user.must_change_password = false;
      this.#endSessions(user.id);
      this.#forgetDevices(user.id);
      this.#log(user, "password.changed", `user:${user.id}`);
      return this.#startSession(user, "").answer; // new cookies, also for the same person
    }
    if (user.must_change_password) throw new Refusal(403, "password_change_required");

    if (route === "GET /rooms") {
      const now = this.now();
      return { body: { items: this.#roomList(), server_time: iso(now) } };
    }
    if (/^\/tickets(\/|$)/.test(path)) return this.#answerTicket(request, url, user);
    if (route === "GET /people") {
      const active = this.#users.filter((one) => one.active);
      return { body: { items: active.map(({ id, display_name }) => ({ id, display_name })) } };
    }
    const historyOf = /^GET \/rooms\/(\d+)\/history$/.exec(route)?.[1];
    if (historyOf) {
      const range = url.searchParams.get("range");
      if (!isRange(range)) throw invalid({ range: "invalid" });
      const room = this.rooms.find((one) => one.id === Number(historyOf));
      if (!room) throw new Refusal(404, "not_found");
      return { body: simulatedHistory(room, range, this.now()) };
    }

    const limitsOf = /^PUT \/rooms\/(\d+)\/limits$/.exec(route)?.[1];
    if (!limitsOf && !/^\/(users|audit-log)(\/|$)/.test(path)) throw new Refusal(404, "not_found");
    if (user.role !== "admin") throw new Refusal(403, "forbidden");
    if (limitsOf) {
      const body = await readBody(request, NEW_LIMITS);
      return this.#setLimits(user, Number(limitsOf), body);
    }
    if (route === "GET /audit-log") return { body: this.#auditPage(url.searchParams) };
    if (route === "GET /users") return { body: { items: this.#users.map(publicUser) } };
    if (route === "POST /users") {
      return this.#createUser(user, await readBody(request, NEW_USER));
    }
    const [, id, rest] = /^\/users\/(\d+)(\/password)?$/.exec(path) ?? [];
    const target = this.#users.find((one) => one.id === Number(id));
    if (!target) throw new Refusal(404, "not_found");
    if (method === "PATCH" && !rest) {
      return this.#changeUser(user, target, await readBody(request, USER_CHANGE, true));
    }
    if (method === "PUT" && rest) {
      target.password = (await readBody(request, NEW_PASSWORD)).password;
      target.must_change_password = true;
      this.#endSessions(target.id);
      this.#forgetDevices(target.id);
      this.#log(user, "password.reset", `user:${target.id}`);
      return { status: 204 };
    }
    throw new Refusal(404, "not_found");
  }

  /** A browser that this user has logged in with before has its own limit. */
  #login(request: Request, body: { username: string; password: string }): Answer {
    const time = this.now();
    const name = body.username.toLowerCase();
    const user = this.#users.find((one) => one.username === name);
    const token = readCookie(request, DEVICE_COOKIE);
    const users = this.#devices.get(token);
    const device = user && users?.has(user.id) ? token : null;
    const recent = this.#failedLogins.filter(
      (login) => login.name === name && login.device === device && login.time > time - 15 * MINUTE,
    );
    if (recent[0] && recent.length >= (device ? 10 : 5)) {
      const seconds = Math.ceil((recent[0].time + 15 * MINUTE - time) / 1000);
      throw new Refusal(429, "too_many_attempts", undefined, { "Retry-After": String(seconds) });
    }
    if (!user?.active || user.password !== body.password) {
      this.#failedLogins.push({ name, device, time });
      // What was typed is only stored if it is a user. It could be a password in the wrong field.
      if (user) this.#log(null, "login.failed", `user:${user.id}`, { username: name });
      else this.#log(null, "login.failed", null);
      throw new Refusal(401, "wrong_login");
    }
    user.last_login_at = iso(time);
    this.#log(user, "login.succeeded", `user:${user.id}`);
    return this.#startSession(user, token).answer;
  }

  #endSession({ user, token }: { user: Account; token: string }) {
    this.#sessions.delete(token);
    this.#log(user, "logout", `user:${user.id}`);
  }

  #sessionOf(request: Request) {
    const token = readCookie(request, COOKIE);
    const session = this.#sessions.get(token);
    const time = this.now();
    const alive = session && time - session.used < 7 * DAY && time - session.created < 30 * DAY;
    const user = alive && this.#users.find((one) => one.id === session.user && one.active);
    if (!user) return null;
    session.used = time;
    return { user, session, token };
  }

  #createUser(admin: Account, body: NewUser): Answer {
    const name = body.username.toLowerCase();
    if (this.#users.some((one) => one.username === name)) throw new Refusal(409, "username_taken");
    const user: Account = {
      id: this.#users.length + 1,
      username: name,
      display_name: body.display_name.trim(),
      role: body.role,
      active: true,
      must_change_password: true,
      created_at: iso(this.now()),
      last_login_at: null,
      password: body.password,
    };
    this.#users.push(user);
    this.#log(admin, "user.created", `user:${user.id}`, { username: name, role: user.role });
    return { status: 201, body: publicUser(user) };
  }

  #changeUser(admin: Account, user: Account, change: Partial<UserChange>): Answer {
    const next = { ...user, ...change };
    const admins = this.#users.filter((one) => one.active && one.role === "admin");
    const stays = next.active && next.role === "admin";
    if (admins.length === 1 && admins[0] === user && !stays) throw new Refusal(409, "last_admin");
    const changes: Record<string, unknown> = {};
    for (const key of ["display_name", "role", "active"] as const) {
      if (user[key] !== next[key]) changes[key] = [user[key], next[key]];
    }
    if (next.role !== user.role || !next.active) this.#endSessions(user.id);
    if (!next.active) this.#forgetDevices(user.id);
    Object.assign(user, next);
    if (Object.keys(changes).length) {
      const details = { username: user.username, changes };
      this.#log(admin, "user.changed", `user:${user.id}`, details);
    }
    return { body: publicUser(user) };
  }

  #roomList() {
    return simulatedRooms(this.rooms, this.now()).map((room) => {
      const open = this.tickets.find((one) => one.room.id === room.id && one.status !== "closed");
      return { ...room, open_ticket: open ? { id: open.id, number: open.number } : null };
    });
  }

  #setLimits(admin: Account, id: number, limits: HumidityLimits): Answer {
    const room = this.rooms.find((one) => one.id === id);
    if (!room) throw new Refusal(404, "not_found");
    if (limits.close_below >= limits.open_above) {
      throw invalid({ close_below: "invalid", open_above: "invalid" });
    }
    const before = room.limits ?? LIMITS;
    const changes: Record<string, unknown> = {};
    for (const key of ["open_above", "close_below", "minutes"] as const) {
      if (before[key] !== limits[key]) changes[key] = [before[key], limits[key]];
    }
    room.limits = limits;
    if (Object.keys(changes).length) {
      this.#log(admin, "room.limits_changed", `room:${id}`, { changes });
    }
    return { body: this.#roomList().find((one) => one.id === id) };
  }

  async #answerTicket(request: Request, url: URL, user: Account): Promise<Answer> {
    const [, id, rest] = /^\/api\/tickets\/(\d+)(\/comments|\/reopen)?$/.exec(url.pathname) ?? [];
    if (url.pathname === "/api/tickets" && request.method === "GET") {
      const state = url.searchParams.get("state") ?? "open";
      const rule = oneOf(["open", "closed", "all"])(state);
      if (rule) throw invalid({ state: rule });
      const wanted = this.tickets.filter(
        (one) => state === "all" || (one.status === "closed") === (state === "closed"),
      );
      const { items, next } = page(wanted, url.searchParams);
      return { body: { items: items.map(({ history: _, ...one }) => this.#timed(one)), next } };
    }
    const ticket = this.tickets.find((one) => one.id === Number(id));
    if (!ticket) throw new Refusal(404, "not_found");
    if (request.method === "GET" && !rest) return { body: this.#timed(ticket) };
    if (request.method === "PATCH" && !rest) {
      const body = await readBody(request, TICKET_CHANGE, true);
      if (body.version === undefined) throw invalid({ version: "required" });
      this.#change(ticket, user, { ...body, version: body.version });
      return { body: this.#timed(ticket) };
    }
    if (request.method === "POST" && rest === "/reopen") {
      this.#reopen(ticket, user, await readBody(request, REOPEN));
      return { body: this.#timed(ticket) };
    }
    if (request.method === "POST" && rest) {
      const body = await readBody(request, NEW_COMMENT);
      this.#addEntry(ticket, user, "comment", {}, commentText(body.text));
      return { status: 201, body: this.#timed(ticket) };
    }
    throw new Refusal(404, "not_found");
  }

  /** The times that depend on the priority and on now. */
  #timed<One extends Omit<TicketWithHistory, "history">>(ticket: One): One {
    const start = Date.parse(ticket.reopened_at ?? ticket.opened_at);
    const due = start + TARGET_HOURS[ticket.priority] * 60 * MINUTE;
    return {
      ...ticket,
      due_at: iso(due),
      overdue: ticket.status !== "closed" && this.now() > due,
    };
  }

  #change(ticket: TicketWithHistory, actor: Account | null, change: TicketChangeRequest) {
    if (actor && change.version !== ticket.version) throw new Refusal(409, "conflict");
    const changes: TicketEntry["changes"] = {};
    for (const key of ["status", "priority"] as const) {
      const next = change[key];
      if (next !== undefined && next !== ticket[key]) changes[key] = [ticket[key], next];
    }
    const before = ticket.assignee?.id ?? null;
    const { assignee_id = before } = change;
    let { assignee } = ticket;
    if (assignee_id !== before) {
      const next = this.#users.find((one) => one.id === assignee_id && one.active);
      if (assignee_id !== null && !next) throw invalid({ assignee_id: "invalid" });
      changes.assignee = [assignee?.display_name ?? null, next?.display_name ?? null];
      assignee = next ? { id: next.id, display_name: next.display_name } : null;
    }
    if (Object.keys(changes).length === 0) return;
    if (ticket.status === "closed") throw new Refusal(409, "conflict");
    ticket.status = change.status ?? ticket.status;
    ticket.priority = change.priority ?? ticket.priority;
    ticket.assignee = assignee;
    const closed = change.status === "closed";
    if (closed) ticket.closed_at = iso(this.now());
    const ids = assignee_id !== before && { assignee_id: [before, assignee_id] };
    const { highest_humidity } = ticket.details;
    this.#addEntry(ticket, actor, closed ? "closed" : "changed", changes, null, {
      ...(ids && { ids }),
      ...(closed && { highest_humidity }),
    });
  }

  #reopen(ticket: TicketWithHistory, actor: Account, { version, reason }: ReopenRequest) {
    if (version !== ticket.version || ticket.status !== "closed") {
      throw new Refusal(409, "conflict");
    }
    if (this.tickets.some((one) => one.room.id === ticket.room.id && one.status !== "closed")) {
      throw new Refusal(409, "room_has_open_ticket");
    }
    ticket.status = "in_progress";
    ticket.closed_at = null;
    ticket.reopened_at = iso(this.now());
    this.#addEntry(
      ticket,
      actor,
      "reopened",
      { status: ["closed", "in_progress"] },
      commentText(reason),
    );
  }

  #addEntry(
    ticket: TicketWithHistory,
    actor: Account | null,
    kind: TicketEntry["kind"],
    changes: TicketEntry["changes"],
    text: string | null = null,
    /** Only for the audit log. The `ids` belong to the changes. */
    { ids = {}, ...more }: { ids?: object; highest_humidity?: number } = {},
  ) {
    ticket.version += 1;
    ticket.history.push({
      id: Math.max(...this.tickets.flatMap((one) => one.history.map((entry) => entry.id))) + 1,
      time: iso(this.now()),
      actor: actor && { id: actor.id, display_name: actor.display_name },
      kind,
      changes,
      text,
    });
    this.#log(actor, `ticket.${kind === "comment" ? "commented" : kind}`, `ticket:${ticket.id}`, {
      number: ticket.number,
      room: ticket.room.name,
      ...(Object.keys(changes).length > 0 && { changes: { ...changes, ...ids } }),
      ...more,
    });
  }

  #auditPage(query: URLSearchParams) {
    return page(this.#audit, query);
  }

  #endSessions(user: number) {
    for (const [token, session] of this.#sessions) {
      if (session.user === user) this.#sessions.delete(token);
    }
  }

  #forgetDevices(user: number) {
    for (const users of this.#devices.values()) users.delete(user);
  }

  #log(actor: Account | null, action: string, target: string | null, details = {}) {
    this.#audit.unshift({
      id: this.#audit.length + 1,
      time: iso(this.now()),
      actor: actor && { id: actor.id, display_name: actor.display_name },
      action,
      target,
      details,
    });
  }
}

/** A page of a list that is sorted by ID, the newest first. */
function page<Item extends { id: number }>(all: Item[], query: URLSearchParams) {
  const limit = Number(query.get("limit") ?? 50);
  if (!Number.isInteger(limit) || limit < 1 || limit > 200) throw invalid({ limit: "invalid" });
  const before = query.get("before");
  const older = all.filter((one) => before === null || one.id < Number(before));
  const items = older.slice(0, limit);
  return { items, next: older.length > limit ? String(items.at(-1)?.id) : null };
}

interface Answer {
  status?: number;
  body?: unknown;
  cookies?: string[];
}

interface NewUser {
  username: string;
  display_name: string;
  role: Role;
  password: string;
}

interface UserChange {
  display_name: string;
  role: Role;
  active: boolean;
}

type Shape<Body> = { [Key in keyof Body]: Rule };

const LOGIN: Shape<{ username: string; password: string }> = {
  username: anyText,
  password: anyText,
};
const OWN_PASSWORD: Shape<{ current_password: string; new_password: string }> = {
  current_password: anyText,
  new_password: password,
};
const NEW_USER: Shape<NewUser> = { username, display_name: displayName, role, password };
const USER_CHANGE: Shape<UserChange> = { display_name: displayName, role, active: flag };
const NEW_PASSWORD: Shape<{ password: string }> = { password };

const NEW_LIMITS: Shape<HumidityLimits> = {
  open_above: number(30, 95, 0.1),
  close_below: number(30, 95, 0.1),
  minutes: number(5, 240, 1),
};
const TICKET_CHANGE: Shape<Required<TicketChangeRequest>> = {
  version: integer,
  status: oneOf(STATUSES),
  priority: oneOf(PRIORITIES),
  assignee_id: (value) => (value === null ? null : integer(value)),
};
const NEW_COMMENT: Shape<{ text: string }> = { text: comment };
const REOPEN: Shape<ReopenRequest> = { version: integer, reason: comment };

const COMMON_HEADERS = { "Content-Type": "application/json", "Cache-Control": "no-store" };

function readCookie(request: Request, name: string): string {
  const cookies = request.headers.get("Cookie") ?? "";
  return new RegExp(`(?:^|; )${name}=([^;]+)`).exec(cookies)?.[1] ?? "";
}

function cookie(name: string, value: string, age: number): string {
  return `${name}=${value}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=${age / 1000}`;
}

async function readBody<Body>(request: Request, shape: Shape<Body>): Promise<Body>;
async function readBody<Body>(
  request: Request,
  shape: Shape<Body>,
  partial: true,
): Promise<Partial<Body>>;
async function readBody<Body>(request: Request, shape: Shape<Body>, partial = false) {
  let body: Record<string, unknown>;
  try {
    body = await request.json();
  } catch {
    throw new Refusal(400, "bad_request");
  }
  const rules = shape as Record<string, Rule>;
  const problems: Record<string, FieldCode> = {};
  for (const key of Object.keys(body)) if (!rules[key]) problems[key] = "invalid";
  for (const [key, rule] of Object.entries(rules)) {
    if (partial && !(key in body)) continue;
    const problem = key in body ? rule(body[key]) : "required";
    if (problem) problems[key] = problem;
  }
  if (Object.keys(problems).length) throw invalid(problems);
  return body;
}

function sessionBody(user: Account, session: OpenSession): Session {
  const { id, username, display_name, role, must_change_password } = user;
  return {
    user: { id, username, display_name, role, must_change_password },
    csrf_token: session.csrf,
  };
}

function publicUser({ password: _, ...user }: Account): User {
  return user;
}

/** Enough entries for two pages. */
function inventedAudit(): AuditEntry[] {
  const alex = { id: 1, display_name: "Alex" };
  const sam = { id: 2, display_name: "Sam" };
  const story: Omit<AuditEntry, "id" | "time">[] = [
    { actor: sam, action: "login.succeeded", target: "user:2", details: {} },
    { actor: null, action: "login.failed", target: "user:2", details: { username: "sam" } },
    {
      actor: alex,
      action: "user.created",
      target: "user:3",
      details: { username: "kim", role: "resident" },
    },
    {
      actor: alex,
      action: "user.changed",
      target: "user:4",
      details: { username: "robin", changes: { active: [true, false] } },
    },
    { actor: alex, action: "login.succeeded", target: "user:1", details: {} },
    { actor: sam, action: "logout", target: "user:2", details: {} },
    { actor: null, action: "password.reset", target: "user:1", details: {} },
    { actor: sam, action: "password.changed", target: "user:2", details: {} },
    {
      actor: null,
      action: "ticket.opened",
      target: "ticket:57",
      details: { number: "INC-000057", room: "bathroom" },
    },
    {
      actor: sam,
      action: "ticket.changed",
      target: "ticket:57",
      details: {
        number: "INC-000057",
        room: "bathroom",
        changes: {
          status: ["new", "in_progress"],
          assignee: [null, "Sam"],
          assignee_id: [null, 2],
        },
      },
    },
    {
      actor: alex,
      action: "room.limits_changed",
      target: "room:7",
      details: { changes: { open_above: [65, 67.5], minutes: [30, 45] } },
    },
  ];
  const length = 64;
  return Array.from({ length }, (_, index) => {
    const entry = story[index % story.length] as (typeof story)[number];
    return { id: length - index, time: iso(START - (index + 1) * 7.3 * 60 * MINUTE), ...entry };
  });
}
