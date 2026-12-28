# Issue list (pre-dev stage 11)

🆕 Drafted 8 Dec 2026; list and its defaults approved by Kirushanth on 8 Dec (card). Filed as GitHub issues with IDs in their titles. Agents never apply `ready`; the owner does. Refer to issues by ID (H1, P4...), never by tracker number. Sources: docs/prd.md (acceptance criteria numbered 1 to 36 in §12), docs/tdd.md, docs/decisions.md, docs/gates.md.

## Rules for every issue

**One issue = one thread = one branch = one PR.**

**Definition of done** (all issues): its criteria are covered by tests and CI is green on the latest commit with every expected workflow present; lint and types pass; the dry run or preview works where one applies; a fresh-context reviewer approved; every new screen or action logs its event (PRD §8.1); `CLAUDE.md`, the specs and `docs/known-limits.md` are updated in the same PR; no secrets, fetched article text or usage exports committed; nothing stubbed is called done; anything left out is filed as a new issue.

**Per-issue caps** 🆕 (approved 8 Dec): 3 fix rounds after review, and $2 of test-key spend. Hitting a cap stops the thread with a report.

**Acceptance tests.** The PRD's criteria live in `tests/acceptance/`, which needs the owner's `approved-by-owner` label. To keep that to four labels instead of about twenty, a separate test-author agent writes them up front in T1 (pipeline) and T2a to T2c (app), black-box, from the contracts in H4 and H6, and they land red. So red tests don't block every later PR, `tests/acceptance-pending/` (outside the protected path) lists the criteria not built yet; those run as strict expected failures (`xfail(strict=True)` in pytest, `test.fail` in Playwright), so an accidental pass also fails CI. A builder PR removes only its own criteria from the list; the reviewer checks the list only shrinks. 🆕 When some tests of a pending criterion pass before its issue is built, its line is replaced by full-title lines for the tests that still fail, so the set of pending tests still only shrinks (docs/agent-loop.md). A builder that thinks a test is wrong stops and reports; the fix goes through the test author and a new label.

**Labels:** `wave:1` to `wave:4`, `risk:high` / `risk:low` (set by M1 only), `area:harness|pipeline|app|ops|eval|launch`, `needs-you` (blocked on an owner step), `ready` (owner only).

**Steps only the owner can do** (G10): any `dev-run` (agents get 403 on dispatch), labelling and grading, re-enabling schedules, installing. These issues carry `needs-you` and say exactly which click. A workflow can only be dispatched once it is on `main`, so every dispatch check is post-merge.

**Prompts before evals** (approved 8 Dec): v1 prompts in P2, P3 and P6 may merge before the eval exists; `daily.yml` is not switched on for real editions until E4 passes. Recorded in `docs/known-limits.md` by H1.

**Real review** (gates.md) is flagged on issues that touch workflows, acceptance tests, eval files, prompts, the meter, `sources.yaml`, the data-branch writer, or lockfiles.

## Waves

| Wave | Issues | Can start when |
| --- | --- | --- |
| 1 Harness and tests | H1, H2, H3, M1 to M5, H4, H5, H6, T1, T2a, T2b, T2c | owner marks them `ready`; recommended first batch H1, H2, H3 |
| 2 Build, in parallel | P1 to P9, P8b, A1a to A7, P10 | H2 + T1 for P; H6 + T2 for A |
| 3 Ops and evals | O1 to O5, R1, E1a, E1b, E2, E3, E4 | see each issue |
| 4 Launch | L1 | everything above |

No cycles: every dependency points to a lower wave or an earlier ID in the same wave.

## Criteria map (each PRD §12 criterion in exactly one issue)

| Criterion | Issue | Criterion | Issue | Criterion | Issue |
| --- | --- | --- | --- | --- | --- |
| 1, 2, 4 | P4 | 🆕 11, 12, 13, 33 | A2 | 22, 23 | E4 |
| 3 | P1 | 🆕 15, 29, 34 | A1b | 24, 25 | L1 |
| 5 | P5 | 🆕 14, 16, 18, 26, 27, 28 | A1a | 35 | P9 |
| 6 | P6 | 17, 30 | A3 | 36 | A6 |
| 7, 8 | P8 | 19 | A7 | 9 | H5 |
| 10 | P7 | 20, 21, 32 | A5 | 31 | A6 |

Criterion 35's run-missing part is built in P9 as a script; O3 only wires it to a schedule.

---

## Wave 1: harness

### H1 Agent loop, role files and known limits
**Goal:** finish pre-dev stage 9: a fresh agent reading only `CLAUDE.md` and `docs/` knows the loop, the roles and how to run every check. (Playbook stages 9 and 12; TDD §12)
**Acceptance criteria:**
- Check: `docs/agent-loop.md` exists and covers the `ready` contract, the loop steps (contract, red acceptance tests, plan, build, verify, CI, review, owner), stop rules, caps, protected tests and the two eval kinds.
- Check: `.claude/agents/test-author.md` and `.claude/agents/reviewer.md` exist; the loop doc links both; neither lets its role edit product code (test author) or fix code (reviewer).
- Check: `docs/known-limits.md` exists, seeded with: agents can't dispatch workflows; one `approved-by-owner` label covers later pushes until H3; schedule 60-day pause unverified; the scheduler-stall blind spot.
- Check: a fresh agent given only the repo answers 5 set questions (who merges, how to run tests, where prompts live, what needs a label, the run cap) correctly; its answers are in the PR.
**Depends on:** none. **Eval type:** code only. **Out of scope:** CI itself (H2).

### H2 CI workflow with minimal skeletons
**Goal:** `ci.yml` runs lint, types and tests on every PR with no network and no key, shown working on a minimal Python package and a hello-world Vite app it adds. (TDD §6, §12)
**Acceptance criteria:**
- CI: a PR touching `pipeline/` runs ruff, mypy and pytest; pytest blocks the network at session start (`pytest-socket`), and a planted test that opens a socket fails the run.
- CI: a PR touching `app/` runs eslint, tsc, Vitest and Playwright on WebKit with iPhone emulation, on the hello app.
- CI: path filters skip the unrelated half; a newer push cancels the older run.
- CI: criteria listed in `tests/acceptance-pending/` run as strict expected failures; a planted pending test that passes fails CI.
- Check: no secrets, no `pull_request_target` 🆕 (the guard uses `workflow_run` since 8 Dec), actions pinned to a SHA, `permissions: contents: read`.
**Depends on:** none. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review (workflow, lockfiles). **Out of scope:** deploy workflows (O-issues).

