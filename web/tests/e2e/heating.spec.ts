import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const plate = (page: Page, name: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { name }) });
const panel = (page: Page) => page.locator(".heating-panel");
const only = "This room has no humidity sensor. The values come from the heating.";

test("the room shows its heating next to the sensor", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page).getByRole("heading", { name: "Heating" })).toBeVisible();
  await expect(panel(page).locator(".facts")).toHaveText(
    /Temperature at the thermostat21\.9°CTarget temperature22\.0°CValve35% openLast message/,
  );
  await expect(panel(page)).toContainText(
    "The app only shows these values and cannot change them.",
  );
  // First what the sensor says, then the other devices, and the settings at the end.
  await expect(page.locator("section.panel h2")).toHaveText([
    "Temperature",
    "Humidity",
    "Mould risk: low",
    "Heating",
    "Lights",
    "Humidity limits",
  ]);
  // The sensor keeps its own temperature.
  await expect(page.locator(".charts")).not.toContainText("21.9");
});

test("a closed and an unknown valve are different", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(panel(page)).toContainText("Valveclosed");
  await page.goto("/#/rooms/4");
  await expect(panel(page)).toContainText("Valvenot known");
});

test("nothing looks as if one could change the heating, also for admins", async ({
  page,
  openAs,
}) => {
  await openAs("admin", "/#/rooms/1");
  await expect(panel(page)).toBeVisible();
  const controls = "a, button, input, select, textarea, summary, [role], [tabindex]";
  await expect(panel(page).locator(controls)).toHaveCount(0);
});

test("old values of the heating are called old", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/5");
  await expect(panel(page)).toContainText("The heating has reported nothing for 10 minutes");
  await expect(panel(page)).toContainText("2 hr ago");
  // The sensor of the room is not affected.
  await expect(page.getByText("Sensor OK")).toBeVisible();
});

test("the heating gets old without a new answer of the server", async ({ page, mock, openAs }) => {
  const heating = mock.room("living_room").heating;
  if (heating) heating.silentFor = 9.5 * 60_000;
  await page.clock.install();
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page)).toBeVisible();
  await expect(panel(page)).not.toContainText("reported nothing");
  await page.route("**/api/rooms", () => {}); // the next answer needs a long time
  await page.clock.runFor(40_000); // before the whole page counts as old
  await expect(panel(page)).toContainText("The heating has reported nothing");
});

test("not all rooms are fine while a heating is silent", async ({ page, mock, openAs }) => {
  mock.rooms = mock.rooms.filter(({ name }) => name === "living_room");
  const title = page.getByRole("heading", { level: 1 });
  await openAs("resident");
  await expect(title).toHaveText("All rooms are fine");
  const heating = mock.room("living_room").heating;
  if (heating) heating.silentFor = 2 * 60 * 60_000;
  await page.reload();
  await expect(title).toHaveText("Nothing urgent");
});

test("a target that is not known", async ({ page, mock, openAs }) => {
  const heating = mock.room("living_room").heating;
  if (heating) heating.target = null;
  await openAs("resident", "/#/rooms/1");
  await expect(panel(page)).toContainText("Target temperaturenot knownValve35% open");
});

test("a room without heating says nothing about it", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/2");
  await expect(page.locator(".mould-panel")).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
});

test("a room can have only heating", async ({ page, mock, openAs }) => {
  mock.rooms = mock.rooms.filter(({ name }) => ["living_room", "guest_room"].includes(name));
  mock.room("guest_room").heating = { temperature: 17.4, target: 17, valve: 10 };
  await openAs("resident");
  // Nobody measures the humidity there, so nobody knows that all rooms are fine.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Nothing urgent");
  await expect(plate(page, "Guest room")).toContainText("17.4");
  await expect(plate(page, "Guest room")).toContainText(only);
  await expect(plate(page, "Guest room")).not.toContainText("No data");
  // A room with a sensor shows the heating only on its own page.
  await expect(plate(page, "Living room")).not.toContainText("thermostat");

  await plate(page, "Guest room").getByRole("link").click();
  await expect(page.getByText(only)).toBeVisible();
  await expect(page.getByText("No data")).toHaveCount(0);
  await expect(panel(page)).toContainText("10% open");
  await expect(page.locator(".charts")).toHaveCount(0);
});

for (const [language, scheme] of [
  ["en", "light"],
  ["de", "dark"],
] as const) {
  test(`the texts are accessible: ${language}, ${scheme}`, async ({ page, openAs }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.addInitScript((one) => localStorage.setItem("hcr.language", one), language);
    await openAs("resident", "/#/rooms/5"); // with the warning about old values
    const title = language === "en" ? "Heating" : "Heizung";
    await expect(panel(page).getByRole("heading", { name: title })).toBeVisible();
    const result = await new AxeBuilder({ page }).include(".heating-panel").analyze();
    expect(result.passes.map((one) => one.id)).toContain("color-contrast");
    expect(result.violations.map((one) => one.id)).toEqual([]);
  });
}
