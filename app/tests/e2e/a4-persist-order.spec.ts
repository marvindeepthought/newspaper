// A4: the persistence request is logged after app_open, so a fast persist()
// answer can never make the first open look like a repeat (first_run false).
import { expect, test } from "@playwright/test";
import { makeEdition, readEvents, serveEditions, setClock, setStandalone } from "../helpers";

const DATE = "2026-12-11";

test("first run: app_open has first_run true even when persist() answers at once", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "storage", {
      configurable: true,
      value: { persist: () => Promise.resolve(true), persisted: () => Promise.resolve(false) },
    });
  });
  await setStandalone(page, true);
  await setClock(page, `${DATE}T07:30:00+05:30`);
  await serveEditions(page, { [DATE]: makeEdition({ date: DATE, count: 3 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
  await expect.poll(async () => (await readEvents(page)).some((e) => e.name === "storage_persist")).toBe(true);

  const open = (await readEvents(page)).find((e) => e.name === "app_open") as { fields?: { first_run?: boolean } } | undefined;
  expect(open?.fields?.first_run).toBe(true);
});
