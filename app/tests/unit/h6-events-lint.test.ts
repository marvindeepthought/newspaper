// H6 criterion: "an ESLint rule fails on any delete or update call on the events
// store (shown by a planted call)". Contract (app/tests/README.md, "Lint rule"):
// ESLint fails on any call that updates or deletes on the events store (`put`,
// `delete`, `clear`, cursor `update`/`delete`) in `app/src/`.
//
// Each planted file is linted as if it were in app/src/ with the app's own
// eslint.config.js. Every planted file is otherwise clean: its twin with the
// offending call swapped for an allowed one must lint with no messages, so any
// error on the planted file can only come from the events-store rule.
import { ESLint } from "eslint";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const APP_DIR = fileURLToPath(new URL("../..", import.meta.url));
const PLANTED_PATH = `${APP_DIR}src/__planted_events_write__.ts`;

const HEADER = `import type { IDBPDatabase } from "idb";
import { STORES, type NewspaperDB } from "./db";
import type { EventRecord } from "./events";
`;

function fn(body: string): string {
  return `${HEADER}
export async function planted(db: IDBPDatabase<NewspaperDB>, row: EventRecord, id: string): Promise<void> {
  void STORES;
  void row;
  void id;
${body}
}
`;
}

async function lint(code: string): Promise<ESLint.LintResult> {
  const eslint = new ESLint({ cwd: APP_DIR });
  const [result] = await eslint.lintText(code, { filePath: PLANTED_PATH });
  return result;
}

/** [label, planted body, clean twin body]. */
const PLANTED: [string, string, string][] = [
  ["db.put on events", `  await db.put("events", row);`, `  await db.add("events", row);`],
  ["db.put on STORES.events", `  await db.put(STORES.events, row);`, `  await db.add(STORES.events, row);`],
  ["db.delete on events", `  await db.delete("events", id);`, `  await db.get("events", id);`],
  ["db.clear on events", `  await db.clear("events");`, `  await db.count("events");`],
  [
    "objectStore('events').put",
    `  await db.transaction("events", "readwrite").objectStore("events").put(row);`,
    `  await db.transaction("events", "readwrite").objectStore("events").add(row);`,
  ],
  [
    "objectStore('events').delete",
    `  await db.transaction("events", "readwrite").objectStore("events").delete(id);`,
    `  await db.transaction("events", "readonly").objectStore("events").get(id);`,
  ],
  [
    "transaction('events').store.clear",
    `  await db.transaction("events", "readwrite").store.clear();`,
    `  await db.transaction("events", "readonly").store.count();`,
  ],
  [
    "events cursor update",
    `  const cursor = await db.transaction("events", "readwrite").store.openCursor();
  if (cursor) await cursor.update(row);`,
    `  const cursor = await db.transaction("events", "readonly").store.openCursor();
  if (cursor) await cursor.continue();`,
  ],
  [
    "events cursor delete",
    `  const cursor = await db.transaction("events", "readwrite").store.openCursor();
  if (cursor) await cursor.delete();`,
    `  const cursor = await db.transaction("events", "readonly").store.openCursor();
  if (cursor) await cursor.continue();`,
  ],
];

/** Writes the PRD needs on the other stores, and appends on events: all allowed. */
const ALLOWED = fn(`  await db.add("events", row);
  await db.transaction("events", "readwrite").objectStore("events").add(row);
  await db.delete("saved", id);
  await db.clear("saved");
  await db.delete("edition", id);
  await db.transaction("saved", "readwrite").objectStore("saved").delete(id);
  await db.transaction("edition", "readwrite").store.delete(id);`);

describe("H6 events store is append-only (ESLint)", () => {
  it("an ESLint rule fails on any delete or update call on the events store (planted calls)", async () => {
    const missed: string[] = [];
    for (const [label, body, twin] of PLANTED) {
      const clean = await lint(fn(twin));
      // The twin proves the planted file is otherwise clean and parses.
      expect(clean.messages, `clean twin of "${label}"`).toEqual([]);
      const planted = await lint(fn(body));
      expect(planted.messages.some((m) => m.fatal), `"${label}" must parse`).toBe(false);
      if (planted.errorCount === 0) missed.push(label);
    }
    expect(missed, "planted events-store writes that lint did not flag").toEqual([]);
  });

  it("an ESLint rule fails on any delete or update call on the events store, and only there (add and other stores pass)", async () => {
    // A rule that flags everything would pass the first test; this pins it to the events store.
    // Red at the contract stage because the planted put on events is not flagged yet.
    const planted = await lint(fn(`  await db.put("events", row);`));
    expect(planted.errorCount).toBeGreaterThan(0);
    const allowed = await lint(ALLOWED);
    expect(allowed.messages).toEqual([]);
  });
});
