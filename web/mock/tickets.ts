import type { Priority, TicketEntry, TicketWithHistory } from "../src/api/types.ts";
import { iso, LIMITS, START } from "./simulation.ts";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;

/** From the opening, or the last reopening, until the target time. */
export const TARGET_HOURS: Record<Priority, number> = { critical: 4, high: 8, medium: 24, low: 72 };

/**
 * Invented tickets, the newest first: two are open, and the closed ones are enough for two pages.
 * `due_at` and `overdue` are calculated for each answer.
 */
export function inventedTickets(): TicketWithHistory[] {
  const alex = { id: 1, display_name: "Alex" };
  const sam = { id: 2, display_name: "Sam" };
  let entries = 0;

  function entry(time: number, more: Partial<TicketEntry>): TicketEntry {
    entries += 1;
    const plain = { actor: null, kind: "opened", changes: {}, text: null } as const;
    return { id: entries, time: iso(time), ...plain, ...more };
  }

  function ticket(
    id: number,
    room: TicketWithHistory["room"],
    opened: number,
    highest: number,
    more: Partial<TicketWithHistory> = {},
  ): TicketWithHistory {
    const history = [entry(opened, {}), ...(more.history ?? [])];
    return {
      id,
      number: `INC-${String(id).padStart(6, "0")}`,
      kind: "humidity",
      room,
      status: "new",
      priority: "medium",
      assignee: null,
      opened_at: iso(opened),
      due_at: iso(opened),
      overdue: false,
      reopened_at: null,
      closed_at: null,
      details: { ...LIMITS, highest_humidity: highest },
      ...more,
      version: history.length,
      history,
    };
  }

  const tickets: TicketWithHistory[] = [];
  const bathroom = { id: 3, name: "bathroom" };
  for (let id = 1; id <= 55; id++) {
    const opened = START - (58 - id) * 13 * HOUR;
    const closed = opened + (70 + ((id * 37) % 90)) * MINUTE;
    const kitchen = id % 5 === 0;
    tickets.push(
      ticket(id, kitchen ? { id: 5, name: "kitchen" } : bathroom, opened, 68 + ((id * 7) % 20), {
        status: "closed",
        closed_at: iso(closed),
        history: [entry(closed, { kind: "closed", changes: { status: ["new", "closed"] } })],
      }),
    );
  }

  const cellar = START - 27 * HOUR;
  tickets.push(
    ticket(56, { id: 7, name: "wine_cellar" }, cellar, 71.4, {
      status: "on_hold",
      priority: "high",
      assignee: alex,
      history: [
        entry(cellar + 2 * HOUR, {
          actor: alex,
          kind: "changed",
          changes: {
            status: ["new", "on_hold"],
            priority: ["medium", "high"],
            assignee: [null, "Alex"],
          },
        }),
      ],
    }),
  );
  const shower = START - 4 * HOUR;
  tickets.push(
    ticket(57, bathroom, shower, 81.7, {
      status: "in_progress",
      assignee: sam,
      history: [
        entry(shower + 12 * MINUTE, {
          actor: sam,
          kind: "changed",
          changes: { status: ["new", "in_progress"], assignee: [null, "Sam"] },
        }),
        entry(shower + 14 * MINUTE, {
          actor: sam,
          kind: "comment",
          text: "The window is open now.\nI will look again after lunch.",
        }),
      ],
    }),
  );
  return tickets.reverse();
}
