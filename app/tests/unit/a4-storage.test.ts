// A4 criteria (docs/issues.md): "Unit: first run calls persist once and logs the
// result; later runs don't." and "Unit: earliest stored event date is computed
// from the events store." Event `storage_persist` {granted}: PRD 8.1 (Locked 9 Dec).
// A "restart" is a fresh module copy over the same fake IndexedDB.
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Modules = {
  storage: typeof import("../../src/storage");
  events: typeof import("../../src/events");
  db: typeof import("../../src/db");
};

async function restart(): Promise<Modules> {
  vi.resetModules();
  return {
    storage: await import("../../src/storage"),
    events: await import("../../src/events"),
    db: await import("../../src/db"),
  };
}

function stubPersist(answer: boolean | (() => Promise<boolean>)) {
  const persist = vi.fn(typeof answer === "function" ? answer : () => Promise.resolve(answer));
  vi.stubGlobal("navigator", { onLine: true, storage: { persist } });
  return persist;
}

async function storedNames(m: Modules): Promise<string[]> {
  const db = await m.db.openDb();
  const rows = await db.getAll(m.db.STORES.events);
  return rows.sort((a, b) => a.ts - b.ts).map((r) => r.name);
}

let current: Modules | null = null;

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
});

afterEach(() => {
  current?.db.closeDb();
  current = null;
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("A4 persistence request", () => {
  it.each([true, false])("first run calls persist once and logs granted %s", async (answer) => {
    const persist = stubPersist(answer);
    current = await restart();
    await expect(current.storage.requestPersistenceOnFirstRun()).resolves.toBe(answer);
    expect(persist).toHaveBeenCalledTimes(1);
    const db = await current.db.openDb();
    const rows = await db.getAll(current.db.STORES.events);
    expect(rows).toHaveLength(1);
    expect(rows[0].name).toBe("storage_persist");
    expect(rows[0].fields).toEqual({ granted: answer });
  });

  it("later runs don't call persist or log again", async () => {
    const persist = stubPersist(true);
    current = await restart();
    await current.storage.requestPersistenceOnFirstRun();
    current.db.closeDb();

    for (let run = 0; run < 2; run++) {
      current = await restart();
      await expect(current.storage.requestPersistenceOnFirstRun()).resolves.toBeUndefined();
      current.db.closeDb();
    }
    current = await restart();
    expect(persist).toHaveBeenCalledTimes(1);
    expect(await storedNames(current)).toEqual(["storage_persist"]);
  });

  it("other events alone don't count as having asked", async () => {
    const persist = stubPersist(true);
    current = await restart();
    await current.events.logEvent("app_open", { first_run: true, standalone: false });
    await current.storage.requestPersistenceOnFirstRun();
    expect(persist).toHaveBeenCalledTimes(1);
    // Both events can share a millisecond, so compare as a set, not by ts order.
    expect((await storedNames(current)).sort()).toEqual(["app_open", "storage_persist"]);
  });

  it("two calls at once still ask once", async () => {
    const persist = stubPersist(true);
    current = await restart();
    await Promise.all([current.storage.requestPersistenceOnFirstRun(), current.storage.requestPersistenceOnFirstRun()]);
    await current.storage.requestPersistenceOnFirstRun();
    expect(persist).toHaveBeenCalledTimes(1);
    expect(await storedNames(current)).toEqual(["storage_persist"]);
  });

  it("logs granted false when persist throws or the API is missing", async () => {
    stubPersist(() => Promise.reject(new Error("no")));
    current = await restart();
    await expect(current.storage.requestPersistenceOnFirstRun()).resolves.toBe(false);
    current.db.closeDb();

    globalThis.indexedDB = new IDBFactory();
    vi.stubGlobal("navigator", { onLine: true });
    current = await restart();
    await expect(current.storage.requestPersistenceOnFirstRun()).resolves.toBe(false);
    const db = await current.db.openDb();
    const rows = await db.getAll(current.db.STORES.events);
    expect(rows.map((r) => [r.name, r.fields])).toEqual([["storage_persist", { granted: false }]]);
  });
});

describe("A4 earliest stored event date", () => {
  it("is null with no events", async () => {
    current = await restart();
    await expect(current.storage.getEarliestEventDate()).resolves.toBeNull();
  });

  it("is the IST date of the event with the smallest ts, whatever the insert order", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    current = await restart();
    // Stored out of order: 12 Dec 08:00 IST, 10 Dec 23:30 IST, 11 Dec 07:30 IST.
    vi.setSystemTime(new Date("2026-12-12T02:30:00.000Z"));
    await current.events.logEvent("app_open", { first_run: true, standalone: false });
    vi.setSystemTime(new Date("2026-12-10T18:00:00.000Z"));
    await current.events.logEvent("app_open", { first_run: false, standalone: false });
    vi.setSystemTime(new Date("2026-12-11T02:00:00.000Z"));
    await current.events.logEvent("app_open", { first_run: false, standalone: false });
    await expect(current.storage.getEarliestEventDate()).resolves.toBe("2026-12-10");
  });

  it("uses the IST date, not UTC", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    current = await restart();
    // 10 Dec 2026 19:00 UTC = 11 Dec 00:30 IST.
    vi.setSystemTime(new Date("2026-12-10T19:00:00.000Z"));
    await current.events.logEvent("app_open", { first_run: true, standalone: false });
    await expect(current.storage.getEarliestEventDate()).resolves.toBe("2026-12-11");
  });
});
