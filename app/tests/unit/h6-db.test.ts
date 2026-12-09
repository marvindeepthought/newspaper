// H6 goal and contract: "the three IndexedDB stores" (TDD section 4; app/tests/README.md "IndexedDB").
// openDb creates database `newspaper` version 1 with exactly three stores.
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
  vi.resetModules();
});

describe("H6 IndexedDB layout", () => {
  it("three IndexedDB stores: openDb creates newspaper v1 with edition, saved and events only", async () => {
    const { openDb, DB_NAME, DB_VERSION, STORES } = await import("../../src/db");
    expect(DB_NAME).toBe("newspaper");
    expect(DB_VERSION).toBe(1);
    expect(Object.values(STORES).sort()).toEqual(["edition", "events", "saved"]);

    const db = await openDb();
    expect(db.name).toBe("newspaper");
    expect(db.version).toBe(1);
    expect([...db.objectStoreNames].sort()).toEqual(["edition", "events", "saved"]);

    const tx = db.transaction(["edition", "saved", "events"]);
    const edition = tx.objectStore("edition");
    expect(edition.keyPath).toBe("edition_date");
    expect([...edition.indexNames]).toEqual([]);

    const saved = tx.objectStore("saved");
    expect(saved.keyPath).toBe("story_id");
    expect([...saved.indexNames]).toEqual(["saved_at"]);
    expect(saved.index("saved_at").keyPath).toBe("saved_at");

    const events = tx.objectStore("events");
    expect(events.keyPath).toBe("event_id");
    expect([...events.indexNames].sort()).toEqual(["name", "ts"]);
    expect(events.index("ts").keyPath).toBe("ts");
    expect(events.index("name").keyPath).toBe("name");
    await tx.done;
  });

  it("three IndexedDB stores: openDb is cached until closeDb, then opens a new connection", async () => {
    const { openDb, closeDb } = await import("../../src/db");
    const a = await openDb();
    const b = await openDb();
    expect(b).toBe(a);
    closeDb();
    // After closeDb a new factory is picked up (the swap tests rely on).
    globalThis.indexedDB = new IDBFactory();
    const c = await openDb();
    expect(c).not.toBe(a);
    expect([...c.objectStoreNames].sort()).toEqual(["edition", "events", "saved"]);
  });
});
