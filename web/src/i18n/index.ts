import { useMemo } from "preact/hooks";
import { chooseLocale, createFormat } from "../lib/format.ts";
import { type Language, language } from "../lib/settings.ts";
import { useStore } from "../lib/store.ts";
import { de } from "./de.ts";
import { type Dictionary, en } from "./en.ts";

export const dictionaries: Record<Language, Dictionary> = { en, de };

/** The texts and the formats in the language of the user. */
export function useLanguage() {
  const current = useStore(language);
  return useMemo(
    () => ({
      language: current,
      t: dictionaries[current],
      format: createFormat(chooseLocale(current, navigator.languages)),
    }),
    [current],
  );
}
