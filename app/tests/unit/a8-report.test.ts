// Issue A8, criteria A8-2 and A8-3 (and the count A8-4 logs), the pure half:
// error signatures, the 7-day grouping and the issue address
// (tests/README.md, "Report a problem (A8)"). All text here is made up.
import { describe, expect, it } from "vitest";
import type { EventRecord } from "../../src/events";
import { errorSignature, recentErrors, reportUrl, type ErrorGroup, type ReportDetails } from "../../src/report";

const UUID = "7f3c2a10-5b4e-4c6d-9a8b-1e2f3a4b5c6d";
const NOW = new Date("2026-12-11T07:30:00+05:30");
const WEEK = 7 * 24 * 60 * 60 * 1000;

describe("A8-2 errorSignature", () => {
  const cases: [rule: string, message: string, cleaned: string][] = [
    ["a plain message stays as it is", "Failed to fetch", "Failed to fetch"],
    // URLs
    ["a URL", "Failed to load https://example.com/story-7?ref=home#top", "Failed to load <url>"],
    ["an http URL mid-message", "GET http://localhost:4173/editions/2026-12-11.json failed", "GET <url> failed"],
    ["two URLs", "https://example.com/a then https://example.org/b", "<url> then <url>"],
    ["a www. link", "Cannot open www.example.com/story-7?ref=home now", "Cannot open <url> now"],
    ["a URL ends at )", "at render (https://example.com/a.js:10:5) again", "at render (<url>) again"],
    ["a URL ends at ]", "see [www.example.com/a] again", "see [<url>] again"],
    ["a URL ends at < and >", "see <https://example.com/a> or https://example.com/b<br", "see <<url>> or <url><br"],
    ["a URL ends at a quote", 'src=https://example.com/a"Story seven" now', "src=<url><text> now"],
    // UUIDs and hex runs
    ["a UUID", `No row for ${UUID} found`, "No row for <id> found"],
    ["a 16-character id with a digit and a letter", "Story 00000000000000aa missing", "Story <id> missing"],
    ["a long run of digits alone is a number", "Story 0000000000000007 missing", "Story <n> missing"],
    ["a hex run of exactly 8 with a digit", "chunk abcdef12 missing", "chunk <id> missing"],
    ["a hex run of 7 is not an id", "chunk abcdef1 missing", "chunk abcdef<n> missing"],
    ["a hex run with no digit is a word", "defaced facade deadbeef", "defaced facade deadbeef"],
    // Closed quotes
    ["double-quoted story text", 'Cannot render "Story seven headline" now', "Cannot render <text> now"],
    ["single-quoted story text", "Cannot render 'Story seven headline' now", "Cannot render <text> now"],
    ["backticked story text", "Cannot render `Story seven headline` now", "Cannot render <text> now"],
    ["quoted text that opens the message", "'Story seven headline' is not valid", "<text> is not valid"],
    ["a quoted identifier stays, quotes included", "Cannot read properties of undefined (reading 'headline')", "Cannot read properties of undefined (reading 'headline')"],
    ["single-quoted identifiers with $, _ and . stay", "No '$store_a.key' or 'db.saved'", "No '$store_a.key' or 'db.saved'"],
    ["one plain word in double quotes is text", 'Cannot render "Monsoon" now', "Cannot render <text> now"],
    ["one plain word in backticks is text", "Cannot render `Monsoon` now", "Cannot render <text> now"],
    ["a quoted identifier's digits still become <n>", "No property 's1'", "No property 's<n>'"],
    ["a quoted name of 40 characters stays", `No '${"a".repeat(40)}' key`, `No '${"a".repeat(40)}' key`],
    ["a quoted name of 41 characters is text", `No '${"a".repeat(41)}' key`, "No <text> key"],
    ["a hyphen makes it text", "No 'front-page' key", "No <text> key"],
    ["a single quote after a sign opens a quote", "key='Story seven headline' now", "key=<text> now"],
    // Curly quotes
    ["curly double-quoted story text", "Cannot render \u201cStory seven headline\u201d now", "Cannot render <text> now"],
    ["one plain word in curly double quotes is text", "Cannot render \u201cMonsoon\u201d now", "Cannot render <text> now"],
    ["curly single-quoted story text", "Cannot render \u2018Story seven headline\u2019 now", "Cannot render <text> now"],
    ["a curly single-quoted identifier stays", "No \u2018db.saved\u2019 key", "No \u2018db.saved\u2019 key"],
    ["an unclosed curly double quote", "Unexpected token in \u201cStory seven head", "Unexpected token in <text>"],
    ["an unclosed curly single quote", "Unexpected token in \u2018Story seven head", "Unexpected token in <text>"],
    ["a curly apostrophe inside a word is not a quote", "can\u2019t open it, won\u2019t retry", "can\u2019t open it, won\u2019t retry"],
    ["two quoted texts", 'Got "first story text" not "second story text" here', "Got <text> not <text> here"],
    ["a quoted URL is text", 'Bad address "https://example.com/story-7"', "Bad address <text>"],
    ["a quoted UUID is text", `No key "${UUID}" here`, "No key <text> here"],
    ["an apostrophe inside double quotes", `Cannot render "India's long day" now`, "Cannot render <text> now"],
    ["an apostrophe inside single quotes does not close them", "Cannot render 'India's long day' now", "Cannot render <text> now"],
    // Unclosed quotes
    ["an unclosed double quote", 'Unexpected token in "Story seven head', "Unexpected token in <text>"],
    ["an unclosed backtick", "Unexpected token in `Story seven head", "Unexpected token in <text>"],
    ["an unclosed single quote after a space", "Unexpected token in 'Story seven head", "Unexpected token in <text>"],
    ["an unclosed single quote after a bracket", "Unexpected token ('Story seven head", "Unexpected token (<text>"],
    ["an unclosed single quote before one plain word", "Unexpected token in 'Monsoon", "Unexpected token in <text>"],
    ["a closed quote, then an unclosed one", "Key 'headline' holds \"Story seven head", "Key 'headline' holds <text>"],
    // Apostrophes
    ["an apostrophe inside a word is not a quote", "can't open the database", "can't open the database"],
    ["two apostrophes do not make a quote", "can't open it, won't retry", "can't open it, won't retry"],
    ["an apostrophe after a word or a digit is not a quote", "the readers' list for a 6' door", "the readers' list for a <n>' door"],
    // Digits and white space
    ["each run of digits", "Status 503 after 3 tries", "Status <n> after <n> tries"],
    ["digits inside a word", "line12:34", "line<n>:<n>"],
    ["white space runs become one space, trimmed", "  Failed \n\t to   fetch \n", "Failed to fetch"],
  ];
  it.each(cases)("A8-2 %s", (_rule, message, cleaned) => {
    expect(errorSignature("load", message)).toBe(`load: ${cleaned}`);
  });

  it("A8-2 the signature starts with where", () => {
    expect(errorSignature("window", "Failed to fetch")).toBe("window: Failed to fetch");
    expect(errorSignature("promise", "Failed to fetch")).toBe("promise: Failed to fetch");
  });

  it("A8-2 errors that differ only in a number, an id or an address share one signature", () => {
    const of = (n: number, id: string, url: string) => errorSignature("render", `Try ${n}: story ${id} from ${url}`);
    const a = of(1, "00000000000000aa", "https://example.com/story-1");
    expect(a).toBe("render: Try <n>: story <id> from <url>");
    expect(of(27, UUID, "http://example.org/x/y?z=1")).toBe(a);
  });

  it("A8-2 the whole signature is at most 120 characters, where included", () => {
    const words = "broken thing ".repeat(30).trim();
    const cut = errorSignature("window", words);
    expect(cut.length).toBeLessThanOrEqual(120);
    expect(cut.length).toBeGreaterThanOrEqual(110);
    expect(`window: ${words}`.startsWith(cut.slice(0, 110))).toBe(true);
    const fits = "x".repeat(120 - "load: ".length);
    expect(errorSignature("load", fits)).toBe(`load: ${fits}`);
    expect(errorSignature("load", `${fits}x`).length).toBeLessThanOrEqual(120);
  });

  it("A8-2 cleaning comes before the cut, so a long quoted text leaves nothing behind", () => {
    const story = "secret headline words ".repeat(20);
    expect(errorSignature("load", `Bad "${story}" at 5`)).toBe("load: Bad <text> at <n>");
  });
});

