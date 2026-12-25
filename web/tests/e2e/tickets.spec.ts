import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const card = (page: Page, name: string) =>
  page.getByRole("main").getByRole("listitem").filter({ hasText: name });
const entries = (page: Page) => page.locator(".history").getByRole("listitem");
const save = (page: Page) => page.getByRole("button", { name: "Save", exact: true }).click();

test("the overview and the room lead to the open ticket", async ({ page, openAs }) => {
  await openAs("resident");
  await card(page, "Bathroom").getByRole("link", { name: "Ticket INC-000057" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bathroom: too humid");
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await expect(page.getByRole("link", { name: "Tickets", exact: true })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.getByRole("link", { name: "Show the room" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bathroom");
  await page.getByRole("link", { name: "Ticket INC-000057" }).click();
  await expect(page).toHaveURL(/#\/tickets\/57$/);
  // The rest of the plate still opens the room.
  await page.goto("/#/");
  await card(page, "Bathroom").click({ position: { x: 20, y: 20 } });
  await expect(page).toHaveURL(/#\/rooms\/3$/);
});

test("lists open, closed and all tickets, page by page", async ({ page, openAs, mock }) => {
  await openAs("resident", "/#/tickets");
  const rows = page.locator(".tickets").getByRole("listitem");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("Bathroom: too humid INC-000057");
  await expect(rows.nth(0)).toContainText("In progress");
  await expect(rows.nth(0)).toContainText("Priority: Medium");
  await expect(rows.nth(0)).toContainText("Assignee: Sam");
  await expect(rows.nth(0)).not.toContainText("Overdue");
  await expect(rows.nth(1)).toContainText("Overdue");

  await page.getByRole("radio", { name: "Closed" }).check();
  await expect(page).toHaveURL(/state=closed$/);
  await expect(rows).toHaveCount(50);
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(rows).toHaveCount(55);
  await expect(page.getByText("5 more tickets")).toBeAttached();
  await expect(page.getByRole("button", { name: "Load more" })).toHaveCount(0);
  await page.getByRole("radio", { name: "All" }).check();
  await expect(rows.nth(0)).toContainText("INC-000057");

  mock.tickets = [];
  await page.getByRole("radio", { name: "Open" }).check();
  await expect(page.getByRole("heading", { name: "No open tickets" })).toBeVisible();
});

test("the list refreshes and keeps the pages that were loaded", async ({ page, openAs, mock }) => {
  await page.clock.install();
  await openAs("resident", "/#/tickets?state=all");
  const rows = page.locator(".tickets").getByRole("listitem");
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(rows).toHaveCount(57);
  mock.closeBySystem(57);
  await page.clock.runFor(31_000);
  await expect(rows.nth(0)).toContainText("Closed");
  await expect(rows).toHaveCount(57);
});

test("a resident handles a ticket", async ({ page, openAs, mock }) => {
  await openAs("resident", "/#/tickets/56");
  await expect(page.getByText("Overdue")).toBeVisible();
  await expect(page.getByText("71.4%")).toBeVisible();
  await expect(
    page.getByText("Open above 65%, close below 60%, each for 30 minutes"),
  ).toBeVisible();
  await save(page);
  await expect(page.getByText("You have not changed anything yet.")).toBeVisible();

  await page.getByLabel("Status").selectOption("In progress");
  await page.getByLabel("Priority").selectOption("Low");
  await page.getByLabel("Assignee").selectOption("Sam (you)");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  await expect(entries(page)).toHaveCount(3);
  await expect(entries(page).last()).toContainText("Sam changed the ticket");
  await expect(entries(page).last()).toContainText("Status: On hold → In progress");
  await expect(entries(page).last()).toContainText("Priority: High → Low");
  await expect(entries(page).last()).toContainText("Assignee: Alex → Sam");
  await expect(page.getByText("Overdue")).toHaveCount(0); // 72 hours now
  expect(mock.requests.filter((one) => one.startsWith("PATCH"))).toHaveLength(1);

  await page.getByLabel("Assignee").selectOption("Nobody");
  await page.getByLabel("Status").selectOption("Closed");
  await expect(page.getByText(/If the room stays too humid, a new one opens/)).toBeVisible();
  await save(page);
  await expect(page.getByText("This ticket is closed.")).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await page.goto("/#/");
  await expect(card(page, "Wine cellar").getByRole("link", { name: /Ticket/ })).toHaveCount(0);
});

test("comments are only text, also in a closed ticket", async ({ page, openAs }) => {
  await openAs("resident", "/#/tickets/55");
  await expect(page.getByText("This ticket is closed.")).toBeVisible();
  const field = page.getByLabel("New comment");
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.getByText("This is missing.")).toBeVisible();
  await expect(field).toBeFocused();
  const text = "<img src=x onerror=alert(1)> & <b>bold</b>\nsecond line";
  await field.fill(text);
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.getByText("The comment is added.")).toBeVisible();
  await expect(field).toHaveValue("");
  await expect(page.getByText("This is missing.")).toHaveCount(0);
  await expect(entries(page)).toHaveCount(3);
  const comment = entries(page).last().locator(".comment");
  await expect(comment).toHaveText(text);
  expect(await comment.evaluate((one) => one.textContent)).toBe(text);
  await expect(comment).toHaveCSS("white-space", /pre-(line|wrap)/);
  await expect(comment.locator("*")).toHaveCount(0);
  await field.fill("x".repeat(2001));
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.getByText("Use at most 2000 characters.")).toBeVisible();
});

test("a change of someone else is shown first, and nothing typed is lost", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/57/);
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("New comment").fill("Not sent yet");
  await page.getByLabel("Priority").selectOption("High");
  // Alex is faster.
  const ticket = mock.ticket(57);
  ticket.status = "on_hold";
  ticket.version += 1;
  await save(page);
  await expect(page.getByRole("alert").filter({ hasText: "Someone else changed" })).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveValue("on_hold");
  await expect(page.getByLabel("Priority")).toHaveValue("high");
  await expect(page.getByLabel("New comment")).toHaveValue("Not sent yet");
  expect(ticket.priority).toBe("medium");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  expect([ticket.status, ticket.priority]).toEqual(["on_hold", "high"]);
  await expect(page.getByLabel("New comment")).toHaveValue("Not sent yet");
});

test("a refresh does not hide that someone else changed the ticket", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/57/);
  await page.clock.install();
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("Priority").selectOption("Low");
  mock.ticket(57).priority = "critical";
  mock.ticket(57).version += 1;
  await page.clock.runFor(31_000);
  await expect(page.getByText("Priority: Critical")).toBeVisible();
  await expect(page.getByLabel("Priority")).toHaveValue("low");
  // Another choice does not mean that the person has noticed it.
  await page.getByLabel("Assignee").selectOption("Nobody");
  await save(page);
  await expect(page.getByText(/Someone else changed this ticket/)).toBeVisible();
  expect(mock.ticket(57).priority).toBe("critical");
});

