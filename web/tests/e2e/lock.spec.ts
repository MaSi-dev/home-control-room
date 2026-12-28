import type { BrowserContext, Page } from "@playwright/test";
import { LOGINS } from "../../mock/api.ts";
import { expect, holdAnswer, logIn, setVisible, test } from "./fixtures.ts";

/**
 * All tabs share one cookie, and the browser stores a new one before any script runs. So two tabs
 * must never change it at the same time. In these tests, the server keeps back the headers.
 */

const NEXT = "invented-better-word";

// A login ends the old session, so a page that loads something in this moment gets a refusal.
test.beforeEach(({ expectProblem }) => expectProblem(/401 /));

/** WebKit loads the page again if it is already there, and then knows more than the test wants. */
async function openAccount(page: Page) {
  if (!page.url().endsWith("/#/account")) await page.goto("/#/account");
}

const start = {
  async login(page: Page) {
    await page.goto("/");
    await logIn(page, LOGINS.admin);
  },
  async logout(page: Page) {
    await openAccount(page);
    await page.getByRole("button", { name: "Log out" }).click();
  },
  async password(page: Page) {
    await openAccount(page);
    await page.getByLabel("Current password").fill(LOGINS.admin.password);
    await page.getByLabel("New password", { exact: true }).fill(NEXT);
    await page.getByLabel("Repeat new password").fill(NEXT);
    await page.getByRole("button", { name: "Save new password" }).click();
  },
};
type Change = keyof typeof start;
const REQUEST = {
  login: ["POST", "/api/session"],
  logout: ["DELETE", "/api/session"],
  password: ["PUT", "/api/me/password"],
} as const;
const CHANGES = Object.keys(start) as Change[];

/** What the browser really is, whatever the pages show. */
async function whoIsLoggedIn(context: BrowserContext) {
  const page = await context.newPage();
  await page.goto("/#/account");
  const nobody = page.getByRole("heading", { name: "Log in" });
  const names = page.getByRole("heading", { name: /^(Alex|Sam)$/ });
  await expect(nobody.or(names)).toBeVisible();
  const text = await nobody.or(names).textContent();
  await page.close();
  return text;
}

async function shows(page: Page, person: "admin" | "resident" | null) {
  const navigation = page.getByRole("navigation").getByRole("link");
  if (person) await expect(navigation).toHaveCount(person === "admin" ? 5 : 3);
  else await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
}

for (const change of CHANGES) {
  test(`a login waits for the ${change} of another tab`, async ({
    page,
    context,
    become,
    mock,
    holdHeaders,
  }) => {
    if (change !== "login") await become("admin");
    const other = await context.newPage();
    const [method, path] = REQUEST[change];
    const held = holdHeaders(method, path);
    await start[change](page);
    await held.arrived;
    // The server has already ended the old session.
    await other.goto("/");
    const count = mock.requests.length;
    await logIn(other, LOGINS.resident);
    await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
    await other.waitForTimeout(200); // long enough to send it by mistake
    expect(mock.requests.slice(count)).not.toContain("POST /api/session");

    held.release();
    for (const tab of [other, page]) await shows(tab, "resident");
    expect(await whoIsLoggedIn(context)).toBe("Sam");
  });
}

test("a logout waits for a new password, and then ends the new session", async ({
  page,
  context,
  become,
  holdHeaders,
}) => {
  await become("admin");
  const other = await context.newPage();
  await other.goto("/#/account");
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await other.getByRole("button", { name: "Log out" }).click();
  await expect(other.getByRole("button", { name: "Logging out…" })).toBeVisible();
  held.release();
  for (const tab of [other, page]) await shows(tab, null);
  expect(await whoIsLoggedIn(context)).toBe("Log in");
});

for (const change of ["logout", "password"] as const) {
  test(`a ${change} that waited never happens to the next person`, async ({
    page,
    context,
    become,
    mock,
    holdHeaders,
  }) => {
    const [method, path] = REQUEST[change];
    await page.goto("/");
    await become("admin");
    const other = await context.newPage();
    await other.goto("/#/account");
    const held = holdHeaders(...REQUEST.login);
    await logIn(page, LOGINS.resident);
    await held.arrived;
    await start[change](other);
    await expect(other.getByRole("button", { name: /…$/ })).toBeVisible();
    held.release();
    for (const tab of [other, page]) await shows(tab, "resident");
    expect(await whoIsLoggedIn(context)).toBe("Sam");
    expect(mock.requests).not.toContain(`${method} ${path}`);
  });
}

