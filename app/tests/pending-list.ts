// The pending list, shared by the Playwright and Vitest markers. No test-runner imports here.
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DEFAULT = fileURLToPath(new URL("../../tests/acceptance-pending.txt", import.meta.url));

const VALID = /^criterion_\d+$/;

export function loadPending(path = process.env.NEWS_PENDING_FILE ?? DEFAULT): Set<string> {
  if (!existsSync(path)) return new Set();
  const lines = readFileSync(path, "utf8")
    .split("\n")
    .map((l) => l.split("#")[0].trim())
    .filter(Boolean);
  for (const l of lines) {
    if (!VALID.test(l)) throw new Error(`acceptance-pending.txt: not a criterion id: ${JSON.stringify(l)}`);
  }
  return new Set(lines);
}

// Whole-token match, so criterion_1 never matches criterion_10.
export function isPending(title: string, pending: Set<string>): boolean {
  return [...pending].some((c) => new RegExp(`(?<![A-Za-z0-9])${c}(?![A-Za-z0-9])`).test(title));
}
