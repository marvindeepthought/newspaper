// Issue A7 (event completeness): the PRD 8.1 events whose moment app/README.md
// "Event timing (A7)" pins down. Black-box: helpers and the test contract only.
import { expect, test, type Page } from "@playwright/test";
import { setVisibility, swipe } from "../helpers";
import { expectContext, expectOnce, openDeck, rows, snapshot } from "../../../tests/acceptance/app/t2c-support";

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const screenIs = (screen: string) => (r: { fields: Record<string, unknown> }) => r.fields.screen === screen;

/** Seconds in a screen_view row, checked to lie in [min, min + slack]. */
function expectSeconds(row: { fields: Record<string, unknown> }, min: number, slack = 10): void {
  const s = row.fields.seconds as number;
  expect(Number.isInteger(s), "seconds is a whole number").toBe(true);
  expect(s).toBeGreaterThanOrEqual(min);
  expect(s).toBeLessThanOrEqual(min + slack);
}

test("A7 leaving the deck for Saved stores one screen_view deck with its seconds; Back stores one screen_view saved", async ({ page }) => {
  await openDeck(page);
  await page.clock.runFor(30_000);
  let before = await snapshot(page);
  await button(page, "Saved").click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "deck" }, screenIs("deck")), 30);

  await page.clock.runFor(20_000);
  before = await snapshot(page);
  await button(page, "Back").click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "saved" }), 20);
  const views = (await rows(page)).filter((r) => r.name === "screen_view" && !before.has(r.event_id));
  expect(views, "coming back into view logs nothing for the deck").toHaveLength(1);
  expectContext(await rows(page), { standalone: true });
});

test("A7 leaving the deck for Stats stores one screen_view deck; Back stores one screen_view stats", async ({ page }) => {
  await openDeck(page);
  await page.clock.runFor(15_000);
  let before = await snapshot(page);
  await button(page, "Stats").click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "deck" }, screenIs("deck")), 15);

  await page.clock.runFor(40_000);
  before = await snapshot(page);
  await button(page, "Back").click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "stats" }), 40);
  expectContext(await rows(page), { standalone: true });
});

test("A7 going to the background on the deck stores screen_view deck before app_background, and time away is not counted", async ({ page }) => {
  await openDeck(page);
  await page.clock.runFor(20_000);
  let before = await snapshot(page);
  await setVisibility(page, "hidden");
  const view = await expectOnce(page, before, "screen_view", { screen: "deck" });
  const bg = await expectOnce(page, before, "app_background");
  expectSeconds(view, 20);
  expect(view.ts).toBeLessThanOrEqual(bg.ts);

  await page.clock.runFor(5 * 60_000);
  await setVisibility(page, "visible");
  await page.clock.runFor(10_000);
  before = await snapshot(page);
  await button(page, "Stats").click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "deck" }, screenIs("deck")), 10);
  expectContext(await rows(page), { standalone: true });
});

test("A7 going to the background on Saved stores screen_view saved; Back after the return counts only the time since", async ({ page }) => {
  await openDeck(page);
  await button(page, "Saved").click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();
  await page.clock.runFor(25_000);
  let before = await snapshot(page);
  await setVisibility(page, "hidden");
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "saved" }), 25);
  await expectOnce(page, before, "app_background");

  await page.clock.runFor(10 * 60_000);
  await setVisibility(page, "visible");
  await page.clock.runFor(5_000);
  before = await snapshot(page);
  await button(page, "Back").click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  expectSeconds(await expectOnce(page, before, "screen_view", { screen: "saved" }, screenIs("saved")), 5);
  expectContext(await rows(page), { standalone: true });
});

test("A7 card_advance dwell_ms leaves out the time spent on Saved", async ({ page }) => {
  await openDeck(page);
  await page.clock.runFor(5_000);
  await button(page, "Saved").click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();
  await page.clock.runFor(60_000);
  await button(page, "Back").click();
  await expect(page.getByTestId("card")).toBeVisible();
  const before = await snapshot(page);
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "2");
  const row = await expectOnce(page, before, "card_advance", { from_position: 1 });
  expect(row.fields.dwell_ms as number).toBeGreaterThanOrEqual(5_000);
  expect(row.fields.dwell_ms as number).toBeLessThan(15_000);
  expectContext(await rows(page), { standalone: true });
});

test("A7 card_advance dwell_ms leaves out the time in the background", async ({ page }) => {
  await openDeck(page);
  await page.clock.runFor(3_000);
  await setVisibility(page, "hidden");
  await page.clock.runFor(10 * 60_000);
  await setVisibility(page, "visible");
  await page.clock.runFor(2_000);
  const before = await snapshot(page);
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "2");
  const row = await expectOnce(page, before, "card_advance", { from_position: 1 });
  expect(row.fields.dwell_ms as number).toBeGreaterThanOrEqual(5_000);
  expect(row.fields.dwell_ms as number).toBeLessThan(15_000);
  expectContext(await rows(page), { standalone: true });
});

test("A7 an uncaught error stores one client_error where window", async ({ page }) => {
  await openDeck(page);
  const before = await snapshot(page);
  // A microtask, not a timer: the installed page clock catches errors thrown in its timers.
  await page.evaluate(() => {
    queueMicrotask(() => {
      throw new Error("a7 uncaught");
    });
  });
  const row = await expectOnce(page, before, "client_error", { where: "window" });
  expect(row.fields.message as string).toContain("a7 uncaught");
  expectContext(await rows(page), { standalone: true });
});

test("A7 an unhandled promise rejection stores one client_error where promise", async ({ page }) => {
  await openDeck(page);
  const before = await snapshot(page);
  await page.evaluate(() => {
    void Promise.reject(new Error("a7 rejected"));
  });
  const row = await expectOnce(page, before, "client_error", { where: "promise" });
  expect(row.fields.message as string).toContain("a7 rejected");
  expectContext(await rows(page), { standalone: true });
});
