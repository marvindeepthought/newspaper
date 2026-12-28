// Issue A8: the build's version (A8-1), the errors on Stats (A8-2), the "Report a
// problem" link (A8-3) and its event (A8-4), on the production build. Black-box:
// tests/README.md "App version (A8)" and "Report a problem (A8)", and the helpers.
// Every host but the app's own is answered by a stub, so nothing reaches the network.
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import {
  clearForcedError, forceRenderError, makeEdition, pullDown, readEvents, seedEvents, serveEditions, setClock,
  setStandalone, swipe, tapCard, type EditionResponse,
} from "../helpers";

const DATE = "2026-12-11";
const AT_0730 = `${DATE}T07:30:00+05:30`;
const ISSUES_NEW = "https://github.com/marvindeepthought/newspaper/issues/new";
const NOTE = "Opens a public GitHub issue you can edit before you submit.";
const DELAYED_TEXT = "Edition delayed. Checking again in a few minutes.";
const ERROR_TEXT = "Something went wrong. Pull down to retry.";
const INSTALL_ID = "7f3c2a10-5b4e-4c6d-9a8b-1e2f3a4b5c6d";
const WEEK = 7 * 24 * 60 * 60 * 1000;
const NOW = Date.parse(AT_0730);

type Row = { event_id: string; name: string; ts: number; fields: Record<string, unknown> } & Record<string, unknown>;

const link = (page: Page) => page.getByRole("link", { name: "Report a problem", exact: true });
const note = (page: Page) => page.getByTestId("report-note");
const state = (page: Page) => page.getByTestId("edition-state");
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const rows = async (page: Page) => (await readEvents(page)) as Row[];
const named = async (page: Page, name: string) => (await rows(page)).filter((r) => r.name === name);
const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as { version: string };
const version = () =>
  `${pkg.version}+${execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim().slice(0, 12)}`;

/** Answers every request to another host with an empty page, and returns those requests as they come. */
async function watchOutside(context: BrowserContext): Promise<{ method: string; url: string }[]> {
  const seen: { method: string; url: string }[] = [];
  await context.route(
    (url) => /^https?:$/.test(url.protocol) && url.host !== "localhost:4173",
    (route) => {
      seen.push({ method: route.request().method(), url: route.request().url() });
      return route.fulfill({
        status: 200,
        contentType: "text/html",
        body: '<!doctype html><title>stub</title><link rel="icon" href="data:,">',
      });
    },
  );
  return seen;
}

function seedRow(n: number, name: string, ts: number, fields: Record<string, unknown>) {
  // The device clock is IST: shift by its offset and write the wall time.
  const local = new Date(ts + 330 * 60_000).toISOString().replace("Z", "+05:30");
  return {
    event_id: `00000000-0000-4000-8000-${n.toString().padStart(12, "0")}`,
    install_id: INSTALL_ID,
    app_version: "0.0.0+905ddc2f3a1b",
    edition_date: null,
    device_time: local,
    time_zone: "Asia/Kolkata",
    online: true,
    standalone: true,
    theme: "light",
    name,
    ts,
    fields,
  };
}
const HOUR = 60 * 60 * 1000;
/** Six errors in the window (three signatures) and one outside it, at 07:30 and at 06:30 alike. */
const ERRORS = [
  seedRow(1, "client_error", NOW - WEEK - 2 * HOUR, { where: "load", message: "Too old to list" }),
  seedRow(2, "client_error", NOW - WEEK + HOUR, { where: "load", message: "Status 500" }),
  seedRow(3, "client_error", NOW - 3 * HOUR, { where: "load", message: "Status 503" }),
  seedRow(4, "client_error", NOW - 2 * HOUR, { where: "load", message: "Status 404" }),
  seedRow(5, "client_error", NOW - 2 * HOUR + 1, { where: "render", message: 'Cannot render "Old saved headline" of 00000000000000aa' }),
  seedRow(6, "client_error", NOW - 2 * HOUR + 2, { where: "render", message: "Cannot render 'Another headline' of 00000000000000bb" }),
  seedRow(7, "client_error", NOW - HOUR, { where: "window", message: `No ${INSTALL_ID} at https://example.com/story-9` }),
];
const SIGNATURES = [
  ["load: Status <n>", "3"],
  ["render: Cannot render <text> of <id>", "2"],
  ["window: No <id> at <url>", "1"],
];
const ERROR_LINES = [
  "- 3 x load: Status \\<n\\>",
  "- 2 x render: Cannot render \\<text\\> of \\<id\\>",
  "- 1 x window: No \\<id\\> at \\<url\\>",
];
/** Reading events from earlier days, which must never reach the address. */
const READING = [
  seedRow(20, "app_open", NOW - 26 * HOUR, { first_run: true, standalone: true }),
  seedRow(21, "card_shown", NOW - 26 * HOUR + 1, {
    story_id: "00000000000000aa", edition_version: 1, position: 1, score: 10, topic: "India", is_update: false,
  }),
  seedRow(22, "save", NOW - 26 * HOUR + 2, { story_id: "00000000000000aa", position: 1, from: "card" }),
  seedRow(23, "read_original", NOW - 26 * HOUR + 3, { story_id: "00000000000000aa", position: 1, source: "Source 1", from: "card" }),
];

