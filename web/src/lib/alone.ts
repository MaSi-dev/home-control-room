/** The server is in the same home. If it needs longer than this, something is wrong. */
export const TIMEOUT = 15_000;
/** A bit longer than any other tab can take. */
const LONGEST_WAIT = TIMEOUT + 2_000;

/**
 * Does work that changes the cookie, which all tabs share. The browser stores a new cookie as soon
 * as the headers arrive, before any script can look at them. So only one tab at a time may ask for
 * one, and the next waits until the answer is there or can no longer come.
 *
 * `work` must give `signal` to all its requests, and end only after them. The signal comes after
 * the longest time, and when the page goes away: the browser can keep such a page, and then no
 * other tab would get its turn. If this page does not get its turn, `work` is never called.
 */
export async function alone<Result>(
  work: (signal: AbortSignal) => Promise<Result>,
): Promise<Result> {
  const controller = new AbortController();
  const stop = () => controller.abort();
  addEventListener("pagehide", stop);
  let timer = setTimeout(stop, LONGEST_WAIT);
  try {
    return await navigator.locks.request("hcr.session", { signal: controller.signal }, () => {
      clearTimeout(timer);
      timer = setTimeout(stop, TIMEOUT);
      return work(controller.signal);
    });
  } finally {
    clearTimeout(timer);
    removeEventListener("pagehide", stop);
  }
}
