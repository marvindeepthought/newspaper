// The pending list: a criterion id pends every test of it; a full title pends one test.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { isPending, loadPending } from "../pending-list";

function load(text: string): Set<string> {
  const f = join(mkdtempSync(join(tmpdir(), "pending-")), "p.txt");
  writeFileSync(f, text);
  return loadPending(f);
}

describe("pending list", () => {
  it("an id line matches every test of that criterion, whole token only", () => {
    const p = load("criterion_1\n");
    expect(isPending("criterion_1 anything", p)).toBe(true);
    expect(isPending("criterion_10 anything", p)).toBe(false);
  });

  it("a title line matches only that exact test", () => {
    const p = load("criterion_31 dismissed, the install hint never shows again\n");
    expect(isPending("criterion_31 dismissed, the install hint never shows again", p)).toBe(true);
    expect(isPending("criterion_31 opened from the Home Screen, no install hint shows", p)).toBe(false);
  });

  it("rejects a line that is neither", () => {
    expect(() => load("criterion\n")).toThrow(/not a criterion id or test title/);
  });

  it("reads every .txt entry file in a directory", () => {
    const dir = join(mkdtempSync(join(tmpdir(), "pending-")), "acceptance-pending");
    mkdirSync(dir);
    writeFileSync(join(dir, "criterion_1.txt"), "criterion_1\n");
    writeFileSync(join(dir, "criterion_2--t.txt"), "criterion_2 some title\n");
    writeFileSync(join(dir, "README.md"), "criterion_9\n");
    expect(loadPending(dir)).toEqual(new Set(["criterion_1", "criterion_2 some title"]));
  });

  it("the repo's pending directory loads", () => {
    expect(() => loadPending()).not.toThrow(); // may be empty once every entry has passed
  });
});
