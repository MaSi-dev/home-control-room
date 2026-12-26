import { expect, LOGIN, logIn, NO_CONNECTION, test } from "./fixtures.ts";

/**
 * The real server behind its proxy, as on a phone. tests/deploy/test_browsers.sh runs this. The
 * browsers trust its certificate authority, and no test here ignores a wrong certificate.
 */

test("the browser accepts the certificate and always uses HTTPS from now on", async ({ page }) => {
  const answer = await page.goto("/");
  expect(await page.evaluate(() => isSecureContext)).toBe(true);
  const headers = (await answer?.allHeaders()) ?? {};
  expect(headers["strict-transport-security"]).toBe("max-age=31536000");
  expect(headers.server).toBeUndefined();
  expect(headers.via).toBeUndefined();
});

test("the app can be on the home screen, and opens without a connection", async ({
  page,
  context,
  browserName,
  expectProblem,
}) => {
  test.setTimeout(30_000);
  expectProblem(NO_CONNECTION);
  expectProblem(/Failed to update a ServiceWorker/);
  await page.goto("/");
  await logIn(page, LOGIN);
  await expect(page.getByRole("navigation", { name: "Main menu" })).toBeVisible();
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null);
  if (browserName === "chromium") {
    const session = await context.newCDPSession(page);
    const { installabilityErrors } = await session.send("Page.getInstallabilityErrors");
    expect(installabilityErrors.filter((one) => one.errorId !== "in-incognito")).toEqual([]);
  }
  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  await context.setOffline(false);
  await expect(page.getByRole("navigation", { name: "Main menu" })).toBeVisible({
    timeout: 15_000, // the app asks again every 10 seconds
  });
});
