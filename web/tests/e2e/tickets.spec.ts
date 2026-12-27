import type { Page } from "@playwright/test";
import { expect, holdAnswer, loseAnswer, test } from "./fixtures.ts";

const card = (page: Page, name: string) =>
  page.getByRole("main").getByRole("listitem").filter({ hasText: name });
const entries = (page: Page) => page.locator(".history").getByRole("listitem");
const LIMITS =
  "A ticket opens when the average humidity of 30 minutes is above 65%. It closes when all readings of the same time are below 60%.";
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

test("the list also refreshes older pages", async ({ page, openAs, mock }) => {
  await page.clock.install();
  await openAs("resident", "/#/tickets?state=all");
  const rows = page.locator(".tickets").getByRole("listitem");
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(rows).toHaveCount(57);
  await expect(rows.last()).toContainText("Priority: Medium");
  mock.ticket(1).priority = "high";
  await page.clock.runFor(31_000);
  await expect(rows.last()).toContainText("Priority: High");
  await expect(rows).toHaveCount(57);
});

test("a slow refresh does not remove a page that was loaded meanwhile", async ({
  page,
  openAs,
}) => {
  await page.clock.install();
  await openAs("resident", "/#/tickets?state=all");
  const rows = page.locator(".tickets").getByRole("listitem");
  await expect(rows).toHaveCount(50);
  const refresh = await holdAnswer(page, "**/api/tickets?state=all");
  await page.clock.runFor(31_000);
  await refresh.arrived;
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(rows).toHaveCount(57);
  await refresh.release();
  await page.clock.runFor(100);
  await expect(rows).toHaveCount(57);
});

test("a resident handles a ticket", async ({ page, openAs, mock }) => {
  await openAs("resident", "/#/tickets/56");
  await expect(page.getByText("Overdue")).toBeVisible();
  await expect(page.getByText("71.4%")).toBeVisible();
  await expect(
    page.getByText(
      "Open if the average of 30 minutes is above 65%, close after 30 minutes below 60%",
    ),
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
  await expect(page.getByText(/still too humid, a new ticket opens after 12 hours/)).toBeVisible();
  await save(page);
  await expect(page.getByText("This ticket is closed.")).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await page.goto("/#/");
  await expect(card(page, "Wine cellar").getByRole("link", { name: /Ticket/ })).toHaveCount(0);
});

const openDialog = async (page: Page) => {
  await page.getByRole("button", { name: "Reopen the ticket" }).click();
  return page.getByRole("dialog", { name: /^Reopen INC-/ });
};

test("a resident reopens a closed ticket with a reason", async ({ page, openAs, mock }) => {
  await openAs("resident", "/#/tickets/55");
  await expect(page.getByText("You can still add comments, or reopen it.")).toBeVisible();
  await expect(page.locator(".facts")).not.toContainText("Reopened");
  const dialog = await openDialog(page);
  const reason = dialog.getByLabel("Reason");
  await expect(dialog.getByText(/its target time counts from now/)).toBeVisible();
  await reason.fill("  \n ");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByText("This is missing.")).toBeVisible();
  await expect(reason).toBeFocused();
  await reason.fill("x".repeat(2001));
  await expect(dialog.getByText("Use at most 2000 characters.")).toBeVisible();
  expect(mock.requests.filter((one) => one.startsWith("POST"))).toEqual([]);

  const text = "<b>Mould</b> behind the shelf.\nLook again tomorrow.";
  await reason.fill(text);
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("The ticket is open again.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await expect(page.getByLabel("Status")).toHaveValue("in_progress");
  const facts = page.locator(".facts");
  await expect(facts).toContainText("ReopenedSat 15 Jun, 14:00");
  await expect(facts).toContainText("Target timeSun 16 Jun, 14:00 counts from the reopening");
  await expect(facts).not.toContainText("Closed");
  await expect(page.getByText("Overdue")).toHaveCount(0);
  await expect(entries(page).last()).toContainText("Sam reopened the ticket");
  await expect(entries(page).last()).toContainText("Status: Closed → In progress");
  await expect(entries(page).last().locator(".comment")).toHaveText(text);
  await expect(entries(page).last().locator(".comment *")).toHaveCount(0);

  // The ticket is a normal one again.
  await page.getByLabel("Priority").selectOption("High");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  await page.goto("/#/tickets");
  await expect(page.locator(".tickets li").last()).toContainText("Reopened Sat 15 Jun, 14:00");
});

test("a room with another open ticket keeps that one", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/54\/reopen/);
  await openAs("resident", "/#/tickets/54");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("Still damp");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByRole("alert")).toHaveText(
    "This room already has another open ticket. Use that one, or close it first.",
  );
  await expect(dialog.getByLabel("Reason")).toHaveValue("Still damp");
  expect(mock.ticket(54).status).toBe("closed");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Reopen the ticket" })).toBeFocused();
});

