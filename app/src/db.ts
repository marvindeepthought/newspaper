// IndexedDB layout (TDD section 4 "On the phone"; contract in app/tests/README.md).
import { openDB, type DBSchema, type IDBPDatabase } from "idb";
import type { Edition, Story } from "./edition";
import type { EventRecord } from "./events";

export const DB_NAME = "newspaper";
export const DB_VERSION = 1;

/** The three stores, and nothing else. */
export const STORES = { edition: "edition", saved: "saved", events: "events" } as const;

/** `edition` store: keyPath `edition_date`. The edition JSON as first loaded that day. */
export interface EditionRecord {
  edition_date: string;
  edition: Edition;
  /** Epoch ms when it was first stored. */
  loaded_at: number;
}

/** `saved` store: keyPath `story_id`. The card as saved; kept until removed. */
export interface SavedRecord {
  story_id: string;
  story: Story;
  edition_date: string;
  /** 1-based position of the card in its edition when saved. */
  position: number;
  /** Epoch ms when saved; the Saved list is newest first by this. */
  saved_at: number;
}

export interface NewspaperDB extends DBSchema {
  edition: { key: string; value: EditionRecord };
  saved: { key: string; value: SavedRecord; indexes: { saved_at: number } };
  /** Append-only: only `add` is allowed (an ESLint rule enforces it). */
  events: { key: string; value: EventRecord; indexes: { ts: number; name: string } };
}

let cached: Promise<IDBPDatabase<NewspaperDB>> | null = null;

/** Opens (and on first run creates) the database. Cached per page; see closeDb. */
export function openDb(): Promise<IDBPDatabase<NewspaperDB>> {
  if (!cached) {
    const opening = openDB<NewspaperDB>(DB_NAME, DB_VERSION, {
      upgrade(db) {
        db.createObjectStore(STORES.edition, { keyPath: "edition_date" });
        const saved = db.createObjectStore(STORES.saved, { keyPath: "story_id" });
        saved.createIndex("saved_at", "saved_at");
        const events = db.createObjectStore(STORES.events, { keyPath: "event_id" });
        events.createIndex("ts", "ts");
        events.createIndex("name", "name");
      },
    });
    // A failed open is not cached, so the next call tries again.
    opening.catch(() => {
      if (cached === opening) cached = null;
    });
    cached = opening;
  }
  return cached;
}

/** Closes and forgets the cached connection, so tests can swap `indexedDB`. */
export function closeDb(): void {
  const current = cached;
  cached = null;
  if (current) current.then((db) => db.close()).catch(() => {});
}