test("a slow answer does not bring back the old state", async ({ page, openAs }) => {
  await page.clock.install();
  await openAs("resident", "/#/tickets/57");
  await expect(entries(page)).toHaveCount(3);
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  let answered = () => {};
  const refresh = new Promise<void>((resolve) => {
    answered = resolve;
  });
  await page.route("**/api/tickets/57", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const response = await route.fetch();
    answered();
    await held;
    await route.fulfill({ response });
  });
  await page.clock.runFor(31_000);
  await refresh;
  await page.getByLabel("Priority").selectOption("Low");
  await save(page);
  await expect(entries(page)).toHaveCount(4);
  const old = page.waitForResponse((one) => one.request().method() === "GET");
  release();
  await (await old).finished();
  await page.clock.runFor(1000);
  await expect(entries(page)).toHaveCount(4);
  await expect(page.getByLabel("Priority")).toHaveValue("low");
});

test("the system closes a ticket while a person writes", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/57/);
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("New comment").fill("Window closed again");
  await page.getByLabel("Status").selectOption("On hold");
  mock.closeBySystem(57);
  await save(page);
  await expect(page.getByText(/This ticket was closed in the meantime/)).toBeVisible();
  await expect(entries(page).last()).toContainText("System closed the ticket");
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(entries(page).last()).toContainText("Window closed again");
});

