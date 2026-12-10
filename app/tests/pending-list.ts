// The pending list, shared by the Playwright and Vitest markers. No test-runner imports here.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// tests/acceptance-pending/ holds one file per pending entry, so parallel PRs that each
// remove an entry delete different files and never conflict (10 Dec).
const DEFAULT = fileURLToPath(new URL("../../tests/acceptance-pending/", import.meta.url));

function readAll(path: string): string {
  if (!statSync(path).isDirectory()) return readFileSync(path, "utf8");
  return readdirSync(path)
    .filter((f) => f.endsWith(".txt"))
    .sort()
    .map((f) => readFileSync(join(path, f), "utf8"))
    .join("\n");
}

// A line is a criterion id (every test of that criterion is pending) or one
// test's full title (only that test is pending), for a criterion whose other
// tests already pass before its issue is built.
const VALID = /^criterion_\d+(?: .+)?$/;

export function loadPending(path = process.env.NEWS_PENDING_FILE ?? DEFAULT): Set<string> {
  if (!existsSync(path)) return new Set();
  const lines = readAll(path)
    .split("\n")
    .map((l) => l.split("#")[0].trim())
    .filter(Boolean);
  for (const l of lines) {
    if (!VALID.test(l)) throw new Error(`pending list: not a criterion id or test title: ${JSON.stringify(l)}`);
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
