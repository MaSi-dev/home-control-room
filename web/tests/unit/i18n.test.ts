import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { de } from "../../src/i18n/de.ts";
import { en } from "../../src/i18n/en.ts";

/** All texts with their path. Functions get invented values. */
function texts(value: unknown, path = ""): [string, string][] {
  if (typeof value === "string") return [[path, value]];
  if (typeof value === "function") {
    const make = value as (...values: unknown[]) => string;
    return [
      [`${path}(1)`, make(1, 2, 3, 4)],
      [`${path}(5)`, make(5, 6, 7, 8)],
    ];
  }
  return Object.entries(value as object).flatMap(([key, one]) =>
    texts(one, path ? `${path}.${key}` : key),
  );
}

const english = new Map(texts(en));
const german = new Map(texts(de));

describe("dictionaries", () => {
  it("have the same keys", () => {
    // The type check does this too, but not for keys that are only in the German one.
    expect([...german.keys()].sort()).toEqual([...english.keys()].sort());
  });

  it("have no empty text, except where there is nothing to explain", () => {
    for (const [path, text] of [...english, ...german]) {
      if (path !== "statusHelp.ok") expect(text.trim(), path).not.toBe("");
    }
  });

  it("use every value in both languages", () => {
    for (const [path, text] of english) {
      const digits = (one: string | undefined) => one?.match(/\d+/g)?.sort();
      expect(digits(german.get(path)), path).toEqual(digits(text));
    }
  });

  it("says du and writes real umlauts in German", () => {
    for (const [path, text] of german) {
      expect(text, path).not.toMatch(/\b(Ihr|Ihre|Ihnen|Ihren)\b/);
      expect(text, path).not.toMatch(/\b(fuer|ueber|koennen|aendern|zurueck|Raeume|waehle)\b/i);
    }
  });

  it("knows singular and plural", () => {
    expect(en.overview.rooms(1)).toBe("1 room");
    expect(en.overview.rooms(2)).toBe("2 rooms");
    expect(de.overview.rooms(1)).toBe("1 Raum");
    expect(en.overview.attention(1)).toBe("1 room needs a look");
    expect(de.overview.attention(1)).toBe("1 Raum braucht Aufmerksamkeit");
    expect(de.overview.attention(5)).toBe("5 Räume brauchen Aufmerksamkeit");
    expect(de.tooManyAttempts(1)).toContain("1 Minute ");
    expect(de.tooManyAttempts(2)).toContain("2 Minuten ");
  });

  it("are used completely: every text appears in the code", () => {
    const folder = new URL("../../src/", import.meta.url).pathname;
    const code = readdirSync(folder, { recursive: true, encoding: "utf8" })
      .filter((name) => /\.tsx?$/.test(name) && !name.startsWith("i18n/"))
      .map((name) => readFileSync(folder + name, "utf8"))
      .join("\n");
    // These groups are read with a key from the data.
    const byKey =
      /^(roomNames|errors|status|statusHelp|issues|fields|forbidden|notFound|room\.signals|mould\.levels|users\.role|audit\.(actions|details)|tickets\.(states|empty|status|priority|entries)\.|chart\.ranges|account\.(languages|appearances))/;
    const unused = [...english.keys()]
      .map((path) => path.replace(/\(.*/, ""))
      .filter((path) => !byKey.test(path) && !new RegExp(`\\bt\\.${path}\\b`).test(code));
    expect(unused).toEqual([]);
  });
});
