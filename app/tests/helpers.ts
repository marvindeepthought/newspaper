// Shared Playwright helpers for app tests (the contract in tests/README.md).
// Test tooling only: nothing here imports app code, so tests stay black-box.
import type { Page, Route } from "@playwright/test";

export const TOPICS = ["India", "World", "Business", "Economy", "Sports", "Tech", "Science"] as const;

export interface FixtureStory {
  id: string;
  headline: string;
  summary: string;
  why: string | null;
  topic: (typeof TOPICS)[number];
  score: number;
  is_update: boolean;
  sources: { name: string; url: string }[];
}

export interface FixtureEdition {
  schema_version: 1;
  edition_date: string;
  edition_version: number;
  published_at: string;
  stories: FixtureStory[];
}

const words = (n: number, w: string) => Array.from({ length: n }, (_, i) => `${w}${i + 1}`).join(" ");

/**
 * A schema-valid synthetic edition (never real article text). Story n (1-based)
 * has id = n in hex padded to 16 characters, headline "Story n headline", a
 * 55-word summary, a 20-word why, score max(0, 10 - floor((n-1)/2)), topics
 * cycling through TOPICS, and sources "Source n" (example.com) + "Second source".
 */
export function makeEdition(opts: {
  date: string;
  count: number;
  version?: number;
  updates?: number[];
  publishedAt?: string;
}): FixtureEdition {
  const stories: FixtureStory[] = Array.from({ length: opts.count }, (_, i) => {
    const n = i + 1;
    return {
      id: n.toString(16).padStart(16, "0"),
      headline: `Story ${n} headline`,
      summary: words(55, `s${n}w`),
      why: words(20, `y${n}w`),
      topic: TOPICS[i % TOPICS.length],
      score: Math.max(0, 10 - Math.floor(i / 2)),
      is_update: (opts.updates ?? []).includes(n),
      sources: [
        { name: `Source ${n}`, url: `https://example.com/story-${n}` },
        { name: "Second source", url: `https://example.org/story-${n}` },
      ],
    };
  });
  return {
    schema_version: 1,
    edition_date: opts.date,
    edition_version: opts.version ?? 1,
    published_at: opts.publishedAt ?? `${opts.date}T05:30:00+05:30`,
    stories,
  };
}

export type EditionResponse = FixtureEdition | 404 | "broken";

/**
 * Serves `/editions/<date>.json`. `responses` maps a date to what to answer;
 * a date not in the map gets a 404. Pass a function to change answers mid-test
 * (e.g. 404 first, then the edition). Returns the list of requested dates.
 */
export async function serveEditions(
  page: Page,
  responses: Record<string, EditionResponse> | ((date: string) => EditionResponse),
): Promise<string[]> {
  const requested: string[] = [];
  await page.route(/\/editions\/(\d{4}-\d{2}-\d{2})\.json(\?.*)?$/, async (route: Route) => {
    const date = /\/editions\/(\d{4}-\d{2}-\d{2})\.json/.exec(route.request().url())![1];
    requested.push(date);
    const r = typeof responses === "function" ? responses(date) : (responses[date] ?? 404);
    if (r === 404) return route.fulfill({ status: 404, body: "Not found" });
    if (r === "broken") return route.fulfill({ status: 200, contentType: "application/json", body: "{not json" });
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(r) });
  });
  return requested;
}

/** Fixes the page clock before the app loads. `iso` has an offset, e.g. "2026-12-11T07:30:00+05:30". */
export async function setClock(page: Page, iso: string): Promise<void> {
  await page.clock.install({ time: new Date(iso) });
}

/** Marks the page as opened from the Home Screen (true) or a Safari tab (false). Call before goto. */
export async function setStandalone(page: Page, standalone: boolean): Promise<void> {
  await page.addInitScript((s) => {
    Object.defineProperty(navigator, "standalone", { configurable: true, get: () => s });
  }, standalone);
}

/** Stubs navigator.share/canShare; shared payloads land in window.__shared. Call before goto. */
export async function stubShare(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __shared: { title?: string; files: { name: string; type: string; text: string }[] }[] };
    w.__shared = [];
    Object.defineProperty(navigator, "canShare", { configurable: true, value: () => true });
    Object.defineProperty(navigator, "share", {
      configurable: true,
      value: async (data: ShareData) => {
        const files = await Promise.all(
          (data.files ?? []).map(async (f) => ({ name: f.name, type: f.type, text: await f.text() })),
        );
        w.__shared.push({ title: data.title, files });
      },
    });
  });
}

