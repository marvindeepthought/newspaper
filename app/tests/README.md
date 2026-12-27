# App test contract (issue H6)

🆕 The black-box contract T2a to T2c (and H6's, A-issues' own unit tests) test against. Sources: PRD §4, §5.3, §8, §12; TDD §4, §5, §8, §12. A change here after T2 lands is a spec change (his OK). Tests never import app code except the unit-level modules named under "Unit API".

## Running

- `npm test`: Vitest, `app/tests/unit/**/*.test.ts(x)` and `tests/acceptance/app/**/*.test.ts(x)`. Node environment; tests that touch IndexedDB `import "fake-indexeddb/auto"` and give each test a fresh `globalThis.indexedDB = new IDBFactory()` followed by `closeDb()`.
- `npm run e2e`: Playwright on a production build (`vite preview`, port 4173), `app/tests/e2e/**/*.spec.ts` and `tests/acceptance/app/**/*.spec.ts`. WebKit with the "iPhone 15" device in CI; `PW_BROWSER=chromium` locally. Defaults: `timezoneId: "Asia/Kolkata"`, `locale: "en-IN"`, light color scheme, online, service workers allowed.
- Pending criteria: an acceptance test whose title contains `criterion_NN` calls `markPending(test.info().title)` first (`app/tests/pending.ts`); Vitest acceptance tests use `pendingIt(title, fn)` from `app/tests/pending-vitest.ts`, which is `it.fails` when the title's criterion is listed. Titles name their criterion, e.g. `criterion_11 six cards reach the end card`. 🆕 A pending line may also be one test's full title, which pends only that test (docs/agent-loop.md).
- Helpers live in `app/tests/helpers.ts` (test tooling, no app imports). Axe: `@axe-core/playwright`.

## Injecting an edition, the clock and the zone

| Need | How |
| --- | --- |
| Serve an edition | `serveEditions(page, { "2026-12-11": makeEdition({ date: "2026-12-11", count: 6 }) })`. The app fetches only `GET /editions/<IST date>.json` (same origin, `cache: "no-store"`, 3 s timeout); any date not in the map gets 404. Pass a function to change the answer mid-test (Delayed, then the file appears; v1, then v2). |
| A 404 / a broken file | map the date to `404` / `"broken"` (200 with invalid JSON). A file that parses but fails the schema (e.g. `schema_version: 2`, or 21 stories) is "invalid" too; build it from `makeEdition` and edit it. |
| Synthetic stories | `makeEdition({ date, count, version?, updates?: [positions] })`: schema-valid, synthetic text, ids `"0000000000000001"` (position in hex, 16 chars), headlines `Story <n> headline`, first source `Source <n>` at `https://example.com/story-<n>`. Never real article text. |
| Clock | `setClock(page, "2026-12-11T07:30:00+05:30")` before `goto` (Playwright `page.clock.install`). Then `page.clock.runFor("05:00")` for the 5-minute retry, `page.clock.setFixedTime` / `fastForward` to cross midnight. The app reads time only through `Date` and schedules only with `setTimeout`/`setInterval`, so the page clock controls both. |
| Zone | `test.use({ timezoneId: "Etc/GMT+5" })` for UTC−5 (criterion 28). The app derives the edition date with `Intl.DateTimeFormat` in `Asia/Kolkata`, never the device zone. |
| Offline | `context.setOffline(true)`; reload works offline because the service worker precaches the shell. The app reads `navigator.onLine` and listens to `online`/`offline`. |
| Background / return | `setVisibility(page, "hidden" \| "visible")`. The app treats `visibilitychange` to hidden as going to the background (logs `app_background`) and to visible as a return (retries if Delayed; re-checks the edition window). |
| Reopen the same day | `page.reload()` (same context keeps IndexedDB). A fresh install is a new `browser.newContext()`. |
| Standalone or Safari tab | `setStandalone(page, true \| false)` before `goto`. Standalone means `navigator.standalone === true` or `matchMedia("(display-mode: standalone)")` matches. |
| Theme | `test.use({ colorScheme: "dark" })` or `page.emulateMedia({ colorScheme })`. |
| Share sheet | `stubShare(page)` before `goto`; `sharedPayloads(page)` returns `[{ title, files: [{ name, type, text }] }]`. |
| Forced render error | `forceRenderError(page)` before `goto` sets `window.__NEWSPAPER_TEST__ = { throwOnRender: true }`; the card throws while rendering and the app shows the Error state. `clearForcedError(page)` then `pullDown(page)` retries. Inert when the global is absent. |
| Stored events | `readEvents(page)` reads the events store straight from IndexedDB, oldest first. `seedEvents(page, rows)` writes rows before the app's first load in that context (e.g. the stats fixture, or an `export` event 8 days ago for criterion 32). |

