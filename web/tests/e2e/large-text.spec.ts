import { expect, test } from "./fixtures.ts";

/** The browser itself has text at 200 %, as a person sets it in the settings. */
test.use({ launchOptions: { args: ["--blink-settings=defaultFontSize=32"] } });

const PAGES = ["/#/", "/#/rooms/3", "/#/rooms/2", "/#/users", "/#/audit", "/#/account"];

// German too, because its words are longer.
for (const language of ["en", "de"]) {
  test(`works with text at 200 %: ${language}`, async ({ page, openAs }) => {
    await page.addInitScript((one) => localStorage.setItem("hcr.language", one), language);
    await openAs("admin");
    expect(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize)).toBe(
      "32px",
    );
    for (const path of PAGES) {
      await page.goto(path);
      await expect(page.locator("h1")).toBeVisible();
      if (path.includes("rooms")) await expect(page.getByRole("slider")).toHaveCount(2);
      else await expect(page.locator(".board, .list, .log, .person").first()).toBeVisible();
      const problems = await page.evaluate(() => {
        const found: string[] = [];
        // The place of each text itself, because a text can be wider than its element.
        const texts: { text: string; box: DOMRect }[] = [];
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
          const node = walker.currentNode;
          const parent = node.parentElement;
          if (!node.textContent?.trim() || parent?.closest(".sr-only, .skip, [hidden]")) continue;
          const range = document.createRange();
          range.selectNodeContents(node);
          for (const box of range.getClientRects()) {
            // Texts inside of a chart may cross. Both have a gap around them.
            if (box.right > innerWidth + 1 || box.left < -1) found.push(`cut: ${node.textContent}`);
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
      });
      expect(problems, path).toEqual([]);
    }
  });
}
