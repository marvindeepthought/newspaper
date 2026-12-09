// Builder unit tests for eslint-rules/events-append-only.js: writes reached through a variable.
import { ESLint } from "eslint";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const APP_DIR = fileURLToPath(new URL("../..", import.meta.url));

async function errors(body: string): Promise<number> {
  const code = `import type { IDBPDatabase } from "idb";
import type { NewspaperDB } from "./db";
import type { EventRecord } from "./events";
export async function f(db: IDBPDatabase<NewspaperDB>, row: EventRecord): Promise<void> {
  void row;
${body}
}
`;
  const [r] = await new ESLint({ cwd: APP_DIR }).lintText(code, { filePath: `${APP_DIR}src/__rule_check__.ts` });
  return r.errorCount;
}

describe("events-append-only", () => {
  it("flags a put on a store held in a variable", async () => {
    expect(await errors(`  const tx = db.transaction("events", "readwrite");\n  const store = tx.store;\n  await store.put(row);`)).toBe(1);
  });

  it("flags a cursor delete through an index", async () => {
    expect(
      await errors(`  const c = await db.transaction("events", "readwrite").store.index("ts").openCursor();\n  await c?.delete();`),
    ).toBe(1);
  });

  it("allows add through a variable, and writes on the saved store", async () => {
    expect(
      await errors(
        `  const store = db.transaction("events", "readwrite").store;\n  await store.add(row);\n  const s = db.transaction("saved", "readwrite").store;\n  await s.clear();`,
      ),
    ).toBe(0);
  });
});