## Gestures

The card listens to Pointer Events, so mouse and touch both work. A **tap** is a pointerdown/up that moves under 10 px: left third = back, middle third = flip, right third = advance. A **swipe** is a horizontal move of at least 50 px that is larger than the vertical move: leftward = advance, rightward = back. A **pull-down** is a downward drag of at least 80 px starting in the top 40 px of a screen; it retries in the Delayed, Offline and Error states. Helpers: `tapCard(page, "left" | "middle" | "right")`, `swipe(page, "left" | "right")`, `pullDown(page)`. Buttons inside the card (Save, Read original) never count as a tap zone.

## Test ids and roles

| Element | Locator | Notes |
| --- | --- | --- |
| Screens | `getByTestId("screen-deck" \| "screen-saved" \| "screen-stats")` | exactly one visible |
| Header | `header-date`, buttons `getByRole("button", { name: "Saved" })`, `{ name: "Stats" }`; on Saved and Stats `{ name: "Back" }` returns to the deck | `screen-deck` carries `data-edition-date` and `data-edition-version` once loaded |
| State panel | `getByTestId("edition-state")` with `data-state="loading" \| "before_7" \| "delayed" \| "offline" \| "error"` | text below; Loading has no text |
| Card | `getByTestId("card")` (only the current one is visible) | `data-story-id`, `data-position` (1-based), `data-side="front" \| "back"` |
| Card front | `card-topic`, `card-headline`, `card-summary`, `card-sources` (e.g. `The Hindu + 2 more`), `card-update-label` (text `Update`, present only when `is_update`) | |
| Card back | `card-why` (heading `Why it matters`), Read original: `getByRole("link", { name: "Read original" })` | the link's `href` is `sources[0].url`, `target="_blank"`, `rel="noopener noreferrer"` |
| Save | `getByRole("button", { name: "Save" })` with `aria-pressed` | `aria-pressed="true"` when saved |
| Progress | `getByTestId("progress")` text `6 of 14`; `getByRole("progressbar")` with `aria-valuenow`/`aria-valuemax` | |
| End card | `getByTestId("end-card")`; `end-card-count` text `14 of 14`; `export-reminder` (a button) only when shown | |
| Saved list | `saved-list`, items `saved-item` (`data-story-id`), `saved-item-headline`, `saved-item-source`, `saved-item-date`; tap an item to expand: `saved-item-summary`, `saved-item-why`, link `Read original` | newest saved first |
| Saved actions | per item `getByRole("button", { name: "Remove" })`; then `getByRole("button", { name: "Undo" })` for 5 s; `getByRole("button", { name: "Clear all" })` opens `getByRole("alertdialog")` with buttons `Clear all` and `Cancel` | `saved-empty` for the empty state |
| Stats | `stats-opened`, `stats-finished`, `stats-median` (number of minutes, one decimal at most, `–` when none), `stats-dots` holding 21 `stats-dot` (`data-date`, `data-state="finished" \| "opened" \| "missed" \| "upcoming"`), `stats-earliest-event` and `stats-last-export` (`YYYY-MM-DD`, or `Never`), `getByRole("button", { name: "Export" })`; `stats-empty` for the empty state | |
| Install hint | `install-hint`, dismissed with `getByRole("button", { name: "Dismiss" })` | |

Every control has an accessible name (PRD §10).

## Exact on-screen strings (PRD §4)

| Where | Text |
| --- | --- |
| Before 7 AM | `Next edition at 7 AM.` |
| Delayed | `Edition delayed. Checking again in a few minutes.` |
| Offline, not cached | `You're offline. Today's edition will load when you're back online.` |
| Error | `Something went wrong. Pull down to retry.` |
| Install hint | `Add to Home Screen for the daily edition` (followed by the iOS steps) |
| End card | `That's today's edition. Next one at 7 AM.` |
| Export line | `Export your stats (last export N days ago)` |
| Saved empty | `Nothing saved. Tap the bookmark on a card to keep it.` |
| Stats empty | `No mornings yet. Stats start with your first edition.` |
| Card back heading | `Why it matters` |

Apostrophes are plain `'` (U+0027).

## Behaviour the tests may rely on

