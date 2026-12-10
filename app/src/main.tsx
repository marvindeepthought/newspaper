import { render } from "preact";
import { registerSW } from "virtual:pwa-register";
import { App } from "./App";
import "./app.css";
import { requestPersistenceOnFirstRun } from "./storage";

registerSW({ immediate: true });
// TDD 5: ask for persistent storage once, on first run, and log the answer.
requestPersistenceOnFirstRun().catch(() => {});
render(<App />, document.getElementById("app")!);
