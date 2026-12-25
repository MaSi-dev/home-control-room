import { defineConfig, devices } from "@playwright/test";

/**
 * Normally the tests serve web/dist with the real security policy and the mock API, a server for
 * each worker. `npm run build` first.
 *
 * With HCR_BASE_URL, HCR_USERNAME and HCR_PASSWORD, only the basic tests run, against a real
 * backend. They change nothing there.
 */
const realBackend = process.env.HCR_BASE_URL;

export default defineConfig({
  testDir: "tests/e2e",
  ...(realBackend && { testMatch: "basic.spec.ts" }),
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0, // a test that fails sometimes is a bug
  workers: process.env.CI ? 4 : 6,
  timeout: 15_000,
  expect: { timeout: 4_000 },
  reporter: process.env.CI ? [["list"], ["github"]] : "line",
  use: {
    // The Chrome of the computer, so that no browser has to be downloaded.
    channel: "chrome",
    locale: "en-GB",
    timezoneId: "Europe/Berlin",
    trace: "retain-on-failure",
    actionTimeout: 4_000,
  },
  projects: [
    {
      name: "phone",
      use: { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true },
    },
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        channel: "chrome",
        viewport: { width: 1280, height: 800 },
      },
    },
  ],
});
