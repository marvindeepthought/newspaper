// PRD criterion 19 (issue T2c): every action in PRD section 4 stores its event
// once, with every context field from PRD 8.2. Black-box through app/tests/README.md.
import { expect, test } from "@playwright/test";
import {
  forceRenderError,
  makeEdition,
  pullDown,
  serveEditions,
  setClock,
  setStandalone,
  setVisibility,
  stubShare,
  swipe,
  tapCard,
} from "../../../app/tests/helpers";
import { markPending } from "../../../app/tests/pending";
import {
  AT_0730,
  DATE,
  added,
  expectContext,
  expectOnce,
  openDeck,
  rows,
  snapshot,
  storyId,
  stubOutsideLinks,
} from "./t2c-support";

test.beforeEach(() => markPending(test.info().title));

const card = (page: import("@playwright/test").Page) => page.getByTestId("card");

test("criterion_19 first open from the Home Screen stores app_open, edition_load_started, edition_loaded and card_shown once each, with full context", async ({ page }) => {
  const before = new Set<string>();
  await openDeck(page);
  await expectOnce(page, before, "app_open", { first_run: true, standalone: true });
  await expectOnce(page, before, "edition_load_started", { edition_date: DATE });
  await expectOnce(page, before, "edition_loaded", { edition_date: DATE, edition_version: 1, card_count: 6, from_cache: false });
  await expectOnce(page, before, "card_shown", {
    story_id: storyId(1),
    edition_version: 1,
    position: 1,
    score: 10,
    topic: "India",
    is_update: false,
  });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 swipe left and tap right each store one card_advance", async ({ page }) => {
  await openDeck(page);
  let before = await snapshot(page);
  await swipe(page, "left");
  await expect(card(page)).toHaveAttribute("data-position", "2");
  await expectOnce(page, before, "card_advance", { story_id: storyId(1), from_position: 1, method: "swipe", flipped: false });
  await expectOnce(page, before, "card_shown", { story_id: storyId(2), position: 2 });

  before = await snapshot(page);
  await tapCard(page, "right");
  await expect(card(page)).toHaveAttribute("data-position", "3");
  const row = await expectOnce(page, before, "card_advance", { story_id: storyId(2), from_position: 2, method: "tap" });
  expect(typeof row.fields.dwell_ms).toBe("number");
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 swipe right and tap left each store one card_back", async ({ page }) => {
  await openDeck(page);
  await swipe(page, "left");
  await swipe(page, "left");
  await expect(card(page)).toHaveAttribute("data-position", "3");

  let before = await snapshot(page);
  await swipe(page, "right");
  await expect(card(page)).toHaveAttribute("data-position", "2");
  await expectOnce(page, before, "card_back", { story_id: storyId(3), from_position: 3, method: "swipe" });

  before = await snapshot(page);
  await tapCard(page, "left");
  await expect(card(page)).toHaveAttribute("data-position", "1");
  await expectOnce(page, before, "card_back", { story_id: storyId(2), from_position: 2, method: "tap" });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 tapping the middle stores one card_flip per flip", async ({ page }) => {
  await openDeck(page);
  let before = await snapshot(page);
  await tapCard(page, "middle");
  await expect(card(page)).toHaveAttribute("data-side", "back");
  await expectOnce(page, before, "card_flip", { story_id: storyId(1), position: 1, to_side: "back" });

  before = await snapshot(page);
  await tapCard(page, "middle");
  await expect(card(page)).toHaveAttribute("data-side", "front");
  await expectOnce(page, before, "card_flip", { story_id: storyId(1), position: 1, to_side: "front" });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Save then Save again stores one save and one unsave from the card", async ({ page }) => {
  await openDeck(page);
  const save = page.getByRole("button", { name: "Save", exact: true });
  let before = await snapshot(page);
  await save.click();
  await expect(save).toHaveAttribute("aria-pressed", "true");
  await expectOnce(page, before, "save", { story_id: storyId(1), position: 1, from: "card" });

  before = await snapshot(page);
  await save.click();
  await expect(save).toHaveAttribute("aria-pressed", "false");
  await expectOnce(page, before, "unsave", { story_id: storyId(1), position: 1, from: "card" });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Read original on a card stores one read_original from the card", async ({ page }) => {
  await stubOutsideLinks(page);
  await openDeck(page);
  await tapCard(page, "middle");
  const before = await snapshot(page);
  const [opened] = await Promise.all([
    page.context().waitForEvent("page"),
    page.getByRole("link", { name: "Read original" }).click(),
  ]);
  await opened.close();
  await expectOnce(page, before, "read_original", { story_id: storyId(1), position: 1, source: "Source 1", from: "card" });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 the end card stores one end_card_shown", async ({ page }) => {
  await openDeck(page, { count: 3 });
  for (let i = 0; i < 3; i++) await swipe(page, "left");
  await expect(page.getByTestId("end-card")).toBeVisible();
  await expectOnce(page, new Set(), "end_card_shown", { edition_date: DATE, cards_seen: 3, export_prompt_shown: false });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 reopening the same day stores app_open then card_shown for the last card", async ({ page }) => {
  await openDeck(page);
  await swipe(page, "left");
  await expect(card(page)).toHaveAttribute("data-position", "2");
  await expect.poll(async () => (await rows(page)).filter((r) => r.name === "card_shown").length).toBe(2);

  const before = await snapshot(page);
  await page.reload();
  await expect(card(page)).toHaveAttribute("data-position", "2");
  const open = await expectOnce(page, before, "app_open", { first_run: false, standalone: true });
  const shown = await expectOnce(page, before, "card_shown", { story_id: storyId(2), position: 2 });
  expect(open.ts).toBeLessThanOrEqual(shown.ts);
  await expectOnce(page, before, "edition_loaded", { from_cache: true });
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Before 7 AM stores one edition_state_shown before_7 with no edition date", async ({ page }) => {
  await setStandalone(page, true);
  await setClock(page, `${DATE}T06:30:00+05:30`);
  await serveEditions(page, {});
  await page.goto("/");
  await expect(page.getByTestId("edition-state")).toHaveAttribute("data-state", "before_7");
  const row = await expectOnce(page, new Set(), "edition_state_shown", { state: "before_7", retry_count: 0 });
  expect(row.edition_date).toBeNull();
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Delayed stores edition_state_shown, then one edition_retry per pull, return and timer, and app_background", async ({ page }) => {
  await setStandalone(page, true);
  await setClock(page, AT_0730);
  await serveEditions(page, {});
  await page.goto("/");
  const state = page.getByTestId("edition-state");
  await expect(state).toHaveAttribute("data-state", "delayed");
  await expectOnce(page, new Set(), "edition_state_shown", { state: "delayed", retry_count: 0 });

  let before = await snapshot(page);
  await pullDown(page);
  await expectOnce(page, before, "edition_retry", { trigger: "pull", result: "still_missing" });

  before = await snapshot(page);
  await setVisibility(page, "hidden");
  const bg = await expectOnce(page, before, "app_background");
  expect(typeof bg.fields.foreground_seconds).toBe("number");

  before = await snapshot(page);
  await setVisibility(page, "visible");
  await expectOnce(page, before, "edition_retry", { trigger: "return", result: "still_missing" });

  before = await snapshot(page);
  await page.clock.runFor("05:00");
  await expectOnce(page, before, "edition_retry", { trigger: "timer", result: "still_missing" });
  await expect(state).toHaveAttribute("data-state", "delayed");
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Offline with no edition stores edition_state_shown offline with online false", async ({ page, context }) => {
  await setStandalone(page, true);
  await setClock(page, `${DATE}T06:30:00+05:30`);
  await serveEditions(page, {});
  await page.goto("/");
  await expect(page.getByTestId("edition-state")).toHaveAttribute("data-state", "before_7");
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  const before = await snapshot(page);
  await context.setOffline(true);
  // Fail the edition fetch too, so the test does not rest on how the browser emulates offline.
  await page.route("**/editions/**", (route) => route.abort("internetdisconnected"));
  await page.clock.setFixedTime(AT_0730);
  await page.reload();
  await expect(page.getByTestId("edition-state")).toHaveAttribute("data-state", "offline");
  const row = await expectOnce(page, before, "edition_state_shown", { state: "offline" });
  expect(row.online).toBe(false);
  expectContext(await rows(page), { standalone: true, online: (r) => before.has(r.event_id) });
});

