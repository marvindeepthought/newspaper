// Edition states and retries (PRD section 4.1 states; TDD section 8 retries):
// the on-screen texts, the retry timer, what a retry logs, the pull-down
// gesture, and the test hook that forces a render error (app/tests/README.md).
import type { RetryResult } from "./events";
import type { LoadResult } from "./load";

export const BEFORE_7_TEXT = "Next edition at 7 AM.";
export const DELAYED_TEXT = "Edition delayed. Checking again in a few minutes.";
export const OFFLINE_TEXT = "You're offline. Today's edition will load when you're back online.";
export const ERROR_TEXT = "Something went wrong. Pull down to retry.";

/** PRD section 4.1 [choice]: Delayed retries every 5 minutes while the app is open. */
export const RETRY_MS = 5 * 60 * 1000;

/** What an edition_retry logs for a load result. No answer at all counts as still missing. */
export function retryResult(result: LoadResult): RetryResult {
  if (result.status === "loaded") return "loaded";
  if (result.status === "missing" && result.reason === "invalid") return "invalid";
  return "still_missing";
}

/** The state a load that did not succeed shows: Offline only when the phone says it has no network. */
export function waitingState(result: Exclude<LoadResult, { status: "loaded" }>, online: boolean): "delayed" | "offline" {
  return result.status === "unreachable" && !online ? "offline" : "delayed";
}

/** app/tests/README.md gestures: a pull-down starts in the top 40 px of a screen. */
export const PULL_START_PX = 40;
/** ...and drags down at least 80 px, more than it moves sideways. */
export const PULL_MIN_PX = 80;

/** True when a drag from (start) to (end), in px relative to the screen's top-left, is a pull-down. */
export function isPullDown(start: { x: number; y: number }, end: { x: number; y: number }): boolean {
  const dy = end.y - start.y;
  return start.y <= PULL_START_PX && dy >= PULL_MIN_PX && dy > Math.abs(end.x - start.x);
}

declare global {
  interface Window {
    __NEWSPAPER_TEST__?: { throwOnRender?: boolean };
  }
}

/** Criterion 34's hook: throws while a card renders when a test set
 * `window.__NEWSPAPER_TEST__.throwOnRender`. Inert when the global is absent. */
export function throwIfForcedRenderError(): void {
  if (typeof window !== "undefined" && window.__NEWSPAPER_TEST__?.throwOnRender === true) {
    throw new Error("forced render error (test hook)");
  }
}
