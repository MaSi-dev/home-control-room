import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { alone, TIMEOUT } from "../../src/lib/alone.ts";

/** With the real locks of Node.js, which are the same as in the browser. */
const page = new EventTarget();
const nothing = () => {};

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("addEventListener", page.addEventListener.bind(page));
  vi.stubGlobal("removeEventListener", page.removeEventListener.bind(page));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Work that ends only when its signal does, like a request without an answer. */
function hang() {
  const begun = vi.fn();
  const done = alone((signal) => {
    begun();
    return new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(new Error("aborted")));
    });
  });
  done.catch(nothing);
  return { begun, done };
}

it("does one thing after the other, also after an error", async () => {
  const steps: string[] = [];
  const work = (name: string) =>
    alone(async () => {
      steps.push(`${name} begins`);
      await Promise.resolve();
      steps.push(`${name} ends`);
      if (name === "b") throw new Error("invented");
      return name;
    });
  const results = await Promise.allSettled([work("a"), work("b"), work("c")]);
  expect(results.map(({ status }) => status)).toEqual(["fulfilled", "rejected", "fulfilled"]);
  expect(steps).toEqual(["a begins", "a ends", "b begins", "b ends", "c begins", "c ends"]);
});

it("ends work that takes too long, and the next one has the whole time again", async () => {
  const [first, second] = [hang(), hang()];
  await vi.waitFor(() => expect(first.begun).toHaveBeenCalled());
  await vi.advanceTimersByTimeAsync(TIMEOUT - 100);
  expect(second.begun).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(100);
  await expect(first.done).rejects.toThrow("aborted");
  await vi.waitFor(() => expect(second.begun).toHaveBeenCalled());
  let ended = false;
  second.done.catch(() => {
    ended = true;
  });
  await vi.advanceTimersByTimeAsync(TIMEOUT - 200);
  expect(ended).toBe(false);
  await vi.advanceTimersByTimeAsync(300);
  expect(ended).toBe(true);
});

it("gives up if its turn does not come, a little after the longest work", async () => {
  let free = nothing;
  const other = navigator.locks.request("hcr.session", () => {
    return new Promise<void>((resolve) => {
      free = resolve;
    });
  });
  await vi.waitFor(() => expect(free).not.toBe(nothing));
  const { begun, done } = hang();
  let ended = false;
  done.catch(() => {
    ended = true;
  });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 1_000);
  expect(ended).toBe(false);
  await vi.advanceTimersByTimeAsync(2_000);
  expect(ended).toBe(true);
  free();
  await other;
  expect(await alone(async () => "free")).toBe("free");
  expect(begun).not.toHaveBeenCalled();
});

it("leaves its place when the page goes away, whether it works or waits", async () => {
  const [first, second] = [hang(), hang()];
  await vi.waitFor(() => expect(first.begun).toHaveBeenCalled());
  page.dispatchEvent(new Event("pagehide"));
  expect(await alone(async () => "free")).toBe("free");
  await expect(first.done).rejects.toThrow("aborted");
  await expect(second.done).rejects.toThrow();
  expect(second.begun).not.toHaveBeenCalled();
});