let nextId = 0;
function row(name: string, ts: number, fields: Record<string, unknown>): EventRecord {
  nextId += 1;
  return {
    event_id: `00000000-0000-4000-8000-${String(nextId).padStart(12, "0")}`,
    install_id: UUID,
    app_version: "0.0.0+905ddc2f3a1b",
    edition_date: null,
    device_time: "2026-12-11T07:30:00.000+05:30",
    time_zone: "Asia/Kolkata",
    online: true,
    standalone: true,
    theme: "light",
    name,
    ts,
    fields,
  } as unknown as EventRecord;
}
const err = (ts: number, message: string, where = "load") => row("client_error", ts, { where, message });

describe("A8-2 recentErrors", () => {
  const at = NOW.getTime();

  it("A8-2 groups client_error events by signature with their counts", () => {
    const events = [
      err(at - 5000, "Status 500"),
      err(at - 4000, "Failed to fetch"),
      err(at - 3000, "Status 503"),
      err(at - 2000, "Status 404"),
      err(at - 1000, "Status 404", "window"),
    ];
    expect(recentErrors(events, NOW)).toEqual([
      { signature: "load: Status <n>", count: 3 },
      { signature: "load: Failed to fetch", count: 1 },
      { signature: "window: Status <n>", count: 1 },
    ]);
  });

  it("A8-2 the window is 7 x 24 hours up to now, both ends included", () => {
    const events = [
      err(at - WEEK - 1, "too old"),
      err(at - WEEK, "oldest kept"),
      err(at, "newest kept"),
      err(at + 1, "in the future"),
    ];
    expect(recentErrors(events, NOW)).toEqual([
      { signature: "load: newest kept", count: 1 },
      { signature: "load: oldest kept", count: 1 },
    ]);
  });

  it("A8-2 the most frequent comes first; ties go by signature A to Z, whatever the event order", () => {
    const events = [
      err(at - 1, "cherry"),
      err(at - 2, "banana"),
      err(at - 3, "date"),
      err(at - 4, "apple"),
      err(at - 5, "date"),
      err(at - 6, "banana"),
      err(at - 7, "date"),
    ];
    const want = [
      { signature: "load: date", count: 3 },
      { signature: "load: banana", count: 2 },
      { signature: "load: apple", count: 1 },
      { signature: "load: cherry", count: 1 },
    ];
    expect(recentErrors(events, NOW)).toEqual(want);
    expect(recentErrors([...events].reverse(), NOW)).toEqual(want);
  });

  it("A8-2 only client_error events count, and with none the list is empty", () => {
    const others = [
      row("app_open", at - 10, { first_run: true, standalone: true }),
      row("card_shown", at - 9, { story_id: "0000000000000001", position: 1 }),
      row("report_problem_tap", at - 8, { screen: "stats", error_count: 4 }),
    ];
    expect(recentErrors([], NOW)).toEqual([]);
    expect(recentErrors(others, NOW)).toEqual([]);
    expect(recentErrors([...others, err(at - 7, "boom")], NOW)).toEqual([{ signature: "load: boom", count: 1 }]);
  });

  it("A8-2 is pure: the same answer twice, and the events are left alone", () => {
    const events = [err(at - 1, "b"), err(at - 2, "a"), err(at - 3, "a")];
    const copy = structuredClone(events);
    const first = recentErrors(events, NOW);
    expect(first).toEqual([
      { signature: "load: a", count: 2 },
      { signature: "load: b", count: 1 },
    ]);
    expect(recentErrors(events, NOW)).toEqual(first);
    expect(events).toEqual(copy);
  });
});

