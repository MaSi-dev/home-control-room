import { spawn } from "node:child_process";
import { readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { LOGINS } from "../../mock/api.ts";
import { AppServer } from "../../mock/server.ts";
import { expect, test } from "./fixtures.ts";

const WEB = fileURLToPath(new URL("../..", import.meta.url));

test("a failed run against a real backend leaves no secrets behind", async ({
  mock,
  isMobile,
  browserName,
}, testInfo) => {
  test.skip(
    isMobile || browserName !== "chromium",
    "Once is enough, because this test starts Playwright again.",
  );
  test.setTimeout(40_000);
  expect(mock.requests).toEqual([]);
  // A server with a fault: nobody finds the button for the logout.
  const server = new AppServer(`${WEB}dist`);
  await server.loadFiles();
  for (const [path, file] of server.files) {
    if (path.endsWith(".js"))
      server.files.set(path, Buffer.from(file.toString().replaceAll("Log out", "Broken")));
  }
  await server.start(0);
  const { username, password: inventedPassword } = LOGINS.admin;
  const secrets: string[] = [inventedPassword];
  const handle = server.api.handle.bind(server.api);
  server.api.handle = async (request) => {
    const answer = await handle(request);
    for (const cookie of answer.headers.getSetCookie()) {
      const value = /=([^;]+)/.exec(cookie)?.[1];
      if (value) secrets.push(value);
    }
    const token = /"csrf_token":"([^"]+)"/.exec(await answer.clone().text());
    if (token?.[1]) secrets.push(token[1]);
    return answer;
  };

  const folder = testInfo.outputPath("run");
  const { TEST_WORKER_INDEX: _, TEST_PARALLEL_INDEX: __, ...env } = process.env;
  const run = spawn(
    process.execPath,
    [
      "node_modules/@playwright/test/cli.js",
      "test",
      "--project=desktop",
      "--grep=log in, stay logged in",
      `--output=${folder}`,
    ],
    {
      cwd: WEB,
      env: {
        ...env,
        HCR_BASE_URL: server.url,
        HCR_USERNAME: username,
        HCR_PASSWORD: inventedPassword,
      },
    },
  );
  let output = "";
  for (const stream of [run.stdout, run.stderr]) {
    stream.on("data", (text) => {
      output += text;
    });
  }
  const code = await new Promise((resolve) => run.on("close", resolve));
  await server.stop();

  expect(output).toContain("1 failed");
  expect(code).toBe(1);
  expect(secrets.length).toBeGreaterThanOrEqual(4); // the password, two cookies and a token
  for (const secret of secrets) expect(output.includes(secret)).toBe(false);
  const files = await readdir(folder, { recursive: true }).catch(() => []);
  expect(files.filter((name) => name !== ".last-run.json")).toEqual([]);
});
