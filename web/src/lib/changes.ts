import type { Priority, Role, TicketStatus, User } from "../api/types.ts";
import type { Dictionary } from "../i18n/en.ts";
import type { Format } from "./format.ts";
import { roomName } from "./rooms.ts";

/** The name of a field in the audit log and in the history of a ticket. */
export function fieldName(t: Dictionary, key: string): string {
  return Object.hasOwn(t.audit.details, key)
    ? t.audit.details[key as keyof typeof t.audit.details]
    : key;
}

/**
 * Two people can have the same name, and a name can change. Then the user name, which is unique
 * and stays, says who it is.
 */
export function personName(users: readonly User[], id: number, name: string): string {
  const user = users.find((one) => one.id === id);
  const clear = users.every((one) => (one.display_name === name) === (one.id === id));
  return !user || clear ? name : `${name} (${user.username})`;
}

/** A change is written as `[before, after]`. A newer server could know more than we do. */
export function valueText(t: Dictionary, format: Format, key: string, value: unknown): string {
  if (Array.isArray(value)) {
    return value.map((one) => valueText(t, format, key, one)).join(" → ");
  }
  if (typeof value === "boolean") return value ? t.audit.yes : t.audit.no;
  if (typeof value === "number" && /^(open_above|close_below|highest_humidity)$/.test(key)) {
    return format.limit(value);
  }
  if (typeof value === "object" && value !== null) return JSON.stringify(value);
  if (key === "assignee") return value ? String(value) : t.tickets.nobody;
  if (key === "room") return roomName(String(value), t.roomNames);
  const names = {
    role: t.users.roles satisfies Record<Role, string>,
    status: t.tickets.status satisfies Record<TicketStatus, string>,
    priority: t.tickets.priority satisfies Record<Priority, string>,
  };
  const text = String(value ?? "–");
  const known: Record<string, string> = Object.hasOwn(names, key)
    ? names[key as keyof typeof names]
    : {};
  return Object.hasOwn(known, text) ? (known[text] ?? text) : text;
}
