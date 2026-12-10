// A1a builder unit tests: edition fetch, schema checks, version pinning and the
// stored-edition store (docs/issues.md A1a; TDD sections 4 and 8).
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeDb } from "../../src/db";
import type { Edition } from "../../src/edition";
import { lastPosition } from "../../src/App";
import { logEvent, setEventEditionDate } from "../../src/events";
import { FETCH_TIMEOUT_MS, fetchEdition, loadEdition } from "../../src/load";
import { getEvents, getStoredEdition, putEdition } from "../../src/storage";
import { editionError } from "../../src/validate";
import { makeEdition } from "../helpers";

const TODAY = "2026-12-11";

const edition = (opts: Partial<Parameters<typeof makeEdition>[0]> = {}) =>
  makeEdition({ date: TODAY, count: 6, ...opts }) as unknown as Edition;

type Answer = number | { body: string } | "network";
function stubFetch(answer: Answer | ((url: string) => Answer)) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fn = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const a = typeof answer === "function" ? answer(url) : answer;
    if (a === "network") throw new TypeError("Failed to fetch");
    if (typeof a === "number") return new Response("Not found", { status: a });
    return new Response(a.body, { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}
const json = (v: unknown) => ({ body: JSON.stringify(v) });

beforeEach(() => {
  closeDb();
  globalThis.indexedDB = new IDBFactory();
  setEventEditionDate(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("editionError (the schema in code)", () => {
  it("accepts a schema-valid edition", () => {
    expect(editionError(edition())).toBeNull();
    expect(editionError({ ...edition(), stories: [] })).toBeNull();
  });

  it("refuses an unknown schema_version, extra or missing fields, and schema limits", () => {
    const e = edition();
    expect(editionError({ ...e, schema_version: 2 })).toMatch(/schema_version/);
    expect(editionError({ ...e, extra: 1 })).toMatch(/unexpected extra/);
    const { published_at: _drop, ...noPublished } = e;
    void _drop;
    expect(editionError(noPublished)).toMatch(/missing published_at/);
    expect(editionError(makeEdition({ date: TODAY, count: 21 }))).toBe("stories");
    expect(editionError({ ...e, edition_date: "2026-13-01" })).toBe("edition_date");
    const bad = (patch: Record<string, unknown>) => ({ ...e, stories: [{ ...e.stories[0], ...patch }] });
    expect(editionError(bad({ id: "xyz" }))).toMatch(/id/);
    expect(editionError(bad({ headline: "one two three four five six seven eight nine ten eleven twelve thirteen" }))).toMatch(/headline/);
    expect(editionError(bad({ summary: "too short" }))).toMatch(/summary/);
    expect(editionError(bad({ why: null }))).toBeNull();
    expect(editionError(bad({ topic: "Weather" }))).toMatch(/topic/);
    expect(editionError(bad({ score: 11 }))).toMatch(/score/);
    expect(editionError(bad({ sources: [] }))).toMatch(/sources/);
    expect(editionError(bad({ sources: [{ name: "X", url: "javascript:alert(1)" }] }))).toMatch(/url/);
    expect(editionError(null)).toBe("not an object");
  });
});

describe("fetchEdition", () => {
  it("asks for /editions/<date>.json with no HTTP cache", async () => {
    const calls = stubFetch(json(edition()));
    const got = await fetchEdition(TODAY);
    expect(got.status).toBe("ok");
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`/editions/${TODAY}.json`);
    expect(calls[0].init?.cache).toBe("no-store");
  });

  it("a 404 is missing and logs no client_error", async () => {
    stubFetch(404);
    expect(await fetchEdition(TODAY)).toEqual({ status: "missing", reason: "not_found" });
    expect((await getEvents()).filter((e) => e.name === "client_error")).toEqual([]);
  });

  it("a schema-invalid file is treated as missing and logs client_error", async () => {
    stubFetch(json(makeEdition({ date: TODAY, count: 21 })));
    expect(await fetchEdition(TODAY)).toEqual({ status: "missing", reason: "invalid" });
    const errors = (await getEvents()).filter((e) => e.name === "client_error");
    expect(errors).toHaveLength(1);
    expect(errors[0].fields).toMatchObject({ where: "edition_fetch" });
  });

  it("an unknown schema_version is treated as missing (and logged)", async () => {
    stubFetch(json({ ...edition(), schema_version: 2 }));
    expect(await fetchEdition(TODAY)).toEqual({ status: "missing", reason: "invalid" });
    const errors = (await getEvents()).filter((e) => e.name === "client_error");
    expect(errors.map((e) => (e.fields as { message: string }).message)).toEqual([
      "invalid edition file: unknown schema_version 2",
    ]);
  });

  it("unparseable JSON and another date's file are treated as missing", async () => {
    stubFetch({ body: "{not json" });
    expect(await fetchEdition(TODAY)).toEqual({ status: "missing", reason: "invalid" });
    stubFetch(json(makeEdition({ date: "2026-12-10", count: 6 })));
    expect(await fetchEdition(TODAY)).toEqual({ status: "missing", reason: "invalid" });
    expect((await getEvents()).filter((e) => e.name === "client_error")).toHaveLength(2);
  });

  it("a network error is unreachable", async () => {
    stubFetch("network");
    expect(await fetchEdition(TODAY)).toEqual({ status: "unreachable" });
  });

  it("gives up after 3 seconds", async () => {
    expect(FETCH_TIMEOUT_MS).toBe(3000);
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_url: string, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            signal = init?.signal ?? undefined;
            signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
          }),
      ),
    );
    const pending = fetchEdition(TODAY);
    await vi.advanceTimersByTimeAsync(2999);
    expect(signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(await pending).toEqual({ status: "unreachable" });
  });
});