test("someone else is faster while a person writes a reason", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/55\/reopen/);
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("Still damp");
  // First only a comment, so the reason may still fit.
  mock.ticket(55).version += 1;
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByRole("alert")).toContainText("it is closed now");
  await expect(dialog.getByLabel("Reason")).toHaveValue("Still damp");
  expect(mock.ticket(55).status).toBe("closed");
  // Then somebody reopens it.
  Object.assign(mock.ticket(55), { status: "on_hold", closed_at: null, version: 4 });
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: "already reopened" })).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveValue("on_hold");
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  expect(mock.ticket(55).history.map((one) => one.kind)).not.toContain("reopened");
  // Nothing typed is lost.
  await expect(page.getByLabel("New comment")).toHaveValue("Still damp");
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(entries(page).last()).toContainText("Still damp");
});

test("a reason that was not saved does not replace a comment", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/409 .*\/api\/tickets\/55\/reopen/);
  await openAs("resident", "/#/tickets/55");
  await page.getByLabel("New comment").fill("Not sent yet");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("Still damp");
  // The same person did it in another tab, with another reason.
  mock.reopen(55, "resident", "Another reason");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(page.getByText("Your reason is not saved.")).toBeVisible();
  await expect(page.getByLabel("New comment")).toHaveValue("Not sent yet\n\nStill damp");
});

test("the answer to a reopening gets lost", async ({ page, openAs, mock, expectProblem }) => {
  expectProblem(/ERR_FAILED|409 .*\/api\/tickets\/55\/reopen/);
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("  Still damp\nin the corner ");
  await loseAnswer(page, "**/api/tickets/55/reopen", "POST");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByRole("alert")).toContainText("No connection.");
  expect(mock.ticket(55).status).toBe("in_progress");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("The ticket is open again.")).toBeVisible();
  await expect(page.getByText("in the meantime")).toHaveCount(0);
  await expect(page.getByLabel("New comment")).toHaveValue("");
  expect(mock.ticket(55).history.filter((one) => one.kind === "reopened")).toHaveLength(1);
});

test("the answer gets lost, and then the ticket is closed again", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED|409 .*\/api\/tickets\/55\/reopen/);
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("Still damp");
  await loseAnswer(page, "**/api/tickets/55/reopen", "POST");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByRole("alert")).toContainText("No connection.");
  mock.closeBySystem(55);
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog.getByRole("alert")).toContainText("it is closed now");
  await expect(dialog.getByLabel("Reason")).toHaveValue("Still damp");
});

test("the dialog stays as it is while the request runs", async ({ page, openAs, mock }) => {
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  const reason = dialog.getByLabel("Reason");
  await reason.fill("Still damp");
  const answer = await holdAnswer(page, "**/api/tickets/55/reopen", "POST");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await answer.arrived;
  await expect(reason).not.toBeEditable();
  const cancel = dialog.getByRole("button", { name: "Cancel" });
  await expect(cancel).toHaveAttribute("aria-disabled", "true");
  await cancel.click({ force: true });
  // Chrome closes a dialog without a question at the second time.
  for (let count = 0; count < 3; count++) await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  // As after "back" on a phone.
  await dialog.evaluate((one: HTMLDialogElement) => one.close());
  await expect(dialog).toBeVisible();
  await answer.release();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("The ticket is open again.")).toBeVisible();
  expect(mock.ticket(55).history.at(-1)?.text).toBe("Still damp");
});

