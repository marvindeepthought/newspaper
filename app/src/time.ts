// IST date and edition window (PRD sections 3 and 5.3; TDD section 8). Always
// Intl.DateTimeFormat in Asia/Kolkata, never the phone's own zone.

export const IST_ZONE = "Asia/Kolkata";

const parts = new Intl.DateTimeFormat("en-CA", {
  timeZone: IST_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  hourCycle: "h23",
});

function ist(now: Date): Record<string, string> {
  return Object.fromEntries(parts.formatToParts(now).map((p) => [p.type, p.value]));
}

/** The IST calendar date of `now`, as YYYY-MM-DD. */
export function istDate(now: Date): string {
  const p = ist(now);
  return `${p.year}-${p.month}-${p.day}`;
}

/** True from 07:00:00 to 23:59:59 IST, when an edition may be shown. */
export function inEditionWindow(now: Date): boolean {
  return Number(ist(now).hour) >= 7;
}
