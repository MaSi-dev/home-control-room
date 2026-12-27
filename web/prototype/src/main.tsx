import { render } from "preact";
import { App } from "./app.tsx";
import "./base.css";
import "./demo-bar.css";
import "./house.css";
import "./ridges.css";

render(<App />, document.getElementById("app") as HTMLElement);
