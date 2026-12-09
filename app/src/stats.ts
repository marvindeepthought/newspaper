// The stats screen's numbers (PRD sections 4.4, 8.3, 8.4), computed from raw
// events at view time and nowhere else. Contract only (H6 step 0): a stub.
import type { EventRecord } from "./events";

export type DotState = "finished" | "opened" | "missed" | "upcoming";

export interface Stats {
  /** The first edition date with a card_shown, or null when there is none (empty state). */
  first_edition_date: string | null;
  /** Editions with at least one card_shown (finished ones included). */
  opened_mornings: number;
  /** Editions with an end_card_shown. */
  finished_editions: number;
  /** Median minutes per finished edition, to one decimal place; null with none finished. */
  median_minutes: number | null;
  /** Exactly 21 dots from first_edition_date; after `today` they are "upcoming". Empty when first_edition_date is null. */
  dots: { date: string; state: DotState }[];
  /** IST date (YYYY-MM-DD) of the earliest stored event, or null. */
  earliest_event_date: string | null;
  /** IST date of the latest `export` event, or null. */
  last_export_date: string | null;
}

/**
 * Pure: no IndexedDB, no clock. `today` is the IST date (YYYY-MM-DD).
 * Mornings are keyed by each event's `edition_date` context field.
 * Minutes per edition: from the first card_shown to the end_card_shown of that
 * edition date, summing the gaps between consecutive events of that date in ts
 * order, each gap capped at 2 minutes.
 */
export function computeStats(events: readonly EventRecord[], today: string): Stats {
  void events;
  void today;
  throw new Error("not implemented");
}
