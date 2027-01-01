import { ApiError } from "../../src/api/client.ts";
import type {
  AuditEntry,
  Person,
  Priority,
  SessionUser,
  TicketEntry,
  TicketStatus,
  TicketWithHistory,
} from "../../src/api/types.ts";
import { createStore } from "../../src/lib/store.ts";
import { DAY, type Demo, demo, HOUR, HUMID_ROOM, iso, LIMITS, MINUTE, nowAt } from "./demo.ts";

/**
 * Tickets and the audit log of the demo. They only live in this tab: what a person changes is there
 * until the page is loaded again, or until the demo bar chooses another time or state.
 */

const ALEX: Person = { id: 1, display_name: "Alex" };
const SAM: Person = { id: 2, display_name: "Sam" };
export const PEOPLE: readonly Person[] = [ALEX, SAM];
/** Invented, and only for this prototype. */
export const LOGIN = { username: "alex", password: "example-password" };
export const ME: SessionUser = {
  ...ALEX,
  username: LOGIN.username,
  role: "admin",
  must_change_password: false,
};

/** As in the real app. */
export const TARGET_HOURS: Record<Priority, number> = { critical: 4, high: 8, medium: 24, low: 72 };

interface Desk {
  tickets: TicketWithHistory[];
  audit: AuditEntry[];
}

type Step = Omit<TicketEntry, "id" | "time"> & { after: number };

const number = (id: number) => `INC-${String(id).padStart(6, "0")}`;
const opening: Step = { after: 0, actor: null, kind: "opened", changes: {}, text: null };

function ticketOf(props: {
  id: number;
  room: [id: number, name: string];
  priority: Priority;
  opened: number;
  highest: number;
  steps?: Step[];
}): TicketWithHistory {
  const { id, room, priority, opened, highest, steps = [] } = props;
  const history = [opening, ...steps].map(({ after, ...step }, index) => ({
    ...step,
    id: id * 100 + index,
    time: iso(opened + after),
  }));
  const closed = steps.find((step) => step.kind === "closed");
  const taken = steps.find((step) => step.changes.assignee)?.actor ?? null;
  return {
    id,
    number: number(id),
    kind: "humidity",
    room: { id: room[0], name: room[1] },
    status: closed ? "closed" : "new",
    priority,
    assignee: taken,
    opened_at: iso(opened),
    due_at: iso(opened + TARGET_HOURS[priority] * HOUR),
    overdue: false,
    reopened_at: null,
    closed_at: closed ? iso(opened + closed.after) : null,
    version: 1,
    details: { ...LIMITS, highest_humidity: highest },
    history,
  };
}

const take = (after: number, actor: Person): Step => ({
  after,
  actor,
  kind: "changed",
  changes: { status: ["new", "in_progress"], assignee: [null, actor.display_name] },
  text: null,
});
/** `text` is a name in `texts.ts`, so that the invented comments follow the language. */
const say = (after: number, actor: Person, text: string): Step => ({
  after,
  actor,
  kind: "comment",
  changes: {},
  text,
});
const dry = (after: number, from: TicketStatus): Step => ({
  after,
  actor: null,
  kind: "closed",
  changes: { status: [from, "closed"] },
  text: null,
});

function deskAt({ time, air }: Demo): Desk {
  const now = nowAt(time);
  const midnight = new Date(2030, 5, 15).getTime();
  const tickets = [
    ticketOf({
      id: 56,
      room: [2, "bedroom"],
      priority: "medium",
      opened: midnight - 2 * DAY + 6.7 * HOUR,
      highest: 69,
      steps: [
        take(35 * MINUTE, SAM),
        say(38 * MINUTE, SAM, "aired"),
        dry(3.4 * HOUR, "in_progress"),
      ],
    }),
    ticketOf({
      id: 55,
      room: [1, "living_room"],
      priority: "low",
      opened: midnight - 5 * DAY + 19.2 * HOUR,
      highest: 67,
      steps: [dry(5.1 * HOUR, "new")],
    }),
    ticketOf({
      id: 54,
      room: [HUMID_ROOM, "bathroom"],
      priority: "high",
      opened: midnight - 8 * DAY + 8.1 * HOUR,
      highest: 84,
      steps: [
        take(9.2 * HOUR, ALEX),
        say(9.3 * HOUR, ALEX, "towels"),
        dry(11.5 * HOUR, "in_progress"),
      ],
    }),
  ];
  if (air === "humid") {
    tickets.unshift(
      ticketOf({
        id: 57,
        room: [HUMID_ROOM, "bathroom"],
        priority: "high",
        opened: now - 18 * MINUTE,
        highest: 81,
      }),
    );
  }

  const entry = (at: number, action: string, more: Partial<AuditEntry> = {}): AuditEntry => ({
    id: at,
    time: iso(at),
    actor: null,
    action,
    target: null,
    details: {},
    ...more,
  });
  const audit = [
    ...tickets.flatMap((ticket) =>
      ticket.history.map((one) => auditOf(ticket, one, Date.parse(one.time))),
    ),
    entry(midnight + 6.4 * HOUR, "login.succeeded", { actor: ALEX, target: "user:1" }),
    entry(midnight - 4.2 * HOUR, "login.succeeded", { actor: SAM, target: "user:2" }),
    entry(midnight - 4.25 * HOUR, "login.failed", { details: { username: "sam" } }),
    entry(midnight - 1.6 * DAY, "room.limits_changed", {
      actor: ALEX,
      target: "room:2",
      details: { changes: { open_above: [68, 65], close_below: [62, 60] } },
    }),
  ];
  return { tickets, audit: audit.sort((a, b) => b.id - a.id) };
}

