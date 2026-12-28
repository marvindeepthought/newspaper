# Ops scripts

## Weekly Health section (issue O9) 🆕

Every Monday (IST) the merge digest carries a Health section for the 7 IST days that ended yesterday. It is recomputed each time from GitHub's run history and a checkout of the `data` branch; nothing is stored. `ops/health.py` is pure (facts in, text out); `ops/health_cli.py` reads the facts. Standard library only.

**Reading the facts.** `gather(now, data)` covers the 7 IST days before `now`'s IST date. All GitHub reads go through `guard_cli.api` and `guard_cli.pages` (tests replace those two), except job logs, which go through `health_cli.job_log(job_id)`.

- A day's stories: the highest `editions/<day>.v<n>.json`. Its drops: `runs/<day>/v<n>/log.jsonl`, all versions. Selected = `select` rows with `kept` true, plus `promote` rows whose reason is `promoted`, `thin_source` or `summary_failed`. Thin = `thin_check` rows with decision `thin_source`; failed summaries = `summarise` rows with decision `summary_failed`. A backup story that was tried and dropped has such a row as well as its `promote` row, so the `promote` row only adds to selected. Cost: `usd` in every `cost.jsonl`. Feeds: the part before `: ` in the reason of `fetch` rows; new means decision `in_window`.
- When a day went live: the `daily` runs on `main` created that IST day, oldest first, leaving out those in which neither `build` nor `publish` ran (a dry run, or `DAILY_LIVE` off). A run that failed in `build` counts as a start. The first one gives `event` and `started`. The first one whose `publish` job has a successful `Deploy to production` step gives `live_at`, that step's `completed_at`; the run's own conclusion doesn't matter, because a thin edition fails its run after a good deploy, and the data branch gets a commit even when nothing was published. A run whose jobs can't be read, before a deploy was found, leaves `live_at` as `None`. A day that has an edition but no `live_at` or `started` makes `on_time` or `worker_start` `unknown`.
- Feed ids: as `pipeline/sources.py` makes them from the names in `config/sources.yaml`.
- Every list of runs leaves out those whose `head_repository` isn't this repo: forks, and deleted forks, whose runs name none. GitHub's `branch=main` also returns pull request runs from a fork's own `main`.
- Flaky: `ci` runs of the week, any branch, whose conclusion is `success` with `run_attempt` over 1, and commits with both a failed and a successful `ci` run of the same event. The names come from the failed jobs' logs through `failed_tests(log)`; a log that can't be read or names no test counts as `<job name> (test not named)`.

**Config.** `config/health.toml` holds every threshold below, the token expiry dates and the first Monday a report is due. `load_config(path)` returns it as a dict.

**Statuses.** `ok`, `recovered` (went wrong, needs nothing now), `action` (needs him or an agent), `unknown` (couldn't be computed, or not known yet). `checks(facts, config)` returns one `Result(id, title, status, text, action)` per check, always all of them, in the order of the table. A fact that is `None` makes its check `unknown`, and so does a check that raises; the others still run. `text` says what was seen, with the numbers. `action` is the first thing to do, never empty when the status isn't `ok`.

| id | Looks at | recovered | action |
| --- | --- | --- | --- |
| `on_time` | days whose edition was not live by `live_by` (07:00 IST); a day with no edition counts as late | `recovered` (1) days or more | `action` (2) or more |
| `worker_start` | days whose edition did not come from a `workflow_dispatch` run created within `within_minutes` (10) of `at` (05:07), before or after | 1 | 2 |
| `stories` | days with fewer than `bar` (15) stories; a day with no edition counts | 1 | 3 |
| `lost` | the bigger of two shares over the week: thin source, or failed summary, each out of all stories selected | over `recovered_pct` (10) | over `action_pct` (20) |
| `cost` | any day's model cost, and the month's projection: month to date + the 7-day daily mean x the days left in the month, today included | a day over `day_usd` (0.50) | projection over `month_usd` (7.00) |
| `feeds` | configured feeds. Down on a day: no row for the feed in that day's run | down on some day, seen on the latest day | down on the latest day, or nothing new on any of the 7 days |
| `failed_runs` | finished runs on `main`, by workflow, except `guard` (its refusals are normal). Bad: `failure`, `timed_out`, `startup_failure`. `cancelled` and `skipped` runs are ignored | a workflow had a bad run and its newest run is good | a workflow's newest run is bad |
| `punctual` | days on which `morning` or `digest` had no `workflow_dispatch` run created within `within_minutes` (15) of `at` (06:57). Days before the first such `morning` run ever are not counted | 1 | 2; also when there has never been one |
| `workflows` | workflows GitHub reports in any state but `active` | never | 1 or more |
| `flaky` | tests that failed and then passed on the same commit in `ci` | 1 test, once | the same test `action` (2) times or more |
| `tokens` | dates in `[tokens.dates]` | nearest within `recovered_days` (30) | nearest within `action_days` (14), or past. An empty date is `unknown`, unless another date already needs action or is near |

**Text.** `section(results, today)` returns Markdown. Its first line is the marker `<!-- health:<ISO year>-W<ISO week, 2 digits> -->` of `today`; the next is `Health, <first day> to <last day>: <a> need action, <r> recovered, <u> unknown, <f> fine` with dates like `28 Dec`. Then, each only when it has entries, the headings `Needs action`, `Recovered`, `Couldn't check`, with one line per result: `- **<title>**: <text> First: <action>` and a link to that check's part of docs/runbook.md. The last line is `Fine: <titles, comma separated>`, or no such line when none is. Names that come from outside (test names, workflow names) go through `digest.safe`. The flaky line names at most 5 tests, then `and <n> more`.

**Digest.** On a Monday in IST, `digest_cli.build(now, data)` always includes the section, so it always posts. A failure to build it becomes the marker line plus `Health: couldn't be built (<error type>). Check the digest run.`, and the rest of the digest still goes out. On other days there is no section. GitHub refuses a comment over 65,536 characters, so `digest_cli.fit(text)` cuts a longer digest than 60,000 at a line end and adds the line `Cut: this digest was too long for one comment.`; `main` posts what it returns. `digest.yml` runs one at a time (`concurrency` group `digest`, nothing cancelled). `digest.yml` checks out the `data` branch, read only, to `data`.

**A missing report.** `python -m ops.health_cli posted` runs in `morning.yml`, as its own job `report`. On a Tuesday (IST) it looks for yesterday's marker in a comment by `github-actions[bot]` on the digest issue and prints `ok <Monday>` (exit 0), or `health-report-missing <Monday>` (exit 1), or `health-report-unknown <Monday>` (exit 1) when the comments can't be read. On other days, and for a Monday before `[report] first`, it prints `nothing due` (exit 0). The job runs only when `DAILY_LIVE` is `true`, holds no secret, and does not hold up the `ping` job.

**Runbook.** docs/runbook.md has one `## <title>` heading per check.

**CI on main.** `ci.yml` also runs on every push to `main`, with every job on. Its new job `worker` runs `node --test` on `scheduler/*.test.mjs`: on a push to `main`, and on a pull request that changes `scheduler/` or `ci.yml`. A run for a push to `main` is never cancelled by a later one.
