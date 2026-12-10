// Reads and writes on the edition and saved stores, and reads of the events
// store (TDD sections 4 and 5). The edition store and the events reads are
// built (A1a); the saved store stays a stub for A3.
import type { Edition, Story } from "./edition";
import { openDb, STORES, type SavedRecord } from "./db";
import type { EventRecord } from "./events";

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

/** Every stored event as JSON Lines (one EventRecord per line, oldest first, trailing newline). */
export function exportEventsJsonl(): Promise<string> {
  throw new Error("not implemented");
}
