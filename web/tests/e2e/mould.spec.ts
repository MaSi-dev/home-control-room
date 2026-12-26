import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

const plate = (page: Page, name: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { name }) });
const panel = (page: Page) => page.locator(".mould-panel");
const HOUR = 3_600_000;

test("the overview shows a word and a sign for each room with an estimate", async ({
  page,
  openAs,
}) => {
  await openAs("resident");
  for (const [name, level] of [
    ["Living room", "low"],
    ["Kitchen", "medium"],
    ["Bathroom", "high"],
  ] as const) {
    const risk = plate(page, name).getByText(`Mould risk: ${level}`, { exact: true });
    await expect(risk).toBeVisible();
    // As many bars are filled as the level says, so it does not need the colour.
    const filled = { low: 1, medium: 2, high: 3 }[level];
    await expect(risk.locator("rect[fill=currentColor]")).toHaveCount(filled);
    await expect(risk.locator("rect")).toHaveCount(3);
  }
  // Silent, suspicious and without data: their state is visible, and no risk that looks fresh.
  for (const name of ["Hallway", "Wine cellar", "Guest room"]) {
    await expect(plate(page, name)).toBeVisible();
    await expect(plate(page, name)).not.toContainText("Mould");
  }
});

test("a risk is never as loud as a sensor or a ticket", async ({ page, openAs }) => {
  await openAs("resident");
  const style = (selector: string) =>
    page
      .locator(selector)
      .first()
      .evaluate((element) => {
        const { color, fontWeight } = getComputedStyle(element);
        return { color, weight: Number(fontWeight) };
      });
  const [high, low, alert] = [
    await style(".mould.high"),
    await style(".mould.low"),
    await style(".status.alert"),
  ];
  expect(high.color).not.toBe(alert.color);
  expect(high.weight).toBeLessThan(alert.weight);
  expect(low.weight).toBeLessThan(high.weight);
});

test("a high risk alone is no alarm, but the headline does not call it fine", async ({
  page,
  mock,
  openAs,
}) => {
  mock.rooms = mock.rooms.filter((room) => room.name === "living_room");
  await openAs("resident");
  const title = page.getByRole("heading", { level: 1 });
  await expect(title).toHaveText("All rooms are fine");
  mock.room("living_room").humidity = 61; // below the limit for tickets
  await page.reload();
  await expect(page.getByText("Mould risk: high")).toBeVisible();
  await expect(title).toHaveText("Nothing urgent");
});

test("the room explains the estimate and gives honest advice", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
  await expect(panel(page).getByRole("heading", { name: "Mould risk: high" })).toBeVisible();
  await expect(panel(page)).toContainText(/humidity of about \d\d%.*in the last 24 hours/);
  await expect(panel(page)).toContainText(
    "This is an estimate: we do not measure the temperature of the wall.",
  );
  await expect(panel(page)).toContainText("ask an expert or your landlord");
  await expect(panel(page)).toContainText(
    /Does airing help\?Only if the air outside contains less water.*The app does not know/,
  );
  const facts = page.locator(".facts").first();
  await expect(facts).toContainText(/Dew point\d\d\.\d°C/);
  await expect(facts).toContainText(/Absolute humidity\d\d\.\d\sg\/m³/);

  await page.goto("/#/rooms/5"); // medium
  await expect(panel(page).getByRole("heading", { name: "Mould risk: medium" })).toBeVisible();
  await expect(panel(page)).toContainText("Do not dry laundry in this room.");
  await expect(panel(page)).not.toContainText("expert");

  await page.goto("/#/rooms/1"); // low
  await expect(panel(page).getByRole("heading", { name: "Mould risk: low" })).toBeVisible();
  await expect(panel(page)).toContainText("You do not have to do anything special.");
  await expect(panel(page).getByRole("listitem")).toHaveCount(0);
});

test("says why there is no estimate", async ({ page, mock, openAs }) => {
  mock.room("kitchen").gaps = [{ from: 2 * 24 * HOUR, to: 9 * HOUR }]; // the sensor is new
  await openAs("resident");
  await expect(plate(page, "Kitchen")).toContainText("Mould risk: not known");
  await page.goto("/#/rooms/5");
  await expect(panel(page)).toContainText("readings from at least 12 of the last 24 hours");
  for (const id of [4, 7]) {
    await page.goto(`/#/rooms/${id}`); // silent, suspicious
    await expect(panel(page)).toContainText(
      /Mould risk: not known.*no current and reliable readings/,
    );
    await expect(page.locator(".facts").first()).toContainText("Dew point"); // of the last reading
  }
  await page.goto("/#/rooms/6"); // never had a reading
  await expect(page.getByText("There is no reading from this room yet.")).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
});

test("the risk disappears when the sensor falls silent, even without a new answer", async ({
  page,
  mock,
  openAs,
}) => {
  mock.room("bathroom").gaps = [{ from: 9.5 * 60_000, to: 0 }]; // 30 seconds before the limit
  await page.clock.install();
  await openAs("resident", "/#/rooms/3");
  await expect(panel(page)).toContainText("Mould risk: high");
  await page.route("**/api/rooms", () => {}); // the next answer needs a long time
  await page.clock.runFor(50_000);
  await expect(page.getByText("Sensor silent")).toBeVisible();
  await expect(panel(page)).toContainText("Mould risk: not known");
});

test("old values show no risk", async ({ page, mock, openAs, expectProblem }) => {
  expectProblem(/503 .*\/api\//);
  await page.clock.install();
  await openAs("resident");
  await expect(plate(page, "Bathroom")).toContainText("Mould risk: high");
  mock.failure = "unavailable";
  await page.clock.runFor(31_000);
  await expect(page.getByText("The control room has a problem.")).toBeVisible();
  await expect(page.getByText(/Mould risk/)).toHaveCount(0);
});

for (const [language, scheme] of [
  ["en", "light"],
  ["de", "dark"],
] as const) {
  test(`the texts are accessible: ${language}, ${scheme}`, async ({ page, openAs }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.addInitScript((one) => localStorage.setItem("hcr.language", one), language);
    await openAs("resident", "/#/rooms/3");
    const title = language === "en" ? "Mould risk: high" : "Schimmelrisiko: hoch";
    await expect(panel(page).getByRole("heading", { name: title })).toBeVisible();
    const result = await new AxeBuilder({ page }).include(".mould-panel").analyze();
    expect(result.passes.map((one) => one.id)).toContain("color-contrast");
    expect(result.violations.map((one) => one.id)).toEqual([]);
  });
}
