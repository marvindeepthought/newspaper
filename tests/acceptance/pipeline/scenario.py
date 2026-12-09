"""Fixture builder and CLI runner for the pipeline acceptance tests (issue T1).

Black-box: everything here goes through the contract in pipeline/README.md, the
`python -m pipeline run` CLI, its recorded-reply format and its run-folder files.
Nothing imports a stage.

Fixtures are synthetic: made-up words on a made-up host (news.example.test),
never fetched article text (the repo is public). The CLI runs as a subprocess
with --replies and --pages, so it is offline by contract; on top of that the
subprocess starts with inet sockets and DNS blocked, no API key and dead proxies,
so any network attempt fails the run instead of reaching a host.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[3]

# Fixed clock: 05:07 IST on 11 Dec 2026, the edition's nominal start.
NOW = "2026-12-11T05:07:00+05:30"
DATE = "2026-12-11"
YESTERDAY = "2026-12-10"

SOURCE_NAME = "Test Wire"
SOURCE_ID = "test-wire"  # README: name lower-cased, non-alphanumeric runs replaced by "-"
HOST = "news.example.test"
MODEL = "claude-haiku-5-5"

# Plain words with no digits, so no synthetic text looks like a number or a fact.
VOCAB = (
    "river stone lamp garden window harbour meadow lantern pebble orchard "
    "valley cedar bridge willow candle pocket ribbon saddle thimble quarry "
    "marble feather basket timber anchor ladder kettle hollow compass velvet"
).split()

# Run inside the subprocess before the CLI: no inet sockets, no DNS.
_OFFLINE_LAUNCHER = """
import runpy, socket, sys

def _blocked(*args, **kwargs):
    raise OSError("network blocked: acceptance tests run offline")

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex

def _guard(sock):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        _blocked()

def connect(self, address):
    _guard(self)
    return _connect(self, address)

def connect_ex(self, address):
    _guard(self)
    return _connect_ex(self, address)

socket.socket.connect = connect
socket.socket.connect_ex = connect_ex
socket.create_connection = _blocked
socket.getaddrinfo = _blocked
socket.gethostbyname = _blocked
socket.gethostbyname_ex = _blocked

module = sys.argv[1]
sys.argv = [module] + sys.argv[2:]
runpy.run_module(module, run_name="__main__", alter_sys=True)
"""


def words(n: int, offset: int = 0) -> str:
    """`n` synthetic words; `offset` varies them between stories."""
    return " ".join(VOCAB[(offset + i) % len(VOCAB)] for i in range(n))


def story_id(url: str) -> str:
    """README: first 16 hex characters of the SHA-256 of the canonical URL of the earliest item.
    The fixture URLs are already canonical (lower-case scheme and host, no query, fragment or trailing slash)."""
    return hashlib.sha256(url.encode()).hexdigest()[:16]


@dataclass
class Story:
    """One feed item that the recorded cluster reply makes its own cluster, plus its recorded replies."""

    key: str
    topic: str = "India"
    score: int = 8
    excluded: bool = False
    continues: str | None = None
    new_fact: str | None = None
    rss_words: int = 60  # words in the RSS description (the fallback body)
    rss_text: str | None = None  # overrides rss_words
    page_text: str | None = None  # writes <pages>/<story id>.html when set
    published: datetime | None = None
    summary_words: int = 60

    @property
    def url(self) -> str:
        return f"https://{HOST}/story/{self.key}"

    @property
    def id(self) -> str:
        return story_id(self.url)

    @property
    def title(self) -> str:
        return f"Synthetic report {self.key}"

    @property
    def reason(self) -> str:
        return f"Synthetic reason for {self.key}"

    def rss(self, offset: int) -> str:
        return self.rss_text if self.rss_text is not None else words(self.rss_words, offset)


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str

    def describe(self) -> str:
        return f"exit {self.returncode}\nstdout:\n{self.stdout[-2000:]}\nstderr:\n{self.stderr[-4000:]}"


def offline_env(tmp: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ANTHROPIC")}
    dead = "http://127.0.0.1:9"
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        env[name] = dead
        env[name.lower()] = dead
    env["NO_PROXY"] = ""
    env["no_proxy"] = ""
    env["PYTHONPATH"] = str(ROOT)
    env["TZ"] = "UTC"  # a fixed zone that isn't IST, so a local-date bug shows
    env["HOME"] = str(tmp / "home")
    return env


def run_module(module: str, args: list[str], cwd: Path) -> Result:
    """Run `python -m <module> <args>` offline, as the CLI is run in production."""
    cwd.mkdir(parents=True, exist_ok=True)
    (cwd / "home").mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _OFFLINE_LAUNCHER, module, *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=offline_env(cwd),
        timeout=300,
    )
    return Result(proc.returncode, proc.stdout, proc.stderr)


def reply_file(prompt_version: str, reply: dict[str, Any], request_id: str,
               input_tokens: int = 1000, output_tokens: int = 200) -> dict[str, Any]:
    """README "Recorded replies": the reply JSON as text, in the API's message shape."""
    return {
        "prompt_version": prompt_version,
        "model": MODEL,
        "response": {
            "content": [{"type": "text", "text": json.dumps(reply)}],
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        },
        "request_id": request_id,
    }


