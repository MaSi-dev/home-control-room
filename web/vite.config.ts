import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import { serviceWorker } from "./build/service-worker.ts";
import { MockApi } from "./mock/api.ts";
import { answerApi } from "./mock/server.ts";

const publicFolder = fileURLToPath(new URL("./public", import.meta.url));

/** `npm run dev` answers /api with the mock. `apply: "serve"` keeps it out of the build. */
function mockApi(): Plugin {
  return {
    name: "mock-api",
    apply: "serve",
    configureServer(server) {
      const api = new MockApi();
      server.middlewares.use((request, response, next) => {
        if (request.url?.startsWith("/api/")) void answerApi(api, request, response);
        else next();
      });
    },
  };
}

/**
 * The browser waits for the script before it draws anything. Otherwise the page could flash in
 * the wrong colours, because the policy forbids a small script inside of the HTML.
 */
function waitForScript(): Plugin {
  return {
    name: "wait-for-script",
    apply: "build",
    enforce: "post",
    transformIndexHtml: (html) => html.replace('<script type="module"', '$& blocking="render"'),
  };
}

export default defineConfig({
  plugins: [mockApi(), waitForScript(), serviceWorker(publicFolder)],
  publicDir: publicFolder,
  server: { host: "localhost" },
  build: {
    target: ["chrome123", "firefox121", "safari17.5"],
    // The policy does not allow scripts and styles in the HTML, and `data:` only for images.
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
  },
});
