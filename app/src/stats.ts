// The stats screen's numbers (PRD sections 4.4, 8.3, 8.4), computed from raw
// events at view time and nowhere else.
import type { EventRecord } from "./events";
import { istDate } from "./time";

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
  const sorted = [...events].sort((a, b) => a.ts - b.ts || a.event_id.localeCompare(b.event_id));
  const byDate = new Map<string, EventRecord[]>();
  for (const e of sorted) {
    if (!e.edition_date) continue;
    const list = byDate.get(e.edition_date) ?? [];
    list.push(e);
    byDate.set(e.edition_date, list);
  }

  const opened = new Set<string>();
  const finished = new Set<string>();
  const minutes: number[] = [];
  for (const [date, list] of byDate) {
    const start = list.findIndex((e) => e.name === "card_shown");
    if (start < 0) continue;
    opened.add(date);
    const end = list.findIndex((e, i) => i > start && e.name === "end_card_shown");
    if (end < 0) continue;
    finished.add(date);
    let ms = 0;
    for (let i = start + 1; i <= end; i++) ms += Math.min(list[i].ts - list[i - 1].ts, GAP_CAP_MS);
    minutes.push(ms / 60_000);
  }

  const firstEdition = [...opened].sort()[0] ?? null;
  const dots: Stats["dots"] = [];
  if (firstEdition) {
    for (let i = 0; i < DAYS; i++) {
      const date = addDays(firstEdition, i);
      const state: DotState =
        date > today ? "upcoming" : finished.has(date) ? "finished" : opened.has(date) ? "opened" : "missed";
      dots.push({ date, state });
    }
  }

  const exports = sorted.filter((e) => e.name === "export");
  return {
    first_edition_date: firstEdition,
    opened_mornings: opened.size,
    finished_editions: finished.size,
    median_minutes: minutes.length ? Math.round(median(minutes) * 10) / 10 : null,
    dots,
    earliest_event_date: sorted.length ? istDate(new Date(sorted[0].ts)) : null,
    last_export_date: exports.length ? istDate(new Date(exports[exports.length - 1].ts)) : null,
  };
}

const DAYS = 21;
const GAP_CAP_MS = 2 * 60_000;

function median(values: number[]): number {
  const v = [...values].sort((a, b) => a - b);
  const mid = Math.floor(v.length / 2);
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
}

/** YYYY-MM-DD plus n calendar days (zone-free: done in UTC on the date itself). */
function addDays(date: string, n: number): string {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