/** Adds a saved story from yesterday. Call right after seedEvents, before the app loads. */
async function seedSaved(page: Page): Promise<void> {
  const story = { ...makeEdition({ date: "2026-12-10", count: 1 }).stories[0], id: "00000000000000aa", headline: "Old saved headline" };
  await page.evaluate(
    (row) =>
      new Promise<void>((resolve, reject) => {
        const open = indexedDB.open("newspaper", 1);
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
          const tx = open.result.transaction("saved", "readwrite");
          tx.objectStore("saved").add(row);
          tx.oncomplete = () => {
            open.result.close();
            resolve();
          };
          tx.onerror = () => reject(tx.error);
        };
      }),
    { story_id: story.id, story, edition_date: "2026-12-10", position: 1, saved_at: NOW - 26 * HOUR },
  );
}

async function openAt(
  page: Page,
  iso: string,
  editions: Record<string, EditionResponse> | ((date: string) => EditionResponse),
): Promise<void> {
  await setStandalone(page, true);
  await setClock(page, iso);
  await serveEditions(page, editions);
  await page.goto("/");
}
const edition = (count = 3) => makeEdition({ date: DATE, count });

async function openDeck(page: Page, count = 3): Promise<void> {
  await openAt(page, AT_0730, { [DATE]: edition(count) });
  await expect(page.getByTestId("card")).toBeVisible();
}
async function openDelayed(page: Page): Promise<void> {
  await openAt(page, AT_0730, {});
  await expect(state(page)).toHaveAttribute("data-state", "delayed");
}
async function openError(page: Page): Promise<void> {
  await forceRenderError(page);
  await openAt(page, AT_0730, { [DATE]: edition() });
  await expect(state(page)).toHaveAttribute("data-state", "error");
}
async function openStats(page: Page): Promise<void> {
  await button(page, "Stats").click();
  await expect(page.getByTestId("screen-stats")).toBeVisible();
}

/** Taps the link and returns the one address it opened, closing the new tab. */
async function tapLink(page: Page, outside: { method: string; url: string }[]): Promise<URL> {
  const before = outside.length;
  await link(page).click();
  await expect.poll(() => outside.length, { message: "the tap opens the address" }).toBe(before + 1);
  for (const p of page.context().pages()) if (p !== page) await p.close();
  expect(new URL(page.url()).host, "the app stays open").toBe("localhost:4173");
  expect(outside[before].method).toBe("GET");
  return new URL(outside[before].url);
}