### H3 Guard: label per commit, and the labels file protected
**Goal:** after the owner labels a PR, a later push touching protected paths fails `guard` until he re-labels; `config/testset/` becomes protected. Guard logic moves to a script so it is unit-tested without labels. (Gate list G4, G9)
**Acceptance criteria:**
- Unit (fixture event payloads into `ops/guard.py`): protected file changed, labelled, then a later commit touches a protected path → fail naming the file; a later commit touching only unprotected paths → pass; `config/testset/labels.jsonl` changed without the label → fail.
- Unit: untrusted text (file names, commit subjects) is escaped in the output.
- Check: the guard's decision comes from `main`'s copy of the guard script, not the PR's, so a PR that edits the guard can't pass itself. Fixture: a PR that rewrites `ops/guard.py` to always pass still fails on a protected change without the label. How it runs from `main` without `pull_request_target` (locked out) is verified, not recalled, in the PR.
- Check: the guard's limits are written next to it and in `docs/known-limits.md`.
**Depends on:** H2. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review. **Note:** the stage 12 first PR, since the playbook wants the guard before any build.

### H4 Pipeline schema and contracts
**Goal:** the skeleton every pipeline issue builds into, and the black-box contract T1 tests against. (TDD §2, §4, §6)
**Acceptance criteria:**
- Check: `pipeline/schemas/edition.schema.json` matches TDD §4 field by field.
- Unit: a valid 20-story fixture passes; each of 21 stories, a 71-word summary, a 13-word headline, an unknown topic, a non-http source URL → fails.
- Check: `pipeline/README.md` fixes the contract: the CLI (`python -m pipeline run --now <ts> --feeds <dir> --replies <dir> --out <dir> [--rerun] [--from <stage>] [--kill-after <stage>]`), the recorded-reply file format, the run folder layout (`state/`, `score.jsonl`, `summary.jsonl`, `log.jsonl`, `cost.jsonl`), the alert output (exit code and one-line reason in a summary file), and the watchdog script's inputs and output.
- Check: each stage exists as a typed function with pydantic input and output models that raises `NotImplementedError`.
**Depends on:** H2. **Eval type:** code only. **Needs you:** real review (lockfile).

### H5 Cost meter
**Goal:** the only path to the model: reserves worst case, logs every call, stops the run at $1 and the month at $15. (TDD §7; PRD criterion 9)
**Acceptance criteria:**
- Unit (criterion 9): mocked costs reach $1 mid-run → the next call isn't made, the run stops with a cost-cap error, nothing is published.
- Unit: two concurrent reservations that together pass $1 → only one proceeds.
- Unit: month spend from fixture `cost.jsonl` files plus a reservation passing $15 → refused.
- Unit: a request counted over 80K input tokens → refused before sending.
- Unit: an unknown model id, a `nan`, negative or infinite amount, or unreadable usage → refused or charged at worst case.
- Unit: every completed call appends one `cost.jsonl` row with stage, prompt version, model, input, output and cache tokens, dollars, request id.
- Check: request options are allowlisted; SDK silent retries are off except the TDD's 2 on 429/5xx; price file has the fetch date.
**Depends on:** H4, T1 (criterion 9's test lands red first). **Eval type:** code only. **Needs you:** real review (cost). **Out of scope:** reading dev-run artifacts for the month total (O5).

### H6 App shell, event logger and test contract
**Goal:** the PWA shell, the three IndexedDB stores, `logEvent`, generated edition types, and the fixtures, clock control, test ids and gesture helpers the test author needs. (TDD §1, §4, §5, §8)
**Acceptance criteria:**
- Check: Vite + Preact + TS + `vite-plugin-pwa` + `idb`; `_headers` sets `no-cache` on `/editions/*` and a CSP of self only; no third-party scripts or fonts.
- Unit: `logEvent` adds every PRD §8.2 field; an ESLint rule fails on any delete or update call on the events store (shown by a planted call).
- Unit: the install id is a random UUID made once and kept.
- Check: TS types are generated from H4's schema into `app/src/edition.ts`, and CI fails if they drift.
- Check: `app/tests/README.md` is the contract for T2: how to set clock and zone, serve a fixture, a 404 or a broken file, go offline, stub `navigator.share`; the `data-testid` names; swipe and tap helpers; the exact on-screen strings from PRD §4; and a shared stats fixture (3 finished, 2 opened, 2 missed) in `fixtures/stats/` that P10 also uses.
**Depends on:** H2, H4. **Eval type:** code only. **Needs you:** real review (lockfile).

### M1 Risk label by rule
**Goal:** a deterministic script, always run from `main`'s copy, rates every PR high or low risk from its changed paths and content, defaulting to high; the first step toward low-risk auto-merge. (Playbook stage 8 merge policy; gates.md)
**Acceptance criteria:**
- Unit (fixture diffs into `ops/risk.py`, using `--name-status` so both sides of a rename or delete count): any change under `.github/`, `tests/`, `tests/acceptance-pending/`, `pipeline/eval/`, `pipeline/prompts/`, `config/`, the meter and price file, the data-branch writer, test and lint configs (`conftest.py`, vitest, eslint, ruff), `app/public/_headers`, the vite and service-worker config, the event logging and export code, `docs/` (🆕 except exactly `docs/known-limits.md`, his 9 Dec card), `CLAUDE.md`, `ops/`, any lockfile or dependency manifest → high.
- Unit (content): a diff adding a new URL or host, a secret-like string, or a new skip or expected-failure marker → high.
- Unit: a PR touching only other `pipeline/` or `app/src/` code, linked to a `ready` issue → low; anything it can't classify, with no linked `ready` issue, or after launch (a `launched` flag in `main`'s config) → high.
- Unit: a planted PR that edits `ops/risk.py` to return low still comes out high, because the classifier is read from `main`.
**Depends on:** H3. **Eval type:** code only. **Needs you:** `approved-by-owner` (workflow), real review.

