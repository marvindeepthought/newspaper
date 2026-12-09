// Shared tooling for the T2c acceptance specs (criteria 19, 20, 31, 32, 36).
// Black-box: builds on app/tests/helpers.ts and the contract in app/tests/README.md;
// never imports app code.
import { expect, type Page } from "@playwright/test";
import { makeEdition, readEvents, serveEditions, setClock, setStandalone } from "../../../app/tests/helpers";

export const DATE = "2026-12-11";
export const AT_0730 = `${DATE}T07:30:00+05:30`;

export type Row = Record<string, unknown> & {
  event_id: string;
  install_id: string;
  name: string;
  ts: number;
  edition_date: string | null;
  fields: Record<string, unknown>;
};

/** PRD 8.2: the keys every stored row (and export line) carries, plus name, ts and fields (contract). */
export const ROW_KEYS = [
  "app_version",
  "device_time",
  "edition_date",
  "event_id",
  "fields",
  "install_id",
  "name",
  "online",
  "standalone",
  "theme",
  "time_zone",
  "ts",
].sort();

/** PRD 8.1: every event name and its own fields. No other event may be stored. */
export const EVENT_FIELDS: Record<string, string[]> = {
  app_open: ["first_run", "standalone"],
  app_background: ["foreground_seconds"],
  edition_load_started: ["edition_date"],
  edition_loaded: ["edition_date", "edition_version", "card_count", "from_cache", "load_ms"],
  edition_state_shown: ["state", "retry_count"],
  edition_retry: ["trigger", "result"],
  card_shown: ["story_id", "edition_version", "position", "score", "topic", "is_update"],
  card_flip: ["story_id", "position", "to_side"],
  card_advance: ["story_id", "from_position", "method", "dwell_ms", "flipped"],
  card_back: ["story_id", "from_position", "method"],
  end_card_shown: ["edition_date", "cards_seen", "active_seconds", "export_prompt_shown"],
  save: ["story_id", "position", "from"],
  unsave: ["story_id", "position", "from"],
  read_original: ["story_id", "position", "source", "from"],
  saved_open: ["story_id"],
  saved_clear_all: ["count"],
  screen_view: ["screen", "seconds"],
  export_prompt_tap: ["days_since_export"],
  export: ["event_count"],
  install_hint_shown: [],
  install_hint_dismissed: [],
  // Added to PRD 8.1 on 2026-12-09 (owner's card; issue A4 builds it). Accepted, never required here.
  storage_persist: ["granted"],
  client_error: ["where", "message"],
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DEVICE_TIME_IST = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+05:30$/;

export const storyId = (n: number) => n.toString(16).padStart(16, "0");

/** Opens the deck at 07:30 IST on `date` (default DATE) with a synthetic edition, and waits for card 1. */
export async function openDeck(
  page: Page,
  opts: { count?: number; standalone?: boolean; date?: string } = {},
): Promise<void> {
  const date = opts.date ?? DATE;
  await setStandalone(page, opts.standalone ?? true);
  await setClock(page, `${date}T07:30:00+05:30`);
  await serveEditions(page, { [date]: makeEdition({ date, count: opts.count ?? 6 }) });
  await page.goto("/");
  await expect(page.getByTestId("card")).toBeVisible();
}

/** Blocks the outside world: Read original links get a blank local answer, never the network. */
export async function stubOutsideLinks(page: Page): Promise<void> {
  await page
    .context()
    .route(/^https?:\/\/(?!localhost)[^/]+\//, (route) =>
      route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><title>stub</title>" }),
    );
}

export async function rows(page: Page): Promise<Row[]> {
  return (await readEvents(page)) as Row[];
}

/** The ids stored so far, to tell which rows an action added. */
export async function snapshot(page: Page): Promise<Set<string>> {
  return new Set((await rows(page)).map((r) => r.event_id));
}

export async function added(page: Page, before: Set<string>): Promise<Row[]> {
  return (await rows(page)).filter((r) => !before.has(r.event_id));
}

/** Criterion 19: the action stored exactly one row of `name` (since `before`), with these field values. */
export async function expectOnce(
  page: Page,
  before: Set<string>,
  name: string,
  fields: Record<string, unknown> = {},
  match: (r: Row) => boolean = () => true,
): Promise<Row> {
  const named = async () => (await added(page, before)).filter((r) => r.name === name && match(r));
  await expect.poll(async () => (await named()).length, { message: `a ${name} row is stored` }).toBeGreaterThan(0);
  const found = await named();
  expect(found, `${name} is stored exactly once`).toHaveLength(1);
  expect(found[0].fields).toMatchObject(fields);
  return found[0];
}

/**
 * Criterion 19 / PRD 8.2: every stored row has the full context, unique event ids,
 * one install id, IST device time matching ts, PRD 8.1 names and field sets.
 */
export function expectContext(
  all: Row[],
  want: { standalone: boolean; theme?: "light" | "dark"; online?: (r: Row) => boolean },
): void {
  expect(all.length).toBeGreaterThan(0);
  expect(new Set(all.map((r) => r.event_id)).size, "event ids are unique").toBe(all.length);
  expect(new Set(all.map((r) => r.install_id)).size, "one install id").toBe(1);
  for (const r of all) {
    const what = `${r.name} row`;
    expect(Object.keys(r).sort(), `${what}: context keys`).toEqual(ROW_KEYS);
    expect(r.event_id, `${what}: event_id`).toMatch(UUID);
    expect(r.install_id, `${what}: install_id`).toMatch(UUID);
    expect(r.app_version, `${what}: app_version`).toMatch(/^\d+\.\d+\.\d+/);
    expect(r.time_zone, `${what}: time_zone`).toBe("Asia/Kolkata");
    expect(r.device_time, `${what}: device_time`).toMatch(DEVICE_TIME_IST);
    expect(Date.parse(r.device_time as string), `${what}: device_time matches ts`).toBe(r.ts);
    expect(r.online, `${what}: online`).toBe(want.online ? want.online(r) : true);
    expect(r.standalone, `${what}: standalone`).toBe(want.standalone);
    expect(r.theme, `${what}: theme`).toBe(want.theme ?? "light");
    expect(r.edition_date === null || r.edition_date === DATE, `${what}: edition_date`).toBe(true);
    expect(Object.keys(EVENT_FIELDS), `${what}: a PRD 8.1 event`).toContain(r.name);
    expect(Object.keys(r.fields ?? {}).sort(), `${what}: PRD 8.1 fields`).toEqual([...(EVENT_FIELDS[r.name] ?? [])].sort());
  }
  for (const r of all.filter((x) => x.name.startsWith("card_") || x.name === "end_card_shown")) {
    expect(r.edition_date, `${r.name} carries the loaded edition date`).toBe(DATE);
  }
}

/** A full synthetic EventRecord for seeding (contract: IndexedDB events store). */
export function seedRow(n: number, name: string, isoIst: string, fields: Record<string, unknown>, editionDate: string | null) {
  return {
    event_id: `00000000-0000-4000-8000-${n.toString().padStart(12, "0")}`,
    install_id: "7f3c2a10-5b4e-4c6d-9a8b-1e2f3a4b5c6d",
    app_version: "0.0.0",
    edition_date: editionDate,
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
