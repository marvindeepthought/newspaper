// Pending acceptance criteria run as strict expected failures (docs/issues.md).
// Acceptance specs call `markPending(test.info().title)` first; a listed
// criterion must fail, and Playwright fails the run if it passes.
import { test } from "@playwright/test";
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const DEFAULT = fileURLToPath(new URL("../../tests/acceptance-pending.txt", import.meta.url));

export function loadPending(path = process.env.NEWS_PENDING_FILE ?? DEFAULT): Set<string> {
  if (!existsSync(path)) return new Set();
  return new Set(
    readFileSync(path, "utf8")
      .split("\n")
      .map((l) => l.split("#")[0].trim())
      .filter(Boolean),
  );
}

export function markPending(title: string, pending = loadPending()): void {
  if ([...pending].some((c) => title.includes(c))) test.fail();
}