test("a break does not let the next tab go first", async ({
  page,
  context,
  become,
  mock,
  holdHeaders,
}) => {
  await become("admin");
  const other = await context.newPage();
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await setVisible(page, false); // from now on, this page ignores the answer
  await other.goto("/");
  const count = mock.requests.length;
  await logIn(other, LOGINS.resident);
  await other.waitForTimeout(200);
  expect(mock.requests.slice(count)).not.toContain("POST /api/session");
  held.release();
  await shows(other, "resident");
  await setVisible(page, true);
  await shows(page, "resident");
  expect(await whoIsLoggedIn(context)).toBe("Sam");
});

/** Notes every moment when a part for admins is in the page, also after loading it again. */
async function watchForAdmin(page: Page) {
  const seen: string[] = [];
  await page.exposeFunction("sawAdmin", (part: string) => seen.push(part));
  await page.addInitScript(() => {
    const { sawAdmin } = window as unknown as { sawAdmin: (part: string) => void };
    new MutationObserver((records) => {
      for (const node of records.flatMap((one) => [...one.addedNodes])) {
        if (!(node instanceof Element)) continue;
        const inside = node.querySelectorAll('[href="#/users"], [href="#/audit"]');
        for (const part of inside) sawAdmin(part.outerHTML);
      }
    }).observe(document, { childList: true, subtree: true });
  });
  return seen;
}

/** A login that did not work, and what the person hears. */
const wrong = { ...LOGINS.resident, password: "wrong" };
const failures: [string, typeof wrong, string][] = [
  ["with a wrong password", wrong, "User name or password is wrong."],
  ["after too many attempts", LOGINS.resident, "Too many attempts. Try again in 15 minutes."],
];

for (const [what, login, text] of failures) {
  test(`a login ${what} never shows the person of the other tab`, async ({
    page,
    context,
    become,
    mock,
    baseURL,
    holdHeaders,
    expectProblem,
  }) => {
    expectProblem(/429 /);
    await become("admin");
    for (let count = login === wrong ? 5 : 0; count < 5; count++) {
      const [url, headers] = [`${baseURL}/api/session`, { Origin: `${baseURL}` }];
      await mock.handle(new Request(url, { method: "POST", headers, body: JSON.stringify(wrong) }));
    }
    const other = await context.newPage();
    const seen = await watchForAdmin(other);
    const held = holdHeaders(...REQUEST.password);
    await start.password(page);
    await held.arrived;
    await setVisible(page, false);
    await other.goto("/");
    await logIn(other, login);
    await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();

    held.release(); // and with it comes a new cookie for the admin
    await expect(other.getByRole("alert")).toHaveText(text);
    await other.reload();
    await shows(other, null);
    await setVisible(page, true);
    await shows(page, null);
    expect(await whoIsLoggedIn(context)).toBe("Log in");
    expect(seen).toEqual([]);
  });
}

/** The browser promises nothing about when a message arrives, compared with the next turn. */
test("a late message does not hide why a login failed", async ({ page, context, become }) => {
  const other = await context.newPage();
  await other.goto("/");
  await page.goto("/");
  await logIn(page, wrong);
  const reason = page.getByRole("alert");
  await expect(reason).toHaveText("User name or password is wrong.");
  const tell = async (change: Change) => {
    const checked = page.waitForResponse("**/api/session");
    await other.evaluate((what) => new BroadcastChannel("hcr.session").postMessage(what), change);
    await checked;
  };
  const password = page.getByLabel("Password", { exact: true });
  for (const change of CHANGES) {
    await password.fill("invented-typed-word");
    await page.getByRole("button", { name: "Show password" }).click();
    await tell(change);
    // The form is new, only the reason is still there.
    await expect(password).toHaveValue("");
    await expect(password).toHaveAttribute("type", "password");
    await expect(reason).toHaveText("User name or password is wrong.");
  }
  // After a break, somebody else can be here.
  await setVisible(page, false);
  await setVisible(page, true);
  await expect(password).toBeVisible();
  await expect(reason).toHaveCount(0);
  await become("resident");
  await tell("login");
  await shows(page, "resident");
});

/**
 * Otherwise the next tab often gets the message only after its own turn, and then has to ask the
 * server once more.
 */
