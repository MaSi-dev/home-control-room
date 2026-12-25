import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import type { Plugin } from "vite";

const SOURCE = fileURLToPath(new URL("../src/sw.js", import.meta.url));

/** The files of public/ that the app needs without a connection. The other icons are for the system. */
const PUBLIC_FILES = ["/icons/icon.svg", "/manifest.webmanifest"];

/** Writes sw.js with the list of the built files and a version made from their content. */
export function serviceWorker(publicFolder: string): Plugin {
  return {
    name: "service-worker",
    apply: "build",
    enforce: "post",
    generateBundle: {
      order: "post",
      async handler(_, bundle) {
        const hash = createHash("sha256");
        const files = ["/"];
        for (const output of Object.values(bundle).sort((a, b) =>
          a.fileName < b.fileName ? -1 : 1,
        )) {
          hash.update(output.fileName);
          hash.update(output.type === "chunk" ? output.code : output.source);
          if (output.fileName !== "index.html") files.push(`/${output.fileName}`);
        }
        for (const file of PUBLIC_FILES) {
          hash.update(await readFile(`${publicFolder}${file}`));
          files.push(file);
        }
        const source = await readFile(SOURCE, "utf8");
        hash.update(source);
        const code = source
          .replace('"__VERSION__"', JSON.stringify(hash.digest("hex").slice(0, 12)))
          .replace('["__FILES__"]', JSON.stringify(files));
        if (code.includes("__")) throw new Error("A placeholder in sw.js was not replaced.");
        this.emitFile({ type: "asset", fileName: "sw.js", source: code });
      },
    },
  };
}
