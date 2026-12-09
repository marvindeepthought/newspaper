import preact from "@preact/preset-vite";
import { readFileSync } from "node:fs";
import { VitePWA } from "vite-plugin-pwa";
import { defineConfig } from "vitest/config";

const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8")) as { version: string };

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(pkg.version) },
  plugins: [
    preact(),
    // TDD section 8: the service worker precaches the app shell only, never editions.
    VitePWA({
      registerType: "autoUpdate",
      injectRegister: false,
      manifest: {
        name: "Newspaper",
        short_name: "Newspaper",
        description: "One finite news edition each morning.",
        start_url: "/",
        display: "standalone",
        background_color: "#ffffff",
        theme_color: "#ffffff",
        icons: [{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }],
      },
      workbox: {
        globPatterns: ["**/*.{js,css,html,svg,webmanifest}"],
        navigateFallback: "/index.html",
        navigateFallbackDenylist: [/^\/editions\//],
        runtimeCaching: [],
      },
    }),
  ],
  test: {
    dir: "..",
    include: ["app/tests/unit/**/*.test.{ts,tsx}", "tests/acceptance/app/**/*.test.{ts,tsx}"],
    exclude: ["**/node_modules/**"],
  },
});
