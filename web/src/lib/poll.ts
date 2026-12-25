import { useEffect, useRef } from "preact/hooks";

/**
 * Calls `load` now, then every `interval` milliseconds while the app is visible, and at once
 * when it comes back to the front or gets its connection back. `load` can answer with another
 * number of milliseconds for the next time.
 */
export function startPolling(load: () => Promise<unknown>, interval: number): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running = false;
  let stopped = false;

  async function run() {
    clearTimeout(timer);
    if (running || stopped || document.hidden) return;
    running = true;
    let next: unknown;
    try {
      next = await load();
    } finally {
      running = false;
      // Only after the answer, so a slow server is never asked twice at the same time.
      if (!stopped) timer = setTimeout(run, typeof next === "number" ? next : interval);
    }
  }

  const wake = () => void run();
  document.addEventListener("visibilitychange", wake);
  addEventListener("pageshow", wake);
  addEventListener("online", wake);
  wake();
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", wake);
    removeEventListener("pageshow", wake);
    removeEventListener("online", wake);
  };
}

/** `load` must handle its own errors. A new `key` starts again. */
export function usePolling(load: () => Promise<unknown>, interval: number, key: unknown = null) {
  const latest = useRef(load);
  latest.current = load;
  // `key` restarts it on purpose.
  useEffect(() => startPolling(() => latest.current(), interval), [interval, key]);
}
