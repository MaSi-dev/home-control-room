import type { Page } from "@playwright/test";
import type { History, HistoryPoint, RoomList } from "../../src/api/types.ts";
import { expect, test } from "./fixtures.ts";

const plot = (page: Page, name: string) => page.getByRole("slider", { name });
const DAY = 24 * 60 * 60_000;
const chart = (page: Page, name: string) => page.getByRole("region", { name });

test("the bathroom has two charts, and humidity shows its limits", async ({ page, openAs }) => {
  await openAs("resident", "/#/rooms/3");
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
  // The line really leaves a hole: both parts do not touch. Both are measured in one moment, because
  // the chart can still change.
  const hole = () =>
    chart(page, "Temperature")
      .locator("path.line")
      .evaluateAll((lines) => {
        const [left, right] = lines.map((line) => line.getBoundingClientRect());
        return left && right ? right.left - left.right : 0;
      });
  const night = await hole();
  expect(night).toBeGreaterThan(5);
  await page.getByRole("radio", { name: "30 days" }).check(); // and another one before
  await expect(page.getByRole("radio", { name: "30 days" })).toBeChecked();
  // The old chart has two parts as well, so wait until this is the new one.
  await expect(
    chart(page, "Temperature")
      .locator("text.tick")
      .filter({ hasText: /^\d+ (May|Jun)$/ }),
  ).not.toHaveCount(0);
  await expect(chart(page, "Temperature").locator("path.line")).toHaveCount(2);
  expect(await hole()).toBeGreaterThan(5);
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
  await expect(slider).toHaveAttribute(
    "aria-valuetext",
    /^Average, Sat,? 15 Jun, 13:55 – 14:00: [\d.]+°C/,
  );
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
  // These wait until the chart stays at its place, which can move while the page loads.
  const touch = async (part: number) => {
    const { width = 0, height = 0 } = (await slider.boundingBox()) ?? {};
    const position = { x: width * part, y: height / 2 };
    await (isMobile ? slider.tap({ position }) : slider.hover({ position }));
  };
  await touch(0.4);
  await expect(chart(page, "Temperature")).toContainText(/\d\d:\d\d – \d\d:\d\d.*°C.*to/s);
  // The gap is from 9 to 6.5 hours ago.
  await touch(0.71);
  await expect(chart(page, "Temperature")).toContainText("No reading");
});

test("the table has the same data", async ({ page, openAs }) => {
  const answer = page.waitForResponse("**/history?range=24h");
  await openAs("resident", "/#/rooms/3");
  const { points } = (await (await answer).json()) as History;
  await page.getByText("Show as a table").click();
  const rows = page.getByRole("table", { name: "Values for each hour" }).getByRole("row");
  await expect(rows).toHaveCount(26); // the head, and 24 hours that touch 25 full ones
  // The real numbers of every hour, calculated here in another way than in the app.
  const hours = [...new Set(points.map((point) => point.time.slice(0, 13)))].reverse();
  expect(hours).toHaveLength(25);
  const round = (value: number, digits: number) =>
    value.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const expected = hours.map((hour) => {
    const group = points.filter((point) => point.time.startsWith(hour));
    const cell = (quantity: "temperature" | "humidity", digits: number, unit: string) => {
      const all = (key: keyof HistoryPoint) => group.map((point) => Number(point[key]));
      const mean = all(quantity).reduce((sum, value) => sum + value) / group.length;
      const low = Math.min(...all(`${quantity}_min`));
      const high = Math.max(...all(`${quantity}_max`));
      return `${round(mean, digits)}${unit}${round(low, digits)} to ${round(high, digits)}`;
    };
    // Berlin is 2 hours ahead in June. Every time of the day has its day.
    const local = new Date(Date.parse(`${hour}:00Z`) + 2 * 60 * 60_000);
    const day = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][local.getUTCDay()];
    const time = local.toISOString().slice(11, 16);
    return `${day} ${time}${cell("temperature", 1, "°C")}${cell("humidity", 0, "%")}`;
  });
  await expect(rows).toHaveText(["TimeTemperatureHumidity", ...expected]);
  expect(expected.filter((row) => row.includes("14:00")).map((row) => row.slice(0, 9))).toEqual([
    "Sat 14:00",
    "Fri 14:00",
  ]);
  await page.getByRole("radio", { name: "30 days" }).check();
  await expect(page.getByRole("table", { name: "Values for each day" })).toBeVisible();
});

test("the night in which the clocks change is complete", async ({ page, mock, openAs }) => {
  mock.advance(Date.parse("2030-10-27T10:00:00Z") - Date.parse("2030-06-15T12:00:00Z"));
  await openAs("resident", "/#/rooms/3");
  await page.getByText("Show as a table").click();
  const hours = page.getByRole("rowheader");
  await expect(hours.filter({ hasText: /02:00/ })).toHaveText(["Sun 02:00 CET", "Sun 02:00 CEST"]);
  await expect(chart(page, "Humidity").locator("path.line")).toHaveCount(1);
});

