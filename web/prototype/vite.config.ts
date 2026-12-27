import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

/** Builds only the prototype. The real app never imports anything from this folder. */
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  build: {
    outDir: fileURLToPath(new URL("../dist/prototype", import.meta.url)),
    emptyOutDir: true,
    target: ["chrome123", "firefox121", "safari17.5"],
    // As in the real app: the security policy forbids scripts and styles in the HTML.
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
  },
});
