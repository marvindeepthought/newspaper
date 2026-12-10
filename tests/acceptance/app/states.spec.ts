// PRD section 12 criteria 15, 16, 29 and 34: the Delayed, Offline and Error
// states (issue T2b). Black-box through the contract in app/tests/README.md.
// Synthetic fixtures only; fixed clock in IST; no sleeps (the page clock drives
// the 5-minute retry).
import { expect, test, type Page } from "@playwright/test";
import {
  clearForcedError,
  forceRenderError,
  makeEdition,
  pullDown,
  readEvents,
  serveEditions,
  setClock,
  type EditionResponse,
} from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";

const TODAY = "2026-12-11";
const YESTERDAY = "2026-12-10";
const AT_0730 = `${TODAY}T07:30:00+05:30`;

const DELAYED_TEXT = "Edition delayed. Checking again in a few minutes.";
const OFFLINE_TEXT = "You're offline. Today's edition will load when you're back online.";
const ERROR_TEXT = "Something went wrong. Pull down to retry.";

const state = (page: Page) => page.getByTestId("edition-state");
const deck = (page: Page) => page.getByTestId("screen-deck");
const card = (page: Page) => page.getByTestId("card");

async function expectDeckLoaded(page: Page, date: string, count: number) {
  await expect(card(page)).toBeVisible();
  await expect(card(page)).toHaveAttribute("data-position", "1");
  await expect(deck(page)).toHaveAttribute("data-edition-date", date);
  await expect(page.getByTestId("progress")).toHaveText(`1 of ${count}`);
}

test("criterion_15 today's file 404 and yesterday's exists: Delayed text, no card from yesterday, a retry is scheduled", async ({
  page,
}) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  const requested = await serveEditions(page, {
    [YESTERDAY]: makeEdition({ date: YESTERDAY, count: 6 }),
    [TODAY]: 404,
  });
  await page.goto("/");

  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(state(page)).toHaveText(DELAYED_TEXT);
  await expect(card(page)).toHaveCount(0);
  expect(requested).not.toContain(YESTERDAY);

  // A retry is scheduled: five minutes on the page clock asks for today's file again.
  const before = requested.filter((d) => d === TODAY).length;
  expect(before).toBeGreaterThanOrEqual(1);
  await page.clock.runFor("05:00");
  await expect.poll(() => requested.filter((d) => d === TODAY).length).toBeGreaterThan(before);

  await expect(state(page)).toHaveText(DELAYED_TEXT);
  await expect(card(page)).toHaveCount(0);
  expect(requested).not.toContain(YESTERDAY);
});

test("criterion_16 today's edition loaded, then offline and reload: the edition shows from cache", async ({
  page,
  context,
}) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count: 6 }) });
  await page.goto("/");
  await expectDeckLoaded(page, TODAY, 6);
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));

  await context.setOffline(true);
  await page.reload();

  await expectDeckLoaded(page, TODAY, 6);
  await expect(state(page)).toHaveCount(0);
  const loaded = (await readEvents(page)).filter((e) => e.name === "edition_loaded");
  expect(loaded.at(-1)?.fields).toMatchObject({ edition_date: TODAY, from_cache: true });
});

test("criterion_16 fresh install offline: the Offline text", async ({ page, context }) => {
  markPending(test.info().title);
  // A fresh install that has never loaded today's edition: the shell is
  // installed before 7 AM (nothing is fetched then), the phone goes offline,
  // and the app is opened again at 07:30 IST.
  await setClock(page, `${TODAY}T06:50:00+05:30`);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count: 6 }) });
  await page.goto("/");
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  await context.setOffline(true);
  await page.clock.fastForward("40:00");
  await page.reload();

  await expect(state(page)).toHaveAttribute("data-state", "offline");
  await expect(state(page)).toHaveText(OFFLINE_TEXT);
  await expect(card(page)).toHaveCount(0);
});

test("criterion_29 Delayed, then the file appears and the timer retries: the deck loads and edition_retry logs loaded", async ({
  page,
}) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  let published = false;
  const edition = makeEdition({ date: TODAY, count: 6 });
  await serveEditions(page, (date): EditionResponse => (date === TODAY && published ? edition : 404));
  await page.goto("/");
  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(state(page)).toHaveText(DELAYED_TEXT);

  published = true;
  await page.clock.runFor("05:00");

  await expectDeckLoaded(page, TODAY, 6);
  await expect(state(page)).toHaveCount(0);
  // The timer's retry fetch and its event write are async: wait for the row.
  await expect
    .poll(async () => (await readEvents(page)).filter((e) => e.name === "edition_retry").at(-1)?.fields)
    .toMatchObject({ trigger: "timer", result: "loaded" });
});

test("criterion_29 an unreadable edition file: the Delayed text, not a crash", async ({ page }) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  await serveEditions(page, {
    [YESTERDAY]: makeEdition({ date: YESTERDAY, count: 6 }),
    [TODAY]: "broken",
  });
  await page.goto("/");

  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(state(page)).toHaveText(DELAYED_TEXT);
  await expect(card(page)).toHaveCount(0);

  // Still Delayed (not the Error state) after the timer retries the same broken file.
  await page.clock.runFor("05:00");
  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(state(page)).toHaveText(DELAYED_TEXT);
  // The timer's retry fetch and its event write are async: wait for the row.
  await expect
    .poll(async () => (await readEvents(page)).filter((e) => e.name === "edition_retry").at(-1)?.fields)
    .toMatchObject({ trigger: "timer", result: "invalid" });
});

test("criterion_29 an edition that parses but fails the schema: the Delayed text, not a crash", async ({ page }) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  const invalid = { ...makeEdition({ date: TODAY, count: 6 }), schema_version: 2 } as unknown as EditionResponse;
  await serveEditions(page, { [TODAY]: invalid });
  await page.goto("/");

  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(state(page)).toHaveText(DELAYED_TEXT);
  await expect(card(page)).toHaveCount(0);
});

test("criterion_34 a forced render error: the Error text; pulling down retries", async ({ page }) => {
  markPending(test.info().title);
  await setClock(page, AT_0730);
  await serveEditions(page, { [TODAY]: makeEdition({ date: TODAY, count: 6 }) });
  await forceRenderError(page);
  await page.goto("/");

  await expect(state(page)).toHaveAttribute("data-state", "error");
  await expect(state(page)).toHaveText(ERROR_TEXT);
  await expect(card(page)).toHaveCount(0);

  await clearForcedError(page);
  await pullDown(page);

  await expectDeckLoaded(page, TODAY, 6);
  await expect(state(page)).toHaveCount(0);
});