test("a dialog that the browser closes without a question can be opened again", async ({
  page,
  openAs,
}) => {
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  await dialog.evaluate((one: HTMLDialogElement) => one.close());
  await expect(page.locator("dialog.dialog")).toHaveCount(0);
  await expect(await openDialog(page)).toBeVisible();
});

test("the keyboard is enough to reopen a ticket", async ({ page, openAs, mock, isMobile }) => {
  test.skip(isMobile, "A phone has no Tab key.");
  await openAs("resident", "/#/tickets/55");
  await page.getByRole("button", { name: "Reopen the ticket" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Reason")).toBeFocused();
  await page.keyboard.type("Still damp");
  await page.keyboard.press("Tab"); // Cancel
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Reopen", exact: true })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText("The ticket is open again.")).toBeVisible();
  expect(mock.ticket(55).history.at(-1)?.text).toBe("Still damp");
});

test("the log shows the reopening without its reason", async ({ page, openAs, become }) => {
  await openAs("resident", "/#/tickets/55");
  const dialog = await openDialog(page);
  await dialog.getByLabel("Reason").fill("Invented reason");
  await dialog.getByRole("button", { name: "Reopen" }).click();
  await expect(dialog).toHaveCount(0);
  await become("admin");
  await page.goto("/#/audit");
  await page.reload();
  const entry = page.locator(".log li").first();
  await expect(entry).toContainText("Sam reopened a ticket: INC-000055");
  await expect(entry).toContainText("Room: Kitchen, Status: Closed → In progress");
  await expect(page.getByText("Invented reason")).toHaveCount(0);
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
  await expect(page.getByRole("alert").filter({ hasText: "in the meantime" })).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveValue("on_hold");
  await expect(page.getByLabel("Priority")).toHaveValue("high");
  await expect(page.getByLabel("New comment")).toHaveValue("Not sent yet");
  expect(ticket.priority).toBe("medium");
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  expect([ticket.status, ticket.priority]).toEqual(["on_hold", "high"]);
  await expect(page.getByLabel("New comment")).toHaveValue("Not sent yet");
});

test("the answer to a change gets lost", async ({ page, openAs, mock, expectProblem }) => {
  expectProblem(/ERR_FAILED|409 .*\/api\/tickets\/57/);
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("Priority").selectOption("High");
  await page.getByLabel("Status").selectOption("Closed");
  await loseAnswer(page, "**/api/tickets/57", "PATCH");
  await save(page);
  await expect(page.getByText("No connection.")).toBeVisible();
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  await expect(page.getByText("in the meantime")).toHaveCount(0);
  await expect(page.getByText("This ticket is closed.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  expect(mock.ticket(57).history.filter((one) => one.kind === "closed")).toHaveLength(1);
});

test("a refresh shows a change whose answer got lost", async ({ page, openAs, expectProblem }) => {
  expectProblem(/ERR_FAILED/);
  await page.clock.install();
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("Priority").selectOption("High");
  await loseAnswer(page, "**/api/tickets/57", "PATCH");
  await save(page);
  await expect(page.getByText("No connection.")).toBeVisible();
  await page.clock.runFor(31_000);
  await expect(page.getByText("Priority: Medium → High")).toBeVisible();
  await save(page);
  await expect(page.getByText("The ticket is saved.")).toBeVisible();
  await expect(page.getByText("No connection.")).toHaveCount(0);
});

test("someone else has chosen the same", async ({ page, openAs, mock, expectProblem }) => {
  expectProblem(/409 .*\/api\/tickets\/57/);
  await openAs("resident", "/#/tickets/57");
  await page.getByLabel("Priority").selectOption("High");
  mock.ticket(57).priority = "high";
  mock.ticket(57).version += 1;
  await save(page);
  await expect(page.getByText("in the meantime")).toBeVisible();
  await expect(page.getByText("The ticket is saved.")).toHaveCount(0);
});

test("the answer to a comment gets lost", async ({ page, openAs, mock, expectProblem }) => {
  expectProblem(/ERR_FAILED/);
  await openAs("resident", "/#/tickets/57");
  const field = page.getByLabel("New comment");
  const send = page.getByRole("button", { name: "Add comment" });
  const texts = () =>
    mock
      .ticket(57)
      .history.flatMap((one) => one.text ?? [])
      .slice(1);
  await field.fill("First");
  await loseAnswer(page, "**/api/tickets/57/comments", "POST");
  await send.click();
  await expect(page.getByText("No connection.")).toBeVisible();
  await expect(field).toHaveValue("First");
  await send.click();
  await expect(page.getByText("The comment is added.")).toBeVisible();
  await expect(field).toHaveValue("");
  await expect(entries(page).last()).toContainText("First");
  expect(texts()).toEqual(["First"]);
  // Now the same words are a new comment.
  await field.fill("First");
  await send.click();
  await expect(entries(page)).toHaveCount(5);
  expect(texts()).toEqual(["First", "First"]);
});

test("a comment that never reached the server is sent again", async ({
  page,
  openAs,
  mock,
  expectProblem,
}) => {
  expectProblem(/ERR_FAILED/);
  await openAs("resident", "/#/tickets/57");
  await page.route("**/api/tickets/57/comments", (route) => route.abort(), { times: 1 });
  await page.getByLabel("New comment").fill("First");
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.getByText("No connection.")).toBeVisible();
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.getByText("The comment is added.")).toBeVisible();
  expect(mock.ticket(57).history.at(-1)?.text).toBe("First");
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
  await expect(page.getByText(/This ticket was changed in the meantime/)).toBeVisible();
  expect(mock.ticket(57).priority).toBe("critical");
});

test("a slow answer does not bring back the old state", async ({ page, openAs }) => {
  await page.clock.install();
  await openAs("resident", "/#/tickets/57");
  await expect(entries(page)).toHaveCount(3);
  const refresh = await holdAnswer(page, "**/api/tickets/57");
  await page.clock.runFor(31_000);
  await refresh.arrived;
  await page.getByLabel("Priority").selectOption("Low");
  await save(page);
  await expect(entries(page)).toHaveCount(4);
  await refresh.release();
  await page.clock.runFor(100);
  await expect(entries(page)).toHaveCount(4);
  await expect(page.getByLabel("Priority")).toHaveValue("low");
});

test("what is typed or chosen while something is being saved stays", async ({
  page,
  openAs,
  mock,
}) => {
  await openAs("resident", "/#/tickets/57");
  const comment = await holdAnswer(page, "**/api/tickets/57/comments", "POST");
  const field = page.getByLabel("New comment");
  await field.fill("First");
  await page.getByRole("button", { name: "Add comment" }).click();
  await comment.arrived;
  await field.fill("First, and more");
  await comment.release();
  await expect(page.getByText("The comment is added.")).toBeVisible();
  await expect(field).toHaveValue("First, and more");
  expect(mock.ticket(57).history.at(-1)?.text).toBe("First");

  const change = await holdAnswer(page, "**/api/tickets/57", "PATCH");
  await page.getByLabel("Status").selectOption("On hold");
  await save(page);
  await change.arrived;
  await page.getByLabel("Priority").selectOption("High");
  await change.release();
  await expect(page.getByText("Status: In progress → On hold")).toBeVisible();
  await expect(page.getByLabel("Priority")).toHaveValue("high");
  expect(mock.ticket(57).priority).toBe("medium");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Priority: Medium → High")).toBeVisible();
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
  await expect(page.getByText(LIMITS)).toBeVisible();
  await page.getByRole("button", { name: "Change limits" }).click();
  const dialog = page.getByRole("dialog", { name: "Humidity limits: Bathroom" });
  const open = dialog.getByLabel("Open a ticket above (%)");
  await expect(open).toHaveValue("65");
  await open.fill("70.55");
  await dialog.getByLabel("Time for both (minutes)").fill("4");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog.getByText(/from 30 to 95, with one decimal/)).toBeVisible();
  await expect(dialog.getByText("Use a whole number from 5 to 240.")).toBeVisible();
  await expect(open).toBeFocused();
  await open.fill("59");
  await expect(dialog.getByText("This must be lower than the limit for opening.")).toBeVisible();
  expect(mock.requests.filter((one) => one.startsWith("PUT"))).toEqual([]);
  await open.fill("70,5");
  await dialog.getByLabel("Time for both (minutes)").fill("45");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("The limits are saved.")).toBeVisible();
  await expect(
    page.getByText(/average humidity of 45 minutes is above 70.5%.* below 60%/),
  ).toBeVisible();
  await expect(page.getByText("Too humid above 70.5%").first()).toBeAttached();
  await page.goto("/#/audit");
  await expect(page.locator(".log li").first()).toContainText(
    "Alex changed the humidity limits: Bathroom",
  );
  await expect(page.locator(".log li").first()).toContainText("Too humid above: 65% → 70.5%");
});

