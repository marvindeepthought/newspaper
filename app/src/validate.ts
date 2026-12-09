// Edition file checks in code, mirroring pipeline/schemas/edition.schema.json
// (TDD section 4). A file that fails is treated like a 404 (TDD section 8).
import type { Edition } from "./edition";

const TOPICS = new Set(["India", "World", "Business", "Economy", "Sports", "Tech", "Science"]);
const DATE = /^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$/;
const ISO_TIME = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$/;
const STORY_ID = /^[0-9a-f]{16,64}$/;
const URL_RE = /^https?:\/\/[^\s/]+(\/\S*)?$/;

/** The schema versions this app knows. Any other version is refused (treated as missing). */
export const KNOWN_SCHEMA_VERSIONS: readonly number[] = [1];

type Obj = Record<string, unknown>;

const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const isInt = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v);
const wordCount = (s: string): number => s.trim().split(/\s+/).filter(Boolean).length;
const words = (v: unknown, min: number, max: number): boolean =>
  typeof v === "string" && wordCount(v) >= min && wordCount(v) <= max;

function onlyKeys(o: Obj, keys: readonly string[]): string | null {
  for (const k of keys) if (!(k in o)) return `missing ${k}`;
  for (const k of Object.keys(o)) if (!keys.includes(k)) return `unexpected ${k}`;
  return null;
}

const EDITION_KEYS = ["schema_version", "edition_date", "edition_version", "published_at", "stories"] as const;
const STORY_KEYS = ["id", "headline", "summary", "why", "topic", "score", "is_update", "sources"] as const;

function storyError(s: unknown, i: number): string | null {
  const at = `stories[${i}]`;
  if (!isObj(s)) return `${at} is not an object`;
  const keys = onlyKeys(s, STORY_KEYS);
  if (keys) return `${at}: ${keys}`;
  if (typeof s.id !== "string" || !STORY_ID.test(s.id)) return `${at}.id`;
  if (!words(s.headline, 1, 12)) return `${at}.headline`;
  if (!words(s.summary, 50, 70)) return `${at}.summary`;
  if (s.why !== null && !words(s.why, 1, 45)) return `${at}.why`;
  if (typeof s.topic !== "string" || !TOPICS.has(s.topic)) return `${at}.topic`;
  if (!isInt(s.score) || s.score < 0 || s.score > 10) return `${at}.score`;
  if (typeof s.is_update !== "boolean") return `${at}.is_update`;
  if (!Array.isArray(s.sources) || s.sources.length < 1) return `${at}.sources`;
  for (const [j, src] of s.sources.entries()) {
    if (!isObj(src) || onlyKeys(src, ["name", "url"])) return `${at}.sources[${j}]`;
    if (typeof src.name !== "string" || src.name.length < 1) return `${at}.sources[${j}].name`;
    if (typeof src.url !== "string" || !URL_RE.test(src.url)) return `${at}.sources[${j}].url`;
  }
  return null;
}

/** Why `data` is not a valid edition file, or null when it is. */
export function editionError(data: unknown): string | null {
  if (!isObj(data)) return "not an object";
  if (!KNOWN_SCHEMA_VERSIONS.includes(data.schema_version as number)) {
    return `unknown schema_version ${JSON.stringify(data.schema_version)}`;
  }
  const keys = onlyKeys(data, EDITION_KEYS);
  if (keys) return keys;
  if (typeof data.edition_date !== "string" || !DATE.test(data.edition_date)) return "edition_date";
  if (!isInt(data.edition_version) || data.edition_version < 1) return "edition_version";
  if (typeof data.published_at !== "string" || !ISO_TIME.test(data.published_at)) return "published_at";
  if (!Array.isArray(data.stories) || data.stories.length > 20) return "stories";
  for (const [i, s] of data.stories.entries()) {
    const err = storyError(s, i);
    if (err) return err;
  }
  return null;
}

export function isEdition(data: unknown): data is Edition {
  return editionError(data) === null;
}