test("the message about an interrupted change comes before the next turn", async ({
  page,
  context,
  become,
  holdHeaders,
}) => {
  await become("admin");
  await page.addInitScript(() => {
    const notes: string[] = [];
    Object.assign(window, { notes });
    const { postMessage } = BroadcastChannel.prototype;
    BroadcastChannel.prototype.postMessage = function (message) {
      notes.push(message);
      postMessage.call(this, message);
    };
    // On the prototype, because WebKit can forget what a script adds to `navigator.locks` itself.
    const { request } = LockManager.prototype;
    LockManager.prototype.request = function (this: LockManager, ...options: unknown[]) {
      const work = options.pop() as () => Promise<unknown>;
      const noted = () => work().finally(() => notes.push("end of the turn"));
      return Reflect.apply(request, this, [...options, noted]);
    } as typeof request;
  });
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await setVisible(page, false);
  held.release();
  const notes = () => page.evaluate(() => (window as unknown as { notes: string[] }).notes);
  await expect.poll(notes).toEqual(["password", "end of the turn"]);
  expect(await whoIsLoggedIn(context)).toBe("Alex");
});

/** The server does what it is asked, but this page never hears of it. */
async function loseAnswer(page: Page, change: Change) {
  const [method, path] = REQUEST[change];
  await page.route(`**${path}`, async (route) => {
    if (route.request().method() !== method) return route.fallback();
    await route.fetch();
    await route.abort();
  });
}

test("a page that lost its answer does not disturb the next login", async ({
  page,
  context,
  become,
  holdHeaders,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED/);
  await become("admin");
  const other = await context.newPage();
  await page.goto("/#/account");
  await loseAnswer(page, "password");
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await other.goto("/");
  await logIn(other, wrong);
  await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
  const late = await holdAnswer(page, "**/api/session");
  held.release();
  await expect(other.getByRole("alert")).toHaveText("User name or password is wrong.");
  await late.arrived;
  await late.release();
  await shows(page, null);
  await other.waitForTimeout(200); // long enough for a message
  await expect(other.getByRole("alert")).toHaveText("User name or password is wrong.");
});

test("a logout is told to the other tabs, even if no answer ever comes", async ({
  page,
  context,
  become,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED/);
  await become("admin");
  const other = await context.newPage();
  await other.goto("/");
  await shows(other, "admin");
  await page.goto("/#/account");
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  await loseAnswer(page, "logout");
  page.on("requestfailed", async () => page.route("**/api/session", (route) => route.abort()));
  await start.logout(page);
  await shows(other, null);
});

for (const [what, disturb] of [
  ["", async () => {}],
  [
    " after a break",
    async (page: Page) => {
      await setVisible(page, false);
      await setVisible(page, true);
    },
  ],
] as const) {
  test(`a slow login${what} never shows the person of the other tab`, async ({
    page,
    context,
    become,
    holdHeaders,
  }) => {
    await become("admin");
    const other = await context.newPage();
    const seen = await watchForAdmin(other);
    const change = holdHeaders(...REQUEST.password);
    await start.password(page);
    await change.arrived;
    await setVisible(page, false);
    await other.goto("/");
    await logIn(other, LOGINS.resident);
    await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
    await disturb(other);
    const login = holdHeaders(...REQUEST.login);
    change.release();
    await login.arrived;
    await disturb(other);
    // The message of the other tab can also come as late as this.
    await page.evaluate(() => new BroadcastChannel("hcr.session").postMessage("password"));
    await other.waitForTimeout(200); // long enough to show the admin by mistake
    await shows(other, null);
    login.release();
    await shows(other, "resident");
    await setVisible(page, true);
    await shows(page, "resident");
    expect(await whoIsLoggedIn(context)).toBe("Sam");
    expect(seen).toEqual([]);
  });
}

test("a login without a connection never shows the person of the other tab", async ({
  page,
  context,
  become,
  mock,
  holdHeaders,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED/);
  await become("admin");
  const other = await context.newPage();
  const seen = await watchForAdmin(other);
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await setVisible(page, false);
  await other.goto("/");
  await other.route("**/api/session", (route) =>
    route.request().method() === "POST" ? route.abort() : route.fallback(),
  );
  await logIn(other, LOGINS.resident);
  await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
  const count = mock.requests.length;
  held.release();
  await expect(other.getByRole("alert")).toHaveText("No connection. Try again in a moment.");
  // The server does not know of the login, so it still says that this is the admin.
  await expect.poll(() => mock.requests.slice(count)).toContain("GET /api/session");
  await setVisible(other, false);
  await setVisible(other, true);
  await other.waitForTimeout(200);
  await shows(other, null);
  expect(seen).toEqual([]);

  await other.unroute("**/api/session");
  await logIn(other, LOGINS.resident);
  await shows(other, "resident");
  await setVisible(page, true);
  await shows(page, "resident");
  expect(seen).toEqual([]);
  await become("admin");
  await other.reload();
  await shows(other, "admin");
  expect(seen).toHaveLength(2); // so it does see them
});

