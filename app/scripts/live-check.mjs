// Opens the live app in a real browser (issue O8). Contract: pipeline/README.md, "Morning check (issue O8)".
// The page clock is set to 07:01 IST, because the app shows no card before 07:00.
import { chromium, devices, webkit } from "@playwright/test";

const TRIES = 2;
const CARD_TIMEOUT_MS = 15_000;

const base = process.argv[2];
if (!base) {
  console.error("usage: node scripts/live-check.mjs <base-url>");
  process.exit(2);
}

const useChromium = process.env.PW_BROWSER === "chromium";
const launch = () =>
  useChromium ? chromium.launch({ executablePath: process.env.PW_CHROMIUM_PATH || undefined }) : webkit.launch();

function sevenOhOne() {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
  return new Date(`${today}T07:01:00+05:30`);
}

async function attempt(browser) {
  const context = await browser.newContext({ ...devices["iPhone 15"], timezoneId: "Asia/Kolkata", locale: "en-IN" });
  try {
    const page = await context.newPage();
    await page.clock.install({ time: sevenOhOne() });
    await page.goto(base, { timeout: CARD_TIMEOUT_MS });
    const card = page.locator('[data-testid="card"]').first();
    await card.waitFor({ state: "visible", timeout: CARD_TIMEOUT_MS });
    await card
      .locator('[data-testid="card-headline"]')
      .filter({ hasText: /\S/ })
      .first()
      .waitFor({ state: "visible", timeout: CARD_TIMEOUT_MS });
  } finally {
    await context.close();
  }
}

async function main() {
  let reason = "";
  for (let i = 1; i <= TRIES; i += 1) {
    let browser;
    try {
      browser = await launch();
      await attempt(browser);
      console.log("app-opens");
      return 0;
    } catch (error) {
      reason = String(error instanceof Error ? error.message : error).split("\n")[0].slice(0, 200);
      console.error(`try ${i} of ${TRIES}: ${reason}`);
    } finally {
      await browser?.close();
    }
  }
  console.log(`app-wont-open: ${reason}`);
  return 1;
}

process.exitCode = await main();
