import { defineConfig, devices } from "@playwright/test";
import type { Options } from "./tests/e2e/fixtures.ts";

/**
 * Normally the tests serve web/dist with the real security policy and the mock API, a server for
 * each worker. `npm run build` first.
 *
 * With HCR_BASE_URL, HCR_USERNAME and HCR_PASSWORD, only the basic tests run, against a real
 * backend. They change nothing there. Such a run must not leave any files: a trace contains the
 * password, the cookie and the CSRF token. Playwright also writes the text of the page to a file
 * when a test fails, with everything that was typed. `preserveOutput` deletes that.
 */
const realBackend = process.env.HCR_BASE_URL;

// The Chrome of the computer, so that normally no browser has to be downloaded. There is no Chrome
// for ARM processors with Linux, so tests/deploy/test_browsers.sh uses Chromium.
const CHROME = { channel: process.env.HCR_CHROMIUM ? "chromium" : "chrome" };
const PHONE = { viewport: { width: 360, height: 740 }, hasTouch: true };

export default defineConfig<object, Options>({
  testDir: "tests/e2e",
  testIgnore: realBackend?.startsWith("https:") ? [] : "https.spec.ts",
  ...(realBackend && { testMatch: /(basic|https)\.spec\.ts/, preserveOutput: "never" }),
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0, // a test that fails sometimes is a bug
  // The machines of CI are slow. With four browsers at once, a test sometimes took too long there.
  workers: process.env.CI ? 2 : 6,
  timeout: 15_000,
  expect: { timeout: 4_000 },
  reporter: process.env.CI ? [["list"], ["github"]] : "line",
  use: {
    locale: "en-GB",
    timezoneId: "Europe/Berlin",
    // Sometimes, Playwright no longer sees the requests of a page after our service worker has taken
    // control of it. Then `page.route` cannot hold them back, and about 1 of 100 such tests fails.
    // The tests of the service worker itself turn it on again.
    serviceWorkers: realBackend ? "allow" : "block",
    trace: realBackend ? "off" : "retain-on-failure",
    video: "off",
    screenshot: "off",
    actionTimeout: 4_000,
  },
  projects: [
    {
      name: "phone",
      use: { ...CHROME, ...PHONE, isMobile: true },
    },
    {
      name: "desktop",
      use: {
        ...devices["Desktop Chrome"],
        ...CHROME,
        viewport: { width: 1280, height: 800 },
      },
    },
    // These two need `npx playwright install webkit firefox`. WebKit is the browser of the iPhone.
    // Like Safari, it keeps our cookies only with HTTPS.
    {
      name: "phone-webkit",
      use: {
        ...PHONE,
        browserName: "webkit",
        isMobile: true,
        // Playwright cannot hold back requests in WebKit while a service worker is there.
        // pwa.spec.ts turns it on again.
        serviceWorkers: realBackend ? "allow" : "block",
        secure: !realBackend,
        ignoreHTTPSErrors: !realBackend, // only for the certificate of the mock
      },
    },
    {
      name: "phone-firefox", // it cannot play a mobile device, only its size
      use: { ...PHONE, browserName: "firefox" },
    },
  ],
});
