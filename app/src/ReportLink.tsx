// The "Report a problem" link (issue A8; app/tests/README.md): on Stats and on
// the Error and Delayed screens. The app sends nothing; the tap opens a
// pre-filled GitHub issue in a new tab.
import type { TargetedMouseEvent } from "preact";
import { useEffect, useState } from "preact/hooks";
import { logEvent, onEventStored, type EventRecord } from "./events";
import { recentErrors, reportUrl, type ReportScreen } from "./report";
import { getErrorEvents } from "./storage";
import { istDate } from "./time";

export const REPORT_NOTE_TEXT = "Opens a public GitHub issue you can edit before you submit.";

/** The stored client_error events, kept current while the screen is open; null until they are read. */
export function useErrorEvents(): EventRecord[] | null {
  const [events, setEvents] = useState<EventRecord[] | null>(null);
  useEffect(() => {
    let live = true;
    const read = () =>
      void getErrorEvents()
        .then((rows) => {
          if (live) setEvents(rows);
        })
        // The store itself may be what failed; the report then says "unknown".
        .catch(() => {});
    read();
    const stop = onEventStored((name) => {
      if (name === "client_error") read();
    });
    return () => {
      live = false;
      stop();
    };
  }, []);
  return events;
}

interface Props {
  screen: ReportScreen;
  /** The deck's loaded edition date, or null when none is loaded. */
  editionDate: string | null;
  errorEvents: readonly EventRecord[] | null;
}

export function ReportLink({ screen, editionDate, errorEvents }: Props) {
  const current = () => {
    const now = new Date();
    const errors = errorEvents && recentErrors(errorEvents, now);
    const href = reportUrl({
      appVersion: __APP_VERSION__,
      editionDate: editionDate ?? istDate(now),
      screen,
      online: navigator.onLine !== false,
      errors,
    });
    return { href, errorCount: errors && errors.reduce((sum, e) => sum + e.count, 0) };
  };

  function onClick(e: TargetedMouseEvent<HTMLAnchorElement>) {
    const { href, errorCount } = current();
    // The values at the moment of the tap: the day or the network may have changed since the last render.
    e.currentTarget.href = href;
    void logEvent("report_problem_tap", { screen, error_count: errorCount }).catch(() => {});
  }

  return (
    <div class="report">
      <a
        class="report-link"
        href={current().href}
        target="_blank"
        rel="noopener noreferrer"
        // The state screens capture the pointer for pull-down, which would swallow this tap.
        onPointerDown={(e) => e.stopPropagation()}
        onClick={onClick}
      >
        Report a problem
      </a>
      <p class="report-note" data-testid="report-note">
        {REPORT_NOTE_TEXT}
      </p>
    </div>
  );
}

/** ReportLink for the state screens, which don't list the errors themselves. */
export function StateReportLink({ screen }: { screen: "error" | "delayed" }) {
  return <ReportLink screen={screen} editionDate={null} errorEvents={useErrorEvents()} />;
}
