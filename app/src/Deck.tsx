// The deck as A1a needs it: the pinned edition's cards, swipe left to advance,
// progress, and reopening on the last card seen today (PRD section 4.1). Stepping
// back, taps, flip, the Update label, Save, Read original and the end card come
// with A2.
import { useEffect, useRef, useState } from "preact/hooks";
import type { Edition, Story } from "./edition";
import { logEvent } from "./events";

const SWIPE_PX = 50;

export function sourcesLabel(story: Story): string {
  const more = story.sources.length - 1;
  return more > 0 ? `${story.sources[0].name} + ${more} more` : story.sources[0].name;
}

export function Deck({ edition, startAt }: { edition: Edition; startAt: number }) {
  const total = edition.stories.length;
  const [position, setPosition] = useState(Math.min(Math.max(startAt, 1), Math.max(total, 1)));
  const shownAt = useRef(Date.now());
  const pointer = useRef<{ x: number; y: number } | null>(null);
  const story = edition.stories[position - 1];

  useEffect(() => {
    shownAt.current = Date.now();
    if (!story) return;
    void logEvent("card_shown", {
      story_id: story.id,
      edition_version: edition.edition_version,
      position,
      score: story.score,
      topic: story.topic,
      is_update: story.is_update,
    });
  }, [edition, position, story]);

  function advance() {
    if (!story || position >= total) return;
    void logEvent("card_advance", {
      story_id: story.id,
      from_position: position,
      method: "swipe",
      dwell_ms: Date.now() - shownAt.current,
      flipped: false,
    });
    setPosition(position + 1);
  }

  function onPointerDown(e: PointerEvent) {
    pointer.current = { x: e.clientX, y: e.clientY };
    try {
      (e.currentTarget as Element).setPointerCapture(e.pointerId);
    } catch {
      // Capture is best effort; the swipe still ends on pointerup.
    }
  }

  function onPointerUp(e: PointerEvent) {
    const start = pointer.current;
    pointer.current = null;
    if (!start) return;
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    if (dx <= -SWIPE_PX && Math.abs(dx) > Math.abs(dy)) advance();
  }

  return (
    <section
      class="screen deck"
      data-testid="screen-deck"
      data-edition-date={edition.edition_date}
      data-edition-version={String(edition.edition_version)}
    >
      {story && (
        <article
          class="card"
          data-testid="card"
          data-story-id={story.id}
          data-position={String(position)}
          data-side="front"
          onPointerDown={onPointerDown}
          onPointerUp={onPointerUp}
          onPointerCancel={() => (pointer.current = null)}
        >
          <p class="card-topic" data-testid="card-topic">
            {story.topic}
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
        </article>
      )}
      <div class="progress">
        <p data-testid="progress">
          {position} of {total}
        </p>
        <progress value={position} max={total} aria-label="Progress" />
      </div>
    </section>
  );
}
