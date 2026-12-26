import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import { COOKIE } from "../mock/api.ts";
import { AppServer } from "../mock/server.ts";

/** `npm run screenshots`: the pictures of the README, from web/dist with invented data. */
const FOLDER = fileURLToPath(new URL("../../docs/screenshots", import.meta.url));
const PAGES = {
  overview: { path: "/#/" },
  room: { path: "/#/rooms/3" },
  devices: { path: "/#/rooms/1", show: ".heating-panel" },
  ticket: { path: "/#/tickets/57" },
};

const server = new AppServer(fileURLToPath(new URL("../dist", import.meta.url)));
await server.start();
const browser = await chromium.launch({ channel: "chrome" });
const context = await browser.newContext({
  viewport: { width: 390, height: 780 },
  deviceScaleFactor: 2,
  isMobile: true,
  hasTouch: true,
  locale: "en-GB",
  timezoneId: "Europe/Berlin",
  reducedMotion: "reduce",
});
await context.addCookies([
  {
    name: COOKIE,
    value: server.api.openSession("admin"),
    url: server.url.replace("http:", "https:"),
    httpOnly: true,
    secure: true,
    sameSite: "Strict",
  },
]);
await mkdir(FOLDER, { recursive: true });
for (const [name, page] of Object.entries(PAGES)) {
  const tab = await context.newPage();
  await tab.goto(server.url + page.path);
  await tab.locator("h1").first().waitFor();
  await tab.waitForLoadState("networkidle");
  if ("show" in page) {
    await tab.locator(page.show).evaluate((part) => {
      part.scrollIntoView();
      scrollBy(0, -80); // the bar at the top
    });
  }
  await tab.screenshot({ path: `${FOLDER}/${name}.png` });
  await tab.close();
}
await browser.close();
await server.stop();