const ACTIONS: Record<TicketEntry["kind"], string> = {
  opened: "ticket.opened",
  changed: "ticket.changed",
  comment: "ticket.commented",
  closed: "ticket.closed",
  reopened: "ticket.reopened",
};

/** The log never repeats what a person has typed, as in the real app. */
function auditOf(ticket: TicketWithHistory, entry: TicketEntry, id: number): AuditEntry {
  const { actor, kind, changes, time } = entry;
  const details = {
    number: ticket.number,
    ...(kind === "opened" && { room: ticket.room.name }),
    ...(Object.keys(changes).length > 0 && { changes }),
  };
  return { id, time, actor, action: ACTIONS[kind], target: `ticket:${ticket.id}`, details };
}

export const desk = createStore<Desk>(deskAt(demo.get()));
export const signedIn = createStore(new URLSearchParams(location.search).get("signed") !== "out");

let { time, air } = demo.get();
demo.subscribe(() => {
  const next = demo.get();
  if (next.time === time && next.air === air) return;
  ({ time, air } = next);
  desk.set(deskAt(next));
});

/** An answer takes a moment, and without a connection there is none. */
async function answer() {
  await new Promise((resolve) => setTimeout(resolve, 250));
  if (demo.get().air === "lost") throw new ApiError("network");
}

export async function login(username: string, password: string) {
  await answer();
  if (username !== LOGIN.username || password !== LOGIN.password) throw new ApiError("wrong_login");
  signedIn.set(true);
}

function write(
  id: number,
  change: Partial<TicketWithHistory>,
  entry: Pick<TicketEntry, "kind" | "changes" | "text">,
) {
  const { tickets, audit } = desk.get();
  const ticket = tickets.find((one) => one.id === id);
  if (!ticket) throw new ApiError("not_found");
  const last = Math.max(...tickets.flatMap((one) => one.history.map(({ id }) => id)));
  const added = { ...entry, id: last + 1, actor: ALEX, time: iso(nowAt(demo.get().time)) };
  const next = { ...ticket, ...change, history: [...ticket.history, added] };
  desk.set({
    tickets: tickets.map((one) => (one === ticket ? next : one)),
    audit: [auditOf(next, added, (audit[0]?.id ?? 0) + 1), ...audit],
  });
}

export interface Change {
  status: TicketStatus;
  priority: Priority;
  assignee: Person | null;
}

export async function changeTicket(ticket: TicketWithHistory, wanted: Change) {
  await answer();
  const { status, priority, assignee } = wanted;
  const changes: TicketEntry["changes"] = {};
  if (status !== ticket.status) changes.status = [ticket.status, status];
  if (priority !== ticket.priority) changes.priority = [ticket.priority, priority];
  if (assignee?.id !== ticket.assignee?.id) {
    changes.assignee = [ticket.assignee?.display_name ?? null, assignee?.display_name ?? null];
  }
  const start = Date.parse(ticket.reopened_at ?? ticket.opened_at);
  const closed = status === "closed";
  write(
    ticket.id,
    {
      ...wanted,
      version: ticket.version + 1,
      due_at: iso(start + TARGET_HOURS[priority] * HOUR),
      closed_at: closed ? iso(nowAt(demo.get().time)) : null,
    },
    { kind: closed ? "closed" : "changed", changes, text: null },
  );
}

export async function comment(id: number, text: string) {
  await answer();
  write(id, {}, { kind: "comment", changes: {}, text });
}

export async function reopen(ticket: TicketWithHistory, reason: string) {
  await answer();
  const now = nowAt(demo.get().time);
  write(
    ticket.id,
    {
      status: "in_progress",
      version: ticket.version + 1,
      reopened_at: iso(now),
      closed_at: null,
      due_at: iso(now + TARGET_HOURS[ticket.priority] * HOUR),
    },
    { kind: "reopened", changes: { status: ["closed", "in_progress"] }, text: reason },
  );
}
