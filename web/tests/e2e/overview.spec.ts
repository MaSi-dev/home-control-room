import { expect, NO_CONNECTION, setVisible, test } from "./fixtures.ts";

test("shows every room with its values and its state", async ({ page, openAs }) => {
  await openAs("resident");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
  const rooms = page.getByRole("main").getByRole("listitem");
  await expect(rooms.getByRole("heading")).toHaveText([
    "Bathroom",
    "Bedroom",
    "Guest room",
    "Hallway",
    "Kitchen",
    "Living room",
    "Wine cellar",
  ]);
  const room = (name: string) => rooms.filter({ has: page.getByRole("heading", { name }) });
  await expect(room("Bathroom")).toContainText(/Sensor OK.*°C.*Too humid.*%.*just now/s);
  await expect(room("Bedroom")).toContainText("Battery low 9%");
  await expect(room("Hallway")).toContainText(/Sensor silent.*3 hr ago/s);
  await expect(room("Hallway")).not.toContainText("Too humid");
  await expect(room("Guest room")).toContainText("There is no reading from this room yet.");
  await expect(room("Wine cellar")).toContainText("Suspicious");
  await expect(room("Kitchen")).toContainText(/\d\d\.\d°C/);
});

test("speaks German", async ({ page, openAs }) => {
  await page.addInitScript(() => localStorage.setItem("hcr.language", "de"));
  await openAs("resident");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(
    "5 Räume brauchen Aufmerksamkeit",
  );
  await expect(page.getByText("Schlafzimmer")).toBeVisible();
  await expect(page.getByText(/\d\d,\d/).first()).toBeVisible();
  await expect(page).toHaveTitle("Räume – Home Control Room");
});

test("refreshes every 30 seconds, rests in the background, and is back at once", async ({
  page,
  mock,
  openAs,
}) => {
  await page.clock.install();
  await openAs("resident");
  await expect(page.getByText("as of 14:00")).toBeVisible();
  const count = () => mock.requests.filter((one) => one === "GET /api/rooms").length;
  expect(count()).toBe(1);

  mock.advance(60_000);
  await page.clock.runFor(29_000);
  expect(count()).toBe(1);
  await page.clock.runFor(1_500);
  await expect(page.getByText("as of 14:01")).toBeVisible();
  expect(count()).toBe(2);

  await setVisible(page, false);
  await page.clock.runFor(300_000);
  expect(count()).toBe(2);
  mock.advance(300_000);
  await setVisible(page, true);
  await expect(page.getByText("as of 14:06")).toBeVisible();
  expect(count()).toBe(3);
});

test("says when the connection is gone, and recovers", async ({
  page,
  server,
  openAs,
  expectProblem,
}) => {
  expectProblem(NO_CONNECTION);
  await page.clock.install();
  await openAs("resident");
  await expect(page.getByText("as of 14:00")).toBeVisible();
  await server.stop();
  await page.clock.runFor(31_000);
  await expect(page.getByText("No connection. The control room does not answer.")).toBeVisible();
  await expect(page.getByText(/You see the values from .*14:00/)).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("No current values");
  await expect(page.getByText("Sensor OK")).toHaveCount(0);
  await expect(page.getByText("Not current").first()).toBeVisible();
  // The old values stay readable, and their age keeps growing.
  await page.clock.runFor(240_000);
  await expect(page.getByText(/[45] min ago/).first()).toBeVisible();

  await server.start();
  await expect(async () => {
    // The last failed request can still be on its way, so one step may not be enough.
    await page.clock.runFor(31_000);
    await expect(page.getByText("No connection.")).toHaveCount(0, { timeout: 500 });
  }).toPass();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
});

test("tells a problem of the server apart from a missing connection", async ({
  page,
  mock,
  openAs,
  expectProblem,
}) => {
  expectProblem(/503 .*\/api\//);
  await page.clock.install();
  await openAs("resident");
  await expect(page.getByText("as of 14:00")).toBeVisible();
  mock.failure = "unavailable";
  await page.clock.runFor(31_000);
  await expect(page.getByText("The control room has a problem.")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "The control room has a problem" })).toBeVisible();
  // The app also asks by itself, for example when the window gets the focus. So the problem goes on
  // until the button was used. Otherwise the button can be gone before the click.
  const asked = page.waitForRequest("**/api/session");
  await page.getByRole("button", { name: "Try again" }).click();
  await asked;
  mock.failure = null;
  await page.clock.runFor(10_000);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");
});

test("a wrong clock on the phone changes nothing", async ({ page, openAs }) => {
  await page.clock.install({ time: new Date("2031-12-24T03:00:00Z") });
  await openAs("resident");
  await expect(page.getByText("as of 14:00")).toBeVisible();
  await expect(page.getByText("just now").first()).toBeVisible();
});

test("keeps the place on the page when a room was open", async ({ page, openAs, isMobile }) => {
  test.skip(!isMobile, "On a large screen, all rooms are visible at once.");
  await openAs("resident");
  const last = page.getByRole("link", { name: "Wine cellar" });
  await last.scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => scrollY);
  expect(before).toBeGreaterThan(300);
  await last.click();
  await expect(page.getByRole("heading", { name: "Wine cellar", level: 1 })).toBeFocused();
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await page.goBack();
  await expect(last).toBeInViewport();
});

test("a suspicious sensor with an old reading says nothing about now", async ({
  page,
  mock,
  openAs,
}) => {
  const cellar = mock.room("wine_cellar"); // suspicious
  cellar.humidity = 85;
  const plate = page.getByRole("listitem").filter({ hasText: "Wine cellar" });
  await openAs("resident");
  await expect(plate).toContainText(/Suspicious.*Too humid.*just now/s);
  cellar.gaps = [{ from: 3 * 3_600_000, to: 0 }];
  await page.reload();
  await expect(plate).toContainText(/Suspicious.*Humidity.*[23] hr ago/s);
  await expect(plate).not.toContainText("Too humid");
  await expect(plate).toHaveClass(/faded/);
  await expect(plate).not.toHaveClass(/humid/);
});
