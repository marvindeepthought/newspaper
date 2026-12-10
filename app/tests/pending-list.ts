// The pending list, shared by the Playwright and Vitest markers. No test-runner imports here.
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DEFAULT = fileURLToPath(new URL("../../tests/acceptance-pending.txt", import.meta.url));

// A line is a criterion id (every test of that criterion is pending) or one
// test's full title (only that test is pending), for a criterion whose other
// tests already pass before its issue is built.
const VALID = /^criterion_\d+(?: .+)?$/;

export function loadPending(path = process.env.NEWS_PENDING_FILE ?? DEFAULT): Set<string> {
  if (!existsSync(path)) return new Set();
  const lines = readFileSync(path, "utf8")
    .split("\n")
    .map((l) => l.split("#")[0].trim())
    .filter(Boolean);
  for (const l of lines) {
    if (!VALID.test(l)) throw new Error(`acceptance-pending.txt: not a criterion id or test title: ${JSON.stringify(l)}`);
  }
  return new Set(lines);
}

// Whole-token match, so criterion_1 never matches criterion_10.
// A full-title line matches that title exactly.
export function isPending(title: string, pending: Set<string>): boolean {
  return [...pending].some((c) =>
    c.includes(" ") ? c === title : new RegExp(`(?<![A-Za-z0-9])${c}(?![A-Za-z0-9])`).test(title),
  );
}
