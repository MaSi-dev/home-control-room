import type { Page, Priority, Ticket, TicketStatus } from "../api/types.ts";

export const STATUSES: readonly TicketStatus[] = ["new", "in_progress", "on_hold", "closed"];
export const PRIORITIES: readonly Priority[] = ["critical", "high", "medium", "low"];

/**
 * A fresh first page, together with the older tickets that were already loaded. The list is
 * sorted by ID, the newest first.
 */
export function withFreshPage(shown: Page<Ticket> | null, fresh: Page<Ticket>): Page<Ticket> {
  const last = fresh.items.at(-1);
  // Without a next page, the fresh one has everything.
  if (!shown || fresh.next === null || !last) return fresh;
  const older = shown.items.filter((ticket) => ticket.id < last.id);
  return older.length ? { items: [...fresh.items, ...older], next: shown.next } : fresh;
}
