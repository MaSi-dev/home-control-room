import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";
import { AppServer } from "../../mock/server.ts";
import { expect, logIn, test } from "./fixtures.ts";

const WEB = fileURLToPath(new URL("../..", import.meta.url));

// It sets the server back, also the passwords that another test has changed.
test.beforeEach(({ mock: _ }) => {});

test("the demo and a real server do not end each other's login", async ({
  page,
  context,
  baseURL,
  browserName,
  expectProblem,
}) => {
  test.skip(browserName === "webkit", "The demo has no HTTPS, so Safari does not keep its login.");
  expectProblem(/request to another server: http:\/\/127\.0\.0\.1:/);
  const settings = await readFile(`${WEB}../deploy/demo.env`, "utf8");
  const address = /^HCR_PUBLIC_ORIGINS=(.+)$/m.exec(settings)?.[1] ?? "http://localhost:8081";
  const demo = new AppServer(`${WEB}dist`, { host: new URL(address).hostname });
  await demo.start(0);
  expect(new URL(baseURL ?? "").hostname).toBe("localhost"); // like the real server

  const other = await context.newPage();
  await page.goto("/");
  await other.goto(demo.url);
  const isLoggedIn = (one: Page) =>
    expect(one.getByRole("navigation", { name: "Main menu" })).toBeVisible();
  for (const one of [page, other]) {
    await logIn(one);
    await isLoggedIn(one); // a page that is loaded again too early never gets the answer
  }
  for (const one of [page, other, page]) {
    await one.reload();
    await isLoggedIn(one);
  }
  // A logout in one of them does not touch the other one.
  await other.goto(`${demo.url}/#/account`);
  await other.getByRole("button", { name: "Log out" }).click();
  await expect(other.getByRole("heading", { name: "Log in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("navigation", { name: "Main menu" })).toBeVisible();
  await demo.stop();
});
