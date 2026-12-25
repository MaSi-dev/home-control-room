import type { Page, Priority, Ticket, TicketStatus } from "../api/types.ts";

export const STATUSES: readonly TicketStatus[] = ["new", "in_progress", "on_hold", "closed"];
export const PRIORITIES: readonly Priority[] = ["critical", "high", "medium", "low"];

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
