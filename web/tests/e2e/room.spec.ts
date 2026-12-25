import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const plot = (page: Page, name: string) => page.getByRole("slider", { name });
const chart = (page: Page, name: string) => page.getByRole("region", { name });

test("the bathroom has two charts, and humidity shows its limits", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(page).toHaveTitle("Bathroom – Home Control Room");
  await expect(chart(page, "Temperature").locator("path.line")).toHaveCount(1);
  await expect(chart(page, "Temperature").locator("path.band")).toHaveCount(1);
  await expect(chart(page, "Temperature").locator("line.limit")).toHaveCount(0);
  await expect(chart(page, "Humidity").locator(".limit-label")).toHaveText([
    "Too humid above 65%",
    "Fine again below 60%",
  ]);
});

test("gaps stay gaps", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/2"); // one gap last night
  await expect(chart(page, "Temperature").locator("path.line")).toHaveCount(2);
  await page.getByRole("radio", { name: "30 days" }).check(); // and another one before
  await expect(chart(page, "Temperature").locator("path.line")).toHaveCount(2);
  await expect(page.getByRole("radio", { name: "30 days" })).toBeChecked();
  // The line really leaves a hole: both parts do not touch.
  const boxes = await Promise.all(
    [0, 1].map((index) => chart(page, "Temperature").locator("path.line").nth(index).boundingBox()),
  );
  expect((boxes[1]?.x ?? 0) - (boxes[0]?.x ?? 0) - (boxes[0]?.width ?? 0)).toBeGreaterThan(5);
});

test("the axis shows local times", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  const ticks = chart(page, "Temperature").locator("text.tick");
  await expect(ticks.filter({ hasText: /^(18:00|06:00|12:00)$/ })).toHaveCount(3);
  await expect(ticks.filter({ hasText: /^Sat/ })).toHaveCount(1);
  await page.getByRole("radio", { name: "7 days" }).check();
  await expect(ticks.filter({ hasText: /^(Sun|Mon|Tue|Wed|Thu|Fri)/ })).toHaveCount(6);
});

test("the keyboard reads single values", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/2");
  const slider = plot(page, "Temperature");
  await slider.focus();
  await expect(slider).toHaveAttribute("aria-valuetext", /^Now: [\d.]+°C$/);
  await page.keyboard.press("ArrowLeft");
  await expect(slider).toHaveAttribute("aria-valuetext", /Sat,? 15 Jun, 13:55 – 14:00: [\d.]+°C/);
  await page.keyboard.press("Home");
  await expect(slider).toHaveAttribute("aria-valuetext", /Fri,? 14 Jun, 14:05 – 14:10/);
  await expect(chart(page, "Temperature").locator(".cursor")).toHaveCount(1);
  await page.keyboard.press("PageUp");
  await expect(slider).toHaveAttribute("aria-valuetext", /16:05 – 16:10/);
  await page.keyboard.press("Escape");
  await expect(slider).toHaveAttribute("aria-valuetext", /^Now/);
});

test("a finger or the mouse reads values, also inside of a gap", async ({
  page,
  openAs,
  isMobile,
}) => {
  await openAs("resident", "/#/rooms/2");
  const slider = plot(page, "Temperature");
  const box = await slider.boundingBox();
  if (!box) throw new Error("There is no chart.");
  const touch = async (part: number) => {
    const [x, y] = [box.x + box.width * part, box.y + box.height / 2];
    await (isMobile ? page.touchscreen.tap(x, y) : page.mouse.move(x, y));
  };
  await touch(0.4);
  await expect(chart(page, "Temperature")).toContainText(/\d\d:\d\d – \d\d:\d\d.*°C.*to/s);
  // The gap is from 9 to 6.5 hours ago.
  await touch(0.71);
  await expect(chart(page, "Temperature")).toContainText("No reading");
});

test("the table has the same data", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await page.getByText("Show as a table").click();
  const rows = page.getByRole("table", { name: "Values for each hour" }).getByRole("row");
  await expect(rows).toHaveCount(26); // the head, and 24 hours that touch 25 full ones
  await expect(rows.nth(1)).toContainText(/14:00.*°C.*to.*%/s);
  await page.getByRole("radio", { name: "30 days" }).check();
  await expect(page.getByRole("table", { name: "Values for each day" })).toBeVisible();
});

test("the night in which the clocks change is complete", async ({ page, mock, openAs }) => {
  mock.advance(Date.parse("2030-10-27T10:00:00Z") - Date.parse("2030-06-15T12:00:00Z"));
  await openAs("resident", "/#/rooms/3");
  await page.getByText("Show as a table").click();
  const hours = page.getByRole("rowheader");
  await expect(hours.filter({ hasText: /^02:00/ })).toHaveText(["02:00 CET", "02:00 CEST"]);
  await expect(chart(page, "Humidity").locator("path.line")).toHaveCount(1);
});

test("explains a silent and a suspicious sensor, and a room without data", async ({
  page,
  openAs,
}) => {
  await openAs("resident", "/#/rooms/4");
  await expect(page.getByText("The sensor has sent nothing for 10 minutes")).toBeVisible();
  await expect(chart(page, "Temperature")).toContainText(/Last: .*Jun/);
  await page.goto("/#/rooms/7");
  await expect(page.getByText("were rejected, because they may be false")).toBeVisible();
  await page.goto("/#/rooms/6");
  await expect(page.getByText("There is no reading from this room yet.")).toBeVisible();
  await expect(page.getByRole("slider")).toHaveCount(0);
});

test("a failed chart can be loaded again", async ({ page, mock, openAs, expectProblem }) => {
  expectProblem(/503 /);
  await openAs("resident", "/#/rooms/3");
  await expect(plot(page, "Humidity")).toBeVisible();
  mock.failure = "unavailable";
  await page.getByRole("radio", { name: "7 days" }).check();
  await expect(page.getByRole("alert")).toContainText("The control room has a problem right now.");
  mock.failure = null;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(plot(page, "Humidity")).toBeVisible();
});

test("back goes to the overview, not through every range", async ({ page, openAs }) => {
  await openAs("resident");
  await page.getByRole("link", { name: "Kitchen" }).click();
  await page.getByRole("radio", { name: "7 days" }).check();
  await page.getByRole("radio", { name: "30 days" }).check();
  await expect(page).toHaveURL(/#\/rooms\/5\?range=30d$/);
  await page.goBack();
  await expect(page.getByRole("heading", { name: "5 rooms need a look" })).toBeVisible();
});
