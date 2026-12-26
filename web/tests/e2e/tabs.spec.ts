import type { Page } from "@playwright/test";
import { LOGINS } from "../../mock/api.ts";
import { expect, holdAnswer, logIn, setVisible, test } from "./fixtures.ts";

/** All tabs share one cookie. If the person changes in one tab, no tab may show old data. */

const SECRET = "invented-reset-word";

/** This tab shows the one thing that nobody else may see: a new password. */
async function showSecret(page: Page) {
  await page.getByRole("button", { name: "Edit Kim" }).click();
  await page.getByRole("button", { name: "Reset password" }).click();
  await page.getByLabel("Temporary password").fill(SECRET);
  await page.getByRole("button", { name: "Set password" }).click();
  await expect(page.getByText(SECRET)).toBeVisible();
}

async function isAtStartAsResident(page: Page) {
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
  await expect(page).toHaveURL(/\/#\/$/);
  await expect(page.getByRole("navigation").getByRole("link")).toHaveText([
    "Rooms",
    "Tickets",
    "Account",
  ]);
  await expect(page.getByText(SECRET)).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
}

test("a logout and a login in another tab take everything away", async ({
  page,
  context,
  openAs,
}) => {
  await openAs("admin", "/#/users");
  await showSecret(page);
  const other = await context.newPage();
  await other.goto("/#/account");
  await other.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  await expect(page.getByText(SECRET)).toHaveCount(0);
  await expect(page.getByText("Robin")).toHaveCount(0);

  await logIn(other, LOGINS.resident);
  await isAtStartAsResident(other);
  await isAtStartAsResident(page);
});

test("the data is gone at once, even if the server does not answer", async ({
  page,
  context,
  openAs,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED/);
  await openAs("admin", "/#/users");
  await showSecret(page);
  const other = await context.newPage();
  await other.goto("/#/account");
  await expect(other.getByRole("button", { name: "Log out" })).toBeVisible();
  let answer = () => {};
  const asked = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route("**/api/session", async (route) => {
    await asked;
    await route.abort();
  });
  await other.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByText(SECRET)).toHaveCount(0); // while the question is on its way
  await expect(page.getByText("Loading")).toBeVisible();
  answer();
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  await expect(page.getByText("Robin")).toHaveCount(0);
});

test("a new password in another tab does not close an open page", async ({
  page,
  context,
  openAs,
}) => {
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Add user" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Jo");
  const other = await context.newPage();
  await other.goto("/#/account");
  const next = "invented-better-word";
  await other.getByLabel("Current password").fill(LOGINS.admin.password);
  await other.getByLabel("New password", { exact: true }).fill(next);
  await other.getByLabel("Repeat new password").fill(next);
  const checked = page.waitForResponse("**/api/session");
  await other.getByRole("button", { name: "Save new password" }).click();
  await expect(other.getByText("Your password is changed.")).toBeVisible();
  await checked; // with the new CSRF token
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Jo");
});

test("the messages between tabs say nothing about the person", async ({ page, context }) => {
  await page.goto("/");
  const other = await context.newPage();
  await other.goto("/");
  await other.evaluate(() => {
    const seen: unknown[] = [];
    Object.assign(window, { seen });
    new BroadcastChannel("hcr.session").onmessage = ({ data }) => seen.push(data);
  });
  await logIn(page, LOGINS.resident);
  await page.getByRole("link", { name: "Account" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect
    .poll(() => other.evaluate(() => (window as unknown as { seen: unknown[] }).seen))
    .toEqual(["login", "logout"]);
});

// Without a message, for example because the tab was asleep.
for (const [when, wake] of [
  ["when the app comes back to the front", (page: Page) => setVisible(page, true)],
  ["with the regular refresh", (page: Page) => page.clock.runFor(31_000)],
] as const) {
  test(`another person is noticed ${when}`, async ({ page, openAs, become }) => {
    await page.clock.install();
    await openAs("admin", "/#/users");
    await showSecret(page);
    await become("resident");
    await expect(page.getByText(SECRET)).toBeVisible();
    await wake(page);
    await isAtStartAsResident(page);
  });
}

test("after a break without a connection, nothing private is shown", async ({
  page,
  openAs,
  become,
  expectProblem,
}) => {
  expectProblem(/ERR_INTERNET_DISCONNECTED/);
  await openAs("admin", "/#/users");
  await showSecret(page);
  await setVisible(page, false);
  await expect(page.getByText(SECRET)).toBeHidden(); // so it cannot flash up later
  await become("resident");
  await page.context().setOffline(true);
  await setVisible(page, true);
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  // Escape closes dialogs, but not this page.
  for (const _ of [1, 2, 3]) await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  for (const text of [SECRET, "Robin", "Users"]) {
    for (const one of await page.getByText(text).all()) await expect(one).toBeHidden();
  }
  await expect(page).toHaveTitle("No connection – Home Control Room");

  await page.context().setOffline(false);
  await isAtStartAsResident(page);
});

test("an answer from before the break does not count", async ({ page, openAs, become }) => {
  await page.clock.install();
  await openAs("admin", "/#/users");
  await showSecret(page);
  const old = await holdAnswer(page, "**/api/session");
  await page.clock.runFor(31_000);
  await old.arrived; // the server has answered "admin", but the tab falls asleep before
  await setVisible(page, false);
  await become("resident");
  const next = await holdAnswer(page, "**/api/session");
  await setVisible(page, true);
  await next.arrived;
  await old.release();
  await expect(page.getByText(SECRET)).toBeHidden();
  await next.release();
  await isAtStartAsResident(page);
});

test("an answer that comes during the next break shows nothing", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  await showSecret(page);
  const answer = await holdAnswer(page, "**/api/session");
  await setVisible(page, false);
  await setVisible(page, true);
  await answer.arrived;
  await setVisible(page, false);
  await answer.release();
  await expect(page.getByText(SECRET)).toBeHidden();
  await setVisible(page, true);
  await expect(page.getByText(SECRET)).toBeVisible();
});

test("the same person finds everything as before the break", async ({
  page,
  openAs,
  expectProblem,
}) => {
  expectProblem(/ERR_INTERNET_DISCONNECTED/);
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Add user" }).click();
  const name = page.getByLabel("Name", { exact: true });
  await name.fill("Jo");
  await setVisible(page, false);
  await page.context().setOffline(true);
  await setVisible(page, true);
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  await expect(name).toBeHidden();
  await page.context().setOffline(false);
  await expect(name).toBeVisible();
  await expect(name).toHaveValue("Jo");
  await expect(name).toBeFocused();
  await expect(page).toHaveTitle("Users – Home Control Room");
});

test("a short break moves nothing", async ({ page, openAs }) => {
  await page.setViewportSize({ width: 390, height: 400 });
  await openAs("resident", "/#/tickets/1");
  const comment = page.getByRole("textbox");
  await comment.fill("half a sen");
  await comment.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => scrollY);
  expect(before).toBeGreaterThan(0);
  const answer = await holdAnswer(page, "**/api/session");
  await setVisible(page, false);
  await setVisible(page, true);
  await answer.arrived;
  await expect(comment).toBeHidden();
  await answer.release();
  await expect(comment).toBeFocused();
  await expect(comment).toHaveValue("half a sen");
  expect(await page.evaluate(() => scrollY)).toBe(before);
});

test("typed passwords do not stay for the next person", async ({ page, openAs, become }) => {
  await openAs("admin", "/#/account");
  await page.getByLabel("Current password").fill("invented-typed-word");
  await become("resident");
  await setVisible(page, true);
  await isAtStartAsResident(page);
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByLabel("Current password")).toHaveValue("");
});
