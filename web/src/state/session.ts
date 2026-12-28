import { ApiError, createClient, type FailureCode, type SessionChange } from "../api/client.ts";
import type { Session, SessionUser } from "../api/types.ts";
import { alone } from "../lib/alone.ts";
import { breaks, startBreak } from "../lib/breaks.ts";
import { startPolling } from "../lib/poll.ts";
import { replaceRoute, scrollPositions } from "../lib/router.ts";
import { createStore } from "../lib/store.ts";
import { clearRooms, REFRESH } from "./rooms.ts";

export type SessionState =
  /** Nobody knows yet whether we are logged in. This is always covered. */
  | { status: "loading" }
  | { status: "anonymous"; expired: boolean }
  | { status: "active"; session: Session };

export const sessionState = createStore<SessionState>({ status: "loading" });

/**
 * Not null while everything is covered. `checking`: the server has not answered yet who is logged
 * in. Otherwise it is the reason why nobody can say it. Only `uncover` takes the cover away.
 */
export const coverState = createStore<null | "checking" | FailureCode>("checking");

/**
 * Why the last login of this tab failed. It is not in the form, because a message of another tab
 * makes a new one. Such a message can be older than the login, see `onChange` in the client.
 */
export const loginProblem = createStore<ApiError | null>(null);

/**
 * All tabs share one cookie, so a login in one tab changes the person in every tab. The message
 * says only what happened, never who it was. Other tabs ask the server.
 */
type TabMessage = SessionChange;
let tabs: BroadcastChannel | null = null;

/** The person whose data this tab has shown last, also after the logout. */
let person: string | null = null;

/** Another role counts as another person, because it may see other things. */
export function personOf({ id, role }: SessionUser): string {
  return `${id} ${role}`;
}

export const api = createClient({
  fetch: (input, init) => fetch(input, init),
  alone,
  period: breaks.get,
  onSession(session, expired) {
    if (session) {
      const next = personOf(session.user);
      if (person !== null && person !== next) {
        clearRooms();
        scrollPositions.clear();
        replaceRoute({ page: "overview" });
      }
      person = next;
      loginProblem.set(null);
      sessionState.set({ status: "active", session });
    } else {
      clearRooms();
      sessionState.set({ status: "anonymous", expired });
    }
  },
  onChange: (change) => tabs?.postMessage(change satisfies TabMessage),
});

/**
 * Covers everything. It stays in memory for the case that nothing changed, but typed passwords
 * and all answers that are still on their way are lost.
 */
function cover() {
  coverState.set("checking");
  startBreak();
}

/**
 * Asks the server who is here, and then shows the page again. If it is somebody else, the page is
 * new. Without an answer, nothing private is shown.
 */
export async function uncover() {
  const asked = breaks.get();
  let result: FailureCode | null = null;
  try {
    await api.loadSession();
  } catch (error) {
    result = error instanceof ApiError ? error.code : "unexpected";
  }
  // After another break, only a new question counts. In the background there will be one.
  if (asked === breaks.get() && !document.hidden) coverState.set(result);
}

/** Covers already when the tab goes away, so that nothing old can flash up when it comes back. */
function watchBreaks() {
  const leave = () => {
    loginProblem.set(null); // somebody else can come back
    cover();
  };
  document.addEventListener("visibilitychange", () => {
    leave();
    if (!document.hidden) void uncover();
  });
  // The browser can keep the whole page while it shows another one.
  addEventListener("pagehide", leave);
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
      // Then this tab shows nobody, and soon knows more than the message.
      if (api.isLoggingIn()) return;
      // Everything private goes away now, and not only when the server has answered. After a new
      // password it is still the same person, so an open page can stay behind the cover.
      if (sessionState.get().status === "active" && data !== "password") {
        clearRooms();
        sessionState.set({ status: "loading" });
      }
      cover();
      void uncover();
    };
  }
  void uncover();
  startPolling(async () => {
    // While the tab is in front, it hears of every login. So a missing connection is no reason to
    // cover the page. The rooms show the problem.
    const isOpen = sessionState.get().status === "active" && coverState.get() === null;
    if (isOpen) await api.loadSession().catch(() => {});
  }, REFRESH);
}
