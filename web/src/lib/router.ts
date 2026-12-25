import type { HistoryRange } from "../api/types.ts";
import { createStore } from "./store.ts";

/**
 * The page is in the part of the address after `#`. The server never sees it, so it only has to
 * know `/`, and a login never loses the page.
 */
export type Route =
  | { page: "overview" }
  | { page: "room"; id: number; range: HistoryRange }
  | { page: "users" }
  | { page: "audit" }
  | { page: "account" }
  | { page: "not_found" };

export const RANGES: readonly HistoryRange[] = ["24h", "7d", "30d"];

export function parseRoute(hash: string): Route {
  const [path = "", query = ""] = hash.replace(/^#\/?/, "").split("?");
  const parts = path.split("/").filter(Boolean);
  const [page, id] = parts;
  if (page === undefined) return { page: "overview" };
  if (page === "rooms" && parts.length === 2 && /^[1-9]\d{0,15}$/.test(id ?? "")) {
    const wanted = new URLSearchParams(query).get("range");
    return {
      page: "room",
      id: Number(id),
      range: RANGES.find((range) => range === wanted) ?? "24h",
    };
  }
  if (parts.length === 1 && (page === "users" || page === "audit" || page === "account")) {
    return { page };
  }
  return { page: "not_found" };
}

export function href(route: Route): string {
  switch (route.page) {
    case "room":
      return `#/rooms/${route.id}${route.range === "24h" ? "" : `?range=${route.range}`}`;
    case "users":
    case "audit":
    case "account":
      return `#/${route.page}`;
    default:
      return "#/";
  }
}

export const route = createStore<Route>({ page: "overview" });

/** How far each page was scrolled when it was left. */
export const scrollPositions = new Map<Route["page"], number>();

/** Follows the address from now on. */
export function startRouter() {
  const update = () => {
    const next = parseRoute(location.hash);
    const before = route.get();
    // The same page again must not look like a change.
    if (href(next) === href(before) && next.page === before.page) return;
    if (next.page !== before.page) scrollPositions.set(before.page, scrollY);
    route.set(next);
  };
  update();
  addEventListener("hashchange", update);
  addEventListener("popstate", update);
}

/** A change inside the page, for example another range. "Back" should leave the page. */
export function replaceRoute(next: Route) {
  history.replaceState(null, "", href(next));
  route.set(next);
}
