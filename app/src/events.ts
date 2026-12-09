// The event logger (TDD section 5; PRD sections 8.1 and 8.2). Contract only
// (H6 step 0): the types are fixed; the functions are stubs.

export type Side = "front" | "back";
export type Method = "swipe" | "tap";
export type Screen = "deck" | "saved" | "stats";
export type EditionState = "before_7" | "delayed" | "offline" | "error";
export type RetryTrigger = "timer" | "return" | "pull";
export type RetryResult = "loaded" | "still_missing" | "invalid";
export type Topic = "India" | "World" | "Business" | "Economy" | "Sports" | "Tech" | "Science";

/** PRD 8.1: every event name and its own fields. Positions are 1-based. */
export interface EventFields {
  app_open: { first_run: boolean; standalone: boolean };
  app_background: { foreground_seconds: number };
  edition_load_started: { edition_date: string };
  edition_loaded: {
    edition_date: string;
    edition_version: number;
    card_count: number;
    from_cache: boolean;
    load_ms: number;
  };
  edition_state_shown: { state: EditionState; retry_count: number };
  edition_retry: { trigger: RetryTrigger; result: RetryResult };
  card_shown: {
    story_id: string;
    edition_version: number;
    position: number;
    score: number;
    topic: Topic;
    is_update: boolean;
  };
  card_flip: { story_id: string; position: number; to_side: Side };
  card_advance: {
    story_id: string;
    from_position: number;
    method: Method;
    dwell_ms: number;
    flipped: boolean;
  };
  card_back: { story_id: string; from_position: number; method: Method };
  end_card_shown: {
    edition_date: string;
    cards_seen: number;
    active_seconds: number;
    export_prompt_shown: boolean;
  };
  save: { story_id: string; position: number; from: "card" | "saved_list" | "undo" };
  unsave: { story_id: string; position: number; from: "card" | "saved_list" };
  read_original: { story_id: string; position: number; source: string; from: "card" | "saved_list" };
  saved_open: { story_id: string };
  saved_clear_all: { count: number };
  screen_view: { screen: Screen; seconds: number };
  export_prompt_tap: { days_since_export: number };
  export: { event_count: number };
  install_hint_shown: Record<string, never>;
  install_hint_dismissed: Record<string, never>;
  client_error: { where: string; message: string };
}

export type EventName = keyof EventFields;

/** PRD 8.2: the context logEvent adds to every event. */
export interface EventContext {
  /** crypto.randomUUID(); the events store key. */
  event_id: string;
  /** Random UUID made once per install and kept (see getInstallId). */
  install_id: string;
  /** package.json version at build time. */
  app_version: string;
  /** The edition date of the deck in view (setEventEditionDate), else null. Never recomputed from the clock. */
  edition_date: string | null;
  /** Device local time with offset, e.g. "2026-12-11T07:30:00.000+05:30". */
  device_time: string;
  /** IANA zone from Intl, e.g. "Asia/Kolkata". */
  time_zone: string;
  /** navigator.onLine; true when unknown. */
  online: boolean;
  /** navigator.standalone === true or display-mode standalone; false when unknown. */
  standalone: boolean;
  /** prefers-color-scheme; "light" when unknown. */
  theme: "light" | "dark";
}

/** One stored row, and one line of the export file. */
export type EventRecord<N extends EventName = EventName> = EventContext & {
  name: N;
  /** Epoch ms (Date.now()), for ordering; indexed. */
  ts: number;
  /** The event's own PRD 8.1 fields, nested so they never clash with the context. */
  fields: EventFields[N];
};

/** Adds the PRD 8.2 context and appends one row to the events store. Resolves with the stored row. */
export function logEvent<N extends EventName>(name: N, fields: EventFields[N]): Promise<EventRecord<N>> {
  void name;
  void fields;
  throw new Error("not implemented");
}

/** The install id: a random UUID made on first call and kept in IndexedDB; the same value ever after. */
export function getInstallId(): Promise<string> {
  throw new Error("not implemented");
}

/** Sets the edition date that later events carry (the deck's loaded edition, or null). */
export function setEventEditionDate(date: string | null): void {
  void date;
  throw new Error("not implemented");
}
