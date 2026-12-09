# Pipeline contract (issue H4)

🆕 The black-box contract T1's acceptance tests run against, and every pipeline issue builds into. Source: TDD §2, §4, §6, §7, §11. A change here is a spec change (his OK).

## CLI

```
python -m pipeline run --now <ts> --feeds <dir> [--editions <dir>] --replies <dir> --out <dir> [--rerun] [--from <stage>] [--kill-after <stage>]
```

| Flag | Meaning |
| --- | --- |
| `--now <ts>` | The run's clock, ISO time with offset (e.g. `2026-12-11T05:07:00+05:30`). The edition date is the IST date of `<ts>`; the fetch window is the 24 hours before 05:07 IST on that date, so a late run or retry gets the same window. |
| `--feeds <dir>` | Feed files, one per source in `config/sources.yaml`, named `<source-id>.xml`. In production the fetch stage fills it; tests pass recorded feeds. |
| `--editions <dir>` | Published edition files, named `<date>.v<n>.json` (the `data` branch's `editions/` in production; a fixture folder in tests). The run reads the highest version of the previous IST date's file there: its stories drive the continuing-story rule in select and are yesterday's headlines given to summarise as hidden context. No file for that date, or no `--editions` flag, means no continuing stories; production always passes it. The run never writes here; publish does, after validate. |
| `--replies <dir>` | Recorded model replies (format below). With a replies dir, a call with no matching reply is an error, never a live call. Without one (production only), calls go to the API through the meter. |
| `--out <dir>` | The run folder (layout below). Existing state there is reused (resume rules, TDD §6). |
| `--rerun` | `--out` names the previous version's folder (`.../v<n>/`). The run writes the next version to the sibling `.../v<n+1>/`, reusing fetch, cluster and score from `v<n>` by default and redoing select onward. |
| `--from <stage>` | With `--rerun`: redo from this stage instead. |
| `--kill-after <stage>` | Tests only: stop right after this stage as a crash would (no final summary), to test resume. |

Stage names, in order: `fetch`, `cluster`, `score`, `select`, `full_text`, `thin_check`, `summarise`, `validate`, `publish`. Each is a typed function in `pipeline/stages.py` taking and returning the pydantic models in `pipeline/models.py`.

## Recorded replies

One JSON file per model call in `<replies>/`, named `<stage>-<key>.json`, where `<key>` is the first 16 hex characters of the SHA-256 of the request's canonical JSON (model, system, messages, output schema; keys sorted, no whitespace). The file holds:

```json
{
  "prompt_version": "score_v1",
  "model": "claude-haiku-5-5",
  "request_key": "<16 hex>",
  "response": {"content": [...], "stop_reason": "end_turn", "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}},
  "request_id": "req_..."
}
```

`response` is the API's message object as returned (structured output in `content`). Recordings are made only by `dev-run.yml` with the test key and committed with the prompt version that made them (TDD §12). A test whose recording is missing fails, because a missing reply is an error.

## Run folder

```
<out>/                      = data/runs/<date>/v<version>/ in production
  state/<stage>.json        fetch, cluster, select: the stage's output model as JSON; final once written
  score.jsonl               one Score per line, appended as each call returns
  summary.jsonl             one Summary per line, appended as each call returns
  log.jsonl                 one line per item, cluster and decision: {"stage", "id", "decision", "reason", ...}
  cost.jsonl                one line per model call: {"stage", "prompt_version", "model", "input_tokens",
                            "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
                            "usd", "request_id"}
  edition.json              the assembled edition (after validate)
  summary.txt               one line: "ok <n> stories" or the failure reason (below)
```

Full article text never goes in the run folder (the repo is public, TDD §6); it lives in a 3-day Actions artifact.

## Alert output

The run's exit code and `summary.txt` carry every alert (TDD §11):

| Exit | `summary.txt` starts with | When |
| --- | --- | --- |
| 0 | `ok <n> stories` | published, 5 or more stories |
| 0 | `thin <n> stories` | published with fewer than 5; the health step then fails the workflow to send the email |
| 2 | `cost-cap <run or month>: $<spent> + $<reserved> > $<cap>` | the meter refused a call |
| 3 | `invalid: <first schema error>` | validate failed; nothing published |
| 4 | `empty: 0 stories` | nothing to publish |
| 5 | `source-down: <source ids>` | a feed failed 3 runs in a row (after publishing) |
| 1 | `error: <exception type>: <message>` | anything else |

When several apply, the first row in this order wins: 2, 3, 4, 1, 5, then thin, then ok. A source-down alert is written only after publishing, so an edition that is both thin and has a source down exits 5 and names both (`source-down: <ids>; thin <n> stories`).

The workflow copies `summary.txt` to the run's summary page, which GitHub's failure email links to.

## Watchdog

`python -m ops.watchdog --now <ts> --data <dir> --site <base-url>` (script built in P9, scheduled by O3's `watchdog.yml` at 06:11 and 07:11 IST):

- `--data <dir>`: a checkout of the `data` branch; it reads `runs/<date>/` for today's IST date.
- `--site <base-url>`: where the edition is served (`https://<project>.pages.dev` in production; tests pass a `file://` folder URL, since CI has no network). It reads `<base-url>/editions/<date>.json`.
- Before 07:11 IST: exit 1 with `missing-run <date>` if no `runs/<date>/v*/` folder exists.
- From 07:11 IST: also exit 1 with `missing-edition <date>` if the edition is not live, meaning the URL doesn't return a JSON edition whose `edition_date` is today.
- Otherwise exit 0 with `ok <date>`. It prints one line on stdout either way.
