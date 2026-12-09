// Vitest counterpart of markPending: a test whose title names a listed
// criterion runs as `it.fails`, so an accidental pass fails the run.
import { it } from "vitest";
import { isPending, loadPending } from "./pending-list";

export function pendingIt(title: string, fn: () => unknown | Promise<unknown>, pending = loadPending()): void {
  (isPending(title, pending) ? it.fails : it)(title, fn);
}
