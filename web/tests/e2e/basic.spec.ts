import AxeBuilder from "@axe-core/playwright";
import { expect, LOGIN, logIn, test } from "./fixtures.ts";

/**
 * These tests also run against the real backend, with any number of rooms. They must not change
 * anything there, except for sessions.
 */

/**
 * Written down again on purpose. If someone makes the policy of a server weaker, this test must
 * notice it, and so it cannot take the text from there.
 */
const POLICY =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; " +
  "connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; " +
  "base-uri 'none'; form-action 'self'; object-src 'none'";

test.beforeEach(async ({ page, server }) => {
  if (server.running) server.api.reset();
  await page.goto("/");
});

test("log in, stay logged in, log out", async ({ page, context }) => {
  await logIn(page);
  await expect(page.getByRole("navigation", { name: "Main menu" })).toBeVisible();
  const [cookie] = await context.cookies(page.url().replace("http:", "https:"));
  expect(cookie).toMatchObject({
    name: "__Host-hcr_session",
    httpOnly: true,
    secure: true,
    sameSite: "Strict",
    path: "/",
  });
  await page.reload();
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByRole("heading", { name: "Account", level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
});

test("a wrong login gets a clear message", async ({ page, expectProblem }) => {
  expectProblem(/401 .*\/api\/session/);
  await logIn(page, { username: "nobody", password: "wrong-invented" });
  await expect(page.getByRole("alert")).toHaveText("User name or password is wrong.");
  await expect(page.getByLabel("User name")).toHaveValue("nobody");
});

test("rooms open with all ranges", async ({ page }) => {
  await logIn(page);
  await expect(page.getByText(/as of|appears here/)).toBeVisible();
  const rooms = page.getByRole("main").getByRole("listitem");
  test.skip((await rooms.count()) === 0, "There are no rooms.");
  const link = rooms.getByRole("link").first();
  const name = await link.innerText();
  await link.click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await expect(page.locator(".waiting")).toHaveCount(0);
  for (const [range, text] of [
    ["7d", "7 days"],
    ["30d", "30 days"],
    ["24h", "24 hours"],
  ] as const) {
    const answer = page.waitForResponse((one) => one.url().endsWith(`/history?range=${range}`));
    await page.getByRole("radio", { name: text }).check();
    const history = await (await answer).json();
    expect(history.range).toBe(range);
    await expect(page.locator(".waiting")).toHaveCount(0);
    await expect(
      history.points.length
        ? page.getByRole("slider", { name: "Temperature" })
        : page.getByText("No readings in this time").first(),
    ).toBeVisible();
  }
});

test("tickets open, if there are any", async ({ page }) => {
  await logIn(page);
  const answer = page.waitForResponse((one) => one.url().endsWith("/api/tickets?state=all"));
  await page.getByRole("link", { name: "Tickets", exact: true }).click();
  await page.getByRole("radio", { name: "All" }).check();
  const [ticket] = (await (await answer).json()).items;
  test.skip(!ticket, "There are no tickets.");
  await page.getByRole("main").getByRole("listitem").getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/: too humid$/);
  await expect(page.getByText(ticket.number, { exact: true })).toBeVisible();
  await expect(page.getByText("System opened the ticket")).toBeVisible();
});

test("language and appearance are remembered on the device", async ({ page }) => {
  await logIn(page);
  await page.getByRole("link", { name: "Account" }).click();
  await page.getByRole("radio", { name: "Dark" }).check();
  await page.getByRole("radio", { name: "Deutsch" }).check();
  for (const reload of [false, true]) {
    if (reload) await page.reload();
    await expect(page.getByRole("heading", { name: "Konto", level: 1 })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("lang", "de");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await expect(page.getByRole("radio", { name: "Dunkel" })).toBeChecked();
  }
  const stored = await page.evaluate(() => ({ ...localStorage, ...sessionStorage }));
  expect(stored).toEqual({ "hcr.language": "de", "hcr.appearance": "dark" });
});

test("the server sends the right headers", async ({ request }) => {
  const get = async (path: string) => {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
    return { headers: response.headers(), text: await response.text() };
  };
  const index = await get("/");
  expect(index.headers["content-security-policy"]).toBe(POLICY);
  expect(index.headers["content-type"]).toMatch(/^text\/html/);
  for (const path of ["/", "/sw.js", "/manifest.webmanifest"]) {
    expect((await get(path)).headers["cache-control"], path).toMatch(/no-cache|no-store/);
  }
  expect((await get("/sw.js")).headers["content-type"]).toMatch(/javascript/);
  const manifest = await get("/manifest.webmanifest");
  expect(manifest.headers["content-type"]).toMatch(/manifest\+json/);
  const assets = index.text.match(/\/assets\/[^"]+/g) ?? [];
  expect(assets).toHaveLength(2);
  for (const path of assets) {
    expect((await get(path)).headers["cache-control"], path).toMatch(/immutable/);
  }
  expect((await request.get("/api/session")).headers()["cache-control"]).toBe("no-store");
});

test("the main pages are accessible", async ({ page }) => {
  const check = async () =>
    expect((await new AxeBuilder({ page }).analyze()).violations.map((one) => one.id)).toEqual([]);
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  await check();
  await logIn(page, LOGIN);
  await expect(page.getByText(/as of|appears here/)).toBeVisible();
  await check();
});
