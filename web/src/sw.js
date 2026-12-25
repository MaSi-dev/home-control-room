// The service worker. It keeps the files of the app, so that the app also opens without a
// connection. It never touches /api: private data is never stored on the device.
//
// The build fills in the version and the list of files (build/service-worker.ts).

const worker = /** @type {ServiceWorkerGlobalScope} */ (/** @type {unknown} */ (self));

const VERSION = "__VERSION__";
/** @type {string[]} */
const FILES = ["__FILES__"];

const PREFIX = "hcr-app-";
const CACHE = PREFIX + VERSION;

// The page itself comes from the network first, so nobody stays on an old version. After this
// time the stored page is shown, for example with a very weak connection.
const PAGE_TIMEOUT = 3000;

worker.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      // "reload" goes around the normal cache of the browser.
      await cache.addAll(FILES.map((file) => new Request(file, { cache: "reload" })));
      // Do not wait until all windows of the old version are closed. On a phone this can take
      // for ever. The app loads itself again (src/lib/update.ts).
      await worker.skipWaiting();
    })(),
  );
});

worker.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) {
        if (name.startsWith(PREFIX) && name !== CACHE) await caches.delete(name);
      }
      await worker.clients.claim();
    })(),
  );
});

worker.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== worker.location.origin) return;
  if (url.pathname === "/api" || url.pathname.startsWith("/api/")) return;
  if (request.mode === "navigate") {
    if (url.pathname === "/") event.respondWith(openPage(request));
  } else if (FILES.includes(url.pathname)) {
    event.respondWith(storedFile(request));
  }
});

/** @param {Request} request */
async function openPage(request) {
  const stored = () => caches.match("/", { cacheName: CACHE });
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PAGE_TIMEOUT);
  try {
    const response = await fetch(request, { signal: controller.signal });
    clearTimeout(timer); // the rest of the page may take longer
    if (response.ok) return response;
    return (await stored()) ?? response;
  } catch {
    return (await stored()) ?? Response.error();
  }
}

/** @param {Request} request */
async function storedFile(request) {
  const { pathname } = new URL(request.url);
  return (await caches.match(pathname, { cacheName: CACHE })) ?? fetch(request);
}