describe("loadEdition and version pinning", () => {
  it("fetches once, stores it, then serves the stored copy with no request", async () => {
    const calls = stubFetch(json(edition({ version: 1 })));
    const first = await loadEdition(TODAY);
    expect(first).toMatchObject({ status: "loaded", fromCache: false });
    expect(calls).toHaveLength(1);

    stubFetch(json(edition({ version: 2, count: 8 })));
    const again = await loadEdition(TODAY);
    expect(again).toMatchObject({ status: "loaded", fromCache: true });
    expect(again.status === "loaded" && again.edition.edition_version).toBe(1);
    expect(fetch).not.toHaveBeenCalled();

    // Rows written in the same millisecond tie on ts, so compare without order.
    const names = (await getEvents()).map((e) => e.name).sort();
    expect(names).toEqual(["edition_load_started", "edition_loaded", "edition_loaded"]);
    const loaded = (await getEvents())
      .filter((e) => e.name === "edition_loaded")
      .map((e) => e.fields as { from_cache: boolean })
      .sort((a, b) => Number(a.from_cache) - Number(b.from_cache));
    expect(loaded[0]).toMatchObject({ edition_date: TODAY, edition_version: 1, card_count: 6, from_cache: false });
    expect(loaded[1]).toMatchObject({ edition_version: 1, from_cache: true });
  });

  it("a missing or invalid file stores nothing", async () => {
    stubFetch(json({ ...edition(), schema_version: 2 }));
    expect(await loadEdition(TODAY)).toEqual({ status: "missing", reason: "invalid" });
    expect(await getStoredEdition(TODAY)).toBeUndefined();
  });

  it("putEdition keeps the first version of a date and deletes older days", async () => {
    await putEdition(makeEdition({ date: "2026-12-10", count: 5 }) as unknown as Edition);
    await putEdition(edition({ version: 1 }));
    await putEdition(edition({ version: 2 }));
    expect((await getStoredEdition(TODAY))?.edition_version).toBe(1);
    expect(await getStoredEdition("2026-12-10")).toBeUndefined();
  });
});

describe("lastPosition (reopen on the last card seen today)", () => {
  it("is the last card_shown position for the date, else 1", async () => {
    expect(await lastPosition(TODAY, 6)).toBe(1);
    vi.useFakeTimers({ toFake: ["Date"] });
    let t = Date.parse(`${TODAY}T07:30:00+05:30`);
    const shown = (position: number) => {
      vi.setSystemTime((t += 1000));
      return logEvent("card_shown", { story_id: "1", edition_version: 1, position, score: 5, topic: "India", is_update: false });
    };
    setEventEditionDate("2026-12-10");
    await shown(5);
    expect(await lastPosition(TODAY, 6)).toBe(1);
    setEventEditionDate(TODAY);
    await shown(2);
    await shown(3);
    expect(await lastPosition(TODAY, 6)).toBe(3);
    expect(await lastPosition(TODAY, 2)).toBe(1);
  });
});
