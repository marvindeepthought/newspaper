// A2 builder unit tests: gesture meaning and the end card's numbers (src/deck-logic.ts).
import { describe, expect, it } from "vitest";
import { activeSeconds, cardsSeen, classifyGesture } from "../../src/deck-logic";
import type { EventRecord } from "../../src/events";

const W = 300;

describe("classifyGesture", () => {
  it("swipes: left advances, right goes back, by swipe", () => {
    expect(classifyGesture(-60, 5, 250, W)).toEqual({ action: "advance", method: "swipe" });
    expect(classifyGesture(60, -5, 50, W)).toEqual({ action: "back", method: "swipe" });
  });

  it("taps: left third back, middle flip, right third advance", () => {
    expect(classifyGesture(0, 0, 10, W)).toEqual({ action: "back", method: "tap" });
    expect(classifyGesture(2, 3, 150, W)).toEqual({ action: "flip" });
    expect(classifyGesture(0, 0, 290, W)).toEqual({ action: "advance", method: "tap" });
  });

  it("ignores mostly vertical drags, short drags between tap and swipe, and a zero-width card", () => {
    expect(classifyGesture(-60, 80, 150, W)).toBeNull();
    expect(classifyGesture(-30, 0, 150, W)).toBeNull();
    expect(classifyGesture(0, 12, 150, W)).toBeNull();
    expect(classifyGesture(0, 0, 0, 0)).toBeNull();
  });
});

function ev(name: string, ts: number, fields: Record<string, unknown> = {}, edition_date = "2026-12-11"): EventRecord {
  return { name, ts, edition_date, fields } as unknown as EventRecord;
}

describe("cardsSeen", () => {
  it("counts distinct positions shown for the edition date only", () => {
    const events = [
      ev("card_shown", 1, { position: 1 }),
      ev("card_shown", 2, { position: 2 }),
      ev("card_shown", 3, { position: 1 }),
      ev("card_shown", 4, { position: 3 }, "2026-12-10"),
      ev("card_flip", 5, { position: 2 }),
    ];
    expect(cardsSeen(events, "2026-12-11")).toBe(2);
    expect(cardsSeen([], "2026-12-11")).toBe(0);
  });
});

describe("activeSeconds", () => {
  const t0 = 1_000_000;
  it("counts from the first card shown, caps gaps at 2 minutes, and skips background time", () => {
    const events = [
      ev("app_open", t0 - 60_000),
      ev("card_shown", t0),
      ev("card_advance", t0 + 10_000),
      ev("card_shown", t0 + 10_000),
      ev("app_background", t0 + 20_000),
      ev("card_shown", t0 + 3_600_000),
      ev("card_advance", t0 + 3_600_000 + 600_000),
    ];
    // 10 + 0 + 10 + 0 (background) + 120 (capped) + 5 to now
    expect(activeSeconds(events, "2026-12-11", t0 + 3_600_000 + 605_000)).toBe(145);
  });

  it("is 0 with no card shown for the date", () => {
    expect(activeSeconds([ev("app_open", t0)], "2026-12-11", t0 + 5000)).toBe(0);
    expect(activeSeconds([ev("card_shown", t0, {}, "2026-12-10")], "2026-12-11", t0 + 5000)).toBe(0);
  });
});
