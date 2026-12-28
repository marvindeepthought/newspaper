// The app shell: works out today's IST edition, loads it once per date, and
// re-checks the edition window on every return to the app (PRD section 5.3).
// While today's edition can't be shown it shows a state (PRD section 4.1):
// Before 7 AM, Delayed and Offline retry on a 5-minute timer, on every return
// and on pull-down; a render error shows Error, and pull-down retries.
import { Component, type ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { BookmarkIcon, Deck, recalledPosition } from "./Deck";
import { openDb, STORES } from "./db";
import type { Edition } from "./edition";
import { logEvent, setEventEditionDate, type EditionState, type RetryTrigger, type Screen } from "./events";
import { InstallHint, shouldShowInstallHint } from "./InstallHint";
import { loadEdition } from "./load";
import { StateReportLink } from "./ReportLink";
import { Saved, screenSeconds } from "./Saved";
import {
  BEFORE_7_TEXT,
  DELAYED_TEXT,
  ERROR_TEXT,
  OFFLINE_TEXT,
  RETRY_MS,
  isPullDown,
  retryResult,
  waitingState,
} from "./states";
import { StatsScreen } from "./Stats";
import { getEvents, requestPersistenceOnFirstRun } from "./storage";
import { inEditionWindow, istDate } from "./time";

export { BEFORE_7_TEXT, DELAYED_TEXT, ERROR_TEXT, OFFLINE_TEXT };

const STATE_TEXT: Record<EditionState, string> = {
  before_7: BEFORE_7_TEXT,
  delayed: DELAYED_TEXT,
  offline: OFFLINE_TEXT,
  error: ERROR_TEXT,
};

type View =
  | { kind: "loading" }
  | { kind: EditionState }
  | { kind: "deck"; edition: Edition; startAt: number };

/** Why a check runs: the app opening, or one of the PRD 8.1 retry triggers. */
type Reason = "open" | RetryTrigger;

const retrying = (kind: View["kind"]) => kind === "delayed" || kind === "offline" || kind === "error";

/** Catches an error thrown while the deck renders, so the app shows the Error state instead of a blank page. */
class RenderBoundary extends Component<{ onError: (error: unknown) => void; children: ComponentChildren }, { failed: boolean }> {
  state = { failed: false };
  componentDidCatch(error: unknown) {
    this.setState({ failed: true });
    this.props.onError(error);
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const errorMessage = (error: unknown): string =>
  (error instanceof Error ? error.message : String(error)).slice(0, 200);

/** Uncaught errors and unhandled rejections logged as client_error per open of the app, so a loop can't flood the store. */
export const MAX_UNCAUGHT_ERRORS = 10;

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
  /** Bumped on each return from Saved, so the deck's Save button re-reads its state. */
  const [savedRev, setSavedRev] = useState(0);
  const viewRef = useRef<View>(view);
  const checking = useRef(false);
  const foregroundSince = useRef(Date.now());
  /** Retries made for an IST date: edition_state_shown carries the count. */
  const retries = useRef<{ date: string | null; count: number }>({ date: null, count: 0 });
  const pullStart = useRef<{ x: number; y: number } | null>(null);
  /** The last state shown (Loading between retries doesn't count), or null once a deck shows. */
  const lastState = useRef<EditionState | null>(null);

  const retryTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  /** The screen in view; the deck (or its state) stays mounted, hidden, behind Saved and Stats. */
  const [screen, setScreen] = useState<Screen>("deck");
  /** The screen in view, for the visibilitychange listener (registered once). */
  const screenRef = useRef<Screen>("deck");
  /** When the screen in view came into view, or the app last returned to the foreground. */
  const screenSince = useRef(Date.now());
  /** False while the app is in the background: the deck's dwell time pauses. */
  const [foreground, setForeground] = useState(true);
  /** Exports made this session, so the end card drops its export line. */
  const [exports, setExports] = useState(0);
  /** The Safari install hint (A6): shown on this open until dismissed. */
  const [hint, setHint] = useState(false);

  /** Shows the install hint on an open in a Safari tab unless it was ever dismissed; logs install_hint_shown once per open. */
  async function offerInstallHint() {
    if (!(await shouldShowInstallHint(isStandalone()))) return;
    await logEvent("install_hint_shown", {});
    setHint(true);
  }

  /** Dismiss: logs install_hint_dismissed, which keeps the hint away for good, then hides it. */
  async function dismissInstallHint() {
    try {
      await logEvent("install_hint_dismissed", {});
    } finally {
      setHint(false);
    }
  }

  /** Logs screen_view for the screen in view, with the seconds since it came into view or the app returned (app/README.md). */
  function endScreenView() {
    void logEvent("screen_view", {
      screen: screenRef.current,
      seconds: screenSeconds(screenSince.current, Date.now()),
    }).catch(() => {});
  }

  /** Moves to another screen; logs screen_view for the one left. */
  function goTo(next: Screen) {
    if (screenRef.current === next) return;
    endScreenView();
    screenRef.current = next;
    screenSince.current = Date.now();
    setScreen(next);
  }

  const openScreen = (next: "saved" | "stats") => goTo(next);
  const closeScreen = () => goTo("deck");

  /** Shows a view. Delayed and Offline retry every 5 minutes while the app is open
   * (PRD section 4.1); every state shown (each retry included) restarts the timer.
   * Set here, not in an effect, so the timer starts the moment the state shows. */
  const show = (v: View) => {
    viewRef.current = v;
    setView(v);
    if (retryTimer.current !== null) clearInterval(retryTimer.current);
    retryTimer.current = null;
    if (v.kind === "delayed" || v.kind === "offline") {
      retryTimer.current = setInterval(() => {
        if (document.visibilityState !== "hidden") void check("timer");
      }, RETRY_MS);
    }
  };

  /** Shows a state; logs edition_state_shown when the state changes, and again on a return to the app. */
  async function showState(state: EditionState, reason: Reason) {
    const changed = lastState.current !== state;
    lastState.current = state;
    show({ kind: state });
    if (changed || reason === "return") {
      await logEvent("edition_state_shown", { state, retry_count: retries.current.count });
    }
  }

  /** The Error state (PRD section 4.1): logs client_error, then shows it. */
  async function fail(where: string, error: unknown) {
    try {
      await logEvent("client_error", { where, message: errorMessage(error) });
      setEventEditionDate(null);
      await showState("error", "open");
    } catch {
      // The event store itself failed; still show the Error text.
      lastState.current = "error";
      show({ kind: "error" });
    }
  }

  /** Shows what the clock calls for now. A deck already open for today's IST date is kept.
   * From Delayed, Offline or Error, a timer, return or pull check is a retry and logs edition_retry. */
  async function check(reason: Reason) {
    if (checking.current) return;
    checking.current = true;
    try {
      const now = new Date();
      if (!inEditionWindow(now)) {
        setEventEditionDate(null);
        await showState("before_7", reason);
        return;
      }
      const date = istDate(now);
      const current = viewRef.current;
      if (current.kind === "deck" && current.edition.edition_date === date) return;
      if (retries.current.date !== date) retries.current = { date, count: 0 };
      const retry = reason !== "open" && retrying(current.kind) ? reason : null;
      setEventEditionDate(null);
      // The Loading placeholder while fetching (PRD section 4.1), retries included,
      // so the state shown afterwards always reflects the retry's answer.
      show({ kind: "loading" });
      const result = await loadEdition(date);
      if (retry) {
        retries.current.count += 1;
        await logEvent("edition_retry", { trigger: retry, result: retryResult(result) });
      }
      if (result.status !== "loaded") {
        await showState(waitingState(result, navigator.onLine !== false), reason);
        return;
      }
      const startAt = await lastPosition(date, result.edition.stories.length);
      setEventEditionDate(date);
      lastState.current = null;
      show({ kind: "deck", edition: result.edition, startAt });
    } catch (error) {
      await fail("load", error);
    } finally {
      checking.current = false;
    }
  }

  useEffect(() => {
    void (async () => {
      try {
        const db = await openDb();
        const firstRun = (await db.count(STORES.events)) === 0;
        await logEvent("app_open", { first_run: firstRun, standalone: isStandalone() });
      } catch (error) {
        await fail("open", error);
        return;
      }
      // TDD 5: ask for persistent storage once, on first run, and log the answer.
      // Only after app_open, so its storage_persist row can't make first_run false.
      void requestPersistenceOnFirstRun().catch(() => {});
      void offerInstallHint().catch(() => {});
      await check("open");
    })();

    // A deck open at midnight stays until the app goes to the background and returns.
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        setForeground(false);
        // The screen in view ends first: both rows take their time when called, so
        // screen_view never sorts after app_background (activeSeconds skips the gap after it).
        endScreenView();
        void logEvent("app_background", {
          foreground_seconds: Math.round((Date.now() - foregroundSince.current) / 1000),
        }).catch(() => {});
      } else {
        foregroundSince.current = Date.now();
        screenSince.current = Date.now();
        setForeground(true);
        void check("return");
      }
    };
    // PRD 8.1 client_error for errors nothing else catches (render errors go through RenderBoundary).
    let uncaught = 0;
    const report = (where: "window" | "promise", error: unknown) => {
      if (uncaught >= MAX_UNCAUGHT_ERRORS) return;
      uncaught += 1;
      void logEvent("client_error", { where, message: errorMessage(error) }).catch(() => {});
    };
    const onError = (e: ErrorEvent) => report("window", e.error ?? e.message);
    const onRejection = (e: PromiseRejectionEvent) => report("promise", e.reason);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
      if (retryTimer.current !== null) clearInterval(retryTimer.current);
    };
  }, []);

  function onPointerDown(e: PointerEvent) {
    const box = (e.currentTarget as Element).getBoundingClientRect();
    pullStart.current = { x: e.clientX - box.left, y: e.clientY - box.top };
    try {
      (e.currentTarget as Element).setPointerCapture(e.pointerId);
    } catch {
      // Capture is best effort; the pull still ends on pointerup.
    }
  }

  function onPointerUp(e: PointerEvent) {
    const start = pullStart.current;
    pullStart.current = null;
    if (!start || !retrying(viewRef.current.kind)) return;
    const box = (e.currentTarget as Element).getBoundingClientRect();
    if (isPullDown(start, { x: e.clientX - box.left, y: e.clientY - box.top })) void check("pull");
  }

  return (
    <main>
      {screen === "deck" && (
        <header class="app-header">
          <button type="button" class="header-button" onClick={() => openScreen("stats")}>
            Stats
          </button>
          <button type="button" class="header-button icon-button" onClick={() => openScreen("saved")}>
            <BookmarkIcon filled={false} />
            Saved
          </button>
        </header>
      )}
      {screen === "deck" && hint && <InstallHint onDismiss={dismissInstallHint} />}
      {screen === "saved" && (
        <Saved
          onBack={() => {
            setSavedRev((n) => n + 1);
            closeScreen();
          }}
        />
      )}
      {/* The deck stays mounted under Saved and Stats, so its card, side and timers survive the visit. */}
      <div class="screen-slot" hidden={screen !== "deck"}>
        {view.kind === "deck" ? (
          <RenderBoundary onError={(error) => void fail("render", error)}>
            <Deck
              key={`${view.edition.edition_date}`}
              edition={view.edition}
              startAt={view.startAt}
              savedRev={savedRev}
              inView={screen === "deck" && foreground}
              onOpenStats={() => openScreen("stats")}
              exports={exports}
            />
          </RenderBoundary>
        ) : (
          <section
            class="screen state-screen"
            data-testid="screen-deck"
            onPointerDown={onPointerDown}
            onPointerUp={onPointerUp}
            onPointerCancel={() => (pullStart.current = null)}
          >
            {view.kind === "loading" ? (
              <div class="edition-state placeholder" data-testid="edition-state" data-state="loading" aria-hidden="true" />
            ) : (
              <p class="edition-state" data-testid="edition-state" data-state={view.kind}>
                {STATE_TEXT[view.kind]}
              </p>
            )}
            {screen === "deck" && (view.kind === "error" || view.kind === "delayed") && (
              <StateReportLink key={view.kind} screen={view.kind} />
            )}
          </section>
        )}
      </div>
      {screen === "stats" && (
        <StatsScreen
          editionDate={view.kind === "deck" ? view.edition.edition_date : null}
          onBack={closeScreen}
          onExported={() => setExports((n) => n + 1)}
        />
      )}
    </main>
  );
}
