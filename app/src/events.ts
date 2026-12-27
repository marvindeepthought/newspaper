// The event logger (TDD section 5; PRD sections 8.1 and 8.2). The events store
// is append-only: this file only ever calls `add` on it (an ESLint rule enforces it).
import { openDb, STORES } from "./db";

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
  /** The navigator.storage.persist() answer, logged once on first run (TDD 5; Locked 9 Dec). */
  storage_persist: { granted: boolean };
  client_error: { where: string; message: string };
  /** A tap on "Report a problem" (A8); error_count sums the counts over all signatures, null when the errors could not be read. */
  report_problem_tap: { screen: "stats" | "error" | "delayed"; error_count: number | null };
}

export type EventName = keyof EventFields;

/** PRD 8.2: the context logEvent adds to every event. */
export interface EventContext {
  /** crypto.randomUUID(); the events store key. */
  event_id: string;
  /** Random UUID made once per install and kept (see getInstallId). */
  install_id: string;
  /** `<package.json version>+<commit>` at build time (app/tests/README.md, "App version"). */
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

let editionDate: string | null = null;
/** An install id handed out before any event was stored; the first event carries it. */
let pendingInstallId: string | null = null;

function pad(n: number, width = 2): string {
  return String(n).padStart(width, "0");
}

/** Device local time with milliseconds and offset, e.g. 2026-12-11T07:30:00.000+05:30. */
function deviceTime(d: Date): string {
  const off = -d.getTimezoneOffset();
  const sign = off >= 0 ? "+" : "-";
  const abs = Math.abs(off);
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}` +
    `${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
  );
}

function media(query: string): boolean {
  return typeof matchMedia === "function" ? matchMedia(query).matches : false;
}

function readContext(): Pick<EventContext, "online" | "standalone" | "theme"> {
  const nav = typeof navigator === "undefined" ? undefined : (navigator as Navigator & { standalone?: boolean });
  return {
    online: typeof nav?.onLine === "boolean" ? nav.onLine : true,
    standalone: nav?.standalone === true || media("(display-mode: standalone)"),
    theme: media("(prefers-color-scheme: dark)") ? "dark" : "light",
  };
}

type StoredListener = (name: EventName) => void;
const storedListeners = new Set<StoredListener>();

/** Calls `listener` after each event is stored; returns the unsubscribe. */
export function onEventStored(listener: StoredListener): () => void {
  storedListeners.add(listener);
  return () => void storedListeners.delete(listener);
}

/** Adds the PRD 8.2 context and appends one row to the events store. Resolves with the stored row. */
export async function logEvent<N extends EventName>(name: N, fields: EventFields[N]): Promise<EventRecord<N>> {
  const now = new Date();
  const db = await openDb();
  // One readwrite transaction: reading the install id and appending the row are atomic,
  // so the first event of an install makes the id exactly once.
  const tx = db.transaction(STORES.events, "readwrite");
  const first = await tx.store.openCursor();
  const installId = first?.value.install_id ?? pendingInstallId ?? crypto.randomUUID();
  const row: EventRecord<N> = {
    event_id: crypto.randomUUID(),
    install_id: installId,
    app_version: __APP_VERSION__,
    edition_date: editionDate,
    device_time: deviceTime(now),
    time_zone: canonicalZone(Intl.DateTimeFormat().resolvedOptions().timeZone),
    ...readContext(),
    name,
    ts: now.getTime(),
    fields,
  };
  await tx.store.add(row as EventRecord);
  await tx.done;
  pendingInstallId = null;
  for (const listener of storedListeners) listener(name);
  return row;
}

/** The install id: the install_id of the stored events; before any event, a new random UUID the first event will carry. */
export async function getInstallId(): Promise<string> {
  const db = await openDb();
  const first = await db.transaction(STORES.events).store.openCursor();
  if (first) return first.value.install_id;
  pendingInstallId ??= crypto.randomUUID();
  return pendingInstallId;
}

/** Sets the edition date that later events carry (the deck's loaded edition, or null). */
export function setEventEditionDate(date: string | null): void {
  editionDate = date;
}

/** Engines disagree on IANA aliases (Chromium says Asia/Calcutta, WebKit Asia/Kolkata);
 * events store the canonical name so exports compare across devices. */
export function canonicalZone(zone: string): string {
  return zone === "Asia/Calcutta" ? "Asia/Kolkata" : zone;
}
