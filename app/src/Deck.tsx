// The deck (PRD sections 4.1 and 4.2): the pinned edition's cards, swipe and tap
// to step through them, tap the middle to flip, progress, the end card, and
// reopening on the last card seen today. Every action logs its PRD 8.1 event.
// Save on the card is A3's. The end card's export line (A5) opens Stats.
import { useEffect, useRef, useState } from "preact/hooks";
import { activeSeconds, cardsSeen, classifyGesture } from "./deck-logic";
import type { Edition, Story } from "./edition";
import { logEvent, type Method, type Side } from "./events";
import { exportReminderDays, exportReminderText } from "./export";
import { throwIfForcedRenderError } from "./states";
import { getEvents, getSaved, saveStory, unsaveStory } from "./storage";

export const END_CARD_TEXT = "That's today's edition. Next one at 7 AM.";
export const WHY_HEADING = "Why it matters";

export function sourcesLabel(story: Story): string {
  const more = story.sources.length - 1;
  return more > 0 ? `${story.sources[0].name} + ${more} more` : story.sources[0].name;
}

const POSITION_KEY = "newspaper.position.";

/** Records the card on screen synchronously, so reopening finds it even when the
 * app closes before IndexedDB commits. Keeps only today's key. */
export function rememberPosition(editionDate: string, position: number): void {
  try {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (key?.startsWith(POSITION_KEY) && key !== POSITION_KEY + editionDate) localStorage.removeItem(key);
    }
    localStorage.setItem(POSITION_KEY + editionDate, String(position));
  } catch {
    // Storage can be unavailable; the card_shown event is the fallback.
  }
}

export function recalledPosition(editionDate: string): number | null {
  try {
    const raw = localStorage.getItem(POSITION_KEY + editionDate);
    const n = raw === null ? NaN : Number(raw);
    return Number.isInteger(n) ? n : null;
  } catch {
    return null;
  }
}

/** The bookmark icon on the Save button; filled when saved. Decorative: the button carries the label. */
export function BookmarkIcon({ filled }: { filled: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" focusable="false">
      <path
        d="M6 3h12v18l-6-4.5L6 21z"
        fill={filled ? "currentColor" : "none"}
        stroke="currentColor"
        stroke-width="2"
        stroke-linejoin="round"
      />
    </svg>
  );
}

export interface DeckProps {
  edition: Edition;
  startAt: number;
  /**
   * Changes when the Saved screen may have changed what is saved (the deck stays
   * mounted underneath), so the Save button re-reads its state.
   */
  savedRev?: number;
  /** Opens the stats screen (the end card's export line). */
  onOpenStats?: () => void;
  /** Exports made this session; a change hides the export line. */
  exports?: number;
  /** False while Saved or Stats covers the deck or the app is in the background: dwell time pauses. */
  inView?: boolean;
}

/** Time a card has been in view: `ms` banked so far, plus the run since `since` while in view. */
interface Dwell {
  ms: number;
  since: number | null;
}

export function dwellMs(d: Dwell, now: number): number {
  return d.ms + (d.since === null ? 0 : Math.max(0, now - d.since));
}

