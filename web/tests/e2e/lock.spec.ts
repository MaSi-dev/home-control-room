import type { BrowserContext, Page } from "@playwright/test";
import { LOGINS } from "../../mock/api.ts";
import { expect, logIn, setVisible, test } from "./fixtures.ts";

/**
 * All tabs share one cookie, and the browser stores a new one before any script runs. So two tabs
 * must never change it at the same time. In these tests, the server keeps back the headers.
 */

const NEXT = "invented-better-word";

// A login ends the old session, so a page that loads something in this moment gets a refusal.
test.beforeEach(({ expectProblem }) => expectProblem(/401 /));

const start = {
  async login(page: Page) {
    await page.goto("/");
    await logIn(page, LOGINS.admin);
  },
  async logout(page: Page) {
    await page.goto("/#/account");
    await page.getByRole("button", { name: "Log out" }).click();
  },
  async password(page: Page) {
    await page.goto("/#/account");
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
  await page.clock.runFor(15_000);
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
  await page.clock.runFor(15_500); // the other tab could still get its turn now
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
