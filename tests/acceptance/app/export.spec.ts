// PRD criteria 20 (Export hands the share sheet every stored event) and 32 (the
// export reminder on the end card), issue T2c. Black-box through app/tests/README.md.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { seedEvents, sharedPayloads, stubShare, swipe } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";
import { DATE, expectOnce, openDeck, rows, seedRow, snapshot, type Row } from "./t2c-support";

test.beforeEach(() => markPending(test.info().title));

async function exportFromStats(page: Page) {
  await page.getByRole("button", { name: "Stats", exact: true }).click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  const stored = await rows(page);
  const before = await snapshot(page);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect.poll(async () => (await sharedPayloads(page)).length).toBe(1);
  const [payload] = await sharedPayloads(page);
  return { stored, before, payload };
}

function expectFileHolds(file: { name: string; type: string; text: string }, stored: Row[], date: string) {
  expect(file.name).toBe(`newspaper-events-${date}.jsonl`);
  expect(file.type).toBe("text/plain");
  const lines = file.text.split("\n").filter((l) => l.trim() !== "");
  const parsed = lines.map((l) => JSON.parse(l) as Row);
  expect(parsed).toHaveLength(stored.length);
  // Every stored event, each once, exactly as stored.
  const byId = new Map(parsed.map((r) => [r.event_id, r]));
  expect(byId.size).toBe(parsed.length);
  for (const r of stored) expect(byId.get(r.event_id), `export holds ${r.name} ${r.event_id}`).toEqual(r);
  // Oldest first.
  for (let i = 1; i < parsed.length; i++) expect(parsed[i].ts).toBeGreaterThanOrEqual(parsed[i - 1].ts);
  return parsed;
}

test("criterion_20 Export hands the share sheet one JSON Lines file holding every stored event", async ({ page }) => {
  await stubShare(page);
  await openDeck(page);
  await swipe(page, "left");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => (await rows(page)).some((r) => r.name === "save")).toBe(true);

  const { stored, before, payload } = await exportFromStats(page);
  expect(payload.files).toHaveLength(1);
  const parsed = expectFileHolds(payload.files[0], stored, DATE);
  expect(parsed.map((r) => r.name)).toEqual(expect.arrayContaining(["app_open", "card_shown", "card_advance", "save"]));
  await expectOnce(page, before, "export", { event_count: parsed.length });
});

test("criterion_20 Export includes events stored on earlier days (the shared stats fixture)", async ({ page }) => {
  const fixture = join(dirname(test.info().file), "../../../app/tests/fixtures/stats/events.jsonl");
  const seeded = readFileSync(fixture, "utf8")
    .split("\n")
    .filter(Boolean)
    .map((l) => JSON.parse(l) as Row);
  await stubShare(page);
  await seedEvents(page, seeded);
  // The fixture covers 11 to 17 Dec; open the next morning's edition.
  await openDeck(page, { date: "2026-12-18" });
  const { stored, before, payload } = await exportFromStats(page);
  expect(stored.length).toBeGreaterThan(seeded.length);
  const parsed = expectFileHolds(payload.files[0], stored, "2026-12-18");
  for (const s of seeded) expect(parsed.find((r) => r.event_id === s.event_id), `seeded ${s.event_id}`).toEqual(s);
  await expectOnce(page, before, "export", { event_count: parsed.length });
});

// Criterion 32 seeds an install that last exported on 3 Dec (8 days before DATE).
function exportedOn(day: string) {
  return [
    seedRow(1, "app_open", `${day}T07:30:00+05:30`, { first_run: true, standalone: true }, null),
    seedRow(2, "export", `${day}T08:00:00+05:30`, { event_count: 1 }, null),
  ];
}

async function reachEndCard(page: Page, count: number) {
  for (let i = 0; i < count; i++) await swipe(page, "left");
  await expect(page.getByTestId("end-card")).toBeVisible();
}

test("criterion_32 last export 8 days ago: the end card shows the export line, it opens Stats, and after an export it is gone", async ({ page }) => {
  await stubShare(page);
  await seedEvents(page, exportedOn("2026-12-03"));
  await openDeck(page, { count: 3 });
  await reachEndCard(page, 3);

  const line = page.getByTestId("export-reminder");
  await expect(line).toHaveText("Export your stats (last export 8 days ago)");
  await expect.poll(async () => (await rows(page)).find((r) => r.name === "end_card_shown")?.fields.export_prompt_shown).toBe(true);

  const before = await snapshot(page);
  await line.click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  await expectOnce(page, before, "export_prompt_tap", { days_since_export: 8 });
  await expect(page.getByTestId("stats-last-export")).toHaveText("2026-12-03");

  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect.poll(async () => (await sharedPayloads(page)).length).toBe(1);
  await expect(page.getByTestId("stats-last-export")).toHaveText(DATE);

  // Reopen: the deck returns to card 3; one swipe reaches the end card, now without the line.
  await page.reload();
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "3");
  await reachEndCard(page, 1);
  await expect(page.getByTestId("end-card-count")).toHaveText("3 of 3");
  await expect(line).toHaveCount(0);
});

test("criterion_32 last export 6 days ago: the end card has no export line", async ({ page }) => {
  await seedEvents(page, exportedOn("2026-12-05"));
  await openDeck(page, { count: 3 });
  await reachEndCard(page, 3);
  await expect(page.getByTestId("end-card-count")).toHaveText("3 of 3");
  await expect(page.getByTestId("export-reminder")).toHaveCount(0);
  await expect.poll(async () => (await rows(page)).find((r) => r.name === "end_card_shown")?.fields.export_prompt_shown).toBe(false);
});

test("criterion_32 never exported, earliest event 7 days ago: the line counts from the earliest event", async ({ page }) => {
  await seedEvents(page, [seedRow(1, "app_open", "2026-12-04T07:30:00+05:30", { first_run: true, standalone: true }, null)]);
  await openDeck(page, { count: 3 });
  await reachEndCard(page, 3);
  await expect(page.getByTestId("export-reminder")).toHaveText("Export your stats (last export 7 days ago)");
});
