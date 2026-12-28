import preact from "@preact/preset-vite";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { VitePWA } from "vite-plugin-pwa";
import { defineConfig } from "vitest/config";
import { buildVersion } from "./build-version";

const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8")) as { version: string };

/** The commit being built (A8), so an error on the phone can be tied to a release. */
const readHead = () =>
  execFileSync("git", ["rev-parse", "HEAD"], {
    cwd: fileURLToPath(new URL(".", import.meta.url)),
    encoding: "utf8",
    stdio: ["ignore", "pipe", "ignore"],
  });

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(buildVersion(pkg.version, readHead, process.env)) },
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
        // A new version takes over at once, and the plugin then reloads the open page (issue A9). The
        // plugin sets this itself only when it also injects the registration, which main.tsx does here.
        // No clientsClaim: pages the old worker controls move to the new one anyway, and a first visit
        // has nothing to replace.
        skipWaiting: true,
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
