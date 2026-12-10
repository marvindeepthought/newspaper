# Known limits

🆕 Dormant code, known gaps and "revisit when" notes. Each is added in the PR that creates it. H1 extends this file.

## Guard (`.github/workflows/guard.yml`, `ops/guard.py`, `ops/guard_cli.py`), added by H3

- **It stops mistakes, not a determined cheater.** Agents post as the owner's GitHub account, so a label an agent adds looks like his. The rule that agents never add `approved-by-owner` is a convention; his review and merge are the real gate.
- 🆕 **It runs main's copy, through two workflows** (rebuilt 8 Dec). `guard-trigger.yml` runs on every pull request event, has no permissions and does nothing. Its completion starts `guard.yml` on `workflow_run`, which always runs main's copy of the workflow and of `ops/`; nothing from the pull request is checked out or run, and no secrets are used. A change to the guard is judged by the old guard and takes effect only after he merges it. The PR that brings this design gets no working guard run and is merged by his bypass.
- 🆕 **The verdict is a commit status `guard`** on the PR's head commit, not a check run. Whether the ruleset's required `guard` check accepts it is checked on the first run after merge; if not, the ruleset's check source needs changing (his settings).
- 🆕 **The label covers a commit.** The PR timeline gives the time of the latest `approved-by-owner` label (set by GitHub); the label event also starts `guard-trigger.yml`, and the trigger run for the PR (matched by PR number, or by head branch and repo, since listed runs often carry no PR) nearest that time (from 5 s before to 5 min after) gives the commit (its head SHA, set by GitHub). If any protected path differs between that commit and the head, the label comes off and the guard fails. If the commit can't be found or read, the label comes off too. A push landing in the seconds between his look and his click would be covered; that window is accepted.
- 🆕 **A PR can switch its own trigger off.** A PR that edits or deletes `guard-trigger.yml` changes a protected path; if the trigger then doesn't run, no `guard` status is posted and the ruleset blocks the merge (fails closed), unless he bypasses.
- 🆕 **Stale runs stay pending.** Each run first marks the commit `pending`. If the PR's head has moved, the old commit stays pending (unmergeable) and the newer push's run decides.
- 🆕 **The Actions event policy he added for `pull_request_target`** is no longer used by any workflow. It is harmless to leave; he can remove it any time.
- **Fails closed, needs a relabel:** 🆕 a label whose trigger run is older than the latest 1,000 trigger runs; a PR labelled before this guard merged (any open PR then needs relabelling); a labelled commit that was force-pushed away.
- 🆕 **A `guard` status can be forged.** Statuses belong to a commit and the latest one wins, so a workflow added by a PR from a branch in this repo could post `guard`=success over the real verdict (if PR workflows get `statuses: write`; unverified). Adding a workflow is a protected change, so the real guard fails it first, but a later forged status would replace that. The real status links its `guard.yml` run; 🆕 the merger recomputes the guard with main's code instead of trusting the status, and a status links its `guard.yml` run for anyone checking by hand. How to find that run reliably is checked on the first live run. A job named `guard` adds a check run beside it, with the same answer. Revisit with M2.
- 🆕 **One status for every PR on a commit.** If two open PRs into main share a head commit, both are judged and any failure fails the commit. PRs into other branches, and stacked PRs that only contain the commit, are not judged.
- 🆕 **A fork PR can't be approved by label.** Runs for fork PRs don't list the PR, so the labelled commit is never found and the label comes off (fails closed).
- 🆕 **Label timing.** The labelled commit is the trigger run created nearest to the label time (from 5 s before to 5 min after). A push within seconds of his click could be taken instead; if the label's run isn't listed yet when the guard runs, the label comes off and he relabels.
- **Size cap.** A pull request changing 3,000 or more files, or one whose file list can't be read in full, fails.
- **The live-key check** looks for the key's name, `secrets[`, `toJSON(secrets)` and `secrets: inherit` in every workflow except `daily.yml` and `secrets-check.yml`. A workflow could still reach a secret by other means; his review of `.github/` covers it.
- 🆕 **`ops/guard_cli.py`** (the API and git glue) has unit tests for finding the PR and the labelled commit; the API calls themselves are exercised only by live runs.

## Agent loop and schedules, added by H1 🆕

- 🆕 **Agents can't start workflows.** A dispatch from the agents' account gets 403, so every workflow start is the owner's: `dev-run` (evals, recordings), a `daily.yml --rerun`, and any rerun. Until that changes, a bad edition waits on him, and TDD §11's recovery table ("agent" for reruns) is wrong. A workflow can only be dispatched once it is on `main`, so every dispatch check is post-merge. Revisit if the app gains Actions write.
- 🆕 **One `approved-by-owner` label covered later pushes** until H3. Closed by H3's per-commit guard (section above).
- 🆕 **The 60-day schedule pause is unverified for this repo.** In a public repo GitHub pauses a schedule after 60 days without activity. Whether the daily commits to the orphan `data` branch count as activity is a guess; if they don't, `daily.yml` and `watchdog.yml` stop together. Revisit at 50 days after go-live: check the Actions tab, and re-enable (his login) if paused.
- 🆕 **Scheduler-stall blind spot** (TDD §11). The watchdog is a scheduled workflow too. If GitHub's scheduler stalls for hours, neither the daily run nor the watchdog starts, no email comes, and the app just shows Delayed. An outside dead-man service would close it, at the cost of a new account and host (G7). Revisit if it happens once.
- 🆕 **Prompts before evals** (approved 8 Dec). The v1 prompts in P2, P3 and P6 may merge before the eval exists; `daily.yml` is not switched on for real editions until E4 passes.

## Risk rating, added by M1 🆕

- 🆕 **It is a commit status, not a label.** Main's guard run posts status `risk` (always state success; the description starts `high` or `low` with the reasons). Labels would look like his (agents post as his account), so none are used. M2 reads the status from the `guard.yml` run, not by name, for the same forging reason as the guard.
- 🆕 **"Ready issue"** means the PR body's `Issue: <ID>` line names an open issue labelled `ready` whose title starts with that ID. A PR with no such line, or when the lookup fails, rates high. Since agents apply `ready` themselves (G2), this is a convention, not a check on him.
- 🆕 **Weakened tests.** Adding tests under `pipeline/` or `app/src/` stays low; deleting a test file or removing an assertion line from one rates high. Editing an assertion in place to something weaker is not caught.
- 🆕 **Content checks are pattern lists** (URLs, hosts, IPs, secret-like strings, skip markers). Broad on purpose (`token` alone rates high), so false highs are expected; a novel pattern can still slip through.
- 🆕 **"Main's copy" is structural.** The rating runs in `guard.yml` on `workflow_run`, which uses main's files; no unit test can show that. The first live run on a PR that edits `ops/risk.py` proves it.
- 🆕 **Each run first posts `risk` = high ("rating in progress")**, so an old `low` never stands while a run decides or after it errors.
- 🆕 **Content checks read the API's patches.** A file with no patch (binary or too big) rates high.
- 🆕 **Launch flag** is `config/launch.yaml` on main (`launched: false`). Missing or unreadable means launched, so everything rates high. Flip it at launch (a `config/` change, so high risk and his merge).
- 🆕 **Rating only, no effect yet.** Nothing reads `risk` until M2's enforcer.
- 🆕 `docs/known-limits.md` is exempt from the high-risk `docs/` folder (exact path, his 9 Dec card), so a builder PR's known-limits note doesn't force his merge. A PR could put something spec-like there and still auto-merge; the reviewer checks that notes there only describe limits.

