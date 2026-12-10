// Export (PRD sections 4.2 and 4.4; app/tests/README.md): every stored event as
// one JSON Lines file handed to the share sheet, and the end card's reminder
// when the last export is 7 or more days old. Logs `export` and, on a failure,
// `client_error` (PRD 8.1); nothing here writes to the events store otherwise.
import { logEvent, type EventRecord } from "./events";
import { getEvents, toJsonl } from "./storage";
import { istDate } from "./time";

/** PRD 4.2 [choice]: the reminder shows when the last export is this many days old or more. */
export const EXPORT_REMINDER_DAYS = 7;

export function exportReminderText(days: number): string {
  return `Export your stats (last export ${days} days ago)`;
}

/** `newspaper-events-<IST date>.jsonl` (H6 contract). */
export function exportFileName(now: Date): string {
  return `newspaper-events-${istDate(now)}.jsonl`;
}

/** Whole IST calendar days from `from` to `to` (both YYYY-MM-DD). */
function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

/**
 * IST calendar days since the last `export` event; with no export ever, since
 * the earliest stored event. Null when nothing is stored. Pure.
 */
export function daysSinceExport(events: readonly EventRecord[], now: Date): number | null {
  let lastExport: number | null = null;
  let earliest: number | null = null;
  for (const e of events) {
    if (earliest === null || e.ts < earliest) earliest = e.ts;
    if (e.name === "export" && (lastExport === null || e.ts > lastExport)) lastExport = e.ts;
  }
  const since = lastExport ?? earliest;
  return since === null ? null : daysBetween(istDate(new Date(since)), istDate(now));
}

/** The reminder's day count when the end card should show it, else null. */
export function exportReminderDays(events: readonly EventRecord[], now: Date): number | null {
  const days = daysSinceExport(events, now);
  return days !== null && days >= EXPORT_REMINDER_DAYS ? days : null;
}

export type ExportResult = "exported" | "cancelled" | "failed";

type ShareNavigator = Navigator & {
  share?: (data: ShareData) => Promise<void>;
  canShare?: (data: ShareData) => boolean;
};

/** Without a share sheet that takes files (desktop browsers), the file downloads instead. */
function download(file: File): void {
  const url = URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url;
  a.download = file.name;
  a.hidden = true;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/**
 * Reads every stored event at the moment of the tap, hands them to the share
 * sheet as one file (oldest first, one EventRecord per line), and then logs
 * `export` with `event_count` = the lines in the file. A share the user
 * cancels logs nothing; any other failure logs `client_error`.
 */
export async function exportEvents(now: Date = new Date()): Promise<ExportResult> {
  try {
    const events = await getEvents();
    const file = new File([toJsonl(events)], exportFileName(now), { type: "text/plain" });
    const nav = navigator as ShareNavigator;
    const data: ShareData = { title: "Newspaper events", files: [file] };
    if (typeof nav.share === "function" && (typeof nav.canShare !== "function" || nav.canShare(data))) {
      try {
        await nav.share(data);
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") return "cancelled";
        throw error;
      }
    } else {
      download(file);
    }
    await logEvent("export", { event_count: events.length });
    return "exported";
  } catch (error) {
    const message = (error instanceof Error ? error.message : String(error)).slice(0, 200);
    await logEvent("client_error", { where: "export", message }).catch(() => {});
    return "failed";
  }
}