/** Checks the address: the page, exactly two parameters, the title, and every fixed line. Returns the lines after `Online`. */
function expectReport(url: URL, want: { screen: string; online?: "yes" | "no"; date?: string }): string[] {
  expect(`${url.origin}${url.pathname}`).toBe(ISSUES_NEW);
  expect([...url.searchParams.keys()].sort()).toEqual(["body", "title"]);
  expect(url.searchParams.get("title")).toBe(`App problem: ${want.screen} screen`);
  const lines = url.searchParams.get("body")!.split("\n");
  expect(lines.slice(0, 7)).toEqual([
    "What happened:",
    "",
    "",
    `App version: ${version()}`,
    `Edition date: ${want.date ?? DATE}`,
    `Screen: ${want.screen}`,
    `Online: ${want.online ?? "yes"}`,
  ]);
  return lines.slice(7);
}

/** The errors listed, summed: "- 3 x ..." counts 3. */
const sum = (lines: string[]) => lines.reduce((n, l) => n + Number(/^- (\d+) x /.exec(l)?.[1] ?? 0), 0);

/** Exactly one report_problem_tap row, with exactly these fields. */
async function expectOneTap(page: Page, fields: { screen: string; error_count: number | null }): Promise<Row> {
  await expect.poll(async () => (await named(page, "report_problem_tap")).length, { message: "the tap is stored" }).toBeGreaterThan(0);
  await page.clock.runFor(2_000);
  const taps = await named(page, "report_problem_tap");
  expect(taps, "one row per tap").toHaveLength(1);
  expect(taps[0].fields).toEqual(fields);
  return taps[0];
}

async function expectLinkShown(page: Page): Promise<void> {
  await expect(link(page)).toBeVisible();
  await expect(link(page)).toHaveAttribute("target", "_blank");
  await expect(link(page)).toHaveAttribute("rel", "noopener noreferrer");
  await expect(note(page)).toHaveText(NOTE);
}
async function expectNoLink(page: Page): Promise<void> {
  await expect(link(page)).toHaveCount(0);
  await expect(note(page)).toHaveCount(0);
}
/** The other half of every "no link here" test: the same page shows it on Stats. */
async function expectLinkOnStats(page: Page): Promise<void> {
  await openStats(page);
  await expectLinkShown(page);
}

test("A8-1 events stored by the production build carry the commit it was built from", async ({ page, context }) => {
  await watchOutside(context);
  await openDeck(page);
  await expect.poll(async () => (await rows(page)).length).toBeGreaterThan(0);
  expect([...new Set((await rows(page)).map((r) => r.app_version))]).toEqual([version()]);
});

/** The Stats list as [signature, count] pairs. */
async function expectErrorList(page: Page, want: string[][]): Promise<void> {
  await expect(page.getByRole("heading", { name: "Errors in the last 7 days", exact: true })).toBeVisible();
  const items = page.getByTestId("stats-errors").getByTestId("stats-error");
  await expect(items).toHaveCount(want.length);
  await expect(items.getByTestId("stats-error-signature")).toHaveText(want.map(([s]) => s));
  await expect(items.getByTestId("stats-error-count")).toHaveText(want.map(([, n]) => n));
}

test("A8-2 Stats lists the last 7 days' errors by signature with counts, most frequent first", async ({ page, context }) => {
  await watchOutside(context);
  await seedEvents(page, ERRORS);
  await openDeck(page);
  await openStats(page);
  await expectErrorList(page, SIGNATURES);
  await expect(page.getByTestId("stats-errors-empty")).toHaveCount(0);
});

test("A8-2 with no errors Stats says None.", async ({ page, context }) => {
  await watchOutside(context);
  await openDeck(page);
  await openStats(page);
  await expect(page.getByRole("heading", { name: "Errors in the last 7 days", exact: true })).toBeVisible();
  await expect(page.getByTestId("stats-errors-empty")).toHaveText("None.");
  await expect(page.getByTestId("stats-error")).toHaveCount(0);
});