## Reviewer status (`ops/review_status.py`), added by M5 🆕

- 🆕 **A PR comment, not a status (9 Dec).** The agents' access is refused every write under check-runs and, since 9 Dec, under statuses too (HTTP 403 from the proxy). So the verdict is a PR comment starting `<!-- reviewer-verdict sha=<SHA> state=<state> -->`. The merger counts only such comments by the repository owner's account, for the current head SHA; anyone can comment on a public repo, but only his account (which agents post as) counts.
- 🆕 **A convention, not a gate.** The reviewer posts as the owner's account, like every agent, so any agent could post a passing reviewer-verdict comment (an edited one never counts). His review and merge are the real gate; M2 must treat the status as a record of the review, not proof of it.
- 🆕 **Pinned to the reviewed commit.** The reviewer passes the SHA it reviewed (`git rev-parse HEAD` in its checkout); the script posts only if that is still the PR head, otherwise it posts nothing and exits 1. A push between that head read and the post (well under a second) is the only window left. A later push leaves the new head with no status.
- 🆕 **Only the last line counts.** A report whose last non-empty line isn't `Verdict: approve` or `Verdict: changes needed (<n> blocking)` with n of 1 or more posts `error`, never success. If the report has a Blocking section, an approve with items listed there, or a count that differs from the number listed, also posts `error` ("verdict does not match findings").

## Merge enforcer (`.github/workflows/merger.yml`, `ops/merge.py`, `ops/merge_cli.py`), added by M2 🆕

- 🆕 **Off until the switch PR.** `config/automerge.yaml` on main says `enabled: false`; it flips (his label, in the digest batch) after 3 PRs pass the guard cleanly and the M4 rollback is rehearsed (9 Dec policy). Until then the merger is a dry run that logs why each PR is held.
- 🆕 **It doesn't trust statuses.** The `guard` and `risk` statuses can be forged by a PR's own workflow, so the merger recomputes both with main's code. CI is read from workflow runs by name (`ops/expected-checks.txt`); a PR adding a workflow named `ci` would be high risk anyway (`.github/`), so it's never auto-merged.
- 🆕 **The reviewer check is a convention, not a gate.** The reviewer verdict (a PR comment) is posted by an agent with the same GitHub identity as the builders, so a builder could post it. The merger requires it, but it proves only that the loop was followed, not that a separate reviewer approved.
- 🆕 **Agents can bypass the ruleset themselves (live test, 8 Dec).** The `main` ruleset (29022159) gives the Repository admin role bypass `always`, and the API reports `current_user_can_bypass: always` for the agents' access, because agents act as his account. So agents could merge or push to main with no app; only CLAUDE.md stops them. Raised with him on a card. Setting the admin bypass to pull requests only would at least stop direct pushes.
- 🆕 **The app's key can merge any PR** while it's on the bypass list. It lives only in the `merger` environment (main only) and is read only by the `merge` job, which runs only when `decide` picked a PR. The merge call is pinned to the checked SHA, so a push after the check makes GitHub refuse it.
- 🆕 **Up to date means 0 commits behind main.** Agents must merge main into their branch; nothing does it for them.
- 🆕 **Speed.** It runs when `ci` or `guard` finishes and hourly; one run at a time, with at most one waiting. A merge may wait up to an hour.
- 🆕 **Unverified until the first run:** the `merger` environment's main-only branch rule (the API is closed to agents) and the `create-github-app-token` v3.4.0 inputs.

## Merge digest (`.github/workflows/digest.yml`, `ops/digest.py`, `ops/digest_cli.py`), added by M3 🆕