test("explains a silent and a suspicious sensor, and a room without data", async ({
  page,
  openAs,
}) => {
  await openAs("resident", "/#/rooms/4");
  await expect(page.getByText("The sensor has sent nothing for 10 minutes")).toBeVisible();
  await expect(chart(page, "Temperature")).toContainText(/Average, .*Jun/);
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

test("charts have their full size after a range without readings", async ({
  page,
  mock,
  openAs,
}) => {
  mock.room("bathroom").gaps = [{ from: 2 * DAY, to: 0 }];
  await openAs("resident", "/#/rooms/3");
  await expect(page.getByText("No readings in this time")).toHaveCount(2);
  await page.getByRole("radio", { name: "7 days" }).check();
  for (const name of ["Temperature", "Humidity"]) {
    await expect(chart(page, name).locator("path.line")).toBeVisible();
    const box = await plot(page, name).locator("svg").boundingBox();
    expect(box?.height).toBeGreaterThan(150);
    expect(box?.width).toBeGreaterThan(200);
  }
});

for (const again of ["button", "by itself"]) {
  test(`an old chart says that it is old, and recovers: ${again}`, async ({
    page,
    openAs,
    expectProblem,
  }) => {
    expectProblem(/503 .*\/history/);
    await page.clock.install();
    await openAs("resident", "/#/rooms/3");
    await expect(chart(page, "Temperature")).toContainText("Now");
    await page.route("**/history?*", (route) =>
      route.fulfill({ status: 503, json: { error: { code: "unavailable", message: "invented" } } }),
    );
    await page.clock.runFor(5 * 60_000 + 1_000);
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("The control room has a problem right now.");
    await expect(alert).toContainText(/You see the values from Sat,? 15 Jun, 14:00\./);
    await expect(chart(page, "Temperature").locator("path.line")).toBeVisible();
    for (const name of ["Temperature", "Humidity"]) {
      await expect(chart(page, name)).not.toContainText("Now");
      await expect(chart(page, name)).toContainText(/Average, Sat,? 15 Jun, 14:00 – 14:05/);
    }
    // With the button, or by itself with the next refresh of the rooms.
    await page.unroute("**/history?*");
    if (again === "button") await alert.getByRole("button", { name: "Try again" }).click();
    else await page.clock.runFor(31_000);
    await expect(alert).toHaveCount(0);
    await expect(async () => {
      // The refresh of the rooms can still wait for an answer from before the jump of the clock.
      await page.clock.runFor(31_000);
      await expect(chart(page, "Temperature")).toContainText("Now", { timeout: 500 });
    }).toPass();
  });
}

test("only the latest reading is now, everything else is an average of its time", async ({
  page,
  openAs,
}) => {
  const rooms = page.waitForResponse("**/api/rooms");
  await openAs("resident", "/#/rooms/3?range=30d");
  const { items } = (await (await rooms).json()) as RoomList;
  const latest = items.find((room) => room.id === 3)?.latest;
  const head = (name: string) => chart(page, name).locator(".chart-head");
  await expect(head("Temperature")).toContainText(
    new RegExp(`Now${latest?.temperature.toFixed(1)}°C`),
  );
  await expect(head("Humidity")).toContainText(new RegExp(`Now${latest?.humidity.toFixed(0)}%`));

  // The sensor in the hallway is silent since 10:48. A step has 2 hours.
  const answer = page.waitForResponse("**/rooms/4/history?range=30d");
  await page.goto("/#/rooms/4?range=30d");
  const last = ((await (await answer).json()) as History).points.at(-1) as HistoryPoint;
  await expect(head("Temperature")).toContainText(/Average, Sat,? 15 Jun, 10:00 – 12:00/);
  await expect(head("Temperature")).toContainText(
    `${last.temperature.toFixed(1)}°C${last.temperature_min.toFixed(1)}°C to`,
  );
  await expect(page.getByText("Now", { exact: true })).toHaveCount(0);
  await expect(plot(page, "Temperature")).toHaveAttribute("aria-valuetext", /^Average, Sat/);
});

test("a sensor that falls silent is not now any more, even without a new answer", async ({
  page,
  mock,
  openAs,
}) => {
  mock.room("bathroom").gaps = [{ from: 9.5 * 60_000, to: 0 }]; // 30 seconds before the limit
  await page.clock.install();
  await openAs("resident", "/#/rooms/3");
  await expect(page.getByText("Sensor OK")).toBeVisible();
  await expect(chart(page, "Humidity")).toContainText("Now");
  await page.route("**/api/rooms", () => {}); // the next answer needs a long time
  await page.clock.runFor(50_000);
  await expect(page.getByText("Sensor silent")).toBeVisible();
  await expect(chart(page, "Humidity")).not.toContainText("Now");
});
