import { render } from "preact";
import { App } from "./app.tsx";
import "../../src/styles/controls.css";
import "../../src/styles/chart.css";
import "./base.css";
import "./home.css";
import "./pages.css";
import "./demo-bar.css";

render(<App />, document.getElementById("app") as HTMLElement);
