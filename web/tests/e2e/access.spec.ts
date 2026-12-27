import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures.ts";

/** Everybody can use the app: axe on every page, keyboard only, large text, small screens. */

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];

const PAGES: [name: string, person: "admin" | "temporary" | null, path: string, ready: string][] = [
  ["login", null, "/", "Log in"],
  ["first password", "temporary", "/", "Choose your own password"],
  ["overview", "admin", "/#/", "5 rooms need a look"],
  ["room", "admin", "/#/rooms/3", "Bathroom"],
  ["silent room", "admin", "/#/rooms/4", "Hallway"],
  ["tickets", "admin", "/#/tickets", "Tickets"],
  ["closed tickets", "admin", "/#/tickets?state=closed", "Tickets"],
  ["ticket", "admin", "/#/tickets/57", "Bathroom: too humid"],
  ["closed ticket", "admin", "/#/tickets/55", "Kitchen: too humid"],
  ["users", "admin", "/#/users", "Users"],
  ["log", "admin", "/#/audit", "Log"],
  ["account", "admin", "/#/account", "Account"],
  ["unknown page", "admin", "/#/nothing", "This page does not exist"],
];

async function violations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  return violations.map((one) => `${one.id}: ${one.nodes.map((node) => node.target).join(" | ")}`);
}

for (const [name, person, path, title] of PAGES) {
  test(`axe finds nothing: ${name}`, async ({ page, mock, openAs }) => {
    expect(mock.requests).toEqual([]);
    if (person) await openAs(person, path);
    else await page.goto(path);
    await expect(page.getByRole("heading", { name: title, level: 1 })).toBeVisible();
    if (name === "room") {
      await expect(page.getByRole("slider")).toHaveCount(2);
      await page.getByText("Show as a table").click();
    }
    if (name.includes("ticket")) {
      await expect(page.locator(".tickets, .history").first()).toBeVisible();
    }
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      expect(await violations(page), colorScheme).toEqual([]);
    }
  });
}

test("axe finds nothing in a dialog with errors", async ({ page, openAs }) => {
  await openAs("admin", "/#/users");
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await page.getByRole("button", { name: "Add user" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Add user" }).click();
    await expect(page.getByText("This is missing.").first()).toBeVisible();
    expect(await violations(page), colorScheme).toEqual([]);
    await page.keyboard.press("Escape");
  }
});

test("axe finds nothing in errors of limits and comments", async ({ page, openAs }) => {
  await openAs("admin", "/#/rooms/3");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByRole("button", { name: "Change limits" }).click();
  await page.getByLabel("Open a ticket above (%)").fill("x");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".field-error")).toHaveCount(1);
  expect(await violations(page), "limits").toEqual([]);
  await page.goto("/#/tickets/57");
  await page.getByRole("button", { name: "Add comment" }).click();
  await expect(page.locator(".field-error")).toHaveCount(1);
  expect(await violations(page), "comment").toEqual([]);
});

