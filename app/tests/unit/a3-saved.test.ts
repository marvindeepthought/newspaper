// A3 (docs/issues.md; PRD section 4.3): the saved store behind Save on the card and
// the Saved screen. Save keeps one row, Remove hands back the row for Undo, Undo
// restores it with its saved_at, the list is newest first, Clear all counts.
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeDb } from "../../src/db";
import type { Story } from "../../src/edition";
import { SAVED_EMPTY_TEXT, UNDO_MS, savedDateLabel, screenSeconds } from "../../src/Saved";
import { clearSaved, getSaved, listSaved, restoreSaved, saveStory, unsaveStory } from "../../src/storage";

function story(n: number): Story {
  return {
    id: n.toString(16).padStart(16, "0"),
    topic: "India",
    headline: `Story ${n} headline`,
    summary: `Story ${n} summary`,
    why: `Story ${n} why`,
    sources: [{ name: `Source ${n}`, url: `https://example.com/story-${n}` }],
    score: 10,
    is_update: false,
  } as Story;
}

beforeEach(() => {
  globalThis.indexedDB = new IDBFactory();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-11T07:30:00+05:30"));
});

afterEach(() => {
  closeDb();
  vi.useRealTimers();
});

describe("saved store", () => {
  it("saves a card once, keeping the first saved_at", async () => {
    const first = await saveStory(story(2), "2026-12-11", 2);
    vi.setSystemTime(new Date("2026-12-11T08:00:00+05:30"));
    const again = await saveStory(story(2), "2026-12-11", 2);
    expect(again).toEqual(first);
    expect(await listSaved()).toHaveLength(1);
    expect(await getSaved(story(2).id)).toMatchObject({ story_id: story(2).id, edition_date: "2026-12-11", position: 2 });
  });

  it("lists newest saved first", async () => {
    await saveStory(story(1), "2026-12-10", 1);
    vi.setSystemTime(new Date("2026-12-11T08:00:00+05:30"));
    await saveStory(story(3), "2026-12-11", 3);
    expect((await listSaved()).map((r) => r.story_id)).toEqual([story(3).id, story(1).id]);
  });

  it("unsave hands back the removed row, and Undo puts it back with its saved_at", async () => {
    const saved = await saveStory(story(1), "2026-12-11", 1);
    const removed = await unsaveStory(story(1).id);
    expect(removed).toEqual(saved);
    expect(await listSaved()).toEqual([]);
    expect(await unsaveStory(story(1).id)).toBeUndefined();
    vi.setSystemTime(new Date("2026-12-11T09:00:00+05:30"));
    await restoreSaved(removed!);
    expect(await listSaved()).toEqual([saved]);
  });

  it("clear all empties the store and counts the rows", async () => {
    await saveStory(story(1), "2026-12-11", 1);
    await saveStory(story(2), "2026-12-11", 2);
    expect(await clearSaved()).toBe(2);
    expect(await listSaved()).toEqual([]);
    expect(await clearSaved()).toBe(0);
  });
});

describe("Saved screen rules", () => {
  it("uses the PRD 4.3 empty-state text and a 5-second Undo", () => {
    expect(SAVED_EMPTY_TEXT).toBe("Nothing saved. Tap the bookmark on a card to keep it.");
    expect(UNDO_MS).toBe(5000);
  });

  it("shows the date saved in IST", () => {
    // 23:30 UTC on 10 Dec is 05:00 IST on 11 Dec.
    expect(savedDateLabel(Date.parse("2026-12-10T23:30:00Z"))).toMatch(/^11 Dec 2026$/);
  });

  it("counts whole seconds on the screen, never negative", () => {
    expect(screenSeconds(1000, 13_400)).toBe(12);
    expect(screenSeconds(5000, 1000)).toBe(0);
  });
});
