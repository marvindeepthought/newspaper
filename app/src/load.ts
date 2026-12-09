// Loading today's edition (PRD section 5.3; TDD sections 4 and 8). The edition
// stored for an IST date is the only source for that date once loaded, so a
// re-published version never replaces it on this phone (version pinning).
import type { Edition } from "./edition";
import { logEvent } from "./events";
import { getStoredEdition, putEdition } from "./storage";
import { editionError } from "./validate";

/** TDD section 8: the app fetches the edition itself with a 3-second timeout. */
export const FETCH_TIMEOUT_MS = 3000;

export type FetchResult =
  | { status: "ok"; edition: Edition }
  /** 404, or a file that fails the schema (treated like a 404). */
  | { status: "missing"; reason: "not_found" | "invalid" }
  /** No answer: offline, a network error or the timeout. */
  | { status: "unreachable" };

export type LoadResult =
  | { status: "loaded"; edition: Edition; fromCache: boolean }
  | { status: "missing"; reason: "not_found" | "invalid" }
  | { status: "unreachable" };

export const editionUrl = (date: string): string => `/editions/${date}.json`;

/** One GET of `/editions/<date>.json`: no HTTP cache, 3-second timeout, schema-checked. Logs client_error on an invalid file. */
export async function fetchEdition(date: string, timeoutMs = FETCH_TIMEOUT_MS): Promise<FetchResult> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let res: Response;
  let body: string;
  try {
    res = await fetch(editionUrl(date), { cache: "no-store", signal: controller.signal });
    body = await res.text();
  } catch {
    return { status: "unreachable" };
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    if (res.status === 404) return { status: "missing", reason: "not_found" };
    return { status: "unreachable" };
  }
  let data: unknown;
  let problem: string | null;
  try {
    data = JSON.parse(body);
    problem = editionError(data);
  } catch {
    problem = "not JSON";
  }
  if (!problem && (data as Edition).edition_date !== date) {
    problem = `edition_date ${(data as Edition).edition_date} for ${date}`;
  }
  if (problem) {
    await logEvent("client_error", { where: "edition_fetch", message: `invalid edition file: ${problem}`.slice(0, 200) });
    return { status: "missing", reason: "invalid" };
  }
  return { status: "ok", edition: data as Edition };
}

/**
 * Today's edition for an IST date: the stored copy if there is one (no request),
 * else one fetch (none while the browser reports offline), stored on success.
 * Logs edition_load_started before a fetch and edition_loaded on success.
 */
export async function loadEdition(date: string): Promise<LoadResult> {
  const started = Date.now();
  const stored = await getStoredEdition(date);
  let edition: Edition;
  let fromCache: boolean;
  if (stored) {
    edition = stored;
    fromCache = true;
  } else {
    // No network and nothing stored: don't wait on a request that cannot answer (the Offline state).
    if (navigator.onLine === false) return { status: "unreachable" };
    await logEvent("edition_load_started", { edition_date: date });
    const got = await fetchEdition(date);
    if (got.status !== "ok") return got;
    await putEdition(got.edition);
    // Whatever is stored wins: if another tab stored a version first, use that one.
    edition = (await getStoredEdition(date)) ?? got.edition;
    fromCache = false;
  }
  await logEvent("edition_loaded", {
    edition_date: date,
    edition_version: edition.edition_version,
    card_count: edition.stories.length,
    from_cache: fromCache,
    load_ms: Date.now() - started,
  });
  return { status: "loaded", edition, fromCache };
}
