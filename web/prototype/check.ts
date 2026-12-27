import { fileURLToPath } from "node:url";
import { AxeBuilder } from "@axe-core/playwright";
import { type BrowserContext, chromium, type Page, webkit } from "@playwright/test";
import { AppServer } from "../mock/server.ts";

/**
 * Checks the built prototype in all states: accessibility rules, contrast on the picture, width,
 * touch targets, errors, requests to other servers, and the rules of the Product Owner for the first
 * screen. Then it clicks through the app.
 * Usage: node prototype/check.ts [webkit]. Without a word it uses Chrome.
 */
const engine = process.argv[2] === "webkit" ? webkit : chromium;
const launch = () => engine.launch(engine === chromium ? { channel: "chrome" } : {});
const server = new AppServer(fileURLToPath(new URL("../dist/prototype", import.meta.url)));
await server.start();
const problems: string[] = [];

interface Job {
  page: string;
  time: string;
  air: string;
  lang: string;
  width: number;
  rooms?: string;
  signed?: string;
}
const WIDTHS = [320, 390, 1440];
const TIMES = ["morning", "midday", "sunset", "night"];
const jobs: Job[] = [];
for (const width of WIDTHS) {
  for (const time of TIMES) {
    for (const [air, lang] of [
      ["fine", "de"],
      ["humid", "de"],
      ["humid", "en"],
      ["silent", "en"],
      ["lost", "de"],
    ] as const)
      jobs.push({ page: "#/", time, air, lang, width });
    jobs.push({ page: "#/", time, air: "fine", lang: "de", width, signed: "out" });
  }
  for (const air of ["humid", "silent"])
    jobs.push({ page: "#/", time: "morning", air, lang: "de", width, rooms: "six" });
  for (const page of [
    "#/rooms/3",
    "#/rooms/2",
    "#/tickets",
    "#/tickets?state=all",
    "#/tickets/57",
    "#/tickets/54",
    "#/audit",
    "#/account",
  ])
    for (const [time, air, lang] of [
      ["morning", "humid", "de"],
      ["night", "silent", "en"],
      ["sunset", "humid", "de"],
      ["morning", "lost", "de"],
    ] as const)
      jobs.push({ page, time, air, lang, width });
}

/** Hides the text on the sky, and measures the real picture behind it. */
async function behindText(page: Page): Promise<string[]> {
  const texts = await page.evaluate(() => {
    const found = document.querySelectorAll<HTMLElement>(
      ".hero-text > h1, .hero-text > p, .brand, .hero .menu a:not([aria-current]) span",
    );
    return [...found].flatMap((one) => {
      const range = document.createRange();
      range.selectNodeContents(one);
      const { x, y, width, height } = range.getBoundingClientRect();
      const colour = getComputedStyle(one).color;
      one.style.visibility = "hidden";
      const limit = one.tagName === "H1" ? 3 : 4.5; // large text needs less
      return width > 0 ? [{ words: one.textContent, colour, limit, x, y, width, height }] : [];
    });
  });
  const png = (await page.screenshot()).toString("base64");
  return page.evaluate(
    async ({ png, texts }) => {
      const image = new Image();
      image.src = `data:image/png;base64,${png}`;
      await image.decode();
      const canvas = document.createElement("canvas");
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext("2d", {
        willReadFrequently: true,
      }) as CanvasRenderingContext2D;
      const light = (pixels: Uint8ClampedArray, start: number) =>
        [0.2126, 0.7152, 0.0722].reduce((sum, weight, index) => {
          const value = (pixels[start + index] ?? 0) / 255;
          const linear = value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
          return sum + weight * linear;
        }, 0);
      return texts.flatMap(({ words, colour, limit, x, y, width, height }) => {
        context.fillStyle = colour;
        context.fillRect(0, 0, 1, 1);
        const ink = light(context.getImageData(0, 0, 1, 1).data, 0);
        context.drawImage(image, 0, 0);
        const { data } = context.getImageData(x, y, width, height);
        let weak = 0;
        for (let start = 0; start < data.length; start += 4) {
          const ground = light(data, start);
          const ratio = (Math.max(ink, ground) + 0.05) / (Math.min(ink, ground) + 0.05);
          if (ratio < limit) weak += 1;
        }
        const part = (weak / (data.length / 4)) * 100;
        // Single stars are smaller than this.
        return part > 1 ? [`"${words}" is weak on ${part.toFixed(0)}% of its ground`] : [];
      });
    },
    { png, texts },
  );
}