test("an assignee who is not active any more stays until someone changes it", async ({
  page,
  openAs,
  mock,
}) => {
  mock.ticket(57).assignee = { id: 4, display_name: "Robin" };
  await openAs("resident", "/#/tickets/57");
  await expect(page.getByLabel("Assignee")).toHaveValue("4");
  await page.getByLabel("Priority").selectOption("Low");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  await expect(page.getByLabel("Assignee")).toHaveValue("4");
  await page.getByLabel("Assignee").selectOption("Nobody");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  // Now nobody can choose Robin again.
  await expect(page.getByRole("option", { name: "Robin" })).toHaveCount(0);
});

test("a person who has just become inactive cannot be chosen", async ({
  page,
  openAs,
  expectProblem,
}) => {
  expectProblem(/422 .*\/api\/tickets\/57/);
  await page.route("**/api/people", (route) =>
    route.fulfill({ json: { items: [{ id: 4, display_name: "Robin" }] } }),
  );
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("Assignee").selectOption("Robin");
  await save(page);
  await expect(page.getByText("This person cannot be chosen any more.")).toBeVisible();
  await expect(page.getByLabel("Assignee")).toHaveValue("4");
});

test("an unknown ticket and a missing connection say so", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/(404|503) /);
  await openAs("resident", "/#/tickets/999");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("This ticket does not exist");
  mock.failure = "unavailable";
  await page.goto("/#/tickets/57");
  await expect(page.getByRole("alert")).toContainText("The control room has a problem");
  mock.failure = null;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bathroom: too humid");
});

test("an admin changes the limits of a room", async ({ page, openAs, mock }) => {
  await openAs("admin", "/#/rooms/3");
  await expect(page.getByText(/above 65% for 30 minutes.* below 60%/)).toBeVisible();
  await page.getByRole("button", { name: "Change limits" }).click();
  const dialog = page.getByRole("dialog", { name: "Humidity limits: Bathroom" });
  const open = dialog.getByLabel("Open a ticket above (%)");
  await expect(open).toHaveValue("65");
  await open.fill("70.55");
  await dialog.getByLabel("For this long (minutes)").fill("4");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog.getByText(/from 30 to 95, with one decimal/)).toBeVisible();
  await expect(dialog.getByText("Use a whole number from 5 to 240.")).toBeVisible();
  await expect(open).toBeFocused();
  await open.fill("59");
  await expect(dialog.getByText("This must be lower than the limit for opening.")).toBeVisible();
  expect(mock.requests.filter((one) => one.startsWith("PUT"))).toEqual([]);
  await open.fill("70,5");
  await dialog.getByLabel("For this long (minutes)").fill("45");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("The limits are saved.")).toBeVisible();
  await expect(page.getByText(/above 70.5% for 45 minutes.* below 60%/)).toBeVisible();
  await expect(page.getByText("Too humid above 70.5%").first()).toBeAttached();
  await page.goto("/#/audit");
  await expect(page.locator(".log li").first()).toContainText(
    "Alex changed the humidity limits: Bathroom",
  );
  await expect(page.locator(".log li").first()).toContainText("Too humid above: 65% → 70.5%");
});

test("a resident reads the limits but cannot change them", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(page.getByText(/above 65% for 30 minutes/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Change limits" })).toHaveCount(0);
});

test("the log names the ticket", async ({ page, openAs }) => {
  await openAs("admin", "/#/audit");
  const entry = page.locator(".log li").filter({ hasText: "Sam changed a ticket" }).first();
  await expect(entry).toContainText("INC-000057");
  await expect(entry).toContainText(
    "Room: Bathroom, Status: New → In progress, Assignee: Nobody → Sam",
  );
});

test("tickets speak German", async ({ page, openAs }) => {
  await page.addInitScript(() => localStorage.setItem("hcr.language", "de"));
  await openAs("resident", "/#/tickets/57");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bad: zu feucht");
  await expect(page.getByLabel("Zuständig")).toBeVisible();
  await expect(entries(page).nth(1)).toContainText("Status: Neu → In Arbeit");
});
