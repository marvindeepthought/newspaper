import { defineConfig, devices } from "@playwright/test";

// TDD section 12: WebKit with iPhone emulation. CI installs WebKit; locally,
// PW_BROWSER=chromium runs the same tests on the pre-installed Chromium.
const browser = process.env.PW_BROWSER ?? "webkit";

export default defineConfig({
  // Repo root, so the protected acceptance specs in tests/acceptance/app/ run too.
  // They resolve packages through the root node_modules link made by `npm run e2e`.
  testDir: "..",
  testMatch: ["app/tests/e2e/**/*.spec.ts", "tests/acceptance/app/**/*.spec.ts"],
  testIgnore: ["**/node_modules/**"],
  retries: 0,
  forbidOnly: !!process.env.CI,
  // Contract (tests/README.md): IST and en-IN unless a test overrides them with test.use.
  // A pending test must fail, not time out: Playwright counts a timeout as an
  // unexpected result even under test.fail(), so actions give up after 10 s.
  use: { baseURL: "http://localhost:4173", timezoneId: "Asia/Kolkata", locale: "en-IN", actionTimeout: 10_000 },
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