/** What a page must keep in every state. */
function layout(page: Page) {
  return page.evaluate(() => {
    const found: string[] = [];
    const wide = document.documentElement.scrollWidth;
    if (wide > innerWidth) found.push(`${wide}px wide`);

    const boxes =
      ".room, .ticket-card, .panel, .menu a, .room-head, .ticket-list li, .log li, .tag, .more li";
    for (const box of document.querySelectorAll(boxes)) {
      const { right } = box.getBoundingClientRect();
      const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        // Text that only screen readers get is cut off on purpose.
        if (node.parentElement?.closest(".sr-only, svg, option")) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        const over = range.getBoundingClientRect().right - right;
        if (over > 0.5) found.push(`runs out of its box: ${node.textContent} (${over}px)`);
      }
    }

    const targets = "a, select, button:not(.skip), summary, .input input, textarea, .choices label";
    for (const one of document.querySelectorAll<HTMLElement>(targets)) {
      const after = getComputedStyle(one, "::after");
      const covers = after.position === "absolute" && after.content !== "none";
      const height = covers ? Number.parseFloat(after.height) : one.getBoundingClientRect().height;
      if (height > 0 && height < 43.9) {
        found.push(`${one.textContent?.slice(0, 30)} is ${height}px high`);
      }
    }

    // Without fresh data no old number may stand where the value of now stands.
    for (const one of document.querySelectorAll(".room.unknown, .room-head.unknown")) {
      const words = one.textContent ?? "";
      if (/\d\s?(%|°)/.test(words)) found.push(`shows an old value: ${words}`);
      if (!/\d:\d\d/.test(words)) found.push(`shows no time of the last reading: ${words}`);
    }
    for (const one of document.querySelectorAll(".past .chart-value")) {
      if (getComputedStyle(one).visibility !== "hidden") found.push("a chart shows an old value");
    }
    if (document.documentElement.dataset.air === "lost") {
      for (const one of document.querySelectorAll(".more dd")) {
        if (/\d/.test(one.textContent ?? "")) found.push(`shows an old value: ${one.textContent}`);
      }
    }
    if (document.querySelectorAll("h1").length !== 1) found.push("needs exactly one h1");
    return found;
  });
}

/** 390 x 664 is what Safari leaves on such a phone with its address bar. */
async function firstScreen(page: Page, air: string): Promise<string[]> {
  await page.setViewportSize({ width: 390, height: 664 });
  return page.evaluate((air) => {
    const found: string[] = [];
    const menu = document.querySelector(".menu")?.getBoundingClientRect().top ?? 0;
    const rooms = [...document.querySelectorAll(".room")];
    if (rooms.length !== 3) found.push(`${rooms.length} rooms`);
    for (const room of rooms) {
      const parts = ["h2", ".room-state", ".room-value"].map((one) => room.querySelector(one));
      if (parts.some((one) => !one?.textContent?.trim())) found.push("a room misses a part");
      const { bottom } = room.getBoundingClientRect();
      if (bottom > menu) found.push(`${room.textContent} ends ${bottom - menu}px too low`);
    }
    const card = document.querySelector(".ticket-card");
    if (Boolean(card) !== (air === "humid")) found.push("wrong ticket on the first screen");
    if (card && !card.querySelector("h1 a")) found.push("the ticket is not the first thing");
    if (card && !/\d:\d\d/.test(card.textContent ?? "")) found.push("no target time");
    return found;
  }, air);
}

function watch(page: Page, report: (text: string) => void) {
  page.on("console", (one) => report(one.text()));
  page.on("pageerror", (one) => report(String(one)));
  page.on("request", (one) => {
    if (!one.url().startsWith(server.url) && !one.url().startsWith("data:")) report(one.url());
  });
}

async function states(queue: Iterator<Job>) {
  const browser = await launch();
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  let name = "";
  const report = (text: string) => problems.push(`${name}: ${text}`);
  // For a screenshot in WebKit, Playwright adds a style, and our security policy refuses it. The
  // clicks below take no screenshots, so there this message still counts.
  const byPlaywright = /^Refused to apply a stylesheet/;
  watch(page, (text) => {
    if (engine !== webkit || !byPlaywright.test(text)) report(text);
  });
  for (let next = queue.next(); !next.done; next = queue.next()) {
    const { page: hash, width, ...query } = next.value;
    name = `${hash} ${width} ${Object.values(query).join(" ")}`;
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`${server.url}/?${new URLSearchParams(query)}${hash}`);
    await page.evaluate(() => document.fonts.ready);
    for (const one of await layout(page)) report(one);
    const found = await new AxeBuilder({ page }).setLegacyMode().analyze();
    for (const one of found.violations) {
      report(`${one.id}: ${one.nodes.map((node) => node.target.join(" ")).join(", ")}`);
    }
    if (hash === "#/" && width === 390 && !query.rooms && !query.signed) {
      for (const one of await firstScreen(page, query.air)) report(one);
    }
    for (const one of await behindText(page)) report(one);
    const cut = await page.evaluate(() => {
      const title = document.querySelector("h1") as HTMLElement;
      title.lang = "de";
      title.textContent = "Hauswirtschaftsraum: verdächtige Messungen";
      return (
        title.scrollWidth > title.clientWidth || title.getBoundingClientRect().right > innerWidth
      );
    });
    if (cut) report("a long German headline does not fit");
  }
}