test("criterion_19 a render error stores one client_error", async ({ page }) => {
  await forceRenderError(page);
  await setStandalone(page, true);
  await setClock(page, AT_0730);
  await serveEditions(page, { [DATE]: makeEdition({ date: DATE, count: 6 }) });
  await page.goto("/");
  await expect(page.getByTestId("edition-state")).toHaveAttribute("data-state", "error");
  const row = await expectOnce(page, new Set(), "client_error");
  expect(typeof row.fields.where).toBe("string");
  expect(typeof row.fields.message).toBe("string");
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 the install hint stores one install_hint_shown and, on Dismiss, one install_hint_dismissed", async ({ page }) => {
  await openDeck(page, { standalone: false });
  await expect(page.getByTestId("install-hint")).toBeVisible();
  await expectOnce(page, new Set(), "install_hint_shown");
  const before = await snapshot(page);
  await page.getByRole("button", { name: "Dismiss", exact: true }).click();
  await expect(page.getByTestId("install-hint")).toBeHidden();
  await expectOnce(page, before, "install_hint_dismissed");
  expectContext(await rows(page), { standalone: false });
});

test("criterion_19 Saved actions store screen_view, saved_open, unsave, save from undo and saved_clear_all once each", async ({ page }) => {
  await openDeck(page);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toHaveAttribute("aria-pressed", "true");

  const visit = await snapshot(page);
  await page.getByRole("button", { name: "Saved", exact: true }).click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();

  let before = await snapshot(page);
  await page.getByTestId("saved-item").first().click();
  await expect(page.getByTestId("saved-item-summary")).toBeVisible();
  await expectOnce(page, before, "saved_open", { story_id: storyId(1) });

  before = await snapshot(page);
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expectOnce(page, before, "unsave", { story_id: storyId(1), from: "saved_list" });

  before = await snapshot(page);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByTestId("saved-item")).toHaveCount(1);
  await expectOnce(page, before, "save", { story_id: storyId(1), from: "undo" });

  before = await snapshot(page);
  await page.getByRole("button", { name: "Clear all", exact: true }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Clear all", exact: true }).click();
  await expect(page.getByTestId("saved-empty")).toBeVisible();
  await expectOnce(page, before, "saved_clear_all", { count: 1 });

  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  await expectOnce(page, visit, "screen_view", { screen: "saved" }, (r) => r.fields.screen === "saved");
  expectContext(await rows(page), { standalone: true });
});

