import { useEffect, useState } from "preact/hooks";

/** The time of this device, drawn again every few seconds so that "3 minutes ago" keeps growing. */
export function useNow(interval = 10_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const update = () => setNow(Date.now());
    const timer = setInterval(update, interval);
    document.addEventListener("visibilitychange", update);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, [interval]);
  return now;
}
