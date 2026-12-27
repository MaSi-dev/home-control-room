import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium, webkit } from "@playwright/test";
import { AppServer } from "../mock/server.ts";

/**
 * Pictures of the built prototype with the security policy of the real app.
 * Usage: node prototype/shoot.ts FOLDER [WORD_IN_THE_NAME...]
 * ENGINE=webkit takes them in the engine of Safari. FULL=1 takes the whole pages.
 */
const [folder = "dist/shots", ...words] = process.argv.slice(2);
const SIZES = { phone: { width: 390, height: 844 }, desktop: { width: 1440, height: 900 } };
const PAGES = {
  home: "#/",
  room: "#/rooms/3",
  silentroom: "#/rooms/2",
  tickets: "#/tickets",
  alltickets: "#/tickets?state=all",
  ticket: "#/tickets/57",
  closedticket: "#/tickets/54",
  audit: "#/audit",
  account: "#/account",
  login: "#/",
};
const STATES = ["fine", "humid", "silent", "lost"];
const TIMES = ["morning", "night", "midday", "sunset"];

const engine = process.env.ENGINE === "webkit" ? webkit : chromium;
const options = engine === chromium ? { channel: "chrome" } : {};
const server = new AppServer(fileURLToPath(new URL("../dist/prototype", import.meta.url)));
await server.start();
await mkdir(folder, { recursive: true });

const names: string[] = [];
for (const page of Object.keys(PAGES))
  for (const size of Object.keys(SIZES))
    for (const air of STATES)
      for (const time of TIMES)
        for (const lang of ["en", "de"]) names.push([page, size, air, time, lang].join("-"));
const wanted = names.filter((name) =>
  words.every((word) => word.split("|").some((one) => name.split("-").includes(one))),
);

/** A browser takes one picture at a time, so several browsers share the work. */
async function work(queue: Iterator<string>) {
  const browser = await engine.launch(options);
  for (let next = queue.next(); !next.done; next = queue.next()) {
    const name = next.value;
    const [page = "", size = "", air = "", time = "", lang = ""] = name.split("-");
    const viewport = SIZES[size as keyof typeof SIZES];
    const tab = await browser.newPage({
      viewport,
      deviceScaleFactor: size === "phone" ? 2 : 1,
      locale: lang === "en" ? "en-GB" : "de-DE",
      timezoneId: "Europe/Berlin",
      reducedMotion: "reduce",
    });
    tab.on("pageerror", (one) => process.stdout.write(`${name}: ${one}\n`));
    const query = new URLSearchParams({ time, air, lang, bar: "off" });
    if (page === "login") query.set("signed", "out");
    await tab.goto(`${server.url}/?${query}${PAGES[page as keyof typeof PAGES]}`);
    await tab.evaluate(() => document.fonts.ready);
    const fullPage = Boolean(process.env.FULL);
    await tab.screenshot({ path: `${folder}/${name}.png`, fullPage });
    await tab.close();
  }
}

const queue = wanted.values();
await Promise.all(Array.from({ length: Math.min(4, wanted.length) }, () => work(queue)));
process.stdout.write(`${wanted.length} pictures in ${folder}\n`);
// Playwright ends its browsers with the process. Closing them properly takes 10 seconds.
process.exit();
