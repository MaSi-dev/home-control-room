import type { Page } from "@playwright/test";
import type { AppServer } from "../../mock/server.ts";
import { expect, NO_CONNECTION, setVisible, test } from "./fixtures.ts";

test.use({ serviceWorkers: "allow" });

test.use({ serviceWorkers: "allow" });

/** Waits until the service worker has stored the app. */
async function installed(page: Page) {
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null);
}

/** A new version like a real one: other file names, and the old files are gone. */
function publishNewVersion(server: AppServer) {
  const script = [...server.files.keys()].find((path) => /^\/assets\/.*\.js$/.test(path)) ?? "";
  const renamed = "/assets/index-NEWVERSION.js";
  const text = (path: string) => server.files.get(path)?.toString() ?? "";
  server.files.set(
    renamed,
    Buffer.from(`${text(script)};document.documentElement.dataset.version="new";`),
  );
  server.files.delete(script);
  for (const path of ["/index.html", "/sw.js"]) {
    const changed = text(path).replaceAll(script, renamed);
    server.files.set(path, Buffer.from(changed.replace(/VERSION = "\w+"/, 'VERSION = "new"')));
  }
}

const isNew = (page: Page) => expect(page.locator("html")).toHaveAttribute("data-version", "new");

test("the app can be installed", async ({ page, server, mock, browserName }) => {
  expect(mock.requests).toEqual([]);
  await page.goto("/");
  const manifest = JSON.parse(server.files.get("/manifest.webmanifest")?.toString() ?? "");
  expect(manifest).toMatchObject({ display: "standalone", start_url: "/", scope: "/" });
  for (const icon of manifest.icons.filter((one: { type: string }) => one.type === "image/png")) {
    const file = server.files.get(icon.src) as Buffer;
    // The width and the height stand at a fixed place of every PNG file.
    expect(`${file.readUInt32BE(16)}x${file.readUInt32BE(20)}`).toBe(icon.sizes);
  }
  expect(manifest.icons.some((one: { purpose?: string }) => one.purpose === "maskable")).toBe(true);
  if (browserName !== "chromium") return; // the others do not say what they think about it
  const session = await page.context().newCDPSession(page);
  const { installabilityErrors } = await session.send("Page.getInstallabilityErrors");
  // Test windows are like private windows. Everything else must be fine.
  expect(installabilityErrors.filter((one) => one.errorId !== "in-incognito")).toEqual([]);
});

test("without a connection the app opens and says so, then recovers", async ({
  page,
  server,
  openAs,
  expectProblem,
}) => {
  test.setTimeout(30_000);
  expectProblem(NO_CONNECTION);
  expectProblem(/Failed to update a ServiceWorker/);
  await openAs("resident", "/#/rooms/3");
  await expect(page.getByRole("slider", { name: "Humidity" })).toBeVisible();
  await installed(page);
  await server.stop();
  await page.reload();
  await expect(page.getByRole("heading", { name: "No connection" })).toBeVisible();
  await expect(page.getByText("Bathroom")).toHaveCount(0);
  // Before the server is back. Otherwise the app can recover by itself before the click.
  const asked = page.waitForRequest("**/api/session");
  await page.getByRole("button", { name: "Try again" }).click();
  await asked;
  await server.start();
  await expect(page.getByRole("heading", { name: "Bathroom", level: 1 })).toBeVisible({
    timeout: 15_000, // it asks again every 10 seconds
  });
});

