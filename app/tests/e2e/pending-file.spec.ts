import { expect, test } from "@playwright/test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { isPending, loadPending } from "../pending";

test("pending file is read and matched by whole token", () => {
  const dir = mkdtempSync(join(tmpdir(), "pending-"));
  const f = join(dir, "p.txt");
  writeFileSync(f, "# comment\ncriterion_1\n");
  const p = loadPending(f);
  expect(isPending("criterion_1 deck", p)).toBe(true);
  expect(isPending("criterion_10 deck", p)).toBe(false);
});

test("a malformed pending line is rejected", () => {
  const dir = mkdtempSync(join(tmpdir(), "pending-"));
  const f = join(dir, "p.txt");
  writeFileSync(f, "criterion\n");
  expect(() => loadPending(f)).toThrow();
});
