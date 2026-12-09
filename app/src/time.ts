// IST date and edition window (PRD sections 3 and 5.3; TDD section 8). Always
// Intl.DateTimeFormat in Asia/Kolkata, never the phone's own zone. Contract
// only (H6 step 0): stubs.

export const IST_ZONE = "Asia/Kolkata";

/** The IST calendar date of `now`, as YYYY-MM-DD. */
export function istDate(now: Date): string {
  void now;
  throw new Error("not implemented");
}

/** True from 07:00:00 to 23:59:59 IST, when an edition may be shown. */
export function inEditionWindow(now: Date): boolean {
  void now;
  throw new Error("not implemented");
}