test("a login that failed logs out the other tabs too", async ({ page, context, become }) => {
  const other = await context.newPage();
  await other.goto("/");
  await shows(other, null);
  await become("admin"); // without a message
  await page.goto("/#/users");
  await expect(page.getByRole("heading", { name: "Robin" })).toBeVisible();
  await logIn(other, wrong);
  await shows(page, null);
  await expect(page.getByText("Robin")).toHaveCount(0);
  await expect(other.getByRole("alert")).toBeVisible();
  expect(await whoIsLoggedIn(context)).toBe("Log in");
});

for (const [what, leave] of [
  ["closed", (page: Page) => page.close()],
  ["replaced by another page", (page: Page) => page.goto("about:blank")],
  // Then the browser can keep it, so that it comes back later as it was.
  ["put away", (page: Page) => page.evaluate(() => dispatchEvent(new Event("pagehide")))],
] as const) {
  test(`a tab that is ${what} changes nothing later`, async ({
    page,
    context,
    become,
    holdHeaders,
  }) => {
    await become("admin");
    const other = await context.newPage();
    const held = holdHeaders(...REQUEST.password);
    await start.password(page);
    await held.arrived;
    await leave(page);
    await other.goto("/");
    await logIn(other, LOGINS.resident); // and does not wait
    await shows(other, "resident");
    held.release();
    await other.waitForTimeout(200);
    expect(await whoIsLoggedIn(context)).toBe("Sam");
  });
}

test("an answer that comes after the longest time changes nothing", async ({
  page,
  context,
  become,
  holdHeaders,
}) => {
  await page.clock.install();
  await become("admin");
  const other = await context.newPage();
  const held = holdHeaders(...REQUEST.password);
  await start.password(page);
  await held.arrived;
  await other.goto("/");
  await logIn(other, LOGINS.resident);
  await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
  // The clock jumps in both tabs. So the last second must pass normally: if the login began during
  // the jump, its own time would be over at once.
  await page.clock.runFor(14_000);
  await shows(other, "resident");
  held.release();
  await other.waitForTimeout(200);
  expect(await whoIsLoggedIn(context)).toBe("Sam");
});

test("a tab does not wait forever", async ({ page, context, mock }) => {
  await page.clock.install();
  await page.goto("/");
  const other = await context.newPage();
  await other.goto("/");
  await page.evaluate(() => {
    void navigator.locks.request("hcr.session", () => new Promise(() => {}));
  });
  await logIn(other, LOGINS.resident);
  await page.clock.runFor(15_000); // the other tab could still get its turn now
  await expect(other.getByRole("button", { name: "Logging in…" })).toBeVisible();
  await page.clock.runFor(3_000);
  await expect(other.getByRole("alert")).toHaveText("No connection. Try again in a moment.");
  expect(mock.requests).not.toContain("POST /api/session");
  await page.close();
  await other.getByRole("button", { name: "Log in" }).click();
  await shows(other, "resident");
});

test("a reopening goes on after a new password in another tab, and happens once", async ({
  page,
  context,
  become,
  mock,
}) => {
  await become("admin");
  const other = await context.newPage();
  await other.goto("/#/tickets/55");
  await other.getByRole("button", { name: "Reopen the ticket" }).click();
  const dialog = other.getByRole("dialog", { name: /^Reopen INC-/ });
  await dialog.getByLabel("Reason").fill("Still damp");
  await start.password(page);
  await expect(page.getByText("Your password is changed.")).toBeVisible();
  await expect(dialog.getByLabel("Reason")).toHaveValue("Still damp");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(other.getByText("The ticket is open again.")).toBeVisible();
  const kinds = mock.ticket(55).history.map((one) => one.kind);
  expect(kinds.filter((kind) => kind === "reopened")).toHaveLength(1);
});