- Edition date is the IST date. 07:00:00 to 23:59:59 IST shows the edition; 00:00 to 06:59 shows Before 7 AM and fetches nothing. A deck open at midnight stays until the next `visibilitychange` to hidden and back, and its events keep the loaded edition date.
- Delayed: the app retries every 5 minutes while open, on every return, and on pull-down; each logs `edition_retry`. Never shows another date's edition.
- The first edition loaded each IST date is stored in the `edition` store and is the only source for that date afterwards (no refetch; criterion 26). Older days are deleted.
- The app reopens on the card of the last `card_shown` for today's edition.
- The install hint shows on an open in a Safari tab until dismissed; once an `install_hint_dismissed` event exists it never shows again.
- The export reminder shows when the last `export` event is 7 or more days old by IST date; with no export ever, it counts from the earliest stored event.
- Export hands `navigator.share` one file named `newspaper-events-<IST date>.jsonl`, type `text/plain`, holding every stored event as JSON Lines (one `EventRecord` per line, oldest first), and then logs `export` with `event_count` = the lines in the file.
- The app makes no network request except `/editions/<date>.json` and its own files.

## IndexedDB (TDD §4)

Database `newspaper`, version 1, exactly three stores:

| Store | keyPath | Indexes | Holds |
| --- | --- | --- | --- |
| `edition` | `edition_date` | none | `{ edition_date, edition, loaded_at }` |
| `saved` | `story_id` | `saved_at` | `{ story_id, story, edition_date, position, saved_at }` |
| `events` | `event_id` | `ts`, `name` | `EventRecord`, append-only |

There is no settings store. The install id is the `install_id` of the stored events (made once, on the first event, in the same transaction); the last card seen, the install-hint dismissal, the persistence request and the last export are all read back from events.

## Events (PRD §8.1, §8.2)

Every row (and every export line) is:

```json
{"event_id": "<uuid>", "install_id": "<uuid>", "app_version": "0.0.0+905ddc2f3a1b", "edition_date": "2026-12-11" | null,
 "device_time": "2026-12-11T07:30:00.000+05:30", "time_zone": "Asia/Kolkata", "online": true,
 "standalone": false, "theme": "light" | "dark", "name": "card_shown", "ts": 1796959200000,
 "fields": { ...the event's own PRD 8.1 fields... }}
```

Field names and value sets are `EventFields` in `app/src/events.ts`; positions are 1-based. `edition_date` is the deck's loaded edition date (null before one loads), never recomputed from the clock. Each user action logs exactly one row (criterion 19).

🆕 `storage_persist` {granted} logs the `navigator.storage.persist()` answer once, on first run (his 9 Dec card; A4). It is in `EventFields`.

## App version (A8) 🆕

`app_version` on every event is `<package.json version>+<commit>`, for example `0.0.0+905ddc2f3a1b`: the commit is the first 12 characters, lowercase hex, of the checked-out commit's sha. The version in front keeps the PRD 8.2 acceptance check (`x.y.z` first) true. `buildVersion(version, readHead, env)` in `app/build-version.ts` works it out: the commit is `readHead()`'s sha when it returns a 40-character hex sha (surrounding white space ignored), else `env.GITHUB_SHA` when that is one, else `unknown`. It never throws. `vite.config.ts` calls it, so the constant is the same under Vitest and in a build.

## Report a problem (A8) 🆕

**Signature.** `errorSignature(where, message)` returns `<where>: <message>` with the message cleaned in this order:

1. URLs (`http://`, `https://` or `www.`, up to white space, a quote, `)`, `]`, `<` or `>`) become `<url>`.
2. UUIDs, and hex runs of 8 or more characters that hold both a digit and a letter, become `<id>`.
3. Quoted text becomes `<text>`, quotes included: always inside double quotes (straight or curly) and backticks; inside single quotes (straight or curly) unless it is a plain identifier (letters, digits, `_`, `$`, `.`, at most 40 characters), which stays, because browsers name properties that way. A quote that never closes cleans to the end of the message. An apostrophe right after a letter or digit (`can't`) doesn't open a quote, and one right before a letter or digit (`'India's long day'`) doesn't close one.
4. Each remaining run of digits becomes `<n>`.
5. White space runs become one space, trimmed.

The whole signature is at most 120 characters. `where` is one of the app's own fixed names and is kept as it is. So two errors that differ only in a number, id or address share a signature. Quotes nested inside quotes of the same kind are not handled (docs/known-limits.md).

**Recent errors.** `recentErrors(events, now)` groups the `client_error` events with `ts` from 7 x 24 hours before `now` up to `now` (both ends included) by signature: `[{ signature, count }]`, most frequent first, ties by signature A to Z. Pure.

**The link's address.** `reportUrl(details)` returns `https://github.com/marvindeepthought/newspaper/issues/new` with exactly two query parameters:

