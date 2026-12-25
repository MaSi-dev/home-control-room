import { LOGINS } from "../../mock/api.ts";
import { expect, logIn, test } from "./fixtures.ts";

test("a temporary password must be changed before anything else", async ({
  page,
  mock,
  expectProblem,
}) => {
  expectProblem(/401 .*\/api\/me\/password/);
  const next = "invented-new-word";
  await page.goto("/#/account");
  await logIn(page, LOGINS.temporary);
  await expect(page.getByRole("heading", { name: "Choose your own password" })).toBeVisible();
  await expect(page.getByRole("navigation")).toHaveCount(0);

  // Reloading is no way around it.
  await page.reload();
  const save = page.getByRole("button", { name: "Save new password" });
  await page.getByLabel("Temporary password").fill("wrong");
  await page.getByLabel("New password", { exact: true }).fill("short");
  await save.click();
  await expect(page.getByText("Use at least 12 characters.")).toBeVisible();
  await expect(page.getByLabel("New password", { exact: true })).toBeFocused();

  await page.getByLabel("New password", { exact: true }).fill(next);
  await page.getByLabel("Repeat new password").fill(`${next}s`);
  await save.click();
  await expect(page.getByText("The two passwords are different.")).toBeVisible();

  await page.getByLabel("Repeat new password").fill(next);
  await save.click();
  await expect(page.getByText("This is not your current password.")).toBeVisible();
  expect(mock.requests.filter((one) => one === "GET /api/rooms")).toEqual([]);

  await page.getByLabel("Temporary password").fill(LOGINS.temporary.password);
  await save.click();
  await expect(page.getByRole("heading", { name: "Account", level: 1 })).toBeVisible();
});

test("password managers get the right hints", async ({ page, mock }) => {
  expect(mock.requests).toEqual([]);
  await page.goto("/");
  const kinds = () =>
    page
      .locator("form input")
      .evaluateAll((all) => all.map((one) => one.getAttribute("autocomplete")));
  await expect(page.getByLabel("User name")).toBeVisible();
  expect(await kinds()).toEqual(["username", "current-password"]);
  await logIn(page, LOGINS.temporary);
  await expect(page.getByLabel("New password", { exact: true })).toBeVisible();
  expect(await kinds()).toEqual(["username", "current-password", "new-password", "new-password"]);
});

test("after a lost session, the login returns to the same page", async ({
  page,
  mock,
  openAs,
  expectProblem,
}) => {
  expectProblem(/401 /);
  await openAs("resident", "/#/rooms/3?range=7d");
  await expect(page.getByRole("slider", { name: "Humidity" })).toBeVisible();
  mock.endAllSessions();
  await page.getByRole("radio", { name: "30 days" }).click();
  await expect(page.getByText("Your session has ended.")).toBeVisible();
  // Nothing private stays on the screen.
  await expect(page.getByText("Bathroom")).toHaveCount(0);
  await logIn(page, LOGINS.resident);
  await expect(page.getByRole("heading", { name: "Bathroom", level: 1 })).toBeVisible();
  await expect(page.getByRole("radio", { name: "30 days" })).toBeChecked();
});

test("after a logout, the next person starts at the overview", async ({ page, openAs }) => {
  await openAs("admin", "/#/account");
  await page.getByRole("button", { name: "Log out" }).click();
  await logIn(page, LOGINS.resident);
  await expect(page.getByRole("heading", { name: "5 rooms need a look" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Users" })).toHaveCount(0);
});

test("too many attempts say how long to wait", async ({ page, mock, expectProblem }) => {
  expectProblem(/(401|429) .*\/api\/session/);
  await page.goto("/");
  for (let count = 1; count <= 6; count++) {
    await logIn(page, { username: "alex", password: "wrong" });
    await expect
      .poll(() => mock.requests.filter((one) => one.startsWith("POST")).length)
      .toBe(count);
    await expect(page.getByRole("button", { name: "Log in" })).toBeEnabled();
  }
  await expect(page.getByRole("alert")).toHaveText("Too many attempts. Try again in 15 minutes.");
});

test("empty fields are marked and nothing is sent", async ({ page, mock }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByLabel("User name")).toBeFocused();
  await expect(page.getByLabel("User name")).toHaveAccessibleDescription("This is missing.");
  expect(mock.requests.filter((one) => one.startsWith("POST"))).toEqual([]);
});

test("a login in another tab does not break this one", async ({
  page,
  mock,
  openAs,
  expectProblem,
}) => {
  expectProblem(/403 .*\/api\/users\/2/);
  await openAs("admin", "/#/users");
  mock.renewCsrfTokens();
  await page.getByRole("button", { name: "Edit Sam" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Samira");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Samira is saved.")).toBeVisible();
});

test("residents see no pages for admins", async ({ page, mock, openAs }) => {
  await openAs("resident");
  await expect(page.getByRole("navigation").getByRole("link")).toHaveText([
    "Rooms",
    "Tickets",
    "Account",
  ]);
  for (const path of ["/#/users", "/#/audit"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: "Only for admins" })).toBeVisible();
  }
  expect(mock.requests.filter((one) => /users|audit/.test(one))).toEqual([]);
});

test("an unknown page and an unknown room say so", async ({ page, openAs }) => {
  await openAs("resident", "/#/nothing");
  await expect(page.getByRole("heading", { name: "This page does not exist" })).toBeVisible();
  await page.goto("/#/rooms/99");
  await expect(page.getByRole("heading", { name: "This room does not exist" })).toBeVisible();
});

test("a failed logout is not silent, also with a temporary password", async ({
  page,
  mock,
  openAs,
  expectProblem,
}) => {
  expectProblem(/503 .*\/api\/session/);
  await openAs("temporary");
  mock.failure = "unavailable";
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "problem right now" })).toBeVisible();
  mock.failure = null;
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
});
