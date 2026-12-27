import { createStore } from "./store.ts";

/**
 * Counts the breaks: the tab went to the background or came back, or another tab changed the
 * session. In a break, somebody else can take the device or log in. So nothing from before the
 * last break may say who is here now: no answer of the server and no typed password.
 */
export const breaks = createStore(0);

export function startBreak() {
  breaks.set(breaks.get() + 1);
}