test("nothing from the API is ever stored on the device", async ({ page, openAs }) => {
  await openAs("admin", "/#/rooms/3");
  await expect(page.getByRole("slider", { name: "Humidity" })).toBeVisible();
  await installed(page);
  await page.reload();
  for (const path of ["/#/tickets", "/#/tickets/57", "/#/users", "/#/audit", "/#/account"]) {
    await page.goto(path);
    await expect(page.locator("h1")).toBeVisible();
  }
  const stored = await page.evaluate(async () => {
    const paths: string[] = [];
    for (const name of await caches.keys()) {
      for (const request of await (await caches.open(name)).keys()) {
        paths.push(new URL(request.url).pathname);
      }
    }
    return { paths, databases: await indexedDB.databases(), local: Object.keys(localStorage) };
  });
  expect(stored.paths.filter((path) => path.startsWith("/api"))).toEqual([]);
  expect(stored.paths.map((path) => path.replace(/-[\w-]{8}\./, ".")).sort()).toEqual([
    "/",
    "/assets/index.css",
    "/assets/index.js",
    "/icons/icon.svg",
    "/manifest.webmanifest",
  ]);
  expect(stored.databases).toEqual([]);
  expect(stored.local).toEqual([]);
});

test("an open app moves to a new version by itself", async ({ page, server, openAs }) => {
  await openAs("resident", "/#/rooms/3?range=7d");
  await installed(page);
  publishNewVersion(server);
  await setVisible(page, true); // coming back to the front asks for a new version
  await isNew(page);
  await expect(page.getByRole("heading", { name: "Bathroom", level: 1 })).toBeVisible();
  await expect(page.getByRole("radio", { name: "7 days" })).toBeChecked();
  // The old files are gone from the device, and the new version also opens without a connection.
  expect(await page.evaluate(() => caches.keys())).toEqual(["hcr-app-new"]);
});

test("an open app that is never touched asks every hour", async ({ page, server, openAs }) => {
  await page.clock.install();
  await openAs("resident");
  await installed(page);
  publishNewVersion(server);
  await page.clock.fastForward(61 * 60_000);
  await isNew(page);
});

test("the next start always has the new version", async ({ page, server, openAs }) => {
  await openAs("resident");
  await installed(page);
  await page.goto("about:blank");
  // Even if the service worker itself does not update, for example because of a wrong cache.
  const oldWorker = server.files.get("/sw.js") as Buffer;
  publishNewVersion(server);
  server.files.set("/sw.js", oldWorker);
  await page.goto("/");
  await isNew(page);
});

test("a new version waits while someone types", async ({ page, server, openAs }) => {
  await openAs("admin", "/#/users");
  await installed(page);
  await page.getByRole("button", { name: "Add user" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Jo");
  publishNewVersion(server);
  await setVisible(page, true);
  await expect(page.getByText("A new version is ready.")).toBeAttached();
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Jo");
  await expect(page.locator("html")).not.toHaveAttribute("data-version");
  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Load it now" }).click();
  await isNew(page);
  await expect(page.getByRole("heading", { name: "Users", level: 1 })).toBeVisible();
});

test("a new version waits for a comment and for an unsaved choice", async ({
  page,
  server,
  openAs,
}) => {
  await openAs("resident", "/#/tickets/57");
  await installed(page);
  await page.getByLabel("New comment").fill("Hello");
  publishNewVersion(server);
  await setVisible(page, true);
  await expect(page.getByText("A new version is ready.")).toBeAttached();
  await expect(page.getByLabel("New comment")).toHaveValue("Hello");
  await page.getByLabel("New comment").fill("");
  await page.getByLabel("Priority").selectOption("High");
  // The app tries again when the page changes.
  await page.evaluate(() => dispatchEvent(new Event("hashchange")));
  await expect(page.getByLabel("Priority")).toHaveValue("high");
  await expect(page.locator("html")).not.toHaveAttribute("data-version");
});

test("the build has no mock and no invented data", async ({ server, mock }) => {
  expect(mock.requests).toEqual([]);
  expect([...server.files.keys()].filter((path) => path.endsWith(".map"))).toEqual([]);
  for (const [path, file] of server.files) {
    if (path.endsWith(".png")) continue;
    expect(file.toString(), path).not.toMatch(/invented|MockApi|wine_cellar|2030-/);
  }
});