- 🆕 **Posted to issue #61 "Merge digest"** at 07:00 IST, only when something merged. He gets it by being subscribed to that issue (the agents opened it as his account, so he is). Pinning it is his one click; nothing depends on it.
- 🆕 **Risk is read from the `risk` status** on the merged head, which a PR's own workflow could forge (see Guard). It's informational; the merger itself recomputes risk.
- 🆕 **"Merged by enforcer"** means the merging account's login ends in `[bot]`; any other login shows as "owner".
- 🆕 **Window edges.** A scheduled run can start late; merges are counted by `merged_at` in the 24 hours before the run starts, so a late run can miss or repeat a merge at the edge. The weekly pick covers last Monday to Sunday (UTC) and is posted on Mondays.
- 🆕 **"Waiting on you"** lists open, non-draft PRs into main that main's risk rule rates high (or can't rate), and, until auto-merge is on, low-risk ones too (marked low risk, no label asked), with guard, CI and label state. It is posted even on a day with no merges.
- 🆕 **Reads up to 500 recently updated closed PRs.** More merges than that in a week would be missed (far beyond this project's pace).


## Pipeline contract (`pipeline/README.md`, `pipeline/models.py`), added by H4 🆕

- The CLI and stages are stubs that raise NotImplementedError until P1 to P9 land.
- The watchdog counts a run as started when its `runs/<date>/v*/` folder is on the `data` branch, and the run commits that folder at its end. A run that starts after about 06:03 IST and is still going at 06:11 raises a false `missing-run`. P9 kept it (see the P9 "Missing-run false alarm" note below); revisit with O3.
- Recorded replies are keyed by stage and call position (chunk, batch or story id), not by prompt text, so a stale recording still replays after a prompt change. Evals (TDD §12) catch reply quality; acceptance tests check only the code around the model.
- A "word" in the schema's word limits is a whitespace-separated token, and the schema doesn't check that stories are in score order; select is responsible for that order.
- The canonical URL behind story ids drops the query string. A feed that tells articles apart only by query (`?id=...`) would make two stories collide. Revisit in P7 if a locked feed does that.
- P9's `ops/watchdog.py` sits under a protected path, so P9 needs the `approved-by-owner` label.

## App shell (`app/`), added by H6 🆕

- The `events-append-only` ESLint rule matches the store name in the code, not types, so it misses a store handle passed through a function parameter. Reviews still check event writes.
- The install id lives only in stored events (there is no settings store). An id read before the first event is kept for that session, but a restart with no events yet may make a new one.
- 🆕 `storage.ts` has persistence and the storage report since A4 and the saved store since A3; export functions arrive with A5.
- End-to-end tests ran on Chromium only in the agents' cloud session; CI runs the configured browsers.
- `npm audit` reports moderate advisories in build-time glob/minimatch pulled in by workbox-build; nothing ships to the phone. Revisit when vite-plugin-pwa updates.
- 🆕 The `persist()` answer is logged once as `storage_persist` {granted} (his 9 Dec card; A4). Two tabs opened at the same moment on first run could each log it once; harmless for stats. 🆕 It is asked only after `app_open` is logged, because `first_run` is decided by an empty events store and an early `storage_persist` row made it false (reviewer, 10 Dec; `app/tests/e2e/a4-persist-order.spec.ts`). A phone that already has the app is asked once, on its first open after A4 ships, because "first run" here means no `storage_persist` row yet.

## Usage analysis (`pipeline/analysis/`), added by P10 🆕

- 🆕 **A test pins `interventions.md`'s 8 Dec rows** (3 counted). The log is append-only, so a new counted row dated 8 Dec, or an edit to one, needs that test updated by the test author.
- 🆕 **Counts are not limited to the 21-day window**, as in the app's `computeStats`: an opened or finished morning after the 21st dot still counts toward `opened_mornings`, `finished_editions` and the median, so it feeds the verdict.
- 🆕 **`interventions` counts rows, not the `N` in `counted: N`.** A row counts when its Stage cell holds `counted: <number>`; one with a Date cell that isn't YYYY-MM-DD is ignored.
- 🆕 **IST is a fixed +05:30 offset** (Asia/Kolkata has no daylight saving), so no time-zone database is needed.
- 🆕 **Ties on `ts` sort by `event_id` as plain strings**; the app uses `localeCompare`. They agree for the app's lowercase UUIDs only.
- 🆕 **Duplicates are by `event_id`.** Two exports from different installs that reuse an id would raise `AnalysisError` rather than be merged.

## Edition loading (`app/src/load.ts`, `app/src/validate.ts`, `app/src/App.tsx`), added by A1a 🆕

- 🆕 **A1a absorbed criteria 14 and 16 from A1b**: A1a's loading code already met criterion 14 (Before 7 AM) and criterion 16's cached-offline test, so A1a also shows the Offline text for a fresh install with no network (his 9 Dec card; Locked line in docs/decisions.md). A1b keeps 15, 29 and 34.
- 🆕 **Until A1b merged, a missing, invalid or unreachable edition left the Loading placeholder**; A1b replaces it with the Delayed state and retries (section below).
- 🆕 **Offline is `navigator.onLine === false`**: with nothing stored, no request is made then. A network that is up but not answering (a timeout) is not shown as Offline.
- 🆕 **The schema is checked in hand-written code** (`validate.ts`), not from `pipeline/schemas/edition.schema.json` at run time, to ship no JSON Schema library. A schema change needs `validate.ts` changed too; only the generated types fail `npm run typecheck` on drift.
- 🆕 **"Last card seen" is the newest `card_shown` by `ts`**; two in the same millisecond tie on `event_id`, so the reopen position could pick either.
- 🆕 **The A1a deck is minimal**: swipe left to advance and progress only. Stepping back, taps, flip, the Update label, Save, Read original and the end card are A2's.

## Edition states and retries (`app/src/states.ts`, `app/src/App.tsx`), added by A1b 🆕

- 🆕 **Offline does not retry on the `online` event.** PRD 8.1 lists only timer, return and pull as `edition_retry` triggers, so the Offline state waits for the 5-minute timer, a return or a pull-down. Back online, the edition can take up to 5 minutes to appear on its own.
- 🆕 **A server that answers but not with 200 or 404 (a 5xx, or the 3-second timeout) shows Delayed**, and its retry logs `still_missing`, the same as a 404.
- 🆕 **The Error state covers render errors in the deck and failures while opening or loading** (IndexedDB). 🆕 Errors thrown elsewhere (event handlers, unhandled promise rejections) don't show Error; since A7 they are logged as `client_error` (section A7).
- 🆕 **`edition_state_shown` is logged when the state changes and on each return to the app**, not on every timer or pull retry that keeps the same state; `retry_count` is the retries made for that IST date so far, reset when the date changes or the page reloads.
- 🆕 **A retry shows the Loading placeholder while it fetches** (up to the 3-second timeout), then the state again, so the Delayed text blinks on each retry. This makes the shown state always follow the retry's answer and its `edition_retry` row.
- 🆕 **The retry timer restarts whenever a state is shown** (each retry included), and skips a tick while the page is hidden; the return retry restarts it.
- 🆕 **Pull-down works only on the state screens** (Delayed, Offline, Error). The state screen sets `touch-action: none` so iOS hands the drag to the app; it has nothing to scroll.
- 🆕 **Four tests outside criteria 15, 29 and 34 passed once A1b built the states**, so their title lines left the pending list in A1b's PR: criterion 19's Delayed and render-error event tests, and criterion 36's Before 7 AM and Delayed accessibility scans (light and dark).

## Deck, card and end card (`app/src/Deck.tsx`, `app/src/deck-logic.ts`), added by A2 🆕

- 🆕 **Stepping back from the end card logs no `card_back`**: the end card has no story, and `card_back` needs a `story_id`. The last card's `card_shown` records the step.
- 🆕 **The end card is not remembered as a position**: reopening after reaching it shows the last card, not the end card.
- 🆕 **`cards_seen` is distinct positions with a `card_shown` for that edition date**, across sessions that day; `active_seconds` sums the gaps between that date's events from the first `card_shown`, each capped at 2 minutes, with time after `app_background` not counted (PRD §3).
- 🆕 **`end_card_shown` is logged every time the end card shows** (step back, then forward again logs it again); `export_prompt_shown` is true when the export line shows (A5).
- 🆕 **Save on the card is A3's**: the card has no Save button until A3.
- 🆕 **No keyboard gestures**: flip and stepping are pointer-only; A6's accessibility check may need keyboard controls.

## Stats, export and export reminder (`app/src/Stats.tsx`, `app/src/export.ts`, `app/src/App.tsx`), added by A5 🆕

- 🆕 **`screen_view` is logged when you leave Stats**, with Back or (🆕 since A7) by going to the background, carrying the seconds spent there (section A7).
- 🆕 **The share sheet is called after an IndexedDB read**, so the file holds every event at the tap. iOS asks for a user gesture to open the share sheet; whether it still counts after that short read is checked on the phone at install (L1). If iOS refuses, the tap logs `client_error` (where `export`) and nothing is exported.
- 🆕 **A cancelled share sheet logs no `export`**, so the last export date and the end card's line stay as they were. Sharing then failing to save the file on the phone can't be seen by the app and counts as an export.
- 🆕 **Without a share sheet that takes files** (desktop browsers), Export downloads the same file and logs `export`.
- 🆕 **The reminder counts IST calendar days** from the last `export` event (or, never exported, the earliest stored event) to today. It is worked out when the end card shows; an export from Stats hides it for the rest of the session.
- 🆕 **The deck stays mounted, hidden, behind Stats**, so Back returns to the same card or end card. The header holds the Stats and Saved buttons.
- 🆕 **Stats with no opened edition** shows the empty-state text in place of the numbers and dots, but still shows the earliest stored event, the last export and Export.

## Saved (`app/src/Saved.tsx`, Save on the card in `app/src/Deck.tsx`), added by A3 🆕

- 🆕 Saved's `screen_view` is logged when you leave with Back or (🆕 since A7) go to the background, carrying the seconds spent there (section A7).
- 🆕 The deck stays mounted (hidden) under Saved, so its card and side survive the visit; the card's Save state is re-read on return. 🆕 Since A7 `dwell_ms` pauses while Saved or Stats is open; `end_card_shown` `active_seconds` still counts that time (section A7).
- 🆕 Undo covers the last removal only: a second Remove within 5 seconds makes the first final. Clear all can't be undone; its dialog says so.
- 🆕 The header holds the Stats and Saved buttons. The PRD's header date is not built (`header-date` has no owning issue yet).
- 🆕 `saved.spec.ts` (criteria 17 and 30) once found Save with a non-exact name that also matched the header's Saved button; the test author added `exact: true` in this PR (owner label needed), so both criteria pass and are off the pending list.

## Install hint, theme and accessibility (`app/src/InstallHint.tsx`, `app/src/App.tsx`, `app/src/app.css`), added by A6 🆕

- 🆕 **The hint shows on the deck screen only**, above the card (or the state text), on every open in a Safari tab until dismissed (Locked 9 Dec). `install_hint_shown` is logged once per open, after `app_open`; a return from the background is not a new open, so it logs none. It hides while Saved or Stats is open and shows again on Back.
- 🆕 **A dismissal is the `install_hint_dismissed` row.** If that write fails, the hint still hides and comes back on the next Safari open.
- 🆕 **"Standalone" is read at each open** (`navigator.standalone` or the standalone display mode); a Safari tab and the Home Screen app keep separate storage on iOS, so dismissing in Safari doesn't carry over (and needn't: the installed app never shows the hint).
- 🆕 **The iOS steps are text only** ("In Safari, tap Share, then Add to Home Screen."), no Share icon.
- 🆕 **Text size follows Dynamic Type through `font: -apple-system-body`** on the root; sizes in `rem` scale with it. Only Safari reads it, so no test sees it: checked on the phone at install (TDD §12), with VoiceOver.
- 🆕 **Light and dark follow the system through `color-scheme: light dark`** and system colours, as since A1a. `a6-theme.spec.ts` judges the theme from rendered pixels; it passed before A6's code, as the shell already followed the system.
- 🆕 **Still no keyboard or VoiceOver way to step or flip cards.** Axe and the label check pass, but the card is pointer-only: a VoiceOver double-tap lands in the middle third and flips, and nothing advances. Adding buttons or keys changes PRD 8.1's `method` values (`swipe`, `tap`), which is a spec change; not built. Check with VoiceOver at install.
- 🆕 **The 1-second first-card check throttles only on Chromium** (the local run). WebKit in CI has no throttling API, so there it is an unthrottled timing.
- 🆕 **A6 also made criterion 19's install-hint event test pass**, so its title line left the pending list here, though criterion 19 is A7's (strict expected failures would otherwise turn CI red).

