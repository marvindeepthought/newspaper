// PRD criterion 36 (issue T2c): a 20-story fixture edition is under 100 KB; the cached
// first card renders within 1 second in a throttled iPhone-size browser [guess]; an
// automated accessibility scan finds no serious issues, and every control has a label.
// Black-box through app/tests/README.md; axe via @axe-core/playwright.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, seedEvents, serveEditions, setClock, setStandalone, swipe, tapCard } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";
import { DATE, openDeck, seedRow } from "./t2c-support";

test.beforeEach(() => markPending(test.info().title));

/** CPU and network throttling where the engine offers it (Chromium's DevTools protocol). WebKit has no throttling API. */
async function throttle(page: Page): Promise<void> {
  if (page.context().browser()?.browserType().name() !== "chromium") return;
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 150,
    downloadThroughput: (1.6 * 1024 * 1024) / 8,
    uploadThroughput: (750 * 1024) / 8,
  });
}

test("criterion_36 a 20-story fixture edition is under 100 KB and the app shows all 20 cards", async ({ page }) => {
  const edition = makeEdition({ date: DATE, count: 20 });
  expect(Buffer.byteLength(JSON.stringify(edition), "utf8")).toBeLessThan(100 * 1024);
  await openDeck(page, { count: 20 });
  await expect(page.getByTestId("progress")).toHaveText("1 of 20");
});

test("criterion_36 the cached first card renders within 1 second of opening, throttled, at iPhone size", async ({ page }) => {
  await openDeck(page, { count: 20 });
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "1");
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  const vp = page.viewportSize();
  expect(vp && vp.width <= 430 && vp.height <= 932, "an iPhone-size viewport").toBe(true);

  await throttle(page);
  const started = Date.now();
  await page.reload({ waitUntil: "commit" });
  await expect(page.getByTestId("card")).toBeVisible({ timeout: 5_000 });
  const elapsed = Date.now() - started;
  await expect(page.getByTestId("screen-deck")).toHaveAttribute("data-edition-date", DATE);
  expect(elapsed, `first cached card after ${elapsed} ms`).toBeLessThan(1_000);
});

/** Axe findings of serious or critical impact, as readable strings. */
async function serious(page: Page, where: string): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${where}: ${v.id} (${v.impact}) on ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

/** Every button, link and other control on the page has a non-empty accessible label. */
async function unlabelled(page: Page, where: string): Promise<string[]> {
  const missing = await page.evaluate(() => {
    const sel = "button, a[href], input, select, textarea, [role=button], [role=link], [role=switch], [role=checkbox], [tabindex]:not([tabindex='-1'])";
    return [...document.querySelectorAll<HTMLElement>(sel)]
      .filter((el) => el.getClientRects().length > 0)
      .filter((el) => {
        const byIds = (el.getAttribute("aria-labelledby") ?? "")
          .split(/\s+/)
          .filter(Boolean)
          .map((id) => document.getElementById(id)?.textContent ?? "")
          .join("");
        const label = el.getAttribute("aria-label") ?? "";
        const text = el.textContent ?? "";
        const alt = [...el.querySelectorAll("img[alt]")].map((i) => i.getAttribute("alt")).join("");
        return `${label}${byIds}${text}${alt}${el.getAttribute("title") ?? ""}`.trim() === "";
      })
      .map((el) => el.outerHTML.slice(0, 120));
  });
  return missing.map((m) => `${where}: unlabelled ${m}`);
}

async function scan(page: Page, where: string, problems: string[]) {
  problems.push(...(await serious(page, where)), ...(await unlabelled(page, where)));
}

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`${colorScheme} mode`, () => {
    test.use({ colorScheme });

    test(`criterion_36 accessibility scan (${colorScheme}): no serious issues and every control labelled on the deck, end card, Saved and Stats`, async ({ page }) => {
      // An export 8 days ago, so the end card carries its export line too.
      await seedEvents(page, [
        seedRow(1, "app_open", "2026-12-03T07:30:00+05:30", { first_run: true, standalone: true }, null),
        seedRow(2, "export", "2026-12-03T08:00:00+05:30", { event_count: 1 }, null),
      ]);
      await openDeck(page, { count: 2, standalone: false });
      const problems: string[] = [];

      await expect(page.getByTestId("install-hint")).toBeVisible();
      await scan(page, "deck with install hint", problems);
      await page.getByRole("button", { name: "Dismiss", exact: true }).click();

      await expect(page.getByRole("button", { name: "Save", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Stats", exact: true })).toBeVisible();
      await expect(page.getByRole("progressbar")).toBeVisible();
      await scan(page, "card front", problems);

      await page.getByRole("button", { name: "Save", exact: true }).click();
      await tapCard(page, "middle");
      await expect(page.getByRole("link", { name: "Read original" })).toBeVisible();
      await scan(page, "card back", problems);

      await swipe(page, "left");
      await swipe(page, "left");
      await expect(page.getByTestId("end-card")).toBeVisible();
      await expect(page.getByTestId("export-reminder")).toBeVisible();
      await scan(page, "end card", problems);

      await page.getByRole("button", { name: "Saved", exact: true }).click();
      await expect(page.getByTestId("saved-item")).toHaveCount(1);
      await page.getByTestId("saved-item").click();
      await expect(page.getByTestId("saved-item-summary")).toBeVisible();
      await scan(page, "saved", problems);
      await page.getByRole("button", { name: "Clear all", exact: true }).click();
      await expect(page.getByRole("alertdialog")).toBeVisible();
      await scan(page, "clear-all dialog", problems);
      await page.getByRole("alertdialog").getByRole("button", { name: "Cancel", exact: true }).click();
      await page.getByRole("button", { name: "Back", exact: true }).click();

      await page.getByRole("button", { name: "Stats", exact: true }).click();
      await expect(page.getByTestId("stats-dots").getByTestId("stats-dot")).toHaveCount(21);
      await expect(page.getByRole("button", { name: "Export", exact: true })).toBeVisible();
      await scan(page, "stats", problems);

      expect(problems).toEqual([]);
    });

    test(`criterion_36 accessibility scan (${colorScheme}): the Before 7 AM and Delayed states have no serious issues`, async ({ page }) => {
      await setStandalone(page, true);
      await setClock(page, `${DATE}T06:30:00+05:30`);
      await serveEditions(page, {});
      await page.goto("/");
      const problems: string[] = [];
      await expect(page.getByTestId("edition-state")).toHaveText("Next edition at 7 AM.");
      await scan(page, "before 7", problems);

      await page.clock.setFixedTime(`${DATE}T07:30:00+05:30`);
      await page.reload();
      await expect(page.getByTestId("edition-state")).toHaveAttribute("data-state", "delayed");
      await scan(page, "delayed", problems);
      expect(problems).toEqual([]);
    });
  });
}
