// The Saved screen (PRD section 4.3): saved stories, newest first, each with its
// headline, source, the date saved and Read original; tap one to expand it to the
// summary and "why it matters"; Remove with a 5-second Undo; Clear all after a
// confirmation. Saved rows keep the whole card, so this works offline and after
// the edition expires. Every action logs its PRD 8.1 event.
import { useEffect, useRef, useState } from "preact/hooks";
import { WHY_HEADING, sourcesLabel } from "./Deck";
import type { SavedRecord } from "./db";
import { logEvent } from "./events";
import { clearSaved, listSaved, restoreSaved, unsaveStory } from "./storage";

export const SAVED_EMPTY_TEXT = "Nothing saved. Tap the bookmark on a card to keep it.";
/** How long Undo shows after a Remove [PRD 4.3 choice]. */
export const UNDO_MS = 5000;

const savedDate = new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric" });

/** The date saved as shown in the list, in IST (e.g. "11 Dec 2026"). */
export function savedDateLabel(savedAt: number): string {
  return savedDate.format(new Date(savedAt));
}

/** Seconds spent on a screen, for screen_view. */
export function screenSeconds(openedAt: number, now: number): number {
  return Math.max(0, Math.round((now - openedAt) / 1000));
}

export function Saved({ onBack }: { onBack: () => void }) {
  const [items, setItems] = useState<SavedRecord[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [undo, setUndo] = useState<SavedRecord | null>(null);
  const [confirming, setConfirming] = useState(false);
  const openedAt = useRef(Date.now());
  const undoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const busy = useRef(false);

  const refresh = async () => setItems(await listSaved());

  useEffect(() => {
    void refresh();
    return () => {
      if (undoTimer.current !== null) clearTimeout(undoTimer.current);
    };
  }, []);

  useEffect(() => {
    if (confirming) cancelRef.current?.focus();
  }, [confirming]);

  function clearUndo() {
    if (undoTimer.current !== null) clearTimeout(undoTimer.current);
    undoTimer.current = null;
    setUndo(null);
  }

  /** Back to the deck; screen_view carries the seconds spent here. */
  function back() {
    void logEvent("screen_view", { screen: "saved", seconds: screenSeconds(openedAt.current, Date.now()) });
    onBack();
  }

  function toggle(item: SavedRecord) {
    if (open === item.story_id) {
      setOpen(null);
      return;
    }
    setOpen(item.story_id);
    void logEvent("saved_open", { story_id: item.story_id });
  }

  async function remove(item: SavedRecord) {
    if (busy.current) return;
    busy.current = true;
    try {
      const removed = await unsaveStory(item.story_id);
      await refresh();
      if (!removed) return;
      if (undoTimer.current !== null) clearTimeout(undoTimer.current);
      setUndo(removed);
      undoTimer.current = setTimeout(() => {
        undoTimer.current = null;
        setUndo(null);
      }, UNDO_MS);
      await logEvent("unsave", { story_id: removed.story_id, position: removed.position, from: "saved_list" });
    } finally {
      busy.current = false;
    }
  }

  async function restore() {
    const record = undo;
    if (!record || busy.current) return;
    busy.current = true;
    try {
      clearUndo();
      await restoreSaved(record);
      await refresh();
      await logEvent("save", { story_id: record.story_id, position: record.position, from: "undo" });
    } finally {
      busy.current = false;
    }
  }

  async function clearAll() {
    if (busy.current) return;
    busy.current = true;
    try {
      setConfirming(false);
      clearUndo();
      const count = await clearSaved();
      await refresh();
      await logEvent("saved_clear_all", { count });
    } finally {
      busy.current = false;
    }
  }

  function readOriginal(item: SavedRecord) {
    void logEvent("read_original", {
      story_id: item.story_id,
      position: item.position,
      source: item.story.sources[0].name,
      from: "saved_list",
    });
  }

  return (
    <section class="screen saved" data-testid="screen-saved" aria-labelledby="saved-title">
      <header class="screen-header">
        <button type="button" class="header-button" onClick={back}>
          Back
        </button>
        <h1 id="saved-title">Saved</h1>
        {items !== null && items.length > 0 && (
          <button type="button" class="header-button" onClick={() => setConfirming(true)}>
            Clear all
          </button>
        )}
      </header>

      {items !== null && items.length === 0 && (
        <p class="saved-empty" data-testid="saved-empty">
          {SAVED_EMPTY_TEXT}
        </p>
      )}
      {items !== null && items.length > 0 && (
        <ul class="saved-list" data-testid="saved-list">
          {items.map((item) => {
            const expanded = open === item.story_id;
            const bodyId = `saved-body-${item.story_id}`;
            return (
              <li
                key={item.story_id}
                class="saved-item"
                data-testid="saved-item"
                data-story-id={item.story_id}
                onClick={(e) => {
                  // Remove and Read original act on their own; a tap anywhere else expands.
                  if ((e.target as Element | null)?.closest?.("a, .saved-remove")) return;
                  toggle(item);
                }}
              >
                <button type="button" class="saved-expand" aria-expanded={expanded ? "true" : "false"} aria-controls={bodyId}>
                  <span class="saved-item-headline" data-testid="saved-item-headline">
                    {item.story.headline}
                  </span>
                  <span class="saved-item-meta">
                    <span data-testid="saved-item-source">{sourcesLabel(item.story)}</span>
                    {" · "}
                    <time data-testid="saved-item-date" dateTime={new Date(item.saved_at).toISOString()}>
                      {savedDateLabel(item.saved_at)}
                    </time>
                  </span>
                </button>
                <div class="saved-actions">
                  <a
                    class="read-original"
                    href={item.story.sources[0].url}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={() => readOriginal(item)}
                  >
                    Read original
                  </a>
                  <button type="button" class="saved-remove" onClick={() => void remove(item)}>
                    Remove
                  </button>
                </div>
                {expanded && (
                  <div class="saved-body" id={bodyId}>
                    <p data-testid="saved-item-summary">{item.story.summary}</p>
                    <div data-testid="saved-item-why">
                      <h2>{WHY_HEADING}</h2>
                      {item.story.why && <p>{item.story.why}</p>}
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {undo && (
        <div class="undo-bar" role="status">
          <span>Removed.</span>
          <button type="button" class="header-button" onClick={() => void restore()}>
            Undo
          </button>
        </div>
      )}

      {confirming && (
        <div class="dialog-backdrop">
          <div
            class="dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="clear-title"
            aria-describedby="clear-text"
            onKeyDown={(e) => {
              if (e.key === "Escape") setConfirming(false);
            }}
          >
            <h2 id="clear-title">Clear all saved stories?</h2>
            <p id="clear-text">This removes every saved story from this phone. It can't be undone.</p>
            <div class="dialog-actions">
              <button type="button" class="header-button" ref={cancelRef} onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <button type="button" class="header-button danger" onClick={() => void clearAll()}>
                Clear all
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
