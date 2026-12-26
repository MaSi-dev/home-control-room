import type { Page } from "@playwright/test";
import { LOGINS } from "../../mock/api.ts";
import { expect, holdAnswer, logIn, NO_CONNECTION, setVisible, test } from "./fixtures.ts";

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
  expectProblem(NO_CONNECTION);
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
  [
    "with the regular refresh",
    (page: Page) =>
      expect(async () => {
        // A question from before the jump of the clock can still wait for its answer.
        await page.clock.runFor(31_000);
        await expect(page.getByText(SECRET)).toHaveCount(0, { timeout: 500 });
      }).toPass(),
  ],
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
  expectProblem(NO_CONNECTION);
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

test("the page stays covered if it goes away while it asks", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  await showSecret(page);
  const answer = await holdAnswer(page, "**/api/session");
  await setVisible(page, true);
  await answer.arrived;
  // The browser keeps the page and shows another one. This does not always hide it first.
  await page.evaluate(() => dispatchEvent(new Event("pagehide")));
  await answer.release();
  await expect(page.getByText(SECRET)).toBeHidden();
  await expect(page.getByText("Loading")).toBeVisible(); // and no problem that nobody has
  await page.evaluate(() => dispatchEvent(new Event("pageshow")));
  await expect(page.getByText(SECRET)).toBeVisible();
});

test("a message of another tab does not uncover a page in the background", async ({
  page,
  context,
  openAs,
}) => {
  await openAs("admin", "/#/users");
  await showSecret(page);
  const other = await context.newPage();
  await other.goto("/");
  await setVisible(page, false);
  const checked = page.waitForResponse("**/api/session");
  await other.evaluate(() => new BroadcastChannel("hcr.session").postMessage("password"));
  await checked;
  await page.waitForTimeout(200); // long enough to show it by mistake
  await expect(page.getByText(SECRET)).toBeHidden();
  await setVisible(page, true);
  await expect(page.getByText(SECRET)).toBeVisible();
});

test("the same person finds everything as before the break", async ({
  page,
  openAs,
  expectProblem,
}) => {
  test.setTimeout(30_000);
  expectProblem(NO_CONNECTION);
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
  // The first question can come too early, before the connection really works.
  await expect(name).toBeVisible({ timeout: 15_000 });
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

async function sendNewPassword(page: Page) {
  const next = "invented-better-word";
  await page.getByLabel("Current password").fill(LOGINS.admin.password);
  await page.getByLabel("New password", { exact: true }).fill(next);
  await page.getByLabel("Repeat new password").fill(next);
  await page.getByRole("button", { name: "Save new password" }).click();
}

test("an old answer to a new password does not bring back the person", async ({
  page,
  openAs,
  become,
}) => {
  await openAs("admin", "/#/account");
  const old = await holdAnswer(page, "**/api/me/password", "PUT");
  await sendNewPassword(page);
  await old.arrived;
  await setVisible(page, false);
  await become("resident");
  const check = await holdAnswer(page, "**/api/session");
  await setVisible(page, true);
  await check.arrived;
  const again = await holdAnswer(page, "**/api/session");
  await old.release();
  const covered = page.getByRole("dialog", { name: "Home Control Room" });
  await expect(covered).toBeVisible();
  await expect(page.getByRole("heading", { name: "Account" })).toBeHidden();
  await check.release();
  await again.release();
  await isAtStartAsResident(page);
});

test("an old answer to a new password also counts nothing after the check", async ({
  page,
  openAs,
  become,
}) => {
  await openAs("admin", "/#/account");
  const old = await holdAnswer(page, "**/api/me/password", "PUT");
  await sendNewPassword(page);
  await old.arrived;
  await setVisible(page, false);
  await become("resident");
  await setVisible(page, true);
  await isAtStartAsResident(page);
  await old.release();
  await isAtStartAsResident(page);
});

test("the same person hears that nobody knows whether a change was saved", async ({
  page,
  openAs,
}) => {
  await openAs("resident", "/#/tickets/1");
  await page.getByRole("textbox").fill("Window is open");
  const old = await holdAnswer(page, "**/api/tickets/1/comments", "POST");
  await page.getByRole("button", { name: "Add comment" }).click();
  await old.arrived;
  await setVisible(page, false);
  await setVisible(page, true);
  await expect(page.getByRole("textbox")).toBeVisible();
  await old.release();
  await expect(page.getByRole("alert").filter({ hasText: "Check whether" })).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveValue("Window is open");
});

test("data that was asked for before the break is asked for again", async ({ page, openAs }) => {
  await page.clock.install();
  await openAs("resident");
  // Otherwise the jump of the clock ends the first question, and the next one comes much later.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
  const old = await holdAnswer(page, "**/api/rooms");
  await page.clock.runFor(31_000);
  await old.arrived;
  await setVisible(page, false);
  await setVisible(page, true);
  const again = page.waitForResponse("**/api/rooms");
  await old.release();
  await again;
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
  await expect(page.getByText("The control room has a problem")).toHaveCount(0);
});

test("a login during a break is noticed, although its answer does not count", async ({ page }) => {
  await page.goto("/#/");
  const old = await holdAnswer(page, "**/api/session", "POST");
  await logIn(page, LOGINS.resident);
  await old.arrived;
  await setVisible(page, false);
  await setVisible(page, true);
  await old.release();
  await isAtStartAsResident(page);
});

test("the login form is empty and covered after a break", async ({ page }) => {
  await page.goto("/");
  const [name, password] = [
    page.getByLabel("User name"),
    page.getByLabel("Password", { exact: true }),
  ];
  await name.fill("invented-name");
  await password.fill(SECRET);
  await page.getByRole("button", { name: "Show password" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await setVisible(page, false);
  await expect(password).toBeHidden();
  const answer = await holdAnswer(page, "**/api/session");
  await setVisible(page, true);
  await answer.arrived;
  await expect(password).toBeHidden();
  await answer.release();
  await expect(password).toBeVisible();
  await expect(password).toHaveValue("");
  await expect(password).toHaveAttribute("type", "password");
  await expect(name).toHaveValue(""); // nobody has said who typed it
});

test("typed passwords do not stay for the same person either", async ({ page, openAs }) => {
  await openAs("admin", "/#/account");
  const fields = ["Current password", "New password", "Repeat new password"].map((label) =>
    page.getByLabel(label, { exact: true }),
  );
  for (const field of fields) await field.fill(SECRET);
  for (const button of await page.getByRole("button", { name: "Show password" }).all()) {
    await button.click();
  }
  await setVisible(page, false);
  await setVisible(page, true);
  for (const field of fields) {
    await expect(field).toBeVisible();
    await expect(field).toHaveValue("");
    await expect(field).toHaveAttribute("type", "password");
  }

  // The admin types passwords for others too. The rest of the form stays.
  await page.goto("/#/users");
  await page.getByRole("button", { name: "Edit Kim" }).click();
  await page.getByRole("button", { name: "Reset password" }).click();
  const temporary = page.getByLabel("Temporary password");
  await temporary.fill(SECRET);
  await setVisible(page, false);
  await setVisible(page, true);
  await expect(temporary).toBeVisible();
  await expect(temporary).toHaveValue("");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Add user" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Jo");
  await temporary.fill(SECRET);
  await setVisible(page, false);
  await setVisible(page, true);
  await expect(temporary).toBeVisible();
  await expect(temporary).toHaveValue("");
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Jo");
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
