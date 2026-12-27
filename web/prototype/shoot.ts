import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import { AppServer } from "../mock/server.ts";

/**
 * Pictures of the built prototype with the security policy of the real app.
 * Usage: node prototype/shoot.ts FOLDER [WORD_IN_THE_NAME...]
 */
const [folder = "dist/shots", ...words] = process.argv.slice(2);
const SIZES = { phone: { width: 390, height: 844 }, desktop: { width: 1440, height: 900 } };
const STATES = [
  ["morning", "fine"],
  ["night", "fine"],
  ["morning", "humid"],
  ["night", "humid"],
  ["midday", "fine"],
  ["sunset", "fine"],
  ["morning", "silent"],
  ["morning", "lost"],
  ["night", "lost"],
] as const;

const draft = Boolean(process.env.DRAFT);
const server = new AppServer(fileURLToPath(new URL("../dist/prototype", import.meta.url)));
await server.start();
await mkdir(folder, { recursive: true });

const names: string[] = [];
for (const size of Object.keys(SIZES))
  for (const lang of ["en", "de"])
    for (const design of ["house", "ridges"])
      for (const [time, air] of STATES) names.push([design, size, time, air, lang].join("-"));
const wanted = names.filter((name) =>
  words.every((word) => word.split("|").some((one) => name.includes(one))),
);

/** A browser takes one picture at a time, so several browsers share the work. */
async function work(queue: Iterator<string>) {
  const browser = await chromium.launch({ channel: "chrome" });
  for (let next = queue.next(); !next.done; next = queue.next()) {
    const name = next.value;
    const [design = "", size = "", time = "", air = "", lang = ""] = name.split("-");
    const viewport = SIZES[size as keyof typeof SIZES];
    const page = await browser.newPage({
      viewport,
      deviceScaleFactor: size === "phone" ? 2 : 1,
      locale: lang === "en" ? "en-GB" : "de-DE",
      timezoneId: "Europe/Berlin",
      reducedMotion: "reduce",
    });
    page.on("console", (one) => process.stdout.write(`${name}: ${one.text()}\n`));
    page.on("pageerror", (one) => process.stdout.write(`${name}: ${one}\n`));
    const query = new URLSearchParams({ design, time, air, lang, bar: "off" });
    await page.goto(`${server.url}/?${query}`);
    await page.evaluate(() => document.fonts.ready);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth);
    if (wide > viewport.width) process.stdout.write(`${name}: ${wide}px wide\n`);
    if (!draft) await page.screenshot({ path: `${folder}/${name}.png` });
    await page.screenshot({ path: `${folder}/${name}-full.png`, fullPage: true });
    await page.close();
  }
}

const queue = wanted.values();
await Promise.all(Array.from({ length: Math.min(4, wanted.length) }, () => work(queue)));
// Playwright ends its browsers with the process. Closing them properly takes 10 seconds.
process.exit();