test("A8-2 the Stats empty state lists the errors too", async ({ page, context }) => {
  await watchOutside(context);
  await seedEvents(page, ERRORS);
  await openAt(page, `${DATE}T06:30:00+05:30`, {});
  await expect(state(page)).toHaveAttribute("data-state", "before_7");
  await openStats(page);
  await expect(page.getByTestId("stats-empty")).toBeVisible();
  await expectErrorList(page, SIGNATURES);
});

test("A8-3 the link shows in the Stats empty state", async ({ page, context }) => {
  await watchOutside(context);
  await openAt(page, `${DATE}T06:30:00+05:30`, { [DATE]: edition() });
  await openStats(page);
  await expect(page.getByTestId("stats-empty")).toBeVisible();
  await expectLinkShown(page);
});

test("A8-3 the link shows on Stats with an edition loaded", async ({ page, context }) => {
  await watchOutside(context);
  await openDeck(page);
  await openStats(page);
  await expect(page.getByTestId("stats-empty")).toHaveCount(0);
  await expectLinkShown(page);
});

test("A8-3 the link shows on Delayed, outside the state panel", async ({ page, context }) => {
  await watchOutside(context);
  await openDelayed(page);
  await expectLinkShown(page);
  await expect(state(page)).toHaveText(DELAYED_TEXT);
  await expect(state(page).getByRole("link")).toHaveCount(0);
});

test("A8-3 the link shows on Error, outside the state panel", async ({ page, context }) => {
  await watchOutside(context);
  await openError(page);
  await expectLinkShown(page);
  await expect(state(page)).toHaveText(ERROR_TEXT);
  await expect(state(page).getByRole("link")).toHaveCount(0);
});

test("A8-3 no link on the deck, its end card or Saved, only on Stats", async ({ page, context }) => {
  await watchOutside(context);
  await openDeck(page, 2);
  await expectNoLink(page);
  await tapCard(page, "middle");
  await expect(page.getByTestId("card")).toHaveAttribute("data-side", "back");
  await expectNoLink(page);
  await button(page, "Saved").click();
  await expect(page.getByTestId("screen-saved")).toBeVisible();
  await expectNoLink(page);
  await button(page, "Back").click();
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "2");
  await swipe(page, "left");
  await expect(page.getByTestId("end-card")).toBeVisible();
  await expectNoLink(page);
  await expectLinkOnStats(page);
});

test("A8-3 no link Before 7 AM, only on Stats", async ({ page, context }) => {
  await watchOutside(context);
  await openAt(page, `${DATE}T06:30:00+05:30`, {});
  await expect(state(page)).toHaveAttribute("data-state", "before_7");
  await expectNoLink(page);
  await expectLinkOnStats(page);
});

