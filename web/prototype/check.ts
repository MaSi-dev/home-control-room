import { fileURLToPath } from "node:url";
import { AxeBuilder } from "@axe-core/playwright";
import { chromium, type Page } from "@playwright/test";
import { AppServer } from "../mock/server.ts";

/**
 * Checks the built prototype in all states: accessibility rules, contrast on the picture, width,
 * touch targets, errors, and requests to other servers.
 * Usage: node prototype/check.ts [DESIGN]. Both designs can run at the same time.
 */
const server = new AppServer(fileURLToPath(new URL("../dist/prototype", import.meta.url)));
await server.start();
const problems: string[] = [];
const wanted = process.argv[2];

interface Job {
  design: string;
  time: string;
  air: string;
  lang: string;
  width: number;
}
const jobs: Job[] = [];
for (const design of ["house", "ridges"].filter((one) => !wanted || one === wanted))
  for (const time of ["morning", "midday", "sunset", "night"])
    for (const [air, lang] of [
      ["fine", "de"],
      ["humid", "de"],
      ["silent", "en"],
      ["lost", "de"],
    ] as const)
      for (const width of [320, 390, 1440]) jobs.push({ design, time, air, lang, width });

/** Text on a colour that axe cannot see, because it is a gradient or a drawing. */
const PAIRS: Record<string, [text: string, ground: string][]> = {
  house: [
    ["--ink", "--sky-top"],
    ["--ink", "--ground"],
    ["--ink-soft", "--ground"],
    ...[1, 2, 3, 4, 5, 6].map((one): [string, string] => ["--ink", `--paint-${one}`]),
    ["--on-alert", "--alert-fill"],
    ["--ink", "--alert-wash"],
  ],
  ridges: [
    ["--sky-ink", "--sky-top"],
    ["--sky-ink", "--sky-low"],
    ...[1, 2, 3, 4, 5, 6].map((one): [string, string] => ["--ink", `--ridge-${one}`]),
    ["--on-alert", "--alert-fill"],
    ["--ink", "--paper"],
    ["--valley-ink", "--ground"],
  ],
};

async function contrasts(page: Page, design: string) {
  return page.evaluate((pairs) => {
    const context = document.createElement("canvas").getContext("2d", {
      willReadFrequently: true,
    }) as CanvasRenderingContext2D;
    const style = getComputedStyle(document.documentElement);
    const light = (name: string) => {
      context.fillStyle = style.getPropertyValue(name);
      context.fillRect(0, 0, 1, 1);
      const [red = 0, green = 0, blue = 0] = [...context.getImageData(0, 0, 1, 1).data].map(
        (one) => {
          const value = one / 255;
          return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
        },
      );
      return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    };
    return pairs.map(([text, ground]) => {
      const [a, b] = [light(text), light(ground)];
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      return { name: `${text} on ${ground}`, ratio };
    });
  }, PAIRS[design] ?? []);
}

/** Hides the text on the sky, and measures the real picture behind it. */
async function behindText(page: Page): Promise<string[]> {
  const texts = await page.evaluate(() => {
    const found = document.querySelectorAll<HTMLElement>(
      ".hero-text > *, .sky-text > h1, .sky-text > p, .sky-text li",
    );
    return [...found].map((one) => {
      const range = document.createRange();
      range.selectNodeContents(one);
      const { x, y, width, height } = range.getBoundingClientRect();
      const colour = getComputedStyle(one).color;
      one.style.visibility = "hidden";
      const limit = one.tagName === "H1" ? 3 : 4.5; // large text needs less
      return { words: one.textContent, colour, limit, x, y, width, height };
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

async function work(queue: Iterator<Job>) {
  const browser = await chromium.launch({ channel: "chrome" });
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  let name = "";
  const report = (text: string) => problems.push(`${name}: ${text}`);
  page.on("console", (one) => report(one.text()));
  page.on("pageerror", (one) => report(String(one)));
  page.on("request", (one) => {
    if (!one.url().startsWith(server.url) && !one.url().startsWith("data:")) report(one.url());
  });
  for (let next = queue.next(); !next.done; next = queue.next()) {
    const { design, time, air, lang, width } = next.value;
    name = `${design} ${width} ${time} ${air} ${lang}`;
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`${server.url}/?${new URLSearchParams({ design, time, air, lang })}`);
    await page.evaluate(() => document.fonts.ready);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth);
    if (wide > width) report(`${wide}px wide`);

    const found = await new AxeBuilder({ page }).setLegacyMode().analyze();
    for (const one of found.violations) {
      report(`${one.id}: ${one.nodes.map((node) => node.target.join(" ")).join(", ")}`);
    }
    // The colours depend only on the time of day, and on whether there is any fresh data.
    const colours = width === 390 && (air === "fine" || air === "lost");
    for (const { name: pair, ratio } of colours ? await contrasts(page, design) : []) {
      if (ratio < 4.5) report(`${pair} has only ${ratio.toFixed(2)}:1`);
    }
    for (const one of await behindText(page)) report(one);
    const outside = await page.evaluate(() =>
      [
        ...document.querySelectorAll(".card, .ticket-card, .devices > div, .ridge-text, .menu a"),
      ].flatMap((box) => {
        const { right } = box.getBoundingClientRect();
        const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
        const found: string[] = [];
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
          // Text that only screen readers get is cut off on purpose.
          if (node.parentElement?.closest(".sr-only, .ridge-values dt")) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          const over = range.getBoundingClientRect().right - right;
          if (over > 0) found.push(`${node.textContent} (${over.toFixed(0)}px)`);
        }
        return found;
      }),
    );
    for (const one of outside) report(`runs out of its box: ${one}`);
    const small = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>("a, select")].flatMap((one) => {
        const box = one.getBoundingClientRect();
        const after = getComputedStyle(one, "::after");
        const covers = after.position === "absolute" && after.content !== "none";
        const height = covers ? Number.parseFloat(after.height) : box.height;
        return height < 44 ? [`${one.textContent?.slice(0, 30)} is ${height}px high`] : [];
      }),
    );
    for (const one of small) report(one);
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

const queue = jobs.values();
await Promise.all(Array.from({ length: 2 }, () => work(queue)));
process.stdout.write(`${jobs.length} states, ${problems.length} problems\n`);
for (const one of [...problems].sort()) process.stdout.write(`${one}\n`);
// Playwright ends its browsers with the process. Closing them properly takes 10 seconds.
process.exit(problems.length > 0 ? 1 : 0);