- `title`: `App problem: <screen> screen`
- `body`: these lines, and nothing else about the phone or the reader:

```
What happened:


App version: 0.0.0+905ddc2f3a1b
Edition date: 2026-12-11
Screen: delayed
Online: yes
Errors in the last 7 days:
- 3 x load: Failed to fetch
```

With no errors the last line is `Errors in the last 7 days: none` and no list follows. When the stored errors could not be read, or have not been read yet (`errors: null`), it is `Errors in the last 7 days: unknown`, so a broken event store never reads as "no errors". At most the 10 first groups are listed; with more, a last line reads `- and <n> more signatures`. The whole address is at most 6,000 characters: groups are left off the end of the list (and counted in that last line) until it fits. `Online` is `yes` or `no`. In a signature, backslashes, backticks, `@`, `#`, `<`, `>`, `[`, `]`, `*` and `_` are escaped with a backslash in the body, so GitHub never reads one as a mention, link or tag (`<n>` is written `\<n\>`).

**On screen.** `getByRole("link", { name: "Report a problem" })` on Stats (its empty state included) and under the Error and Delayed text, outside `edition-state`; never on the deck, Saved, Loading, Before 7 AM or Offline. `target="_blank"`, `rel="noopener noreferrer"`. Next to it, `report-note` reads `Opens a public GitHub issue you can edit before you submit.` The address holds the values at the moment of the tap. `Edition date` is the deck's loaded edition date, or today's IST date when none is loaded. The app itself sends nothing: no request leaves it until the tap, and the tap only opens the address, which hands those lines to GitHub; the issue exists only once he submits it there. A pull-down on the Error and Delayed screens still retries, and a tap on the link is never a pull.

**Event.** Each tap logs one `report_problem_tap` {screen, error_count}; `error_count` is the sum of all groups' counts, or null when they are unknown.

**Stats list.** Under the heading `Errors in the last 7 days`, `stats-errors` holds one `stats-error` per group, in order, with `stats-error-signature` and `stats-error-count` (the number). With none, `stats-errors-empty` reads `None.`; while they are unknown neither element shows. The list shows in the Stats empty state too.

## Unit API (Vitest may import these)

| Module | Exports |
| --- | --- |
| `src/events.ts` | `logEvent(name, fields)`, `getInstallId()`, `setEventEditionDate(date)`, types `EventName`, `EventFields`, `EventRecord`, `EventContext` |
| `src/db.ts` | `openDb()`, `closeDb()`, `DB_NAME`, `DB_VERSION`, `STORES`, record types |
| `src/storage.ts` | `requestPersistenceOnFirstRun()`, `getEarliestEventDate()` (🆕 A4), `getStoredEdition`, `putEdition`, `saveStory`, `unsaveStory`, `restoreSaved`, `listSaved`, `clearSaved`, `getEvents`, `exportEventsJsonl` |
| `src/stats.ts` | `computeStats(events, today)` (pure) and `Stats` |
| 🆕 `src/report.ts` (A8) | `errorSignature`, `recentErrors`, `reportUrl`, types `ErrorGroup`, `ReportDetails`, `ReportScreen` |
| 🆕 `build-version.ts` (A8) | `buildVersion(version, readHead, env)` |
| `src/time.ts` | `istDate(now)`, `inEditionWindow(now)` |
| `src/edition.ts` | generated `Edition`, `Story` types (`npm run gen:types`; `npm run typecheck` fails on drift) |

In Node, `logEvent` reads context with fallbacks: `online` true without `navigator`, `standalone` false, `theme` `"light"` without `matchMedia`. Tests stub them with `vi.stubGlobal`.

Lint rule (H6 build step): ESLint fails on any call that updates or deletes on the events store (`put`, `delete`, `clear`, cursor `update`/`delete`) in `app/src/`.

## Shared stats fixture

`fixtures/stats/events.jsonl` is an export file (same format as Export) for 11 to 17 Dec 2026: 11, 14 and 17 finished; 12 and 15 opened; 13 and 16 missed (13 has an `app_open` and a Delayed state but no card). `fixtures/stats/expected.json` holds `today` and the `Stats` `computeStats` must return: 5 opened, 3 finished, median 8 minutes (17 Dec includes a 10-minute gap counted as 2), 21 dots from 11 Dec, earliest event 2026-12-11, last export 2026-12-14. P10's Python analysis reads the same file.
