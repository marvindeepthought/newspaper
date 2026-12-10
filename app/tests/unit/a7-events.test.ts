// A7 builder unit tests: the deck's dwell time and activeSeconds when a
// screen_view and an app_background share a millisecond.
import { describe, expect, it } from "vitest";
import { dwellMs } from "../../src/Deck";
import { activeSeconds } from "../../src/deck-logic";
import type { EventRecord } from "../../src/events";

function ev(name: string, ts: number): EventRecord {
  return { name, ts, edition_date: "2026-12-11", fields: {} } as unknown as EventRecord;
}

describe("dwellMs", () => {
  it("adds the running stretch while in view and only the banked time while out of view", () => {
    expect(dwellMs({ ms: 0, since: 1000 }, 4000)).toBe(3000);
    expect(dwellMs({ ms: 2500, since: null }, 99_000)).toBe(2500);
    expect(dwellMs({ ms: 2500, since: 10_000 }, 11_000)).toBe(3500);
    expect(dwellMs({ ms: 0, since: 5000 }, 4000)).toBe(0);
  });
});

describe("activeSeconds with screen_view and app_background at the same ms", () => {
  const t0 = 1_000_000;
  it("skips the background gap whichever order the rows are stored in", () => {
    const tail = [ev("card_shown", t0 + 600_000)];
    const a = [ev("card_shown", t0), ev("screen_view", t0 + 30_000), ev("app_background", t0 + 30_000), ...tail];
    const b = [ev("card_shown", t0), ev("app_background", t0 + 30_000), ev("screen_view", t0 + 30_000), ...tail];
    expect(activeSeconds(a, "2026-12-11", t0 + 600_000)).toBe(30);
    expect(activeSeconds(b, "2026-12-11", t0 + 600_000)).toBe(30);
  });
});
