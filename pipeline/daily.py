"""Helpers for `.github/workflows/daily.yml` (issue O2; TDD sections 6, 10 and 11; pipeline/README.md,
"Daily workflow (`daily.yml`), issue O2"). This docstring is the unit contract `pipeline/tests/test_daily.py`
is written from.

CLI: `python -m pipeline.daily <command> ...`

`plan --now <ts> --data <dir> --site <base-url> [--rerun]`
    Decides what the `publish` job does. Prints `key=value` lines on stdout (`action`, `date`,
    `out`, `reason`), nothing else, for the workflow to append to `$GITHUB_OUTPUT`; exit 0.
    - `date`: the IST date of `--now` (an ISO time with an offset; none is a usage error, exit 2).
    - Without `--rerun`: `action=skip` when today's edition is live, meaning
      `pipeline.watchdog.edition_live(pipeline.watchdog.edition_url(site, date), date)` is true (the
      6:07 rule; also applies to the 5:07 run and a dispatched `run`). Otherwise `action=run`, with
      `out` the newest existing `<data>/runs/<date>/v<n>/` (n as `pipeline.run.version_of` accepts),
      or `<data>/runs/<date>/v1/` when none exists (resume, TDD section 6).
    - With `--rerun`: never skips; `out` is the newest existing `v<n>/` folder. No folder for the
      date is a usage error (exit 2, `nothing to rerun for <date>`).
    - `--site` takes `https://` or `file://` only (as the watchdog). A failed live check is "not
      live", never an error.
    On `skip`, `out` is empty.

`dry-run-fixtures --out <dir>`
    Writes a synthetic, self-consistent day for the dry-run job, offline by contract: `now.txt`
    (DRY_RUN_NOW), `sources.yaml` (one made-up feed on `news.example.test`), `feeds/<source-id>.xml`,
    `replies/` (cluster, score and summarise files in the README "Recorded replies" format),
    `pages/<story id>.html` and `editions/<yesterday>.v1.json`. Made-up words only, never fetched
    text. `python -m pipeline run` on them with `--replies` and `--pages` publishes at least 5 stories
    and exits 0. `<dir>` must not exist or be empty (else exit 2).

`dry-run-data --out <dir>`
    Creates `<dir>/origin.git` (a bare repo with an orphan `data` branch whose root commit is empty)
    and `<dir>/data/`, a clone on branch `data` with `origin` pointing at it and yesterday's edition
    from `<dir>/editions/` committed and pushed, so `pipeline.datawriter` can run against it as it
    does against the real branch. Never touches any other remote. The clone's own git config holds
    the bot identity, so the writer needs no global git config. Either folder already existing, or no
    `<dir>/editions/`, is a usage error (exit 2).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from pipeline.fetch import IST
from pipeline.run import RerunError, version_of
from pipeline.watchdog import edition_live, edition_url

DRY_RUN_NOW = "2026-12-11T05:07:00+05:30"
EXIT_OK = 0
EXIT_USAGE = 2

_SCHEMES = ("https", "file")

# The identity the workflow commits as; the dry-run clone uses it too.
BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


class UsageError(Exception):
    """A bad argument or input folder: exit 2 with the message on stderr."""


# ---------------------------------------------------------------- plan


def ist_date(now: datetime) -> date:
    """The IST date of an offset-aware `now`."""
    return now.astimezone(IST).date()


def _now(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--now must be an ISO time with an offset: {text!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError(f"--now must be an ISO time with an offset: {text!r}")
    return parsed


def newest_version(day_folder: Path) -> Path | None:
    """The `v<n>/` folder with the highest n directly in `day_folder`, or None."""
    if not day_folder.is_dir():
        return None
    best: tuple[int, Path] | None = None
    for p in day_folder.iterdir():
        if not p.is_dir():
            continue
        try:
            n = version_of(p)
        except RerunError:
            continue
        if best is None or n > best[0]:
            best = (n, p)
    return best[1] if best else None


def plan(now: datetime, data: Path, site: str, rerun: bool) -> dict[str, str]:
    """The `plan` command's answer (module docstring). Reads only. Raises UsageError."""
    if urlsplit(site).scheme not in _SCHEMES:
        raise UsageError(f"--site must be an https:// or file:// URL: {site!r}")
    day = ist_date(now)
    folder = data / "runs" / day.isoformat()
    newest = newest_version(folder)
    answer = {"action": "run", "date": day.isoformat()}
    if rerun:
        if newest is None:
            raise UsageError(f"nothing to rerun for {day.isoformat()}")
        return {**answer, "out": f"{newest}/", "reason": f"rerun after {newest.name}"}
    if edition_live(edition_url(site, day), day):
        return {**answer, "action": "skip", "out": "", "reason": f"edition {day.isoformat()} already live"}
    if newest is None:
        return {**answer, "out": f"{folder / 'v1'}/", "reason": "first run of the day"}
    return {**answer, "out": f"{newest}/", "reason": f"resume in {newest.name}"}