test("a slow answer does not bring back the old limits", async ({ page, openAs }) => {
  await page.clock.install();
  await openAs("admin", "/#/rooms/3");
  await expect(page.getByText(LIMITS)).toBeVisible();
  const refresh = await holdAnswer(page, "**/api/rooms");
  await page.clock.runFor(31_000);
  await refresh.arrived;
  await page.getByRole("button", { name: "Change limits" }).click();
  const open = page.getByLabel("Open a ticket above (%)");
  await open.fill("70");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(/average humidity of 30 minutes is above 70%/)).toBeVisible();
  await refresh.release();
  await page.clock.runFor(100);
  await expect(page.getByText(/average humidity of 30 minutes is above 70%/)).toBeVisible();
  await page.getByRole("button", { name: "Change limits" }).click();
  await expect(open).toHaveValue("70");
});

test("a resident reads the limits but cannot change them", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(page.getByText(LIMITS)).toBeVisible();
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

test("the log tells people with the same name apart", async ({ page, openAs }) => {
  await page.route("**/api/users", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.items.push({ ...body.items[1], id: 9, username: "sam.two" });
    await route.fulfill({ response, json: body });
  });
  await openAs("admin", "/#/audit");
  const entry = page.locator(".log li").filter({ hasText: "changed a ticket" }).first();
  await expect(entry).toContainText("Sam (sam) changed a ticket: INC-000057");
  await expect(entry).toContainText("Assignee: Nobody → Sam (sam)");
  await expect(page.getByText("assignee_id")).toHaveCount(0);
  await expect(page.getByText("Alex (alex)")).toHaveCount(0);
});

test("tickets speak German", async ({ page, openAs }) => {
  await page.addInitScript(() => localStorage.setItem("hcr.language", "de"));
  await openAs("resident", "/#/tickets/57");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Bad: zu feucht");
  await expect(page.getByLabel("Zuständig")).toBeVisible();
  await expect(entries(page).nth(1)).toContainText("Status: Neu → In Arbeit");
  await page.goto("/#/tickets/55");
  await page.getByRole("button", { name: "Ticket wieder öffnen" }).click();
  await page.getByLabel("Grund").fill("Noch feucht");
  await page.getByRole("button", { name: "Wieder öffnen", exact: true }).click();
  await expect(entries(page).last()).toContainText("Sam hat das Ticket wieder geöffnet");
  await expect(page.getByText("zählt ab dem Wiederöffnen")).toBeVisible();
});