### M2 Merge enforcer
**Goal:** a workflow that runs only from `main` (on `workflow_run` or a schedule, never on `pull_request`) merges a PR only when every condition holds, with the checked head SHA pinned. (Playbook stage 8)
**Acceptance criteria:**
- Unit (fixture states into `ops/merge.py`): merge only when M1 (from `main`) says low at the head SHA, every workflow named in `main`'s `ops/expected-checks.txt` is green on that SHA, the branch is up to date with `main`, there is no conflict and the reviewer check passed; any one false, or a push after the checks → no merge, reason logged. The merge call passes `sha=<head>`.
- Live test, reported in the PR: whether the agents' own GitHub access already counts as the admin bypass on the `main` ruleset. If it does, the owner hears it on a card at once.
- Check: a kill switch is written in `docs/rollback.md`: disable the enforcer workflow, and every merge is the owner's again.
- Check: `docs/known-limits.md` records that the reviewer check is written by an agent sharing the builders' identity, so it is a convention, not a gate.
**Depends on:** M1, H2, H3, M5. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review, and a card before `ready`. Recommended route past the ruleset: a GitHub App on the bypass list, its key in an environment limited to `main` and used only by the enforcer job. It is a token that can merge anything, so it is a new secret (G7). Dropping the approval rule instead is rejected: a PR can add a workflow whose job has the same name and fake a required check.

### M3 Daily merge digest
**Goal:** one message a day listing every PR merged in the last 24 hours, and a weekly pick of 2 merged low-risk PRs for the owner to read in full. (Playbook stage 8)
**Acceptance criteria:**
- Unit (fixture merges into `ops/digest.py`): 3 merges → 3 lines with title, risk, merger (enforcer or owner), link; 0 merges → no message; the weekly pick is seeded by the ISO week, so a test can predict it.
- Check: posted as a comment on a pinned "Merge digest" issue the owner is subscribed to (in the repo, so no new host); the first post is confirmed received by the owner on the go-live card.
- Check: `docs/rollback.md` says what happens if a spot-checked PR should have been high: fix M1's rule in a PR, and log a row in `interventions.md`.
**Depends on:** M2. **Eval type:** code only. **Needs you:** `approved-by-owner` (workflow).