## Event completeness (`app/src/App.tsx`, `app/src/Deck.tsx`), added by A7 🆕

- 🆕 **Every PRD 8.1 event is logged where its action exists**; the PR maps each to its code. Criterion 19's tests all passed before A7 (A1b, A2, A3, A5 and A6 each cleared their titles), so A7 removed no pending lines.
- 🆕 **`screen_view` is logged when a screen stops being in view**: on moving to another screen, or on going to the background (just before `app_background`, at the same or an earlier ms). `deck` covers whatever the deck screen shows, edition states included. `seconds` restarts on each return, so one visit split by the background gives two rows. A reload or a kill that fires no `visibilitychange` logs none for that visit, and on iOS a write started as the app hides may not finish.
- 🆕 **`dwell_ms` counts only time in view**: Saved, Stats and the background pause it. `end_card_shown` `active_seconds` and the Stats minutes still count time on Saved and Stats, because PRD 8.3 measures foreground time; the extra `screen_view` rows split long gaps, so a visit over 2 minutes can add up to 2 minutes more than before.
- 🆕 **Uncaught errors and unhandled rejections log `client_error`** (`where` `window` or `promise`), at most 10 per open of the app so a loop can't fill the store. They don't show the Error state. Errors in other tabs, the service worker, or a failed event write itself are not logged.
- 🆕 **Still no `card_back` from the end card** (A2's limit, kept): `card_back` needs a `story_id`, and the end card has none. A field change would be a spec change.

## Pending list and test engines, added 10 Dec 🆕

- 🆕 **Local e2e runs Chromium; CI runs WebKit.** Results can differ (criterion 19's early passes showed only on WebKit). CI is the authority; a builder must read the CI app log, not just the local run.
- 🆕 **Nothing checks that a title line in `tests/acceptance-pending/` names a real test.** A stale title pends nothing, so its test runs normally and a failing one turns CI red, which is the safe direction.
- 🆕 **The event `time_zone` is canonicalised** (`Asia/Calcutta` to `Asia/Kolkata`), because Chromium and WebKit report different IANA aliases. Other aliases pass through.

## Cost meter (`pipeline/meter.py`), added by H5 🆕

- 🆕 **Offline token count is an estimate.** TDD §7 counts each request with the free token-counting endpoint. `RecordedTransport` (tests, `--replies`) can't call it, so it estimates locally: ceil(UTF-8 bytes of the JSON-serialised system and messages / 3). That is deliberately high, so the 80K request cap trips early, never late, but an offline run can refuse a request the real endpoint would allow.
- 🆕 **Cache writes without a breakdown are priced at the 5-minute rate.** When a reply's `usage` has a `cache_creation` breakdown, 1-hour writes are priced at `cache_write_1h` and the rest at `cache_write_5m`. Without one, every `cache_creation_input_tokens` is priced at the 5-minute rate, because the pipeline only uses the default 5-minute cache (TDD §7). If a stage ever asks for 1-hour caching and the API stops sending the breakdown, those writes are under-counted (by 37.5% on Haiku 5.5).
- 🆕 **Estimated rows are a worst case, not the bill.** When `send` fails after the request may have reached the API (timeout, connection error, 408, 409, 429 or 5xx), no usage comes back, so the meter writes a row at the reservation's worst case with `estimated: true` and re-raises. That over-counts (often by a lot: a 429 usually bills nothing), so a run can stop on the cap earlier than the Console would show. Other 4xx and non-SDK errors write nothing.
- 🆕 **Retries are the SDK's loop with our predicate.** `AnthropicTransport` builds an `anthropic.Anthropic` subclass whose `_should_retry` / `_should_retry_exception` (private SDK 2.19 hooks) defer to `retry_allowed`: 429 and 5xx only, at most 2, never 408, 409, timeouts or connection errors. The hooks are private API, so an SDK upgrade past the 2.19 pin must recheck them.
- 🆕 **Prices are a hand-kept table.** `config/prices.toml` records its source URL and fetch date (9 Dec 2026). A price change upstream isn't noticed until someone edits the file (a `config/` change, so high risk and his merge). A model with no entry is refused, so a new model can't run unpriced.
- 🆕 **The free counting endpoint staying free is a guess** (TDD §7). If it starts charging, the meter doesn't log those calls.
- 🆕 **A 5xx retried into a success is charged once.** The SDK may retry a 5xx up to twice, and an attempt that failed with a 5xx may itself have been billed, but the meter charges only the final reply's usage. Worst case, it under-counts by two failed attempts per call. Revisit if the Console total drifts above `cost.jsonl`.
- 🆕 **The cap lock is per process.** Reservations are locked within one run. Two runs in separate processes at the same time (a scheduled run plus a manual rerun) can each pass the month-cap check and together exceed $15 by up to one run's cap. The workflows' concurrency group is the guard against that.
- 🆕 Real-client tests inject the HTTP layer through the SDK's own `with_options(http_client=...)`, because the transport has no injection point of its own.

## Fetch and edition date (`pipeline/fetch.py`, `pipeline/sources.py`, `pipeline/run.py`), added by P1 🆕

- 🆕 **Criterion 3 is half built.** Its fetch-window test passes; its publish test needs the full run (P2 to P7) and stays pending as a title line (`criterion_3 test_criterion_3_..._publishes_edition_dated_11_dec`). The pytest title-line form is new in `tests/pending.py` with this PR. The issue that makes a full run publish removes that line.
- 🆕 **The runner is only what fetch needs.** Edition date from `--now` (must carry an offset), version 1, fetch's state file (final once written), `--kill-after`, and exit 1 with `error: <type>: <message>` in `summary.txt` for any failure. A full run ends at cluster with `error: NotImplementedError`. `--rerun` and `--from` exit 1 without touching the run folder until P8; exits 2 to 6 arrive with P7 and P9.
- 🆕 **No feed or YAML library.** TDD §1 names `feedparser`; P1 uses the standard library's ElementTree (RSS 2.0 and Atom only) and `httpx2`, already locked through the `anthropic` SDK, so the PR adds no dependency. `config/sources.yaml` is read by a narrow parser that accepts only its current shape (one `- {name, topic, url}` flow mapping per line, 🆕 with an optional `hosts: [...]` flow list since P7) and fails loudly on anything else. Revisit if a feed in another format is added. ElementTree doesn't fetch external entities; entity-expansion limits rely on the bundled expat (2.4.1 or later).
- 🆕 **Feed failures are logged to stderr, not `log.jsonl`.** The README keeps fetch's `log.jsonl` lines to one per item (`in_window`, `out_of_window`); a skipped feed is a warning in the run's Actions log plus its count in `--health`. An item with no readable date is `out_of_window`. An item whose canonical URL already came from an earlier feed is dropped with a stderr line only, so the cluster reply sees each URL once; the second source's name is lost for that item.
- 🆕 **Fetch is not atomic with its state file.** The log lines and the health counts are written just before `state/fetch.json`; a crash in that gap makes the restart re-fetch, append a second set of fetch log lines and count a failed feed twice.
- 🆕 **Retries:** a timeout, connection error, 429 or 5xx is retried twice (2 s, then 4 s apart); any other 4xx (for example 403) fails at once. Feeds over 10 MB fail. Downloads run one at a time, so 12 feeds that all time out take about 10 minutes, inside the job's 45-minute timeout.
- 🆕 **Not exercised against the real feeds.** CI has no network; the first real fetch is the first `dev-run` or daily run (his dispatch). The live parse of each of the 12 feeds is checked then.

## Cluster (`pipeline/cluster.py`, `pipeline/llm.py`, `pipeline/prompts/cluster_v1.md`), added by P2 🆕

- 🆕 **The prompt is unevaluated** (v1 prompts may merge before evals, 8 Dec). Its quality is checked in E4 on 3 real runs; the recording in `pipeline/tests/fixtures/recorded/cluster/` is hand-written and synthetic until R1 records real replies.
- 🆕 **A fallback is logged to the run's console log only** (Python logging, in the Actions log), not to `log.jsonl`, whose decision values are fixed in `pipeline/README.md`. A run that fell back is visible there and as a cluster row in `cost.jsonl` with few clusters merged, not in the run folder. Adding a `log.jsonl` decision for it is a contract change (his OK).
- 🆕 **The headline-similarity rule is crude.** The fallback and the merge across splits treat two items as one event when rapidfuzz `token_sort_ratio` of their titles is 85 or more (lower-cased, punctuation stripped). That catches near-identical headlines only: two outlets' differently worded headlines on one event stay two clusters, and two different events with near-identical headlines (one word apart) merge. The bar is a guess; revisit after E4 or the first fallback.
- 🆕 **A split is merged only by headline.** Clusters from different calls merge when any pair of their titles passes the bar; the model's own grouping inside one call is never second-guessed. Splits only happen above 80K tokens (about 450 items is ~36K), so this should be rare.
- 🆕 **Output size is unmeasured.** `max_tokens` is 16,000 (thinking included), under the anthropic SDK's non-streaming limit (about 21K, above which it refuses the call). The reply repeats every item's URL, so a very large day could hit `max_tokens`; that call then falls back to headline similarity. Measure in the first `dev-run`; switching to streaming or shorter item keys is a contract change to the recorded-reply format.
- 🆕 **No retry on refusal or `max_tokens`.** TDD §7 retries a failed item once; for cluster the fallback is the "drop", and a retry would hit the same limit, so none is made.
- 🆕 **A reply is repaired, not rejected, when it is mostly right.** Unknown URLs are ignored, a repeated URL keeps its first cluster, and items it misses become clusters of their own (logged). A reply naming fewer than half its items falls back instead.
- 🆕 **Splitting counts tokens per candidate chunk** (a binary search, about 9 counting calls per chunk) on the free counting endpoint, only when the whole request is over the cap.
- 🆕 **`RunContext` gained `dump_dir`** (`--dump-requests`, already in the README's CLI), so the recorded transport can write requests; production never sets it.
- 🆕 **The model id is pinned once in `pipeline/llm.py`** (`MODEL`), next to the prompt loader, not in `config/prices.toml` as TDD §7 words it: the price table's schema forbids extra keys, and moving it there is a `config/` change. P3 and P6 should reuse `pipeline/llm.py`.
- 🆕 **`rapidfuzz` is a new locked dependency** (`requirements-ci.in`/`.txt`, 3.14.7 with hashes), named by TDD §7 and the issue.

## Score (`pipeline/score.py`, `pipeline/prompts/score_v1.md`), added by P3 🆕

- 🆕 **The prompt is unevaluated** (v1 prompts may merge before evals, 8 Dec). Its scoring quality is checked by E1a and E4; the recordings in `pipeline/tests/fixtures/recorded/score/` are hand-written and synthetic until R1 records real replies. `daily.yml` stays off for real editions until E4 passes.
- 🆕 **A retry re-sends the batch, not one cluster.** A refusal, a `max_tokens` stop, an invalid reply, an API error, or clusters missing from the reply make one retry with that batch's still-unscored clusters, under the same reply name (`score-<n>`); after that, each is dropped with a `refused` line in `log.jsonl`. So one item that trips a refusal can drop up to 15 clusters. Retrying each cluster alone would need new recorded-reply names, a contract change to `pipeline/README.md` (his OK). Offline, the retry replays the same recording, so a recorded refusal always ends in a drop.
- 🆕 **An API error is retried once on top of the SDK's own retries** (429 and 5xx, at most 2). A timeout or connection error is retried once too; the meter charges a worst-case estimated row for each, so the run can stop on the cap earlier than the Console would show.
- 🆕 **Sports rules are left to the model.** PRD §5.2's "cricket and football only, results and major news only, no previews and no quotes" can't be checked in code from a topic tag, so the prompt marks other sports, previews and quotes as `excluded`; select then drops them as it drops celebrity, crime and astrology. A sports item the model misjudges gets through, up to the sports cap of 2.
- 🆕 **Continuing stories are judged on yesterday's headlines only** (the README's contract gives score each story's id and headline, not its summary), so a fact that was in yesterday's summary but not its headline can be named as new. A `continues` that names no story of yesterday's is cleared with its `new_fact` (logged); a `new_fact` with no `continues`, or a blank one, is cleared.
- 🆕 **"Names a band" is checked, not enforced.** The prompt asks each reason to start with its rubric band; a reason naming none is kept and logged as a warning, not dropped. The band named isn't checked against the score, because the source and no-event adjustments can move a score out of its band.
- 🆕 **The score-versus-source-count flag** (TDD §7 "Untrusted text": the run log flags a score far above what the cluster's source count suggests) is not built here; no criterion of P3 names it and `log.jsonl` has no decision value for it (a contract change). It has no owning issue yet; a new issue needs his OK.
- 🆕 **Caching is unverified.** The rubric is a system block marked `cache_control` ephemeral (the prompt is about 900 tokens, over Haiku 5.5's 512-token minimum, but check the docs before relying on that figure). Whether batches after the first read it from the cache shows in `cache_read_input_tokens` in the first `dev-run`.
- 🆕 **A batch over the 80K-token request cap stops the run** (the meter refuses it). 15 clusters with 200-character descriptions are far below it; a single cluster of several hundred items could pass it. Revisit if it happens.
- 🆕 **An unreadable edition file for yesterday stops the run** rather than run with no continuing stories, which would republish yesterday's stories as new.

## Select (`pipeline/selection.py`), added by P4 🆕

- 🆕 **The module is `selection.py`, not `select.py`**, so it can never shadow the standard library's `select` module; the stage function is still `stages.select`.
- 🆕 **The run log's `reason` is the model's score reason, also on `update` rows.** The README fixes the log line's keys, so the new fact itself is in `state/select.json` (`new_fact`), not `log.jsonl`. PRD §5.2's "the run log records it" holds only through the state file; a `new_fact` key on log lines would be a contract change (his OK).
- 🆕 **A continuing story with no new fact is never eligible**, like an excluded one, so the floor of 5 never takes it back. A thin day can publish fewer than 5 rather than repeat yesterday's story.
- 🆕 **Caps are checked in a fixed order: sports cap, then topic cap, then cap 20.** A cluster that hits more than one is logged with the first. The floor fills under the same sports and topic caps, so a day of mostly sports can stay under 5.
- 🆕 **Tie-break ends on cluster id.** After score, distinct source count (by source name, not item count) and newest item time, equal clusters order by cluster id, so the order is deterministic but arbitrary there.
- 🆕 **A cluster that score dropped (`refused`) gets no select line.** It already has score's `refused` line, and the README's select decisions have no value for it, so "select writes one line for every cluster" means every scored cluster.
- 🆕 **Select is not atomic with its state file.** Its log lines are appended just before `state/select.json` is written; a crash in that gap makes the restart select again and append a second set of select lines (same as fetch).
- 🆕 **`is_update` follows `continues`.** Score already clears a `continues` that names none of yesterday's stories, so select trusts it; a wrong `continues` with a new fact shows an Update label on a fresh story.

## Full text and thin check (`pipeline/fulltext.py`, `pipeline/run.py`), added by P5 🆕

- 🆕 **One page per story.** Only the story's first source (its earliest item) is fetched; the cluster's other sources use their RSS text. With at most 20 stories that keeps to 20 pages a run, but a story whose earliest source is paywalled or blocked gets no full text even when a later source would have had it.
- 🆕 **Where the article text lives.** `artifacts/<date>/v<version>/full_text.json` under the working directory, git-ignored (`/artifacts/`), outside the `data` branch checkout at `./data/`. The location is fixed in code (`pipeline/run.ARTIFACTS`), not a CLI flag, because the CLI in `pipeline/README.md` is a spec (his OK to change). Uploading it as the 3-day Actions artifact is `daily.yml`'s job (O-issue), and the data-branch writer doesn't exist yet: the exclusion is by location (outside `./data/`) and the test checks the run folder and editions folder hold no page text. A writer that copies the working directory into the data branch would break this; its issue should test it.
- 🆕 **A restart reuses the saved text only within one job.** The artifact folder isn't restored between workflow runs, so the 6:07 retry fetches the pages again (at most 20 more requests). Reuse needs the saved bodies to match the selected stories exactly; otherwise it fetches over the stale file.
- 🆕 **robots.txt rules.** Fetched once per host per run, 10 s, no retry, not counted in the 20 pages. 2xx is parsed with the standard library's `urllib.robotparser` (no wildcard `*`/`$` path patterns, so a rule that relies on them may be read wrongly); 401 or 403 disallows the host; other 4xx allows it; 5xx, a timeout, a connection error or a file over 512 KB disallows it (stricter than RFC 9309's 5xx rule, on purpose). Redirects are followed by the shared `httpx2` client, so a page that redirects to another host is fetched without that host's robots.txt.
- 🆕 **"10 s" is per network step, not the whole page.** `httpx2.Timeout(10)` bounds connect, each read, write and pool wait; a server that trickles bytes could hold one page longer. 20 pages at worst still fit the job's 45 minutes.
- 🆕 **Paywall detection is a heuristic.** RSS text is used for a 401, 402 or 403, a page marked `"isAccessibleForFree": false`, or a page whose text has no more words than its RSS text (a teaser, or an extraction miss). A paywall that serves a long teaser with none of these signs is taken as full text.
- 🆕 **Extraction is crude.** Text comes from `<p>` elements (only those inside `<article>` when there is one), skipping script, style, nav, header, footer, aside, form and captions, with the standard library's HTML parser, decoded as UTF-8. Pages in another charset, or with article text outside `<p>`, fall back to RSS by the word-count rule. No new dependency.
- 🆕 **Fallback reasons are in the console log only** (Python logging, in the Actions log), never with any page text; `log.jsonl` gets only the thin check's `thin_source` lines, whose decision values the README fixes.
- 🆕 **The thin check has no state file.** It is recomputed from the saved full text on a restart, so a run that crashes after thin_check and restarts appends its `thin_source` lines again (as select does in its crash gap). The artifact path uses the run's version, which is always 1 until P8 adds `--rerun`.
- 🆕 **Contract changes for P6.** `stages.full_text` now also takes the clusters (for each source's RSS text) and `stages.thin_check` the selection (for the log line's topic and score). `Body` gained `sources`, one `SourceText` (name, url, text, from_rss) per `Selected.sources` entry, so summarise can quote each source in its own `<source name="...">` block; `RunContext` gained `artifacts_dir`. Summarise reads `ThinOutput.kept` and the matching `Body` per story.
- 🆕 **Not exercised against real sites.** CI has no network; the first real full-text fetch is the first `dev-run` or daily run (his dispatch).

## Summarise (`pipeline/summarise.py`, `pipeline/prompts/summarise_v1.md`), added by P6 🆕

- 🆕 **The 60-word line for "why"** (Locked 10 Dec, his card). A kept story with fewer than 60 words of source text (`WHY_MIN_WORDS`, counted over `Body.text`) gets `why` null, whatever the model wrote. The 40-word thin check (P5) is untouched.
- 🆕 **The number check only writes console warnings.** Numbers in a summary that aren't in its source text are logged as one warning per story (`pipeline.summarise` logger), never in `log.jsonl` (the README's decision values have none for it) and never acted on, for the first week (TDD §7). Nobody reads the console unless they open the run's log, so its false alarms are measured only by hand. It reads digits, number words, lakh, crore, million and the rest of its list; ordinals, fractions ("half"), "a hundred", dates and ranges are read only as their plain numbers, and common words such as "one" will raise false alarms.
- 🆕 **A retry replays the same reply name.** The retry sends the same request under `summarise-<story id>`. Offline that replays the same recording, so a bad recording always ends in a drop and a retry's success can only be tested with a scripted transport. Online it is a fresh call with the same request.
- 🆕 **The v1 prompt is unevaluated** (prompts before evals, approved 8 Dec). It may merge before the eval exists; `daily.yml` isn't switched on for real editions until E4 passes. The recorded replies are hand-written, so tests check the code around the model, not the quality of its summaries.
- 🆕 **Reused `summary.jsonl` lines are not re-checked** on a restart (first line per id wins); validate (P7) is what stops a bad line.

## Assemble, validate and publish (`pipeline/assemble.py`, `pipeline/run.py`), added by P7 🆕

- 🆕 **Allowed hosts: the feed's own host plus the article hosts it lists** (his card, 10 Dec; Locked line). Each feed in `config/sources.yaml` may carry `hosts: [...]`; `assemble.allowed_hosts` adds them, lower-cased, port dropped, exact match (a subdomain is another host). BBC feeds list `www.bbc.co.uk` and `www.bbc.com`, Ars Technica lists `arstechnica.com`. `www.bbc.co.uk` and `arstechnica.com` were the only item link hosts seen when every locked feed was fetched from the agents' cloud session on 10 Dec; `www.bbc.com` is on his card but wasn't seen there (BBC may serve it to other regions, such as GitHub's runners). A feed that starts linking to an unlisted host fails the whole edition (exit 3, nothing published) until its `hosts` is updated, which is a new host and so his call. The first `dev-run` shows what GitHub's runners get.
- 🆕 **100 KB is a warning only.** An edition whose serialised bytes reach `MAX_EDITION_BYTES` (100,000, a PRD §10 guess) logs a console warning and is still published; a 20-story edition at the word limits is far under it.
- 🆕 **Checks beyond the schema.** Besides scheme, host and id = story id of the first source's URL, validation also rejects two stories with the same id and a score higher than the story before it (select's order, highest first). Either fails the whole edition, never repaired.
- 🆕 **`published_at` is `--now` in IST**, not the wall-clock time the file was written, so a rerun of the same `--now` builds the same bytes. In the daily run `--now` is the job's start, a few minutes before the edition is actually written.
- 🆕 **After publishing the run still ended `error: NotImplementedError` (exit 1)** for 1 to 4 stories until P9 added `thin` (P8 added `ok <n> stories`, exit 0, for 5 or more). Closed by P9. Validate and publish write nothing to `log.jsonl` (the README's decision values have none for them).
- 🆕 **"Never rewritten" is checked, not locked.** Publish skips an existing `<date>.v<version>.json` with a warning; two runs racing for the same path between the check and the rename could still replace it. One run per edition makes that unlikely; the data-branch writer (P8b) refuses existing paths on its own.

## Run orchestration, resume and rerun (`pipeline/run.py`), added by P8 🆕

- 🆕 **A rerun copies, then resumes.** `--rerun` plans first (reading only), then copies what the reused stages saved in `v<n>/` into a new `v<n+1>/` (state files, `score.jsonl`, `summary.jsonl`, the full-text artifact, and the `log.jsonl` rows of reused fetch, cluster and select) and runs every stage as a resume would. `cost.jsonl`, `summary.txt` and `edition.json` are never copied, so each version is checked against its own $1 run cap; the month cap already reads every version's `cost.jsonl`. Score's, thin_check's and summarise's log rows aren't copied because those stages run again on the copied lines and log again.
- 🆕 **A missing `score.jsonl`, `summary.jsonl` or full-text artifact in `v<n>/` is not an error.** That stage then sends or fetches what it needs (so a rerun can cost more than expected if v<n> stopped early). Only a reused fetch, cluster or select state file is required.
- 🆕 **Rerun planning errors write no `summary.txt`.** A bad `--out` (not `v<n>`, not a folder), a later `v<m>` beside it, a missing reused state file or an unknown `--from` exits 1 with an `error: RerunError: ...` console line only; nothing is written anywhere, and `v<n>/` is never touched. The workflow must read the exit code and the Actions log, not `summary.txt`, for these. A failure after `v<n+1>/` exists writes its `summary.txt` there.
- 🆕 **Two CLI rules from his card (10 Dec), built.** (1) A plain run takes its version from the `--out` folder name: `v<n>` is version n (artifact folder `artifacts/<date>/v<n>/`, edition `<date>.v<n>.json`), so a crashed rerun's `v2/` is resumed by running again without `--rerun` with `--out .../v2/`, making no call already paid for; any other name (`latest`, `out`, `v0`, `v01`) stays version 1. `--rerun` on `v<n>` while `v<n+1>` exists is still refused. (2) When the folder above `--out` is named `YYYY-MM-DD` and `--now`'s IST date differs, a `--rerun`, or a plain run whose `--out` is named `v<n>`, is refused before anything is written (`error: RerunError: ...`, exit 1). A plain run into a folder not named `v<n>`, or with no date folder above `--out`, is not checked.
- 🆕 **A plain run into `v<n>` while a later `v<m>` exists is not refused.** Rule 1 doesn't check for later versions beside `--out`, so running into `v1/` after `v2/` exists resumes (or re-runs) v1 and can publish `<date>.v1.json` if it wasn't already published. Only `--rerun` refuses a not-latest `--out`.
- 🆕 **A date-shaped but invalid date folder counts as "not a date".** A parent named like `2026-13-45` is not a real date, so rule 2 has nothing to compare and doesn't refuse the run.
- 🆕 **The 6:07 "already live" check is the workflow's.** The retry is the same command with the same `--out`; after publishing it makes no model call, leaves the published file as it is and writes the summary line again. Deciding not to run at all because today's edition is already live is left to the workflow issue (O-issues), not the CLI.
- 🆕 **Source-down was not detected** until P9: `finish` wrote `ok <n> stories` for 5 or more stories whatever the feed health counts said. Closed by P9 (section below).
- 🆕 **`log.jsonl` rows are copied as raw lines,** in order, chosen by their `stage` field; a line that isn't JSON is dropped. Version numbers are read only from folder names `v1`, `v2`, ... (no leading zeros); other names beside the folder are ignored.
- 🆕 **The date check also covers a plain run into `v<n>` (his second card, 10 Dec).** Resuming a crashed v2 is a plain run, so without it the check could be skipped exactly when it matters.

## Health step and watchdog (`pipeline/health.py`, `pipeline/watchdog.py`, `pipeline/run.py` `finish`), added by P9 🆕

- 🆕 **"Once per outage" is the count, not the log.** Source-down fires when a listed feed's count in the `--health` file is exactly 3 after this run's fetch; a 4th failure is count 4 and stays quiet, and a success resets it to 0 (fetch's `update_health`). The `health` rows in `log.jsonl` record each alert raised (TDD §11) but nothing reads them back to decide.
- 🆕 **A retry or rerun of the same day re-alerts (accepted, his card 10 Dec).** Fetch's state is final for a version, so the 6:07 retry (same `--out`) and a `--rerun` (fetch reused) don't touch the counts; the health step sees the same 3 (or the same thin edition) and exits 5 or 6 again, which is a second failure email, and appends its `health` rows again. Built as the README rule reads (count exactly 3 in this run). He chose to accept this rather than read earlier versions' rows.
- 🆕 **A crash between fetch's health write and its state file double-counts.** `update_health` rewrites the counts before `state/fetch.json` exists, so a restart in that gap fetches again and adds 1 again; a feed could then jump from 2 to 4 and never alert for that outage. The gap is a few milliseconds.
- 🆕 **Missing-run false alarm while a run is still going (stays).** The watchdog counts a run as started only when `runs/<date>/v<n>/` is on the `data` branch, which the run commits at its end, so a run that starts late and is still working at 06:11 raises `missing-run` (the H4 note above). Not changed in P9: checking the Actions API for an in-progress `daily.yml` run needs a token and a host call the watchdog doesn't make today. Revisit with O3 if it fires falsely.
- 🆕 **Missing-run wins over missing-edition.** At 07:11 with no run folder the line is `missing-run` only, so one email names the earlier cause; the missing edition is implied.
- 🆕 **Any run folder counts, whatever its result.** A `v1/` with `summary.txt` `error: ...` is "started"; the daily run's own failure email covers that case, so the watchdog doesn't repeat it.
- 🆕 **"Live" means the JSON at `<site>/editions/<date>.json` has today's `edition_date`.** It doesn't check the app shell, the schema or the story count, and a CDN serving a stale cached copy of yesterday's file reads as not live. One GET, 10 s, redirects followed, no retry: a single blip at 07:11 sends a false `missing-edition`.
- 🆕 **`ops/watchdog.py` is a 3-line shim** (his card 10 Dec, Locked line): it calls `pipeline.watchdog.main`, so the logic stays in reviewed, unprotected `pipeline/` code and `python -m pipeline.watchdog` runs the same CLI.
- 🆕 **The watchdog imports the pipeline package** (`pipeline.fetch` for IST, the user agent and the httpx2 getter), so O3's `watchdog.yml` must install `requirements-ci.txt` (or the pipeline's runtime deps) before running it.

## Deploy (`pipeline/deploy.py`), added by O1 🆕

- 🆕 **The O1-2 `pages.dev` preview link is not verified here.** It needs the Pages project he creates in the Cloudflare dashboard (Direct Upload, production branch `main`), the `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` secrets, and a run he starts. Until then only the offline half is tested: `--dry-run`, and the real uploader's command line through a fake `subprocess.run`. An upload to a project that doesn't exist fails with exit 5; the module never creates one.
- 🆕 **O1-3 is not checked yet.** Whether Direct Upload deploys count toward the 500 builds a month, and whether the dashboard rollback works, both need the real project; TDD section 14's assumption (they count; about 40 a month fits either way) stands until the first real deploys.
- 🆕 **An invalid newest edition blocks every deploy** (refuse; confirmed by his card, 10 Dec). If the newest version of any date isn't JSON, fails the schema, or its `edition_date` / `edition_version` don't match its file name, the whole build stops (exit 3, nothing uploaded): it is neither skipped nor replaced by an older version. One bad file on the `data` branch therefore also stops app deploys until a fixed version is published. Older versions are never checked or served.
- 🆕 **Exit 0 with no URL is a failure.** A wrangler try that exits 0 but prints no deployment URL (`Take a peek over at <url>`, else any `https://...pages.dev` address) counts as failed and is retried; after 2 retries the deploy exits 5. A wrangler release that changes that output would make every deploy "fail" even though it uploaded.
- 🆕 **Wrangler is fetched by npx at deploy time.** It is pinned to an exact version (`WRANGLER_VERSION`, 4.173.1, the npm `latest` on 10 Dec) with no lockfile entry (his card, 10 Dec), so its dependencies aren't hash-pinned and each run downloads it from the npm registry. Moving the pin is a code change.
- 🆕 **Wrangler gets an allowlisted environment, not a copy.** Only the two Cloudflare credentials, `PATH`, `HOME`, the proxy variables (`HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY`, upper and lower case) and the CA settings (`NODE_EXTRA_CA_CERTS`, `SSL_CERT_FILE`) reach it (`CHILD_ENV_ALLOWLIST`), so O2's `ANTHROPIC_API_KEY`, `GITHUB_TOKEN` and `NODE_OPTIONS` never do. If npx needs another variable on the runner (an npm cache or registry setting, say), the deploy fails until the allowlist is changed in code.
- 🆕 **Wrangler's metrics are off.** `WRANGLER_SEND_METRICS=false` is always set in its environment, whatever the runner says, so it never posts usage data to `sparrow.cloudflare.com` (a host TDD section 13 doesn't list).
- 🆕 **Retries wait 30 s** (`RETRY_WAIT_SECONDS`, \[choice\]); with three 5-minute tries the upload can take up to about 16 minutes before exit 5.
- 🆕 **Ignored names are only logged.** Anything in the editions folder that isn't `<YYYY-MM-DD>.v<n>.json` (sub-folders, `.v01`, `.v0`, impossible dates) is logged once and left out; nothing warns that a misnamed edition was skipped.

## Held-out split and leak guard (`pipeline/eval/split.py`, `pipeline/eval/leak.py`, `pipeline/eval/heldout/split.json`), added by E2 🆕

- 🆕 **The held-out half is 61 stories, not "about 60".** The rule holds out ceil(n / 2) of the 122 labels: 61 held out, 61 dev (must 4 / 3, out 18 / 19, in 39 / 39). `labels.jsonl` keeps all 122 rows; the manifest records only the seed, counts and the 61 held-out ids.
- 🆕 **Only 4 must-include stories are held out.** Against the 90% must-include bar, one miss gives 3 of 4 (75%) and fails it, so that bar is all-or-nothing on this set. More must-include labels in a later batch (and a re-freeze) would make it finer.
- 🆕 **Batch is not a stratum.** The split is stratified by label and topic only, so one batch's day can be over- or under-represented in either half.
- 🆕 **Any change to `labels.jsonl` fails the frozen-manifest test.** The manifest records the file's SHA-256, and `test_seed_recorded_frozen_manifest_matches_split_of_labels` compares it and re-runs the split. A relabel, a new batch or even a whitespace edit therefore needs a re-freeze: a PR that deletes and rewrites `pipeline/eval/heldout/split.json` under his `approved-by-owner` label (`write_manifest` refuses to overwrite). `halves` itself tolerates a relabelled held-out row and treats a new row as dev; only the frozen test is strict.
- 🆕 **The leak guard checks whole titles only.** A title counts after normalising, on word boundaries, in full; a quoted fragment, a paraphrase or a blurb from a held-out story is not caught. IDs and canonical URLs are caught in any form the contract lists; a URL is read up to whitespace, a quote, `<`, `>`, `)` or `]` (trailing `.,;:!?` is also tried stripped), and a malformed URL is ignored.
- 🆕 **JSON strings are decoded line by line.** In `.json` and `.jsonl` files each string literal on a line is decoded, which covers escaped titles in valid JSON (strings can't span lines); a file that is not valid JSON is still scanned as plain text.
- 🆕 **Only committed files under the scan roots are checked** (`pipeline/prompts`, `pipeline/eval`, `pipeline/tests`, `tests`, `app/tests`). A prompt built at run time, or a fixture put elsewhere, is not scanned.
