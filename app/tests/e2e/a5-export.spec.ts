// A5 builder checks beyond the acceptance specs: Export without a share sheet
// downloads the file, and Back from Stats after an export leaves the end card
// without its export line (no reload needed).
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, readEvents, seedEvents, serveEditions, setClock, setStandalone, stubShare, swipe } from "../helpers";

const DATE = "2026-12-11";

function seedRow(n: number, name: string, isoIst: string, fields: Record<string, unknown>) {
  return {
    event_id: `00000000-0000-4000-8000-${n.toString().padStart(12, "0")}`,
    install_id: "7f3c2a10-5b4e-4c6d-9a8b-1e2f3a4b5c6d",
    app_version: "0.0.0",
    edition_date: null,
    device_time: isoIst.replace(/(:\d{2})\+05:30$/, "$1.000+05:30"),
    time_zone: "Asia/Kolkata",
    online: true,
    standalone: true,
    theme: "light",
    name,
    ts: Date.parse(isoIst),
    fields,
  };
}

async function openDeck(page: Page, count: number) {
  await setStandalone(page, true);
  await setClock(page, `${DATE}T07:30:00+05:30`);
  await serveEditions(page, { [DATE]: makeEdition({ date: DATE, count }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

test("A5 Export with no share sheet downloads the JSON Lines file and logs export", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "share", { configurable: true, value: undefined });
  });
  await openDeck(page, 3);
  await page.getByRole("button", { name: "Stats", exact: true }).click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  const stored = (await readEvents(page)).length;
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export", exact: true }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe(`newspaper-events-${DATE}.jsonl`);
  await expect.poll(async () => (await readEvents(page)).filter((r) => r.name === "export").length).toBe(1);
  const exp = (await readEvents(page)).find((r) => r.name === "export") as { fields: { event_count: number } };
  expect(exp.fields.event_count).toBe(stored);
  await expect(page.getByTestId("stats-last-export")).toHaveText(DATE);
});

test("A5 after an export from the end card's line, Back shows the end card without the line", async ({ page }) => {
  await stubShare(page);
  await seedEvents(page, [
    seedRow(1, "app_open", "2026-12-03T07:30:00+05:30", { first_run: true, standalone: true }),
    seedRow(2, "export", "2026-12-03T08:00:00+05:30", { event_count: 1 }),
  ]);
  await openDeck(page, 2);
  await swipe(page, "left");
  await swipe(page, "left");
  await page.getByTestId("export-reminder").click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  await expect(page.getByTestId("screen-deck")).toBeHidden();
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect(page.getByTestId("stats-last-export")).toHaveText(DATE);
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByTestId("end-card")).toBeVisible();
  await expect(page.getByTestId("end-card-count")).toHaveText("2 of 2");
  await expect(page.getByTestId("export-reminder")).toHaveCount(0);
  // A7 also logs screen_view for the deck when the line opens Stats; one for Stats on Back.
  await expect
    .poll(async () => (await readEvents(page)).filter((r) => r.name === "screen_view" && (r.fields as { screen: string }).screen === "stats").length)
    .toBe(1);
});
