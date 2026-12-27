import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

/** The browser itself has text at 200 %, as a person sets it in the settings. */
test.use({
  launchOptions: async ({ browserName }, use) => {
    if (browserName === "chromium") await use({ args: ["--blink-settings=defaultFontSize=32"] });
    else if (browserName === "firefox") {
      await use({ firefoxUserPrefs: { "font.size.variable.x-western": 32 } });
    } else await use({});
  },
});

const PAGES = [
  "/#/",
  "/#/rooms/3",
  "/#/rooms/2",
  "/#/tickets",
  "/#/tickets/57",
  "/#/tickets/55",
  "/#/users",
  "/#/audit",
  "/#/account",
];

/** Texts that are cut off or cover each other, and boxes that are wider than their place. */
function findProblems(page: Page, within = "body") {
  // Not `innerWidth`: on a phone it grows together with a page that is too wide.
  const width = page.viewportSize()?.width ?? 0;
  return page.evaluate(
    ({ width, within }) => {
      const found: string[] = [];
      const root = document.querySelector(within) as HTMLElement;
      const page = document.documentElement;
      if (page.scrollWidth > width) found.push(`the page is ${page.scrollWidth} wide`);
      if (root.scrollWidth > root.clientWidth) found.push(`${within} moves sideways`);
      // Only a table may move sideways, inside of its own frame.
      const frame = root.querySelector(".table")?.getBoundingClientRect();
      if (frame && (frame.left < 0 || frame.right > width)) found.push("the table sticks out");
      for (const cell of root.querySelectorAll("tbody th")) {
        const lines = document.createRange();
        lines.selectNodeContents(cell);
        if (lines.getClientRects().length > 1) found.push(`broken: ${cell.textContent}`);
      }

      // The place of each text itself, because a text can be wider than its element.
      const texts: { text: string; box: DOMRect }[] = [];
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        const parent = node.parentElement;
        if (!node.textContent?.trim() || parent?.closest(".sr-only, .skip, [hidden]")) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        for (const box of range.getClientRects()) {
          const edge = parent?.closest(".board, .panel, .list")?.getBoundingClientRect().right;
          const outside = box.right > Math.min(edge ?? width, width) + 1 || box.left < -1;
          if (outside && !parent?.closest(".table")) found.push(`cut: ${node.textContent}`);
          // Texts inside of a chart may cross. Both have a gap around them.
          if (!parent?.closest("svg, nav")) texts.push({ text: node.textContent, box });
        }
      }
      for (const [index, a] of texts.entries()) {
        for (const b of texts.slice(index + 1)) {
          const wide = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
          const high = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
          // The boxes of lines are higher than their letters, so they touch a little.
          const small = Math.min(a.box.height, b.box.height);
          if (wide > 2 && high > small / 2) found.push(`${a.text} covers ${b.text}`);
        }
      }
      return found;
    },
    { width, within },
  );
}

// German too, because its words are longer.
for (const language of ["en", "de"]) {
  test.describe(language, () => {
    test.beforeEach(async ({ page, isMobile, browserName }) => {
      // Safari on the iPhone makes the whole page larger. That is like a smaller screen, which
      // access.spec.ts tests.
      test.skip(browserName === "webkit", "Tests cannot change the text size of WebKit.");
      if (isMobile) await page.setViewportSize({ width: 320, height: 620 });
      await page.addInitScript((one) => localStorage.setItem("hcr.language", one), language);
    });

    test(`pages work with text at 200 %: ${language}`, async ({ page, openAs }) => {
      await openAs("admin");
      expect(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize)).toBe(
        "32px",
      );
      for (const path of PAGES) {
        await page.goto(path);
        await expect(page.locator("h1")).toBeVisible();
        if (path.includes("rooms")) {
          await expect(page.getByRole("slider")).toHaveCount(2);
          await page.locator("summary").click();
          await expect(page.getByRole("table")).toBeVisible();
        } else
          await expect(
            page.locator(".board, .list, .log, .person, .history").first(),
          ).toBeVisible();
        expect(await findProblems(page), path).toEqual([]);
      }
    });

    test(`dialogs work with text at 200 %: ${language}`, async ({ page, openAs }) => {
      await openAs("admin", "/#/users");
      const dialog = page.getByRole("dialog");
      const submit = dialog.locator("[type=submit]");
      const check = async (name: string) => {
        await expect(dialog).toBeVisible();
        expect(await findProblems(page, "dialog"), name).toEqual([]);
      };
      const edit = page.locator(".list li.inactive .button"); // Robin

      await page.locator(".page-head .button").click();
      await submit.click(); // with an error at every field
      await expect(dialog.locator(".field-error")).toHaveCount(3);
      await check("add");
      await page.keyboard.press("Escape");
      await edit.click();
      await check("edit");
      await dialog.locator(".aside .button").click();
      await check("reset");
      await dialog.locator(".with-action .button").click();
      await submit.click();
      await expect(dialog.locator(".credentials")).toBeVisible();
      await check("new password of an inactive user");

      await page.goto("/#/rooms/3");
      await page.locator(".limits .button").click();
      for (const field of await dialog.locator("input").all()) await field.fill("x");
      await submit.click();
      await expect(dialog.locator(".field-error")).toHaveCount(3);
      await check("limits");

      await page.goto("/#/tickets/55");
      await page.locator(".reopen").click();
      await submit.click();
      await expect(dialog.locator(".field-error")).toHaveCount(1);
      await check("reopen");
      await dialog.locator("textarea").fill("x");
      await submit.click();
      await expect(page.locator(".due-note")).toBeVisible();
      expect(await findProblems(page), "reopened ticket").toEqual([]);
    });
  });
}