const DETAILS: ReportDetails = {
  appVersion: "0.0.0+905ddc2f3a1b",
  editionDate: "2026-12-11",
  screen: "delayed",
  online: true,
  errors: [{ signature: "load: Failed to fetch", count: 3 }],
};
const parse = (d: Partial<ReportDetails>) => new URL(reportUrl({ ...DETAILS, ...d }));
const body = (d: Partial<ReportDetails>) => parse(d).searchParams.get("body")!;
const lines = (errors: readonly ErrorGroup[]) => body({ errors }).split("\n").slice(7);

describe("A8-3 reportUrl", () => {
  it("A8-3 the address is this repo's new-issue page with exactly title and body", () => {
    const url = parse({});
    expect(`${url.origin}${url.pathname}`).toBe("https://github.com/marvindeepthought/newspaper/issues/new");
    expect([...url.searchParams.keys()].sort()).toEqual(["body", "title"]);
    expect(url.hash).toBe("");
    expect(url.username + url.password).toBe("");
  });

  it.each(["stats", "error", "delayed"] as const)("A8-3 the title and the Screen line name the %s screen", (screen) => {
    expect(parse({ screen }).searchParams.get("title")).toBe(`App problem: ${screen} screen`);
    expect(body({ screen }).split("\n")).toContain(`Screen: ${screen}`);
  });

  it("A8-3 the body is exactly the contract's lines", () => {
    expect(body({})).toBe(
      [
        "What happened:",
        "",
        "",
        "App version: 0.0.0+905ddc2f3a1b",
        "Edition date: 2026-12-11",
        "Screen: delayed",
        "Online: yes",
        "Errors in the last 7 days:",
        "- 3 x load: Failed to fetch",
      ].join("\n"),
    );
  });

  it("A8-3 offline and with no errors: Online: no, and the last line says none", () => {
    expect(body({ online: false, errors: [], screen: "stats" })).toBe(
      [
        "What happened:",
        "",
        "",
        "App version: 0.0.0+905ddc2f3a1b",
        "Edition date: 2026-12-11",
        "Screen: stats",
        "Online: no",
        "Errors in the last 7 days: none",
      ].join("\n"),
    );
  });

  it.each(["stats", "error", "delayed"] as const)("A8-3 errors that could not be read (null) are unknown, not none, on %s", (screen) => {
    expect(body({ errors: null, screen })).toBe(
      [
        "What happened:",
        "",
        "",
        "App version: 0.0.0+905ddc2f3a1b",
        "Edition date: 2026-12-11",
        `Screen: ${screen}`,
        "Online: yes",
        "Errors in the last 7 days: unknown",
      ].join("\n"),
    );
  });

  const groups = (n: number): ErrorGroup[] =>
    Array.from({ length: n }, (_, i) => ({ signature: `load: ${"abcdefghijklmnop"[i]} failed`, count: 20 - i }));
  const listed = (n: number) => groups(n).map((g) => `- ${g.count} x ${g.signature}`);

  it("A8-3 ten groups are all listed, in the order given, with no more line", () => {
    expect(lines(groups(10))).toEqual(["Errors in the last 7 days:", ...listed(10)]);
  });

  it.each([11, 13])("A8-3 of %i groups the first 10 are listed and a last line counts the rest", (n) => {
    expect(lines(groups(n))).toEqual(["Errors in the last 7 days:", ...listed(10), `- and ${n - 10} more signatures`]);
  });

  it.each(["\\", "`", "@", "#", "<", ">", "[", "]", "*", "_"])("A8-3 %s in a signature is escaped with a backslash", (c) => {
    expect(lines([{ signature: `load: x${c}y${c}`, count: 1 }])[1]).toBe(`- 1 x load: x\\${c}y\\${c}`);
  });

  it("A8-3 a signature with mentions, links and tags reaches the body escaped, and nowhere else", () => {
    const signature = "render: <text> @someone #12 [a](b) `c` *d* e_f <n>";
    const url = parse({ errors: [{ signature, count: 2 }] });
    expect(url.searchParams.get("body")!.split("\n").at(-1)).toBe(
      "- 2 x render: \\<text\\> \\@someone \\#12 \\[a\\](b) \\`c\\` \\*d\\* e\\_f \\<n\\>",
    );
    expect(url.searchParams.get("title")).toBe("App problem: delayed screen");
  });

  it("A8-3 a backslash before a special character cannot undo its escape", () => {
    expect(lines([{ signature: "load: a\\@b", count: 1 }])[1]).toBe("- 1 x load: a\\\\\\@b");
  });

  // Each signature is a full 120 characters: in an address one of these takes 6 or 9 characters each.
  const long = (n: number, c: string): ErrorGroup[] =>
    Array.from({ length: n }, (_, i) => ({ signature: `load: ${"abcdefghijklmnop"[i]} `.padEnd(120, c), count: 20 - i }));
  it.each([
    ["10 groups of Hindi letters", 10, "\u0915"],
    ["13 groups of Hindi letters", 13, "\u0915"],
    ["10 groups of characters that get escaped", 10, "<"],
    ["13 groups of characters that get escaped", 13, "<"],
  ])("A8-3 the whole address is at most 6,000 characters: %s", (_what, n, c) => {
    const errors = long(n, c);
    const line = (g: ErrorGroup) => `- ${g.count} x ${g.signature.replace(/</g, "\\<")}`;
    const href = reportUrl({ ...DETAILS, errors });
    expect(href.length).toBeLessThanOrEqual(6000);
    expect(new URL(href).href.length).toBeLessThanOrEqual(6000);
    const got = lines(errors);
    const kept = got.length - 2;
    expect(kept).toBeGreaterThan(0);
    expect(kept).toBeLessThan(10);
    expect(got).toEqual([
      "Errors in the last 7 days:",
      ...errors.slice(0, kept).map(line),
      `- and ${n - kept} more signatures`,
    ]);
    // No more groups are left off than needed: one more line would not have fitted.
    expect(href.length + encodeURIComponent(`${line(errors[kept])}\n`).length).toBeGreaterThan(6000);
  });

  it("A8-3 ten full-length plain signatures fit, so none is left off", () => {
    expect(lines(long(10, "x"))).toEqual(["Errors in the last 7 days:", ...long(10, "x").map((g) => `- ${g.count} x ${g.signature}`)]);
  });

  it.each([0, 1])("A8-3 a signature cut at 120 characters among emoji still makes an address (offset %i)", (offset) => {
    const signature = errorSignature("load", "x".repeat(offset) + "\u{1F4F0}".repeat(100));
    expect(signature.length).toBeLessThanOrEqual(120);
    const url = parse({ errors: [{ signature, count: 1 }] });
    expect(url.href.length).toBeLessThanOrEqual(6000);
    expect(url.searchParams.get("body")!.split("\n").at(-1)).toMatch(/^- 1 x load: x?\u{1F4F0}{50}/u);
  });

  it("A8-3 characters that mean something in an address stay inside the body", () => {
    const signature = "load: a&title=b c+d %41 = ? é";
    const url = parse({ errors: [{ signature, count: 1 }] });
    expect([...url.searchParams.keys()].sort()).toEqual(["body", "title"]);
    expect(url.searchParams.get("title")).toBe("App problem: delayed screen");
    expect(url.searchParams.get("body")!.split("\n").at(-1)).toBe(`- 1 x ${signature}`);
  });

  it("A8-3 from stored errors to address: story text, install id, story id and link never get through", () => {
    const at = NOW.getTime();
    const events = [
      row("card_shown", at - 9, { story_id: "0000000000000007", position: 7 }),
      row("save", at - 8, { story_id: "0000000000000007", position: 7, from: "card" }),
      err(at - 7, `Cannot render "Story seven headline" of 0000000000000007`, "render"),
      err(at - 6, `Install ${UUID} cannot open https://example.com/story-7`),
      err(at - 5, "Unexpected token in 'Story seven head"),
    ];
    const url = parse({ errors: recentErrors(events, NOW) });
    expect(url.searchParams.get("body")!.split("\n").slice(7)).toEqual([
      "Errors in the last 7 days:",
      "- 1 x load: Install \\<id\\> cannot open \\<url\\>",
      "- 1 x load: Unexpected token in \\<text\\>",
      "- 1 x render: Cannot render \\<text\\> of \\<n\\>",
    ]);
    const all = decodeURIComponent(url.href.replace(/\+/g, " "));
    for (const secret of [UUID, "seven", "0000000000000007", "example.com", "card_shown", "save"]) expect(all).not.toContain(secret);
  });
});
