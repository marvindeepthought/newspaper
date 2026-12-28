// H6 criterion: "Unit: `logEvent` adds every PRD §8.2 field" and
// "Unit: the install id is a random UUID made once and kept."
// Black-box against the contract in app/tests/README.md (Unit API, Events, IndexedDB).
// Each test loads a fresh copy of the app modules (vi.resetModules) over a fresh
// fake IndexedDB, so module state and the cached connection never leak between tests.
// A "restart" is a new module copy over the same IDBFactory.
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { canonicalZone, type EventFields, type EventName } from "../../src/events";

type EventsModule = typeof import("../../src/events");

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
// Local time with milliseconds and a numeric offset, e.g. 2026-12-11T07:30:00.000+05:30.
const DEVICE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}$/;
// 11 Dec 2026, 07:30 IST.
const NOW = new Date("2026-12-11T02:00:00.000Z");

const PKG_VERSION = (
  JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as { version: string }
).version;
/** A8-1: the build stamps the checked-out commit after the version. */
const HEAD_12 = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim().slice(0, 12);

/** The PRD 8.2 context keys plus the row's own name, ts and fields. */
const ROW_KEYS = [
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

async function freshEvents(): Promise<EventsModule> {
  vi.resetModules();
  return import("../../src/events");
}

/** Reads the events store straight from IndexedDB (not through app code), oldest first. */
function rawEvents(): Promise<Record<string, unknown>[]> {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("newspaper");
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      if (!db.objectStoreNames.contains("events")) {
        db.close();
        resolve([]);
        return;
      }
      const req = db.transaction("events").objectStore("events").getAll();
      req.onsuccess = () => {
        db.close();
        resolve((req.result as { ts: number }[]).sort((a, b) => a.ts - b.ts) as Record<string, unknown>[]);
      };
      req.onerror = () => reject(req.error);
    };
  });
}

