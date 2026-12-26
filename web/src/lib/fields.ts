import type { HumidityLimits } from "../api/types.ts";

/** The rules of the API for typed text, with the same codes as in its answers. */
export type FieldCode = "required" | "too_short" | "too_long" | "invalid";

export const LENGTHS = {
  username: { min: 3, max: 32 },
  display_name: { min: 1, max: 60 },
  password: { min: 12, max: 128 },
  comment: { min: 1, max: 2000 },
};

export type FieldKind = keyof typeof LENGTHS;

/** `new_password` follows the rules of `password`. A `reason` follows those of a comment. */
export function kindOf(field: string): FieldKind | null {
  if (field.endsWith("password")) return "password";
  if (field === "text" || field === "reason") return "comment";
  return field === "username" || field === "display_name" ? field : null;
}

export function checkField(kind: FieldKind, value: string): FieldCode | null {
  const { min, max } = LENGTHS[kind];
  const length = [...value].length; // counts an emoji as one character, like the server
  if (length === 0) return "required";
  if (length < min) return "too_short";
  if (length > max) return "too_long";
  return kind === "username" && !/^[a-z0-9._-]+$/.test(value) ? "invalid" : null;
}

export const LIMITS = {
  humidity: { min: 30, max: 95 },
  minutes: { min: 5, max: 240 },
};

/** Reads a number as people type it, with a point or a comma. `null` if it is not allowed. */
function numberIn(text: string, { min, max }: { min: number; max: number }, digits: number) {
  const plain = text.trim().replace(",", ".");
  if (!new RegExp(`^\\d+(\\.\\d{1,${digits}})?$`).test(plain)) return null;
  const value = Number(plain);
  return value >= min && value <= max ? value : null;
}

/** The limits of a room as numbers, or `null` where the text is wrong. */
export function readLimits(typed: Record<keyof HumidityLimits, string>) {
  const minutes = numberIn(typed.minutes, LIMITS.minutes, 1);
  return {
    open_above: numberIn(typed.open_above, LIMITS.humidity, 1),
    close_below: numberIn(typed.close_below, LIMITS.humidity, 1),
    minutes: Number.isInteger(minutes) ? minutes : null,
  };
}