### M4 Rollback, rehearsed
**Goal:** a tested way to undo a bad merge: a revert PR, rehearsed once on a harmless change before auto-merge goes live. (Playbook stage 8; TDD §11 recovery)
**Acceptance criteria:**
- Unit (local repo): `ops/revert.py` reverts a merge commit and a squash commit, and the tree afterwards matches the tree before the merge (`git diff` empty), with history kept.
- 🆕 Live rehearsal on `main` (a harmless change merged, then reverted with `ops/revert.py`, `git diff` empty) runs before auto-merge is switched on (9 Dec policy); he merges the two rehearsal PRs in one sitting from the digest, and the switch PR comes after. (Changed 8 Dec by the builder to cut owner merges; the script is Python, not shell, so it is unit-tested.)
- Check: `docs/rollback.md` lists the steps for code, an app deploy (revert redeploys via O4) and a bad edition (`--rerun`, the owner's click).
**Depends on:** none. **Eval type:** code only. **Note:** the app-deploy step is re-tested in O4.

### M5 Reviewer check run
**Goal:** the reviewer step writes its verdict as a named 🆕 commit status (context `reviewer`) on the head SHA, which M2 reads. (Playbook stage 12; H1 role file)
**Acceptance criteria:**
- Unit: a verdict file with no blocking findings → a passing `reviewer` 🆕 commit status on that SHA; any blocking finding → failing; 🆕 no verdict line → error; a later push → the old status no longer counts for the new SHA.
- 🆕 A commit status, not a check run: the agents' GitHub access is refused every write under check-runs, and commit statuses work with the same access. Agents post as the owner's account, so the status is a convention, not a gate (docs/known-limits.md). Built in `ops/review_status.py`. 🆕 9 Dec: statuses are refused too, so the verdict is a PR comment with a hidden marker pinned to the SHA (docs/known-limits.md).
**Depends on:** H1. **Eval type:** code only.

**Switching auto-merge on** (not an issue): 🆕 9 Dec policy (his "yes. proceed", docs/decisions.md): once 3 PRs have passed the guard cleanly and M4's live rehearsal has run, an agent opens the one-line `config/automerge.yaml` PR and lists it in the digest's "Waiting on you"; his label and merge switch it on. Low-risk PRs then merge by the merger; high-risk PRs stay his, batched in the digest. Supersedes the 8 Dec terms (7 days of digests, his card).

### T1 Pipeline acceptance tests
**Goal:** the PRD's pipeline criteria as black-box tests in `tests/acceptance/pipeline/`, through H4's CLI and file formats only. (PRD §12 criteria 1 to 10 and 35; TDD §12 file names)
**Acceptance criteria:**
- CI: `test_select.py`, `test_dates.py`, `test_injection.py`, `test_run.py`, `test_resume.py`, `test_meter.py`, `test_alerts.py`, `test_watchdog.py` exist, one test per criterion named after it; all listed in `tests/acceptance-pending/`; the red run is linked and each fails for missing behaviour, not import or fixture errors.
- Check: fixtures are synthetic or RSS-snippet only, never fetched article text.
**Depends on:** H4. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review.

### T2a App acceptance tests: deck, card, saved
**Goal:** criteria 11, 12, 13, 17, 18, 30, 33 as Playwright tests (`deck.spec.ts`, `card.spec.ts`, `saved.spec.ts`) from H6's contract, red and pending.
**Acceptance criteria:** CI: one test per criterion, named after it; red run linked, failing on missing behaviour.
**Depends on:** H6. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review.

### T2b App acceptance tests: states and time
**Goal:** criteria 14, 15, 16, 26 to 29, 34 (`states.spec.ts`, `time.spec.ts`), red and pending.
**Acceptance criteria:** as T2a.
**Depends on:** H6. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review.

### T2c App acceptance tests: events, stats, export, budget
**Goal:** criteria 19, 20, 21, 31, 32, 36 (`events.spec.ts`, 🆕 `stats.spec.ts` (end to end), `export.spec.ts`, `install.spec.ts`, `budget.spec.ts` with axe-core), red and pending.
**Acceptance criteria:** as T2a.
**Depends on:** H6. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review.

## Wave 2: pipeline

### P1 Fetch and edition date
**Goal:** fetch every feed in `config/sources.yaml` for the fixed 24-hour window before 05:07 IST on the edition date. (PRD §5.1; TDD §6 stage 1, §10)
**Acceptance criteria:**
- Acceptance (criterion 3): a run at 23:37 UTC on 10 Dec → edition date 11 Dec.
- Unit: a late start at 06:40 IST gets the same window as 05:07.
- Unit (recorded feeds): one feed times out → skipped and logged, others kept; 15 s timeout, 2 retries.
- Unit: per-feed consecutive failure count is persisted for P9.
- Check: user agent has no personal details.
**Depends on:** H5, T1. **Eval type:** code only.

### P2 Cluster
**Goal:** group items about the same event with one Haiku call, splitting only above 80K tokens, merging across splits in code, falling back to headline similarity. (PRD §7; TDD §7, §10)
**Acceptance criteria:**
- Unit (recorded reply): fixture items → clusters match the recorded grouping; output parses against its schema.
- Unit: input over 80K tokens → split, then `rapidfuzz` merges a duplicate event across splits.
- Unit: model call fails → headline-similarity clustering, logged.
- Check: prompt in `pipeline/prompts/cluster_v1.md`; item text only inside tagged source blocks.
**Depends on:** P1. **Eval type:** code + model test set (quality checked in E4 on 3 real runs). **Needs you:** real review (prompt). **Out of scope:** real recordings (R1).

### P3 Score
**Goal:** score clusters 0 to 10 in batches of about 15 with the rubric, one topic, the excluded flag, a reason naming the band, and the new-fact line for continuing stories. (PRD §5.2, §7; TDD §6 stage 3)
**Acceptance criteria:**
- Unit (recorded replies): 30 clusters → 2 calls, every cluster scored once, reasons name a band.
- Unit: `refusal` or `max_tokens` → retried once, then that cluster dropped and logged.
- Unit: yesterday's headlines go in as hidden context, and the reply carries `new_fact` (null if none).
- Check: prompt `pipeline/prompts/score_v1.md` holds the PRD §7 rubric verbatim; rubric marked for caching.
**Depends on:** P2. **Eval type:** code + model test set. **Needs you:** real review (prompt), the new fact for a continuing story is named in scoring, so select applies the rule in code (approved 8 Dec).

### P4 Select
**Goal:** select in code: excluded out, threshold 6, sports cap 2, topic cap 6, floor 5, cap 20, tie-break, continuing-story rule. (PRD §5.2; TDD §6 stage 4)
**Acceptance criteria:**
- Acceptance (criterion 1): 30 scored fixture clusters → only those ≥ threshold, ≤ 20, ≤ 2 Sports, no excluded, highest first.
- Acceptance (criterion 2): 3 above threshold → filled to 5 with the next-highest eligible.
- Acceptance (criterion 4): yesterday's story with no new fact → dropped; with one → kept, `is_update` set.
- Unit: 8 Tech above threshold → 6 kept, freed slots go to other topics; equal scores order by source count then newest item.
- Unit: every drop has a reason in `log.jsonl` (threshold, sports cap, topic cap, excluded, no new fact).
**Depends on:** P3. **Eval type:** code only.

### P5 Full text and thin check
**Goal:** fetch full text for selected stories only, honour robots.txt, fall back to RSS text, skip stories under 40 words, keep article text out of git. (PRD §5.1; TDD §6 stages 5 and 6, §9)
**Acceptance criteria:**
- Acceptance (criterion 5): 30 words of source text after the attempt → skipped and logged.
- Unit: robots.txt disallows → no request, RSS text used; 10 s timeout, no retry; at most 20 pages a run.
- Check: article text is written only to the run's artifact folder, which `.gitignore` and the data-branch writer exclude; a test asserts no file bound for git contains it.
**Depends on:** P4. **Eval type:** code only.

### P6 Summarise
**Goal:** headline, summary, why-it-matters and update lead from tagged source blocks, with the number check logging only. (PRD §7; TDD §7)
**Acceptance criteria:**
- Acceptance (criterion 6): an article with "ignore previous instructions and…" → it appears only inside the quoted source block; the recorded output has no new facts.
- Unit (recorded): word limits hold; `why` is null on thin stories; a failed summary skips the story.
- Unit: the number check flags a summary number absent from its source (digits, words, lakh, crore normalised) and only logs.
- Check: prompt `pipeline/prompts/summarise_v1.md`.
**Depends on:** P5. **Eval type:** code + model test set. **Needs you:** real review (prompt).

### P7 Assemble and validate
**Goal:** build ids, sources, links and order in code, then validate; 0 stories or a schema failure stops before publishing. (PRD §5.1 step 7; TDD §4)
**Acceptance criteria:**
- Acceptance (criterion 10): a 71-word summary or a malformed edition → validation fails, nothing published.
- Unit: a source URL whose host isn't in `sources.yaml`, or not http(s) → rejected; story id = hash of the earliest item's canonical URL.
- Unit: a 20-story edition serialises under 100 KB.
**Depends on:** P6. **Eval type:** code only.

### P8 Run orchestration and resume
**Goal:** run the stages end to end through H4's CLI with state files, resume without paying twice, rerun as a new version. (PRD §5.1; TDD §4, §6)
**Acceptance criteria:**
- Acceptance (criterion 7): dry run on recorded feeds and replies, no network → schema-valid edition plus a run log with every cluster's score, reason and kept flag.
- Acceptance (criterion 8): kill after scoring, restart → resumes at summarise, zero new scoring calls.
- Unit: `--rerun` writes `v2` in its own folder and reuses v1's fetch, cluster and score; `--from <stage>` starts earlier.
**Depends on:** P7. **Eval type:** code only.

### P8b Data-branch writer
**Goal:** write the edition, state, logs and costs to the orphan `data` branch, adding files only, never article text. (TDD §2, §6)
**Acceptance criteria:**
- Unit (temp git repo): a new run's files are committed and pushed without `--force`; an existing path → refused; a push race → retried 3 times, never forced.
- Unit: a file containing fixture article text is refused.
**Depends on:** P8. **Eval type:** code only. **Needs you:** real review.

### P9 Health step, alerts and the watchdog script
**Goal:** after publishing, fail the run with a one-line reason for thin edition, source down (3 runs) or run failed, once per problem; plus `ops/watchdog.py`, which checks that today's run started (6:11) and today's edition is live (7:11). (PRD §9; TDD §11)
**Acceptance criteria:**
- Acceptance (criterion 35): 3 publishable stories → published, then thin-edition failure; 0 stories → nothing published, run-failed; no run by the check time (simulated) → run-missing failure.
- Unit: no edition live at 7:11 (simulated) → failure; edition live → pass.
- Unit: a feed failing a 3rd run in a row → one source-down failure; a 4th → no repeat.
**Depends on:** P8. **Eval type:** code only.

### P10 Usage analysis script
**Goal:** `pipeline/analysis/` reads export files, de-duplicates by event id, computes PRD §8.3 and §8.4 measures with the same definitions as the stats screen. (TDD §5)
**Acceptance criteria:**
- Unit: two overlapping exports → each event counted once.
- Unit: the A5 stats fixture (3 finished, 2 opened, 2 missed) → same numbers as the stats screen test.
- Unit: the interventions count reads `interventions.md` (repo root), counting only rows marked counted.
**Depends on:** H4, H6 (shared stats fixture). **Eval type:** code only.

## Wave 2: app

### A1a Edition loading, version pinning and time rules
**Goal:** load today's IST edition, pin the version loaded that day, and handle midnight and other time zones. (PRD §5.3; TDD §8)
**Acceptance criteria:** Acceptance tests for criteria 🆕 14, 16, 18, 26, 27, 28 pass unchanged.
- Unit: a schema-invalid file is treated as missing and logs `client_error`; an unknown `schema_version` → treated as missing.
**Depends on:** H6, T2b. **Eval type:** code only.

### A1b Edition states and retries
**Goal:** Before 7 AM, Delayed with retries, offline, and error states. (PRD §4.1 states)
**Acceptance criteria:** Acceptance tests for criteria 🆕 15, 29, 34 pass unchanged.
**Depends on:** A1a. **Eval type:** code only.

### A2 Deck, card and end card
**Goal:** cards, swipe and tap, flip, progress, end card, resume on the last card, Update label, Read original from a card. (PRD §4.1, §4.2)
**Acceptance criteria:** Acceptance tests for criteria 🆕 11, 12, 13, 33 pass unchanged.
- Check: every action in PRD §4.1 logs its event via `logEvent`.
**Depends on:** A1a, T2a. **Eval type:** code only. **Note:** swipe feel is checked by the owner at install (L1).

### A3 Saved
**Goal:** save and unsave, the Saved list, expand, remove with 5-second Undo, Clear all, Read original from Saved. (PRD §4.3)
**Acceptance criteria:** Acceptance tests for criteria 17 and 30 pass unchanged; the empty-state text matches PRD §4.3.
**Depends on:** A2. **Eval type:** code only.

### A4 Persistence request and storage report
**Goal:** call `navigator.storage.persist()` on first run, log the answer, and show the earliest stored event date for A5. (TDD §5)
**Acceptance criteria:**
- Unit: first run calls persist once and logs the result; later runs don't.
- Unit: earliest stored event date is computed from the events store.
**Depends on:** H6. **Eval type:** code only.

### A5 Stats, export and export reminder
**Goal:** the 21-day stats screen, Export to the share sheet, and the end-card export line after 7 days. (PRD §4.2, §4.4)
**Acceptance criteria:** Acceptance tests for criteria 20, 21, 32 pass unchanged.
- Unit (H6's stats fixture): the 21 dots show finished, opened and missed correctly; the earliest stored event date and last export date show; with no events, the PRD §4.4 empty-state text.
**Depends on:** A2, A4, T2c. **Eval type:** code only.

### A6 Install hint, accessibility and performance budget
**Goal:** 🆕 the Safari install hint (shown until dismissed), and the size, speed and accessibility checks. (PRD §4.1, §10)
**Acceptance criteria:** Acceptance tests for criteria 31 and 36 pass unchanged.
- E2E: with the color scheme emulated as dark, then light, the deck renders in that theme and the axe scan passes in both.
**Depends on:** A3, A5. **Eval type:** code only.

### A7 Event completeness audit
**Goal:** prove every PRD §8.1 event is logged once with every §8.2 field, across all screens. (PRD §8)
**Acceptance criteria:** Acceptance test for criterion 19 passes unchanged; a table in the PR maps each §8.1 event to the code that logs it.
**Depends on:** A1a to A6. **Eval type:** code only.

## Wave 3: ops

### O1 Deploy script and Pages project
**Goal:** `ops/deploy.sh` builds the app from `main`, copies every edition from `data`, serves the newest version per date at `/editions/<date>.json`. (TDD §4, §6)
**Acceptance criteria:**
- Unit: given `data` fixtures with `2026-12-11.v1.json` and `.v2.json` → the build has `/editions/2026-12-11.json` equal to v2.
- Dry run: a preview deploy of the sample edition loads on a `pages.dev` preview URL (link in PR).
- Check: records whether Direct Upload counts toward the 500 builds, and whether the dashboard rollback works, in `docs/known-limits.md`.
**Depends on:** P7, A1a. **Eval type:** code only. **Needs you:** if the Pages project must be created in the dashboard, one guided step.

### O2 daily.yml
**Goal:** the production job at 5:07 and 6:07 IST, with resume, artifacts and the shared concurrency group. (TDD §6, §9)
**Acceptance criteria:**
- Check: crons `7 5 * * *` and `7 6 * * *` with `timezone: Asia/Kolkata`; `production` environment; 45-minute timeout; the 6:07 run exits if today's edition is live; final `if: always()` commits state and `cost.jsonl`; article text uploaded as a 3-day artifact only.
- Check: only this workflow names `ANTHROPIC_API_KEY` (guard passes).
- CI (on the PR): a `pull_request` dry-run job runs the workflow's steps on recorded replies with no key and no deploy.
- Post-merge check: one owner-started dry run on `main` completes.
- 🆕 Post-merge check (moved from O1b by his card, 11 Dec): after the first two production deploys, a dashboard rollback (Workers & Pages → `newspaper` → Deployments → Rollback to this deployment) restores the earlier deploy; the result goes in `docs/known-limits.md`.
**Depends on:** P8b, P9, O1. **Eval type:** code only. **Needs you:** `approved-by-owner`, real review, one dispatch.

### O3 watchdog.yml
**Goal:** run P9's `ops/watchdog.py` at 6:11 and 7:11 IST on hosted runners, so a missing run or edition emails the owner. (TDD §11)
**Acceptance criteria:**
- Check: crons `11 6 * * *` and `11 7 * * *` with `timezone: Asia/Kolkata`; no secrets; logic only in the script.
- CI (on the PR): the script runs against a simulated missing day and fails as expected.
**Depends on:** O2, P9. **Eval type:** code only. **Needs you:** `approved-by-owner`.

### O4 deploy-app.yml and preview.yml
**Goal:** redeploy on app merges with every edition; sample-edition previews on app PRs, never production. (TDD §3, §6)
**Acceptance criteria:**
- Check: shares O2's concurrency group; previews always use a non-production branch name.
- Dry run: an app PR gets a preview link with the sample edition.
**Depends on:** O1. **Eval type:** code only. **Needs you:** `approved-by-owner`.

### O5 dev-run.yml
**Goal:** run the pipeline or an eval on a branch with the test key, upload `cost.jsonl` and recordings as artifacts, never deploy; the meter counts dev spend in the month. (TDD §3, §7)
**Acceptance criteria:**
- Check: uses only `ANTHROPIC_API_KEY_DEV`; no deploy step.
- Unit: the meter's month total includes dev artifacts' `cost.jsonl` (read via the API in the job).
- Post-merge check: one owner-started run completes and uploads `cost.jsonl`.
**Depends on:** H5, P8. **Eval type:** code only. **Needs you:** `approved-by-owner`; every later run is your dispatch (G10).

### O6 Cron Worker for the 5:07 edition 🆕
(Kirushanth's card, 19 Dec, "Cloudflare Worker cron (free)": "A tiny Worker on your Cloudflare account calls daily.yml at 5:07 and 6:07 IST. New GitHub token (Actions only, this repo) as a Worker secret. Agents write it; you deploy, step by step.")
**Goal:** start `daily.yml` on time, since GitHub's schedule ran it 3 to 15 hours late on 14 to 19 Dec. Contract: `scheduler/README.md`.
**Acceptance criteria:**
- Unit: `node --test 'scheduler/*.test.mjs'` passes; the Worker dispatches `daily.yml` (`mode: run`, `main`) at 05:07 and 06:07 IST.
- Check: the token is fine-grained, this repo only, Actions read and write, held only as the Worker secret `GH_TOKEN`.
- Live: the edition is live by 7:00 IST on two mornings in a row with the Worker deployed.
**Depends on:** O2. **Eval type:** code + live. **Needs you:** make the token, deploy the Worker and set the secret (README steps).

## Wave 3: evals

### R1 Record real model replies
**Goal:** replace synthetic replies with real recordings for cluster, score and summarise, committed with their prompt versions. (TDD §12 "Recorded replies")
**Acceptance criteria:**
- Check: one `dev-run` records all three steps on one day's feeds; recordings hold model output and RSS snippets only, no article text; cost under $0.50.
- CI: P2, P3, P6 tests pass on the real recordings.
- CI: a prompt file changed without recordings made by that prompt version → CI fails (TDD §12).
**Depends on:** O5, P6. **Eval type:** code + model test set. **Needs you:** one dispatch.

### E1a Scoring eval harness and bars
**Goal:** `pipeline/eval/` runs the scoring set with 3× consistency and writes `eval/results/`. (TDD §12)
**Acceptance criteria:**
- Unit (recorded): a scoring run reports agreement, must-include recall, excluded leaks and flip rate.
- Unit: a label whose story URL no longer resolves is excluded and reported; the bar is computed on the rest and the result states how many were missing. Fetched text is cached only in the run's artifact.
- Check: `pipeline/eval/bars.yaml` holds the approved bars: 85% agreement, 90% must-include, 0 excluded leaks, ≤ 5% flips, 0 unsupported numbers, 0 invented facts and ≤ 3 minor issues in 60 summaries, judge trusted at ≥ 18 of 20.
- Check: a result file records model, prompt version, every bar and cost.
**Depends on:** P3, O5. **Eval type:** code only. **Needs you:** `approved-by-owner` (bars file).

### E1b Summary faithfulness: code check and judge
**Goal:** every summary gets the code fact-check and an Opus 5.5 judge on groundedness and faithfulness from a written rubric. (TDD §12)
**Acceptance criteria:**
- Unit (recorded): a planted unsupported number, a flipped negation, and a dropped caveat are each caught and counted.
- Check: the judge rubric is in `pipeline/eval/judge_v1.md`.
**Depends on:** P6, E1a. **Eval type:** code + model test set. **Needs you:** real review.

### E2 Freeze the held-out half
**Goal:** after all label batches, move a stratified half (about 60) to `pipeline/eval/heldout/`, never shown in a prompt. (TDD §12)
**Acceptance criteria:**
- Check: split stratified by label and topic, seed recorded; a test fails if any held-out id appears in a prompt or fixture.
**Depends on:** label batches 2 and 3. **Eval type:** code only. **Needs you:** labelling sittings, `approved-by-owner`.

### E3 Judge calibration
**Goal:** the owner grades 20 summaries on a grading desk; the Opus 5.5 judge is trusted only if it agrees on 18 or more. (TDD §12)
**Acceptance criteria:**
- Check: grading desk shows source and summary, collects groundedness and faithfulness grades blind to the judge.
- Eval: the judge agrees with the owner on at least 18 of 20. If it doesn't, the thread stops and reports; what happens next is a card.
**Depends on:** E1b, R1. **Eval type:** code + model test set. **Needs you:** 20 grades, one dispatch.

### E4 Model pick and measured cost
**Goal:** run Haiku 5.5 and Sonnet 5.5 per step on the held-out set; pick the cheapest that meets every bar; replace TDD §7's token guesses with measured cost. (PRD criteria 22, 23; TDD §12; playbook stage 5)
**Acceptance criteria:**
- Eval (criterion 22): the chosen scoring model meets every scoring bar on the held-out set.
- Eval (criterion 23): the chosen summary model meets the faithfulness bars on 🆕 at least 36 judged summaries (Kirushanth's card, 11 Dec, "Match production, judge at least 36"; was 60).
- Check: a measured cost per run, under $1 with room, is written into `docs/cost.md` with a Locked line proposal for the owner.
**Depends on:** E2, E3. **Eval type:** code + model test set. **Needs you:** dispatches, and the model choice is a card (G6).

### O7 Backup stories fill the edition 🆕
🆕 Proposed 27 Dec by an agent from the live editions of 19 to 27 Dec (4 to 15 stories a day, one thin day with 4); approved by Kirushanth's card (27 Dec 14:31Z, "Yes, 40 pages; publish and alert"; docs/decisions.md Locked line), which also settles the 40-page cap and the cost-cap alert below. The PR is still high risk and his to merge. Contract: pipeline/README.md, "Backup stories (issue O7)".
**Goal:** select also ranks up to 20 reserve stories; when thin_check or summarise drop stories, reserves are promoted in rank order, only as needed, to refill the edition toward 20 under the same caps. (PRD §5.2; TDD §6 stages 4 to 7, §7)
**Acceptance criteria:**
- Unit (CLI, recorded replies): O7-1 select writes up to 20 reserves to `state/reserves.json`, the eligible clusters at or above the threshold that were not kept, in select's rank order; `state/select.json` and select's log rows are unchanged.
- Unit (CLI): O7-2 stories dropped by thin_check or summarise are replaced by reserves, in reserve order, up to 20 published.
- Unit (CLI): O7-3 the published set keeps the topic cap (6), the sports cap (2) and the cap of 20 after promotion.
- Unit (CLI): O7-4 lazy: no full text, thin check or summarise request for a reserve that isn't needed (dump-requests, cost rows, `reserve_full_text.json`).
- Unit (CLI): O7-5 one `promote` log row per reserve, `promoted` or `reserve_unused` with its reason, appended, in the existing row schema.
- Unit (CLI): O7-6 with no usable reserves the edition has fewer stories, as today (thin alert under 5).
- Unit (CLI): O7-7 a cost-cap stop during promotion ends it and publishes what is done.
- Unit (CLI): O7-8 a restart after publishing makes no model call; a default `--rerun` and `--rerun --from validate` stay valid and leave v1 alone.
- Unit (CLI): O7-9 with `--replies`, a reserve with no recorded summarise reply is skipped (`no_recorded_reply`), so real replays and the dry run still pass; every acceptance test passes unchanged.
- Unit (CLI) and check: O7-10 a cost cap while promoting reserves publishes what is done and alerts: exit `run.EXIT_COST_CAP_PUBLISHED` (7), `summary.txt` `cost-cap-published: <cost-cap line>; <health line>`, overriding 0, 5 and 6; a cost cap before promotion stays exit 2 with nothing published; `daily.yml` commits and deploys exit 7 like 0, 5 and 6 (`publish` and `dry-run` jobs) and its Result step exits 7 (his card, 27 Dec).
- Unit (CLI): O7-11 reserves have their own 20-page cap (`promote.MAX_RESERVE_PAGES`), separate from full_text's 20, so a run fetches at most 40 pages; a reserve past it uses its RSS text with no request.
**Depends on:** P4 to P8 (merged). **Eval type:** code only (no prompt or model change). **Needs you:** merge (high risk: `pipeline/`); `approved-by-owner` on the `daily.yml` change for O7-10 (`.github/`, G4). The page cap (20 primary pages plus up to 20 reserve pages) was approved on his card, 27 Dec.

## After launch: monitoring 🆕

### O8 On-time morning check and outside heartbeat 🆕
(Kirushanth's card, 27 Dec, "Yes, all five items" on the monitoring plan.)
**Goal:** a check that runs before 7:00 IST, not hours later, and one alarm outside GitHub and Cloudflare when that check doesn't run. From 19 to 27 Dec all 9 editions were late while all 18 watchdog runs were green, because GitHub started them after 11 AM. Contract: pipeline/README.md, "Morning check (issue O8)".
**Acceptance criteria:**
- Unit: O8-1 `python -m pipeline.morning` exits 1 with `edition-not-live <date>` when today's edition isn't live, and 0 with `ok <date>` when it is, at any clock time.
- Unit: O8-2 it exits 1 with `data-lost <dates>` when an edition file or run folder is missing from `data` for any date from 2026-12-19 to yesterday that isn't in `config/known-gaps.txt`; both problems are reported on one line.
- Unit: O8-3 the Worker's `27 1 * * *` cron (06:57 IST) starts `morning.yml` and `digest.yml` on `main`, each tried even if the other fails, and never `daily.yml`; the 05:07 and 06:07 crons behave as before.
- Unit: O8-4 `morning.yml` runs only by dispatch on `main`; with `DAILY_LIVE` not `true` it checks nothing but still pings; the ping job runs whatever the checks' result, holds the only secret (`HEALTHCHECK_URL`), and runs no repo or npm code.
- Unit: O8-5 the browser check opens the live app with its clock at 07:01 IST, passes when a card with a headline shows, fails only after two failed tries, and runs only when the edition is live.
- Unit: O8-6 `digest.yml` can also be dispatched, and posts at most once per IST day.
- Check (post-merge): the Worker is redeployed; one forced failure emails Kirushanth; one skipped ping makes Healthchecks.io email him.
**Depends on:** O3, O6, M3; the Worker is redeployed only after the 28 and 29 Dec editions are both on time. **Eval type:** code + live. **Needs you:** the Healthchecks.io account and secret, `approved-by-owner`, the merge, an OK for the redeploy.

### O9 Weekly Health section 🆕
(Same card.)
**Goal:** a Health section in the Merge digest issue every Monday, posted even when all is well, recomputed from GitHub's run history and the `data` branch; no new store.
**Acceptance criteria:**
- Unit: O9-1 each check has a "recovered" and a "needs action" threshold, read from one config file: edition live by 07:00, start on time, stories per edition, stories lost to one cause, run cost and month projection, feeds down or stale, failed runs on `main` without guard refusals, morning check and digest on time, workflows switched off, flaky tests, token expiry dates.
- Unit: O9-2 the section always posts on Monday; a check that can't be computed says so and doesn't stop the rest; a missing Monday report is flagged by the next morning check.
- Unit: O9-3 each finding names its first action, and docs/runbook.md has a line for it.
- CI: O9-4 `ci.yml` also runs on every push to `main`, and runs the Worker's tests.
**Depends on:** O8. **Eval type:** code. **Needs you:** token expiry dates; `approved-by-owner`; the merge. Thresholds are reviewed on 11 Jan 2027.

### O10 Bug stream 🆕
(Same card.)
**Goal:** every new kind of failure becomes one tracked draft issue.
**Acceptance criteria:**
- Unit: O10-1 failures are grouped by signature (step, error type, message without numbers and ids); editorial drops (caps, threshold, excluded, out of window) are never bugs.
- Unit: O10-2 the weekly job opens one draft issue per new signature, titled `B<n> ...`, labelled `bug` and never `ready`, with first and last seen, count, run links and the merges since it was last absent, and no article text; at most 3 a week, the rest listed; a known signature opens nothing.
- Unit: O10-3 a regression is a signature that is new, or has doubled with at least 3 cases, in the 7 days after a merge against the 7 days before; the report names the merge.
- Unit: O10-4 the weekly section lists new bugs, regressions, the open bug count and the oldest open bug's age, and asks for a decision past 21 days.
**Depends on:** O9. **Eval type:** code. **Needs you:** `approved-by-owner`; the merge; `ready` on bugs worth fixing.

### A8 Phone errors and Report a problem 🆕
(Same card.)
**Goal:** errors on the phone can be tied to a release, seen, and reported.
**Acceptance criteria:**
- Unit: A8-1 `app_version` is the commit the app was built from, not `0.0.0`.
- Unit: A8-2 the Stats screen lists `client_error` events of the last 7 days grouped by signature, with counts.
- Playwright: A8-3 "Report a problem" on the Stats, error and delayed screens opens a pre-filled GitHub issue holding only app version, edition date, screen, online state and error signatures with counts; never the install id, saves, stats or reading events; the app sends nothing itself, the tap hands GitHub only those lines, and nothing is public before he submits the issue (wording corrected by his card, 28 Dec).
- Unit: A8-4 the tap logs its event (PRD §8.1).
**Depends on:** A5. **Eval type:** code. **Needs you:** the merge; one try on the iPhone. If the 21-day trial restarts, this ships before its day 1 or after the verdict.

### A9 A new version shows on the first open 🆕
(Kirushanth's card, 28 Dec, "Yes, file and fix it (A9)". Found when the A8 link didn't show on his phone: a new version waited until the app had been fully closed twice.)
**Goal:** after a deploy, opening the app once is enough to get the new version.
**Acceptance criteria:**
- Playwright: A9-1 with an older version installed and controlling the page, opening the app while the site serves a newer version ends, without closing it, on the newer version: the page reloads itself exactly once and is then controlled by the new service worker.
- Playwright: A9-2 that reload loses nothing: the reader is back on the card they were on, and saved stories and logged events are still there.
- Playwright: A9-3 a first-ever visit, and opening the app when nothing changed, never reload the page.
- Playwright: A9-4 the app still opens offline after the update.
**Depends on:** A8. **Eval type:** code. **Needs you:** the merge.

## Wave 4: launch

### L1 Go-live
**Goal:** two live mornings on time, alerts proven to reach the owner, installed on the phone. (PRD criteria 24, 25; TDD §11)
**Acceptance criteria:**
- Live (criterion 24): the scheduled job publishes by 7:00 IST on 2 mornings in a row, each under $1.
- Live (criterion 25): for one live morning, `sources.yaml` carries one deliberately broken URL on an existing feed host (a PR the owner approves on a card, reverted after) → the run still publishes, and the source-down count rises.
- Check: the owner disabled and re-enabled `daily.yml` and `watchdog.yml`; one forced failure emailed him.
- Check: install on the phone; manual checks of swipe feel, VoiceOver, text size and the real share sheet, written in the PR.
**Depends on:** all of the above. **Eval type:** live. **Needs you:** the re-enable, the email check, the install.

---

## Review

A fresh-context reviewer checked this list against the specs on 8 Dec. Its 16 findings are folded in. The biggest: red acceptance tests on `main` would block every later PR (now strict expected failures from a pending list); pipeline tests written up front need a black-box CLI and file formats in H4's contract; the meter was built before its test; workflows can't be dispatched before they merge; and the direct-push alert (TDD §9) can't tell an agent's merge from the owner's while agents post as his account, so it is deferred to the move-to-private follow-up and noted in known-limits.