# ---------------------------------------------------------------- dry-run fixtures

SOURCE_NAME = "Dry Run Wire"
SOURCE_ID = "dry-run-wire"  # README: the name lower-cased, non-alphanumeric runs replaced by "-"
HOST = "news.example.test"
MODEL = "claude-haiku-5-5"
TOPICS = ("India", "World", "Business", "Economy", "Tech", "Science")

# Two made-up vocabularies with no word in common: summaries, headlines and RSS text use the first,
# the offline pages the second, so no committed file holds a 20-word run of "fetched" page text (the
# writer's article-text check). Plain words, no digits, so nothing looks like a number or a fact.
WORDS = (
    "river stone lamp garden window harbour meadow lantern pebble orchard "
    "valley cedar bridge willow candle pocket ribbon saddle thimble quarry "
    "marble feather basket timber anchor ladder kettle hollow compass velvet"
).split()
PAGE_WORDS = (
    "amber brook copper dune ember fern glacier heron iris juniper kelp "
    "lichen maple nectar opal prairie quill reed sorrel tundra umber vine "
    "wren yarrow zephyr birch clover dahlia egret fennel"
).split()


def words(n: int, offset: int = 0, vocab: Sequence[str] = WORDS) -> str:
    """`n` made-up words from `vocab`, starting at `offset`."""
    return " ".join(vocab[(offset + i) % len(vocab)] for i in range(n))


def story_url(key: str) -> str:
    return f"https://{HOST}/story/{key}"


def story_id(url: str) -> str:
    """README: the first 16 hex characters of the SHA-256 of the canonical URL (these are canonical)."""
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def reply_file(prompt_version: str, reply: dict[str, Any], request_id: str) -> dict[str, Any]:
    """README "Recorded replies": the reply JSON as text, in the API's message shape."""
    return {
        "prompt_version": prompt_version,
        "model": MODEL,
        "response": {
            "content": [{"type": "text", "text": json.dumps(reply)}],
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 200,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        },
        "request_id": request_id,
    }


def _edition_story(key: str, i: int) -> dict[str, Any]:
    url = story_url(key)
    return {
        "id": story_id(url),
        "headline": words(6, i + 11),
        "summary": words(60, i + 13),
        "why": words(20, i + 17),
        "topic": TOPICS[i % len(TOPICS)],
        "score": 8,
        "is_update": False,
        "sources": [{"name": SOURCE_NAME, "url": url}],
    }


