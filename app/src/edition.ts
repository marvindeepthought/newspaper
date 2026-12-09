// Generated from pipeline/schemas/edition.schema.json by scripts/gen-edition-types.mjs.
// Do not edit by hand: run `npm run gen:types`. `npm run typecheck` fails if this drifts.

/**
 * The only contract between the pipeline and the app (TDD section 4). Word counts are whitespace-separated words.
 */
export interface Edition {
  /**
   * starts at 1; the app refuses a version it doesn't know
   */
  schema_version: 1;
  /**
   * the IST date
   */
  edition_date: string;
  /**
   * 1, then 2 for a re-run
   */
  edition_version: number;
  /**
   * ISO time with offset
   */
  published_at: string;
  /**
   * ordered by score, highest first
   *
   * @minItems 0
   * @maxItems 20
   */
  stories: Story[];
}
export interface Story {
  /**
   * hash of the canonical URL of the cluster's earliest item
   */
  id: string;
  /**
   * 12 words or fewer
   */
  headline: string;
  /**
   * 50 to 70 words
   */
  summary: string;
  /**
   * 45 words or fewer; null on thin stories
   */
  why: null | string;
  topic: "India" | "World" | "Business" | "Economy" | "Sports" | "Tech" | "Science";
  score: number;
  /**
   * true for a continuing story with a new fact
   */
  is_update: boolean;
  /**
   * the first is the Read original link
   *
   * @minItems 1
   */
  sources: [
    {
      name: string;
      url: string;
    },
    ...{
      name: string;
      url: string;
    }[]
  ];
}
