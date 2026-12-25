import { ApiError, createClient, type FailureCode } from "../api/client.ts";
import type { Session } from "../api/types.ts";
import { createStore } from "../lib/store.ts";
import { clearRooms } from "./rooms.ts";

export type SessionState =
  | { status: "loading" }
  /** Nobody knows yet whether we are logged in. */
  | { status: "unreachable"; code: FailureCode }
  | { status: "anonymous"; expired: boolean }
  | { status: "active"; session: Session };

export const sessionState = createStore<SessionState>({ status: "loading" });

export const api = createClient({
  fetch: (input, init) => fetch(input, init),
  onSession(session, reason) {
    const previous = sessionState.get();
    if (session) {
      // On a shared device, nobody sees the values from the session of someone else.
      if (previous.status === "active" && previous.session.user.id !== session.user.id) {
        clearRooms();
      }
      sessionState.set({ status: "active", session });
    } else {
      clearRooms();
      sessionState.set({ status: "anonymous", expired: reason === "expired" });
    }
  },
});

/** Asks the server who we are. Used at the start and until the server answers. */
export async function checkSession() {
  try {
    await api.loadSession();
  } catch (error) {
    const code = error instanceof ApiError ? error.code : "unexpected";
    sessionState.set({ status: "unreachable", code });
  }
}
