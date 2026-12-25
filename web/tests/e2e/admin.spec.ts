import { expect, holdAnswer, logIn, test } from "./fixtures.ts";

test("a new user gets a strong temporary password", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Add user" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a user" });
  await dialog.getByLabel("Name", { exact: true }).fill("Jo");
  await dialog.getByLabel("User name").fill("Jo.W");
  await dialog.getByRole("button", { name: "Suggest a password" }).click();
  const password = await dialog.getByLabel("Temporary password").inputValue();
  expect(password).toMatch(/^\w{5}(-\w{5}){3}$/);
  await dialog.getByRole("button", { name: "Add user" }).click();

  const handOver = page.getByRole("dialog", { name: "Jo can log in now" });
  await expect(handOver).toContainText(password);
  await expect(handOver).toContainText("jo.w");
  await handOver.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText(password)).toHaveCount(0);
  const row = page.getByRole("listitem").filter({ hasText: "jo.w" });
  await expect(row).toContainText("Has a temporary password");

  await page.goto("/#/account");
  await page.getByRole("button", { name: "Log out" }).click();
  await logIn(page, { username: "jo.w", password });
  await expect(page.getByRole("heading", { name: "Choose your own password" })).toBeVisible();
});

test("a taken user name and wrong fields are explained at the field", async ({
  page,
  openAs,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/users/);
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Add user" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Add user" }).click();
  await expect(dialog.getByLabel("Name", { exact: true })).toBeFocused();
  await expect(dialog.getByText("This is missing.").first()).toBeVisible();
  await dialog.getByLabel("Name", { exact: true }).fill("Another Sam");
  // Every problem has its own text.
  const name = dialog.getByLabel("User name");
  for (const [typed, text] of [
    ["sa", "Use at least 3 characters."],
    ["s".repeat(33), "Use at most 32 characters."],
    ["säm", "Use only a to z, 0 to 9, dot, dash and underscore."],
  ] as const) {
    await name.fill(typed);
    await expect(name).toHaveAccessibleDescription(new RegExp(`${text}$`));
  }
  await name.fill("sam");
  await dialog.getByLabel("Temporary password").fill("invented-other-word");
  await dialog.getByRole("button", { name: "Add user" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("This user name is already taken.");
  await expect(dialog.getByLabel("User name")).toBeFocused();
});

test("name, role and access can be changed", async ({ page, mock, openAs }) => {
  await openAs("admin", "/#/users");
  const edit = page.getByRole("button", { name: "Edit Sam" });
  await edit.click();
  await page.getByLabel("Name", { exact: true }).fill("Samira");
  await page.getByRole("radio", { name: "Admin" }).check();
  await page.getByRole("checkbox", { name: "Can log in" }).uncheck();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status").getByText("Samira is saved.")).toBeVisible();
  const row = page.getByRole("listitem").filter({ hasText: "Samira" });
  await expect(row).toContainText("Admin");
  await expect(row).toContainText("Inactive");

  // Without a change, nothing is sent.
  const before = mock.requests.filter((one) => one.startsWith("PATCH")).length;
  await page.getByRole("button", { name: "Edit Samira" }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(mock.requests.filter((one) => one.startsWith("PATCH"))).toHaveLength(before);
});

test("a slow list of users does not bring back an old name", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  async function rename(from: string, to: string) {
    await page.getByRole("button", { name: `Edit ${from}`, exact: true }).click();
    await page.getByLabel("Name", { exact: true }).fill(to);
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("status").getByText(`${to} is saved.`)).toBeVisible();
  }
  await expect(page.getByRole("button", { name: "Edit Sam" })).toBeVisible();
  const list = await holdAnswer(page, "**/api/users");
  await rename("Sam", "Samira");
  await list.arrived;
  await rename("Kim", "Kimberly");
  await expect(page.getByRole("heading", { name: "Kimberly" })).toBeVisible();
  await list.release();
  await expect(page.getByRole("heading", { name: "Kimberly" })).toBeVisible();
});

test("the last admin cannot be removed", async ({ page, openAs, expectProblem }) => {
  expectProblem(/409 .*\/api\/users\/1/);
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Edit Alex" }).click();
  await expect(page.getByRole("button", { name: "Reset password" })).toHaveCount(0);
  await page.getByRole("radio", { name: "Resident" }).check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "This is the last active admin.",
  );
});

