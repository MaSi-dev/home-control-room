/** The rules of the API for typed text, with the same codes as in its answers. */
export type FieldCode = "required" | "too_short" | "too_long" | "invalid";

export const LENGTHS = {
  username: { min: 3, max: 32 },
  display_name: { min: 1, max: 60 },
  password: { min: 12, max: 128 },
};

export type FieldKind = keyof typeof LENGTHS;

/** `new_password` follows the rules of `password`. */
export function kindOf(field: string): FieldKind | null {
  if (field.endsWith("password")) return "password";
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
