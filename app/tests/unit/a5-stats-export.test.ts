// A5 criteria (docs/issues.md): "Unit (H6's stats fixture): the 21 dots show
// finished, opened and missed correctly; the earliest stored event date and last
// export date show; with no events, the PRD 4.4 empty-state text." Plus the
// export file, the export event and the reminder's day count (PRD 4.2, 4.4;
// app/tests/README.md "Behaviour the tests may rely on").
import "fake-indexeddb/auto";
import { readFileSync } from "node:fs";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeDb, openDb, STORES } from "../../src/db";
import type { EventRecord } from "../../src/events";
import { daysSinceExport, EXPORT_REMINDER_DAYS, exportEvents, exportFileName, exportReminderDays, exportReminderText } from "../../src/export";
import { computeStats, type Stats } from "../../src/stats";
import { STATS_EMPTY_TEXT, statsDisplay } from "../../src/Stats";
import { exportEventsJsonl, getEvents, toJsonl } from "../../src/storage";

const dir = new URL("../fixtures/stats/", import.meta.url);
const fixture = readFileSync(new URL("events.jsonl", dir), "utf8")
  .split("\n")
  .filter(Boolean)
  .map((l) => JSON.parse(l) as EventRecord);
const expected = JSON.parse(readFileSync(new URL("expected.json", dir), "utf8")) as { today: string; stats: Stats };

/** A stored row at an IST time, e.g. "2026-12-03T08:00:00". */
function row(n: number, name: EventRecord["name"], ist: string, fields: Record<string, unknown> = {}): EventRecord {
  const ts = Date.parse(`${ist}+05:30`);
  return {
    event_id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    install_id: "7f3c2a10-5b4e-4c6d-9a8b-1e2f3a4b5c6d",
    app_version: "0.0.0",
    edition_date: null,
    device_time: `${ist}.000+05:30`,
    time_zone: "Asia/Kolkata",
    online: true,
    standalone: true,
    theme: "light",
    name,
    ts,
    fields,
  } as EventRecord;
}

const at = (ist: string) => new Date(Date.parse(`${ist}+05:30`));

describe("A5 stats screen (H6's stats fixture)", () => {
  const shown = statsDisplay(computeStats(fixture, expected.today));

  it("shows 5 opened, 3 finished and a median of 8 minutes", () => {
    expect(shown.empty).toBe(false);
    expect([shown.opened, shown.finished, shown.median]).toEqual(["5", "3", "8"]);
  });

  it("shows 21 dots from the first edition: finished, opened and missed, then upcoming", () => {
    expect(shown.dots).toHaveLength(21);
    expect(shown.dots.map(({ date, state }) => ({ date, state }))).toEqual(expected.stats.dots);
    expect(shown.dots.slice(0, 7).map((d) => d.state)).toEqual([
      "finished",
      "opened",
      "missed",
      "finished",
      "opened",
      "missed",
      "finished",
    ]);
    // Each dot has a text label, so the row reads without colour.
    expect(shown.dots[0].label).toBe("2026-12-11: finished");
    expect(shown.dots[2].label).toBe("2026-12-13: missed");
  });

  it("shows the earliest stored event and the last export dates", () => {
    expect(shown.earliest).toBe("2026-12-11");
    expect(shown.lastExport).toBe("2026-12-14");
  });

  it("with no events, shows the PRD 4.4 empty-state text, Never for both dates and no dots", () => {
    const empty = statsDisplay(computeStats([], "2026-12-11"));
    expect(empty.empty).toBe(true);
    expect(STATS_EMPTY_TEXT).toBe("No mornings yet. Stats start with your first edition.");
    expect(empty.dots).toEqual([]);
    expect(empty.median).toBe("–");
    expect([empty.earliest, empty.lastExport]).toEqual(["Never", "Never"]);
  });

  it("a half-minute median keeps one decimal", () => {
    expect(statsDisplay({ ...expected.stats, median_minutes: 7.5 }).median).toBe("7.5");
  });
});