test("axe finds nothing while a ticket is reopened", async ({ page, openAs }) => {
  await openAs("admin", "/#/tickets/55");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByRole("button", { name: "Reopen the ticket" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Reopen" }).click();
  await expect(page.getByRole("dialog").locator(".field-error")).toHaveCount(1);
  expect(await violations(page), "reopen").toEqual([]);
  await page.getByLabel("Reason").fill("Still damp");
  await page.getByRole("dialog").getByRole("button", { name: "Reopen" }).click();
  await expect(page.getByText("counts from the reopening")).toBeVisible();
  expect(await violations(page), "reopened").toEqual([]);
});

test("axe finds nothing when a page cannot load", async ({ page, openAs, mock, expectProblem }) => {
  expectProblem(/503 /);
  await openAs("admin");
  mock.failure = "unavailable";
  await page.goto("/#/audit");
  await expect(page.getByRole("alert")).toBeVisible();
  expect(await violations(page)).toEqual([]);
});

test("the keyboard is enough", async ({ page, mock, isMobile }) => {
  test.skip(isMobile, "A phone has no Tab key.");
  expect(mock.requests).toEqual([]);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  const keys = async (...names: string[]) => {
    for (const name of names) await page.keyboard.press(name);
  };
  await keys("Tab");
  await page.keyboard.type("alex");
  await keys("Tab");
  await page.keyboard.type("invented-admin-word");
  await keys("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("5 rooms need a look");

  // Over the menu straight to the first room.
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await page.reload();
  await expect(page.getByRole("link", { name: "Bathroom" })).toBeVisible();
  await keys("Tab");
  await expect(page.getByRole("button", { name: "Skip to content" })).toBeFocused();
  await expect(page.getByRole("button", { name: "Skip to content" })).toBeInViewport();
  await keys("Enter", "Tab");
  await expect(page.getByRole("link", { name: "Bathroom" })).toBeFocused();
  await keys("Tab");
  await expect(page.getByRole("link", { name: "Ticket INC-000057" })).toBeFocused();
  await keys("Shift+Tab");
  await keys("Enter");
  await expect(page.getByRole("heading", { name: "Bathroom", level: 1 })).toBeFocused();

  // Over the back link and the ticket. The range is one stop, and the arrow keys change it.
  await expect(page.getByRole("slider")).toHaveCount(2);
  await keys("Tab", "Tab");
  await expect(page.getByRole("radio", { name: "24 hours" })).toBeFocused();
  await keys("ArrowRight");
  await expect(page).toHaveURL(/range=7d/);
  await keys("Tab");
  await expect(page.getByRole("slider", { name: "Temperature" })).toBeFocused();
  // Every focus is visible.
  await expect(page.getByRole("slider", { name: "Temperature" })).toHaveCSS("outline-width", "3px");
});

test("targets are large enough and nothing is cut off", async ({ page, openAs }) => {
  await openAs("admin");
  for (const width of [320, 360, 768, 1280]) {
    await page.setViewportSize({ width, height: 740 });
    for (const [name, , path, title] of PAGES.slice(2)) {
      await page.goto(path);
      await expect(page.getByRole("heading", { name: title, level: 1 })).toBeVisible();
      const problems = await page.evaluate(() => {
        const found: string[] = [];
        if (document.documentElement.scrollWidth > innerWidth) found.push("scrolls sideways");
        const targets = "a, button, summary, label, select, textarea";
        for (const one of document.querySelectorAll<HTMLElement>(targets)) {
          // The link of a room or a ticket covers its whole box. The text of a field is no target.
          if (one.matches(".plate h2 a, .tickets h2 a, .field label, .skip")) continue;
          const { width, height } = one.getBoundingClientRect();
          if (height < 44 || width < 44) found.push(`${one.textContent}: ${width} x ${height}`);
        }
        return found;
      });
      expect(problems, `${name} at ${width}`).toEqual([]);
    }
  }
});

test("calm for people who want less movement", async ({ page, openAs }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await openAs("admin", "/#/users");
  const duration = await page
    .getByRole("button", { name: "Add user" })
    .evaluate((one) => getComputedStyle(one).transitionDuration);
  expect(Number.parseFloat(duration)).toBeLessThan(0.001);
});

for (const path of [
  "/#/",
  "/#/rooms/3",
  "/#/tickets",
  "/#/tickets/57",
  "/#/users",
  "/#/audit",
  "/#/account",
]) {
  test(`the menu never covers the element with the focus: ${path}`, async ({
    page,
    openAs,
    isMobile,
    browserName,
  }) => {
    test.skip(!isMobile, "On a large screen, the menu stands at the side.");
    // A keyboard can be connected to a phone too.
    await page.setViewportSize({ width: 320, height: 620 });
    await openAs("admin", path);
    await expect(
      page.locator(".board, .plot, .list, .log, .person, .history").first(),
    ).toBeVisible();
    // On a Mac, Safari reaches links and buttons only with the Alt key.
    const tab = browserName === "webkit" && process.platform === "darwin" ? "Alt+Tab" : "Tab";
    for (const key of [tab, `Shift+${tab}`]) {
      const seen = new Set<string>();
      for (let step = 0; step < 30; step++) {
        await page.keyboard.press(key);
        const look = () =>
          page.evaluate(() => {
            const element = document.activeElement as HTMLElement;
            const menu = document.querySelector("nav") as HTMLElement;
            const box = element.getBoundingClientRect();
            const label = element.getAttribute("aria-label") ?? element.textContent;
            const inside = element === document.body || menu.contains(element);
            // Safari only scrolls to the first line of a large field, where people type.
            const bottom = element.matches("textarea") ? box.top + 48 : box.bottom;
            // With 5 pixels for the outline.
            const covered = bottom + 5 > menu.getBoundingClientRect().top;
            return {
              name: `${element.tagName} ${label} ${element.getAttribute("name") ?? ""}`,
              problem: !inside && (covered || box.top < 0) ? [box.top, box.bottom] : null,
            };
          });
        const { name } = await look();
        // More than once, because WebKit scrolls to a field a moment later.
        await expect.poll(async () => (await look()).problem, name).toBeNull();
        seen.add(name);
      }
      expect(seen.size).toBeGreaterThan(5);
    }
  });
}

// The browser keeps the titles in its history, where the next person can read them.
for (const [locale, room, ticket] of [
  ["en-GB", "Room", "Ticket"],
  ["de-DE", "Raum", "Ticket"],
] as const) {
  test.describe(`titles in ${locale}`, () => {
    test.use({ locale });
    test("say nothing about the home", async ({ page, openAs }) => {
      await openAs("resident", "/#/rooms/3");
      await expect(page.getByRole("slider").first()).toBeVisible();
      await expect(page).toHaveTitle(`${room} – Home Control Room`);
      await page.goto("/#/tickets/57");
      await expect(page.getByText("INC-000057")).toBeVisible();
      await expect(page).toHaveTitle(`${ticket} – Home Control Room`);
    });
  });
}
