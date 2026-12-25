import type { Page } from "@playwright/test";
import { LOGINS } from "../../mock/api.ts";
import { expect, logIn, setVisible, test } from "./fixtures.ts";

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

test("typed passwords do not stay for the next person", async ({ page, openAs, become }) => {
  await openAs("admin", "/#/account");
  await page.getByLabel("Current password").fill("invented-typed-word");
  await become("resident");
  await setVisible(page, true);
  await isAtStartAsResident(page);
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByLabel("Current password")).toHaveValue("");
});
