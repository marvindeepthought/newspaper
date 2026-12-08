import preact from "@preact/preset-vite";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [preact()],
  test: {
    dir: "..",
    include: ["app/tests/unit/**/*.test.{ts,tsx}", "tests/acceptance/app/**/*.test.{ts,tsx}"],
    exclude: ["**/node_modules/**"],
  },
});
