// Reads and writes on the edition and saved stores, and reads of the events
// store (TDD sections 4 and 5). Contract only (H6 step 0): stubs.
import type { Edition, Story } from "./edition";
import type { SavedRecord } from "./db";
import type { EventRecord } from "./events";

/** The edition stored for this IST date, if any. Never fetches. */
export function getStoredEdition(editionDate: string): Promise<Edition | undefined> {
  void editionDate;
  throw new Error("not implemented");
}

/** Stores the day's edition (first load only; an existing date is kept) and deletes older days. */
export function putEdition(edition: Edition): Promise<void> {
  void edition;
  throw new Error("not implemented");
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
export function getEvents(): Promise<EventRecord[]> {
  throw new Error("not implemented");
}

/** Every stored event as JSON Lines (one EventRecord per line, oldest first, trailing newline). */
export function exportEventsJsonl(): Promise<string> {
  throw new Error("not implemented");
}
