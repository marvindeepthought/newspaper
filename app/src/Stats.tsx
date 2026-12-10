// The stats screen (PRD section 4.4): the 21-day run from the first edition,
// mornings opened, editions finished, median minutes, 21 dots, the earliest
// stored event and the last export, and one button, Export. Numbers come from
// computeStats over the raw events each time the screen opens or exports.
import { useEffect, useRef, useState } from "preact/hooks";
import { exportEvents } from "./export";
import { computeStats, type DotState, type Stats } from "./stats";
import { getEvents } from "./storage";
import { istDate } from "./time";

export const STATS_EMPTY_TEXT = "No mornings yet. Stats start with your first edition.";

const DOT_WORD: Record<DotState, string> = {
  finished: "finished",
  opened: "opened",
  missed: "missed",
  upcoming: "to come",
};

export interface StatsDisplay {
  /** True when no edition has been opened yet: the PRD 4.4 empty state shows. */
  empty: boolean;
  opened: string;
  finished: string;
  /** Minutes, one decimal at most, or "–" with no finished edition. */
  median: string;
  dots: { date: string; state: DotState; label: string }[];
  earliest: string;
  lastExport: string;
}

/** What the screen shows for these stats (pure; the H6 contract's texts). */
export function statsDisplay(stats: Stats): StatsDisplay {
  return {
    empty: stats.first_edition_date === null,
    opened: String(stats.opened_mornings),
    finished: String(stats.finished_editions),
    median: stats.median_minutes === null ? "–" : String(stats.median_minutes),
    dots: stats.dots.map((d) => ({ ...d, label: `${d.date}: ${DOT_WORD[d.state]}` })),
    earliest: stats.earliest_event_date ?? "Never",
    lastExport: stats.last_export_date ?? "Never",
  };
}

export function StatsScreen({ onBack, onExported }: { onBack: () => void; onExported: () => void }) {
  const [shown, setShown] = useState<StatsDisplay | null>(null);
  const [busy, setBusy] = useState(false);
  const exporting = useRef(false);
  const live = useRef(true);

  async function refresh() {
    const stats = computeStats(await getEvents(), istDate(new Date()));
    if (live.current) setShown(statsDisplay(stats));
  }

  useEffect(() => {
    live.current = true;
    void refresh();
    return () => {
      live.current = false;
    };
  }, []);

  async function onExport() {
    if (exporting.current) return;
    exporting.current = true;
    setBusy(true);
    try {
      if ((await exportEvents()) === "exported") onExported();
      await refresh();
    } finally {
      exporting.current = false;
      if (live.current) setBusy(false);
    }
  }

  return (
    <section class="screen stats" data-testid="screen-stats" aria-labelledby="stats-title">
      <header class="app-header">
        <button type="button" onClick={onBack}>
          Back
        </button>
        <h1 id="stats-title">Stats</h1>
      </header>
      {shown && (
        <>
          {shown.empty ? (
            <p class="stats-empty" data-testid="stats-empty">
              {STATS_EMPTY_TEXT}
            </p>
          ) : (
            <>
              <dl class="stats-numbers">
                <div>
                  <dt>Mornings opened</dt>
                  <dd data-testid="stats-opened">{shown.opened}</dd>
                </div>
                <div>
                  <dt>Editions finished</dt>
                  <dd data-testid="stats-finished">{shown.finished}</dd>
                </div>
                <div>
                  <dt>Median minutes</dt>
                  <dd data-testid="stats-median">{shown.median}</dd>
                </div>
              </dl>
              <ol class="stats-dots" data-testid="stats-dots" aria-label="21 mornings from your first edition">
                {shown.dots.map((d) => (
                  <li key={d.date} class={`stats-dot dot-${d.state}`} data-testid="stats-dot" data-date={d.date} data-state={d.state}>
                    <span class="visually-hidden">{d.label}</span>
                  </li>
                ))}
              </ol>
            </>
          )}
          <dl class="stats-dates">
            <div>
              <dt>Earliest stored event</dt>
              <dd data-testid="stats-earliest-event">{shown.earliest}</dd>
            </div>
            <div>
              <dt>Last export</dt>
              <dd data-testid="stats-last-export">{shown.lastExport}</dd>
            </div>
          </dl>
          <button type="button" class="export-button" onClick={() => void onExport()} disabled={busy}>
            Export
          </button>
        </>
      )}
    </section>
  );
}
