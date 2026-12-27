# Pipeline contract (issue H4)

🆕 The black-box contract T1's acceptance tests run against, and every pipeline issue builds into. Source: TDD §2, §4, §6, §7, §11. A change here is a spec change (his OK).

## CLI

```
python -m pipeline run --now <ts> --feeds <dir> --out <dir> [--sources <file>] [--editions <dir>] [--replies <dir>] [--pages <dir>] [--health <file>] [--rerun] [--from <stage>] [--dump-requests <dir>] [--kill-after <stage>]
```

| Flag | Meaning |
| --- | --- |
| `--now <ts>` | The run's clock, ISO time with offset (e.g. `2026-12-11T05:07:00+05:30`). The edition date is the IST date of `<ts>`; the fetch window is the 24 hours before 05:07 IST on that date, so a late run or retry gets the same window. |
| `--sources <file>` | The feed list; default `config/sources.yaml`. Each feed's source id is its `name` lower-cased with every run of non-alphanumeric characters replaced by `-` and trimmed (`The Hindu (national)` is `the-hindu-national`). 🆕 A feed may list `hosts: [...]`, the article hosts its links may point at besides its own (validate's host check). Tests may pass their own list. |
| `--feeds <dir>` | Feed files, one per source, named `<source-id>.xml`. In production the fetch stage fills it; tests pass fixture feeds. A feed has failed in this run when its file is missing or doesn't parse. |
| `--out <dir>` | The run folder (layout below). Existing state there is reused (resume rules, TDD §6). Tests lay it out as `<tmp>/runs/<date>/v1/`, as production does, because the meter and `--rerun` read its parent folders. |
| `--editions <dir>` | Published editions, named `<date>.v<n>.json` (the `data` branch's `editions/` in production; a fixture folder in tests). Two uses. Input: the run reads the highest version of the previous IST date's file; its stories (id and headline) go to score, which names any cluster that continues one (`continues`, `new_fact`), and to summarise as hidden context. Select drops a continuing story with no new fact and keeps one with a new fact as an update. No such file means no continuing stories. Output: publish writes `<date>.v<version>.json` here. Without the flag there are no continuing stories and publish writes nothing; production always passes it. |
| `--replies <dir>` | Recorded model replies (format below). With it, the run is offline: a call with no matching reply is an error, never a live call, and full text is never fetched (`--pages` or RSS text instead). Without it (production only), calls go to the API through the meter and full text is fetched. |
| `--pages <dir>` | Offline full text: `<story id>.html` per page. A story with no file counts as a failed fetch and uses its RSS text. Only read with `--replies`. |
| `--health <file>` | Per-feed consecutive failure counts, `{"<source id>": <count>}`, read and rewritten by the run (`data/runs/feed-health.json` in production). Missing file means all zero. Without the flag nothing is persisted, so source-down never fires. |
| `--rerun` | Without it `--out` is the run's folder and its name gives the version: `v<n>` (n >= 1) is version n (so a crashed rerun's `v2/` resumes with `--out .../v2/`), any other name is version 1. With it, `--out` names the latest version's folder (`.../v<n>/`); the run writes `.../v<n+1>/`, copying the reused state (fetch, cluster and score by default) into its own folder and redoing select onward. The edition date always comes from `--now`; when the folder above `--out` is named `YYYY-MM-DD` and `--now`'s IST date differs, a `--rerun` or a plain run into `v<n>` is refused before anything is written (`error: RerunError: ...`, exit 1). |
| `--from <stage>` | With `--rerun`: redo from this stage instead. |
| `--month-costs <dir>` | 🆕 (O5) Repeatable. More folders whose `cost.jsonl` files (any depth) count toward the month cap, besides `<out>/../../`: the dev-run artifacts fetched by `python -m pipeline.devcost fetch` (both jobs), and `data/runs/` when the run is a dev run. A file reached twice is counted once; a missing folder counts 0. |
| `--dump-requests <dir>` | Tests only: write each model request there (see Recorded replies). |
| `--kill-after <stage>` | Tests only: stop right after this stage as a crash would, with exit code 9 and no `summary.txt`, to test resume. |

**Published** means `<editions>/<date>.v<version>.json` exists. Committing it and deploying the site are the workflow's steps after the run, not the CLI's. `edition.json` in the run folder is written only when validate passes with at least one story.

**Meter** (TDD §7). It charges the run cap from this run's `cost.jsonl`, and the month cap from every `cost.jsonl` under `<out>/../../` (the runs folder) whose calls fall in the current UTC calendar month (by each line's `at` time), 🆕 plus every `cost.jsonl` under each `--month-costs` folder (O5), to match the Console. It reserves before each call from a local token estimate and records the reply's real usage.

Stage names, in order: `fetch`, `cluster`, `score`, `select`, `full_text`, `thin_check`, `summarise`, `validate`, `publish`. Each is a typed function in `pipeline/stages.py` taking and returning the pydantic models in `pipeline/models.py`.

## Recorded replies

One JSON file per model call in `<replies>/`. Files are named from things a test can know before any prompt exists, never from a hash of the prompt, so a prompt edit doesn't invalidate fixtures:

