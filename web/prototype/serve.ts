import { fileURLToPath } from "node:url";
import { build } from "vite";
import { AppServer } from "../mock/server.ts";

/** Builds the prototype and serves it with the security policy of the real app. */
const configFile = fileURLToPath(new URL("./vite.config.ts", import.meta.url));
await build({ configFile, logLevel: "warn" });
const server = new AppServer(fileURLToPath(new URL("../dist/prototype", import.meta.url)));
await server.start(Number(process.env.PORT ?? 4180));
process.stdout.write(`Prototype: ${server.url}\nStop it with Ctrl+C.\n`);