/** What the stubbed share sheet received. */
export async function sharedPayloads(page: Page) {
  return page.evaluate(
    () => (window as unknown as { __shared: { title?: string; files: { name: string; type: string; text: string }[] }[] }).__shared,
  );
}

/** Makes the next render of a card throw (criterion 34). Call before goto; clear with clearForcedError. */
export async function forceRenderError(page: Page): Promise<void> {
  await page.addInitScript(() => {
    (window as unknown as { __NEWSPAPER_TEST__: { throwOnRender: boolean } }).__NEWSPAPER_TEST__ = { throwOnRender: true };
  });
}

export async function clearForcedError(page: Page): Promise<void> {
  await page.evaluate(() => {
    (window as unknown as { __NEWSPAPER_TEST__: { throwOnRender: boolean } }).__NEWSPAPER_TEST__ = { throwOnRender: false };
  });
}

/** Simulates the app going to the background or returning (document.visibilityState + visibilitychange). */
export async function setVisibility(page: Page, state: "hidden" | "visible"): Promise<void> {
  await page.evaluate((s) => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => s });
    Object.defineProperty(document, "hidden", { configurable: true, get: () => s === "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  }, state);
}

async function cardBox(page: Page) {
  const box = await page.getByTestId("card").boundingBox();
  if (!box) throw new Error("no visible card");
  return box;
}

/** Taps a third of the current card: left = back, middle = flip, right = advance. */
export async function tapCard(page: Page, zone: "left" | "middle" | "right"): Promise<void> {
  const b = await cardBox(page);
  const x = b.x + b.width * { left: 1 / 6, middle: 1 / 2, right: 5 / 6 }[zone];
  await page.mouse.click(x, b.y + b.height / 2);
}

/** Swipes the current card: "left" = next, "right" = previous. A 60%-width horizontal drag in 10 steps. */
export async function swipe(page: Page, direction: "left" | "right"): Promise<void> {
  const b = await cardBox(page);
  const y = b.y + b.height / 2;
  const [from, to] = direction === "left" ? [0.8, 0.2] : [0.2, 0.8];
  await page.mouse.move(b.x + b.width * from, y);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width * to, y, { steps: 10 });
  await page.mouse.up();
}

/** Pull-down to retry: a 150 px downward drag from the top of the current screen. */
export async function pullDown(page: Page): Promise<void> {
  const box = await page.locator("[data-testid^='screen-']").first().boundingBox();
  if (!box) throw new Error("no visible screen");
  const x = box.x + box.width / 2;
  await page.mouse.move(x, box.y + 10);
  await page.mouse.down();
  await page.mouse.move(x, box.y + 160, { steps: 10 });
  await page.mouse.up();
}

/** Every row in the events store, oldest first by ts (read straight from IndexedDB). */
export async function readEvents(page: Page): Promise<Record<string, unknown>[]> {
  return page.evaluate(
    () =>
      new Promise<Record<string, unknown>[]>((resolve, reject) => {
        const open = indexedDB.open("newspaper");
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
          const db = open.result;
          if (!db.objectStoreNames.contains("events")) return resolve([]);
          const req = db.transaction("events").objectStore("events").getAll();
          req.onsuccess = () => {
            db.close();
            resolve((req.result as { ts: number }[]).sort((a, b) => a.ts - b.ts) as Record<string, unknown>[]);
          };
          req.onerror = () => reject(req.error);
        };
      }),
  );
}

/**
 * Writes event rows into the app's database before the app first runs in this
 * context: opens a blank same-origin page (served by page.route, so the app and
 * its service worker never load), creates the version-1 schema from
 * tests/README.md, adds the rows, then leaves. Call before the first goto("/").
 */
export async function seedEvents(page: Page, rows: readonly Record<string, unknown>[]): Promise<void> {
  await page.route("**/__seed__", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>seed</title>" }),
  );
  await page.goto("/__seed__");
  await page.evaluate(
    (data) =>
      new Promise<void>((resolve, reject) => {
        const open = indexedDB.open("newspaper", 1);
        open.onupgradeneeded = () => {
          const db = open.result;
          db.createObjectStore("edition", { keyPath: "edition_date" });
          const saved = db.createObjectStore("saved", { keyPath: "story_id" });
          saved.createIndex("saved_at", "saved_at");
          const events = db.createObjectStore("events", { keyPath: "event_id" });
          events.createIndex("ts", "ts");
          events.createIndex("name", "name");
        };
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
          const db = open.result;
          const tx = db.transaction("events", "readwrite");
          for (const row of data) tx.objectStore("events").add(row);
          tx.oncomplete = () => {
            db.close();
            resolve();
          };
          tx.onerror = () => reject(tx.error);
        };
      }),
    rows,
  );
}