/** Clicks through the app like a person. */
async function clicks(context: BrowserContext, name: string) {
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const report = (text: string) => problems.push(`${name}: ${text}`);
  watch(page, report);
  const title = () => page.locator("h1").innerText();
  const expect = async (what: string, is: Promise<boolean> | boolean) => {
    if (!(await is)) report(what);
  };
  const visible = async (text: string) => {
    await page.getByText(text).first().waitFor();
    return true;
  };
  try {
    await page.goto(`${server.url}/?air=humid&lang=en&signed=out&bar=off`);
    const submit = page.getByRole("button", { name: "Log in" });
    await submit.click();
    await expect("an empty login is refused", (await page.locator(".field-error").count()) === 2);
    await page.getByLabel("User name").fill("alex");
    await page.getByLabel("Password", { exact: true }).fill("wrong-password");
    await submit.click();
    await visible("User name or password is wrong.");
    await page.getByLabel("Password", { exact: true }).fill("example-password");
    await submit.click();

    // One tap opens the ticket, also far away from its words.
    const card = page.locator(".ticket-card");
    await card.waitFor();
    const box = await card.boundingBox();
    await card.click({ position: { x: (box?.width ?? 0) - 12, y: 12 } });
    await visible("Handle the ticket");
    await expect("the ticket opens", (await title()) === "Bathroom: too humid");
    await expect("its title has the focus", page.locator("h1:focus").isVisible());

    await page.getByLabel("Status").selectOption("in_progress");
    await page.getByLabel("Assignee").selectOption("1");
    await page.getByRole("button", { name: "Save" }).click();
    await visible("The ticket is saved.");
    await expect("history", visible("Status: New → In progress"));
    await page.getByLabel("New comment").fill("The window is open.");
    await page.getByRole("button", { name: "Add comment" }).click();
    await visible("The comment is added.");
    await page.getByLabel("Status").selectOption("closed");
    await page.getByRole("button", { name: "Save" }).click();
    await page.getByRole("button", { name: "Reopen the ticket" }).click();
    await page.getByLabel("Reason").fill("It is humid again.");
    await page.getByRole("button", { name: "Reopen", exact: true }).click();
    await visible("reopened the ticket");

    await page.getByRole("link", { name: "Log" }).click();
    const log = await page.locator(".log").first().innerText();
    for (const one of ["reopened", "closed", "commented", "changed", "opened", "logged in"]) {
      await expect(`the log misses "${one}"`, log.includes(one));
    }

    await page.getByRole("link", { name: "Rooms" }).click();
    await page.getByRole("link", { name: "Bedroom" }).click();
    await page.getByRole("radio", { name: "7 days" }).check();
    await expect("the range is in the address", page.url().endsWith("#/rooms/2?range=7d"));
    await page.getByRole("slider").first().press("Home");
    await visible("Show as a table");
    await page.getByText("Show as a table").click();
    await expect("table", (await page.locator("tbody tr").count()) >= 7);
    await page.goBack();
    await expect("back leads home", (await title()) === "Bathroom: too humid");

    await page.getByRole("link", { name: "Account" }).click();
    await page.getByRole("radio", { name: "Deutsch" }).check();
    await expect("German", (await title()) === "Konto");
    await page.getByRole("button", { name: "Abmelden" }).click();
    await visible("Benutzername");

    // Without a connection nothing is saved, and the page says so.
    await page.goto(`${server.url}/?air=lost&lang=en&bar=off#/tickets/54`);
    await page.getByLabel("New comment").fill("Is anybody there?");
    await page.getByRole("button", { name: "Add comment" }).click();
    await visible("No connection. Try again in a moment.");
  } catch (error) {
    report(String(error).split("\n").slice(0, 4).join(" "));
  }
}

async function flows() {
  const browser = await launch();
  const small = { width: 390, height: 664 };
  await Promise.all([
    clicks(
      await browser.newContext({
        viewport: small,
        isMobile: true,
        hasTouch: true,
        locale: "en-GB",
      }),
      "clicks on a phone",
    ),
    clicks(
      await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "en-GB" }),
      "clicks on a computer",
    ),
  ]);
  // Safari only moves to links with Option and Tab, so this is for Chrome.
  if (engine !== chromium) return;
  const page = await browser.newPage({ viewport: small });
  await page.goto(`${server.url}/?air=humid&lang=en&bar=off`);
  const stops: string[] = [];
  for (let index = 0; index < 10; index++) {
    await page.keyboard.press("Tab");
    stops.push(
      await page.evaluate(() => {
        const { outlineStyle } = getComputedStyle(document.activeElement as Element);
        const after = getComputedStyle(document.activeElement as Element, "::after").outlineStyle;
        const seen = outlineStyle !== "none" || after !== "none";
        return `${document.activeElement?.textContent}${seen ? "" : " (no ring)"}`;
      }),
    );
  }
  process.stdout.write(`Tab: ${stops.join(" > ").replaceAll("\n", " ")}\n`);
  if (stops.some((one) => one.includes("no ring"))) problems.push("a focus is not visible");
}

const queue = jobs.values();
await Promise.all([states(queue), states(queue), states(queue), flows()]);
process.stdout.write(`${engine.name()}: ${jobs.length} states, ${problems.length} problems\n`);
for (const one of [...new Set(problems)].sort()) process.stdout.write(`${one}\n`);
// Playwright ends its browsers with the process. Closing them properly takes 10 seconds.
process.exit(problems.length > 0 ? 1 : 0);
