// O8-5: the usage error of scripts/live-check.mjs (Role: test-author). Contract: pipeline/README.md, "Morning
// check (issue O8)". CI's Vitest step runs before a browser is installed, so the browser cases are in
// tests/e2e/o8-live-check.spec.ts.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, test } from "vitest";

const SCRIPT = fileURLToPath(new URL("../../scripts/live-check.mjs", import.meta.url));

test("O8-5 live-check: no base URL is a usage error, exit 2", () => {
  const done = spawnSync(process.execPath, [SCRIPT], { encoding: "utf8", timeout: 20_000 });
  expect(done.status, done.stderr).toBe(2);
  expect(done.stdout).not.toMatch(/app-opens|app-wont-open/);
}, 30_000);