test("A8-3 no link while Loading, only on Stats", async ({ page, context }) => {
  await watchOutside(context);
  await setStandalone(page, true);
  await setClock(page, AT_0730);
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/editions/**", async (route) => {
    await held;
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(edition()) }).catch(() => {});
  });
  await page.goto("/");
  await expect(state(page)).toHaveAttribute("data-state", "loading");
  expect(await link(page).count()).toBe(0);
  expect(await note(page).count()).toBe(0);
  expect(await state(page).getAttribute("data-state"), "still Loading when the link was looked for").toBe("loading");
  release();
  await expectLinkOnStats(page);
});

test("A8-3 no link on Offline, only on Stats", async ({ page, context }) => {
  await watchOutside(context);
  // One fresh load, no reload: the phone reads as offline and the edition can't be fetched.
  await setStandalone(page, true);
  await setClock(page, AT_0730);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "onLine", { configurable: true, get: () => false });
  });
  await page.route("**/editions/**", (route) => route.abort("internetdisconnected"));
  await page.goto("/");
  await expect(state(page)).toHaveAttribute("data-state", "offline");
  await expectNoLink(page);
  await expectLinkOnStats(page);
});

test("A8-3 A8-4 from Stats: the exact issue text, nothing about the reader, nothing sent before the tap, one event", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await seedEvents(page, [...ERRORS, ...READING]);
  await seedSaved(page);
  await openDeck(page);
  await button(page, "Save").click();
  await expect(button(page, "Save")).toHaveAttribute("aria-pressed", "true");
  await swipe(page, "left");
  await expect(page.getByTestId("card")).toHaveAttribute("data-position", "2");
  await openStats(page);
  await expect(link(page)).toBeVisible();
  await page.clock.runFor(10_000);
  expect(outside, "no request to any other host before the tap").toEqual([]);

  const url = await tapLink(page, outside);
  expect(expectReport(url, { screen: "stats" })).toEqual(["Errors in the last 7 days:", ...ERROR_LINES]);

  // The rows are there, and none of them shows in the address, raw or decoded.
  const all = await rows(page);
  expect(new Set(all.map((r) => r.install_id))).toEqual(new Set([INSTALL_ID]));
  const address = `${url.href}\n${decodeURIComponent(url.href.replace(/\+/g, " "))}`.toLowerCase();
  const private_ = [
    INSTALL_ID, "headline", "Story 1", "s1w1", "00000000000000aa", "0000000000000001", "example.com", "Source 1",
    ...new Set(all.map((r) => r.name)), "saved_open", "event_id", "install", "Asia/Kolkata",
  ];
  for (const p of private_) expect(address, `${p} is not in the address`).not.toContain(p.toLowerCase());

  const row = await expectOneTap(page, { screen: "stats", error_count: 6 });
  expect(row.edition_date).toBe(DATE);
  expect(row.install_id).toBe(INSTALL_ID);
  expect(outside, "the tap made one request").toHaveLength(1);
});

test("A8-3 A8-4 with no errors: the last line says none and error_count is 0", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await openDeck(page);
  await openStats(page);
  await expect(link(page)).toBeVisible();
  expect(expectReport(await tapLink(page, outside), { screen: "stats" })).toEqual(["Errors in the last 7 days: none"]);
  await expectOneTap(page, { screen: "stats", error_count: 0 });
});

/** Makes every open of the database fail. Call before the app loads. */
async function breakDatabase(page: Page): Promise<void> {
  await page.addInitScript(() => {
    IDBFactory.prototype.open = () => {
      throw new DOMException("Broken by the test", "UnknownError");
    };
  });
}

/**
 * Makes every read of the events store fail in a read-only transaction. Writes still work, with the install id
 * they read in their own transaction. Call before the app loads; mendEventReads ends it.
 */
async function breakEventReads(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __eventReadsBroken: boolean };
    w.__eventReadsBroken = true;
    for (const proto of [IDBObjectStore.prototype, IDBIndex.prototype]) {
      const methods = proto as unknown as Record<string, (...args: unknown[]) => unknown>;
      for (const name of ["get", "getAll", "getKey", "getAllKeys", "getAllRecords", "count", "openCursor", "openKeyCursor"]) {
        const real = methods[name];
        if (!real) continue;
        methods[name] = function (this: IDBObjectStore | IDBIndex, ...args: unknown[]) {
          const store = "objectStore" in this ? this.objectStore : this;
          if (w.__eventReadsBroken && store.name === "events" && store.transaction.mode === "readonly")
            throw new DOMException("Broken by the test", "UnknownError");
          return real.apply(this, args);
        };
      }
    }
  });
}
async function mendEventReads(page: Page): Promise<void> {
  await page.evaluate(() => {
    (window as unknown as { __eventReadsBroken: boolean }).__eventReadsBroken = false;
  });
}

