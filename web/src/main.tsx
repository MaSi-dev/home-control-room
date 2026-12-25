import { render } from "preact";
import { App } from "./app.tsx";
import { startRouter } from "./lib/router.ts";
import { loadSettings } from "./lib/settings.ts";
import { startServiceWorker } from "./lib/update.ts";
import { startSession } from "./state/session.ts";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/controls.css";
import "./styles/rooms.css";
import "./styles/chart.css";
import "./styles/admin.css";
import "./styles/tickets.css";

loadSettings();
startRouter();
render(<App />, document.getElementById("app") as HTMLElement);
startSession();
// Only in the build: in development it would hide changes of the code.
if (import.meta.env.PROD) startServiceWorker();
