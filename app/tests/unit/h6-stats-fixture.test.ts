// H6 criterion (last part): "a shared stats fixture (3 finished, 2 opened, 2 missed)
// in `fixtures/stats/` that P10 also uses". Contract: app/tests/README.md
// "Shared stats fixture" and the Stats type in src/stats.ts.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { EventRecord } from "../../src/events";
import { computeStats, type Stats } from "../../src/stats";

const dir = new URL("../fixtures/stats/", import.meta.url);
const lines = readFileSync(new URL("events.jsonl", dir), "utf8").split("\n").filter(Boolean);
const events = lines.map((l) => JSON.parse(l) as EventRecord);
const expected = JSON.parse(readFileSync(new URL("expected.json", dir), "utf8")) as { today: string; stats: Stats };

const ROW_KEYS = [
  "app_version",
  "device_time",
  "edition_date",
  "event_id",
  "fields",
  "install_id",
  "name",
  "online",
  "standalone",
  "theme",
  "time_zone",
  "ts",
].sort();

describe("H6 shared stats fixture", () => {
  it("stats fixture (3 finished, 2 opened, 2 missed): computeStats returns expected.json", () => {
    expect(computeStats(events, expected.today)).toEqual(expected.stats);
  });

  it("stats fixture (3 finished, 2 opened, 2 missed): computeStats does not depend on input order", () => {
    const shuffled = [...events].reverse();
    expect(computeStats(shuffled, expected.today)).toEqual(expected.stats);
  });

  it("stats fixture (3 finished, 2 opened, 2 missed): the file is a valid export with the right mornings (fixture check, green once committed)", () => {
    // Export format: one EventRecord per line, exactly the PRD 8.2 context plus name, ts, fields.
    for (const e of events) expect(Object.keys(e).sort()).toEqual(ROW_KEYS);
    expect(new Set(events.map((e) => e.event_id)).size).toBe(events.length);
    const byDate = (name: string) =>
      new Set(events.filter((e) => e.name === name && e.edition_date).map((e) => e.edition_date as string));
    const shown = byDate("card_shown");
    const finished = byDate("end_card_shown");
    expect([...finished].sort()).toEqual(["2026-12-11", "2026-12-14", "2026-12-17"]);
    expect([...shown].filter((d) => !finished.has(d)).sort()).toEqual(["2026-12-12", "2026-12-15"]);
    const days = ["2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17"];
    expect(days.filter((d) => !shown.has(d))).toEqual(["2026-12-13", "2026-12-16"]);
  });
});