def summary_reply(story: Story, offset: int) -> dict[str, Any]:
    return {
        "headline": words(6, offset),
        "summary": words(story.summary_words, offset + 3),
        "why": words(20, offset + 7),
    }


def edition_story(key: str, offset: int) -> dict[str, Any]:
    """A schema-valid story for a fixture edition (yesterday's)."""
    url = f"https://{HOST}/story/{key}"
    return {
        "id": story_id(url),
        "headline": words(6, offset),
        "summary": words(60, offset + 3),
        "why": words(20, offset + 7),
        "topic": "India",
        "score": 8,
        "is_update": False,
        "sources": [{"name": SOURCE_NAME, "url": url}],
    }


@dataclass
class Scenario:
    """One edition's inputs under `tmp`, laid out as the README says production does."""

    tmp: Path
    stories: list[Story]
    now: str = NOW
    date: str = DATE
    cluster_usage: tuple[int, int] = (1000, 200)  # (input, output) tokens recorded on cluster-0
    yesterday: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.feeds = self.tmp / "feeds"
        self.replies = self.tmp / "replies"
        self.pages = self.tmp / "pages"
        self.editions = self.tmp / "editions"
        self.dump = self.tmp / "dump"
        self.runs = self.tmp / "runs"
        self.out = self.runs / self.date / "v1"
        self.sources = self.tmp / "sources.yaml"

    # --- inputs ----------------------------------------------------------------------

    def write(self) -> Scenario:
        for d in (self.feeds, self.replies, self.pages, self.editions, self.runs):
            d.mkdir(parents=True, exist_ok=True)
        self.sources.write_text(
            "feeds:\n"
            f'  - {{name: {SOURCE_NAME}, topic: india, url: "https://{HOST}/feed.rss"}}\n',
            encoding="utf-8",
        )
        self._write_feed()
        self._write_replies()
        for s in self.stories:
            if s.page_text is not None:
                (self.pages / f"{s.id}.html").write_text(
                    f"<html><body><p>{escape(s.page_text)}</p></body></html>\n", encoding="utf-8"
                )
        if self.yesterday:
            edition = {
                "schema_version": 1,
                "edition_date": YESTERDAY,
                "edition_version": 1,
                "published_at": "2026-12-10T05:30:00+05:30",
                "stories": self.yesterday,
            }
            (self.editions / f"{YESTERDAY}.v1.json").write_text(json.dumps(edition, indent=2), encoding="utf-8")
        return self

    def _write_feed(self) -> None:
        base = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # 17:30 IST on 10 Dec: inside the window
        items = []
        for i, s in enumerate(self.stories):
            when = s.published or base + timedelta(minutes=i)
            items.append(
                "    <item>\n"
                f"      <title>{escape(s.title)}</title>\n"
                f"      <link>{s.url}</link>\n"
                f'      <guid isPermaLink="true">{s.url}</guid>\n'
                f"      <description>{escape(s.rss(i))}</description>\n"
                f"      <pubDate>{format_datetime(when)}</pubDate>\n"
                "    </item>\n"
            )
        (self.feeds / f"{SOURCE_ID}.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0">\n  <channel>\n'
            f"    <title>{SOURCE_NAME}</title>\n    <link>https://{HOST}/</link>\n"
            "    <description>Synthetic feed for tests</description>\n"
            + "".join(items)
            + "  </channel>\n</rss>\n",
            encoding="utf-8",
        )

    def _write_replies(self) -> None:
        clusters = {"clusters": [{"urls": [s.url]} for s in self.stories]}
        inp, outp = self.cluster_usage
        self._reply("cluster-0.json", reply_file("cluster_v1", clusters, "req_cluster_0", inp, outp))
        by_id = sorted(self.stories, key=lambda s: s.id)  # README: sorted by cluster id, batches of 15
        for n in range(0, len(by_id), 15):
            batch = by_id[n : n + 15]
            scores = {
                "scores": [
                    {
                        "cluster_id": s.id,
                        "topic": s.topic,
                        "score": s.score,
                        "excluded": s.excluded,
                        "reason": s.reason,
                        "continues": s.continues,
                        "new_fact": s.new_fact,
                    }
                    for s in batch
                ]
            }
            self._reply(f"score-{n // 15}.json", reply_file("score_v1", scores, f"req_score_{n // 15}"))
        for i, s in enumerate(self.stories):
            self._reply(
                f"summarise-{s.id}.json",
                reply_file("summarise_v1", summary_reply(s, i), f"req_summarise_{s.key}"),
            )

    def _reply(self, name: str, body: dict[str, Any]) -> None:
        (self.replies / name).write_text(json.dumps(body, indent=2), encoding="utf-8")

    # --- running -----------------------------------------------------------------------

    def args(self, *extra: str, now: str | None = None, out: Path | None = None) -> list[str]:
        return [
            "run",
            "--now", now or self.now,
            "--sources", str(self.sources),
            "--feeds", str(self.feeds),
            "--replies", str(self.replies),
            "--pages", str(self.pages),
            "--editions", str(self.editions),
            "--out", str(out or self.out),
            *extra,
        ]

    def run(self, *extra: str, now: str | None = None) -> Result:
        return run_module("pipeline", self.args(*extra, now=now), cwd=self.tmp / "cwd")

    # --- outputs -------------------------------------------------------------------------

    def published(self) -> list[Path]:
        """Editions this run published (README: published means <editions>/<date>.v<n>.json exists)."""
        return sorted(self.editions.glob(f"{self.date}.v*.json"))

    def jsonl(self, name: str) -> list[dict[str, Any]]:
        path = self.out / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def log(self, stage: str) -> list[dict[str, Any]]:
        return [row for row in self.jsonl("log.jsonl") if row.get("stage") == stage]

    def state(self, stage: str) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.out / "state" / f"{stage}.json").read_text(encoding="utf-8"))
        return loaded

    def summary_line(self) -> str:
        path = self.out / "summary.txt"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def word_count(text: str) -> int:
    return len(text.split())


def flatten_text(value: Any) -> str:
    """Every string in a request's system or messages, joined, whatever block shape it uses."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(flatten_text(v) for v in value)
    if isinstance(value, dict):
        return "\n".join(flatten_text(v) for v in value.values())
    return ""


SOURCE_BLOCK = re.compile(r'<source name="([^"]*)">(.*?)</source>', re.DOTALL)
