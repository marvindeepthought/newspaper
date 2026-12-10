// Pure rules behind the deck (PRD sections 3, 4.1 and 4.2; H6 gesture contract in
// app/tests/README.md): what a pointer gesture means, and the end card's numbers.
// No DOM and no IndexedDB here, so Vitest checks them directly.
import type { EventRecord } from "./events";

/** A tap moves under this many px (H6 contract). */
export const TAP_PX = 10;
/** A swipe is a horizontal move of at least this many px, larger than the vertical move. */
export const SWIPE_PX = 50;
/** PRD section 3: any gap over 2 minutes counts as 2 minutes. */
export const MAX_GAP_MS = 2 * 60 * 1000;

export type Gesture = { action: "advance" | "back"; method: "swipe" | "tap" } | { action: "flip" } | null;

/**
 * What a pointerdown/up pair on the card means. `dx`/`dy` are the move from
 * down to up; `x` is where it went down, from the card's left edge; `width` the
 * card's width. Swipe left or tap the right third = advance; swipe right or tap
 * the left third = back; tap the middle third = flip. Anything else does nothing.
 */
export function classifyGesture(dx: number, dy: number, x: number, width: number): Gesture {
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  if (ax >= SWIPE_PX && ax > ay) return { action: dx < 0 ? "advance" : "back", method: "swipe" };
  if (Math.hypot(dx, dy) >= TAP_PX || width <= 0) return null;
  if (x < width / 3) return { action: "back", method: "tap" };
  if (x >= (2 * width) / 3) return { action: "advance", method: "tap" };
  return { action: "flip" };
}

/** Distinct card positions shown for this edition date (from `card_shown`). */
export function cardsSeen(events: readonly EventRecord[], editionDate: string): number {
  const seen = new Set<number>();
  for (const e of events) {
    if (e.name === "card_shown" && e.edition_date === editionDate) {
      seen.add((e as EventRecord<"card_shown">).fields.position);
    }
  }
  return seen.size;
}

/**
 * Foreground seconds from the first card shown for this edition date until `now`
 * (PRD section 3, minutes per edition): the gaps between that date's events,
 * each capped at 2 minutes, with time after an `app_background` not counted.
 */
export function activeSeconds(events: readonly EventRecord[], editionDate: string, now: number): number {
  // At the same ms, app_background sorts last: the screen_view logged as the app
  // leaves shares its time, and the gap after app_background must stay uncounted.
  const bgLast = (e: EventRecord) => (e.name === "app_background" ? 1 : 0);
  const mine = events
    .filter((e) => e.edition_date === editionDate)
    .sort((a, b) => a.ts - b.ts || bgLast(a) - bgLast(b));
  const start = mine.findIndex((e) => e.name === "card_shown");
  if (start < 0) return 0;
  let ms = 0;
  for (let i = start; i < mine.length; i++) {
    if (mine[i].name === "app_background") continue;
    const next = i + 1 < mine.length ? mine[i + 1].ts : now;
    ms += Math.min(Math.max(next - mine[i].ts, 0), MAX_GAP_MS);
  }
  return Math.round(ms / 1000);
}
