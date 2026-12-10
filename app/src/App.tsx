// The app shell: works out today's IST edition, loads it once per date, and
// re-checks the edition window on every return to the app (PRD section 5.3).
import { useEffect, useRef, useState } from "preact/hooks";
import { Deck, recalledPosition } from "./Deck";
import { openDb, STORES } from "./db";
import type { Edition } from "./edition";
import { logEvent, setEventEditionDate } from "./events";
import { loadEdition } from "./load";
import { getEvents, requestPersistenceOnFirstRun } from "./storage";
import { inEditionWindow, istDate } from "./time";

export const BEFORE_7_TEXT = "Next edition at 7 AM.";
export const OFFLINE_TEXT = "You're offline. Today's edition will load when you're back online.";

type View =
  | { kind: "loading" }
  | { kind: "before_7" }
  /** No network and today's edition is not on the phone (PRD section 4.1, criterion 16). */
  | { kind: "offline" }
  /** Today's file is missing, invalid or unreachable. A1b turns this into Delayed and Offline with retries. */
  | { kind: "waiting" }
  | { kind: "deck"; edition: Edition; startAt: number };

/** The position of the last card seen for this edition date, or 1. The
 * synchronous record from rememberPosition() wins, because a card_shown write
 * still in flight when the app closes can be lost; the event log is the fallback. */
export async function lastPosition(editionDate: string, total: number): Promise<number> {
  const remembered = recalledPosition(editionDate);
  if (remembered !== null) return remembered >= 1 && remembered <= total ? remembered : 1;
  const events = await getEvents();
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.name === "card_shown" && e.edition_date === editionDate) {
      const p = (e.fields as { position: number }).position;
      return p >= 1 && p <= total ? p : 1;
    }
  }
  return 1;
}

function isStandalone(): boolean {
  const nav = navigator as Navigator & { standalone?: boolean };
  return nav.standalone === true || matchMedia("(display-mode: standalone)").matches;
}

export function App() {
  const [view, setView] = useState<View>({ kind: "loading" });
  const viewRef = useRef(view);
  const checking = useRef(false);
  const foregroundSince = useRef(Date.now());

  const show = (v: View) => {
    viewRef.current = v;
    setView(v);
  };

  /** Shows what the clock calls for now. A deck already open for today's IST date is kept. */
  async function check() {
    if (checking.current) return;
    checking.current = true;
    try {
      const now = new Date();
      if (!inEditionWindow(now)) {
        setEventEditionDate(null);
        show({ kind: "before_7" });
        await logEvent("edition_state_shown", { state: "before_7", retry_count: 0 });
        return;
      }
      const date = istDate(now);
      const current = viewRef.current;
      if (current.kind === "deck" && current.edition.edition_date === date) return;
      setEventEditionDate(null);
      show({ kind: "loading" });
      const result = await loadEdition(date);
      if (result.status === "unreachable" && navigator.onLine === false) {
        show({ kind: "offline" });
        await logEvent("edition_state_shown", { state: "offline", retry_count: 0 });
        return;
      }
      if (result.status !== "loaded") {
        show({ kind: "waiting" });
        return;
      }
      const startAt = await lastPosition(date, result.edition.stories.length);
      setEventEditionDate(date);
      show({ kind: "deck", edition: result.edition, startAt });
    } finally {
      checking.current = false;
    }
  }

  useEffect(() => {
    void (async () => {
      const db = await openDb();
      const firstRun = (await db.count(STORES.events)) === 0;
      await logEvent("app_open", { first_run: firstRun, standalone: isStandalone() });
      // TDD 5: ask for persistent storage once, on first run, and log the answer.
      // Only after app_open, so its storage_persist row can't make first_run false.
      void requestPersistenceOnFirstRun().catch(() => {});
      await check();
    })();

    // A deck open at midnight stays until the app goes to the background and returns.
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        void logEvent("app_background", {
          foreground_seconds: Math.round((Date.now() - foregroundSince.current) / 1000),
        });
      } else {
        foregroundSince.current = Date.now();
        void check();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  return (
    <main>
      {view.kind === "deck" ? (
        <Deck key={`${view.edition.edition_date}`} edition={view.edition} startAt={view.startAt} />
      ) : (
        <section class="screen" data-testid="screen-deck">
          {view.kind === "before_7" ? (
            <p class="edition-state" data-testid="edition-state" data-state="before_7">
              {BEFORE_7_TEXT}
            </p>
          ) : view.kind === "offline" ? (
            <p class="edition-state" data-testid="edition-state" data-state="offline">
              {OFFLINE_TEXT}
            </p>
          ) : (
            <div class="edition-state placeholder" data-testid="edition-state" data-state="loading" aria-hidden="true" />
          )}
        </section>
      )}
    </main>
  );
}