/** Stats with unknown errors: the link, and neither the list nor "None.", also after a while. */
async function expectErrorsUnknown(page: Page): Promise<void> {
  await expectLinkShown(page);
  await page.clock.runFor(2_000);
  await expect(page.getByTestId("stats-errors-empty")).toHaveCount(0);
  await expect(page.getByTestId("stats-errors")).toHaveCount(0);
  await expect(page.getByTestId("stats-error")).toHaveCount(0);
}
const UNKNOWN = ["Errors in the last 7 days: unknown"];

test("A8-3 when the database can't be opened, the address from Error says the errors are unknown", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await breakDatabase(page);
  await openAt(page, AT_0730, { [DATE]: edition() });
  await expect(state(page)).toHaveAttribute("data-state", "error");
  await expectLinkShown(page);
  await page.clock.runFor(2_000);
  expect(expectReport(await tapLink(page, outside), { screen: "error" })).toEqual(UNKNOWN);
});

test("A8-2 A8-3 when the database can't be opened, Stats shows no list and no None., and its address says unknown", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await breakDatabase(page);
  await openAt(page, AT_0730, { [DATE]: edition() });
  await expect(state(page)).toHaveAttribute("data-state", "error");
  await openStats(page);
  await expectErrorsUnknown(page);
  expect(expectReport(await tapLink(page, outside), { screen: "stats" })).toEqual(UNKNOWN);
});

test("A8-2 A8-3 A8-4 when stored events can't be read, Stats and the address say unknown and error_count is null", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await seedEvents(page, ERRORS);
  await breakEventReads(page);
  await openAt(page, `${DATE}T06:30:00+05:30`, {});
  await openStats(page);
  await expectErrorsUnknown(page);
  expect(expectReport(await tapLink(page, outside), { screen: "stats" })).toEqual(UNKNOWN);
  await page.clock.runFor(2_000);
  await mendEventReads(page);
  await expectOneTap(page, { screen: "stats", error_count: null });
});

test("A8-3 A8-4 more than 10 signatures: 10 lines and the rest counted; error_count sums them all", async ({ page, context }) => {
  const outside = await watchOutside(context);
  const words = ["ash", "birch", "cedar", "elm", "fir", "hazel", "larch", "maple", "oak", "pine", "rowan", "willow"];
  await seedEvents(page, words.map((w, i) => seedRow(i + 1, "client_error", NOW - HOUR + i, { where: "load", message: `No ${w}` })));
  await openDeck(page);
  await openStats(page);
  await expectErrorList(page, words.map((w) => [`load: No ${w}`, "1"]));
  expect(expectReport(await tapLink(page, outside), { screen: "stats" })).toEqual([
    "Errors in the last 7 days:",
    ...words.slice(0, 10).map((w) => `- 1 x load: No ${w}`),
    "- and 2 more signatures",
  ]);
  await expectOneTap(page, { screen: "stats", error_count: 12 });
});

for (const [screen, open] of [["delayed", openDelayed], ["error", openError]] as const) {
  test(`A8-3 A8-4 from ${screen}: the issue names the screen, nothing is sent before the tap, one event`, async ({ page, context }) => {
    const outside = await watchOutside(context);
    await seedEvents(page, ERRORS);
    await open(page);
    await expect(link(page)).toBeVisible();
    await page.clock.runFor(10_000);
    expect(outside, "no request to any other host before the tap").toEqual([]);
    const lines = expectReport(await tapLink(page, outside), { screen });
    expect(lines[0]).toBe("Errors in the last 7 days:");
    // The screen itself may have logged an error of its own; the seeded ones are all listed.
    for (const l of ERROR_LINES) expect(lines).toContain(l);
    const stored = (await named(page, "client_error")).filter((r) => r.ts >= NOW - WEEK).length;
    expect(sum(lines), "every error of the last 7 days is counted").toBe(stored);
    await expectOneTap(page, { screen, error_count: stored });
  });
}