const CARD_SHOWN: EventFields["card_shown"] = {
  story_id: "0000000000000001",
  edition_version: 1,
  position: 1,
  score: 10,
  topic: "India",
  is_update: false,
};

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("H6 logEvent adds every PRD 8.2 field", () => {
  it("logEvent adds every PRD 8.2 field: the stored row has exactly the context keys, name, ts and fields", async () => {
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(Object.keys(row).sort()).toEqual(ROW_KEYS);
    const stored = await rawEvents();
    expect(stored).toHaveLength(1);
    expect(Object.keys(stored[0]).sort()).toEqual(ROW_KEYS);
    expect(stored[0]).toEqual(row);
  });

  it("logEvent adds every PRD 8.2 field: event_id is a fresh UUID per row and is the store key", async () => {
    const { logEvent } = await freshEvents();
    const a = await logEvent("card_shown", CARD_SHOWN);
    const b = await logEvent("card_flip", { story_id: "0000000000000001", position: 1, to_side: "back" });
    expect(a.event_id).toMatch(UUID_V4);
    expect(b.event_id).toMatch(UUID_V4);
    expect(a.event_id).not.toBe(b.event_id);
    const ids = (await rawEvents()).map((r) => r.event_id);
    expect(ids.sort()).toEqual([a.event_id, b.event_id].sort());
  });

  it("logEvent adds every PRD 8.2 field: app_version is the package.json version, +, and the commit", async () => {
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(row.app_version).toBe(`${PKG_VERSION}+${HEAD_12}`);
  });

  it("logEvent adds every PRD 8.2 field: device_time and ts come from the clock, time_zone from Intl", async () => {
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(row.ts).toBe(NOW.getTime());
    expect(row.device_time).toMatch(DEVICE_TIME);
    expect(Date.parse(row.device_time)).toBe(NOW.getTime());
    // The offset in device_time is the device's own offset at that instant.
    const offsetMin = -NOW.getTimezoneOffset();
    const sign = offsetMin >= 0 ? "+" : "-";
    const abs = Math.abs(offsetMin);
    const offset = `${sign}${String(Math.floor(abs / 60)).padStart(2, "0")}:${String(abs % 60).padStart(2, "0")}`;
    expect(row.device_time.endsWith(offset)).toBe(true);
    expect(row.time_zone).toBe(canonicalZone(Intl.DateTimeFormat().resolvedOptions().timeZone));
  });

  it("logEvent adds every PRD 8.2 field: Node fallbacks are online true, standalone false, theme light", async () => {
    vi.stubGlobal("navigator", undefined);
    vi.stubGlobal("matchMedia", undefined);
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(row.online).toBe(true);
    expect(row.standalone).toBe(false);
    expect(row.theme).toBe("light");
  });

  it("logEvent adds every PRD 8.2 field: online, standalone and theme follow navigator and matchMedia", async () => {
    vi.stubGlobal("navigator", { onLine: false, standalone: true });
    vi.stubGlobal("matchMedia", (q: string) => ({
      matches: q.includes("prefers-color-scheme: dark"),
      media: q,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(row.online).toBe(false);
    expect(row.standalone).toBe(true);
    expect(row.theme).toBe("dark");
  });

  it("logEvent adds every PRD 8.2 field: standalone is true when display-mode standalone matches", async () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("matchMedia", (q: string) => ({
      matches: q.includes("display-mode: standalone"),
      media: q,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    const { logEvent } = await freshEvents();
    const row = await logEvent("card_shown", CARD_SHOWN);
    expect(row.standalone).toBe(true);
    expect(row.theme).toBe("light");
    expect(row.online).toBe(true);
  });

  it("logEvent adds every PRD 8.2 field: edition_date is null until set, then the set date, never the clock's", async () => {
    const { logEvent, setEventEditionDate } = await freshEvents();
    const before = await logEvent("app_open", { first_run: true, standalone: false });
    expect(before.edition_date).toBeNull();

    setEventEditionDate("2026-12-11");
    // Cross IST midnight: the deck's loaded edition date is kept, not recomputed.
    vi.setSystemTime(new Date("2026-12-11T19:00:00.000Z")); // 12 Dec 00:30 IST
    const after = await logEvent("card_shown", CARD_SHOWN);
    expect(after.edition_date).toBe("2026-12-11");

    setEventEditionDate(null);
    const cleared = await logEvent("app_background", { foreground_seconds: 5 });
    expect(cleared.edition_date).toBeNull();
  });

  it("logEvent adds every PRD 8.2 field: the name and the event's own fields are kept, nested and unchanged", async () => {
    const { logEvent } = await freshEvents();
    const samples: { [N in EventName]?: EventFields[N] } = {
      card_shown: CARD_SHOWN,
      card_advance: { story_id: "0000000000000001", from_position: 1, method: "swipe", dwell_ms: 1234, flipped: true },
      edition_retry: { trigger: "timer", result: "still_missing" },
      install_hint_shown: {},
      export: { event_count: 3 },
    };
    for (const [name, fields] of Object.entries(samples)) {
      const row = await logEvent(name as EventName, fields as never);
      expect(row.name).toBe(name);
      expect(row.fields).toEqual(fields);
    }
    const stored = await rawEvents();
    expect(stored.map((r) => r.name).sort()).toEqual(Object.keys(samples).sort());
    for (const r of stored) expect(r.fields).toEqual(samples[r.name as EventName]);
  });

  it("logEvent adds every PRD 8.2 field: each call appends exactly one row and never changes earlier rows", async () => {
    const { logEvent } = await freshEvents();
    const first = await logEvent("card_shown", CARD_SHOWN);
    expect(await rawEvents()).toEqual([first]);
    vi.setSystemTime(new Date(NOW.getTime() + 1000));
    const second = await logEvent("card_shown", CARD_SHOWN);
    expect(await rawEvents()).toEqual([first, second]);
  });
});

describe("H6 install id is a random UUID made once and kept", () => {
  it("install id is a random UUID made once and kept: getInstallId is a v4 UUID", async () => {
    const { getInstallId } = await freshEvents();
    expect(await getInstallId()).toMatch(UUID_V4);
  });

  it("install id is a random UUID made once and kept: every event carries the same install id", async () => {
    const { getInstallId, logEvent } = await freshEvents();
    const a = await logEvent("app_open", { first_run: true, standalone: false });
    const b = await logEvent("card_shown", CARD_SHOWN);
    expect(a.install_id).toMatch(UUID_V4);
    expect(b.install_id).toBe(a.install_id);
    expect(await getInstallId()).toBe(a.install_id);
    for (const r of await rawEvents()) expect(r.install_id).toBe(a.install_id);
  });

  it("install id is a random UUID made once and kept: it survives an app restart", async () => {
    const first = await freshEvents();
    const row = await first.logEvent("app_open", { first_run: true, standalone: false });
    const again = await first.getInstallId();
    expect(again).toBe(row.install_id);

    const restarted = await freshEvents();
    expect(await restarted.getInstallId()).toBe(row.install_id);
    const later = await restarted.logEvent("app_open", { first_run: false, standalone: false });
    expect(later.install_id).toBe(row.install_id);
  });

  // Contract (app/tests/README.md): no settings store; the install id lives only in stored
  // events. So within one session an id read before the first event is the one that event
  // carries; across a restart with no events, no persistence is promised (not asserted).
  it("install id is a random UUID made once and kept: an id read before any event is the one events carry later", async () => {
    const { getInstallId, logEvent } = await freshEvents();
    const id = await getInstallId();
    expect(await getInstallId()).toBe(id);
    const row = await logEvent("app_open", { first_run: true, standalone: false });
    expect(row.install_id).toBe(id);
  });

  it("install id is a random UUID made once and kept: a fresh install gets a different id", async () => {
    const one = await freshEvents();
    const a = await one.getInstallId();
    globalThis.indexedDB = new IDBFactory();
    const two = await freshEvents();
    const b = await two.getInstallId();
    expect(a).toMatch(UUID_V4);
    expect(b).toMatch(UUID_V4);
    expect(b).not.toBe(a);
  });

  it("install id is a random UUID made once and kept: it is not the event id of any row", async () => {
    const { logEvent } = await freshEvents();
    const a = await logEvent("app_open", { first_run: true, standalone: false });
    const b = await logEvent("card_shown", CARD_SHOWN);
    expect([a.event_id, b.event_id]).not.toContain(a.install_id);
  });
});

describe("canonicalZone", () => {
  it("maps the Asia/Calcutta alias to Asia/Kolkata and leaves other zones alone", () => {
    expect(canonicalZone("Asia/Calcutta")).toBe("Asia/Kolkata");
    expect(canonicalZone("Asia/Kolkata")).toBe("Asia/Kolkata");
    expect(canonicalZone("Europe/London")).toBe("Europe/London");
  });
});
