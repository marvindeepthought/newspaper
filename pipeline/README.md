# Pipeline contract (issue H4)

🆕 The black-box contract T1's acceptance tests run against, and every pipeline issue builds into. Source: TDD §2, §4, §6, §7, §11. A change here is a spec change (his OK).

## CLI

```
python -m pipeline run --now <ts> --feeds <dir> [--editions <dir>] [--replies <dir>] [--health <file>] --out <dir> [--rerun] [--from <stage>] [--dump-requests <dir>] [--kill-after <stage>]
```

| Flag | Meaning |
| --- | --- |
| `--now <ts>` | The run's clock, ISO time with offset (e.g. `2026-12-11T05:07:00+05:30`). The edition date is the IST date of `<ts>`; the fetch window is the 24 hours before 05:07 IST on that date, so a late run or retry gets the same window. |
| `--feeds <dir>` | Feed files, one per source in `config/sources.yaml`, named `<source-id>.xml`. In production the fetch stage fills it; tests pass recorded feeds. |
| `--editions <dir>` | Published edition files, named `<date>.v<n>.json` (the `data` branch's `editions/` in production; a fixture folder in tests). The run reads the highest version of the previous IST date's file there: its stories (id and headline) are given to score, which names any cluster that continues one (`continues`, `new_fact`), and to summarise as hidden context. Select then drops a continuing story with no new fact and keeps one with a new fact as an update. No file for that date, or no `--editions` flag, means no continuing stories; production always passes it. The run never writes here; publish does, after validate. |
| `--replies <dir>` | Recorded model replies (format below). With it, a call with no matching reply is an error, never a live call. Without it (production only), calls go to the API through the meter. |
| `--health <file>` | Per-feed consecutive failure counts (see Alert output). |
| `--out <dir>` | The run folder (layout below). Existing state there is reused (resume rules, TDD §6). |
| `--rerun` | Without it the run is version 1 and `--out` is its folder. With it, `--out` names the latest version's folder (`.../v<n>/`); the run writes `.../v<n+1>/`, copying the reused state (fetch, cluster and score by default) into its own folder and redoing select onward. The edition date always comes from `--now`. |
| `--from <stage>` | With `--rerun`: redo from this stage instead. |

The meter (TDD §5) charges the run cap from this run's `cost.jsonl`, and the month cap from every `cost.jsonl` under `<out>/../../` (the runs folder) for dates in the same month. It reserves before each call from a local token estimate and records the reply's real usage.
| `--dump-requests <dir>` | Tests only: write each model request there (see Recorded replies). |
| `--kill-after <stage>` | Tests only: stop right after this stage as a crash would (no final summary), to test resume. |

Stage names, in order: `fetch`, `cluster`, `score`, `select`, `full_text`, `thin_check`, `summarise`, `validate`, `publish`. Each is a typed function in `pipeline/stages.py` taking and returning the pydantic models in `pipeline/models.py`.

## Recorded replies

One JSON file per model call in `<replies>/`. Files are named from things a test can know before any prompt exists, never from a hash of the prompt, so a prompt edit doesn't invalidate fixtures:

| Stage | File | One call covers | Reply JSON (the model's structured output) |
| --- | --- | --- | --- |
| cluster | `cluster-<n>.json` | fetch items in order, in chunks of 200, `<n>` from 0 | `{"clusters": [{"urls": ["<item url>", ...]}]}`; every item URL appears once |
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

Recordings for evals are made only by `dev-run.yml` with the test key (TDD §12); acceptance fixtures may be written by hand. With `--replies`, a call with no file is an error, never a live call. The meter charges the recorded `usage`, so cost tests need no network.

`--dump-requests <dir>` (tests only) writes each request the run would send, under the same file name, holding `{"model", "system", "messages"}`, so a test can check what the model was shown (criterion 6: fetched text sits only inside the source block). Production never uses it: requests contain article text, and the run folder is public.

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
                            "usd", "request_id"}
  edition.json              the assembled edition (after validate)
  summary.txt               one line: "ok <n> stories" or the failure reason (below)
```

Log lines: select writes one line for every cluster, with `kept` true or false and `decision` one of `kept`, `update` (kept as a continuing story with a new fact), `excluded`, `threshold`, `no_new_fact`, `sports_cap`, `topic_cap`, `cap`. Thin_check writes `thin_source` for each story it drops. `topic` and `score` are null on lines from stages before score. `reason` is the model's one-line reason for scored clusters, else a short reason made in code.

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
| 5 | `source-down: <source ids>` | a feed failed 3 runs in a row (after publishing) |
| 1 | `error: <exception type>: <message>` | anything else |

The health checks (thin, source-down) run inside the run after publishing; there is no separate health CLI. When several apply, the first row in this order wins: 2, 3, 4, 1, 5, 6, 0. An edition that is both thin and has a source down exits 5 and names both: `source-down: <ids>; thin <n> stories`. A feed has failed in a run when its `<source-id>.xml` is missing or doesn't parse. Consecutive failures per feed are kept in the `--health` file (`{"<source id>": <count>}`; `data/runs/feed-health.json` in production, absent means all zero), which the run updates.

The workflow copies `summary.txt` to the run's summary page, which GitHub's failure email links to.

## Watchdog

`python -m ops.watchdog --now <ts> --data <dir> --site <base-url>` (script built in P9, scheduled by O3's `watchdog.yml` at 06:11 and 07:11 IST):

- `--data <dir>`: a checkout of the `data` branch; it reads `runs/<date>/` for today's IST date.
- `--site <base-url>`: where the edition is served (`https://<project>.pages.dev` in production; tests pass a `file://` folder URL, since CI has no network). It reads `<base-url>/editions/<date>.json`.
- Before 07:11 IST: exit 1 with `missing-run <date>` if no `runs/<date>/v*/` folder exists.
- From 07:11 IST: also exit 1 with `missing-edition <date>` if the edition is not live, meaning the URL doesn't return a JSON edition whose `edition_date` is today.
- Otherwise exit 0 with `ok <date>`. It prints one line on stdout either way.
