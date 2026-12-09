// PRD criterion 21 (issue T2c): a fixture of 3 finished, 2 opened and 2 missed
// mornings -> the stats screen shows 5 opened, 3 finished and the right median.
// End to end per the 2026-12-09 Locked reading (docs/decisions.md): seeds the
// shared fixture (app/tests/fixtures/stats/) through seedEvents, opens the app
// on `now` from expected.json and reads the Stats screen. Black-box through
// app/tests/README.md; never imports app code.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, seedEvents, serveEditions, setClock, setStandalone } from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";
import type { Row } from "./t2c-support";

test.beforeEach(() => markPending(test.info().title));

interface Expected {
  today: string;
  now: string;
  stats: {
    opened_mornings: number;
    finished_editions: number;
    median_minutes: number | null;
    dots: { date: string; state: string }[];
    earliest_event_date: string;
    last_export_date: string | null;
  };
}

function load(): { seeded: Row[]; expected: Expected } {
  const FIXTURES = join(dirname(test.info().file), "../../../app/tests/fixtures/stats");
  const seeded = readFileSync(join(FIXTURES, "events.jsonl"), "utf8")
    .split("\n")
    .filter((l) => l.trim() !== "")
    .map((l) => JSON.parse(l) as Row);
  const expected = JSON.parse(readFileSync(join(FIXTURES, "expected.json"), "utf8")) as Expected;
  return { seeded, expected };
}

/**
 * Seeds the fixture, opens the app at the fixture's `now` (22:00 IST on its last
 * day, a finished morning, so reopening adds no new first card or end card) and
 * goes to Stats.
 */
async function openStats(page: Page): Promise<Expected> {
  const { seeded, expected } = load();
  await seedEvents(page, seeded);
  await setStandalone(page, true);
  await setClock(page, expected.now);
  await serveEditions(page, { [expected.today]: makeEdition({ date: expected.today, count: 6 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
  await page.getByRole("button", { name: "Stats", exact: true }).click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  return expected;
}

test("criterion_21 the shared fixture shows 5 opened, 3 finished and a median of 8 minutes", async ({ page }) => {
  const want = (await openStats(page)).stats;
  expect(want.opened_mornings).toBe(5);
  expect(want.finished_editions).toBe(3);
  expect(want.median_minutes).toBe(8);

  await expect(page.getByTestId("stats-empty")).toHaveCount(0);
  await expect(page.getByTestId("stats-opened")).toHaveText(String(want.opened_mornings));
  await expect(page.getByTestId("stats-finished")).toHaveText(String(want.finished_editions));
  // Contract: a number of minutes, one decimal at most ("8" or "8.0").
  const median = page.getByTestId("stats-median");
  await expect(median).toHaveText(/^\d+(\.\d)?$/);
  expect(Number(await median.textContent())).toBe(want.median_minutes);
});

test("criterion_21 the shared fixture shows 21 dots from the first edition with the right states", async ({ page }) => {
  const want = (await openStats(page)).stats;
  const dots = page.getByTestId("stats-dots").getByTestId("stats-dot");
  await expect(dots).toHaveCount(21);
  const got = await dots.evaluateAll((els) =>
    els.map((e) => ({ date: e.getAttribute("data-date"), state: e.getAttribute("data-state") })),
  );
  expect(got).toEqual(want.dots);
});

test("criterion_21 the shared fixture shows the earliest stored event and the last export dates", async ({ page }) => {
  const want = (await openStats(page)).stats;
  await expect(page.getByTestId("stats-earliest-event")).toHaveText(want.earliest_event_date);
  await expect(page.getByTestId("stats-last-export")).toHaveText(want.last_export_date ?? "Never");
});