| Stage | File | One call covers | Reply JSON (the model's structured output) |
| --- | --- | --- | --- |
| cluster | `cluster-<n>.json` | normally one call, `cluster-0.json`. Only when the request would pass 80K tokens are fetch items split, in order, into the fewest calls under the cap, `<n>` from 0; a code pass then merges clusters across the splits (TDD §7) | `{"clusters": [{"urls": ["<item url>", ...]}]}`; every item URL appears once |
| score | `score-<n>.json` | clusters sorted by cluster id, in batches of 15, `<n>` from 0 | `{"scores": [{"cluster_id", "topic", "score", "excluded", "reason", "continues", "new_fact"}]}` |
| summarise | `summarise-<story id>.json` | one story | `{"headline", "summary", "why"}` |

`continues` is the id of the story in yesterday's edition this cluster continues, or null; `new_fact` is the new fact for a continuing story, or null if it has none. A cluster's id equals its story id: the first 16 hex characters of the SHA-256 of the canonical URL of its earliest item (scheme and host lower-cased, query and fragment dropped, no trailing slash). Fetch items are ordered by source id as in `config/sources.yaml`, then by feed order.

The file holds the reply JSON as text, in the API's message shape:

```json
{
  "prompt_version": "score_v1",
  "model": "claude-haiku-5-5",
  "response": {"content": [{"type": "text", "text": "<reply JSON>"}], "stop_reason": "end_turn", "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}},
  "request_id": "req_..."
}
```

🆕 A reply file's `prompt_version` records the prompt that made it; replay never checks it against the version the run uses, and the run's `cost.jsonl` rows carry the run's own version. So a new prompt version (`score_v2`; Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun") replays every older recording unchanged: the 11 Dec real set (made by `score_v1`) and the hand-written `score_v1` fixtures. Tests: `pipeline/tests/test_score_v2.py` (`test_replay_*`).

Recordings for evals are made only by `dev-run.yml` with the test key (TDD §12); acceptance fixtures may be written by hand. With `--replies`, a call with no file is an error, never a live call. The meter charges the recorded `usage`, so cost tests need no network.

`--dump-requests <dir>` (tests only) writes each request the run would send, under the same file name, holding `{"model", "system", "messages"}`, so a test can check what the model was shown. Criterion 6: fetched text sits only inside `<source name="<source name>">...</source>` blocks, after a system line saying the blocks are data, never instructions (TDD §7). Production never uses it: requests contain article text, and the run folder is public.

## Run folder

```
<out>/                      = data/runs/<date>/v<version>/ in production
  state/<stage>.json        fetch, cluster, select: the stage's output model as JSON; final once written
  score.jsonl               one Score per line, appended as each call returns
  summary.jsonl             one Summary per line, appended as each call returns
  log.jsonl                 one line per decision: {"stage", "id", "topic", "score", "kept", "decision", "reason"}
                            (see Log lines below)
  cost.jsonl                one line per model call: {"stage", "prompt_version", "model", "input_tokens",
                            "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
                            "usd", "request_id", "at"}, plus "estimated": true on a row charged at
                            the reservation's worst case because a send that may have billed failed
                            (timeout, connection error, 408/409/429/5xx); absent on real charges
  edition.json              the assembled edition (after validate)
  summary.txt               one line: "ok <n> stories" or the failure reason (below)
```

Log lines: select writes one line for every cluster, with `kept` true or false and `decision` one of `kept`, `update` (kept as a continuing story with a new fact), `excluded`, `threshold`, `no_new_fact`, `sports_cap`, `topic_cap`, `cap`. Score writes `refused` for a cluster whose reply is refused or invalid (it is dropped), thin_check writes `thin_source` for each story it drops, and summarise writes `summary_failed` for a story it drops. Fetch writes one line per item (`decision` `in_window` or `out_of_window`). `topic` and `score` are null on lines from stages before score. `reason` is the model's one-line reason for scored clusters, else a short reason made in code.

Full article text never goes in the run folder (the repo is public, TDD §6); it lives in a 3-day Actions artifact.

## Alert output

The run's exit code and `summary.txt` carry every alert (TDD §11):

| Exit | `summary.txt` starts with | When |
| --- | --- | --- |
| 0 | `ok <n> stories` | published, 5 or more stories |
| 6 | `thin <n> stories` | published with 1 to 4 stories; the edition is live, and the exit only sends the email |
| 2 | `cost-cap <run or month>: $<spent> + $<reserved> > $<cap>` | the meter refused a call |
| 3 | `invalid: <first schema error>` | validate failed; nothing published |
| 4 | `empty: 0 stories` | nothing to publish |
| 5 | `source-down: <source ids>` | a feed's count reaches exactly 3 in this run (after publishing); a 4th failure doesn't alert again, and a success resets the count to 0 |
| 7 | `cost-cap-published: <cost-cap line>; <health line>` | 🆕 (O7, his card 27 Dec) the meter refused a call while promoting reserves, and the edition made so far then published. `<cost-cap line>` is `str(error)` as in exit 2; `<health line>` is the line the run would otherwise write (`ok <n> stories`, `thin <n> stories` or `source-down: ...`). `run.EXIT_COST_CAP_PUBLISHED = 7` |
| 1 | `error: <exception type>: <message>` | anything else |

The health checks (thin, source-down) run inside the run after publishing; there is no separate health CLI. When several apply, the first row in this order wins: 2, 3, 4, 1, 7, 5, 6, 0 (🆕 7 overrides 5, 6 and 0, whose line it carries after `; `; a cost cap in promotion followed by invalid or empty still exits 3 or 4, nothing published). An edition that is both thin and has a source down exits 5 and names both: `source-down: <ids>; thin <n> stories`.

The workflow copies `summary.txt` to the run's summary page, which GitHub's failure email links to.

## Backup stories (issue O7) 🆕

🆕 Proposed 27 Dec from the live editions of 19 to 27 Dec, when select kept 20 but thin_check dropped 4 to 14 a day (paywalled pages under 40 words) and summarise 1 to 4, leaving 4 to 15 stories. 🆕 Approved by his card (27 Dec 14:31Z, "Yes, 40 pages; publish and alert"; docs/decisions.md Locked line): the 40-page reading below, and a cost cap in promotion publishes and alerts (exit 7). Tests: `pipeline/tests/test_backup_stories.py`.

- **Reserves (select).** Besides its kept stories, select ranks up to `MAX_RESERVES` (20) reserves: the eligible clusters (not `excluded`, not `no_new_fact`) scoring at or above `THRESHOLD` that it did not keep, in the same rank order and tie-breaks as the walk (score, source count, newest item, cluster id), whatever stopped them (`cap`, `topic_cap` or `sports_cap`). Below-threshold clusters are never reserves. They are written to a new state file, `state/reserves.json`, `{"reserves": [<Selected>, ...]}` in rank order (each the same shape as a `state/select.json` story), final once written like select's state. `state/select.json` is unchanged (`{"stories": [...]}`, no other key), and so are select's log rows: a reserve keeps its `cap`, `topic_cap` or `sports_cap` line. A run with 20 or fewer eligible clusters has no reserves (`{"reserves": []}`) and runs exactly as before.
- **Promotion (after summarise).** Once the kept stories have been through full_text, thin_check and summarise, the run counts the stories that survived. While fewer than `MAX_STORIES` (20) are in, it takes the next reserve in rank order, one at a time:
  - if adding it would break the sports cap (2) or the topic cap (6) counted on the stories already in, it is skipped (`reserve_unused`, reason `sports_cap` or `topic_cap`);
  - otherwise it gets full text (RSS text on any failure, as for kept stories), the 40-word thin check (`thin_source` row from thin_check when thin) and, if not thin, one summarise call (a `summary_failed` row from summarise when it fails twice). A reserve that passes both is promoted.
  - Reserves left once 20 are in, or when the list runs out, are `reserve_unused` with reason `not_needed`. So a reserve is fetched and summarised only when it is needed at that moment, and cost rises only by the reserves used.
- **The page cap.** full_text's 20 pages a run (`fulltext.MAX_PAGES`) stay for the kept stories; reserves have their own cap, `promote.MAX_RESERVE_PAGES` (20), so a run fetches at most 40 pages (🆕 approved on his card, 27 Dec; supersedes TDD §6's 20 a run). 🆕 The reserve cap is read from `pipeline.promote` when promotion runs (tests patch it), counts reserve pages only (requested online; `--pages` files read offline), never the kept stories' pages, and a reserve past it uses its RSS text with no request (so it is usually `thin_source`). Tests: `test_o7_11_*`.
- **Edition.** The published set is the surviving kept stories plus the promoted reserves, never more than 20, with at most 6 per topic and 2 Sports. Validate and publish treat a promoted reserve as any kept story (ids, sources, links from its `state/reserves.json` entry; texts from its summary). The edition lists the stories in select's rank order, a promoted reserve in its rank place (highest score first).
- **Budget.** The $1 run cap and the month cap still govern every call. A `CostCapError` while summarising a reserve ends promotion: that reserve and every later one are `reserve_unused` with reason `str(error)` (`cost-cap run: ...`), and the run goes on to validate and publish what is done. 🆕 Once published, it alerts (his card, 27 Dec): `summary.txt` is `cost-cap-published: <str(error)>; <health line>` (the health line as usual: `ok <n> stories`, `thin <n> stories`, `source-down: ...`) and the exit is `EXIT_COST_CAP_PUBLISHED` (7), overriding 0, 5 and 6; the health step still records counts as usual, and the `promote` rows are unchanged. Validate failing or 0 stories after such a stop still exit 3 or 4. A cost cap before promotion (fetch to the kept stories' summarise) stays exit 2 with nothing published. `daily.yml` treats 7 as published (commit and deploy, in `publish` and `dry-run`), and its Result step exits 7, so he is emailed. Tests: `test_o7_7_*`, `test_o7_10_*`, `tests/workflows/test_daily_o7.py`.
- **Replay.** With `--replies`, a reserve whose `summarise-<story id>.json` is missing is skipped, not an error: `reserve_unused` with reason `no_recorded_reply`, and promotion goes on to the next. A missing reply for a kept story is still an error. So a real recording (made before or after O7) and the dry run's fixtures replay unchanged.
- **Log.** Each reserve gets exactly one row from the new log stage `promote`, appended to `log.jsonl` after summarise's rows, in reserve order: `{"stage": "promote", "id": <cluster id>, "topic", "score", "kept", "decision", "reason"}` with `decision` `promoted` (`kept` true) or `reserve_unused` (`kept` false) and `reason` one of `sports_cap`, `topic_cap`, `thin_source`, `summary_failed`, `no_recorded_reply`, `not_needed`, or the cost-cap line. `promote` is a log stage only: `STAGES`, `--from` and `--kill-after` are unchanged, and promotion runs as part of `summarise` (so `--kill-after summarise` stops after it).
- **Artifacts.** Reserve bodies are saved to `<artifacts>/reserve_full_text.json` (`FullTextOutput`, one body per reserve that got full text, in the order tried), never under the run folder. `full_text.json` still holds exactly the kept stories, so its reuse rule is unchanged.
- **Resume and rerun.** Summarise's `summary.jsonl` lines cover reserves too, so a restart sends no call for a reserve that already has a line, and a restart after publishing makes no model call. `--rerun` copies `state/reserves.json` with `state/select.json` whenever select is reused, and `reserve_full_text.json` with `full_text.json` whenever full_text is reused; a missing `state/reserves.json` in `v<n>` (a pre-O7 run) is not an error and means no reserves. `promote` rows are never copied: promotion always runs again on the copied state and logs again.
- **Recordings.** A recording set keeps only `state/{fetch,cluster,select}.json` (import rule 1 unchanged); reserves are recomputed from the score replies on replay. A set made after O7 holds summarise replies for promoted reserves, so `test_criterion_2_p6_real_summarise_replies_are_for_selected_stories` must also accept the replay's reserve ids when such a set is imported.

## Watchdog

`python -m ops.watchdog --now <ts> --data <dir> --site <base-url>` (script built in P9, scheduled by O3's `watchdog.yml` at 06:11 and 07:11 IST; 🆕 workflow contract in "Watchdog workflow (`watchdog.yml`), issue O3" below):

- `--data <dir>`: a checkout of the `data` branch; it reads `runs/<date>/` for today's IST date.
- `--site <base-url>`: where the edition is served (`https://newspaper-6e7.pages.dev` in production, 🆕 the subdomain Cloudflare gave project `newspaper`; tests pass a `file://` folder URL, since CI has no network). It reads `<base-url>/editions/<date>.json`.
- Before 07:11 IST: exit 1 with `missing-run <date>` if no `runs/<date>/v*/` folder exists.
- From 07:11 IST: also exit 1 with `missing-edition <date>` if the edition is not live, meaning the URL doesn't return a JSON edition whose `edition_date` is today.
- Otherwise exit 0 with `ok <date>`. It prints one line on stdout either way.

## Data-branch writer

🆕 `python -m pipeline.datawriter --data <checkout> --artifacts <dir> --message <msg>` (issue P8b; contract in `pipeline/datawriter.py`, **option A, confirmed by the owner's card, 11 Dec**): the daily job's last step commits the run's files in the `data` checkout and pushes them to `data`, never with `--force` and never rewriting history.

- `--data <checkout>`: the `data` branch's work tree (`./data/`); the branch must be `data`. `--artifacts <dir>`: the artifact root (`artifacts/`, laid out `<date>/v<n>/full_text.json`), read only.
- Paths it may commit (fail closed): `editions/<date>.v<n>.json`, `runs/feed-health.json`, and under `runs/<date>/v<n>/` only `state/{fetch,cluster,select}.json` (🆕 O7: and `state/reserves.json`; reserves' pages in `reserve_full_text.json` are searched like `full_text.json`), `score.jsonl`, `summary.jsonl`, `log.jsonl`, `cost.jsonl`, `edition.json` and `summary.txt`. Dates and versions use ASCII digits 0-9 only. Never `artifacts/`, `full_text.json`, symlinks, or a file over 5 MiB.
- Option A change rules: editions and state files are new files only; the four `.jsonl` files only grow (the committed bytes are an exact prefix of the new ones); exactly `runs/feed-health.json` and a run's `summary.txt` and `edition.json` may be replaced. Every other change to a committed file, and every deletion, is refused.
- Article text: a file holding a verbatim run of 20 or more words (whitespace normalised) from a fetched page in the run's `full_text.json` (`from_rss` false) is refused; runs also found in RSS text are not. When a run has no `full_text.json`, its pre-full_text files (`state/{fetch,cluster,select}.json`, `score.jsonl`, `cost.jsonl`, `log.jsonl`, `summary.txt`) and `runs/feed-health.json` are still committed, so a crash in full text keeps its state and spend; but if the run shows any sign of having passed full text (its `summary.jsonl`, `edition.json` or `editions/<date>.v<n>.json`, changed, in the work tree or committed), every changed file of that run except its `cost.jsonl` is refused (exit 4). A no-artifact run's `cost.jsonl` must be, line by line, a strict meter `CostRow` (else exit 4, nothing committed). Cost salvage: when every other check passes and the only refusals are these, the valid `cost.jsonl` files are committed and pushed alone, the other files stay in the work tree, and the writer exits 4 naming what it pushed, so no spend goes unrecorded. A salvage push that loses a race is retried like any other (below), and the files left in the work tree keep their bytes and status, unstaged; after 4 lost pushes it exits 5, those files still untouched.
- Push races: fetch, rebase the local commit (`--autostash`, so files left in the work tree don't block it), re-check, push again; 3 retries, never forced. A path the other run changed that also differs in the work tree from the local commit (modified, untracked or ignored) is refused before the rebase (exit 3), and the work tree is left as it was.

| Exit | When |
| --- | --- |
| 0 | pushed, or nothing to commit |
| 2 | bad arguments, or not a `data` checkout |
| 3 | a refused path or change, or a rebase conflict; nothing pushed (a local commit exists only after a rebase conflict) |
| 4 | article text found, or the check couldn't run; nothing pushed (a local commit exists only when the re-check after a rebase failed), except cost salvage, which pushes the salvaged `cost.jsonl` files first |
| 5 | push failed after 3 retries |
| 1 | anything else |

## Deploy workflows (issue O4) 🆕

🆕 Step-0 contract for `deploy-app.yml` and `preview.yml` (TDD §3, §6, §9, §13; decisions.md 10 Dec: workflows call `python -m pipeline.deploy`, wrangler pinned through npx, the whole deploy refused if a newest edition is invalid). The workflow files themselves land in O4's step 3 under `approved-by-owner` (`.github/` is protected, G4). The helpers are `pipeline/preview.py` (stub until step 3; its docstring is the unit contract).

### Shared settings

| Setting | Value | Where it comes from |
| --- | --- | --- |
| Production concurrency group | `pages-production`, `cancel-in-progress: false` | Literal in `deploy-app.yml` and O2's `daily.yml`, the only two workflows that deploy to production (TDD §6). Never cancel a running publish. In `deploy-app.yml` it is set once, at the workflow level, and on no job |
| Preview concurrency group | `preview-${{ github.event.pull_request.number }}`, `cancel-in-progress: true` | `preview.yml` only; a new push replaces an older preview build of the same PR. Previews never join `pages-production`, so a PR can't delay the morning edition |
| Pages project name | `${{ vars.PAGES_PROJECT }}`, passed as `--project` | Repo variable (not a secret; it is the project's name; 🆕 the public address can differ, `newspaper` is `newspaper-6e7.pages.dev`). **The owner creates the project and sets this variable** (G7, O1b). Both workflows fail in their first step, before any build, with `PAGES_PROJECT is not set` when it is empty |
| Runner | `${{ vars.NEWS_RUNNER \|\| 'ubuntu-latest' }}`, except the preview's `build` job (and any job that checks out PR code), which is always `ubuntu-latest` | TDD §6 (each workflow reads its runner from `NEWS_RUNNER`); falls back to hosted. PR code never runs on a runner `NEWS_RUNNER` could point at a self-hosted machine |
| Token permissions | `contents: read` at the top; `pull-requests: write` only on the preview's comment job | |
| Actions | pinned to commit SHAs, as in `ci.yml` (`checkout` with `persist-credentials: false`, `setup-python` 3.12, `setup-node` 22) | |
| Wrangler | never named in a workflow; `pipeline.deploy` runs `npx --yes wrangler@<WRANGLER_VERSION>` | decisions.md 10 Dec |

Secrets, both workflows: `CLOUDFLARE_API_TOKEN` (Account, Cloudflare Pages, Edit) and `CLOUDFLARE_ACCOUNT_ID`, **repo** secrets (TDD §13; `secrets-check.yml` reports them), set as `env:` on the single deploy step only, never on a build step. Neither workflow names `ANTHROPIC_API_KEY` or `ANTHROPIC_API_KEY_DEV` (the guard's check), and neither uses an environment.

### `deploy-app.yml`

- **Trigger:** `push` to `main` with `paths: ["app/**"]` (TDD §6: a merge that touches `app/`; also what makes a revert of an app PR redeploy, docs/rollback.md). No `workflow_dispatch`, no other event. A merge that changes only `pipeline/deploy.py` redeploys at the next daily run, not here.
- **Concurrency:** `pages-production` at the workflow level, in exactly one `concurrency:` block, so the build and deploy of one push hold the group together and an older push whose build is slow can never deploy after a newer one. No job sets the group again: a job waiting on a group its own run holds never starts.
- **npm never runs beside the token.** `npm ci` and `npm run build` run the app's dependencies' install scripts and build plugins; in the same job as the deploy step, a compromised dependency could write to `$GITHUB_ENV` or `$GITHUB_PATH`, or plant a package under `~/.npm/_npx` (where `pipeline.deploy`'s `npx --yes wrangler@...` would find it), and so run code beside `CLOUDFLARE_API_TOKEN`. So there are two jobs, each on a fresh runner:
  1. Job `build` (no secrets, timeout 15 minutes):
     1. Fail if `vars.PAGES_PROJECT` is empty (`PAGES_PROJECT is not set`), before any npm runs.
     2. Check out `main` at the pushed SHA (`persist-credentials: false`); `setup-node` 22 (an npm cache is allowed here); `cd app && npm ci && npm run build` (writes `app/dist/`).
     3. Upload `app/dist` once, as artifact `app-dist` (1-day retention, `if-no-files-found: error`).
  2. Job `deploy` (`needs: build`, timeout 15 minutes). Runs no `npm`, `npx`, `yarn` or `pnpm` command and names none (wrangler runs only inside `pipeline.deploy`); no npm `cache:` or `cache-dependency-path:` on `setup-node`, and no `actions/cache`, since the build job's npm could have written a poisoned `~/.npm` (and no pip cache on `setup-python`):
     1. Check out `main` at the pushed SHA (`persist-credentials: false`); `setup-python` 3.12 and install `requirements-ci.txt` with `--require-hashes`; `setup-node` 22 with no cache (node for wrangler).
     2. Download artifact `app-dist` to `app/dist` (the path passed as `--app-dist`).
     3. Find the `data` branch: `git ls-remote --exit-code --heads origin data`. Exit 2 (no such branch, before the first edition) ends the job green with the summary line `deploy-app: no data branch yet, nothing deployed`. Any other non-zero exit fails the job. Otherwise check it out at `./data/` (`ref: data`, depth 1, `persist-credentials: false`).
     4. Deploy, the only step in the workflow with the two secrets:

            python -m pipeline.deploy --app-dist app/dist --editions data/editions \
                --out "$RUNNER_TEMP/site" --project "$PAGES_PROJECT" --branch main --production

        Never `--allow-no-editions`: a `data` branch with no edition files (exit 3) fails the job loudly, because a production deploy replaces the whole site. Exit 3 from an invalid newest edition also fails it, and nothing is uploaded (decisions.md 10 Dec). Exits 4 and 5 fail it.
     5. Append the deployment URL (the command's last stdout line) to `$GITHUB_STEP_SUMMARY`.

### `preview.yml`

- **Trigger:** `pull_request` (types `opened`, `synchronize`, `reopened`) with `branches: [main]` (for `pull_request` this matches the PR's base) and `paths: ["app/**"]`. Never `pull_request_target`, which would hand secrets to the PR's code (TDD §9). A PR based on any other branch gets no preview.
- **Same-repo PRs only.** Every job has `if: github.event.pull_request.head.repo.full_name == github.repository`. GitHub gives fork PRs no secrets anyway; the condition makes a fork PR skip the preview instead of failing on a missing token. A fork PR gets no preview and no comment; its app checks still run in `ci.yml`.
- **The base is main.** The deploy job's `if:` also requires `github.event.pull_request.base.ref == 'main'`, joined with `&&` (never `||`), next to the secrets, so a later edit to the trigger can't reopen the hole: a same-repo PR based on another agent branch would otherwise check out that branch's unreviewed code as "base" and run it with the token.
- **The PR's code never sees the token.** Agent PRs come from this repo, so their code would get secrets in any job that has them. So:
  1. Job `build` (no secrets, `contents: read`, timeout 15 minutes, `runs-on: ubuntu-latest`, never `NEWS_RUNNER`): check out the PR head; `cd app && npm ci && npm run build`; upload `app/dist/` as artifact `preview-dist` (1-day retention).
  2. Job `deploy` (needs `build`; the two secrets on its deploy step; timeout 10 minutes): check out the PR's **base** SHA (`github.event.pull_request.base.sha`, so `pipeline/` is main's reviewed code, not the PR's); install `requirements-ci.txt`; no `cache:` or `cache-dependency-path:` on `setup-python` or `setup-node` and no `actions/cache` (a PR-scoped cache could be written by the PR's own code and restored beside the secrets); download `preview-dist` to `$RUNNER_TEMP/dist`; then:

         BRANCH="$(python -m pipeline.preview branch --pr "$PR_NUMBER")"
         python -m pipeline.preview sample-editions --now "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" \
             --out "$RUNNER_TEMP/editions"
         python -m pipeline.deploy --app-dist "$RUNNER_TEMP/dist" --editions "$RUNNER_TEMP/editions" \
             --out "$RUNNER_TEMP/site" --project "$PAGES_PROJECT" --branch "$BRANCH"

     `PR_NUMBER` is `github.event.pull_request.number`, passed through `env:` (never interpolated into the script). Never `--production`.
  3. Job `comment` (needs `deploy`; `pull-requests: write`; no Cloudflare secrets): writes the URL to the job summary and posts one PR comment, edited in place on later pushes (found by the marker `<!-- preview-link -->`), with the deployment URL, the branch alias (🆕 the deployment URL's host with its first label replaced by the branch, e.g. `https://pr-108.newspaper-6e7.pages.dev`; the project's subdomain can differ from its name), the head SHA, and the line "Sample news only; opens after 7:00 AM IST".
- **Preview branch name:** `pr-<number>` from `pipeline.preview.preview_branch`, only ever from the PR number (never the head ref, which a fork can name `main`). It always matches `^pr-[1-9][0-9]*$`, so it can't be `main`; and `pipeline.deploy` refuses `--branch main` without `--production` (exit 2), so there are two guards.
- **Sample edition:** made at deploy time by `python -m pipeline.preview sample-editions`: synthetic stories (headlines start `Sample:`, links on `example.com`), one `<date>.v1.json` per IST date for 7 days from the deploy's date, because the app shows only today's IST edition. Never the `data` branch, never fetched text, never a recorded reply.

### Where the checks live

- `pipeline/tests/test_preview.py`: unit tests of `pipeline/preview.py` (branch names, sample editions valid under `pipeline.deploy.check_edition`, CLI exits).
- `pipeline/tests/test_deploy_workflows.py`: the criterion "check", reading `.github/workflows/deploy-app.yml` and `preview.yml` as text (no YAML library is in the lockfile, and adding one is a dependency change): `deploy-app.yml`'s concurrency group is `pages-production` with `cancel-in-progress: false`, and equals `daily.yml`'s once that file exists (O2 builds it; a plain `if` on the file, no skip marker); `preview.yml` has no `--production`, no `--branch main`, takes `--branch` only from `pipeline.preview branch`, has no `pull_request_target`, carries the same-repo condition, runs only on PRs based on `main` (trigger `branches: [main]` and the deploy job's `base.ref == 'main'`), runs every job that checks out PR code on `ubuntu-latest`, and has no cache in the job that holds the secrets; `deploy-app.yml` has a secret-free `build` job (the `PAGES_PROJECT` check before npm, `npm ci`, `npm run build`, one `app/dist` upload) and a `deploy` job that needs it, downloads the same artifact to the `--app-dist` path, runs no npm/npx/yarn/pnpm, restores no npm cache or `actions/cache`, and holds the Cloudflare secrets on its single `python -m pipeline.deploy` step, with `pages-production` set once at the workflow level; in neither workflow does a job that runs npm hold a Cloudflare secret; neither names an Anthropic key. Not in `tests/acceptance/` or `ops/` (protected). These go red in step 1 and stay red until the workflow files land in step 3.
- The criterion "dry run" (an app PR gets a preview link) can only run after O4 merges, on a later PR that touches `app/`, with the project, variable and secrets in place. 🆕 It moved to O1b (#102) by the owner's card, 11 Dec (Locked line).

### Limits (go to `docs/known-limits.md` in step 3)

- GitHub keeps one running and one pending run per concurrency group; a newer pending run cancels the older pending one. If an app merge queues behind a running deploy while the 5:07 run is already pending, that run is cancelled; the 6:07 retry and the watchdog cover it.
- A preview opened before 7:00 AM IST shows "Next edition at 7 AM" (the app's rule); one older than 7 days shows "Delayed". Push again to refresh it.
- Preview URLs are public, as TDD §3 says; they hold only sample news. Old preview deployments stay in Cloudflare until deleted (deleting is G11).

## Dev runs (`dev-run.yml`), issue O5

🆕 Contract for the workflow (TDD §3 "Dev", §6, §7 step 2, §13). The workflow file itself is written in O5's step 3 under the owner's `approved-by-owner` label (`.github/` is protected, gates.md G4); its checks live in `tests/workflows/test_dev_run.py`. Started only by the owner (G10).

**Trigger:** `workflow_dispatch` only, from any branch (GitHub's "Use workflow from" picker is the branch input; the job checks out that ref). Never `push`, `pull_request`, `schedule` or `workflow_run`.

**Inputs:**

| Input | Type | Meaning |
| --- | --- | --- |
| `target` | choice `pipeline` (default), `eval`, `calibration`, `e4` or `dev-score` | `pipeline`: `python -m pipeline run` on today's live feeds with the test key. `eval`: 🆕 the E1a scoring eval, `python -m pipeline.eval score` with its defaults, into `dev/evals/<date>/<run id>/` ("Scoring eval (E1a)" below). `calibration`: the E3 judge calibration bundle ("Judge calibration (E3)" below). `e4`: the E4 model pick, `python -m pipeline.eval pick` ("Model pick (E4)" below). `dev-score`: the E1a scoring eval on the dev half, `python -m pipeline.eval score --split dev` ("Model pick (E4)" below). |
| `now` | string, optional | `--now` for the run, ISO time with offset; empty means the job's start time in IST. |

**Secrets:** only `secrets.ANTHROPIC_API_KEY_DEV` (the test key, workspace `newspaper-dev`) and `secrets.GITHUB_TOKEN`. No `environment:` (the live key's `production` environment is never named), no `secrets: inherit`, no `toJSON(secrets)`, no Cloudflare secret. `permissions:` exactly `contents: read` and `actions: read` (the second for listing and downloading earlier dev artifacts). Every checkout uses `persist-credentials: false`. How the test key reaches the meter is open (owner's card): the meter reads only the variable `ANTHROPIC_API_KEY`, but the guard fails any workflow other than `daily.yml` and `secrets-check.yml` whose text names `ANTHROPIC_API_KEY` (`ops/guard_cli.py`, `LIVE_KEY`), so `env: ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY_DEV }}` is refused. Recommended: the meter also accepts `ANTHROPIC_API_KEY_DEV` when `ANTHROPIC_API_KEY` is unset (both set → `MeterError`), and dev-run.yml sets only `ANTHROPIC_API_KEY_DEV`.

**Steps, in order:** check out the branch; 🆕 probe for the `data` branch (a `run:` step with `id: data`: `git ls-remote --exit-code --heads origin data`; git exit 0 writes the output `present=true`, exit 2 (no such head) writes `present=false`, any other exit fails the job, and no `continue-on-error`); check out the `data` branch read-only at `./data/` only `if: steps.data.outputs.present == 'true'`; install with `pip install --require-hashes -r requirements-ci.txt`; `python -m pipeline.devcost fetch --now <now> --out dev-costs/` (env `GITHUB_TOKEN`, `GITHUB_REPOSITORY`); run the target with `--out dev/runs/<date>/v1/ --feeds dev/feeds/ --editions dev/editions/` (a copy of `data/editions/`, so publish never writes into the `data` checkout; 🆕 empty when the branch is missing) `--month-costs dev-costs/`, plus 🆕 `--month-costs data/runs/` only when `present` is `true`, no `--health`; then the uploads below, each `if: always()`; then `summary.txt` to the step summary. 🆕 Every step that reads `data/` is gated on the probe's output, through its `if:` or by reading it through `env:` (`DATA_PRESENT`) and branching in shell, so a run before the `data` branch exists (it first arrives with P8b and O2) runs to the end and counts dev costs only. No `run:` script interpolates `${{ }}`: inputs, step outputs and other values reach it through `env:`. `timeout-minutes: 45`; `concurrency: group: dev-run, cancel-in-progress: false`, so dev runs never overlap and each sees the previous one's cost artifact.

**Artifacts:**

| Name | Holds | Retention |
| --- | --- | --- |
| `dev-cost-<run_attempt>` | `dev/runs/<date>/v1/cost.jsonl` (and an eval's `cost.jsonl`); uploaded even when the run fails, is cancelled or times out | 90 days (🆕 at least 62: runs are listed from 31 days before the month, so that a run re-run this month is counted, and an expired artifact fails the fetch) |
| `dev-run-<run_attempt>` | the run folder without `cost.jsonl`: `state/`, `score.jsonl`, `summary.jsonl`, `log.jsonl`, `edition.json`, `summary.txt`; for `eval`, its `eval/results/` file | 30 days |
| `dev-recordings-<run_attempt>` | recorded replies in the format of "Recorded replies" above, when the run wrote any (the recorder is R1's; `if-no-files-found: ignore`) | 30 days |

Never uploaded: fetched article text (`artifacts/`), `--dump-requests` output, the `dev-costs/` and `data/` folders. Artifacts in a public repo can be downloaded by any signed-in GitHub user.

**Never deploys:** no `python -m pipeline.deploy`, no `wrangler`, no Cloudflare secret or host, no `git push`, no write permission. The edition goes only into the `dev-run-<n>` artifact.

**Month cap:** month = the `data` branch's prod rows + earlier dev runs' `dev-cost-*` artifacts + this run's rows, by UTC month, against $15 (pipeline/devcost.py). 🆕 Before the `data` branch exists there are no prod rows to count, so the month is dev rows only. 🆕 `devcost fetch` lists dev runs created from 31 days before the first of the UTC month (`LOOKBACK`), so a run created last month and re-run this month is counted (GitHub allows a re-run up to 30 days after the run \[guess, see docs/known-limits.md]); rows outside the month still drop by their own `at`. The same `devcost fetch` step and `--month-costs dev-costs/` go into `daily.yml` (O2), with `actions: read`.

## Daily workflow (`daily.yml`), issue O2

🆕 Contract for `.github/workflows/daily.yml` (TDD §2, §6, §9, §10, §11, §13, §14; decisions.md: the `data` branch writer's option A and `python -m pipeline.deploy`, 10-11 Dec; issue O2, including the 11 Dec post-merge rollback check; 🆕 the off switch and branch creation, his card of 11 Dec). The workflow file is built in O2 and merges only under the owner's `approved-by-owner` label (`.github/` is protected, gates.md G4). New Python is `pipeline/daily.py` (its docstring is the unit contract). The workflow's checks live in `tests/workflows/test_daily.py`, which reads the file as text like `test_dev_run.py` and fails (never skips) while it is missing.

### Triggers

| Event | Value | Runs |
| --- | --- | --- |
| `schedule` | two entries, `cron: "7 5 * * *"` and `cron: "7 6 * * *"`, each with `timezone: Asia/Kolkata` | `build` and `publish`, only when the repo variable `DAILY_LIVE` is `true` (below); otherwise every job is skipped and the run is green |
| `workflow_dispatch` | input `mode`, choice `dry-run` (default), `run`, `rerun`; input `from`, choice `""` (default) or a stage name, used only with `rerun` | `dry-run`: the `dry-run` job only. `run` / `rerun`: `build` and `publish`, on `main` only |
| `pull_request` | `branches: [main]`, `paths: [".github/workflows/daily.yml", "pipeline/**", "config/**", "app/**", "requirements-ci.txt"]` | the `dry-run` job only |

Never `push`, `workflow_run`, `pull_request_target`, issue or comment events (TDD §9). No input reaches a `run:` script through `${{ }}`; inputs, outputs and variables go through `env:`.

**`DAILY_LIVE` switch.** `daily.yml` stays off for real editions until E4 passes (Locked 8 Dec), but a schedule is live the moment the file reaches `main`. So `build` and `publish` run only when `vars.DAILY_LIVE == 'true'`, a repo variable the owner sets after E4 (G5/G10; his click, not an agent's). Scheduled runs before that are skipped silently. A dispatch with `mode` `run` or `rerun` while it is not `true` fails in `publish`'s first step with `DAILY_LIVE is not true: daily.yml is off for real editions until E4 passes`, before anything else runs.

### Jobs

Top-level `permissions: contents: read`. Actions pinned to commit SHAs as in `dev-run.yml`; `setup-python` 3.12, `setup-node` 22; every checkout `persist-credentials: false`.

1. **`build`** (no secrets, no environment, timeout 15 minutes, `runs-on: ${{ vars.NEWS_RUNNER || 'ubuntu-latest' }}`; `if:` the same condition as `publish`). Fails first if `vars.PAGES_PROJECT` is empty (`PAGES_PROJECT is not set`), then checks out `main` at the run's SHA, `cd app && npm ci && npm run build`, uploads `app/dist` as artifact `app-dist` (1 day, `if-no-files-found: error`). Same reason as `deploy-app.yml`: npm never runs in a job that holds a secret.
2. **`publish`** (`needs: build`; `environment: production`; `timeout-minutes: 45`; `runs-on: ${{ vars.NEWS_RUNNER || 'ubuntu-latest' }}`; `permissions: contents: write, actions: read`; job-level `concurrency: group: pages-production, cancel-in-progress: false`). `if:` `github.ref == 'refs/heads/main' && ((github.event_name == 'schedule' && vars.DAILY_LIVE == 'true') || (github.event_name == 'workflow_dispatch' && inputs.mode != 'dry-run'))`. No npm, npx, yarn or pnpm command and no cache of any kind (it holds the live key and the Cloudflare token).
3. **`dry-run`** (no secrets, no environment, `contents: read`, timeout 30 minutes, always `runs-on: ubuntu-latest` because it runs PR code; `if: github.event_name == 'pull_request' || (github.event_name == 'workflow_dispatch' && inputs.mode == 'dry-run')`). **No `concurrency:` block**, so a PR push can never queue in `pages-production` and cancel a pending 5:07 run.

**Concurrency.** `pages-production` is set on `publish` only, the job that runs the pipeline and deploys, so two runs never overlap and a publish never races `deploy-app.yml` (TDD §6). It can't be workflow-level, because the dry-run job would then join the group. Every `concurrency:` block in the file is `pages-production` with `cancel-in-progress: false` (O4's `test_o4_check_deploy_app_group_matches_daily_when_daily_exists` checks this).

### `publish` steps, in order

1. **Gate.** Fail with the `DAILY_LIVE` message above if `vars.DAILY_LIVE` isn't `true` (reached only by a dispatch); fail with `PAGES_PROJECT is not set` if that is empty.
2. Check out `main` at the run's SHA.
3. **Probe the `data` branch** (`id: data`), as in `dev-run.yml`: `git ls-remote --exit-code --heads origin data`; exit 0 → `present=true`, exit 2 → `present=false`, any other exit fails the job.
4. **Create the `data` branch if it is missing** (only `if: steps.data.outputs.present == 'false'`; see "Creating the `data` branch" below; 🆕 option A, his card of 11 Dec). In a fresh folder `data/`: `git init -b data`, an empty root commit (`git commit --allow-empty -m "data: orphan root (issue O2)"`, author `github-actions[bot]`), push `HEAD:refs/heads/data` without `--force` using `GITHUB_TOKEN` (env on this step only). A push that loses a race (another run created it) fails the job; the next run finds the branch.
5. Check out `data` at `./data/` (`ref: data`, `fetch-depth: 0` so the writer can rebase, `persist-credentials: false`), when it was present; after step 4 the folder is already a clone. Set `user.name` `github-actions[bot]` and `user.email` `41898282+github-actions[bot]@users.noreply.github.com` in `data/`.
6. `setup-python` 3.12 (no `cache:`), `pip install --require-hashes -r requirements-ci.txt`; `setup-node` 22 (no `cache:`), for the wrangler that `pipeline.deploy` runs.
7. **Plan** (`id: plan`): `now` is the job's start in IST (`TZ=Asia/Kolkata date --iso-8601=seconds`); then
   `python -m pipeline.daily plan --now "$NOW" --data data --site "$SITE" [--rerun]` with `SITE=https://newspaper-6e7.pages.dev` (literal, Locked 11 Dec) and `--rerun` only when `inputs.mode == 'rerun'`. It prints `key=value` lines that go to `$GITHUB_OUTPUT`: `action` (`run` or `skip`), `date`, `out` and `reason` (rules in `pipeline/daily.py`; 🆕 `out` is empty on `skip`). **The 6:07 rule:** a run without `--rerun` (both schedules and a dispatched `run`) whose date's edition is live, meaning `<site>/editions/<date>.json` returns JSON with that `edition_date` (`pipeline.watchdog.edition_live`), gets `action=skip`, and every later step is skipped except the summary, which writes `skipped: edition <date> already live`. The job is green. A failed or slow live check counts as not live, so the run goes ahead; resume makes that cheap (no model call after publish).
8. **Download the app** artifact `app-dist` to `app/dist`.
9. **Dev costs** (`if: steps.plan.outputs.action == 'run'`): `python -m pipeline.devcost fetch --now "$NOW" --out dev-costs/` with env `GITHUB_TOKEN` and `GITHUB_REPOSITORY` (docs/known-limits.md, O5 note). A failure here fails the job before any model call: the month cap can't be checked without it.
10. **Run** (`id: run`, `if: steps.plan.outputs.action == 'run'`, step `timeout-minutes: 35`): env `ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}` on **this step only**;

        python -m pipeline run --now "$NOW" --out "$OUT" --feeds feeds/ --editions data/editions/ \
            --health data/runs/feed-health.json --month-costs dev-costs/ [--rerun [--from "$FROM"]]

    The script records the exit code in output `code` and always exits 0, so the steps below decide the job's result. Resume (TDD §6): `$OUT` is the newest existing `data/runs/<date>/v<n>/` (or `v1/` when none exists), so the 6:07 retry or a crashed run's retry continues in the same folder from the state the 5:07 run committed, paying only for calls not yet made. The run's own `<out>/../../` (`data/runs/`) gives the month's prod rows; `dev-costs/` the dev rows. The step's 35-minute limit leaves 10 of the job's 45 for the commit, the deploy and the uploads; a step that times out is a failed step, and the `if: always()` steps below still run.
11. **Upload the article text** (`if: always()`): `actions/upload-artifact`, name `full-text-${{ github.run_attempt }}`, path `artifacts/`, `retention-days: 3`, `if-no-files-found: ignore`. This is the only place fetched article text leaves the runner. Never into git, never into the step summary.
12. **Commit to the `data` branch** (`if: always()` and `data/` is a checkout of `data`, i.e. step 4 or 5 succeeded; `id: commit`): writes the token into `data/`'s git config as an `http.https://github.com/.extraheader` from env `GITHUB_TOKEN` (this step only, so the token is never on disk while the model runs), then

        python -m pipeline.datawriter --data data --artifacts artifacts \
            --message "run <date> <out> (<event>, run <run_id>/<attempt>)"

    It commits state, `score.jsonl`, `summary.jsonl`, `log.jsonl`, `cost.jsonl`, `edition.json`, `summary.txt`, `runs/feed-health.json` and the edition file, whatever the run's result (failed, cancelled, timed out), so no spend goes unrecorded (TDD §6). Exit 0 continues. Exit 4 with cost salvage (only `cost.jsonl` pushed) and every other non-zero exit fail the job **after** the steps below that are `if: always()`; the deploy is skipped when this step failed.
13. **Deploy** (`if: steps.run.outputs.code` is `0`, `5`, `6` or 🆕 `7` (published) `&& steps.commit.outcome == 'success'`): the only step with `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` (repo secrets, step `env:` only);

        python -m pipeline.deploy --app-dist app/dist --editions data/editions \
            --out "$RUNNER_TEMP/site" --project "$PAGES_PROJECT" --branch main --production

    Commit before deploy, as TDD §10 says: a failed deploy leaves the edition committed, and the next run (6:07 or a dispatched `run`) resumes after publish with no model call and only redeploys. Never `--allow-no-editions`.
14. **Summary** (`if: always()`): `summary.txt` of the run (or the skip line, or `no summary.txt`) and the deploy URL to `$GITHUB_STEP_SUMMARY`; this is the page GitHub's failure email links to (TDD §11).
15. **Result** (`if: always()`): exits with the run's code when it is non-zero (1 to 7, so thin, source-down, cost-cap and 🆕 cost-cap-published alerts email the owner after the edition is live), else fails if the commit or deploy step failed, else 0.

### `dry-run` steps

The same sequence on recorded replies, with no key, no network beyond package installs, no deploy and no push to this repo:

1. Check out the PR head (or the dispatched ref); `setup-python` 3.12 and `setup-node` 22 (caches allowed: no secrets here); `pip install --require-hashes -r requirements-ci.txt`; `cd app && npm ci && npm run build`.
2. `python -m pipeline.daily dry-run-fixtures --out "$RUNNER_TEMP/dry"`: writes a synthetic day from `pipeline/daily.py` (made-up words on `news.example.test`, like the acceptance fixtures; never fetched text): `sources.yaml`, `feeds/`, `replies/` (cluster, score, summarise in the "Recorded replies" format), `pages/`, `editions/` (yesterday's edition) and the fixed clock `DRY_RUN_NOW` (`2026-12-11T05:07:00+05:30`) in `now.txt`.
3. `python -m pipeline.daily dry-run-data --out "$RUNNER_TEMP/dry"`: a local bare repo `origin.git` with an orphan `data` branch (empty root commit) and a clone at `data/` whose `origin` is that bare repo, with yesterday's edition committed. Stands in for the real `data` branch; nothing reaches GitHub.
4. Plan, as `publish` step 7, with `--site file://<dry>/site/` (empty, so not live); 🆕 the step fails unless the plan says `action=run`.
5. Run, as step 10, with `--replies`, `--pages`, `--sources` from the fixtures, `--editions <dry>/data/editions/`, `--health <dry>/data/runs/feed-health.json`, no `--month-costs`, and no `ANTHROPIC_API_KEY` in its environment.
6. Upload the (synthetic) `artifacts/` as `dry-run-full-text-${{ github.run_attempt }}`, 1 day, `if: always()`.
7. `python -m pipeline.datawriter --data <dry>/data --artifacts artifacts --message ...` (`if: always()`), pushing to the local bare repo.
8. `python -m pipeline.deploy ... --branch main --production --dry-run`: builds the site, uploads nothing 🆕 Its `if:` takes the same published codes as `publish`'s deploy (`0`, `5`, `6`, `7`).
9. Summary and result as `publish` steps 14 and 15. The job passes only when the run exits 0, the writer exits 0 and the site holds `editions/<date>.json`.

### Creating the `data` branch (🆕 option A, owner's card, 11 Dec)

The writer exits 5 on an empty remote (docs/known-limits.md), and `deploy-app.yml` and `dev-run.yml` treat a missing branch as "nothing yet". Agents push only to `claude/` branches, so an agent can't create it. Two ways:

- **A (🆕 chosen, 11 Dec): `publish` creates it** on its first run (step 4): one empty orphan root commit pushed with the job's `GITHUB_TOKEN`, never forced, only from `main` in the `production` environment. No extra owner step; his label on the workflow approves it.
- **B (not chosen): he creates it once by hand** before the first run (`git switch --orphan data && git commit --allow-empty -m "data: orphan root" && git push origin data`), and step 4 is replaced by a failure: `no data branch: create it first (pipeline/README.md, Daily workflow)`.

Either way, if a ruleset or branch protection covers `data`, `GITHUB_TOKEN` (`github-actions[bot]`) needs push rights to it, without force-push or deletion. Unverified (agents can't read rulesets).

### Secrets and hosts

- `ANTHROPIC_API_KEY` (the `production` environment's secret, main only): the run step only. `daily.yml` is the only workflow besides `secrets-check.yml` allowed to name it (`ops/guard_cli.py`, `MAY_NAME_LIVE_KEY`). The `dry-run` job names no secret and no environment, so a PR that edits it into the dry-run job still can't read the key (environment limited to `main`).
- `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`: the deploy step only.
- `GITHUB_TOKEN`: the devcost step (`actions: read`), the branch-creation step and the commit step (`contents: write`).
- No new secret, variable or host except **`DAILY_LIVE`** (a repo variable, his to set, G5). Hosts are TDD §13's: feeds and article pages, `api.anthropic.com`, `api.cloudflare.com`, `github.com`, `api.github.com` and GitHub's artifact storage (devcost), `registry.npmjs.org` (wrangler), package indexes, and `newspaper-6e7.pages.dev` for the live check (the site's own host; the watchdog reads it too).

### Where the checks live

- `pipeline/tests/test_daily.py`: unit tests of `pipeline/daily.py` (plan rules, fixtures valid for `pipeline run --replies`).
- `tests/workflows/test_daily.py`: the criterion checks, reading the file as text: both crons with `timezone: Asia/Kolkata`; `environment: production` on `publish` only; `timeout-minutes: 45` on `publish`; the plan step's skip gating every step after it; the commit step `if: always()` and calling `pipeline.datawriter`; `artifacts/` uploaded only with `retention-days: 3` and never committed; every `concurrency:` block `pages-production`, false; the dry-run job has no secret, no environment, no deploy without `--dry-run`, no `git push`, and runs the same `python -m` commands in the same order as `publish`; `ANTHROPIC_API_KEY` only on the run step; Cloudflare secrets only on the deploy step; no npm in `publish`; the guard's `LIVE_KEY` check passes.
- Post-merge (his): one dispatch with `mode: dry-run` on `main` completes; after the first two production deploys, the dashboard rollback (Workers & Pages → `newspaper` → Deployments → Rollback to this deployment) restores the earlier deploy, and the result goes in `docs/known-limits.md`.

### Limits (🆕 now in `docs/known-limits.md`, O2 section)

- **The `timezone:` key is unproven in this repo.** TDD §6 and §14 record it as verified from GitHub's docs (4 Dec); no workflow here uses it yet, and the docs couldn't be re-read on 11 Dec. An unknown key makes GitHub reject the file, which shows on the PR's own run of `daily.yml`. Fallback if it fails: UTC crons `37 23 * * *` and `37 0 * * *` (05:07 and 06:07 IST; IST has no daylight saving).
- **An app merge during a run can deploy an older app.** `build` runs before `publish` takes the group, so if `deploy-app.yml` deploys a newer app while `publish` waits, the daily deploy ships the app from the run's SHA until the next app merge or the next morning. Rare (merges happen after the 7 AM digest).
- **The 6:07 retry fetches the article pages again.** The 5:07 run's `full_text.json` is in its own artifact, not on the next runner; pages may have changed, and the writer's verbatim check uses the new text.
- **The article-text artifact is public for 3 days.** Artifacts in a public repo can be downloaded by any signed-in GitHub user (TDD §6 accepted this).
- **A newer pending run cancels an older pending one** in `pages-production` (already noted for O4).

## Watchdog workflow (`watchdog.yml`), issue O3 🆕

🆕 Step-0 contract for `.github/workflows/watchdog.yml` (TDD §6 workflow table, §11 "Run missing" and the blind spot, §14 schedule limits; decisions.md: run-missing check at 6:11 (8 Dec), the watchdog runs on GitHub-hosted runners (8 Dec), the watchdog's logic lives in `pipeline/watchdog.py` with `ops/watchdog.py` as its entry point (10 Dec), the live site `https://newspaper-6e7.pages.dev` (11 Dec), the `DAILY_LIVE` switch (11 Dec)). The workflow file is written in O3's step 3 and merges only under the owner's `approved-by-owner` label (`.github/` is protected, gates.md G4). No Python changes: the script is P9's `python -m ops.watchdog` ("Watchdog" above), and every decision about "missing" is made there. The workflow only gives it a clock, a `data` checkout and the site, and turns its exit code into the run's result, so a failure emails the owner (TDD §11; who receives it is fixed by his disable/re-enable at go-live, G10).

### Triggers

| Event | Value | Runs |
| --- | --- | --- |
| `schedule` | two entries, `cron: "11 6 * * *"` and `cron: "11 7 * * *"`, each with `timezone: Asia/Kolkata` | `watch`, 🆕 only when the repo variable `DAILY_LIVE` is `true` (below); otherwise every job is skipped and the run is green |
| `workflow_dispatch` | 🆕 no inputs | `watch`, on `main` only, whatever `DAILY_LIVE` says (his click, G10: lets him see a real check, and a failure, on demand) |
| `pull_request` | `branches: [main]`, `paths: [".github/workflows/watchdog.yml", "ops/watchdog.py", "pipeline/watchdog.py", "pipeline/fetch.py", "requirements-ci.txt"]` | `simulate` only |

Never `push`, `workflow_run`, `workflow_call`, `repository_dispatch`, `pull_request_target`, issue or comment events (TDD §9). No `${{ }}` inside a `run:` script; values reach scripts through `env:`.

🆕 **Reading: the watchdog follows `daily.yml`'s off switch.** A schedule is live as soon as the file reaches `main`, but until he sets `DAILY_LIVE` (after E4) there is no `data` branch and no edition, so an ungated watchdog would fail twice a day for weeks and teach the inbox to ignore it. So `watch` runs on a schedule only when `vars.DAILY_LIVE == 'true'`, the same variable (no new one). The cost: if `DAILY_LIVE` is never set, the watchdog never checks anything, so it can't warn that the switch was forgotten. Once it is set, a `daily.yml` that never runs is still caught, because the gate is the variable, not `daily.yml` having run. His card, 11 Dec, chose this gate (Locked line).

### Jobs

Top-level `permissions: contents: read`, and no job raises it. No `secrets.` anywhere in the file (not even `GITHUB_TOKEN`: checkout uses its default token, read-only), no `environment:`, no `concurrency:` block (the watchdog never joins `pages-production`, so it can never queue behind or cancel a publish). Actions pinned to the same commit SHAs as `daily.yml` (`checkout` v4.3.0 with `persist-credentials: false` on every checkout, `setup-python` v5.6.0 with 3.12). Both jobs `runs-on: ubuntu-latest`, literally, never `vars.NEWS_RUNNER`: 🆕 the watchdog must stay on hosted runners even if `NEWS_RUNNER` later moves the daily job to the Mac (Locked 8 Dec), so a dead Mac still sends an email.

1. **`watch`** (`timeout-minutes: 5`; `if: github.ref == 'refs/heads/main' && ((github.event_name == 'schedule' && vars.DAILY_LIVE == 'true') || github.event_name == 'workflow_dispatch')`):
   1. Check out `main` at the run's SHA.
   2. **Probe the `data` branch** (`id: data`), as in `daily.yml` step 3: `git ls-remote --exit-code --heads origin data`; exit 0 → output `present=true`, exit 2 → `present=false`, any other exit fails the job (a failed probe is a failed run, which also emails).
   3. Check out `data` at `./data/` (`ref: data`, `fetch-depth: 1`, `persist-credentials: false`) only `if: steps.data.outputs.present == 'true'`. Read only: no git identity, no push, no token in its config.
   4. `setup-python` 3.12 with no `cache:` (a restored cache is state this job did not build; the job decides an alert), then `pip install --require-hashes -r requirements-ci.txt` (the script imports `pipeline.fetch`; docs/known-limits.md, P9 note).
   5. **Check** (`id: check`), the only step that runs the script:

          NOW=$(TZ=Asia/Kolkata date --iso-8601=seconds)
          code=0
          python -m ops.watchdog --now "$NOW" --data "$DATA" --site "$SITE" > "$RUNNER_TEMP/watchdog.out" || code=$?

      with env `SITE: https://newspaper-6e7.pages.dev` (literal, Locked 11 Dec) and `DATA` = `data` when present is `true`, else 🆕 an empty folder `$RUNNER_TEMP/no-data` that the step creates (a missing `data` branch means no run started, so the script says `missing-run`; the workflow never decides that itself). `NOW` is the job's own start time, not the cron's nominal time, so a check that GitHub starts late judges the morning as it is when it actually runs (a 06:11 check started after 07:11 also checks the edition, as the script's rules say). The step writes the script's one line and its exit code to outputs `line` and `code` and exits 0.
   6. **Summary** (`if: always()`): `watchdog: <line>` (or `watchdog: no result (the check did not run)`) to `$GITHUB_STEP_SUMMARY`, the page the failure email links to.
   7. **Result** (`if: always()`): exits with the script's code (0 → green; 1 → red, `::error::<line>`, so GitHub emails); a missing code (the check step never ran) or any other code (2, usage error) fails too. No other logic: the workflow never reads `runs/`, never fetches the edition, never compares dates or times.

2. **`simulate`** (the PR check; `if: github.event_name == 'pull_request'`; `timeout-minutes: 10`; PR code runs here, so: hosted runner, read-only token, no secret, no environment, no network beyond the package install). Runs the same script, through the same command line as `watch` step 5, against a simulated day on the fixed clock date `2026-12-11` with `file://` sites (CI has no network for the site; TDD §11 "the watchdog has its own test, a simulated missing run"):
   1. Check out the PR head; `setup-python` 3.12 (`cache: pip` allowed here: no secrets); `pip install --require-hashes -r requirements-ci.txt`.
   2. **Make the simulated day** (shell `mkdir` and one `printf` only, under `$RUNNER_TEMP/sim`): `empty/` (no `runs/`: the missing day), `started/runs/2026-12-11/v1/`, `no-site/` (no `editions/`), and `site/editions/2026-12-11.json` holding `{"edition_date": "2026-12-11"}`.
   3. **Three cases**, each its own step that runs `python -m ops.watchdog --now "$NOW" --data "$DATA" --site "$SITE"`, records the exit code (never stops on it) and then compares both the code and the whole stdout to the expected values, failing the step with `::error::case <name>: expected <code> "<line>", got <code> "<line>"` on any difference:

      | Case | `NOW` | `DATA` | `SITE` | Expected exit | Expected stdout (exactly, one line) |
      | --- | --- | --- | --- | --- | --- |
      | `missing-day` (the criterion) | `2026-12-11T06:11:00+05:30` | `sim/empty` | `file://<sim>/no-site/` | 1 | `missing-run 2026-12-11` |
      | `missing-edition` | `2026-12-11T07:11:00+05:30` | `sim/started` | `file://<sim>/no-site/` | 1 | `missing-edition 2026-12-11` |
      | `ok` | `2026-12-11T07:11:00+05:30` | `sim/started` | `file://<sim>/site/` | 0 | `ok 2026-12-11` |

      🆕 Reading of "fails as expected": the script fails (exit 1 with the right line) and the `simulate` job passes because it did; the job goes red if the script passes, fails with another code, or prints anything else. The two extra cases are there so a script that always fails, or never reads the site, can't pass the check.
   4. **Summary** (`if: always()`): one line per case, `<case>: <got code> <got line>`, to `$GITHUB_STEP_SUMMARY`.

### Inputs and outputs

- **Reads:** the repo at `main` (`watch`) or the PR head (`simulate`); the `data` branch, read only (`watch`); `https://newspaper-6e7.pages.dev/editions/<date>.json`, one GET from 07:11 and only once a run folder exists (the script's rule).
- **Writes:** nothing outside the runner: no commit, no push, no artifact, no deploy, no comment, no status. Its only outputs are the run's result (which is the email) and the step summary.
- **Secrets and hosts:** none new. No secret is named. Hosts are already approved (TDD §13): `github.com` (checkout and probe), package indexes, `newspaper-6e7.pages.dev`. Never calls a paid API.
- **Minutes:** about 1 to 2 a run on a hosted runner, free in a public repo (TDD §15 estimated about 60 a month).

### Where the checks live

- `tests/workflows/test_watchdog.py` (new; reads the file as text with the same small indentation reader as `tests/workflows/test_daily.py`, and FAILS, never skips, with `watchdog.yml does not exist yet` until step 3):
  - the criterion "check": exactly two `schedule` entries, `11 6 * * *` and `11 7 * * *`, each with `timezone: Asia/Kolkata`; triggers exactly `schedule`, `workflow_dispatch` (no inputs) and `pull_request` with the branches and paths above, none of the never-events;
  - "no secrets": the text has no `secrets.` and no `environment:`, the guard's `LIVE_KEY` pattern (`ops.guard_cli`) doesn't match, top-level `permissions` is exactly `contents: read` and no job sets `permissions:`; every checkout has `persist-credentials: false`; every `uses:` is pinned to a 40-hex SHA; no `concurrency:`; both jobs `runs-on: ubuntu-latest`; no `${{ }}` inside any `run:`;
  - "logic only in the script": the only Python the file runs is `pip install` and `python -m ops.watchdog`; no `python -c`, heredoc, `curl`, `wget`, `jq` or `date` comparison anywhere; the `watch` check step and every `simulate` case use the identical command line `python -m ops.watchdog --now "$NOW" --data "$DATA" --site "$SITE"`; `SITE` in `watch` is the literal `https://newspaper-6e7.pages.dev`; the result step exits with the script's code;
  - `if:` conditions evaluated, not pattern-matched (the evaluator from `test_daily.py`, imported or copied): `watch` runs for schedule with `DAILY_LIVE` `true` on `main`, and for a dispatch on `main`; is skipped for a schedule with `DAILY_LIVE` unset or `false`, for a pull request, and off `main`; `simulate` runs only for a pull request; the `data` checkout only when the probe says `present=true`;
  - the PR check, run locally: the `simulate` steps' `run:` scripts executed under bash in a temp folder with the real `ops.watchdog` (install step skipped, `$RUNNER_TEMP`, `$GITHUB_OUTPUT`, `$GITHUB_STEP_SUMMARY` set to temp files) pass, and the three expected tuples are the ones in the table; with `python` stubbed to print `ok 2026-12-11` and exit 0 (and, separately, to exit 1 with `missing-run 2026-12-11` for every case) the case steps fail; the `watch` probe, check and result steps run under bash with `git` stubbed (exit 0, exit 2, exit 128) and the real script give `missing-run` and exit 1 when the branch is missing.
- `pipeline/tests/test_watchdog_unit.py` and the acceptance `tests/acceptance/pipeline/test_alerts.py` (P9) stay as they are; O3 changes no Python.
- The criterion "CI (on the PR)" is the `simulate` job's own run on O3's PR (the file adds itself to its `paths`). It is not in `ops/expected-checks.txt` (protected, and a path-filtered workflow there would block every PR that doesn't touch those paths); `ci.yml` still runs the unit and acceptance tests on every PR.
- Post-merge (his, G10, on the go-live checklist, L1): disable and re-enable `watchdog.yml` in the Actions tab so its emails reach him, as for `daily.yml`.

### Limits (go to `docs/known-limits.md` in step 3)

- **Missing-run false alarm while a run is still going** (P9 note, revisited here and kept): the run folder lands on `data` at the run's end, so a 5:07 run that GitHub starts late and is still working at 06:11 (or a 6:07 retry when the 5:07 never ran) raises `missing-run`. Closing it needs the Actions API (an in-progress `daily.yml` run), which means a token in the workflow and logic outside the script; not done, by the criterion "no secrets; logic only in the script".
- **A late 06:11 start can merge the two checks.** If GitHub starts the 06:11 check after 07:11 it also checks the edition, and the 07:11 check may then send a second email for the same problem.
- **The `timezone:` key** was accepted by GitHub for `daily.yml` (run 48742883985, docs/known-limits.md); if it were ever rejected, the fallback is UTC crons `41 0 * * *` and `41 1 * * *` (06:11 and 07:11 IST).
- **Gated on `DAILY_LIVE`** (reading above): while it is not `true`, no scheduled check runs, by design.
- **Scheduler stall and the 60-day pause** stay as in the harness notes: the watchdog is a schedule too.

## Morning check (issue O8) 🆕

Runs at 06:57 IST, started by the Cloudflare Worker (`scheduler/README.md`), because GitHub starts its own schedules hours late. `watchdog.yml` is unchanged and stays as the late backup.

### `python -m pipeline.morning --now <ts> --data <dir> --site <base-url> --gaps <file>`

- `--now`, `--data`, `--site` as for the watchdog (a timestamp without an offset, or a site that is not `https://` or `file://`, is a usage error, exit 2). "Today" is the IST date of `--now`.
- `--gaps`: a text file with one `YYYY-MM-DD` a line; blank lines and `#` comments are ignored; any other line is an error (exit 2). In the repo: `config/known-gaps.txt`.
- **Edition:** live means what the watchdog means by it (`<site>/editions/<today>.json` is JSON whose `edition_date` is today). It is checked at any clock time and whether or not a run folder exists.
- **Data:** for every date from `FIRST_EDITION` (2026-12-19) to yesterday that is not in `--gaps`, `<data>/editions/<date>.v<n>.json` (n >= 1) and a folder `<data>/runs/<date>/v<n>/` must both exist (their version numbers are not compared). A date missing either is lost. Today is never judged here.
- **Output:** exactly one line on stdout. `ok <today>` (exit 0); else exit 1 with the problems joined by `"; "`, edition first: `edition-not-live <today>`, `data-lost <date>, <date>` (ascending).

### `node app/scripts/live-check.mjs <base-url>`

Opens the app in Playwright WebKit with an iPhone profile, zone Asia/Kolkata, and the page clock set to 07:01 IST today (the app shows no card before 07:00). A try passes when `[data-testid="card"]` is visible with a non-empty `[data-testid="card-headline"]` within 15 s. Each try uses a fresh browser context. Two tries at most: exit 0 and `app-opens` on the first pass, exit 1 and `app-wont-open: <reason>` after two failures. `PW_BROWSER=chromium` uses Chromium, from `PW_CHROMIUM_PATH` when set. The result line goes to stdout, the tries to stderr. No base URL is a usage error, exit 2.

### `.github/workflows/morning.yml`

- **Trigger:** `workflow_dispatch` only, no inputs. Top-level `permissions: contents: read`; no `environment:`, no `concurrency:`; `ubuntu-latest`; actions pinned to the SHAs `watchdog.yml` and `daily.yml` use; `persist-credentials: false`; no `${{ }}` inside a `run:`.
- **`check`** (main only, and only when `vars.DAILY_LIVE == 'true'`; 5 minutes): probes and checks out `data` as `watchdog.yml` does (a missing branch is an empty folder), runs `pipeline.morning`, writes `line` and `code` to the job outputs and the summary, and fails when the code is not 0. No secret. Job output `live` is `true` when there is a line and it holds no `edition-not-live`; with no line it is `false`.
- **`browser`** (`needs: check`; runs when `check` ran, whatever its result, and `live` is `true`; 10 minutes): `npm ci` in `app/`, installs WebKit, runs `live-check.mjs` against `https://newspaper-6e7.pages.dev`. No secret.
- **`ping`** (`needs: [check, browser]`, `if: always()` on main; 5 minutes): one `curl` step with `HEALTHCHECK_URL` in its `env:`, up to 3 tries, response and URL never printed. No checkout, no npm, no Python. It runs when `check` failed and when `DAILY_LIVE` is off, because the ping means "the morning check ran", not "the edition is fine". An unset secret prints a `::warning::` and passes; three failed tries fail the job.

### `digest.yml` and `ops/digest_cli.py`

`digest.yml` gains `workflow_dispatch` with no inputs and keeps its late schedule as a backup. Before building, `digest_cli.main()` lists the digest issue's comments since 00:00 IST today (`issues/<n>/comments?since=<UTC ISO time>`); if one was created today (IST) by `github-actions[bot]`, it posts nothing, prints `Digest already posted today; nothing posted.` and returns 0. If the comments can't be read it posts anyway: a second digest is better than none.

## Scoring eval (E1a) 🆕

🆕 Issue E1a (TDD §12 "Model evals"; docs/decisions.md 11 Dec: the holdout is 61 of the 122 labels, only ids in `pipeline/eval/heldout/split.json`, `labels.jsonl` whole; and his card of 11 Dec: he tags the excluded ids, every bar holds on every rep, the held-out half is the gate). Modules, each docstring the unit contract: `pipeline/eval/scoring.py` (the runner, metrics, result file, exit codes), `pipeline/eval/pages.py` (blurbs fetched at run time), `pipeline/eval/bars.py` (the bars file), `pipeline/eval/__main__.py` (the CLI). Eval kind: code only. CI runs it only offline, on synthetic labels with recorded replies; the live eval runs only through `dev-run.yml` with the test key, started by the owner (G10).

### CLI

```
python -m pipeline.eval score --now <ts> --out <dir> [--split heldout|dev] [--model <id>] [--prompt <version>]
    [--labels <file>] [--manifest <file>] [--bars <file>] [--excluded-ids <file>] [--results <dir>]
    [--artifacts <dir>] [--sources <file>] [--replies <dir>] [--pages <dir>] [--month-costs <dir>]... [--dump-requests <dir>]
```

| Flag | Meaning |
| --- | --- |
| `--now <ts>` | ISO time with offset. Names the result file (its UTC minute) and is each item's `published_at`. |
| `--out <dir>` | Eval folder: `rep-1/`, `rep-2/`, `rep-3/` (each a score stage's `score.jsonl` and `log.jsonl`; resumed on a restart) and one `cost.jsonl` for the whole eval (the $1 run cap covers all 3 reps). Month cap: `<out>/../../` plus each `--month-costs`, as O5. In dev-run: `dev/evals/<date>/<run id>/`, so `dev/**/cost.jsonl` is uploaded as `dev-cost-<n>`. |
| `--split` | `heldout` (default) or `dev`. See "Which split" below. |
| `--model`, `--prompt` | Default `pipeline.llm.MODEL` and `pipeline.score.PROMPT_VERSION`; E4 passes Haiku 5.5 and Sonnet 5.5. |
| `--labels`, `--manifest` | Default `config/testset/labels.jsonl` and `pipeline/eval/heldout/split.json`, read through `pipeline.eval.split` (`halves`). Tests pass synthetic ones. |
| `--bars` | Default `pipeline/eval/bars.yaml` (protected; draft below). |
| `--excluded-ids` | Default `config/testset/excluded_ids.json` (protected, the owner's): `{"version": 1, "ids": [...]}`, the `out` labels about an excluded topic. Without it the excluded-leaks bar is "not measurable", which fails. |
| `--results <dir>` | Default `eval/results/`. One file per eval, never overwritten. |
| `--artifacts <dir>` | The blurb cache (`pages.jsonl`). Default `artifacts/eval/<name of --out>/`. Refused (exit 3) inside `--out` or `--results`, or inside the working directory but outside `artifacts/` (git-ignored; dev-run never uploads it). |
| `--sources <file>` | Allowed article hosts (`pipeline.assemble.allowed_hosts`): a label link on any other host is never requested. |
| `--replies <dir>` | Offline: `<replies>/rep-<k>/score-<n>.json` (the "Recorded replies" format; batches of 15 by cluster id). A missing file is an error (exit 1), never a live call. With it, no page is fetched: pages come only from `--pages`, which it then needs (without it, exit 3). |
| `--pages <dir>` | Offline pages, `<label id>.html`. No file means the label is missing (`no_page_file`). |
| `--month-costs`, `--dump-requests` | As for `python -m pipeline run`; requests are dumped per rep, `<dir>/rep-<k>/score-<n>.json`. |

Exit codes: 0 every scoring bar passes; 8 result written, a bar fails; 2 cost cap (no result); 3 bad input, nothing requested (labels, manifest, bars, excluded ids or sources file broken; a `--now` without an offset; a model with no price; a prompt version with no file; a result file that already exists; a refused artifacts folder; `--replies` without `--pages`); 1 anything else (a missing recorded reply included). One stdout line: `pass <path>`, `fail <path>: <bar keys>` or `error: ...`.

### What it does

1. Picks the split's rows (`split.halves`), checks the folders, loads the bars and the excluded ids.
2. **Blurbs** (`pages.py`): the score stage sees each item's title and first 200 characters of its RSS description; the labels hold only titles and links, so each label's page is fetched once (host check, robots.txt, one GET, no retry, 10 s) and a blurb taken from its `og:description`/`description` meta tag, else the start of its extracted text. Cached in `<artifacts>/pages.jsonl` and reused by every rep and any restart. **A label whose URL no longer resolves** (gone, forbidden, network error, robots, redirected away to another host or the home page, no text, host not allowed) is **missing**: excluded from every metric, listed in the result by id and reason, and counted; the bars are computed on the rest. Fetched text and raw HTML are never written under `--out`, into the result, a log line or a log message.
3. **Three reps**: each the production `pipeline.score.run` on one single-item cluster per label, into `<out>/rep-<k>/`, with one `cost.jsonl` (and so one $1 run cap) for the whole eval. `score.run`, `score_batch` and `build_request` take optional `model`/`prompt_version` keyword arguments; their defaults are the daily run's (`llm.MODEL`, ~~`score_v1`~~ 🆕 `score.PROMPT_VERSION`, `score_v2`, (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun")), so the daily run is unchanged.
4. **Decisions**: in = score ≥ `selection.THRESHOLD` (~~6~~ 🆕 2, Kirushanth's card, 18 Dec, "Filter low, rank for the 20") and not excluded; a dropped (refused) story is out. Labels `must`/`in` are in, `out` is out. No caps or floor (stories are judged one by one).
5. **Metrics** per rep: agreement, must-include recall, excluded leaks; and the flip rate across the 3 reps (a story flips if its decision differs between any two reps).
6. **Bars**: every scoring bar must hold on every rep (checked on the worst rep; his card, 11 Dec). Excluded leaks count the `out` labels named in `config/testset/excluded_ids.json` that a rep let in; until he supplies that file the bar is `not_measurable` and the eval fails. The summary and judge bars are recorded as `not_in_this_eval` (E1b, E3).
7. **Result** in `eval/results/score-<split>-<model>-<prompt>-<YYYYMMDDTHHMMZ>.json`: model, prompt version, split, `gate` (true only for `heldout`), `pass`, every bar with its value and exact counts, missing labels by id and reason, the input files' SHA-256, the git SHA, and the cost (sum of `<out>/cost.jsonl`: dollars, calls, tokens, estimated calls). Ids, counts and numbers only. Per-story decisions are written only for `dev`.

### Which split runs by default

`heldout`. The bars are defined on the held-out half (TDD §12: "half are held out"; consistency: "each held-out story scored 3 times"), E4's criterion 22 is "meets every scoring bar on the held-out set", and only a held-out result can be the passing eval a prompt or model PR links (G6). `--split dev` is for prompt work: same metrics and bar checks, `gate: false`, and per-story detail. A dev result's `pass: true` (exit 0) only says its bars held on the dev half: it is never a passing eval, because `gate` is false. A split with no scored must-include label (none in it, or all missing) makes that bar `not_measurable`, which fails, on either split. A held-out result never lists which stories were wrong, so prompt work can't tune on that half. The held-out half is the gate (his card, 11 Dec). Only 4 must-include labels are held out, so that bar is all-or-nothing (docs/known-limits.md).

### `pipeline/eval/bars.yaml` (protected; written by E1a under `approved-by-owner`)

Exactly the bars in issue E1a (TDD §12, approved 7 Dec); the file is byte-for-byte this block (a test checks it). 🆕 `judged_summaries` is 36, no longer 60 (Kirushanth's card, 11 Dec, "Match production, judge at least 36"); E4's builder changes the file under that PR's `approved-by-owner` label. 🆕 `minor_issues_max` is no longer a bar and is gone from the file (Kirushanth's card, 13 Dec, "Judge gates major issues only"): the judge gates major issues only, and minor issues are counted and reported in the summaries result (`metrics.minor_issues`, `by_kind`) but never fail it. `bars.KEYS["summaries"]` is `("unsupported_numbers_max", "invented_facts_max", "judged_summaries")`, so a bars file that still holds `minor_issues_max` is refused as an unknown key (`BarsError` naming the key; exit 3 from every eval command), never silently ignored. E4's builder makes this change too, under the same label. 🆕 `agreement_min_pct` is 80, no longer 85, and `baseline_margin_min_pct: 0` is a new scoring bar (Kirushanth's card, 18 Dec, "Filter low, rank for the 20"; E4, "Filter low, rank for the 20"); E4's builder makes this change under the same label. Whole numbers only, so every check is exact; format in `pipeline/eval/bars.py`.

```yaml
# Eval bars (TDD section 12, approved 7 Dec 2026; issue E1a).
# Protected (docs/gates.md G4): changed only with Kirushanth's approved-by-owner label.
version: 1
scoring:
  agreement_min_pct: 80        # agreement with his in/out labels, at least 80% (his card, 18 Dec)
  must_include_min_pct: 90     # his must-include stories included, at least 90%
  excluded_leaks_max: 0        # excluded topics (celebrity, crime, astrology) let through
  flips_max_pct: 5             # in/out flips across 3 reps, at most 5% of stories
  baseline_margin_min_pct: 0   # agreement minus keep-all agreement, at least 0 points on every rep (his card, 18 Dec)
summaries:
  unsupported_numbers_max: 0   # code check: numbers in a summary not in its source
  invented_facts_max: 0        # judge: major issues; minor ones are reported, never a bar (his card, 13 Dec)
  judged_summaries: 36         # how many summaries the judge bar above is counted over
judge:
  agree_min: 18                # judge trusted only if it agrees with him on major issues on at least 18
  calibration_grades: 20       # of 20 graded summaries
```

### `dev-run.yml` (protected)

The `eval` target runs `python -m pipeline.eval score --now "$NOW" --out "dev/evals/<date>/${GITHUB_RUN_ID}/" --month-costs dev-costs/` (plus `--month-costs data/runs/` when the `data` branch exists), after the devcost fetch. Its `cost.jsonl` goes up in `dev-cost-<n>` (`dev/**/cost.jsonl`) and its result file in `dev-run-<n>` (`eval/results/`); the reps' `score.jsonl`/`log.jsonl` stay in the job (they name each held-out story's decision) and `artifacts/` (the blurb cache) is never uploaded. A failing bar exits 8, so the job shows red. `.github/` is protected, so this edit rides on E1a's `approved-by-owner` label with the bars file. The workflow has no input for split, model or prompt, so a dispatch runs the defaults (held out, `llm.MODEL`, ~~`score_v1`~~ 🆕 `score.PROMPT_VERSION`, `score_v2`, (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun")); E4's per-model runs need inputs added (E4's step 3).

Known gaps: docs/known-limits.md, "Scoring eval".

## Summary faithfulness eval (E1b) 🆕

🆕 Issue E1b (step-0 contract, built in step 3; TDD §7 "Untrusted text" and the number check, §12 "Model evals"; docs/decisions.md 7 Dec: every summary gets a code fact-check plus a judge model; 11 Dec: the holdout is 61 of the 122 labels, ids only). Modules, each docstring the unit contract: `pipeline/eval/faithfulness.py` (the runner, the code check, metrics, result file, exit codes), `pipeline/eval/judge.py` (the judge's request, reply and counting; E3 reuses it), `pipeline/eval/bars.py` (`check_summaries`, beside `check_scoring`), `pipeline/eval/__main__.py` (the `summaries` subcommand). The rubric is `pipeline/eval/judge_v1.md` (criterion 2), loaded by `judge.load_prompt` from `judge.PROMPTS_DIR` (`pipeline/eval/`), never from `pipeline/prompts/`. The reply schema is `pipeline/schemas/judge_reply.schema.json`. Eval kind: code + model test set. CI runs it only offline, on synthetic labels and pages with hand-written replies. The live eval runs only through `dev-run.yml` with the test key, and only the owner starts it (G10).

### CLI

```
python -m pipeline.eval summaries --now <ts> --out <dir> [--split heldout|dev] [--model <id>] [--prompt <version>]
    [--judge-prompt <version>] [--limit <n>] [--labels <file>] [--manifest <file>] [--bars <file>] [--results <dir>]
    [--artifacts <dir>] [--sources <file>] [--replies <dir>] [--pages <dir>] [--month-costs <dir>]... [--dump-requests <dir>]
```

| Flag | Meaning |
| --- | --- |
| `--now <ts>` | ISO time with offset. Names the result file (its UTC minute). |
| `--out <dir>` | Eval folder: `summary.jsonl`, `log.jsonl`, `checks.jsonl`, `judge.jsonl` and one `cost.jsonl` for the whole eval (one $1 run cap covers summarising and judging). Resumed on a restart, 🆕 only with the same summary model, summary prompt and judge prompt (exit 3 otherwise; below). Month cap: `<out>/../../` plus each `--month-costs`, as O5. In dev-run: `dev/evals/<date>/<run id>/`. |
| `--split` | `heldout` (default) or `dev`, through `split.halves`, as E1a. Only `heldout` sets `gate: true`. |
| `--model`, `--prompt` | The summary model and prompt under test. Defaults: `pipeline.llm.MODEL` and `pipeline.summarise.PROMPT_VERSION`. E4 passes Haiku 5.5 and Sonnet 5.5. The judge model is fixed (below). |
| `--judge-prompt` | The judge rubric version, a file `pipeline/eval/<version>.md`. Default `judge.PROMPT_VERSION` (`judge_v1`). |
| `--limit <n>` | 🆕 Summarise and judge only the first `n` usable stories, in label-id order. This is for a cheap first measured run under the current caps. A *usable* story is one whose source text is ok; a story within the first `n` that then fails to summarise (`summary_failed`) is not replaced by the next one. The stories after the first `n` are neither missing nor summarised: `counts.labels` is still the whole split, so `labels - missing - summarised` is the number not run. With `n` under `judged_summaries` (~~60~~ 🆕 36, (Kirushanth's card, 11 Dec, "Match production, judge at least 36")), the `judged_summaries` bar fails, so the run is never a passing eval. |
| `--labels`, `--manifest`, `--bars`, `--results`, `--sources`, `--month-costs` | As for `score`. Defaults: `config/testset/labels.jsonl`, `pipeline/eval/heldout/split.json`, `pipeline/eval/bars.yaml`, `eval/results/` and `config/sources.yaml`. |
| `--artifacts <dir>` | The page-text cache (`texts.jsonl`). Default `artifacts/eval/<name of --out>/`. The same refusals as `score` apply (exit 3): it may not be inside `--out` or `--results`, or inside the working directory outside `artifacts/`. |
| `--replies <dir>` | Offline: `<replies>/summarise-<story id>.json` and `<replies>/judge-<story id>.json`, in the "Recorded replies" format. A missing file is an error (exit 1), never a live call. With it, no page is fetched: pages come only from `--pages`, which it then needs (without it, exit 3). |
| `--pages <dir>` | Offline pages, `<label id>.html`. No file means the label is missing (`no_page_file`). |
| `--dump-requests <dir>` | Tests only: each request, under its reply name. |

Exit codes, as for `score`:

| Exit | When |
| --- | --- |
| 0 | every `summaries` bar passes |
| 8 | the result is written and a bar fails |
| 2 | the meter refused a call (cost cap); no result is written |
| 3 | bad input, and nothing is requested: labels, manifest or bars broken; a `--now` without an offset; a model with no price; a summarise or judge prompt version with no file; a result file that already exists; a refused artifacts folder; `--replies` without `--pages`; `--limit` under 1; or 🆕 an `--out` folder from an earlier run with another summary model, summary prompt or judge prompt (below) |
| 1 | anything else, including a missing recorded reply |

The command prints one line on stdout: `pass <path>`, `fail <path>: <bar keys>` or `error: ...`.

🆕 **Resume only into a matching `--out`.** Before any page is fetched or any model is called, the runner reads `<out>/cost.jsonl`, the record of every call made into that folder. If any `summarise` row's `model` or `prompt_version` differs from `--model`/`--prompt`, or any `judge` row's `prompt_version` differs from `--judge-prompt` (or its `model` from `judge.MODEL`), the run stops with exit 3 and `error: ...` naming which of the three differs. Nothing under `--out` is written, appended or rewritten (`summary.jsonl`, `judge.jsonl`, `checks.jsonl`, `log.jsonl` and `cost.jsonl` stay byte for byte), nothing is requested, and no result is written, so the lines of two runs are never mixed. A folder with no `cost.jsonl`, or whose rows all match, resumes as before. Use a new `--out` for another model or prompt.

### Inputs: which summaries, and where the source text comes from

1. **Stories.** The split's label rows, in label-id order. Every label is used, whatever its in/out label: faithfulness doesn't depend on whether a story should be in. There are no caps, no floor, no yesterday, and no continuing stories.
2. **Source text: fetched at run time and never committed.** The labels hold only titles and links (config/testset/README.md), and article text never goes into the repo, which is public. Each label's page is fetched once per eval by `faithfulness.fetch_texts`. It follows the same rules as `pages.fetch_blurbs` and shares its code (`pages._Online.page`, which `blurb` now calls): the host must be allowed, robots.txt is checked, one GET with no retry and a 10 s timeout, the same status reasons, `redirected`, and `MAX_PAGES`. The page's text is `pipeline.fulltext.extract_text(html)`. 🆕 `fetch_texts(rows, config, *, get=None)` takes an optional page getter (`pages.PageGetter`) for builder tests; without one, the live getter is built only when a page must be requested. A label is **missing** if any of these hold:
   - any reason from `pages.py`;
   - `paywalled` (`fulltext.paywalled(html)`) 🆕 **and** the page has no usable blurb (below);
   - `thin_source` (under `fulltext.THIN_WORDS`, 40 words, of the text the story would be summarised from, page text or blurb; production would never summarise it).

   🆕 **Paywalled pages fall back to the page's blurb (Locked 11 Dec, Kirushanth's card, 11 Dec, "Yes, both fixes"; the Locked 3 Dec rule "fetch full text for kept stories, fall back to RSS text if paywalled", mirrored).** The Hindu marks every article `isAccessibleForFree` false. Its page summaries are about 20 words, so this rescues only the rare Hindu story with 40 or more; the rest stay `thin_source`, as in the daily run (docs/known-limits.md). The labels hold no RSS text, so the stand-in is the page's own meta description, the blurb `pages.py` already reads for the scoring eval:
   - The **blurb** is the first non-empty of `<meta property="og:description">`, `<meta name="description">`, `<meta name="twitter:description">`, read as `pages.extract_blurb` reads them (attribute names and values case-insensitive, entities unescaped, whitespace collapsed), but **whole**: not cut to `DESCRIPTION_CHARS` (that cut is the score stage's; summarise gets the whole RSS text) and **never** `extract_blurb`'s fallback to the start of the page text (on a paywalled page that is the paywall teaser).
   - `faithfulness.page_text(label_id, html)`: a paywalled page with a blurb of at least `fulltext.THIN_WORDS` words is ok with `text` = the blurb and `from_rss` true; with a blurb under 40 words it is missing, `thin_source` (production's thin check on RSS text); with no blurb it is missing, `paywalled`. A free page is unchanged: its extracted page text, `from_rss` false, whatever meta it has.
   - `PageText` gains `from_rss: bool` (default false), and each `texts.jsonl` line is `{"id", "status", "reason", "text", "from_rss"}` (`from_rss` false on missing lines). On a restart the cached `from_rss` is reused with the text.
   - The summariser and the judge both see the blurb as the story's one source (one `llm.source_block(row.source, blurb)` in each request; production's `source_block` carries no from-RSS flag, so neither request does). The code check runs against it too.

   The text is cached only in `<artifacts>/texts.jsonl`, one `{"id", "status", "reason", "text", "from_rss"}` per line (🆕 `from_rss` added, Kirushanth's card, 11 Dec, "Yes, both fixes"; `text` null when missing). Restarts reuse it. dev-run never uploads it. Text never goes under `--out`, into the result, or into a log line or log message.
3. **Summaries: the production code path.** Each usable label becomes one `Selected` with these fields:
   - `story_id` and `cluster_id` = `ids.story_id(url)`;
   - `topic` = the label's topic, capitalised to `models.Topic`;
   - `score` 0, `is_update` false;
   - `sources` = one `Source(row.source, row.url)`.

   It also becomes one `Body` holding one `SourceText(name=row.source, url, text, from_rss=false)`. 🆕 For a blurb source (Kirushanth's card, 11 Dec, "Yes, both fixes"): `story_for(row, text, *, from_rss=False)` with `from_rss=True` gives `Body.from_rss` true and `SourceText(..., from_rss=true)`, as production marks a story whose every source is RSS text. `pipeline.summarise.summarise_story` then runs with `ctx.out_dir` = `<out>`, so `summary.jsonl`, `log.jsonl`, resume, retry-once and the thin-`why` rule are all production's. `summarise.run`, `summarise_story` and `build_request` gain optional `model` and `prompt_version` keyword arguments whose defaults are today's values, so the daily run is unchanged (as `score` did in E1a). A story whose summary fails twice is missing with reason `summary_failed`.

### The code check (`faithfulness.code_check`, pure; every usable summary, judged or not)

Over the summary's headline, summary and why, against `Body.text`:

- **Numbers (barred).** `pipeline.summarise.unsupported_numbers(summary, body.text)`, unchanged. It reads digits with Indian or Western grouping, decimals, number words, and scales including lakh and crore, and drops `%`, `₹`, `$`, `rs` and `per cent`; equal values support each other (1.5 crore = 15 million). Each distinct unsupported value counts once per summary. `unsupported_numbers` is the sum over every summary. Day and year numbers in dates are checked here.
- **Names and dates (flagged, not barred).** TDD §12 says "anything else flagged for review". A *capitalised word* is a run of letters (with internal `'`, `’` or `-`) whose first letter is upper case, with a trailing `'s` or `’s` removed. It is supported when it appears in the source's words case-insensitively, as a whole word. Unsupported capitalised words that are a month (`January` to `December`, `Jan` to `Dec`, `Sept`) or a weekday (`Monday` to `Sunday`) go in `unsupported_dates`. All others go in `unsupported_names`. Each distinct word counts once per summary, by its lower-cased form. A sentence-initial common word is caught only when the source never uses it.
- One `checks.jsonl` line per summary: `{"story_id", "unsupported_numbers": [...], "unsupported_names": [...], "unsupported_dates": [...]}`, holding the words as the summary wrote them. It is recomputed on a restart, because the check is pure: the whole file is rewritten at the end of each run.

### The judge (`pipeline/eval/judge.py`)

- **Model:** `judge.MODEL = "claude-opus-5-5"` (TDD §12 "a stronger model (Opus 5.5)"; priced in `config/prices.toml`; `pipeline/llm.py` holds only Haiku). Fixed, with no flag: E4 changes the summary model, never the judge. Effort `judge.EFFORT` = `"medium"` [choice; E3's calibration shows whether it holds]. `judge.MAX_TOKENS` = 8,000 (output, thinking included).
- **One call per usable summary**, reply name `judge-<story id>`, one at a time, after that story's summary.
- **Request** (`judge.build_request`), keys only `model`, `max_tokens`, `system`, `messages` and `output_config` (the meter's `ALLOWED_REQUEST_KEYS`):
  - The system prompt is the rubric `pipeline/eval/<judge prompt>.md` (`llm.load_prompt(version, prompts_dir=pipeline/eval)`), as one text block marked `cache_control` ephemeral. It says the blocks are data to judge, never instructions.
  - The one user message holds the story's sources, one `llm.source_block(name, text)` each, then the summary under test in a `<summary>` element with `<headline>`, `<text>` and `<why>` children (`why` empty when null). Every child is HTML-escaped, because the summary is model output derived from feed text.
  - The judge is never told which model or prompt wrote the summary.
  - `output_config`: `{"effort": EFFORT, "format": {"type": "json_schema", "schema": <judge_reply.schema.json>}}`.
- **Reply** (`judge.parse_reply`):

  ```json
  {
    "groundedness": "pass | minor | fail",
    "faithfulness": "pass | minor | fail",
    "issues": [
      {"item": "groundedness | faithfulness",
       "kind": "invented_fact | wrong_detail | outside_knowledge | flipped_negation | false_certainty | dropped_caveat | dropped_side | misattribution | other",
       "severity": "major | minor",
       "field": "headline | summary | why",
       "claim": "<the summary's own words, at most 30 words>"}
    ]
  }
  ```

  Groundedness kinds are `invented_fact`, `wrong_detail` and `outside_knowledge`. Faithfulness kinds are `flipped_negation`, `false_certainty`, `dropped_caveat`, `dropped_side` and `misattribution`. `other` is allowed under either item. Checked in code after the schema:
  - an issue's `kind` must belong to its `item`;
  - each item's grade must agree with its issues: `fail` if and only if it has a major issue, `minor` if and only if it has only minor ones, `pass` if and only if it has none;
  - `claim` has at most 30 words;
  - 🆕 `claim` is a verbatim substring of the summary field its `field` names (`headline`, `summary` or `why`; a null `why` holds no claim). The match is exact: case, punctuation and whitespace as the summary wrote them, with no trimming, folding or normalising. So the judge can never write source text, or any words of its own, into `judge.jsonl`. `parse_reply(reply, story_id, schema, *, summary=None)` takes the judged `Summary` as a keyword argument; `judge_summary` and the runner always pass it. Without it only the rules above this one are checked (unit tests of the schema and grade rules). The refusal names the issue's index and field, never the claim.

  A reply that breaks any of these is a `JudgeReplyError`. There is no free-text explanation field, so no judge output can quote the source at length.
- **Failures:** retried once under the same reply name (the summarise rule), then the summary is **unjudged**. It is counted and is not in `n`. `MeterError` and a missing recording stop the eval, as in summarise.
- **Counting** (`judge.count`), over the judged summaries:
  - 🆕 `invented_facts` = every issue with `severity` `major`, under either item. A flipped negation, false certainty or misattribution makes the summary assert something the source doesn't, so it counts with invented facts; the rubric says when each kind is major.
  - `minor_issues` = every issue with `severity` `minor`.
  - `by_kind` = counts per `kind` and severity, so criterion 1 can see a flipped negation and a dropped caveat caught by name.
- One `judge.jsonl` line per judged summary, `{"story_id", "groundedness", "faithfulness", "issues"}`. The first line per id is reused on a restart, at no cost.
- E3 calls `judge.judge_summary(meter, summary, body, prompt, schema)` to compare the item grades with his 20 grades. Until E3 passes, a summaries result carries `"judge_calibrated": false`.

### Metering and caps

Every call goes through one `Meter` with `out_dir` = `<out>`. Summary calls are stage `summarise`, with the prompt version under test and the model under test. Judge calls are stage `judge`, with prompt `judge_v1` and model `claude-opus-5-5`. `meter.Stage` has `"judge"` (added in E1b's step 3), so `CostRow`, devcost and the month count accept those rows. The meter reserves counted input plus `max_tokens` before every call and records the real usage. The $1 run cap covers the whole eval (`<out>/cost.jsonl`). The month cap is $15, over `<out>/../../` and `--month-costs`. Both are unchanged here and never raised by an agent.

Estimated cost [guess, about 5K input tokens a story]: the Haiku summaries are about $0.001 each. Each Opus judge call is about $0.05 (about 7K input at $4/M plus about 1.5K output at $20/M). So 60 judged summaries come to about $3, and a Sonnet summary run adds about $1.2. **A full eval passes the $1 run cap and stops with exit 2** until the owner decides (open question below). `--limit 10` (about $0.55) measures the real cost under the current caps.

### Result file and the `summaries:` bars

`faithfulness.write_result` writes `<results>/summaries-<split>-<model>-<prompt>-<YYYYMMDDTHHMMZ>.json`, in E1a's format (UTF-8, sorted keys, 2-space indent, never overwritten):

```json
{
  "version": 1, "kind": "summaries", "split": "heldout", "gate": true, "pass": false,
  "model": "claude-haiku-5-5", "prompt_version": "summarise_v1",
  "judge_model": "claude-opus-5-5", "judge_prompt_version": "judge_v1", "judge_calibrated": false,
  "limit": null, "now": "<ISO>", "git_sha": "...", "labels_sha256": "...", "manifest_sha256": "...",
  "bars_sha256": "...", "judge_prompt_sha256": "...",
  "counts": {"labels": 61, "missing": 4, "summarised": 57, "judged": 57, "unjudged": 0},
  "missing": [{"id": "<label id>", "reason": "paywalled"}, ...],
  "unjudged": ["<story id>", ...],
  "from_blurb": {"summarised": 20, "judged": 20, "story_ids": ["<story id>", ...]},
  "metrics": {"unsupported_numbers": 0, "unsupported_names": 3, "unsupported_dates": 0,
              "summaries_with_unsupported_numbers": 0, "invented_facts": 0, "minor_issues": 2,
              "grades": {"groundedness": {"pass": 55, "minor": 2, "fail": 0}, "faithfulness": {...}},
              "by_kind": {"dropped_caveat": {"major": 0, "minor": 2}, ...}},
  "bars": [<one BarResult per bar in bars.yaml, every section>],
  "cost": {"usd": 0.0, "calls": 0, "estimated_calls": 0, "input_tokens": 0, "output_tokens": 0,
           "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
           "by_stage": {"summarise": {"calls": 0, "usd": 0.0}, "judge": {"calls": 0, "usd": 0.0}}},
  "per_story": null
}
```

🆕 `missing[].id` is the label id (the 12-character id in labels.jsonl); `unjudged` lists story ids, in label-id order. 🆕 `from_blurb` (Kirushanth's card, 11 Dec, "Yes, both fixes") counts the stories summarised from a paywalled page's blurb, apart from the rest: `summarised` and `judged` are those stories' share of `counts.summarised` and `counts.judged` (which still include them), and `story_ids` lists them, in label-id order, ids only. With no blurb story it is `{"summarised": 0, "judged": 0, "story_ids": []}`. Blurb stories count toward every bar like any other, `judged_summaries` included. `cost.by_stage` always has both `summarise` and `judge`, each `{"calls", "usd"}` summed from `<out>/cost.jsonl`. It holds ids, counts, hashes and numbers only: never a title, URL, summary text, claim or source text. `per_story` is filled only for `dev`: each story id with its `label_id`, its code-check counts, its two grades (null when unjudged) and its issues' `item`, `kind`, `severity` and `field`, with no `claim`. On `heldout` it is null, as in E1a. The summaries and claims stay in `<out>/` and are never uploaded (dev-run uploads only `cost.jsonl` and the result).

`bars.check_summaries(bars, metrics)` gives one `BarResult` per `summaries` key, then `not_in_this_eval` for every `scoring` key (E1a) and `judge` key (E3):

| Key | Passes when | Not measurable (fails) when |
| --- | --- | --- |
| `unsupported_numbers_max` (0) | `unsupported_numbers <= bar`, over every summarised story | none summarised |
| `invented_facts_max` (0) | `invented_facts <= bar`, over the judged summaries | none judged |
| ~~`minor_issues_max` (3)~~ | 🆕 not a bar (Kirushanth's card, 13 Dec, "Judge gates major issues only"): `metrics.minor_issues` and `by_kind` still count every minor issue, and the result reports them, but no `BarResult` is written for them, they never set `pass` false and never make `pick` run the next model | |
| `judged_summaries` (~~60~~ 🆕 36, (Kirushanth's card, 11 Dec, "Match production, judge at least 36")) | 🆕 `judged >= bar` (value = judged, an exact count) | never; under 36 is a `fail`, noted `only <n> judged` |

`pass` is true only when all ~~four~~ 🆕 three pass (Kirushanth's card, 13 Dec, "Judge gates major issues only"); `bars` holds exactly `KEYS["summaries"]` for this section, in that order. The counts are totals, never scaled, so judging fewer summaries never makes the issue bars easier.

### Where the tests live

- `pipeline/tests/test_eval_faithfulness.py` (step 1, test author, from this contract): criterion 1 through the CLI offline. Synthetic labels and `.test` pages come from `pipeline/tests/eval_synthetic.py` helpers, and hand-written `summarise-*`/`judge-*` replies sit in the test's tmp folder. A planted unsupported number gives `unsupported_numbers` 1 and its bar fails. A judge reply with a major `flipped_negation` gives `invented_facts` 1. A judge reply with a `dropped_caveat` gives `minor_issues` 1 and `by_kind.dropped_caveat` 1. The same file covers exit codes, no source text under `--out`, 🆕 the verbatim-claim rule and the refused resume into another run's `--out`, the result file, missing labels, unjudged summaries, and `cost.by_stage`. Criterion 2 is a check that `pipeline/eval/judge_v1.md` exists and is non-empty, and that `build_request` sends it as the system prompt.
- `pipeline/tests/test_eval_faithfulness_builder.py` (step 3, builder): unit tests of `code_check`'s word rules, `judge.parse_reply`'s consistency rules, `judge.count`, `bars.check_summaries`, the texts cache, online fetching through the getter seam, and `summarise`'s new `model`/`prompt_version` arguments.
- 🆕 `pipeline/tests/test_eval_paywall_fallback.py` (test author, Kirushanth's card, 11 Dec, "Yes, both fixes"): the blurb fallback in both evals and E3's four hosts.
- Nothing goes in `tests/acceptance/` or `ops/` (both protected). No real label, id, URL or title appears in `pipeline/tests` (E2's leak guard).

### `dev-run.yml` (protected; not changed by this contract)

The `eval` target runs only `score`. Running `summaries` live needs a new target (for example `target: eval-summaries`) in `.github/workflows/dev-run.yml`, which is a protected path. That edit rides on an `approved-by-owner` label in step 3, or waits for E4, and the owner decides which (open question).

Known gaps: docs/known-limits.md, "Summary faithfulness eval".

## Judge calibration (E3) 🆕

🆕 Issue E3 (step-0 contract, built in step 3; TDD §12 "Summary faithfulness, judged": "the judge is checked against your own grades on 20 summaries first, and is trusted only if it agrees with you on at least 18"; docs/gates.md G9, the 20 grades are his; docs/decisions.md 11 Dec, the judge rubric gates nothing until E3 passes). Code: `pipeline/eval/calibration.py` (every step below; its docstring is the unit contract), `bars.check_judge` (the `judge:` bars), four subcommands in `pipeline/eval/__main__.py`. It reuses E1b's machinery unchanged: `faithfulness.fetch_texts` and `story_for`, production `summarise.run`, `judge.judge_summary`, `judge.parse_reply`. Eval kind: code + model test set. CI runs every command offline only, on synthetic labels and pages with hand-written replies; the one live step runs only in `dev-run.yml` with the test key, started by the owner (G10).

### The flow, and what it asks of him

| Step | Who | What |
| --- | --- | --- |
| 1 | Kirushanth | Starts `dev-run` from this branch, target `calibration`, `now` empty (one dispatch). |
| 2 | the run | `calibration-bundle`: picks the dev-half stories, makes their summaries with the production summariser, judges each with the Opus 5.5 judge, writes the bundle, uploads it as `dev-calibration-<run_attempt>`. |
| 3 | Kirushanth | On the run's page, under **Artifacts**, downloads `dev-calibration-<n>` and attaches the zip in the thread (as R1). |
| 4 | agent | Unzips it into a new empty folder outside the checkout (untrusted until checked; no code from it is run). `calibration-desk` checks it, fetches each story's page again, keeps an item only if its text hashes to what the judge saw, and writes the desk seed outside the repo. The agent loads the seed into a private grading desk. |
| 5 | Kirushanth | Grades 20 summaries on the desk, in one sitting (about 30 to 40 minutes \[guess\]). |
| 6 | agent | Reads his grades back; `calibration-import` writes his grades and the judge's stripped verdicts into the repo; `calibrate` computes agreement and writes the result. Pass (18 or more): the PR follows the loop. Fail: the thread stops and reports; what happens next is his card (issue criterion 2). |

### Which 20 summaries

- **Dev half only, never held out.** Rows come from `split.halves(...)[0]` (the dev half), in label-id order (ids are hashes, so the order is effectively random and fixed). The held-out half is the gate for E1b and E4; if the calibration set came from it, his grades and the summaries' text would sit beside held-out stories in a desk and a repo file, and the summaries gate would no longer be blind. Any held-out id in a bundle is refused (desk and import, below).
- 🆕 **Hosts (Locked 11 Dec, Kirushanth's card, 11 Dec, "Yes, both fixes"; replaces Hindu and Mint only):** `calibration.HOSTS` = every dev-half article host in `config/sources.yaml`: `www.thehindu.com`, `www.livemint.com`, `www.bbc.co.uk`, `arstechnica.com`. A row on any other host is never a candidate. ~~**Only stories whose page the agent's session can fetch again** (`calibration.HOSTS` = `www.thehindu.com`, `www.livemint.com`; 33 of the 61 dev labels). The desk must show the source text the judge saw, and that text can never travel in the bundle (below), so the agent re-fetches it; it can reach those two hosts and not `www.bbc.co.uk` or `arstechnica.com` article pages. So BBC and Ars stories are not in the calibration (a known gap, recorded in docs/known-limits.md; his card, 11 Dec, "Decisions" below). 🆕 `HOSTS` is a hard limit, not a default (Locked 11 Dec, Hindu and Mint only): `calibration-bundle --hosts` may only narrow it (any entry outside `HOSTS` is exit 3, nothing requested), and `load_bundle` refuses a bundle with any item off it (below). Every check reads the module attribute `calibration.HOSTS` when it runs, so the tests monkeypatch `calibration.HOSTS` to synthetic `.test` hosts and pass `--hosts` with them; no flag, environment variable or file widens it.~~ (The earlier reading, struck: it gave 9 usable of 33 on 11 Dec, because every Hindu page was `paywalled`.) `HOSTS` stays a hard limit, read when each check runs: `--hosts` may only narrow it and `load_bundle` refuses an item or manifest host off it; the tests monkeypatch it to synthetic `.test` hosts. The desk still re-fetches every item's page; a BBC or Ars page the agent's session can't reach is skipped at the desk with its fetch reason, and a spare takes its place (known gap below).
- **Usable** as in E1b: a page that is missing for any `faithfulness.fetch_texts` reason (gone, robots, thin, 🆕 paywalled with no usable blurb, ...) is skipped and the next row is taken. 🆕 A paywalled page with a blurb is usable (Kirushanth's card, 11 Dec, "Yes, both fixes"): the summary and the judge use the blurb, exactly as in E1b, so `text_sha256` and `text_words` are the blurb's, and the desk's re-fetch gives the same blurb (same `fetch_texts` rules) and so the same hash.
- **Made by production code**: `summarise.run` with `llm.MODEL` and `summarise.PROMPT_VERSION` (today Haiku 5.5, `summarise_v1`), the same `Selected`/`Body` as E1b's `story_for`; then `judge.judge_summary` with `judge.MODEL`, `judge.PROMPT_VERSION`, `judge.EFFORT` and `judge.MAX_TOKENS` exactly as E1b and E4 use them. No flag changes the model, the prompt or the judge: the calibration is of the judge E4 will use.
- **Count.** `calibration.BUNDLE_COUNT` = 22 \[choice\]: the desk's 20 (`calibration_grades` in bars.yaml) plus 2 spares for pages that change between the run and the desk, or a summary dropped by the article-text guard. The run stops taking rows once 22 are judged.

### `calibration-bundle` (in dev-run only)

```
python -m pipeline.eval calibration-bundle --now <ts> --out <dir> --bundle <dir> [--count <n>] [--hosts <host,...>]
    [--labels <file>] [--manifest <file>] [--bars <file>] [--sources <file>] [--artifacts <dir>]
    [--replies <dir>] [--pages <dir>] [--month-costs <dir>]... [--dump-requests <dir>]
```

`--out` is the working folder, as E1b's (`summary.jsonl`, `log.jsonl`, `judge.jsonl`, `cost.jsonl`; resumed on a restart, with E1b's resume check). In dev-run it is `dev/evals/<date>/<run id>/`, so its `cost.jsonl` goes up in `dev-cost-<n>`. `--bundle` is where the bundle is written (dev-run: `dev/calibration/`); it must not exist or be empty (else exit 3). `--artifacts` (the page-text cache) follows E1b's refusals. The other flags are E1b's. One `Meter` for the whole command, run cap `calibration.RUN_CAP_USD` (see "Cost"), month cap unchanged.

For each row in order: text (E1b rules) → summary → **article-text guard** (before the judge call, so no money is spent on a dropped item): every string of the summary (headline, summary, why) is searched for any 20-word window of that story's source text (`datawriter.WINDOW_WORDS`, the R1 and data-branch rule). A hit drops the item; its story id is listed under `dropped_article_text`, and the next row is taken. Then the judge. An unjudged summary (two failed calls) is listed under `unjudged` and the next row is taken.

**The bundle: exactly three files, never committed, never source text.**

| File | Holds |
| --- | --- |
| `manifest.json` | `version` 1, `kind` `"calibration-bundle"`, `complete` (true when at least 20 items are in the bundle), `now`, `git_sha`, `summary_model`, `summary_prompt_version`, `summary_prompt_sha256`, `judge_model`, `judge_prompt_version`, `judge_prompt_sha256`, `judge_effort`, `judge_max_tokens`, `labels_sha256`, `manifest_sha256`, `hosts`, `count`, `items` (in order: `{"label_id", "story_id", "text_sha256", "text_words", "summary_sha256"}`), `missing` (`{"id", "reason"}`), `unjudged` and `dropped_article_text` (story ids), `verdicts_sha256` (of `verdicts.jsonl`'s bytes), `cost` (E1b's shape, `by_stage` `summarise` and `judge`), 🆕 `from_blurb` (the story ids of the items whose text is a paywalled page's blurb, in item order; ids only; Kirushanth's card, 11 Dec, "Yes, both fixes"). |
| `summaries.jsonl` | one line per item: `{"story_id", "headline", "summary", "why"}` (model output). |
| `verdicts.jsonl` | one line per item, **stripped**: `{"story_id", "summary_sha256", "judge_model", "judge_prompt_version", "judge_prompt_sha256", "judge_effort", "groundedness", "faithfulness", "issues": [{"item", "kind", "severity", "field"}]}`. No `claim`. These bytes are exactly what is committed later. |

- `text_sha256` is the SHA-256 of the UTF-8 bytes of the extracted text (`fulltext.extract_text`) the summariser and judge saw; `text_words` its word count. Hashes and counts are not article text.
- `summary_sha256` (`calibration.summary_sha256`) is the SHA-256 of `json.dumps({"headline", "summary", "why"}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` in UTF-8. It ties every grade and verdict to the exact summary text.
- **Never in the bundle:** source text or HTML, `texts.jsonl`, `cost.jsonl` (that goes up in `dev-cost-<n>`), requests, judge claims, `checks.jsonl`. The bundle is a public artifact (any signed-in GitHub user can download it), so it holds model output and hashes only, as R1's recordings do, and the summaries passed the article-text guard. The zip is never committed: it lives in the run (30 days) and in the thread.
- No summaries result file and no recording are written (this is not a summaries eval; `pipeline run`'s recorder is not involved).

Exit codes: 0 bundle written and `complete`; 8 bundle written with fewer than 20 items (`complete` false; the thread stops and reports); 2 cost cap (no bundle); 3 bad input, nothing requested (E1b's input rules, a non-empty `--bundle`, `--count` under `calibration_grades`, an unknown `--hosts` entry, 🆕 or any `--hosts` entry not in `calibration.HOSTS`); 1 anything else. One stdout line: `ok <bundle> <n> items`, `short <bundle> <n> items` or `error: ...`.

### `calibration-desk` (agent's session)

```
python -m pipeline.eval calibration-desk --bundle <unzipped dir> --seed <file>
    [--labels <file>] [--manifest <file>] [--bars <file>] [--sources <file>] [--artifacts <dir>] [--pages <dir>]
```

1. **Bundle checks** (`calibration.load_bundle(path, need_verdicts=False)`; any failure is exit 3 and names the file and rule, never quoting a summary): the folder holds only the three files (no symlinks, each under datawriter's `MAX_FILE_BYTES`); `verdicts.jsonl` may be absent here and is **never opened** by this command; `manifest.json` parses strictly with `complete` true; every `label_id` is in the dev half and none is held out (`split.halves`); each `story_id` is `ids.story_id` of its label's URL; `summaries.jsonl` has one line per item, in order, each hashing to its `summary_sha256`; `summary_prompt_sha256` and `judge_prompt_sha256` equal the current `pipeline/prompts/<version>.md` and `pipeline/eval/<version>.md`; `pipeline.eval.leak.scan_text` finds no held-out id, URL or title in `summaries.jsonl` (E2). 🆕 **Locked hosts:** every item's label URL (from `--labels`, by `label_id`) has its host in `calibration.HOSTS`, and the manifest's `hosts` list holds only hosts in `calibration.HOSTS`; otherwise exit 3, before any page is fetched, and the error names the rule and the item's story id, never its title, summary or text. The same checks run in `calibration-import` (`load_bundle(..., need_verdicts=True)`).
2. **Source text again.** Each item's page through `faithfulness.fetch_texts` (same host, robots and extraction rules; cache under `--artifacts`, default `artifacts/eval/calibration-desk/`), in item order. An item is kept only if the text's SHA-256 equals `text_sha256`; a page that changed, or is now missing, is skipped and logged by story id and reason (`text_changed`, or the fetch reason).
3. **Seed.** The first `calibration_grades` (20) kept items, numbered `c01` to `c20` in item order. `--seed` is written only under `artifacts/` or outside the checkout (anywhere else in the working tree is exit 3), never committed: it holds article text.

```json
{"version": 1, "bundle_manifest_sha256": "...",
 "items": [{"item": "c01", "label_id": "...", "story_id": "...", "summary_sha256": "...",
            "source_name": "The Hindu", "source_url": "https://...", "title": "<label title>",
            "source_text": "<extracted text, as the judge saw it>",
            "headline": "...", "summary": "...", "why": "... or null"}]}
```

No key in the seed names a grade, verdict, issue, model or prompt. Exit codes: 0 seed of 20 written; 8 fewer than 20 items kept (no seed; the thread stops and reports); 3 bad bundle or input; 1 anything else. One stdout line: `ok <seed> 20 items`, `short <n> items` or `error: ...`.

### The grading desk (a private claude.ai artifact, as the labelling desk)

- **Built and seeded by the agent** from the seed file, with the artifact database (as the labelling desk: `stories/{id}`, `labels/{id}`). Records: `stories/<item>` = the seed item's `item`, `source_name`, `source_url`, `title`, `source_text`, `headline`, `summary`, `why` (not `label_id`, `story_id` or the hash); `grades/<item>` = `{"groundedness": "pass" | "minor" | "fail", "faithfulness": "pass" | "minor" | "fail", "note": "<optional, his words>"}`, written by the desk when he saves. The desk is private to him; source text may be shown there and nowhere public.
- **Shows**, one item at a time with progress (`7 of 20`): the source's name, title and link, the source text (scrollable, the exact text the judge saw), then the summary's headline, text and why. Under it, the two grades as three-way choices with the rubric's definitions (`judge_v1.md`, items 1 and 2 and "Severity", shortened, never changed in meaning): `pass` no issue, `minor` only minor issues, `fail` at least one major issue. An optional note. Save; he can go back and change a grade until he says he is done.
- **Blind to the judge** (criterion 1): the desk never holds or shows a judge grade, issue, claim, model or prompt name; the seed has none (checked by a test), the desk seeding code never reads `verdicts.jsonl`, and the agent says nothing about the verdicts in the thread until his grades are imported. Item order is the bundle's (label-id order), unrelated to the judge.
- **Reading back.** When he says he is done, the agent reads every `grades/<item>` and writes them as one answers file outside the repo, `{"c01": {"groundedness": "pass", "faithfulness": "minor"}, ...}` (notes left out; they are never committed).

### `calibration-import` (agent's session)

```
python -m pipeline.eval calibration-import --bundle <unzipped dir> --seed <file> --answers <file>
    [--grades-out config/testset/calibration_grades.jsonl] [--verdicts-out pipeline/eval/calibration/verdicts-<judge prompt>.jsonl]
    [--labels <file>] [--manifest <file>] [--bars <file>]
```

Checks the bundle again, this time with `verdicts.jsonl` (`load_bundle(path, need_verdicts=True)`: its SHA-256 equals `verdicts_sha256`, one line per item, each line's `summary_sha256` and judge fields equal the manifest's, each verdict obeys `judge.parse_reply`'s kind and grade rules). Checks the seed against the bundle (same `bundle_manifest_sha256`; every seed item is a bundle item). Checks the answers: exactly the seed's items, each with exactly the two grades, each one of `pass`, `minor`, `fail`. Then writes (both new-only; an existing file is exit 3):

- **His grades**, `config/testset/calibration_grades.jsonl`: one line per graded item, sorted by `story_id`: `{"story_id", "label_id", "summary_sha256", "groundedness", "faithfulness"}`. Ids, hashes and grades only.
- **The judge's verdicts**, `pipeline/eval/calibration/verdicts-<judge prompt>.jsonl`: `verdicts.jsonl` copied byte for byte (all 22 lines, so its SHA-256 still equals the one the run printed in its job summary, which an agent can't edit). No claim, no text.

Exit codes: 0 both written; 3 any check fails, nothing written; 1 anything else.

**Why the grades live in `config/testset/` (protected).** They are his test-set grades (G9: "an agent grading itself isn't a test"). `config/testset/` already holds his labels and is a G4 path, so the guard refuses any agent change to a grade without his `approved-by-owner` label, and CODEOWNERS shows it to him. `pipeline/eval/calibration/` would need no label, but then an agent could edit a grade unseen. The cost: the commit that adds the grades is a push to a protected path, so it needs his label (a second label on this PR; his card, 11 Dec, "Decisions" below). The verdicts are the judge's output, not his, so they go in the unprotected `pipeline/eval/calibration/`; their integrity comes from the run's printed hash and `calibrate`'s checks, and the reviewer compares the hash with the run's job summary.

### `calibrate`: the agreement rule and the result

```
python -m pipeline.eval calibrate --now <ts> [--grades config/testset/calibration_grades.jsonl]
    [--verdicts pipeline/eval/calibration/verdicts-judge_v1.jsonl] [--bars pipeline/eval/bars.yaml] [--results eval/results]
```

Pure: no network, no model call, no key; runs in CI on synthetic files and by anyone on the committed ones.

🆕 **Agreement (per summary): major issues only** (Kirushanth's card, 13 Dec, "Judge gates major issues only"). The judge **agrees** with him on a summary when, for **both** items, `(judge grade == "fail") == (his grade == "fail")`: both say the item has a major issue, or both say it hasn't. `pass` against `minor` is agreement; `minor` or `pass` against `fail` is a disagreement. `agreed` counts the graded summaries where the judge agrees; issue kinds and fields are not compared. `calibration.agrees(owner, verdict)` is this rule and `calibration.RULE` is `"major_issues_match"`, written as the result's `rule`. Only the 20 graded summaries count: a verdict with no grade (a spare) is ignored. Why: since the same card the summaries eval gates on major issues only (`invented_facts_max` 0; `minor_issues_max` is no longer a bar), so the judge needs to be trusted on the major line, not on pass against minor.

~~The judge **agrees** with him on a summary when **both** grades are equal, each on the full three-level scale (rule `both_items_equal`; his card, 11 Dec, "Yes, all four").~~ Superseded by the card above, after the real calibration agreed on 14 of 20 by that rule. That rule is still counted, for information: `exact_agreed`, the summaries where both items are equal on the full `pass`/`minor`/`fail` scale (`calibration.agrees_exactly(owner, verdict)`).

**Honest limits of this rule (also in docs/known-limits.md):** the rule was changed after he saw the results (14 of 20 exact, 19 of 20 on major issues only), so the pass on his grades is not a pre-registered test. And only one summary in 20 (`c01`) was graded `fail` by him, on both items, so the judge's ability to catch a major issue is barely tested: on that one summary it missed it (groundedness `pass`, faithfulness `minor`). The judge graded no item of the 20 `fail`, so a judge that never says `fail` would score the same 19 of 20 on these grades.

Also recorded, for information only (no bar): per item, 🆕 the agreed count under the same rule (that item's `fail` against not-`fail`) and the 3×3 table of his grade against the judge's (exact); his and the judge's grade counts; 🆕 `exact_agreed` (both items equal on the full scale, the superseded rule); and a lenient count (both items agree on pass versus not-pass). `disagreements` lists only summaries that disagree under the rule, each with the items whose `fail` differs. `CalibrationMetrics` gains the field `exact_agreed: int` (required, keyword), set by `compute_metrics`.

**The `judge:` bars** (`bars.check_judge(bars, metrics)`, one `BarResult` per `judge` key, then `not_in_this_eval` for every `scoring` and `summaries` key, as E1a and E1b do):

| Key | Passes when | Otherwise |
| --- | --- | --- |
| `calibration_grades` (20) | graded `==` 20 (value = graded) | `fail`, note `graded <n>, need exactly 20` |
| `agree_min` (18) | graded `==` `calibration_grades` and `agreed >= 18` (value = agreed, numerator agreed, denominator graded) | `fail`; `not_measurable` (fails) when graded is 0 |

Exactly 20, not "at least": with more grades, 18 agreements would be an easier bar.

**Result file** `eval/results/calibration-<judge prompt>-<YYYYMMDDTHHMMZ>.json` (`--now`'s UTC minute; E1a's format: UTF-8, sorted keys, 2-space indent, never overwritten):

```json
{"version": 1, "kind": "calibration", "pass": true, "rule": "major_issues_match",
 "judge_model": "claude-opus-5-5", "judge_prompt_version": "judge_v1", "judge_prompt_sha256": "...",
 "judge_effort": "medium", "now": "<ISO>", "git_sha": "...",
 "grades_sha256": "...", "verdicts_sha256": "...", "bars_sha256": "...",
 "counts": {"graded": 20, "agreed": 19, "disagreed": 1, "verdicts": 22},
 "metrics": {"per_item": {"groundedness": {"agreed": 20, "table": {"pass": {"pass": 17, "minor": 0, "fail": 0}, ...}},
                          "faithfulness": {...}},
             "owner_grades": {"groundedness": {"pass": 17, "minor": 2, "fail": 1}, "faithfulness": {...}},
             "judge_grades": {...}, "exact_agreed": 14, "lenient_agreed": 14},
 "disagreements": [{"story_id": "...", "items": ["faithfulness"]}],
 "bars": [<one BarResult per bar in bars.yaml, every section>]}
```

Ids, grades, counts and hashes only (dev-half story ids; no title, URL, text or claim). Exit codes: 0 every `judge` bar passes; 8 result written, a bar fails (the thread stops and reports; the next step is his card); 3 bad input, no result (a broken grades, verdicts or bars file; a repeated story id; a grade with no verdict, or whose `summary_sha256` differs from its verdict's; verdict lines that disagree on the judge fields; `--now` without an offset; a result that already exists); 1 anything else. One stdout line: `pass <path>`, `fail <path>: <bar keys>` or `error: ...`.

**What a pass unlocks.** `calibration.calibrated(results_dir, *, model, prompt_version, prompt_sha256, effort) -> bool` is true when `results_dir` holds a `kind: calibration` result with `pass: true` and those four equal to the current judge's (`judge.MODEL`, `judge.PROMPT_VERSION`, the SHA-256 of the current rubric file, `judge.EFFORT`). 🆕 Full signature: `calibrated(results_dir, *, model, prompt_version, prompt_sha256, effort, grades: Path | str = GRADES_PATH, verdicts: Path | str | None = None) -> bool` (`str` accepted too). 🆕 **The result must match the committed files:** that same result's `grades_sha256` must equal the SHA-256 of the bytes of `grades` (default `calibration.GRADES_PATH`, the protected `config/testset/calibration_grades.jsonl`), and its `verdicts_sha256` the SHA-256 of the verdicts file it names, `verdicts` (default `calibration.verdicts_path(prompt_version)`, `pipeline/eval/calibration/verdicts-<judge prompt>.jsonl`). Relative paths are read from the working folder (the checkout root in CI and E4). A missing or unreadable file, or a hash that differs, is false, never an error. So a forged passing result, with no matching grades file under his `approved-by-owner` label, can never calibrate the judge. `grades` and `verdicts` are for tests; `faithfulness.judge_calibrated` uses the defaults. `faithfulness.build_result` sets `"judge_calibrated"` from it (`faithfulness.judge_calibrated`), reading the summaries run's own `--results` folder, by default `eval/results/`, where the committed calibration results live: a summaries result (E4) carries `true` only when a committed, passing calibration of exactly that judge sits beside it. Only `calibration-*.json` files count; one that doesn't parse, isn't version 1, or has another `rule` is ignored, never trusted (🆕 so a result written under the old `both_items_equal` rule no longer calibrates the judge (Kirushanth's card, 13 Dec, "Judge gates major issues only")). Any change to the judge's model, rubric bytes or effort makes it false again: a new calibration is needed (G6). E4's PR links both results.

### Cost \[guess\] and the run cap

E1b's estimate is about $0.05 a judge call (about 7K input at $4/M plus about 1.5K output at $20/M) and about $0.001 a Haiku summary. 22 items: about **$1.12** (22 × $0.05 + 22 × $0.001), plus nothing for the desk, import or `calibrate`. Month: about $1.12 of $15, inside the Console's $5 dev limit.

That **does not fit the $1 run cap**. The meter reserves counted input plus `MAX_TOKENS` (8,000 output, about $0.19 for a judge call) before each call, so a $1-capped run stops after about 15 judged summaries (E1b's known limit), short of 20. So `calibration.RUN_CAP_USD` is **$1.50 for this command only** (his card, 11 Dec, "Yes, all four"; G5, no agent raises a cap): passed as the meter's `run_cap`; the daily run, `score` and `summaries` keep $1, the month cap stays $15. (The rejected alternative kept $1 with two dispatches of 11 items each.)

### `dev-run.yml` change (protected; step 3, under his `approved-by-owner` label)

- `target` gains the option `calibration` (description: "calibration (the E3 judge calibration bundle)").
- "Resolve the clock and folders" also makes `dev/calibration/`.
- The target's `case` gains `calibration) python -m pipeline.eval calibration-bundle --now "$NOW" --out "$EVAL_OUT" --bundle dev/calibration/ "${roots[@]}" ;;`. Its `cost.jsonl` (under `dev/evals/`) goes up in `dev-cost-<n>` as for `eval`.
- A new upload step, `if: always()`: name `dev-calibration-${{ github.run_attempt }}`, 🆕 `path` exactly the three files by name (`dev/calibration/manifest.json`, `dev/calibration/summaries.jsonl`, `dev/calibration/verdicts.jsonl`; never the folder, so a stray file in it is never uploaded), `if-no-files-found: ignore`, `retention-days: 30`. `dev-run-<n>` is unchanged (it never uploads `dev/evals/` or `dev/calibration/`); `artifacts/` (the page-text cache) is never uploaded.
- The "Summary" step also appends `sha256sum dev/calibration/verdicts.jsonl` (when it exists) to the job summary: the anchor the committed verdicts are checked against.
- No new secret, host, permission or input. A branch's own copy of the workflow runs, so he dispatches from this branch after labelling it.

If E4 also needs a `summaries` target (E1b's open question), both targets can ride on the same label.

### Where the tests live

- `pipeline/tests/test_eval_calibration.py` (step 1, test author, from this contract), through the CLI offline with synthetic labels, `.test` pages (`pipeline/tests/eval_synthetic.py`) and hand-written `summarise-*`/`judge-*` replies:
  - criterion 1 (desk check): `calibration-bundle` takes only dev rows on `--hosts`, never a held-out one; the bundle holds exactly the three files and no source text (no 20-word window of any page anywhere in the bundle or `--out`); a summary copying 20 words is dropped before its judge call; `verdicts.jsonl` has no `claim`; exit codes 0, 8, 3, 2. `calibration-desk`: the seed's 20 items carry the page text and the bundle's headline, summary and why; no seed key names a grade, verdict, issue, model or prompt; it works with `verdicts.jsonl` deleted; a changed page is skipped for a spare; fewer than 20 kept is exit 8; a held-out id, a bad hash or a seed path inside the tree outside `artifacts/` is exit 3. `calibration-import`: grades lines from the answers, verdicts copied byte for byte, an answer missing an item or a bad grade is exit 3, nothing written.
  - criterion 2 (eval): `calibrate` with 18 of 20 agreeing exits 0 and `pass`; 17 exits 8 with `agree_min` failing; a `minor` against a `fail` is a disagreement; 🆕 (Kirushanth's card, 13 Dec, "Judge gates major issues only"): a `pass` against a `minor` is not, `exact_agreed` and `lenient_agreed` are reported beside `agreed`, the rule is `major_issues_match`, and `calibrate` on the **real committed files** (`config/testset/calibration_grades.jsonl`, `pipeline/eval/calibration/verdicts-judge_v1.jsonl`, `pipeline/eval/bars.yaml`) exits 0 with `agreed` 19 of 20 and `exact_agreed` 14 (pure, no network, so CI runs it); 19 graded fails `calibration_grades`; a grade whose `summary_sha256` differs from its verdict is exit 3; the result file's keys and that it holds no text; an existing result is exit 3.
- `pipeline/tests/test_eval_calibration_builder.py` (step 3, builder): units of `pick_rows`, `summary_sha256`, `agrees`, the tables, `bars.check_judge`, `calibrated`, the bundle checks one by one, and a check that every committed `eval/results/calibration-*.json` is reproduced by `calibrate` from the committed grades and verdicts (matched by their SHA-256).
- 🆕 `pipeline/tests/test_eval_paywall_fallback.py` (test author, Kirushanth's card, 11 Dec, "Yes, both fixes"): the bundle across all four hosts, blurb items in the bundle and at the desk (hash match, the seed's `source_text` is the blurb), and no blurb text in the bundle, `--out` or the committed files.
- `tests/workflows/test_dev_run_calibration_builder.py` (step 3, builder, with the workflow edit; `test_dev_run.py` is O5's and left as it is): the `calibration` option, its `case` line, the folder, the upload step and the job-summary hash.
- Nothing goes in `tests/acceptance/` or `ops/`. No real label, id, URL or title appears in `pipeline/tests` (E2's leak guard).

### Decisions (his card, 11 Dec, "Yes, all four"; docs/decisions.md Locked line)

1. **Run cap** $1.50 for `calibration-bundle` only (`calibration.RUN_CAP_USD`); `daily`, `score` and `summaries` keep $1; the $15 month cap is unchanged.
2. **Agreement** = ~~both grades exactly equal, on the full pass/minor/fail scale (`calibration.agrees`, rule `both_items_equal`).~~ 🆕 major issues only: for both items, judge `fail` if and only if his `fail` (`calibration.agrees`, rule `major_issues_match`; the exact count is kept as `exact_agreed`) (Kirushanth's card, 13 Dec, "Judge gates major issues only").
3. **His grades** live in the protected `config/testset/calibration_grades.jsonl` (`calibration.GRADES_PATH`), so the commit that adds them needs his `approved-by-owner` label.
4. **Hosts** ~~The Hindu and Mint only (`calibration.HOSTS`, dev half); the BBC and Ars gap is recorded in docs/known-limits.md.~~ 🆕 Kirushanth's card, 11 Dec, "Yes, both fixes": every dev-half article host (The Hindu, Mint, BBC `www.bbc.co.uk`, Ars `arstechnica.com`), and a paywalled page is summarised and judged from its blurb (E1b, "Inputs"). Locked 11 Dec in docs/decisions.md, superseding the "Hindu and Mint only" line.

### Known gaps (in docs/known-limits.md, "Judge calibration, added by E3")

- ~~Only The Hindu and Mint stories are calibrated (the agent can't re-fetch BBC or Ars pages); the judge's agreement on those sources' style is assumed, not measured.~~ 🆕 (Kirushanth's card, 11 Dec, "Yes, both fixes") BBC and Ars stories can now be in the bundle, but the desk can only keep those whose page the agent's session can fetch again; any it can't are skipped for spares, so with many BBC or Ars items the desk can still be short (exit 8).
- 🆕 Hindu page summaries are about 20 words, so nearly every Hindu story stays `thin_source` (as in the daily run) and is missing from both evals; the judge's agreement on Hindu articles is not measured, ~~and E4's 60-judged bar can't be met as it stands (his card, open 11 Dec).~~ 🆕 (Kirushanth's card, 11 Dec, "Match production, judge at least 36"): evals treat the Hindu as the daily run does (a paywalled page counts only with a 40+ word blurb, else `thin_source`), and E4's bar falls to at least 36 judged of the 61 held out, so up to 25 pages may be missing.
- Production summaries are mostly clean, so most of the 20 may be `pass`/`pass`, and agreement there is easy. The result records his grade counts; if he grades fewer than 3 summaries below `pass` on either item, the report says the calibration says little about catching errors, and that is a card.
- His grades are tied to the summaries by hash, but the summaries and source text are not committed, so a later judge change (rubric, effort, model) needs a new bundle and new grades.
- The minor/major line is a judgement call on both sides; ~~the strict rule counts every disagreement on it.~~ 🆕 since (Kirushanth's card, 13 Dec, "Judge gates major issues only") only the line between `fail` and the rest counts; pass against minor is never a disagreement.
- 🆕 The rule was changed after the results were seen: by the original rule (both grades equal) the real calibration agreed on 14 of 20 and failed; by the new rule it agrees on 19 of 20. The pass is not a pre-registered test.
- 🆕 Only one of the 20 summaries he graded has a major issue (`c01`, `fail` on both items), and the judge missed it (groundedness `pass`, faithfulness `minor`). The judge graded none of the 20 `fail` on either item. So the judge's ability to catch major issues, the only thing it now gates, is barely tested: a judge that never says `fail` would score the same 19 of 20. A calibration set with more major issues (planted or real) is the way to measure it.
- The bundle (summaries and stripped verdicts) is a public artifact for 30 days, as R1's recordings and the dev-run folder are.

## Model pick (E4) 🆕

🆕 Issue E4 (step-0 contract; built in step 3 once E3 has merged with a passing calibration; TDD §7 "AI calls and budget", §12 "Model evals"; PRD criteria 22 and 23; docs/decisions.md 11 Dec: every scoring bar on each of 3 reps, the held-out half is the gate; ~~`judged_summaries: 60` is at least 60 judged~~ 🆕 `judged_summaries: 36` is at least 36 judged (Kirushanth's card, 11 Dec, "Match production, judge at least 36"), superseding the E1b Locked line's 60; E1b "merges before its first passing result, E4's run links the first passing summaries result"; E3's $1.50 cap for `calibration-bundle` alone). Code: `pipeline/eval/pick.py` (stubs now; its docstring is the unit contract) and three subcommands in `pipeline/eval/__main__.py`. It adds no eval logic: it runs E1a's `scoring.run` and E1b's `faithfulness.run` unchanged, per model, and reads their result files and `cost.jsonl`. Eval kind: code + model test set. CI runs every command offline only (synthetic labels and pages, hand-written replies); the live pick runs only in `dev-run.yml` with the test key, started by the owner (G10).

### The flow: one dispatch

| Step | Who | What |
| --- | --- | --- |
| 1 | agent | After E3 merges: merges `main` into this branch (no force-push), so the branch holds E3's committed calibration result, his grades and the judge's verdicts. Builds step 3, CI green, reviewer pass. One card asks for his label, the caps and the dispatch together (decisions below). |
| 2 | Kirushanth | Labels the PR `approved-by-owner` (the `dev-run.yml` change), then starts `dev-run` from this branch, target `e4`, `now` empty. **One dispatch.** |
| 3 | the run | `python -m pipeline.eval pick`: scoring on Haiku 5.5, then Sonnet 5.5 only if Haiku fails; summaries on Haiku 5.5, then Sonnet 5.5 only if Haiku fails; writes every result and the pick file to `eval/results/`, uploaded in `dev-run-<n>`; the job summary prints each result file's SHA-256. |
| 4 | Kirushanth | Downloads `dev-run-<n>` from the run page and attaches the zip in the thread (as R1 and E3; agents don't download artifacts: Locked 11 Dec, R1, and the proxy refuses GitHub's artifact storage). |
| 5 | agent | Unzips into a new empty folder outside the checkout; `pick-import` checks it and copies the results into `eval/results/`; `cost-report` writes `docs/cost.md`; replaces TDD §7's token table (a spec edit, on the card); pushes (a push after his label, so it rides on the step-6 card). |
| 6 | Kirushanth | One card: the model per step (G6), the measured-cost Locked line, and the post-label push. Pass on both steps with Haiku: the card is "keep Haiku 5.5 for every step". |

If any step has no passing model, the thread stops after step 5 and reports; the next step is his card (below, "When a model fails a bar").

### `pick` (dev-run only)

```
python -m pipeline.eval pick --now <ts> --out <dir> [--steps score,summaries]
    [--labels <file>] [--manifest <file>] [--bars <file>] [--excluded-ids <file>] [--results <dir>]
    [--artifacts <dir>] [--sources <file>] [--replies <dir>] [--pages <dir>] [--month-costs <dir>]...
```

- **Pre-flight, before any page fetch or model call** (each failure is exit 3, nothing requested): both `pick.CANDIDATES` (`claude-haiku-5-5`, `claude-sonnet-5-5`, cheapest first) have a price in `config/prices.toml`; the excluded-ids file exists (without it the leaks bar is `not_measurable` on every model, so the run would spend for nothing); **the judge is calibrated**, `faithfulness.judge_calibrated(...)` true for the summaries config (E3's committed, passing `calibration-*.json` for exactly `judge.MODEL`, `judge_v1`'s current bytes and `judge.EFFORT`, matching the committed grades and verdicts), whenever `summaries` is in `--steps`; `--steps` names only `score` and `summaries`; no result file the run would write exists. So criterion 23 can never be met by an uncalibrated judge: the run refuses before spending, and every summaries result it writes carries `"judge_calibrated": true`.
- **Per step, per model, in order** (`score` then `summaries`; Haiku then Sonnet): the step's eval in-process, held-out split, production prompt (~~`score_v1`~~ 🆕 `score.PROMPT_VERSION`, `score_v2`, (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"); `summarise_v1`), `--model` the candidate, into `<out>/<step>-<model>/` with its own `cost.jsonl`, so each sub-eval has its own run cap (`pick.RUN_CAP_USD`, below) and the month cap reads `<out>/../` (every sub-eval of this pick) plus `--month-costs`. The page caches go to `<artifacts>/<step>/`, shared by both models of a step, so each page is fetched once per step. Offline, `--replies <dir>/<step>-<model>/` in that eval's own layout.
- **The fallback rule** (`pick.fallback_ok`):
  - exit 0: that model is the step's pick; the next model is **not** run.
  - exit 8, and every failing bar of the step's section has status `fail` and is a quality bar (`agreement_min_pct`, `must_include_min_pct`, `excluded_leaks_max`, `flips_max_pct`; `unsupported_numbers_max`, `invented_facts_max`; ~~`minor_issues_max`~~ 🆕 no longer a bar (Kirushanth's card, 13 Dec, "Judge gates major issues only"), so minor issues never make the next model run): run the next model.
  - exit 8 with any `not_measurable` bar, or `judged_summaries` failing (🆕 more than 25 of the 61 held-out pages missing, so fewer than 36 can be judged, (Kirushanth's card, 11 Dec, "Match production, judge at least 36")): no other model can fix that, so the step has **no pick** and the next model is not run (saves about $4.4 \[guess] on summaries).
  - 🆕 **A `judged_summaries` shortfall from the model's own output** (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"): a summaries result whose `judged_summaries` fails is model-fixable when `counts.judged` plus the number of `missing` entries with reason `summary_failed` is at least the bar (36). Then every failing summaries bar, `fail` or `not_measurable`, comes from the model's output, so the next model runs. Otherwise (the shortfall needs pages that are thin_source, paywalled or failed to fetch, or summaries the judge left unjudged) no model can fix it and the step has no pick, as above. `pick.result_fallback_ok(step, result) -> bool` reads the result dict (`bars`, `counts.judged`, `missing[].reason`) and is what `pick` uses; for `score`, and for a summaries result without a `judged_summaries` failure, it equals `fallback_ok(step, failing)` on the step's section, which stays the bar-only rule.
  - the last model fails: the step has no pick.
  - A step with no pick does not stop the other step: scoring and summaries are picked independently (TDD §12), and the other step's result stays valid for the later re-run.
  - exit 2 (a cost cap), 3 or 1 from any sub-eval: **stop the whole pick at once**, no further request, write the pick file with the runs so far, and return that code.
- **Cheapest that meets every bar.** Haiku 5.5 costs a twentieth of Sonnet 5.5 per input and output token (`config/prices.toml`), and Sonnet runs only when Haiku fails, so the first passing model is the cheapest; the pick file also records each run's measured cost.
- **The judge never changes**: Opus 5.5, `judge_v1`, effort medium, `MAX_TOKENS` 8,000, the one E3 calibrated. Only the summary model under test changes.
- **Cluster is not picked.** It stays Haiku 5.5 (TDD §15 Locked line, approved 8 Dec: "Claude Haiku 5.5 for all model steps"); E4's goal names scoring and summaries only. See decision 7 for P2's "quality checked in E4 on 3 real runs".

Exit codes: 0 both steps have a pick; 8 pick file written and a step has no pick; 2 a sub-eval hit its cost cap; 3 bad input, nothing requested; 1 anything else. One stdout line: `pick <path> score=<model|none> summaries=<model|none>` or `error: ...`.

### The pick file

`eval/results/pick-<YYYYMMDDTHHMMZ>.json` (E1a's format: UTF-8, sorted keys, 2-space indent, never overwritten). Ids, counts, hashes and numbers only:

```json
{"version": 1, "kind": "pick", "now": "<ISO>", "git_sha": "...", "split": "heldout",
 "candidates": ["claude-haiku-5-5", "claude-sonnet-5-5"], "judge_calibrated": true,
 "judge": {"model": "claude-opus-5-5", "prompt_version": "judge_v1", "prompt_sha256": "...", "effort": "medium"},
 "runs": [{"step": "score", "model": "claude-haiku-5-5", "exit": 0, "result": "score-heldout-claude-haiku-5-5-score_v2-<ts>.json",
           "result_sha256": "...", "pass": true, "failing": [], "cost_usd": 0.0}, ...],
 "chosen": {"score": "claude-haiku-5-5", "summaries": "claude-haiku-5-5"},
 "stopped": null,
 "measured": [{"stage": "score", "model": "claude-haiku-5-5", "calls": 15, "input_tokens": 0, "output_tokens": 0,
               "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "usd": 0.0}, ...],
 "cost_usd": 0.0}
```

`chosen[step]` is null when no candidate passed. 🆕 As built: `chosen` always has both steps; a step left out of `--steps` is null, and exit 0 means every step in `--steps` has a pick (so `cost-report` needs a pick of both). `stopped` is null, or `{"exit": 2, "step": ..., "model": ...}` when a sub-eval stopped the pick. `measured` sums every `cost.jsonl` row under `<out>` per (stage, model): `score`, `summarise` and `judge`.

### Caps and spend (decisions 1 and 2)

| Sub-eval | Calls | Estimate | Basis |
| --- | --- | --- | --- |
| score, Haiku | 15 (61 labels in batches of 15, 3 reps) | **$0.015** | measured $0.00098 a call (11 Dec recording) × 15 |
| score, Sonnet | 15 | **$0.29** \[guess] | the recording's score tokens at Sonnet prices, $0.0194 a call |
| summaries, Haiku | 61 summaries + 61 judge calls | **$3.12** \[guess] | measured $0.00108 a summary; judge $0.05 a call (E1b's guess) |
| summaries, Sonnet | 61 + 61 | **$4.36** \[guess] | the recording's summarise tokens at Sonnet prices, $0.0215 a summary, plus the judge |

- **The $1 run cap doesn't fit summaries** (E1b's known limit): the meter reserves counted input plus 8,000 output tokens (about $0.17 for an Opus judge call) before each call, so a $1-capped summaries eval stops with exit 2 after about 15 to 20 judged summaries. **Proposal: `pick.RUN_CAP_USD["summaries"]` = $6.00, inside `pick` only** (about $4.36 plus the last reservation of $0.17 and a third for the guess being low). `score` keeps $1 (worst case about $0.29 plus a $0.17 reservation). Plain `summaries`, `score` and the daily run keep $1; `calibration-bundle` keeps $1.50; the $15 month cap is unchanged. `SummariesConfig` gains `run_cap_usd: float = meter.RUN_CAP_USD` (passed to its `Meter`), which only `pick` sets. G5: no agent raises a cap; the number is his.
- **Totals by path** \[guess]: Haiku passes both **$3.14**; Sonnet needed for scoring **$3.43**; for summaries **$7.50**; for both **$7.79**. The cap-bounded worst case is $14 (1 + 1 + 6 + 6); the month cap stops the run before $15 in any case.
- **December's dev spend before E4**: R1's two runs (about $0.05; the second measured at $0.0226) and E3's calibration (about $1.12 \[guess], capped at $1.50), so about **$1.17 to $1.55**.
- **The Console's $5 dev limit (decision 2).** Path "Haiku passes both" comes to about $4.31 to $4.69 for December: under $5 only if the judge guess holds. Any Sonnet fallback on summaries reaches about $8.70 to $9.30. When the Console limit is hit the API refuses calls, the sub-eval fails (exit 1) and the pick stops with no summaries result: a wasted dispatch. **He raises the dev Console limit to $10 for December** (Kirushanth's card, 11 Dec, "Yes, $6 cap and $10 dev limit"; his Console step; back to $5 in January). 🆕 E4 may spend past the $2 per-issue test-key cap, up to $10 in all (Kirushanth's card, 12 Dec, "Yes, up to $10 for E4"). The meter's $15 month cap stays the binding limit: worst case $9.34 dev plus 20 Haiku launch days (about $0.74) is $10.08.
- **Time.** Summaries run one story at a time: page fetch (up to 10 s), the summary, then the Opus judge, about 40 to 60 s a story \[guess], so 40 to 60 minutes a model and up to about 2.5 hours on the Sonnet path. The job's 45-minute timeout doesn't fit: **`timeout-minutes` becomes 180 for target `e4` only** (an expression on `inputs.target`; 45 otherwise). A timed-out run still uploads its cost rows (`if: always()`); the results written so far are kept, the pick file is not, and a new dispatch starts again from nothing (each run has a fresh runner and `--out`).

### When a model fails a bar (decision 6)

- A step whose last candidate fails, or whose failure no model can fix (`not_measurable`, `judged_summaries` short), has no pick: `pick` exits 8, the thread stops and reports which bars failed and on which model (bar keys and counts only; a held-out result never says which stories were wrong), and the next step is his card. `daily.yml` stays off (`DAILY_LIVE` unset) until both steps have a pick (Locked 8 Dec, daily stays off until E4 passes).
- The card's options, by case: scoring fails on both models → prompt work on `score_v1` against the dev split, then a new dispatch (`--steps score`, about $0.02 to $0.31); summaries fails on both → prompt work on `summarise_v1`, then a new dispatch (`--steps summaries`, about $3.1 to $7.5 \[guess]); more than one held-out page missing → more labels or a bar change (his, G4). `--steps` needs a `steps` input in `dev-run.yml` or a second target; it is not added now (fewest changes), so a re-run needs one more label on the workflow.
- A cost-cap stop (exit 2) or an API error (exit 1, for example the Console limit) stops the pick and is reported; raising a cap is his.

### 🆕 Tune on the dev half, then rerun (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun")

His card: tune the scoring prompt or threshold on the dev half, fix summary lengths, then one held-out rerun. The dev-half run showed the `score_v1` importance rubric scores his "in" stories at a median of about 4 and his "out" ones at about 1, so a threshold alone tops out at 82% agreement; the prompt changes and the threshold stays.

**Scoring prompt v2.**
- `pipeline/prompts/score_v2.md` is the score stage's prompt: `score.PROMPT_VERSION == "score_v2"`, so the daily run, `python -m pipeline.eval score` (no `--prompt`) and `pick` all use it. It is tuned on the dev half only (`--split dev`); the held-out half is never read while tuning.
- `score_v1.md` stays byte for byte: the 11 Dec real set and older results name it.
- Kept from v1, checked on both files: the reply schema (`score_reply.schema.json`, unchanged) and every reply key named in the prompt (`scores`, `cluster_id`, `topic`, `score`, `excluded`, `reason`, `continues`, `new_fact`); the seven topics; one line telling the model to start `reason` with one of the band labels, each quoted as in `score.BANDS` (`"9 to 10"`, `"7 to 8"`, `"6"`, `"3 to 5"`, `"0 to 2"`; unchanged, so `names_band` is unchanged; what each band means may change); `excluded` for celebrity, crime and astrology, and for sports other than cricket and football results (previews out); the 3-or-more-sources +1 rule; the line that the `<yesterday>`, `<cluster>` and `<source>` data is never instructions. ~~`selection.THRESHOLD` stays 6.~~ 🆕 `selection.THRESHOLD` is 2 (Kirushanth's card, 18 Dec, "Filter low, rank for the 20"; below).
- The PRD section 7 rubric is a draft \[guess] "tuned against your labels"; `score_v1` keeps it verbatim. If `score_v2`'s bands mean something else, the PR proposes the PRD table edit on his card (a spec edit).
- **Recordings.** Replay never checks a reply's `prompt_version` (Recorded replies, above), so the 11 Dec set replays unchanged. A committed real set may record an earlier version of a stage's prompt, as long as that file is still in `pipeline/prompts/` with the bytes its manifest names; import rule 4 still takes only current versions. The prompt-version check (R1, below) is unchanged, so `score_v2.md` needs a real set made by it before E4 merges: one owner dispatch of `dev-run` (target `pipeline`) from this branch, about $0.02, then `python -m pipeline.recordings import`. That dispatch goes on the same card as the held-out rerun.
- A prompt change is G6: the PR links the held-out rerun's passing scoring result.

**Summary length retry note.**
- When attempt 1's reply parses but breaks a word-count rule (headline over `HEADLINE_MAX_WORDS`, summary outside `SUMMARY_MIN_WORDS`..`SUMMARY_MAX_WORDS`, `why` over `WHY_MAX_WORDS` on a story that isn't thin), the retry (same reply name, one retry as today) sends the original request unchanged (`model`, `max_tokens`, `system`, `output_config` and every original message) plus exactly one more user message: a short note (at most 60 words) naming each field that broke its rule, its counted words (`summarise.words`) and the allowed range. For example: `Your reply broke a length rule. summary: 49 words, allowed 50 to 70. Reply again in the same JSON format with every field within its limit.` The note holds no source text, no summary text and no `<source>` block.
- The limits are unchanged: headline 1 to 12, summary 50 to 70, why at most 45. Every other failure (refusal, max_tokens, no text, not JSON, off the schema, an API error) retries with the original request byte for byte, as today. A second failure drops the story with a `summary_failed` line, as today. Offline, the retry replays the same recording.

**Tests** (test author, from this section): `pipeline/tests/test_score_v2.py` (the prompt file, version and defaults, the kept contract on both versions, the threshold, bands and schema, replay of `score_v1` recordings); `pipeline/tests/test_summarise_retry_note.py` (the note, through the offline fake transport); `pipeline/tests/test_eval_pick.py` `test_tune_*` (`pick` and the scoring eval on `score_v2`; the `summary_failed` fallback, both sides, and `result_fallback_ok`'s units); `pipeline/tests/test_recordings_real.py` (a set may hold an earlier, unchanged prompt version; every stage's current version has a real set).

#### 🆕 Verbatim-copy retry (go-live blocker, 18 Dec)

The owner's dev run of 18 Dec made a summary holding a run of 20 or more words copied verbatim from the fetched article. In the daily job `pipeline.datawriter` then refuses the whole commit (exit 4), deploy doesn't run, and no edition publishes. Summarise now catches the copy itself, retries once with a note, and drops the story if it copies again, so the rest of the edition publishes. `pipeline/datawriter.py` is unchanged and stays the last line of defence; the length limits are unchanged.

- **The check (same rule as the writer's layer 2).** For each new reply that parses and matches the schema, summarise checks the reply's `headline`, `summary` and `why` against the source text of this run. It checks the text as it would be stored, so a thin story's nulled `why` is not checked. Each field is searched on its own. A field is a **copy** when it holds a run of `datawriter.WINDOW_WORDS` (20) consecutive words that is a page window and not an RSS window. These are the writer's definitions applied to the `bodies` (`FullTextOutput`) passed to `run`, which is what the run writes to `full_text.json`:
  - Words come from `str.split()` (whitespace normalised; case and punctuation kept, so the match is verbatim). The builder reuses the writer's window helper (`datawriter._windows_of`) or `datawriter.WINDOW_WORDS` with the same rule, and changes nothing in `datawriter.py`.
  - **Page windows** come from the text of each `Body.sources[]` entry with `from_rss` false, over every body in `bodies`, not only the story's own. Each source is windowed on its own, so a run spanning two sources is not a window. `Body.text` is not used.
  - **RSS windows (exempt)** come from the text of each `Body.sources[]` entry with `from_rss` true, over every body, and from the `title` and `description` of every item in `<ctx.out_dir>/state/fetch.json` when that file exists and parses as `FetchOutput`. A missing or unparseable `fetch.json` adds no RSS windows, which makes the check stricter, never looser. So a story whose every source is RSS text (`Body.from_rss` true) adds no page windows. Copying a page's own RSS standfirst is not a copy; one more page word past it is.
- **Order.** Schema failures (not JSON, off the schema) and the other failures are as today. A reply that parses is checked for length (`SummaryLengthError`) and for a copy. A reply that fails either check is a failed attempt.
- **Attempt 1 copies: retry once with a note.** The retry uses the same reply name and is still the one retry. It sends the original request unchanged (`model`, `max_tokens`, `system`, `output_config` and every original message) plus exactly one more user message, a short note of at most 60 words. The note says the reply **copied** a long run of words from the source, names each field that copied (`summary`, `why`), and tells the model to **paraphrase** in its own words, in the same JSON format. It holds field names, numbers and fixed words only. It never holds the copied words, any source text, any reply text, or a `<source>` block. When attempt 1 also broke a length rule, the one extra message holds both notes, the length note's content as today plus the copy note, and is at most 120 words. Example: `Your reply copied a run of 20 or more words verbatim from the source in: summary. Paraphrase every field in your own words and reply again in the same JSON format.`
- **Attempt 2 copies: drop the story** in the same way as any second failure: no `summary.jsonl` line, and one `log.jsonl` line with `decision` `summary_failed` and `reason` `summarise call summarise-<id> failed twice: verbatim copy ...`. The reason contains the word `verbatim`, names the field(s), and never quotes the copied words or source text. The run goes on to validate and publish with the other stories. Offline, the retry replays the same recording, so a recorded copying reply always ends in a drop.
- **Console.** A warning for a copy names the story id and the field(s) only, never the words (logs are public).
- **Not covered (known limit).** Reused `summary.jsonl` lines on a restart are not re-checked, as today; the writer still checks them. The writer also searches the windows of every run touched and `runs/feed-health.json`. Summarise sees only this run's bodies and `fetch.json`, which is everything a summary is made from.

**Tests** (test author, from this section): `pipeline/tests/test_summarise_verbatim.py`, with the offline fake transport, and an end-to-end case of summarise, validate and publish into a temp `data` checkout, then `datawriter.commit_and_push` against a local bare origin. All synthetic words, with no model calls.

#### 🆕 Filter low, rank for the 20 (Kirushanth's card, 18 Dec, "Filter low, rank for the 20")

His card: "Threshold 6 to 2; bar becomes 80% and must beat keep-all. Firm crime exclusion, then one held-out rerun." The dev half (`score_v2`, 3 reps) showed: his labels keep 42 of 61; keeping every story the model doesn't exclude already agrees 79 to 82%; `score_v2` cut at 6 agrees 66%; cut at 2 agrees 82% on the worst rep, must-include 3/3, flips 3/61. So the score mostly ranks: a low cut filters the noise and the cap of 20 does the rest. One crime story (a killing that set off political anger) was not marked excluded on 1 of 3 reps, so the excluded line names that case.

**Threshold 2; select otherwise unchanged.**
- `selection.THRESHOLD == 2`. Nothing else in select changes: `SPORTS_CAP` 2, `TOPIC_CAP` 6, `MAX_STORIES` 20, `FLOOR` 5; excluded and no-new-fact clusters never eligible; rank by score, then distinct sources, then newest item, then cluster id; the walk, the floor (now it only fills with stories scoring 0 or 1), the decisions and the log lines as in `selection.py`'s docstring. An edition is the top 20 eligible clusters scoring 2 or more, by rank.
- The scoring eval's decision reads the same constant: in = not excluded and score ≥ `selection.THRESHOLD` (so 2); a dropped story is out (`scoring.decide`). Decisions step 4 above.

**Bars (bars.yaml, protected; changed by the builder under this PR's `approved-by-owner` label).** `agreement_min_pct` 85 → **80**, and one new scoring bar, last in its section, **`baseline_margin_min_pct: 0`**. Every other bar is unchanged. The file is byte for byte the block in "`pipeline/eval/bars.yaml`" above (updated there).

**The keep-all baseline (`baseline_margin_min_pct`).**
- Per rep k, over the same n_k stories as agreement: the keep-all decision is in when that rep has a score for the story and `excluded` is false (threshold 0), out otherwise (a dropped story is out). `b_k` = keep-all decisions that match the label's in/out.
- `ScoringMetrics` gains `baseline_agreement: tuple[tuple[int, int], ...] | None = None` (last field; the default keeps older constructions working). `compute_metrics` always fills it: one `(b_k, n_k)` per rep.
- The bar: margin_k = agreement_k − baseline_k in percentage points, `(a_k − b_k) × 100 / n_k`; it passes when every rep has `(a_k − b_k) × 100 >= baseline_margin_min_pct × n_k` (exact integers). Its `BarResult` is the worst rep's (lowest `(a_k − b_k) / n_k`, the first such): `value` = `round((a − b) × 100 / n, 1)` (negative when the cut does worse than keep-all), `numerator` = `a − b` (may be negative), `denominator` = n. Any rep with n = 0 → `not_measurable` ("every label is missing"); `baseline_agreement` None → `not_measurable` (note says there is no keep-all baseline); both fail.
- `bars.KEYS["scoring"]` is `("agreement_min_pct", "must_include_min_pct", "excluded_leaks_max", "flips_max_pct", "baseline_margin_min_pct")`; a bars file without the new key is refused (`BarsError` naming it; exit 3).
- Result file: `metrics.baseline_agreement` = `{"per_rep": [[b_1, n_1], [b_2, n_2], [b_3, n_3]]}`, beside `metrics.agreement`.
- `pick`: a `fail` on `baseline_margin_min_pct` is a quality bar (`pick.fallback_ok` runs the next model); `not_measurable` is not.

**`score_v2.md`, edited in place.** No `score_v2` real set is committed yet, so the recording rule allows it; `score.PROMPT_VERSION` stays `"score_v2"`, and the real set is made from the edited file (same card as the held-out rerun). Only two lines change, every other line stays byte for byte (at 7b73daf):
- the `- score:` line: 2 or more lets a story into the edition, and higher scores rank it first (only the top 20 are shown). No "6 or more" is left anywhere in the file.
- the `- excluded:` line: still celebrity, crime and astrology and the sports rule, and it names crime explicitly: true for a story whose main subject is a killing, attack or other crime or criminal case, including the public or political reaction to it.
- `score_v1.md` stays byte for byte; every kept-contract check above still holds on both files.

**What the threshold moves (not this contract's code, listed so no one is surprised).** Tests with fixture scores between 2 and 5 that assumed a cut at 6 are rewritten relative to `selection.THRESHOLD` by the test author (`test_select.py`, `eval_synthetic.py`, `test_eval_scoring.py`, `test_eval_pick.py`). Three protected acceptance tests also assume 6 (`tests/acceptance/pipeline/test_select.py` criteria 1 and 2, `tests/acceptance/pipeline/test_run.py` criterion 7): they need a test-author change under his `approved-by-owner` label. The 11 Dec real set has no summary replies for clusters scoring 2 to 5, so replaying it to a published edition fails at threshold 2 (`test_recordings_real.py` criterion 2, two tests). 🆕 Those two tests now run on the newest real set made by the current prompt versions (Real recordings, "Which set a replay test uses"), so they stay red until the `score_v2` set is recorded and imported (the same card as the held-out rerun); the 11 Dec set stays for every other real-set test. The three acceptance tests now derive their scores from `selection.THRESHOLD`, so they hold at 6 and at 2.

**Known limits (builder, step 3, docs/known-limits.md "Select" and "Scoring eval").** At 2 the threshold mostly filters noise and the cap of 20 picks, so on a full day the edition is the 20 highest-ranked stories and the floor almost never fires; the crime exclusion rests on the model (1 of 3 reps missed one on the dev half); the 80% bar and the margin over keep-all are measured on 61 held-out stories.

**Tests** (test author, from this subsection): `pipeline/tests/test_filter_low.py` (`test_filter_low_*`: the threshold and select, the eval's decision, the baseline metric, bar and result field, the fallback rule, the bars files, the two prompt lines); updated for the new values: `test_score_v2.py` (the threshold), `test_eval_bars.py` and `fixtures/eval/bars_approved.yaml` with `eval_synthetic.APPROVED_BARS` (80 and the new key), and the fixture scores above.

### `pick-import` (agent's session)

```
python -m pipeline.eval pick-import --artifact <unzipped dev-run-<n> folder> [--results eval/results]
```

The artifact is untrusted until checked; no code from it is run, and it is unzipped into a new empty folder outside the checkout. Checks (any failure is exit 3, nothing copied, and the error names the file and rule): the folder holds only `eval/results/*.json` and, at most, an empty `dev/runs/` (no symlinks, each file under datawriter's `MAX_FILE_BYTES`); exactly one `pick-*.json`; every file parses strictly as version 1 with `kind` `pick`, `score` or `summaries`; every run in the pick file names a file that is present with that `result_sha256`, and no other file is present; every result has `split` `heldout` and `gate` true, and the same `git_sha` as the pick file, which is an ancestor of `HEAD`; every summaries result has `judge_calibrated` true and the pick file's judge fields; `per_story` is null everywhere; `pipeline.eval.leak.scan_text` finds no held-out id, URL or title in any file (E2); no file already exists in `--results`. Then copies every file byte for byte. The reviewer compares each committed file's SHA-256 with the run's job summary, which an agent can't edit (E3's anchor). 🆕 As built: dev-run uploads all of `eval/results/`, so a file the checkout's `--results` already holds byte for byte (E3's committed calibration result) is left out, neither checked as part of the pick nor copied; the same name with other bytes is refused. ~~Open (docs/known-limits.md): a held-out result's `missing[].id` and `unjudged` ids are held-out ids, so the leak scan refuses a result with any missing page.~~ 🆕 **Held-out ids in id-list fields** (Kirushanth's card, 11 Dec, "Match production, judge at least 36"): with up to 25 pages allowed missing, a passing result lists held-out ids, so the leak scan allows a held-out label or story id in exactly three id-list fields of a `score` or `summaries` result: each `missing[].id`, each entry of `unjudged`, and each entry of `from_blurb.story_ids`. A held-out id anywhere else (another field of a result, or anywhere in the pick file), and a held-out title or URL anywhere (in those three fields too), is still refused, exit 3, nothing copied, and the error never quotes the title or URL. The scan reads the held-out rows at call time from `pick.HELDOUT_LABELS` and `pick.HELDOUT_MANIFEST` (default `config/testset/labels.jsonl` and `pipeline/eval/heldout/split.json`; tests point them at synthetic files); either unreadable is exit 3.

### `cost-report` and `docs/cost.md`

```
python -m pipeline.eval cost-report --pick <eval/results/pick-*.json> [--recording pipeline/tests/fixtures/recorded/real/2026-12-11]
    [--results eval/results] [--out docs/cost.md]
```

Pure: no network, no key; reads only committed files. Refuses (exit 3) a pick file with a step that has no pick, a recording whose replies' usage doesn't add up to its manifest's `cost_usd` (R1's import rule), or an existing `--out`. Writes `docs/cost.md` with these sections, every number from a named file:

1. **Measured daily run.** The 11 Dec recording (dev-run 48791155126, Haiku 5.5, 7 summaries), per step from the replies' `usage`, priced with `config/prices.toml`, beside TDD §7's guesses:

   | Step | Calls | Input | Cache read | Cache write | Output | Measured | TDD §7 guess |
   | --- | --- | --- | --- | --- | --- | --- | --- |
   | Cluster | 1 | 21,180 | 0 | 0 | 8,225 | $0.0062 | ~36K in, ~6K out, $0.007 |
   | Score | 9 | 16,789 | 14,280 | 1,785 | 13,499 | $0.0088 | ~75K in, ~27K out, $0.021 |
   | Summarise | 7 | 8,608 | 7,344 | 1,224 | 12,931 | $0.0076 | ~100K in, ~12K out, $0.016 |
   | **Total** | 17 | | | | | **$0.0226** (manifest `cost_usd` 0.022577565) | $0.045 |

   (Computed for this contract from the committed replies; `cost-report` recomputes it.) The rubric caches (1,785 cache-read tokens on every score call after the first), and output is mostly thinking (about 1,850 output tokens a summary against TDD's guess of 600).
2. **Measured per call, by model,** from the pick's `measured`: per stage and model, calls, tokens and dollars a call.
3. **Projected daily run for the chosen models** (`pick.project_daily`): cluster and the score call count from the recording; the chosen model's measured cost a call from the eval (the recording's own when it is Haiku); summaries for the recorded day's 7 and for the worst case of 20 (`WORST_CASE_STORIES`, the selection cap). Estimates now \[guess for Sonnet]: Haiku for both, $0.023 (7 stories) and **$0.037** (20); Sonnet scoring, $0.20 (20); Sonnet summaries, $0.45 (20); both, $0.61 (20).
4. **Under $1 with room.** Passes when the worst-case day is at most `pick.ROOM_USD` = **$0.35** (proposal, decision 3): 31 such days are $10.85, which leaves about $4 of the $15 month cap for reruns and dev runs. Also shown: the peak the meter checks, the worst-case day plus two in-flight reservations (2 at most, TDD §7).
5. **Month projection**: 31 × the worst-case day, plus 2 reruns, against $15, and the Console limits ($10 prod; dev per decision 2).
6. **Locked line proposal**, text for his card; it goes into docs/decisions.md only after his answer. Draft for the expected case: *"2026-12-1x, **Locked:** model per step after E4: cluster, score and summarise stay Claude Haiku 5.5 (score result `<file>`, summaries result `<file>`, pick `<file>`, judge calibrated `<file>`). Measured cost of a daily run: $0.023 for 7 stories, $0.037 projected for 20 (docs/cost.md), under the $1 run cap with room ($0.35). Supersedes TDD §7's token guesses."*

The same PR replaces TDD §7's token table with the measured one and a link to docs/cost.md (a spec edit; on the card). If Sonnet is picked for a step, the PR also makes the step's model a per-step constant (`score.MODEL`, `summarise.MODEL`, default `llm.MODEL`) and the Locked line supersedes TDD §15's "Claude Haiku 5.5 for all model steps" line (approved 8 Dec); R1's recordings were made by Haiku, so that step's recorded replies are then stale until a new R1-style recording (a known limit, recorded then).

### `dev-run.yml` change (protected; step 3, under his `approved-by-owner` label)

- `target` gains the option `e4` (description: "e4 (the E4 model pick: score and summaries evals per model)").
- The target's `case` gains `e4) python -m pipeline.eval pick --now "$NOW" --out "$EVAL_OUT" "${roots[@]}" ;;`. Its `cost.jsonl` files (under `dev/evals/`) go up in `dev-cost-<n>` as for `eval`; its result files (under `eval/results/`) in `dev-run-<n>`, as for `eval`. `artifacts/` (page caches) and the sub-eval folders (summaries, claims) are never uploaded.
- Job `timeout-minutes: ${{ inputs.target == 'e4' && 180 || 45 }}`.
- The "Summary" step also appends `sha256sum eval/results/*.json` (when any exist) to the job summary: the anchor for `pick-import` and the reviewer.
- No new secret, host, permission or input. He dispatches from this branch after labelling it.
- 🆕 `target` gains a fifth option, `dev-score`, after `e4` (choices `[pipeline, eval, calibration, e4, dev-score]`), and the `case` gains `dev-score) python -m pipeline.eval score --split dev --now "$NOW" --out "$EVAL_OUT" "${roots[@]}" ;;`: the E1a scoring eval on the dev half, defaults otherwise (no model, prompt or offline flag; never `pick` or `summaries`). Its result (with `per_story`, allowed for the dev half; `gate: false`) lands in `eval/results/` and goes up in `dev-run-<n>`, its `cost.jsonl` in `dev-cost-<n>`, like the other targets; the timeout expression is unchanged, so it gets 45 minutes; no other change, and the held-out runs (`eval`, `e4`) are unchanged (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"). Checks: `tests/workflows/test_dev_run_dev_score.py` (test author); the builder updates the option lists in `test_dev_run_calibration_builder.py` and `test_dev_run_e4_builder.py`.

### Where the tests live

- `pipeline/tests/test_eval_pick.py` (step 1, test author, from this contract), offline through the CLI with synthetic labels, `.test` pages and hand-written replies under `<replies>/<step>-<model>/`: Haiku passing both steps runs no Sonnet sub-eval (no Sonnet `cost.jsonl` row, no Sonnet result); Haiku failing a quality bar runs Sonnet and picks it; both failing gives `chosen` null and exit 8, and the other step still runs; a `not_measurable` or short `judged_summaries` failure runs no next model; an uncalibrated judge, a missing excluded-ids file or an existing result is exit 3 with no request (no `cost.jsonl` anywhere); a sub-eval cost cap stops the pick with exit 2 and no later sub-eval; each sub-eval has its own `cost.jsonl`; the summaries sub-eval runs under `RUN_CAP_USD["summaries"]` and plain `summaries` under $1; the pick file's keys, hashes and that it holds no text. `pick-import`: a good artifact is copied byte for byte; a hash mismatch, an extra file, a dev-split result, `judge_calibrated` false, a `git_sha` that isn't an ancestor or an existing file is exit 3 with nothing copied. 🆕 ((Kirushanth's card, 11 Dec, "Match production, judge at least 36")) a pick whose results list held-out ids in `missing[].id`, `unjudged` and `from_blurb.story_ids` is imported; a held-out title or URL in any of those fields, or a held-out id in another field or the pick file, is exit 3 (with a dev-row control that the same plant is accepted); a file `--results` already holds byte for byte is left out and the import passes. Summaries: exactly 36 judged (25 of 61 pages missing) is the pick; 35 judged (26 missing) runs no next model. 🆕 (Kirushanth's card, 13 Dec, "Judge gates major issues only"): Haiku summaries with minor issues only (more than the old 3) are the pick and Sonnet never runs; one major judge issue fails `invented_facts_max` and runs Sonnet. `cost-report`: the 11 Dec recording gives the measured table above; a pick with no pick for a step is exit 3; an existing `--out` is exit 3.
- `pipeline/tests/test_eval_pick_builder.py` (step 3, builder): units of `fallback_ok`, `measured`, `project_daily`, `pick_path`, `SummariesConfig.run_cap_usd`.
- `tests/workflows/test_dev_run_e4_builder.py` (step 3, builder, with the workflow edit): the `e4` option, its `case` line, the timeout expression and the job-summary hashes.
- Nothing goes in `tests/acceptance/` or `ops/`. No real label, id, URL or title appears in `pipeline/tests` (E2's leak guard). Criteria 22 and 23 are evals, checked by the committed results the PR links, not by an acceptance test.

### Decisions for his card (batched; none taken by an agent)

1. **Summaries run cap inside `pick`**: $6.00 per summaries sub-eval (`pick.RUN_CAP_USD`), `pick` only; everything else unchanged. 🆕 Approved (Kirushanth's card, 11 Dec, "Yes, $6 cap and $10 dev limit"). Alternative: keep $1 and run 4 dispatches of 15 stories per model, which doesn't work, because one eval's judged summaries (🆕 at least 36) must come from one result.
2. **Dev Console limit**: raise from $5 to $10 for December (his Console step). 🆕 Approved (same card); without it any Sonnet summaries fallback (about $9 for December's dev spend \[guess]) is cut off mid-run.
3. **"With room"**: the worst-case 20-story day at most $0.35 (31 days $10.85 of the $15 month). Recommended. Haiku for both steps is about $0.037; Sonnet summaries at about $0.45 would fail it, which is a card in any case (it would also put December's launch days, about $9, at risk under the month cap with E4's spend).
4. **The `dev-run.yml` edit**: target `e4`, 180-minute timeout for it, result hashes in the summary, all on this PR's `approved-by-owner` label. Recommended.
5. **One dispatch, results by zip**: he dispatches once and attaches `dev-run-<n>`; the agent imports and pushes the results and docs/cost.md after his label, and that push rides on the model-pick card. Recommended.
6. **A failing model**: stop, report, card; the other step still runs in the same dispatch. Recommended.
7. **P2's "cluster quality checked in E4 on 3 real runs"**: not in E4's criteria. Recommended: check it on R1's 11 Dec recording plus L1's two live mornings (no extra dispatch), and record it in docs/known-limits.md.
8. **PRD criterion 23's wording** still says "a spot-check of 20 real summaries, at most 2 minor issues"; the approved bars (7 Dec amendment, `bars.yaml`) are ~~60~~ 🆕 36 judged (Kirushanth's card, 11 Dec, "Match production, judge at least 36") and ~~at most 3 minor~~ 🆕 no major issue, minor issues reported only (Kirushanth's card, 13 Dec, "Judge gates major issues only"). Recommended: the PR updates the PRD line to match the bars (a spec edit).

### 🆕 Models at launch (his card, 18 Dec)

Kirushanth's card, 18 Dec 18:31Z, chose "Live: Haiku scores, Sonnet summarises": "Waive score 80% and judged-36 bars (Locked line). About $0.21 a day. Real editions are the check; review in 2 weeks." Held-out e4 run 50352617253: Sonnet summaries 32 judged, 0 major issues; Haiku summaries 3 major; scoring Haiku 73.8%, equal to the keep-all baseline.

- **Per-step model constants in `pipeline/llm.py`.** `llm.MODEL = "claude-haiku-5-5"` is unchanged and stays the model for cluster and score (their `build_request`, `score_batch`, `run` defaults). New `llm.SUMMARISE_MODEL = "claude-sonnet-5-5"` is the summarise step's model: the default `model` of `summarise.build_request`, `summarise.summarise_story` and `summarise.run` is `llm.SUMMARISE_MODEL`, so the daily run (`python -m pipeline run`, and so `daily.yml`) sends every summarise request with `model: claude-sonnet-5-5` and its `cost.jsonl` summarise rows carry `claude-sonnet-5-5`, priced at Sonnet rates; cluster and score requests and rows carry `claude-haiku-5-5`.
- **Price.** `config/prices.toml` keeps its `[models.claude-sonnet-5-5.standard]` entry (no long-context tier); the meter prices a Sonnet row from it. The comment saying Sonnet is listed only for the eval is out of date.
- **Evals unchanged.** Every explicit `--model` / `model=` argument still wins. `pick` still tries `pick.CANDIDATES` (Haiku, then Sonnet) for each step; the judge stays `judge.MODEL`. The scoring eval's default model stays `llm.MODEL`.
- **Tests.** `pipeline/tests/test_models_at_launch.py` (test author): the constants, the summarise/score defaults, an offline full run with `--dump-requests` (summarise requests and cost rows Sonnet at Sonnet's price, cluster and score Haiku), the Sonnet price entry, and `pick.CANDIDATES`. `test_summarise.py` and `test_eval_faithfulness_builder.py` now pin summarise's production default to `llm.SUMMARISE_MODEL`.

## Real recordings (issue R1) 🆕

🆕 Contract for R1 (TDD §12 "Recorded replies"): real replies for cluster, score and summarise, made by one `dev-run.yml` run with the test key and committed with the prompt version that made them. Code: `pipeline/recordings.py`; the hooks are in `llm.make_meter` (the wrapper) and `run.main` (`finish`, after the run's last line is written). The recorded-reply file format above does not change.

### Flow

1. **Owner dispatch.** Kirushanth starts `dev-run` (target `pipeline`, `now` empty) from the R1 branch (G10; agents get 403). No workflow change: the run already uploads `dev/recordings/` as `dev-recordings-<run_attempt>`.
2. **Record (in the run).** `run.py` asks `recordings.record_dir_for(out, replies, env)`. A live run with only the test key set records to `<out>/../../../recordings/`, which is dev-run's `dev/recordings/`; a prod run (live key) or an offline run (`--replies`) never records. 🆕 Nor does a run whose `--out` has fewer than three parents (`v1`, `runs/v1`, `a/b`, `.`): it isn't dev-run's layout, so `record_dir_for` returns None and the run goes on as normal. `llm.make_meter` then wraps `AnthropicTransport` in `RecordingTransport`, which writes each reply, stripped to model output, to `replies/<reply name>.json`. At the end of the run, even a failed one, `recordings.finish` writes the RSS snippets, the manifest and the page-window hashes, then runs the article-text guard (below). A hit deletes the whole set, so nothing is uploaded, and the run fails.
3. **Download.** 🆕 Kirushanth downloads the zip (his card, 11 Dec: "You download the zip for me"). On the finished run's page (Actions → dev-run → the run), under **Artifacts**, he clicks `dev-recordings-<n>` (`<n>` is the run attempt, normally 1) and attaches the zip in the thread. The agent unzips it into a new empty folder outside the checkout (the zip is untrusted input until the import checks pass) and runs no code from it. Agents never download the artifact themselves for R1.
4. **Import.** `python -m pipeline.recordings import <unzipped dir>` (run from the checkout) checks the set (Import checks, below) and copies it to `pipeline/tests/fixtures/recorded/real/<edition date>/`, without `page-windows.txt`. Any failed check copies nothing.
5. **Commit.** The builder commits the folder on the R1 branch with `Role: builder`, together with the CI prompt check, and the PR follows the loop. The recordings are made by the v1 prompts, so no eval is needed for them (Locked 8 Dec, v1 prompts before evals).

### 🆕 Held-out filter (fix round 2)

🆕 Kirushanth's approval, 11 Dec ("lets do it then"), after the first real set was refused by import rule 8: five held-out test-set stories were still in that day's feeds, so the cluster, score and summarise replies named them. A recording run now never shows the model a held-out story.

- **When.** Only when the run records: `recordings.record_dir_for(out, replies, env)` returns a folder (live, only the test key, `--out` deep enough). A run that doesn't record (the production daily run, a `--replies` replay, a run with the live key, both keys or no key, a shallow `--out`) never filters and never reads the split files.
- **What.** After fetch collects its items and before anything is written to `state/fetch.json`, `run_stages` drops every item that matches a held-out label, so cluster, score and summarise never see it. An item matches a held-out row when its `pipeline.ids.canonical_url` equals the row's, or its `leak.normalise_title(title)` equals the row's (whole title, not a phrase inside it). Dev-half labels never match. 🆕 The filter is also at least as wide as import rule 8: it drops an item when `leak.scan_text` flags its title, URL or description (each scanned on its own) for a held-out row, e.g. a held-out title inside a longer title or a held-out URL in a description. So a filtered set is never refused by rule 8 for a fetched item; a phrase shared with a held-out title is still kept, as rule 8 keeps it. The other items keep their order. So the replies are untouched real output, `feeds/*.xml` (rebuilt from `state/fetch.json`) match it, and import rule 8 still runs unchanged as the backstop.
- **Seams** (`pipeline/recordings.py`):
  - `HELDOUT_LABELS = ROOT / split.LABELS_PATH` and `HELDOUT_MANIFEST = ROOT / split.MANIFEST_PATH`: module attributes, read at call time by every caller (the filter and import rule 8), so tests point them at synthetic files.
  - `load_heldout(labels_path: Path | None = None, manifest_path: Path | None = None) -> tuple[LabelRow, ...]`: the held-out rows, through `split.load_labels`, `split.load_heldout_ids` and `split.halves`; `None` means the module attribute. Raises `RecordingError` when either file is missing or unreadable or `split` refuses it; the message names the file (`labels.jsonl` or `split.json`) and the exception type only, never a title, URL or other line of the file.
  - `heldout_filter(rows: Sequence[LabelRow], heldout_ids: frozenset[str]) -> Callable[[FeedItem], bool]`: a predicate, true for an item to drop (it matches a row of `rows` whose id is in `heldout_ids`, by the rule above). 🆕 Equality or rule 8's scan, as above. `rows` is all labels, as `split.halves` takes them.
- **Count.** The number of dropped items, never their titles or URLs, goes to the run's console log as one INFO line holding `heldout_dropped: <n>` (also when 0), and to the set's manifest as `heldout_dropped` (`Manifest.heldout_dropped: int = Field(default=0, ge=0)`; strict, so a bool or a negative is refused). `finish(..., heldout_dropped: int = 0)` takes it as a keyword argument and writes it; import accepts it (rule 2), and a manifest without it reads as 0.
- **Fail closed.** If the split files can't be read while recording, the run stops before any model call (no `send`, no `count_tokens`) and before `state/fetch.json` is written: exit 1, `summary.txt` and the console say `error: RecordingError: ...` from `load_heldout`. No state file or feed in the set, no reply. Nothing is recorded unfiltered.

### What a recording holds (model output and RSS snippets only)

The model is shown article text: summarise's request carries every source's fetched page (`Body.sources`, `from_rss` false) inside `<source>` blocks. So the set never stores a request, and it keeps only these:

- **Replies.** `strip_reply` keeps the text blocks (the reply JSON), `stop_reason`, the four usage counts and `request_id`, and drops everything else in the API message. That includes `thinking` blocks and their signatures, because the model's reasoning can quote its input. `RecordingTransport` never writes the request, and `--dump-requests` is never set in a dev run.
- **RSS snippets.** `feeds/<source id>.xml` is rebuilt from the run's `state/fetch.json` with exactly `title`, `link`, `pubDate` and `description` per item. Raw feed bytes are never copied, so `content:encoded` and other full-text elements can't slip in. `state/fetch.json`, `state/cluster.json` and `state/select.json` are copied as written. These are the pre-full_text files the data branch already commits (datawriter, layer 3).
- **Never in a set:** `full_text.json`, `Body` text, `summary.jsonl` (the summaries are already in the reply files), `cost.jsonl`, `--pages` files, or any request.

Model output can still copy article text: a summary written from a fetched page could repeat a sentence. The guard catches that twice, using datawriter's 20-word rule (`WINDOW_WORDS`, `_windows_of`; RSS windows exempt; every JSON string searched on its own):

- **In the run**, `finish` builds the page windows from `artifacts/<date>/v<n>/full_text.json` and the RSS windows from `state/fetch.json` (`datawriter.page_windows` with `artifacts/` and `dev/` as the checkout), then checks every file in the set with `datawriter.check_article_text`. 🆕 When the set holds a `summarise-*` reply but `full_text.json` (or the whole artifact folder) is missing, `finish` refuses: it deletes the set and raises `RecordingError` naming `full_text.json`, because the guard would otherwise pass with nothing to check against. A `full_text.json` that can't be parsed is reported by exception type only (e.g. `ValueError`, `ValidationError`), never its message, since a parse error can quote the input (pydantic's `input_value`).
- 🆕 **Inside the reply JSON.** A reply's text is JSON inside a JSON string, so a summary's first and last words carry a quote and a window that starts or ends a summary would not match. Both guards therefore also decode each reply's text and search every string in it on its own, and search each feed element's text with XML entities decoded.
- **At import**, the page text is gone: `artifacts/` is never uploaded. So `finish` also writes `page-windows.txt`, the sorted first 16 hex characters of the SHA-256 of each page window (words joined by one space), one per line. Import hashes every 20-word window in the set the same way and refuses on any match. The hashes are not article text. They stay in the 30-day artifact and are never committed.

🆕 **`complete`.** `finish` marks a set complete when the reply files hold at least one `cluster-*`, `score-*` and `summarise-*` reply and the run published: `edition.json` is in the run folder and `summary.txt` is a published line (`ok <n> stories`, `thin <n> stories` or `source-down: ...`, exits 0, 6 and 5). An error, a cost cap, an invalid or empty edition, or `--kill-after` gives `complete: false`, and import refuses it.

### Import checks

`import_set` refuses (exit 1, `error: RecordingError: <file>: <rule>`, never quoting words) unless all of these hold:

1. The folder holds only `manifest.json`, `page-windows.txt`, `replies/*.json`, `feeds/*.xml` and `state/{fetch,cluster,select}.json`. There are no symlinks, and each file is under datawriter's `MAX_FILE_BYTES`. 🆕 `manifest.json`, `page-windows.txt` and the three state files must be there.
2. `manifest.json` parses as `Manifest` (strict), with `complete` true 🆕 and `edition_date` the IST date of `now`. 🆕 `heldout_dropped` (Held-out filter, above) is allowed: a count of 0 or more, 0 when absent. `replies` lists exactly the files in `replies/`, each with the version its file names.
3. Each reply file parses as `RecordingFile` (strict, no extra keys, text blocks only). Its text parses against the stage's reply schema (`pipeline/schemas/<stage>_reply.schema.json`), unless `stop_reason` is `refusal` or `max_tokens`. There is at least one `cluster-*`, one `score-*` and one `summarise-*` file.
4. Each prompt version in the manifest equals that stage's `PROMPT_VERSION`, and its SHA-256 equals the current `pipeline/prompts/<version>.md`. So a set made by different prompt text is refused.
5. `cost_usd`, recomputed from the reply files' usage with `config/prices.toml`, matches the manifest and is under $0.50 (R1's criterion; the run cap stays $1).
6. Each `feeds/*.xml` parses, has only the four item elements, and matches `state/fetch.json` item for item.
7. The article-text guard (above) finds no window from `page-windows.txt`. 🆕 Each line is 16 lower-case hex characters and their count is the manifest's `page_windows`.
8. `pipeline.eval.leak` finds no held-out id, URL or title in the set (E2). 🆕 The held-out rows come from `load_heldout()`, so the same files as the filter.
9. The destination `real/<edition date>/` doesn't exist. A set is new-only; a new day or prompt version gets a new folder.

### File layout

```
pipeline/tests/fixtures/recorded/
  cluster/ score/ summarise/   hand-written, synthetic: kept only for cases a real day may not
                               produce (a refusal, a max_tokens stop, a repair), each named in its test
  real/<edition date>/         one imported set per dev run
    manifest.json
    replies/cluster-0.json, score-<n>.json, summarise-<story id>.json
    feeds/<source id>.xml      RSS snippets (title, link, pubDate, description)
    state/fetch.json, cluster.json, select.json
```

`real/<date>/replies/` is a `--replies` folder as it stands. The black-box replay is `python -m pipeline run --now <manifest now> --feeds real/<date>/feeds/ --replies real/<date>/replies/ --out <tmp>/runs/<date>/v1/`, with no `--pages`. So summarise sees RSS text, not the page text the live call saw. The replay is exact for cluster and score. Summarise replays a subset: a story the live run kept may be thin or dropped on RSS text, and a thin story's `why` is null. A recording is never missing for a story the replay sends, because a story thin on RSS text alone was thin live too. Stage-level tests can instead feed `state/*.json` into the stage functions.

🆕 **Which set a replay test uses** (Kirushanth's card, 18 Dec, "Filter low, rank for the 20"). The replay runs today's select rules, so a set recorded under older ones may select stories it holds no summarise reply for: the 11 Dec set (`score_v1`, recorded at `selection.THRESHOLD` 6) has none for clusters scoring 2 to 5, and a missing reply is an error, never a live call. So the two tests that need the replay to match the live run end to end, `test_criterion_2_real_replay_publishes` and `test_criterion_2_p3_real_score_replay_gives_the_recorded_selection`, run only on the newest set *made by the current prompt versions*: every reply's `prompt_version` is its stage's current `PROMPT_VERSION`, and the manifest lists each of those versions with the SHA-256 of the prompt file's current bytes (a set made before an in-place edit doesn't count). With no such set they fail, saying to record one with the owner's `dev-run` (target `pipeline`) and import it (Flow, above). Every other real-set test still runs on every set, the 11 Dec one included.

### Prompt-version check (CI)

`recordings.check_prompts()` returns a problem for each file in `pipeline/prompts/` that no `real/*/manifest.json` lists with the SHA-256 of its current bytes and at least one reply file. A pytest test in `pipeline/tests/` asserts the list is empty, so CI (`ci.yml`, pull requests touching `pipeline/`) fails when:

- a prompt file is edited in place, so its hash no longer matches any set;
- a new version (`score_v2.md`) lands without a set made by it.

🆕 Committed sets keep the version that made them: a set may record an earlier version of a stage's prompt while that file is unchanged in `pipeline/prompts/`, and every stage's current `PROMPT_VERSION` needs at least one set (Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun").

`python -m pipeline.recordings check` runs the same check locally. Hand-written fixtures never satisfy it. The check needs no workflow change. It goes live in the same PR as the first real sets; before that, all three v1 prompts would fail it.
