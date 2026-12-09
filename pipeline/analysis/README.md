# Usage analysis contract (issue P10)

Reads the app's export files and computes the PRD section 8.3 and 8.4 measures. The verdict on 1 Jan comes from this script (TDD section 5). Contract only for now: every function raises `NotImplementedError` until P10's build step.

**Never commit a real export.** The repo is public. Tests use `app/tests/fixtures/stats/events.jsonl` (synthetic) or files they write to a temp folder.

## Input

An export file is JSON Lines: one event per line, oldest first, exactly as the app's Export writes it (`app/tests/README.md`, Events):

```json
{"event_id": "<uuid>", "install_id": "<uuid>", "app_version": "0.0.0", "edition_date": "2026-12-11" | null,
 "device_time": "...", "time_zone": "Asia/Kolkata", "online": true, "standalone": false, "theme": "light",
 "name": "card_shown", "ts": 1796959200000, "fields": { ... }}
```

Several files may overlap (each export holds every stored event). They are merged and each `event_id` counted once. An identical repeat is dropped; the same `event_id` with a different row, a line that isn't a JSON object, or a row without `event_id`, `name` or `ts` raises `AnalysisError`. Blank lines are skipped.

`interventions.md` (repo root) is the optional second input: its table rows count when the Stage cell says `counted: N`; rows saying `not counted` don't.

## Python API (`pipeline.analysis`)

| Name | Signature | Returns |
| --- | --- | --- |
| `load_events` | `(paths: Sequence[Path]) -> list[EventRecord]` | merged, de-duplicated events sorted by `ts`, then `event_id` |
| `compute_stats` | `(events, today: str) -> Stats` | the stats screen's numbers; same keys and values as `computeStats` in `app/src/stats.ts`, so on the shared fixture it equals `expected.json`'s `stats` with its `today` |
| `drop_off_points` | `(events) -> dict[str, int]` | edition date → `position` of the last `card_shown`, for opened, unfinished mornings |
| `verdict` | `(stats: Stats) -> "keep" \| "tune" \| "stop"` | PRD 8.4: stop if opened < 10; keep if opened ≥ 15, finished/opened ≥ 0.7 and median ≤ 10; else tune |
| `count_interventions` | `(path: Path, since: date \| None = None, until: date \| None = None) -> int` | counted rows, Date cell within `since`..`until` inclusive |
| `build_report` | `(paths, today, interventions=None, since=None, until=None) -> Report` | all of the above |

Constants: `DAYS = 21`, `GAP_CAP_MS = 120000`. Types: `EventRecord`, `Stats`, `Dot`, `DotState`, `Verdict`, `Report` (TypedDicts and Literals in `usage.py`). Errors: `AnalysisError`.

Definitions (shared with `computeStats`): mornings are keyed by each event's `edition_date` (events with none are ignored for mornings). Opened: a `card_shown` that date. Finished: an `end_card_shown` after the first `card_shown`. Minutes: the sum of gaps between consecutive events of that date, in `ts` order, from the first `card_shown` to the `end_card_shown`, each gap capped at 2 minutes; the median is over finished mornings, rounded to one decimal. Dots: 21 from the first edition date; after `today` they are `upcoming`. `earliest_event_date` and `last_export_date` are IST dates of `ts`.

## CLI

```
python -m pipeline.analysis <export.jsonl> [<export.jsonl> ...] [--today YYYY-MM-DD] [--interventions interventions.md] [--since YYYY-MM-DD] [--until YYYY-MM-DD]
```

Prints one JSON object (`Report`) to stdout and exits 0:

| Key | Meaning |
| --- | --- |
| `files` | the paths read, in order |
| `events` | events after de-duplication |
| `duplicates_dropped` | identical repeats dropped |
| `today` | the IST date used (`--today`, default today's IST date) |
| `stats` | `Stats` as above |
| `minutes_per_edition` | finished edition date → minutes (unrounded) |
| `drop_off` | `drop_off_points` |
| `run_complete` | `today` is on or after the 21st dot |
| `verdict` | `keep`, `tune` or `stop` |
| `prediction_met` | `finished_editions` ≥ 18 |
| `interventions` | counted rows, or `null` without `--interventions` |

A missing file or an `AnalysisError` prints one line to stderr and exits 1. No network, no model call.
