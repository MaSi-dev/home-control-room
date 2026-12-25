import { fileURLToPath } from "node:url";
import { LOGINS } from "./api.ts";
import { AppServer } from "./server.ts";

/** `npm run preview`: the production build with invented data and the real security policy. */
const server = new AppServer(fileURLToPath(new URL("../dist", import.meta.url)));
await server.start(Number(process.env.PORT ?? 4173));
console.log(`${server.url}\n`);
for (const login of Object.values(LOGINS)) console.log(`${login.username}  ${login.password}`);
