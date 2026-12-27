// Phone errors and "Report a problem" (issue A8; app/tests/README.md, "Report a problem").
// The address holds only the app version, edition date, screen, online state and
// error signatures with counts: never an event row, the install id, a save or story text.
import type { EventRecord } from "./events";

/** Where the link shows, and the `screen` field of `report_problem_tap`. */
export type ReportScreen = "stats" | "error" | "delayed";

export interface ErrorGroup {
  signature: string;
  count: number;
}

export interface ReportDetails {
  appVersion: string;
  editionDate: string;
  screen: ReportScreen;
  online: boolean;
  /** Null when the stored errors are unknown. */
  errors: readonly ErrorGroup[] | null;
}

const NEW_ISSUE_URL = "https://github.com/marvindeepthought/newspaper/issues/new";
const WINDOW_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_SIGNATURE = 120;
const MAX_LISTED = 10;
const MAX_URL = 6000;

const URL_TEXT = /(?:https?:\/\/|www\.)[^\s"'`“”‘’)\]<>]*/gi;
const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
const HEX_RUN = /[0-9a-f]{8,}/gi;
const IDENTIFIER = /^[A-Za-z0-9_$.]{1,40}$/;
const WORD_CHAR = /[\p{L}\p{N}]/u;
/** Each opening quote and what closes it. */
const DOUBLE_CLOSERS: Record<string, string> = { '"': '"', "`": "`", "“": "”", "”": "”" };
const SINGLE_QUOTES = "'‘’";

const isWordChar = (c: string | undefined): boolean => c !== undefined && WORD_CHAR.test(c);

/** The end of a single-quoted text opened at `open`: a quote not followed by a letter or digit, so an apostrophe inside doesn't close it. */
function singleQuoteEnd(text: string, open: number): number {
  for (let i = open + 1; i < text.length; i++) {
    if (SINGLE_QUOTES.includes(text[i]) && !isWordChar(text[i + 1])) return i;
  }
  return -1;
}

/** Replaces quoted text with <text>, except a plain identifier in single quotes. */
function cleanQuotes(text: string): string {
  let out = "";
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    const closer = DOUBLE_CLOSERS[c];
    const single = SINGLE_QUOTES.includes(c) && !isWordChar(text[i - 1]);
    if (closer === undefined && !single) {
      out += c;
      i += 1;
      continue;
    }
    const end = closer !== undefined ? text.indexOf(closer, i + 1) : singleQuoteEnd(text, i);
    if (end === -1) return `${out}<text>`;
    const keep = single && IDENTIFIER.test(text.slice(i + 1, end));
    out += keep ? text.slice(i, end + 1) : "<text>";
    i = end + 1;
  }
  return out;
}

/** One name for errors that differ only in a number, id, address or quoted text. */
export function errorSignature(where: string, message: string): string {
  const cleaned = cleanQuotes(
    message
      .replace(URL_TEXT, "<url>")
      .replace(UUID, "<id>")
      .replace(HEX_RUN, (run) => (/\d/.test(run) && /[a-f]/i.test(run) ? "<id>" : run)),
  )
    .replace(/\d+/g, "<n>")
    .replace(/\s+/g, " ")
    .trim();
  return `${where}: ${cleaned}`.slice(0, MAX_SIGNATURE);
}

/** The last 7 days' client_error events grouped by signature, most frequent first. Pure. */
export function recentErrors(events: readonly EventRecord[], now: Date): ErrorGroup[] {
  const to = now.getTime();
  const counts = new Map<string, number>();
  for (const e of events) {
    if (e.name !== "client_error" || e.ts < to - WINDOW_MS || e.ts > to) continue;
    const { where, message } = (e as EventRecord<"client_error">).fields;
    const signature = errorSignature(where, message);
    counts.set(signature, (counts.get(signature) ?? 0) + 1);
  }
  return [...counts]
    .map(([signature, count]) => ({ signature, count }))
    .sort((a, b) => b.count - a.count || (a.signature < b.signature ? -1 : 1));
}

/** Backslash-escapes what GitHub would read as a mention, link, tag or emphasis. */
const escapeMarkdown = (text: string): string => text.replace(/[\\`@#<>[\]*_]/g, "\\$&");

function urlListing(d: ReportDetails, listed: number): string {
  const errors = d.errors ?? [];
  const summary = d.errors === null ? " unknown" : errors.length === 0 ? " none" : "";
  const lines = [
    "What happened:",
    "",
    "",
    `App version: ${d.appVersion}`,
    `Edition date: ${d.editionDate}`,
    `Screen: ${d.screen}`,
    `Online: ${d.online ? "yes" : "no"}`,
    `Errors in the last 7 days:${summary}`,
    ...errors.slice(0, listed).map((e) => `- ${e.count} x ${escapeMarkdown(e.signature)}`),
  ];
  const left = errors.length - listed;
  if (left > 0) lines.push(`- and ${left} more signatures`);
  // URLSearchParams also copes with a character cut in half; %20 because not every reader takes "+" as a space.
  const query = new URLSearchParams({ title: `App problem: ${d.screen} screen`, body: lines.join("\n") });
  return `${NEW_ISSUE_URL}?${query.toString().replace(/\+/g, "%20")}`;
}

/** The pre-filled new-issue address on GitHub. */
export function reportUrl(details: ReportDetails): string {
  let listed = Math.min(details.errors?.length ?? 0, MAX_LISTED);
  let url = urlListing(details, listed);
  while (url.length > MAX_URL && listed > 0) {
    listed -= 1;
    url = urlListing(details, listed);
  }
  return url;
}
