import { test } from "./fixtures.ts";

test("look", async ({ page, mock, openAs }) => {
  for (const one of mock.room("living_room").lights ?? []) one.silentFor = 9.5 * 60_000;
  const log: [number, string][] = [];
  const add = (text: string, at = Date.now()) => log.push([at, text]);
  const handle = mock.handle.bind(mock);
  mock.handle = async (request: Request) => {
    const path = new URL(request.url).pathname;
    add(`S:${path.slice(5)}`);
    return handle(request);
  };
  page.on("request", (r) => r.url().endsWith("/api/rooms") && add("P:ask"));
  page.on("requestfinished", (r) => r.url().endsWith("/api/rooms") && add("P:answered"));
  page.on("requestfailed", (r) => r.url().endsWith("/api/rooms") && add("P:failed"));
  await page.addInitScript(() => {
    // Before the clock of the test is installed, so these are the real functions.
    const now = performance.now.bind(performance);
    const start = performance.timeOrigin;
    const w = window as unknown as { look: [number, string][]; note: (text: string) => void };
    w.look = [];
    w.note = (text) => w.look.push([Math.round(start + now()), text]);
    for (const name of ["load", "pageshow", "pagehide", "online", "offline"])
      addEventListener(name, () => w.note(name));
    document.addEventListener("visibilitychange", () => w.note(`visible=${!document.hidden}`));
    navigator.serviceWorker?.addEventListener("controllerchange", () => w.note("claimed"));
    const real = window.fetch;
    window.fetch = (async (...all: Parameters<typeof fetch>) => {
      const path = String(all[0]);
      const clock = () => new Date(Date.now()).toISOString().slice(14, 23);
      w.note(`ask ${path} @${clock()}`);
      try {
        const answer = await real(...all);
        w.note(`got ${path} ${answer.status} @${clock()}`);
        return answer;
      } catch (error) {
        w.note(`lost ${path} @${clock()}`);
        throw error;
      }
    }) as typeof fetch;
  });
  await page.clock.install();
  await openAs("resident", "/#/rooms/1");
  const light = page.locator(".lights-panel .facts > div", { hasText: "Ceiling" });
  await light.locator(".light-state").getByText("on, 60%").waitFor();
  add("T:seen");
  await page.route("**/api/rooms", () => add("P:blocked"));
  add("T:run");
  await page.clock.runFor(40_000);
  add("T:ran");
  await new Promise((done) => setTimeout(done, 400));
  const text = (await light.textContent()) ?? "";
  for (const [at, what] of await page.evaluate(
    () => (window as unknown as { look: [number, string][] }).look,
  ))
    log.push([at, what]);
  log.sort((a, b) => a[0] - b[0]);
  const zero = log.find(([, what]) => what === "T:run")?.[0] ?? 0;
  const all = log.map(([at, what]) => `${at - zero} ${what}`).join("; ");
  console.log(`RESULT ${text.includes("Last known") ? "good" : "BAD"} | ${text} | ${all}`);
});