test("criterion_19 Stats actions store one screen_view and, on Export, one export", async ({ page }) => {
  await stubShare(page);
  await openDeck(page);
  const visit = await snapshot(page);
  await page.getByRole("button", { name: "Stats", exact: true }).click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();

  const before = await snapshot(page);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  const exp = await expectOnce(page, before, "export");
  expect(exp.fields.event_count).toBe(before.size);

  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByTestId("screen-deck")).toBeVisible();
  await expectOnce(page, visit, "screen_view", { screen: "stats" }, (r) => r.fields.screen === "stats");
  expectContext(await rows(page), { standalone: true });
});

test.describe("dark mode", () => {
  test.use({ colorScheme: "dark" });

  test("criterion_19 in dark mode every stored event carries theme dark", async ({ page }) => {
    await openDeck(page);
    await swipe(page, "left");
    await expect(card(page)).toHaveAttribute("data-position", "2");
    await expectOnce(page, new Set(), "card_advance");
    expectContext(await rows(page), { standalone: true, theme: "dark" });
  });
});

test("criterion_19 events are append-only: rows from earlier actions are unchanged after later ones", async ({ page }) => {
  await openDeck(page);
  const first = await rows(page);
  await swipe(page, "left");
  await tapCard(page, "middle");
  await expect(card(page)).toHaveAttribute("data-side", "back");
  await expect.poll(async () => (await added(page, new Set(first.map((r) => r.event_id)))).length).toBeGreaterThan(1);
  const later = await rows(page);
  for (const r of first) expect(later.find((x) => x.event_id === r.event_id)).toEqual(r);
});
