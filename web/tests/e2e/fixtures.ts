import { fileURLToPath } from "node:url";
import { test as base, expect, type Page } from "@playwright/test";
import { COOKIE, LOGINS, type MockApi } from "../../mock/api.ts";
import { AppServer } from "../../mock/server.ts";

export { expect };

const DIST = fileURLToPath(new URL("../../dist", import.meta.url));
const REAL_BACKEND = process.env.HCR_BASE_URL;

/** The login of the basic tests. */
export const LOGIN = {
  username: process.env.HCR_USERNAME ?? LOGINS.admin.username,
  password: process.env.HCR_PASSWORD ?? LOGINS.admin.password,
};

/** What the browsers say if a request gets no answer. Firefox says nothing. */
export const NO_CONNECTION =
  /ERR_(CONNECTION_REFUSED|FAILED|INTERNET_DISCONNECTED)|Could not connect to |WebKit encountered an internal error/;

type Person = keyof typeof LOGINS;

interface Fixtures {
  /** Every test fails if the browser reports a problem that it did not expect. */
  expectProblem: (pattern: RegExp) => void;
  mock: MockApi;
  /**
   * Keeps back the answer to the next such request on the server, with its headers. So the browser
   * does not know the new cookie yet. In `holdAnswer` below, it already does.
   */
  holdHeaders: (method: string, path: string) => { arrived: Promise<void>; release: () => void };
  /** Changes the cookie of all tabs, as if this person had logged in somewhere. */
  become: (person: Person) => Promise<void>;
  /** Opens a page of the app as this person, without the login form. */
  openAs: (person: Person, path?: string) => Promise<void>;
}

export interface Options {
  /** Whether the mock uses HTTPS, see playwright.config.ts. */
  secure: boolean;
}

export const test = base.extend<Fixtures, Options & { server: AppServer }>({
  secure: [false, { option: true, scope: "worker" }],

  server: [
    async ({ secure }, use) => {
      const server = new AppServer(DIST, { secure });
      if (!REAL_BACKEND) await server.start();
      await use(server);
      await server.stop();
    },
    { scope: "worker" },
  ],

  baseURL: async ({ server }, use) => use(REAL_BACKEND ?? server.url),

  mock: async ({ server }, use) => {
    server.disconnect(); // from the test before
    server.api.reset();
    server.held = undefined;
    await server.loadFiles();
    if (!server.running) await server.start();
    await use(server.api);
  },

  holdHeaders: async ({ server, mock: _ }, use) => {
    const releases: (() => void)[] = [];
    await use((method, path) => {
      const [arrived, held] = [signal(), signal()];
      releases.push(held.give);
      server.held = (...request) => {
        if (request[0] !== method || request[1] !== path) return;
        server.held = undefined;
        arrived.give();
        return held.given;
      };
      return { arrived: arrived.given, release: held.give };
    });
    for (const release of releases) release();
  },

  expectProblem: [
    async ({ context, baseURL, serviceWorkers }, use) => {
      const problems: string[] = [];
      // The app always starts with this question, and the browser reports the answer "nobody".
      const expected = [/401 .*\/api\/session$/];
      // Firefox says this about the scripts of Playwright itself.
      expected.push(/^\[JavaScript Warning: "Layout was forced .* debugger eval code$/);
      // WebKit on Linux says this about a setting for Chrome, and about a function we do not use.
      expected.push(/^Viewport argument key "interactive-widget" not recognized/);
      expected.push(/^This document is not cross-origin isolated /);
      if (serviceWorkers === "block") {
        expected.push(
          /registration blocked by Playwright/,
          /undefined is not an object .*\.update'/,
        );
      }
      context.on("console", (message) => {
        if (message.type() !== "error" && message.type() !== "warning") return;
        problems.push(`${message.text()} ${message.location().url}`);
      });
      context.on("weberror", (error) => problems.push(String(error.error())));
      context.on("request", (request) => {
        const url = request.url();
        if (!/^(data|blob):/.test(url) && new URL(url).origin !== new URL(baseURL ?? "").origin) {
          problems.push(`request to another server: ${url}`);
        }
      });
      if (serviceWorkers === "block") {
        // Playwright says it, and then Chrome, Safari and Firefox miss what `register` returns.
        expected.push(
          /registration blocked by Playwright/,
          /Cannot read properties of undefined \(reading 'update'\)/,
          /undefined is not an object .*\.update'/,
          /can't access property "update", .* is undefined/,
        );
      }
      await use((pattern) => expected.push(pattern));
      expect(problems.filter((one) => !expected.some((pattern) => pattern.test(one)))).toEqual([]);
    },
    { auto: true },
  ],

  become: async ({ context, mock, baseURL }, use) => {
    await use(async (person) => {
      await context.addCookies([
        {
          name: COOKIE,
          value: mock.openSession(person),
          // The browser accepts secure cookies from localhost, but this function does not.
          url: (baseURL ?? "").replace("http:", "https:"),
          httpOnly: true,
          secure: true,
          sameSite: "Strict",
        },
      ]);
    });
  },

  openAs: async ({ page, become }, use) => {
    await use(async (person, path = "/#/") => {
      await become(person);
      await page.goto(path);
      await expect(page.locator("h1").first()).toBeVisible();
    });
  },
});

export async function logIn(page: Page, { username, password } = LOGIN) {
  await page.getByLabel("User name").fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

/** From now on, the page gets no new answer about the rooms, also none that is still on its way. */
export async function silenceRooms(page: Page, mock: MockApi) {
  await page.waitForLoadState("networkidle");
  mock.silentPath = "/api/rooms";
}

/** As if the person changed to another app, or came back. */
export async function setVisible(page: Page, visible: boolean) {
  await page.evaluate((hidden) => {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  }, !visible);
}

/** A promise that somebody else keeps. */
function signal() {
  let give = () => {};
  const given = new Promise<void>((resolve) => {
    give = resolve;
  });
  return { give, given };
}

/**
 * Keeps back the answer to the next such request, after the server has given it. `arrived` waits
 * for the request.
 */
export async function holdAnswer(page: Page, path: string, method = "GET") {
  const [arrived, held, delivered] = [signal(), signal(), signal()];
  let used = false;
  await page.route(path, async (route) => {
    if (used || route.request().method() !== method) return route.fallback();
    used = true;
    const response = await route.fetch();
    arrived.give();
    await held.given;
    // The browser stored the cookie when the server answered. Only the script hears of it now.
    const { "set-cookie": _, ...headers } = response.headers();
    await route.fulfill({ response, headers });
    delivered.give();
  });
  return {
    arrived: arrived.given,
    async release() {
      held.give();
      await delivered.given;
      // Two drawings later, the page shows what it makes of the answer.
      await page.evaluate(
        () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
      );
    },
  };
}

/** Loses the answer to the next such request, after the server has done what it says. */
export async function loseAnswer(page: Page, path: string, method: string) {
  let used = false;
  await page.route(path, async (route) => {
    if (used || route.request().method() !== method) return route.fallback();
    used = true;
    await route.fetch();
    await route.abort();
  });
}
