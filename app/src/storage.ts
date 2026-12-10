// Reads and writes on the edition and saved stores, and reads of the events
// store (TDD sections 4 and 5). The edition store and the events reads are
// built (A1a); A4 adds the persistence request and the earliest stored event
// date; the saved store stays a stub for A3.
import type { Edition, Story } from "./edition";
import { openDb, STORES, type SavedRecord } from "./db";
import { logEvent, type EventRecord } from "./events";
import { istDate } from "./time";

/** The edition stored for this IST date, if any. Never fetches. */
export async function getStoredEdition(editionDate: string): Promise<Edition | undefined> {
  const db = await openDb();
  return (await db.get(STORES.edition, editionDate))?.edition;
}

/** Stores the day's edition (first load only; an existing date is kept) and deletes older days. */
export async function putEdition(edition: Edition): Promise<void> {
  const db = await openDb();
  const tx = db.transaction(STORES.edition, "readwrite");
  // Version pinning (PRD section 5.3): the first version stored for a date is kept.
  if (!(await tx.store.get(edition.edition_date))) {
    await tx.store.add({ edition_date: edition.edition_date, edition, loaded_at: Date.now() });
  }
  // Older days are deleted; the date keys sort as strings.
  await tx.store.delete(IDBKeyRange.upperBound(edition.edition_date, true));
  await tx.done;
}

/** Saves a card. Saving an already-saved story keeps one row. */
export function saveStory(story: Story, editionDate: string, position: number): Promise<SavedRecord> {
  void story;
  void editionDate;
  void position;
  throw new Error("not implemented");
}

/** Removes one saved story; resolves with the removed row (for Undo), or undefined. */
export function unsaveStory(storyId: string): Promise<SavedRecord | undefined> {
  void storyId;
  throw new Error("not implemented");
}

/** Puts back a row removed by unsaveStory (Undo), with its original saved_at. */
export function restoreSaved(record: SavedRecord): Promise<void> {
  void record;
  throw new Error("not implemented");
}

/** Saved items, newest saved_at first. */
export function listSaved(): Promise<SavedRecord[]> {
  throw new Error("not implemented");
}

/** Empties the saved store; resolves with how many rows were removed. */
export function clearSaved(): Promise<number> {
  throw new Error("not implemented");
}

/** Every stored event, oldest first by ts. Read-only. */
export async function getEvents(): Promise<EventRecord[]> {
  const db = await openDb();
  return db.getAllFromIndex(STORES.events, "ts");
}

/** Events as JSON Lines: one EventRecord per line, in the order given, with a trailing newline ("" for none). */
export function toJsonl(events: readonly EventRecord[]): string {
  return events.map((e) => JSON.stringify(e) + "\n").join("");
}

/** Every stored event as JSON Lines (one EventRecord per line, oldest first, trailing newline). */
export async function exportEventsJsonl(): Promise<string> {
  return toJsonl(await getEvents());
}

let persisting: Promise<boolean | undefined> | null = null;

async function askPersist(): Promise<boolean> {
  const storage = typeof navigator === "undefined" ? undefined : navigator.storage;
  if (typeof storage?.persist !== "function") return false;
  try {
    return (await storage.persist()) === true;
  } catch {
    return false;
  }
}

/**
 * TDD 5: on first run (no `storage_persist` event stored yet) calls
 * `navigator.storage.persist()` once and logs `storage_persist` {granted}.
 * Later runs do nothing. Without the API, or if it throws, logs granted false.
 * Resolves with the answer logged now, or undefined when it was already logged.
 */
export function requestPersistenceOnFirstRun(): Promise<boolean | undefined> {
  persisting ??= (async () => {
    const db = await openDb();
    const asked = await db.transaction(STORES.events).store.index("name").count("storage_persist");
    if (asked > 0) return undefined;
    const granted = await askPersist();
    await logEvent("storage_persist", { granted });
    return granted;
  })().finally(() => {
    persisting = null;
  });
  return persisting;
}

/** IST date (YYYY-MM-DD) of the earliest stored event by ts, or null with no events. Read-only. */
export async function getEarliestEventDate(): Promise<string | null> {
  const db = await openDb();
  const first = await db.transaction(STORES.events).store.index("ts").openCursor();
  return first ? istDate(new Date(first.value.ts)) : null;
}