test("a forgotten password can be reset", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Edit Sam" }).click();
  await page.getByRole("button", { name: "Reset password" }).click();
  const dialog = page.getByRole("dialog", { name: "New password for Sam" });
  await dialog.getByLabel("Temporary password").fill("invented-reset-word");
  await dialog.getByRole("button", { name: "Set password" }).click();
  await expect(page.getByRole("dialog", { name: "Sam can log in now" })).toContainText(
    "invented-reset-word",
  );
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Sam" })).toContainText(
    "Has a temporary password",
  );
});

test("Escape closes a dialog and returns the focus", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  const edit = page.getByRole("button", { name: "Edit Kim" });
  await edit.click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(edit).toBeFocused();
});

test("the log is readable and loads more", async ({ page, openAs }) => {
  await openAs("admin", "/#/audit");
  const entries = page.getByRole("main").locator("ol > li");
  await expect(entries).toHaveCount(50);
  await expect(entries.filter({ hasText: "Alex added a user: Kim" }).first()).toContainText(
    "User name: kim, Role: Resident",
  );
  await expect(entries.filter({ hasText: "changed a user: Robin" }).first()).toContainText(
    "Can log in: yes → no",
  );
  await expect(entries.filter({ hasText: "changed a user: Robin" }).first()).toContainText(
    "User name: robin",
  );
  await expect(entries.filter({ hasText: "Failed login: Sam" }).first()).toContainText(
    "User name: sam",
  );
  await expect(entries.filter({ hasText: "System reset a password: Alex" }).first()).toBeVisible();
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(entries).toHaveCount(64);
  await expect(page.getByText("This is the beginning of the log.")).toBeVisible();
  await expect(page.getByText("14 more entries")).toBeAttached();
});

test("the own password can be changed in the account", async ({ page, openAs }) => {
  const [old, next] = ["invented-resident-word", "invented-better-word"];
  await openAs("resident", "/#/account");
  await page.getByLabel("Current password").fill(old);
  await page.getByLabel("New password", { exact: true }).fill(old);
  await page.getByLabel("Repeat new password").fill(old);
  await page.getByRole("button", { name: "Save new password" }).click();
  await expect(page.getByText("Choose a password that is different")).toBeVisible();
  await page.getByLabel("New password", { exact: true }).fill(next);
  await page.getByLabel("Repeat new password").fill(next);
  await page.getByRole("button", { name: "Save new password" }).click();
  await expect(page.getByText("Your password is changed.")).toBeVisible();
  await expect(page.getByLabel("Current password")).toHaveValue("");
  await page.getByRole("button", { name: "Log out" }).click();
  await logIn(page, { username: "sam", password: next });
  await expect(page.getByRole("navigation")).toBeVisible();
});

test("an inactive user still cannot log in after a reset, but can be activated", async ({
  page,
  mock,
  openAs,
  expectProblem,
}) => {
  expectProblem(/503 .*\/api\/users\/4/);
  const password = "invented-reset-word";
  await openAs("admin", "/#/users");
  await page.getByRole("button", { name: "Edit Robin" }).click();
  await page.getByRole("button", { name: "Reset password" }).click();
  await page.getByLabel("Temporary password").fill(password);
  await page.getByRole("button", { name: "Set password" }).click();
  const dialog = page.getByRole("dialog", { name: "Robin has a new password" });
  await expect(dialog).toContainText("Robin is inactive and cannot log in.");
  await expect(dialog).toContainText(password);
  await expect(page.getByText("can log in now")).toHaveCount(0);

  const activate = page.getByRole("button", { name: "Activate user" });
  mock.failure = "unavailable";
  await activate.click();
  await expect(page.getByRole("alert").filter({ hasText: "problem right now" })).toBeVisible();
  mock.failure = null;
  await activate.click();
  await expect(page.getByRole("dialog", { name: "Robin can log in now" })).toContainText(password);
  await expect(page.getByRole("button", { name: "Done" })).toBeFocused();
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Robin" })).not.toContainText(
    "Inactive",
  );
  await page.goto("/#/account");
  await page.getByRole("button", { name: "Log out" }).click();
  await logIn(page, { username: "robin", password });
  await expect(page.getByRole("heading", { name: "Choose your own password" })).toBeVisible();
});
