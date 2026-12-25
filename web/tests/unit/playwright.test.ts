import type { PlaywrightTestConfig } from "@playwright/test";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

/** `real-backend.spec.ts` tests what is left after a run. This is also for an interrupted one. */
async function config(url?: string): Promise<PlaywrightTestConfig> {
  vi.stubEnv("HCR_BASE_URL", url);
  return (await import("../../playwright.config.ts")).default;
}

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllEnvs());

it("records nothing in a run against a real backend", async () => {
  const { use, preserveOutput, projects } = await config("http://localhost:8000");
  const off = { trace: "off", video: "off", screenshot: "off" };
  expect(use).toMatchObject(off);
  expect(preserveOutput).toBe("never");
  for (const project of projects ?? []) expect({ ...use, ...project.use }).toMatchObject(off);
});

it("keeps a trace of a failed test with invented data", async () => {
  expect((await config()).use?.trace).toBe("retain-on-failure");
});