test("A8-3 the address holds the values at the moment of the tap", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await openDeck(page);
  await openStats(page);
  await expect(link(page)).toBeVisible();
  // After Stats has rendered: a new error, and the phone goes offline.
  await page.evaluate(() => {
    queueMicrotask(() => {
      throw new Error("late failure");
    });
  });
  await expect.poll(async () => (await named(page, "client_error")).length).toBe(1);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "onLine", { configurable: true, get: () => false });
    window.dispatchEvent(new Event("offline"));
  });
  // Both are in place before the tap; a second for the app to take them in.
  await page.clock.runFor(1_000);
  const lines = expectReport(await tapLink(page, outside), { screen: "stats", online: "no" });
  expect(lines).toHaveLength(2);
  expect(lines[1]).toMatch(/^- 1 x window: .*late failure$/);
  await expectOneTap(page, { screen: "stats", error_count: 1 });
});

test("A8-3 a deck left open past midnight reports its own edition date", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await openAt(page, `${DATE}T23:50:00+05:30`, { [DATE]: edition() });
  await expect(page.getByTestId("card")).toBeVisible();
  await openStats(page);
  await page.clock.runFor(20 * 60_000);
  await expect(link(page)).toBeVisible();
  expectReport(await tapLink(page, outside), { screen: "stats", date: DATE });
});

test.describe("on a phone set to UTC-5", () => {
  test.use({ timezoneId: "Etc/GMT+5" });
  test("A8-3 with no edition loaded the date is today's IST date, not the phone's", async ({ page, context }) => {
    const outside = await watchOutside(context);
    await openDelayed(page);
    await expect(link(page)).toBeVisible();
    expectReport(await tapLink(page, outside), { screen: "delayed", date: DATE });
  });
});

test("A8-4 two taps store two rows and open two addresses", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await openDelayed(page);
  await expect(link(page)).toBeVisible();
  await tapLink(page, outside);
  await expect.poll(async () => (await named(page, "report_problem_tap")).length).toBe(1);
  await tapLink(page, outside);
  await expect.poll(async () => (await named(page, "report_problem_tap")).length).toBe(2);
  await page.clock.runFor(2_000);
  expect(await named(page, "report_problem_tap")).toHaveLength(2);
  expect(outside).toHaveLength(2);
});

test("A8-3 on Delayed a pull-down still retries, the link stays tappable, and a tap on it is never a pull", async ({ page, context }) => {
  const outside = await watchOutside(context);
  let published = false;
  await openAt(page, AT_0730, (date) => (date === DATE && published ? edition() : 404));
  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  await expect(link(page)).toBeVisible();
  const pulls = async () => (await named(page, "edition_retry")).filter((r) => r.fields.trigger === "pull").length;

  await pullDown(page);
  await expect.poll(pulls, { message: "the pull-down retries" }).toBe(1);
  await expect(state(page)).toHaveAttribute("data-state", "delayed");
  expect(await named(page, "report_problem_tap"), "a pull is not a tap on the link").toEqual([]);
  expect(outside).toEqual([]);

  await tapLink(page, outside);
  await expectOneTap(page, { screen: "delayed", error_count: 0 });
  expect(await pulls(), "the tap is not a pull").toBe(1);

  published = true;
  await pullDown(page);
  await expect(page.getByTestId("card")).toBeVisible();
  await expectNoLink(page);
});

test("A8-3 on Error a pull-down after a tap on the link still retries, and the link goes with the error", async ({ page, context }) => {
  const outside = await watchOutside(context);
  await openError(page);
  await expect(link(page)).toBeVisible();
  await tapLink(page, outside);
  await expect.poll(async () => (await named(page, "report_problem_tap")).length).toBe(1);
  await expect(state(page), "the tap does not retry").toHaveAttribute("data-state", "error");
  await clearForcedError(page);
  await pullDown(page);
  await expect(page.getByTestId("card")).toBeVisible();
  await expectNoLink(page);
});
