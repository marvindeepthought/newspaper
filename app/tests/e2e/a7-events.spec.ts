// Issue A7 (event completeness): the PRD 8.1 events whose moment app/README.md
// "Event timing (A7)" pins down. Black-box: helpers and the test contract only.
import { expect, test, type Page } from "@playwright/test";
import { makeEdition, readEvents, serveEditions, setClock, setStandalone, setVisibility, swipe } from "../helpers";

// Local copies of the T2c support helpers: importing tests/acceptance/ from app/tests
// breaks `npm run typecheck` in CI, where the root node_modules link isn't made yet.
const DATE = "2026-12-11";
type Row = { event_id: string; install_id: string; name: string; ts: number; fields: Record<string, unknown> } & Record<string, unknown>;

const ROW_KEYS = [
  "app_version", "device_time", "edition_date", "event_id", "fields", "install_id",
  "name", "online", "standalone", "theme", "time_zone", "ts",
];
/** PRD 8.1 fields of the events these tests look at. */
const FIELDS: Record<string, string[]> = {
  screen_view: ["screen", "seconds"],
  app_background: ["foreground_seconds"],
  card_advance: ["story_id", "from_position", "method", "dwell_ms", "flipped"],
  client_error: ["where", "message"],
};

async function openDeck(page: Page): Promise<void> {
  await setStandalone(page, true);
  await setClock(page, `${DATE}T07:30:00+05:30`);
  await serveEditions(page, { [DATE]: makeEdition({ date: DATE, count: 6 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

const rows = async (page: Page) => (await readEvents(page)) as Row[];
const snapshot = async (page: Page) => new Set((await rows(page)).map((r) => r.event_id));

/** The action stored exactly one row of `name` (since `before`) matching `match`, with these field values. */
async function expectOnce(
  page: Page,
  before: Set<string>,
  name: string,
  fields: Record<string, unknown> = {},
  match: (r: Row) => boolean = () => true,
): Promise<Row> {
  const named = async () => (await rows(page)).filter((r) => !before.has(r.event_id) && r.name === name && match(r));
  await expect.poll(async () => (await named()).length, { message: `a ${name} row is stored` }).toBeGreaterThan(0);
  const found = await named();
  expect(found, `${name} is stored exactly once`).toHaveLength(1);
  expect(found[0].fields).toMatchObject(fields);
  return found[0];
}

/** PRD 8.2 context keys on every row, one install id, and PRD 8.1 field sets on the rows checked here. */
function expectContext(all: Row[], want: { standalone: boolean }): void {
  expect(new Set(all.map((r) => r.event_id)).size).toBe(all.length);
  expect(new Set(all.map((r) => r.install_id)).size).toBe(1);
  for (const r of all) {
    expect(Object.keys(r).sort(), `${r.name} row: context keys`).toEqual([...ROW_KEYS].sort());
    expect(r.standalone, `${r.name} row: standalone`).toBe(want.standalone);
    if (FIELDS[r.name]) expect(Object.keys(r.fields).sort(), `${r.name} row: fields`).toEqual([...FIELDS[r.name]].sort());
  }
}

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