describe("A5 export reminder", () => {
  const today = at("2026-12-11T07:30:00");

  it("counts IST days since the last export: 8 days shows, 6 does not", () => {
    const eight = [row(1, "app_open", "2026-12-03T07:30:00"), row(2, "export", "2026-12-03T08:00:00", { event_count: 1 })];
    expect(daysSinceExport(eight, today)).toBe(8);
    expect(exportReminderDays(eight, today)).toBe(8);
    const six = [row(1, "app_open", "2026-12-05T07:30:00"), row(2, "export", "2026-12-05T08:00:00", { event_count: 1 })];
    expect(daysSinceExport(six, today)).toBe(6);
    expect(exportReminderDays(six, today)).toBeNull();
  });

  it("shows from exactly 7 days, counted from the earliest event when never exported", () => {
    expect(EXPORT_REMINDER_DAYS).toBe(7);
    expect(exportReminderDays([row(1, "app_open", "2026-12-04T07:30:00")], today)).toBe(7);
    expect(exportReminderDays([row(1, "app_open", "2026-12-05T07:30:00")], today)).toBeNull();
    expect(daysSinceExport([], today)).toBeNull();
  });

  it("uses the latest export, in any input order", () => {
    const rows = [
      row(3, "export", "2026-12-10T08:00:00", { event_count: 2 }),
      row(1, "app_open", "2026-11-01T07:30:00"),
      row(2, "export", "2026-11-02T08:00:00", { event_count: 1 }),
    ];
    expect(daysSinceExport(rows, today)).toBe(1);
  });

  it("counts calendar days in IST, not 24-hour periods or the device zone", () => {
    // 23:30 IST on 3 Dec is 18:00 UTC; at 00:30 IST on 11 Dec that is 8 IST days.
    const rows = [row(1, "export", "2026-12-03T23:30:00", { event_count: 1 })];
    expect(daysSinceExport(rows, at("2026-12-11T00:30:00"))).toBe(8);
    expect(daysSinceExport(rows, at("2026-12-10T23:59:00"))).toBe(7);
  });

  it("has the contract's text", () => {
    expect(exportReminderText(8)).toBe("Export your stats (last export 8 days ago)");
  });
});

describe("A5 export file and event", () => {
  beforeEach(() => {
    globalThis.indexedDB = new IDBFactory();
  });
  afterEach(() => {
    closeDb();
    vi.unstubAllGlobals();
  });

  async function seed(rows: EventRecord[]) {
    const db = await openDb();
    for (const r of rows) await db.add(STORES.events, r);
  }

  function stubShare(share: (data: ShareData) => Promise<void>) {
    const got: ShareData[] = [];
    vi.stubGlobal("navigator", {
      onLine: true,
      canShare: () => true,
      share: async (data: ShareData) => {
        got.push(data);
        await share(data);
      },
    });
    return got;
  }

  const seeded = [row(2, "export", "2026-12-05T08:00:00", { event_count: 1 }), row(1, "app_open", "2026-12-04T07:30:00")];

  it("JSON Lines: one stored event per line, oldest first, exactly as stored, trailing newline", async () => {
    await seed(seeded);
    const text = await exportEventsJsonl();
    expect(text.endsWith("\n")).toBe(true);
    const lines = text.trimEnd().split("\n").map((l) => JSON.parse(l) as EventRecord);
    expect(lines).toEqual([seeded[1], seeded[0]]);
    expect(toJsonl([])).toBe("");
  });

  it("names the file by the IST date", () => {
    expect(exportFileName(at("2026-12-11T00:10:00"))).toBe("newspaper-events-2026-12-11.jsonl");
  });

  it("shares one text/plain file of every stored event, then logs export with event_count", async () => {
    await seed(seeded);
    const got = stubShare(async () => {});
    await expect(exportEvents(at("2026-12-11T07:30:00"))).resolves.toBe("exported");
    expect(got).toHaveLength(1);
    const files = got[0].files ?? [];
    expect(files).toHaveLength(1);
    expect(files[0].name).toBe("newspaper-events-2026-12-11.jsonl");
    expect(files[0].type).toBe("text/plain");
    expect(await files[0].text()).toBe(toJsonl([seeded[1], seeded[0]]));
    const after = await getEvents();
    expect(after).toHaveLength(3);
    expect(after[2].name).toBe("export");
    expect(after[2].fields).toEqual({ event_count: 2 });
  });

  it("a cancelled share sheet logs nothing", async () => {
    await seed(seeded);
    stubShare(() => Promise.reject(new DOMException("cancelled", "AbortError")));
    await expect(exportEvents()).resolves.toBe("cancelled");
    expect(await getEvents()).toHaveLength(2);
  });

  it("a failed share logs one client_error, not export", async () => {
    await seed(seeded);
    stubShare(() => Promise.reject(new DOMException("no gesture", "NotAllowedError")));
    await expect(exportEvents()).resolves.toBe("failed");
    const after = await getEvents();
    expect(after.map((e) => e.name)).toEqual(["app_open", "export", "client_error"]);
    expect(after[2].fields).toEqual({ where: "export", message: "no gesture" });
  });

  it("without a share sheet for files, downloads the file and logs export", async () => {
    await seed(seeded);
    vi.stubGlobal("navigator", { onLine: true, share: async () => {}, canShare: () => false });
    const clicked: { href: string; download: string }[] = [];
    const a = {
      href: "",
      download: "",
      hidden: false,
      click() {
        clicked.push({ href: this.href, download: this.download });
      },
      remove() {},
    };
    vi.stubGlobal("document", { createElement: () => a, body: { append() {} } });
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    await expect(exportEvents(at("2026-12-11T07:30:00"))).resolves.toBe("exported");
    expect(clicked).toEqual([{ href: "blob:x", download: "newspaper-events-2026-12-11.jsonl" }]);
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect((await getEvents()).at(-1)?.fields).toEqual({ event_count: 2 });
    vi.restoreAllMocks();
  });
});
