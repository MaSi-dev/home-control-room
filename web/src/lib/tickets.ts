import type {
  Page,
  Priority,
  Ticket,
  TicketEntry,
  TicketStatus,
  TicketWithHistory,
} from "../api/types.ts";

export const STATUSES: readonly TicketStatus[] = ["new", "in_progress", "on_hold", "closed"];
export const PRIORITIES: readonly Priority[] = ["critical", "high", "medium", "low"];

/** What a person has seen: all entries up to this ID. */
export function newestEntry(ticket: TicketWithHistory): number {
  return ticket.history.at(-1)?.id ?? 0;
}

/**
 * Whether the history has a new entry of this person: after the ID `after`, and with this text.
 * An answer can get lost after the server has saved a change. Then only this tells us.
 */
export function hasOwnEntry(
  ticket: TicketWithHistory,
  person: number,
  after: number,
  kinds: readonly TicketEntry["kind"][],
  text: string | null = null,
): boolean {
  return ticket.history.some(
    (one) =>
      one.id > after && one.actor?.id === person && kinds.includes(one.kind) && one.text === text,
  );
}

/**
 * Loads the list again, at least as far as it was `shown`. An old ticket can have changed too.
 * `load` gets where a page begins, as in the API.
 */
export async function loadAgain(
  load: (before: string | null) => Promise<Page<Ticket>>,
  shown: Page<Ticket> | null,
): Promise<Page<Ticket>> {
  const last = shown?.items.at(-1)?.id ?? Number.POSITIVE_INFINITY;
  let { items, next } = await load(null);
  while (next !== null && Number(next) > last) {
    const older = await load(next);
    items = [...items, ...older.items];
    next = older.next;
  }
  return { items, next };
}
