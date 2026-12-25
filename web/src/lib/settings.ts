import { createStore } from "./store.ts";

/** Language and appearance are the only things that the app stores on the device. */
export type Language = "en" | "de";
export type Appearance = "system" | "light" | "dark";

const LANGUAGES: readonly string[] = ["en", "de"] satisfies Language[];
const APPEARANCES: readonly string[] = ["system", "light", "dark"] satisfies Appearance[];

const LANGUAGE_KEY = "hcr.language";
const APPEARANCE_KEY = "hcr.appearance";

/** The first language of the browser that we have. Otherwise English. */
export function chooseLanguage(saved: string | null, browser: readonly string[]): Language {
  if (saved !== null && LANGUAGES.includes(saved)) return saved as Language;
  for (const tag of browser) {
    const language = tag.toLowerCase().split("-")[0] ?? "";
    if (LANGUAGES.includes(language)) return language as Language;
  }
  return "en";
}

export function chooseAppearance(saved: string | null): Appearance {
  return saved !== null && APPEARANCES.includes(saved) ? (saved as Appearance) : "system";
}

// The storage can be blocked, for example in a private window. The app must work without it.
function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Then the choice is valid until the app is closed.
  }
}

export const language = createStore<Language>("en");
export const appearance = createStore<Appearance>("system");

export function setLanguage(value: Language) {
  write(LANGUAGE_KEY, value);
  language.set(value);
  document.documentElement.lang = value;
}

export function setAppearance(value: Appearance) {
  write(APPEARANCE_KEY, value);
  appearance.set(value);
  showAppearance(value);
}

/** Call this once, before the first drawing. */
export function loadSettings() {
  const chosen = chooseLanguage(read(LANGUAGE_KEY), navigator.languages);
  language.set(chosen);
  document.documentElement.lang = chosen;
  const look = chooseAppearance(read(APPEARANCE_KEY));
  appearance.set(look);
  showAppearance(look);
}

const BAR_COLORS = { light: "#dde7e0", dark: "#0f1714" };

function showAppearance(value: Appearance) {
  if (value === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = value;
  // The status bar of the phone follows too.
  for (const tag of document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')) {
    const own = tag.media.includes("dark") ? "dark" : "light";
    tag.content = BAR_COLORS[value === "system" ? own : value];
  }
}