export function Deck({ edition, startAt, savedRev = 0, onOpenStats, exports = 0, inView = true }: DeckProps) {
  throwIfForcedRenderError();
  const total = edition.stories.length;
  /** 1 to total are cards; total + 1 is the end card. */
  const [position, setPosition] = useState(Math.min(Math.max(startAt, 1), Math.max(total, 1)));
  const [side, setSide] = useState<Side>("front");
  // The deck shows once the opening card's card_shown is stored, so a visible
  // card always has its event (criterion 19); later cards log as they show.
  const [ready, setReady] = useState(false);
  const dwell = useRef<Dwell>({ ms: 0, since: inView ? Date.now() : null });
  const inViewRef = useRef(inView);
  const flipped = useRef(false);
  const pointer = useRef<{ x: number; y: number; left: number; width: number } | null>(null);
  /** Days since the last export while the end card shows the export line, else null. */
  const [reminder, setReminder] = useState<number | null>(null);
  const story: Story | undefined = edition.stories[position - 1];
  const atEnd = position > total;
  /** Whether the card on screen is saved; null until read from the saved store. */
  const [saved, setSaved] = useState<boolean | null>(null);
  const saving = useRef(false);

  useEffect(() => {
    if (!story) return;
    let live = true;
    void getSaved(story.id)
      .then((row) => {
        if (live) setSaved(row !== undefined);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [story, savedRev]);
  // A different card starts unknown, so a tap before its read can't act on the last card's state.
  useEffect(() => setSaved(null), [story]);

  // Pause and resume the card's dwell time as the deck leaves and comes back into view.
  useEffect(() => {
    inViewRef.current = inView;
    const now = Date.now();
    dwell.current = { ms: dwellMs(dwell.current, now), since: inView ? now : null };
  }, [inView]);

  useEffect(() => {
    dwell.current = { ms: 0, since: inViewRef.current ? Date.now() : null };
    flipped.current = false;
    if (!story) return;
    void logEvent("card_shown", {
      story_id: story.id,
      edition_version: edition.edition_version,
      position,
      score: story.score,
      topic: story.topic,
      is_update: story.is_update,
    }).finally(() => setReady(true));
  }, [edition, position, story]);

  useEffect(() => {
    setReminder(null);
    if (!atEnd) return;
    let live = true;
    void (async () => {
      const events = await getEvents();
      if (!live) return;
      const days = exportReminderDays(events, new Date());
      setReminder(days);
      await logEvent("end_card_shown", {
        edition_date: edition.edition_date,
        cards_seen: cardsSeen(events, edition.edition_date),
        active_seconds: activeSeconds(events, edition.edition_date, Date.now()),
        export_prompt_shown: days !== null,
      });
    })();
    return () => {
      live = false;
    };
  }, [atEnd, edition]);

  // An export made from Stats makes the last export today, so the line goes.
  useEffect(() => {
    if (exports > 0) setReminder(null);
  }, [exports]);

  const tapping = useRef(false);
  async function openStatsFromReminder() {
    if (reminder === null || tapping.current) return;
    tapping.current = true;
    try {
      await logEvent("export_prompt_tap", { days_since_export: reminder }).catch(() => {});
      onOpenStats?.();
    } finally {
      tapping.current = false;
    }
  }

  function advance(method: Method) {
    if (!story) return;
    void logEvent("card_advance", {
      story_id: story.id,
      from_position: position,
      method,
      dwell_ms: dwellMs(dwell.current, Date.now()),
      flipped: flipped.current,
    });
    // Recorded here, not in the effect: Preact runs effects after paint, so an
    // app closed straight after a swipe would otherwise reopen one card early.
    // The end card is not a card, so reopening after it shows the last card.
    if (position < total) rememberPosition(edition.edition_date, position + 1);
    setSide("front");
    setPosition(position + 1);
  }

  function back(method: Method) {
    if (position <= 1) return;
    // From the end card there is no story, so no card_back (known limit); the
    // last card's card_shown records the step.
    if (story) void logEvent("card_back", { story_id: story.id, from_position: position, method });
    rememberPosition(edition.edition_date, position - 1);
    setSide("front");
    setPosition(position - 1);
  }

  function flip() {
    if (!story) return;
    const to: Side = side === "front" ? "back" : "front";
    if (to === "back") flipped.current = true;
    void logEvent("card_flip", { story_id: story.id, position, to_side: to });
    setSide(to);
  }

  function readOriginal() {
    if (!story) return;
    void logEvent("read_original", {
      story_id: story.id,
      position,
      source: story.sources[0].name,
      from: "card",
    });
  }

  /** Tap Save (PRD section 4.1): toggles saved and logs save or unsave from the card. */
  async function toggleSave() {
    if (!story || saved === null || saving.current) return;
    saving.current = true;
    try {
      if (saved) {
        await unsaveStory(story.id);
        setSaved(false);
        await logEvent("unsave", { story_id: story.id, position, from: "card" });
      } else {
        await saveStory(story, edition.edition_date, position);
        setSaved(true);
        await logEvent("save", { story_id: story.id, position, from: "card" });
      }
    } finally {
      saving.current = false;
    }
  }

  function onPointerDown(e: PointerEvent) {
    // Links and buttons inside the card are never a tap zone (H6 contract).
    if ((e.target as Element | null)?.closest?.("a, button")) {
      pointer.current = null;
      return;
    }
    const box = (e.currentTarget as Element).getBoundingClientRect();
    pointer.current = { x: e.clientX, y: e.clientY, left: box.left, width: box.width };
    try {
      (e.currentTarget as Element).setPointerCapture(e.pointerId);
    } catch {
      // Capture is best effort; the gesture still ends on pointerup.
    }
  }

  function onPointerUp(e: PointerEvent) {
    const start = pointer.current;
    pointer.current = null;
    if (!start) return;
    const g = classifyGesture(e.clientX - start.x, e.clientY - start.y, start.x - start.left, start.width);
    if (!g) return;
    if (g.action === "back") back(g.method);
    else if (atEnd) return;
    else if (g.action === "advance") advance(g.method);
    else flip();
  }

  const gestures = {
    onPointerDown,
    onPointerUp,
    onPointerCancel: () => (pointer.current = null),
  };

  if (!ready && story) return null;

  return (
    <section
      class="screen deck"
      data-testid="screen-deck"
      data-edition-date={edition.edition_date}
      data-edition-version={String(edition.edition_version)}
    >
      {story && (
        <article
          class={`card card-${side}`}
          data-testid="card"
          data-story-id={story.id}
          data-position={String(position)}
          data-side={side}
          {...gestures}
        >
          <button
            type="button"
            class="save-button"
            aria-label="Save"
            aria-pressed={saved === true ? "true" : "false"}
            onClick={() => void toggleSave()}
          >
            <BookmarkIcon filled={saved === true} />
          </button>
          {side === "front" ? (
            <>
              <p class="card-topic">
                <span data-testid="card-topic">{story.topic}</span>
                {story.is_update && (
                  <span class="card-update" data-testid="card-update-label">
                    Update
                  </span>
                )}
              </p>
              <h2 class="card-headline" data-testid="card-headline">
                {story.headline}
              </h2>
              <p class="card-summary" data-testid="card-summary">
                {story.summary}
              </p>
              <p class="card-sources" data-testid="card-sources">
                {sourcesLabel(story)}
              </p>
            </>
          ) : (
            <div class="card-why" data-testid="card-why">
              <h2>{WHY_HEADING}</h2>
              {story.why && <p>{story.why}</p>}
              <a
                class="read-original"
                href={story.sources[0].url}
                target="_blank"
                rel="noopener noreferrer"
                onClick={readOriginal}
              >
                Read original
              </a>
            </div>
          )}
        </article>
      )}
      {atEnd && (
        <article class="card end-card" data-testid="end-card" {...gestures}>
          <p class="end-card-text">{END_CARD_TEXT}</p>
          <p class="end-card-count" data-testid="end-card-count">
            {total} of {total}
          </p>
          {reminder !== null && (
            <button type="button" class="export-reminder" data-testid="export-reminder" onClick={() => void openStatsFromReminder()}>
              {exportReminderText(reminder)}
            </button>
          )}
        </article>
      )}
      {!atEnd && (
        <div class="progress">
          <p data-testid="progress">
            {position} of {total}
          </p>
          <progress value={position} max={total} aria-label="Progress" aria-valuenow={position} aria-valuemax={total} />
        </div>
      )}
    </section>
  );
}
