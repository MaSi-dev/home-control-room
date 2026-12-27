import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const plate = (page: Page, name: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { name }) });
const panel = (page: Page) => page.locator(".lights-panel");
const light = (page: Page, name: string) => panel(page).locator(".facts > div", { hasText: name });
const only = "This room has no humidity sensor. The app only knows its lights.";

test("the room lists its lights with their state", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page).getByRole("heading", { name: "Lights" })).toBeVisible();
  await expect(panel(page).locator("dt")).toHaveText(["Ceiling", "Reading lamp", "Shelf"]);
  await expect(panel(page).locator(".light-state")).toHaveText(["on, 60%", "off", "not reachable"]);
  // Each state has its own sign, and the text says the same.
  await expect(panel(page).locator(".light-state svg")).toHaveCount(3);
  await expect(panel(page)).toContainText("The app only shows the lights and cannot switch them.");
  await expect(panel(page)).not.toContainText("reported nothing");
});

test("a light that cannot be dimmed is only on", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(light(page, "Mirror").locator(".light-state")).toHaveText("on");
});

test("nothing looks as if one could switch a light, also for admins", async ({ page, openAs }) => {
  await openAs("admin", "/#/rooms/1");
  await expect(panel(page)).toBeVisible();
  const controls = "a, button, input, select, textarea, summary, [role], [tabindex]";
  await expect(panel(page).locator(controls)).toHaveCount(0);
});

test("an old state is only the last known one", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/5");
  await expect(panel(page)).toContainText("Some lights have reported nothing for 10 minutes");
  await expect(light(page, "Worktop")).toContainText("Last known: on, 80%");
  await expect(light(page, "Worktop")).toContainText("2 hr ago");
  await expect(light(page, "Ceiling").locator(".light-state")).toHaveText("off");
  await expect(page.getByText("Sensor OK")).toBeVisible();
});

test("a state gets old without a new answer of the server", async ({ page, mock, openAs }) => {
  for (const one of mock.room("living_room").lights ?? []) one.silentFor = 9.5 * 60_000;
  await page.clock.install();
  await openAs("resident", "/#/rooms/1");
  await expect(light(page, "Ceiling").locator(".light-state")).toHaveText("on, 60%");
  await page.route("**/api/rooms", () => {}); // the next answer needs a long time
  await page.clock.runFor(40_000); // before the whole page counts as old
  await expect(light(page, "Ceiling")).toContainText("Last known: on, 60%");
  await expect(panel(page)).toContainText("Some lights have reported nothing");
});

test("not all rooms are fine while a light is silent", async ({ page, mock, openAs }) => {
  mock.rooms = mock.rooms.filter(({ name }) => name === "living_room");
  const title = page.getByRole("heading", { level: 1 });
  await openAs("resident");
  await expect(title).toHaveText("All rooms are fine");
  for (const one of mock.room("living_room").lights ?? []) one.silentFor = 2 * 60 * 60_000;
  await page.reload();
  await expect(title).toHaveText("Nothing urgent");
});

test("without the server, no state looks current", async ({ page, openAs, expectProblem }) => {
  expectProblem(/api\/rooms/);
  await page.clock.install();
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page)).toBeVisible();
  await page.route("**/api/rooms", (route) => route.abort());
  await page.clock.runFor(5 * 60_000);
  await expect(panel(page).locator(".light-state")).toHaveText([
    "Last known: on, 60%",
    "Last known: off",
    "Last known: not reachable",
  ]);
});

test("a room without lights says nothing about them", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/2");
  await expect(page.locator(".mould-panel")).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
});

test("a room can have only lights", async ({ page, mock, openAs }) => {
  mock.rooms = mock.rooms.filter(({ name }) => ["living_room", "guest_room"].includes(name));
  mock.room("guest_room").lights = [{ name: "Ceiling", on: null }];
  await openAs("resident");
  // Nobody measures the humidity there, so nobody knows that all rooms are fine.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Nothing urgent");
  await expect(plate(page, "Guest room")).toContainText(only);
  await expect(plate(page, "Guest room")).not.toContainText("No data");
  // The overview does not say whether somebody has light.
  await expect(plate(page, "Living room")).not.toContainText("Ceiling");

  await plate(page, "Guest room").getByRole("link").click();
  await expect(page.getByText(only)).toBeVisible();
  await expect(page.getByText("No data")).toHaveCount(0);
  await expect(panel(page).locator(".light-state")).toHaveText("not reachable");
});

test("a long name stays inside of the page", async ({ page, mock, openAs }) => {
  mock.room("living_room").lights = [{ name: "x".repeat(100), on: true, brightness: 100 }];
  await page.setViewportSize({ width: 320, height: 640 });
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page)).toContainText("on, 100%");
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(320);
});

for (const [language, scheme] of [
  ["en", "light"],
  ["de", "dark"],
] as const) {
  test(`the lights are accessible: ${language}, ${scheme}`, async ({ page, openAs }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.addInitScript((one) => localStorage.setItem("hcr.language", one), language);
    await openAs("resident", "/#/rooms/5"); // with an old state and a current one
    const states = {
      en: ["off", "Last known: on, 80%"],
      de: ["aus", /^Zuletzt bekannt: an, 80\s%$/],
    }[language];
    await expect(panel(page).locator(".light-state")).toHaveText(states);
    const result = await new AxeBuilder({ page }).include(".lights-panel").analyze();
    expect(result.passes.map((one) => one.id)).toContain("color-contrast");
    expect(result.violations.map((one) => one.id)).toEqual([]);
  });
}
