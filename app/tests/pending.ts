// Pending acceptance criteria run as strict expected failures (docs/issues.md).
// Acceptance specs call `markPending(test.info().title)` first; a listed
// criterion must fail, and Playwright fails the run if it passes.
import { test } from "@playwright/test";
import { isPending, loadPending } from "./pending-list";

export { isPending, loadPending };

export function markPending(title: string, pending = loadPending()): void {
  if (isPending(title, pending)) test.fail();
}
