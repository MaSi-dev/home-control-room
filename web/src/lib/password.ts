// Someone has to read this password and type it on a phone: no capital letters, and nothing
// that looks like something else (0 and o, 1, i and l).
const ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789";
const GROUPS = 4;
const GROUP_LENGTH = 5;

/** A temporary password like `abcde-fghjk-mnpqr-stuvw`, with 99 random bits. */
export function generatePassword(
  random: (bytes: Uint8Array<ArrayBuffer>) => Uint8Array = (bytes) => crypto.getRandomValues(bytes),
): string {
  // Bytes over this limit are thrown away. Otherwise the first letters would be more likely.
  const limit = 256 - (256 % ALPHABET.length);
  let letters = "";
  while (letters.length < GROUPS * GROUP_LENGTH) {
    for (const byte of random(new Uint8Array(32))) {
      if (byte < limit) letters += ALPHABET[byte % ALPHABET.length];
    }
  }
  return Array.from({ length: GROUPS }, (_, group) =>
    letters.slice(group * GROUP_LENGTH, (group + 1) * GROUP_LENGTH),
  ).join("-");
}
