import { readdir, readFile } from "node:fs/promises";
import { gzipSync } from "node:zlib";

/** Prints the size of the build, and fails if the script grows over the limit. */
const LIMIT = 60_000;

const folder = new URL("../dist/assets/", import.meta.url);
let script = 0;
for (const name of await readdir(folder)) {
  const content = await readFile(new URL(name, folder));
  const size = gzipSync(content, { level: 9 }).length;
  if (name.endsWith(".js")) script += size;
  console.log(`${name}  ${content.length} bytes, ${size} bytes with gzip`);
}
if (script > LIMIT) {
  console.error(`The JavaScript has ${script} bytes with gzip. The limit is ${LIMIT}.`);
  process.exit(1);
}
