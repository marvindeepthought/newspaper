// PRD section 12 criteria 14, 26, 27 and 28: the edition window, the IST date
// and the version kept for the day (issue T2b). Black-box through the contract
// in app/tests/README.md. Synthetic fixtures only; fixed page clock; no sleeps.
import { expect, test, type Page } from "@playwright/test";
import {
  makeEdition,
  readEvents,
  serveEditions,
  setClock,
  setVisibility,
  swipe,
  type EditionResponse,
} from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";

const TODAY = "2026-12-11";
const YESTERDAY = "2026-12-10";
const TOMORROW = "2026-12-12";

const BEFORE_7_TEXT = "Next edition at 7 AM.";

const state = (page: Page) => page.getByTestId("edition-state");
const deck = (page: Page) => page.getByTestId("screen-deck");
const card = (page: Page) => page.getByTestId("card");
const progress = (page: Page) => page.getByTestId("progress");

async function advanceTo(page: Page, position: number) {
  for (let p = 2; p <= position; p++) {
    await swipe(page, "left");
    await expect(card(page)).toHaveAttribute("data-position", String(p));
  }
}

test("criterion_14 clock at 06:30 IST: the Before 7 AM text and no card from the previous date", async ({ page }) => {
  markPending(test.info().title);
  await setClock(page, `${TODAY}T06:30:00+05:30`);
  const requested = await serveEditions(page, {
    [YESTERDAY]: makeEdition({ date: YESTERDAY, count: 6 }),
    [TODAY]: makeEdition({ date: TODAY, count: 6 }),
  });
  await page.goto("/");

  await expect(state(page)).toHaveAttribute("data-state", "before_7");
  await expect(state(page)).toHaveText(BEFORE_7_TEXT);
  await expect(card(page)).toHaveCount(0);
  // 00:00 to 06:59 IST fetches nothing.
  expect(requested).toEqual([]);
});

test("criterion_14 yesterday's edition read last night, reopened at 06:30 IST: the Before 7 AM text and no card from it", async ({
  page,
}) => {
  markPending(test.info().title);
  await setClock(page, `${YESTERDAY}T22:00:00+05:30`);
  await serveEditions(page, { [YESTERDAY]: makeEdition({ date: YESTERDAY, count: 6 }) });
  await page.goto("/");
  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-date", YESTERDAY);

  // Next morning, 06:30 IST: reopen in the same install.
  await page.clock.setSystemTime(new Date(`${TODAY}T06:30:00+05:30`));
  await page.reload();

  await expect(state(page)).toHaveAttribute("data-state", "before_7");
  await expect(state(page)).toHaveText(BEFORE_7_TEXT);
  await expect(card(page)).toHaveCount(0);
});

test("criterion_26 version 1 loaded at 7:30 AM, version 2 published at 8:00, app reopened: still version 1 on the same card", async ({
  page,
}) => {
  markPending(test.info().title);
  await setClock(page, `${TODAY}T07:30:00+05:30`);
  let current: EditionResponse = makeEdition({ date: TODAY, count: 6, version: 1 });
  await serveEditions(page, (date) => (date === TODAY ? current : 404));
  await page.goto("/");
  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-version", "1");
  await advanceTo(page, 3);

  // Version 2 (a different story count) is published at 8:00; the app is reopened after it.
  current = makeEdition({ date: TODAY, count: 8, version: 2, publishedAt: `${TODAY}T08:00:00+05:30` });
  await page.clock.fastForward("31:00");
  await page.reload();

  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-date", TODAY);
  await expect(deck(page)).toHaveAttribute("data-edition-version", "1");
  await expect(card(page)).toHaveAttribute("data-position", "3");
  await expect(progress(page)).toHaveText("3 of 6");
});

test("criterion_26 a fresh install at 8:05 gets version 2", async ({ page }) => {
  markPending(test.info().title);
  await setClock(page, `${TODAY}T08:05:00+05:30`);
  await serveEditions(page, {
    [TODAY]: makeEdition({ date: TODAY, count: 8, version: 2, publishedAt: `${TODAY}T08:00:00+05:30` }),
  });
  await page.goto("/");

  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-date", TODAY);
  await expect(deck(page)).toHaveAttribute("data-edition-version", "2");
  await expect(progress(page)).toHaveText("1 of 8");
});

test("criterion_27 reading at 23:59 IST, clock rolls to 00:01: the deck stays and events carry the earlier edition date; background and return: the Before 7 AM text", async ({
  page,
}) => {
  markPending(test.info().title);
  await setClock(page, `${TODAY}T23:59:00+05:30`);
  await serveEditions(page, {
    [TODAY]: makeEdition({ date: TODAY, count: 6 }),
    [TOMORROW]: makeEdition({ date: TOMORROW, count: 6 }),
  });
  await page.goto("/");
  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-date", TODAY);

  // Roll past midnight IST while the deck is open.
  await page.clock.fastForward("02:00");
  const midnight = new Date(`${TOMORROW}T00:00:00+05:30`).getTime();
  expect(await page.evaluate(() => Date.now())).toBeGreaterThanOrEqual(midnight);

  await expect(card(page)).toBeVisible();
  await expect(deck(page)).toHaveAttribute("data-edition-date", TODAY);
  await expect(state(page)).toHaveCount(0);
  await swipe(page, "left");
  await expect(card(page)).toHaveAttribute("data-position", "2");

  const afterMidnight = (await readEvents(page)).filter((e) => (e.ts as number) >= midnight);
  expect(afterMidnight.map((e) => e.name)).toContain("card_advance");
  for (const e of afterMidnight) expect(e.edition_date, `event ${String(e.name)}`).toBe(TODAY);

  // Background and return: the edition window is re-checked.
  await setVisibility(page, "hidden");
  await setVisibility(page, "visible");

  await expect(state(page)).toHaveAttribute("data-state", "before_7");
  await expect(state(page)).toHaveText(BEFORE_7_TEXT);
  await expect(card(page)).toHaveCount(0);
});

test.describe("phone set to UTC-5", () => {
  test.use({ timezoneId: "Etc/GMT+5" });

  test("criterion_28 phone at UTC-5, 21:00 local (07:30 IST the next day): today's IST edition shows", async ({ page }) => {
    markPending(test.info().title);
    // 21:00 on 10 Dec at UTC-5 is 02:00 UTC on 11 Dec, which is 07:30 IST on 11 Dec.
    await setClock(page, `${YESTERDAY}T21:00:00-05:00`);
    const requested = await serveEditions(page, {
      [YESTERDAY]: makeEdition({ date: YESTERDAY, count: 5 }),
      [TODAY]: makeEdition({ date: TODAY, count: 6 }),
    });
    await page.goto("/");

    // The device zone really is UTC-5 here, so the app must not use it.
    expect(await page.evaluate(() => new Date().getTimezoneOffset())).toBe(300);
    await expect(card(page)).toBeVisible();
    await expect(deck(page)).toHaveAttribute("data-edition-date", TODAY);
    await expect(progress(page)).toHaveText("1 of 6");
    expect(requested).toContain(TODAY);
    expect(requested).not.toContain(YESTERDAY);
  });
});
