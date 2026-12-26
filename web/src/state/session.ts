import { ApiError, createClient, type FailureCode } from "../api/client.ts";
import type { Session, SessionUser } from "../api/types.ts";
import { startPolling } from "../lib/poll.ts";
import { replaceRoute, scrollPositions } from "../lib/router.ts";
import { createStore } from "../lib/store.ts";
import { clearRooms, REFRESH } from "./rooms.ts";

export type SessionState =
  | { status: "loading" }
  /** Nobody knows yet whether we are logged in. */
  | { status: "unreachable"; code: FailureCode }
  | { status: "anonymous"; expired: boolean }
  | { status: "active"; session: Session };

export const sessionState = createStore<SessionState>({ status: "loading" });

/**
 * Not null while the tab hides everything private, but keeps it. The tab was away, and could have
 * missed that somebody else logged in. `checking`: the server has not answered yet. Otherwise it
 * is the reason why nobody can say who is logged in.
 */
export const coverState = createStore<null | "checking" | FailureCode>(null);

/** Counts how often the tab went away. */
let absences = 0;

/**
 * All tabs share one cookie, so a login in one tab changes the person in every tab. The message
 * says only what happened, never who it was. Other tabs ask the server.
 */
type TabMessage = "login" | "logout" | "password";
let tabs: BroadcastChannel | null = null;

/** The person whose data this tab has shown last, also after the logout. */
let person: string | null = null;

/** Another role counts as another person, because it may see other things. */
export function personOf({ id, role }: SessionUser): string {
  return `${id} ${role}`;
}

export const api = createClient({
  fetch: (input, init) => fetch(input, init),
  onSession(session, reason) {
    if (session) {
      const next = personOf(session.user);
      if (person !== null && person !== next) {
        clearRooms();
        scrollPositions.clear();
        replaceRoute({ page: "overview" });
      }
      person = next;
      sessionState.set({ status: "active", session });
    } else {
      clearRooms();
      sessionState.set({ status: "anonymous", expired: reason === "expired" });
    }
    if (reason === "login" || reason === "logout" || reason === "password") {
      tabs?.postMessage(reason satisfies TabMessage);
    }
  },
});

/** Asks the server who we are. Without an answer, nothing private is shown. */
export async function checkSession() {
  try {
    await api.loadSession();
  } catch (error) {
    clearRooms();
    sessionState.set({ status: "unreachable", code: codeOf(error) });
  }
}

function codeOf(error: unknown): FailureCode {
  return error instanceof ApiError ? error.code : "unexpected";
}

function cover() {
  absences += 1;
  coverState.set("checking");
}

/** Shows everything again if the server says who is here. If it is somebody else, it is new. */
export async function uncover() {
  const asked = absences;
  let result: FailureCode | null = null;
  try {
    await api.loadSession();
  } catch (error) {
    result = codeOf(error);
  }
  // An answer from before the last break says nothing about now.
  if (asked === absences) coverState.set(result);
}

/** Covers already when the tab goes away, so that nothing old can flash up when it comes back. */
function watchBreaks() {
  document.addEventListener("visibilitychange", () => {
    cover();
    if (!document.hidden) void uncover();
  });
  // The browser can keep the whole page while it shows another one.
  addEventListener("pagehide", cover);
  addEventListener("pageshow", () => {
    if (coverState.get() !== null && !document.hidden) void uncover();
  });
}

/** Keeps asking who we are: at the start, with every refresh, and when the app comes back. */
export function startSession() {
  watchBreaks();
  if ("BroadcastChannel" in globalThis) {
    tabs = new BroadcastChannel("hcr.session");
    tabs.onmessage = ({ data }: MessageEvent<TabMessage>) => {
      // Everything private goes away now, and not only when the server has answered. After a new
      // password it is still the same person, so an open page can stay.
      if (sessionState.get().status === "active" && data !== "password") {
        clearRooms();
        sessionState.set({ status: "loading" });
      }
      void checkSession();
    };
  }
  startPolling(async () => {
    const { status } = sessionState.get();
    if (status === "loading") await checkSession();
    // While the tab is in front, it hears of every login. So a missing connection is no reason to
    // close the page. The rooms show the problem.
    if (status === "active" && coverState.get() === null) await api.loadSession().catch(() => {});
  }, REFRESH);
}