def write_fixtures(out: Path) -> None:
    """The `dry-run-fixtures` command (module docstring). Raises UsageError."""
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise UsageError(f"--out {out}: must not exist or be empty")
    today = ist_date(datetime.fromisoformat(DRY_RUN_NOW))
    yesterday = today - timedelta(days=1)
    for sub in ("feeds", "replies", "pages", "editions"):
        (out / sub).mkdir(parents=True, exist_ok=True)
    (out / "now.txt").write_text(DRY_RUN_NOW + "\n", encoding="utf-8")
    (out / "sources.yaml").write_text(
        f'feeds:\n  - {{name: {SOURCE_NAME}, topic: india, url: "https://{HOST}/feed.rss"}}\n', encoding="utf-8"
    )

    keys = [f"dry{i}" for i in range(len(TOPICS))]
    urls = [story_url(k) for k in keys]
    base = datetime(yesterday.year, yesterday.month, yesterday.day, 12, 0, tzinfo=UTC)  # inside the window
    items = []
    for i, (key, url) in enumerate(zip(keys, urls, strict=True)):
        items.append(
            "    <item>\n"
            f"      <title>Dry run report {escape(key)}</title>\n"
            f"      <link>{url}</link>\n"
            f'      <guid isPermaLink="true">{url}</guid>\n'
            f"      <description>{escape(words(60, i))}</description>\n"
            f"      <pubDate>{format_datetime(base + timedelta(minutes=i))}</pubDate>\n"
            "    </item>\n"
        )
        (out / "pages" / f"{story_id(url)}.html").write_text(
            f"<html><body><p>{escape(words(120, i * 5, PAGE_WORDS))}</p></body></html>\n", encoding="utf-8"
        )
    (out / "feeds" / f"{SOURCE_ID}.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0">\n  <channel>\n'
        f"    <title>{SOURCE_NAME}</title>\n    <link>https://{HOST}/</link>\n"
        "    <description>Synthetic feed for the daily dry run</description>\n"
        + "".join(items)
        + "  </channel>\n</rss>\n",
        encoding="utf-8",
    )

    def reply(name: str, body: dict[str, Any]) -> None:
        (out / "replies" / name).write_text(json.dumps(body, indent=2), encoding="utf-8")

    reply("cluster-0.json", reply_file("cluster_v1", {"clusters": [{"urls": [u]} for u in urls]}, "req_dry_cluster_0"))
    by_id = sorted(range(len(keys)), key=lambda i: story_id(urls[i]))  # README: by cluster id, batches of 15
    for n in range(0, len(by_id), 15):
        scores = [
            {
                "cluster_id": story_id(urls[i]),
                "topic": TOPICS[i],
                "score": 8,
                "excluded": False,
                "reason": f"Synthetic reason for {keys[i]}, band 7 to 8",
                "continues": None,
                "new_fact": None,
            }
            for i in by_id[n : n + 15]
        ]
        reply(f"score-{n // 15}.json", reply_file("score_v1", {"scores": scores}, f"req_dry_score_{n // 15}"))
    for i, url in enumerate(urls):
        summary = {"headline": words(6, i), "summary": words(60, i + 3), "why": words(20, i + 7)}
        reply(f"summarise-{story_id(url)}.json", reply_file("summarise_v1", summary, f"req_dry_summarise_{keys[i]}"))

    edition = {
        "schema_version": 1,
        "edition_date": yesterday.isoformat(),
        "edition_version": 1,
        "published_at": f"{yesterday.isoformat()}T05:30:00+05:30",
        "stories": [_edition_story(f"old{i}", i) for i in range(5)],
    }
    (out / "editions" / f"{yesterday.isoformat()}.v1.json").write_text(json.dumps(edition, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- dry-run data branch


def _git(cwd: Path, *args: str) -> None:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")


def write_data(out: Path) -> None:
    """The `dry-run-data` command (module docstring). Raises UsageError."""
    origin, clone, editions = out / "origin.git", out / "data", out / "editions"
    if not editions.is_dir():
        raise UsageError(f"--out {out}: no editions/ folder (run dry-run-fixtures first)")
    for p in (origin, clone):
        if p.exists():
            raise UsageError(f"--out {out}: {p.name} already exists")
    origin.mkdir(parents=True)
    _git(origin, "init", "-q", "--bare", "-b", "data")
    clone.mkdir()
    _git(clone, "init", "-q", "-b", "data")
    for key, value in (("user.name", BOT_NAME), ("user.email", BOT_EMAIL), ("commit.gpgsign", "false")):
        _git(clone, "config", key, value)
    _git(clone, "remote", "add", "origin", str(origin.resolve()))
    _git(clone, "commit", "-q", "--allow-empty", "-m", "data: orphan root (dry run, issue O2)")
    _git(clone, "push", "-q", "origin", "HEAD:refs/heads/data")
    (clone / "editions").mkdir()
    for f in sorted(editions.glob("*.json")):
        shutil.copyfile(f, clone / "editions" / f.name)
    _git(clone, "add", "--", "editions")
    _git(clone, "commit", "-q", "-m", "data: yesterday's edition (dry run)")
    _git(clone, "push", "-q", "origin", "HEAD:refs/heads/data")
    _git(clone, "fetch", "-q", "origin")
    _git(clone, "branch", "-q", "--set-upstream-to=origin/data", "data")


# ---------------------------------------------------------------- CLI


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.daily", description="Helpers for daily.yml (issue O2).")
    sub = p.add_subparsers(dest="command", required=True)
    pl = sub.add_parser("plan", help="decide what the publish job does")
    pl.add_argument("--now", type=_now, required=True, help="ISO time with offset (the job's start in IST)")
    pl.add_argument("--data", type=Path, required=True, help="the data branch checkout")
    pl.add_argument("--site", required=True, help="where editions are served (https:// or file://)")
    pl.add_argument("--rerun", action="store_true", help="a dispatched rerun: never skip")
    fx = sub.add_parser("dry-run-fixtures", help="write a synthetic day for the dry-run job")
    fx.add_argument("--out", type=Path, required=True, help="folder to write; must not exist or be empty")
    dd = sub.add_parser("dry-run-data", help="make a local bare origin and a data clone under --out")
    dd.add_argument("--out", type=Path, required=True, help="the dry-run-fixtures folder")
    return p


def main(argv: list[str]) -> int:
    """Entry point for `python -m pipeline.daily` (contract above)."""
    args = parser().parse_args(argv)
    try:
        if args.command == "plan":
            for key, value in plan(args.now, args.data, args.site, args.rerun).items():
                print(f"{key}={value}")
        elif args.command == "dry-run-fixtures":
            write_fixtures(args.out)
        else:
            write_data(args.out)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
