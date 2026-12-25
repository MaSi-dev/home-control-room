import { createStore } from "./store.ts";

/** True while a new version waits, because the person has typed something. */
export const updateWaits = createStore(false);

const CHECK_INTERVAL = 60 * 60_000;

/** Loading the page again loses typed text, and nothing else. */
function hasTypedText(): boolean {
  // Choices that are not saved yet. The browser does not know how they were before.
  if (document.querySelector("[data-unsaved]")) return true;
  const fields = document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
    "input:not([type=radio]), textarea",
  );
  return [...fields].some((field) =>
    field instanceof HTMLInputElement && field.type === "checkbox"
      ? field.checked !== field.defaultChecked
      : field.value !== field.defaultValue,
  );
}

export function loadNewVersion() {
  location.reload();
}

/** Takes a waiting version if nothing gets lost. Called again when the page changes. */
export function tryUpdate() {
  if (!updateWaits.get() || hasTypedText()) return;
  loadNewVersion();
}

export function startServiceWorker() {
  if (!("serviceWorker" in navigator)) return;
  const container = navigator.serviceWorker;
  // The first service worker takes over a page that is already new.
  let first = container.controller === null;
  container.addEventListener("controllerchange", () => {
    if (first) {
      first = false;
      return;
    }
    updateWaits.set(true);
    tryUpdate();
  });
  void register(container);
}

async function register(container: ServiceWorkerContainer) {
  let registration: ServiceWorkerRegistration;
  try {
    registration = await container.register("/sw.js", { updateViaCache: "none" });
  } catch {
    return; // for example without HTTPS. The app works, but not offline.
  }
  // An installed app can stay open for weeks, so it has to ask by itself.
  const check = () => {
    if (!document.hidden) registration.update().catch(() => {});
  };
  document.addEventListener("visibilitychange", check);
  setInterval(check, CHECK_INTERVAL);
}
