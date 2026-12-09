import js from "@eslint/js";
import tseslint from "typescript-eslint";
import eventsAppendOnly from "./eslint-rules/events-append-only.js";

export default tseslint.config(
  { ignores: ["dist", "dev-dist", "node_modules", "playwright-report", "test-results"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["scripts/**/*.mjs"],
    languageOptions: { globals: { process: "readonly", console: "readonly", URL: "readonly" } },
  },
  // TDD section 5: the events store is append-only.
  {
    files: ["src/**/*.{ts,tsx}"],
    plugins: { newspaper: { rules: { "events-append-only": eventsAppendOnly } } },
    rules: { "newspaper/events-append-only": "error" },
  },
);
