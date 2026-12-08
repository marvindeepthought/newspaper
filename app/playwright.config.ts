import { defineConfig, devices } from "@playwright/test";

// TDD section 12: WebKit with iPhone emulation. CI installs WebKit; locally,
// PW_BROWSER=chromium runs the same tests on the pre-installed Chromium.
const browser = process.env.PW_BROWSER ?? "webkit";

export default defineConfig({
  testDir: ".",
  testMatch: ["tests/e2e/**/*.spec.ts", "../tests/acceptance/app/**/*.spec.ts"],
  retries: 0,
  use: { baseURL: "http://localhost:4173" },
  projects: [
    {
      name: browser,
      use: browser === "webkit" ? { ...devices["iPhone 15"] } : {
            ...devices["Pixel 7"],
            browserName: "chromium",
            launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {},
          },
    },
  ],
  webServer: { command: "npm run build && npx vite preview --port 4173 --strictPort", port: 4173, reuseExistingServer: false },
});
