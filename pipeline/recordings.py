"""Real recorded replies (issue R1; TDD section 12 "Recorded replies"; contract: pipeline/README.md,
"Real recordings (issue R1)").

The data models below are part of the contract (step 0); the functions are the builder's step 3.

Three parts:

1. **Recorder** (runs inside `dev-run.yml`, live, test key). `RecordingTransport` wraps the live
   transport and writes each reply, stripped to model output, to `<record_dir>/replies/`.
   `finish` then adds the RSS snippets (`feeds/`, `state/`), the manifest and the page-window
   hashes, and runs the 20-word article-text guard against the run's fetched pages
   (`artifacts/<date>/v<n>/full_text.json`, never uploaded). A hit deletes the set and fails.
2. **Import** (agent, after the owner's dispatch). `import_set` checks an unzipped
   `dev-recordings-<attempt>` artifact and copies the committable part to
   `pipeline/tests/fixtures/recorded/real/<edition date>/`.
3. **Prompt check** (CI). `check_prompts` fails when a file in `pipeline/prompts/` has no real
   recording set made by that exact prompt text.

CLI: `python -m pipeline.recordings import <artifact dir> [--to <dir>]` and
`python -m pipeline.recordings check`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import stat
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Literal

import jsonschema
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pipeline import datawriter
from pipeline.eval import leak, split
from pipeline.eval.split import LabelRow
from pipeline.fetch import edition_date, parse_date
from pipeline.ids import canonical_url
from pipeline.meter import MeterError, Transport, Usage, cost_usd, load_prices
from pipeline.models import FeedItem, FetchOutput, FullTextOutput
from pipeline.sources import source_id

ROOT = Path(__file__).resolve().parents[1]
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
# Committed recording sets, one folder per edition date (README, "File layout").
REAL_DIR = Path(__file__).resolve().parent / "tests" / "fixtures" / "recorded" / "real"

FORMAT = 1
STAGES = ("cluster", "score", "summarise")  # the three model steps; a set must hold all three
COST_LIMIT_USD = 0.50  # R1 criterion: the recorded calls together cost under this
WINDOW_HASH_HEX = 16  # page-window hashes keep the first 16 hex characters of SHA-256 (64 bits)

# The only files a set may hold (README, "File layout"). `page-windows.txt` is in the artifact
# only: import uses it and never copies it.
MANIFEST = "manifest.json"
PAGE_WINDOWS = "page-windows.txt"
STATE_FILES = ("fetch.json", "cluster.json", "select.json")


class RecordingError(Exception):
    """A recording set that can't be recorded, imported or trusted. The message names the file and
    the rule, never feed or article words (the repo and the Actions log are public)."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class TextBlock(_Strict):
    type: Literal["text"]
    text: str  # the model's structured output (reply JSON) as text


class RecordedUsage(_Strict):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)


class RecordedResponse(_Strict):
    content: list[TextBlock]  # text blocks only: thinking blocks and their signatures are dropped
    stop_reason: str
    usage: RecordedUsage


class RecordingFile(_Strict):
    """One `replies/<reply name>.json`: the README "Recorded replies" format, nothing more."""

    prompt_version: str
    model: str
    response: RecordedResponse
    request_id: str


class Manifest(_Strict):
    """`manifest.json` of one set (README, "Manifest")."""

    format: Literal[1]
    made_by: Literal["dev-run.yml"]
    run_id: str  # GITHUB_RUN_ID
    run_attempt: str  # GITHUB_RUN_ATTEMPT (the artifact is dev-recordings-<run_attempt>)
    head_sha: str  # GITHUB_SHA: the commit whose code and prompts made the set
    now: datetime  # the run's --now; replay with the same value
    edition_date: date
    model: str
    prompts: dict[str, str]  # prompt version -> SHA-256 hex of the prompt file's bytes at record time
    sources_sha256: str  # SHA-256 of the config/sources.yaml the run read
    replies: dict[str, str]  # reply file name -> prompt version
    cost_usd: float = Field(ge=0)  # recorded usage priced with config/prices.toml (meter.cost_usd)
    complete: bool  # every stage in STAGES made at least one call and the run reached validate
    page_windows: int = Field(ge=0)  # page windows the guard checked against; 0 = no page fetched
    heldout_dropped: int = Field(default=0, ge=0)  # fetched items the held-out filter dropped (fix round 2)


REPLY_STOPS_UNCHECKED = ("refusal", "max_tokens")  # rule 3: a reply text that needn't be JSON
PUBLISHED_PREFIXES = ("ok ", "thin ", "source-down:")  # summary.txt lines of a run that published
SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
PRICES_FILE = ROOT / "config" / "prices.toml"
_HEX = frozenset("0123456789abcdef")


def stage_versions() -> dict[str, str]:
    """`{"cluster": cluster.PROMPT_VERSION, ...}`: each stage's current prompt version. Imported
    here, not at module level, because the stages import `pipeline.llm`, which imports this module."""
    from pipeline import cluster, score, summarise

    return {"cluster": cluster.PROMPT_VERSION, "score": score.PROMPT_VERSION, "summarise": summarise.PROMPT_VERSION}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def window_hash(window: Sequence[str]) -> str:
    """README: the first WINDOW_HASH_HEX hex characters of the SHA-256 of the words joined by one space."""
    return _sha256(" ".join(window).encode("utf-8"))[:WINDOW_HASH_HEX]


def _stage_of(reply_name: str) -> str:
    return reply_name.split("-", 1)[0]


# ----------------------------------------------------------------------------- held-out filter

# The test set's labels and frozen split (E2). Read at call time by `load_heldout`, so the filter
# and import rule 8 always use the same files, and tests can point both at synthetic ones.
HELDOUT_LABELS = ROOT / split.LABELS_PATH
HELDOUT_MANIFEST = ROOT / split.MANIFEST_PATH


def load_heldout(labels_path: Path | None = None, manifest_path: Path | None = None) -> tuple[LabelRow, ...]:
    """The held-out rows (README, "Held-out filter"): `split.load_labels`, `split.load_heldout_ids`
    and `split.halves` on `labels_path` and `manifest_path` (None: `HELDOUT_LABELS` and
    `HELDOUT_MANIFEST`, read now). Raises `RecordingError` naming the file and the exception type
    only, never a title, URL or line of the file, when either can't be read or `split` refuses it."""
    labels_file = HELDOUT_LABELS if labels_path is None else labels_path
    manifest_file = HELDOUT_MANIFEST if manifest_path is None else manifest_path
    try:
        rows = split.load_labels(labels_file)
    except Exception as e:
        raise RecordingError(f"{labels_file.name}: the held-out labels can't be read ({type(e).__name__})") from None
    try:
        ids = split.load_heldout_ids(manifest_file)
    except Exception as e:
        raise RecordingError(f"{manifest_file.name}: the held-out split can't be read ({type(e).__name__})") from None
    try:
        _, held = split.halves(rows, ids)
    except Exception as e:
        raise RecordingError(f"{manifest_file.name}: names held-out ids that {labels_file.name} doesn't hold "
                             f"({type(e).__name__})") from None
    return held


def heldout_filter(rows: Sequence[LabelRow], heldout_ids: frozenset[str]) -> Callable[[FeedItem], bool]:
    """A predicate, true for a fetched item a recording run must drop (README, "Held-out filter"):
    it matches a row of `rows` whose id is in `heldout_ids` by canonical URL or by whole normalised
    title, or import rule 8 (`leak.scan_text`) would flag its title, URL or description for such a
    row (e.g. a held-out title inside a longer title). So a filtered set is never refused by rule 8
    for a fetched item. Dev-half rows never match."""
    held = [r for r in rows if r.id in heldout_ids]
    urls: set[str] = set()
    for row in held:
        try:
            urls.add(canonical_url(row.url))
        except ValueError:
            continue  # a row URL that can't be canonicalised is still matched by scan_text below
    titles = {t for t in (leak.normalise_title(r.title) for r in held) if t}

    def drop(item: FeedItem) -> bool:
        if not held:
            return False
        try:
            if canonical_url(item.url) in urls:
                return True
        except ValueError:
            pass
        if leak.normalise_title(item.title) in titles:
            return True
        return any(leak.scan_text(Path(f"{field}.txt"), text, held)
                   for field, text in (("title", item.title), ("url", item.url),
                                       ("description", item.description or "")))

    return drop


# ---------------------------------------------------------------------------------------- recorder


def record_dir_for(out_dir: Path, replies_dir: Path | None, environ: Mapping[str, str]) -> Path | None:
    """Where a run records, or None. Records only when the run is live (`replies_dir` is None) with
    the test key (`ANTHROPIC_API_KEY_DEV` set and non-empty, `ANTHROPIC_API_KEY` unset or empty):
    then `out_dir.parents[2] / "recordings"`, which for dev-run.yml's `dev/runs/<date>/v1/` is the
    `dev/recordings/` folder it uploads. A prod run (live key) and an offline run never record, and
    neither does a run whose `--out` is too shallow to have that grandparent (`v1`, `runs/v1`, `.`):
    such a run is not a dev-run.yml layout, so it runs as normal and leaves no set."""
    if replies_dir is not None:
        return None
    if environ.get("ANTHROPIC_API_KEY", "") or not environ.get("ANTHROPIC_API_KEY_DEV", ""):
        return None
    parents = out_dir.parents
    if len(parents) < 3:
        return None
    return parents[2] / "recordings"


def strip_reply(reply: Mapping[str, object], prompt_version: str, model: str) -> RecordingFile:
    """The live reply (`AnthropicTransport.send`'s mapping) reduced to the recorded format: text
    blocks only, `stop_reason`, the four usage counts, `request_id`. Everything else (id, role,
    thinking blocks, signatures, cache breakdown, the request) is dropped."""
    content = reply.get("content")
    blocks = [TextBlock(type="text", text=str(b["text"])) for b in (content if isinstance(content, list) else [])
              if isinstance(b, Mapping) and b.get("type") == "text" and isinstance(b.get("text"), str)]
    raw_usage = reply.get("usage")
    usage: Mapping[str, Any] = raw_usage if isinstance(raw_usage, Mapping) else {}

    def count(name: str) -> int:
        value = usage.get(name) or 0
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    rid = reply.get("request_id")
    return RecordingFile(
        prompt_version=prompt_version,
        model=model,
        response=RecordedResponse(
            content=blocks,
            stop_reason=str(reply.get("stop_reason") or ""),
            usage=RecordedUsage(**{n: count(n) for n in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                          "cache_creation_input_tokens")}),
        ),
        request_id=rid if isinstance(rid, str) else "",
    )


class RecordingTransport:
    """Wraps the live transport in a dev run. `count_tokens` delegates. `send` delegates, then
    writes `strip_reply(...)` to `<record_dir>/replies/<reply_name>.json` (a retry under the same
    reply name overwrites: the last reply wins) and returns the live reply unchanged. The prompt
    version comes from the reply name's stage prefix through `prompt_versions`
    (`{"cluster": cluster.PROMPT_VERSION, ...}`); the model from the request. It never writes the
    request."""

    def __init__(self, inner: Transport, record_dir: Path, prompt_versions: Mapping[str, str]) -> None:
        self.inner = inner
        self.record_dir = record_dir
        self.prompt_versions = dict(prompt_versions)

    def count_tokens(self, request: Mapping[str, object]) -> int:
        return self.inner.count_tokens(request)

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        reply = self.inner.send(request, reply_name)
        stage = _stage_of(reply_name)
        version = self.prompt_versions.get(stage)
        if version is None:
            raise RecordingError(f"replies/{reply_name}.json: reply name has no stage prefix in "
                                 f"{sorted(self.prompt_versions)}")
        model = request.get("model")
        recorded = strip_reply(reply, version, model if isinstance(model, str) else "")
        path = self.record_dir / "replies" / f"{reply_name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(recorded.model_dump_json(indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return reply


def _rss_bytes(items: Sequence[FeedItem]) -> bytes:
    """An RSS 2.0 document with exactly title, link, pubDate and description per item."""
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for it in items:
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = it.title
        ET.SubElement(el, "link").text = it.url
        ET.SubElement(el, "pubDate").text = format_datetime(it.published_at)
        ET.SubElement(el, "description").text = it.description
    body: bytes = ET.tostring(rss, encoding="utf-8", xml_declaration=False)
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + body + b"\n"


def _by_source(items: Iterable[FeedItem]) -> dict[str, list[FeedItem]]:
    out: dict[str, list[FeedItem]] = {}
    for it in items:
        out.setdefault(source_id(it.source), []).append(it)
    return out


def _reached_validate(out_dir: Path) -> bool:
    """The run published an edition: `edition.json` is in the run folder and `summary.txt` is a
    published line (`ok <n> stories`, `thin <n> stories` or `source-down: ...`, exits 0, 6, 5).
    An error, a cost cap, an invalid or empty edition, or `--kill-after` leaves no such pair."""
    summary = out_dir / "summary.txt"
    if not (out_dir / "edition.json").is_file() or not summary.is_file():
        return False
    line = summary.read_text(encoding="utf-8").strip()
    return line.startswith(PUBLISHED_PREFIXES)


def _page_windows(artifacts_dir: Path, fetch_file: Path, *, need_full_text: bool = False) -> set[tuple[str, ...]]:
    """datawriter's page windows for one run: every WINDOW_WORDS-word window of fetched-page text
    (`from_rss` false) in `<artifacts_dir>/full_text.json`, minus every window of RSS text (RSS
    sources in full_text.json, and each item's title and description in `fetch_file`). No
    full_text.json (the run stopped before full text): no windows, unless `need_full_text` (the set
    holds `summarise-*` replies, which only follow full text): then RecordingError, since the guard
    would otherwise pass with nothing to check against. Unreadable: RecordingError naming the
    exception type only (a parse error can quote the input, which is article text)."""
    page: set[tuple[str, ...]] = set()
    rss: set[tuple[str, ...]] = set()
    path = artifacts_dir / datawriter.FULL_TEXT_FILE
    try:
        raw = datawriter._read_capped(path, "full_text.json")
        if raw is None and need_full_text:
            raise RecordingError("full_text.json: missing from the run's artifact folder, but the set holds "
                                 "summarise replies; the article-text check has nothing to check against")
        if raw is not None:
            full = FullTextOutput.model_validate_json(raw)
            for body in full.bodies:
                for src in body.sources:
                    (rss if src.from_rss else page).update(datawriter._windows_of(src.text))
        # 🆕 O7: promoted reserves' bodies, when the run tried any, are checked the same way.
        reserve_raw = datawriter._read_capped(artifacts_dir / datawriter.RESERVE_FULL_TEXT_FILE,
                                              datawriter.RESERVE_FULL_TEXT_FILE)
        if reserve_raw is not None:
            for body in FullTextOutput.model_validate_json(reserve_raw).bodies:
                for src in body.sources:
                    (rss if src.from_rss else page).update(datawriter._windows_of(src.text))
        fetch_raw = datawriter._read_capped(fetch_file, "state/fetch.json")
        if fetch_raw is not None:
            for item in FetchOutput.model_validate_json(fetch_raw).items:
                rss |= datawriter._windows_of(item.title)
                rss |= datawriter._windows_of(item.description)
    except datawriter.ArticleTextFound as e:  # our own message: a file name and a rule, no input text
        raise RecordingError(f"the article-text check can't read its inputs: {e}") from None
    except (ValueError, TypeError) as e:  # pydantic's message quotes input_value: name the type only
        raise RecordingError(f"the article-text check can't read its inputs: {type(e).__name__}") from None
    return page - rss


def _reply_texts(data: bytes) -> list[str]:
    """The guard's blind spot (test author's note): a reply's JSON sits inside a JSON string, so
    its own strings carry a quote on their first and last word. Decode each text block's JSON and
    return every string in it, so a window that starts a summary is still found. Non-JSON text (a
    refusal) adds nothing here: it is searched as one string already."""
    try:
        rec = json.loads(data.decode("utf-8"))
        content = rec["response"]["content"]
        text = "".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
        decoded = json.loads(text)
    except (ValueError, KeyError, TypeError, RecursionError):
        return []
    return datawriter._json_strings(decoded)


def _feed_texts(data: bytes) -> list[str]:
    """Each element's text in a feed, XML entities decoded (`&amp;` in the raw bytes is `&`)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    return [t for el in root.iter() for t in (el.text, el.tail) if t and t.strip()]


def _extra_texts(rel: str, data: bytes) -> list[str]:
    if rel.startswith("replies/"):
        return _reply_texts(data)
    if rel.startswith("feeds/"):
        return _feed_texts(data)
    return []


def _set_files(record_dir: Path) -> list[Path]:
    return sorted(p for p in record_dir.rglob("*") if p.is_file() and not p.is_symlink())


def finish(record_dir: Path, out_dir: Path, artifacts_dir: Path, sources_file: Path, now: datetime,
           environ: Mapping[str, str], *, heldout_dropped: int = 0) -> Manifest:
    """End of a recording run (called by run.py in a `finally`, so a failed run still leaves a set,
    marked `complete: false`). Writes `state/` (copies of the run's `fetch.json`, `cluster.json`,
    `select.json`), `feeds/<source id>.xml` (RSS rebuilt from `state/fetch.json`: title, link,
    pubDate, description per item, nothing else), `page-windows.txt` and `manifest.json`. Then
    runs the article-text guard on every file of the set against the page windows of
    `<artifacts_dir>/full_text.json` (pipeline.datawriter's 20-word windows, RSS windows exempt).
    On a hit it deletes `record_dir` entirely and raises `RecordingError` naming the file.
    `heldout_dropped` is the held-out filter's count for this run, written to the manifest."""
    try:
        return _finish(record_dir, out_dir, artifacts_dir, sources_file, now, environ, heldout_dropped)
    except RecordingError:
        shutil.rmtree(record_dir, ignore_errors=True)
        raise
    except Exception as e:  # fail closed: a set that couldn't be finished or checked is never uploaded
        shutil.rmtree(record_dir, ignore_errors=True)
        raise RecordingError(f"the set couldn't be finished: {type(e).__name__}") from e


def _finish(record_dir: Path, out_dir: Path, artifacts_dir: Path, sources_file: Path, now: datetime,
            environ: Mapping[str, str], heldout_dropped: int = 0) -> Manifest:
    from pipeline import llm

    record_dir.mkdir(parents=True, exist_ok=True)
    replies_dir = record_dir / "replies"
    for name in STATE_FILES:
        src = out_dir / "state" / name
        if src.is_file():
            (record_dir / "state").mkdir(exist_ok=True)
            shutil.copyfile(src, record_dir / "state" / name)
    fetch_file = out_dir / "state" / "fetch.json"
    if fetch_file.is_file():
        fetched = FetchOutput.model_validate_json(fetch_file.read_bytes())
        for sid, items in _by_source(fetched.items).items():
            (record_dir / "feeds").mkdir(exist_ok=True)
            (record_dir / "feeds" / f"{sid}.xml").write_bytes(_rss_bytes(items))

    has_summaries = replies_dir.is_dir() and any(replies_dir.glob("summarise-*.json"))
    windows = _page_windows(artifacts_dir, fetch_file, need_full_text=has_summaries)
    hashes = sorted({window_hash(w) for w in windows})
    (record_dir / PAGE_WINDOWS).write_text("".join(h + "\n" for h in hashes), encoding="utf-8")

    replies: dict[str, str] = {}
    recs: list[RecordingFile] = []
    if replies_dir.is_dir():
        for path in sorted(replies_dir.glob("*.json")):
            rec = RecordingFile.model_validate_json(path.read_bytes())
            replies[path.name] = rec.prompt_version
            recs.append(rec)
    prices = load_prices(llm.PRICES_FILE)
    total = sum(cost_usd(prices, r.model, Usage(**r.response.usage.model_dump())) for r in recs)
    models = sorted({r.model for r in recs})
    stages_called = {_stage_of(Path(n).stem) for n in replies}
    versions = stage_versions()
    manifest = Manifest(
        format=1,
        made_by="dev-run.yml",
        run_id=environ.get("GITHUB_RUN_ID", ""),
        run_attempt=environ.get("GITHUB_RUN_ATTEMPT", ""),
        head_sha=environ.get("GITHUB_SHA", ""),
        now=now,
        edition_date=edition_date(now),
        model=models[0] if len(models) == 1 else (",".join(models) if models else llm.MODEL),
        prompts={v: _sha256((PROMPTS_DIR / f"{v}.md").read_bytes()) for v in versions.values()},
        sources_sha256=_sha256(sources_file.read_bytes()),
        replies=replies,
        cost_usd=total,
        complete=all(s in stages_called for s in STAGES) and _reached_validate(out_dir),
        page_windows=len(hashes),
        heldout_dropped=heldout_dropped,
    )
    (record_dir / MANIFEST).write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")

    for path in _set_files(record_dir):
        rel = path.relative_to(record_dir).as_posix()
        if rel == PAGE_WINDOWS:
            continue
        data = path.read_bytes()
        try:
            datawriter.check_article_text(rel, data, windows)
        except datawriter.ArticleTextFound:
            raise RecordingError(f"{rel}: holds {datawriter.WINDOW_WORDS} or more words copied verbatim from a "
                                 "fetched page; the set is deleted") from None
        if windows and _first_window_hit(_extra_texts(rel, data), lambda w: w in windows):
            raise RecordingError(f"{rel}: holds {datawriter.WINDOW_WORDS} or more words copied verbatim from a "
                                 "fetched page (inside the reply JSON); the set is deleted")
    return manifest


def _windows(text: str) -> Iterator[tuple[str, ...]]:
    words = text.split()
    for i in range(len(words) - datawriter.WINDOW_WORDS + 1):
        yield tuple(words[i : i + datawriter.WINDOW_WORDS])


def _first_window_hit(texts: Iterable[str], hit: Any) -> bool:
    return any(hit(w) for text in texts for w in _windows(text))


# ------------------------------------------------------------------------------------------ import


def _refuse(rel: str, rule: str) -> RecordingError:
    return RecordingError(f"{rel}: {rule}")


def _allowed(rel: str) -> bool:
    parts = rel.split("/")
    if len(parts) == 1:
        return rel in (MANIFEST, PAGE_WINDOWS)
    if len(parts) != 2 or not parts[1] or parts[1].startswith("."):
        return False
    folder, name = parts
    if folder == "replies":
        return name.endswith(".json")
    if folder == "feeds":
        return name.endswith(".xml")
    return folder == "state" and name in STATE_FILES


def _read_set(artifact_dir: Path) -> dict[str, bytes]:
    """Rule 1: every file of the artifact, read once (the checks and the copy use these bytes)."""
    try:
        top = os.lstat(artifact_dir)
    except OSError:
        raise _refuse(str(artifact_dir), "not a folder") from None
    if not stat.S_ISDIR(top.st_mode):
        raise _refuse(str(artifact_dir), "not a folder (or a symbolic link)")
    files: dict[str, bytes] = {}
    bad_dirs: list[str] = []  # refused after the walk, so a file inside one is named first
    for dirpath, dirnames, filenames in os.walk(artifact_dir, followlinks=False):
        base = Path(dirpath)
        for name in sorted(dirnames + filenames):
            path = base / name
            rel = path.relative_to(artifact_dir).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                raise _refuse(rel, "symbolic link (rule 1)")
            if stat.S_ISDIR(st.st_mode):
                if rel not in ("replies", "feeds", "state"):
                    bad_dirs.append(rel)
                continue
            if not stat.S_ISREG(st.st_mode):
                raise _refuse(rel, "not a regular file (rule 1)")
            if not _allowed(rel):
                raise _refuse(rel, "file not allowed in a set (rule 1)")
            if st.st_size > datawriter.MAX_FILE_BYTES:
                raise _refuse(rel, f"over {datawriter.MAX_FILE_BYTES} bytes (rule 1)")
            data = path.read_bytes()
            if len(data) > datawriter.MAX_FILE_BYTES:
                raise _refuse(rel, f"over {datawriter.MAX_FILE_BYTES} bytes (rule 1)")
            files[rel] = data
    if bad_dirs:
        raise _refuse(bad_dirs[0], "folder not allowed in a set (rule 1)")
    for need in (MANIFEST, PAGE_WINDOWS, *(f"state/{n}" for n in STATE_FILES)):
        if need not in files:
            raise _refuse(need, "missing (rule 1)")
    return files


def _parse_manifest(files: Mapping[str, bytes]) -> Manifest:
    try:
        manifest = Manifest.model_validate_json(files[MANIFEST], strict=True)
    except ValidationError as e:
        fields = sorted({".".join(str(x) for x in err["loc"]) or "(root)" for err in e.errors()})
        raise _refuse(MANIFEST, f"doesn't parse as a strict Manifest ({', '.join(fields)}) (rule 2)") from None
    if not manifest.complete:
        raise _refuse(MANIFEST, "complete is false: the run didn't record every step or reach validate (rule 2)")
    if manifest.edition_date != edition_date(manifest.now):
        raise _refuse(MANIFEST, "edition_date is not the IST date of now (rule 2)")
    return manifest


def _parse_replies(files: Mapping[str, bytes], manifest: Manifest) -> dict[str, RecordingFile]:
    names = {rel.split("/", 1)[1] for rel in files if rel.startswith("replies/")}
    for name in sorted(names - set(manifest.replies)):
        raise _refuse(f"replies/{name}", "not listed in manifest.json replies (rule 2)")
    for name in sorted(set(manifest.replies) - names):
        raise _refuse(f"replies/{name}", "listed in manifest.json but missing (rule 2)")
    versions = stage_versions()
    recs: dict[str, RecordingFile] = {}
    for name in sorted(names):
        rel = f"replies/{name}"
        stage = _stage_of(name[: -len(".json")])
        if stage not in STAGES:
            raise _refuse(rel, f"reply name doesn't start with a stage ({', '.join(STAGES)}) (rule 3)")
        try:
            rec = RecordingFile.model_validate_json(files[rel], strict=True)
        except ValidationError:
            raise _refuse(rel, "doesn't parse as a strict RecordingFile: text blocks and the four "
                               "recorded fields only (rule 3)") from None
        if manifest.replies[name] != rec.prompt_version:
            raise _refuse(rel, "its prompt version differs from the one manifest.json lists (rule 2)")
        if rec.prompt_version != versions[stage]:
            raise _refuse(rel, f"prompt version {rec.prompt_version} is not {stage}'s current "
                               f"{versions[stage]} (rule 4)")
        if rec.response.stop_reason not in REPLY_STOPS_UNCHECKED:
            schema = json.loads((SCHEMAS_DIR / f"{stage}_reply.schema.json").read_text(encoding="utf-8"))
            try:
                data = json.loads("".join(b.text for b in rec.response.content))
                jsonschema.Draft202012Validator(schema).validate(data)
            except (ValueError, jsonschema.ValidationError):
                raise _refuse(rel, f"text is not JSON on {stage}_reply.schema.json (rule 3)") from None
        recs[name] = rec
    for stage in STAGES:
        if not any(_stage_of(n) == stage for n in recs):
            raise _refuse("replies", f"no {stage}-* reply: the set must record all three steps (rule 3)")
    return recs


def _check_prompt_versions(manifest: Manifest, recs: Mapping[str, RecordingFile], prompts_dir: Path) -> None:
    for name, rec in recs.items():
        if rec.prompt_version not in manifest.prompts:
            raise _refuse(f"replies/{name}",
                          f"prompt version {rec.prompt_version} has no hash in manifest.json (rule 4)")
    current = set(stage_versions().values())
    for version, digest in sorted(manifest.prompts.items()):
        if version not in current:
            raise _refuse(MANIFEST, f"prompt {version} is not a stage's current version (rule 4)")
        path = prompts_dir / f"{version}.md"
        if not path.is_file():
            raise _refuse(MANIFEST, f"prompt {version} has no file {version}.md (rule 4)")
        if _sha256(path.read_bytes()) != digest:
            raise _refuse(MANIFEST, f"prompt {version}: the set was made by different prompt text "
                                    f"(SHA-256 differs from {version}.md) (rule 4)")


def _check_cost(manifest: Manifest, recs: Mapping[str, RecordingFile], prices_file: Path) -> None:
    prices = load_prices(prices_file)
    total = 0.0
    for name, rec in recs.items():
        try:
            total += cost_usd(prices, rec.model, Usage(**rec.response.usage.model_dump()))
        except MeterError:
            raise _refuse(f"replies/{name}", f"model {rec.model} has no price in the price file (rule 5)") from None
    # Float sums differ in the last bits with the order of addition: compare with a tolerance far
    # below a cent (test author's note).
    if not math.isclose(total, manifest.cost_usd, rel_tol=1e-9, abs_tol=1e-9):
        raise _refuse(MANIFEST, f"cost_usd {manifest.cost_usd:.6f} doesn't match the replies' usage "
                                f"({total:.6f}) (rule 5)")
    if total >= COST_LIMIT_USD:
        raise _refuse(MANIFEST, f"the recorded calls cost ${total:.4f}, not under ${COST_LIMIT_USD:.2f} (rule 5)")


_ITEM_TAGS = ["description", "link", "pubDate", "title"]


def _check_feeds(files: Mapping[str, bytes]) -> None:
    rel_fetch = "state/fetch.json"
    try:
        fetched = FetchOutput.model_validate_json(files[rel_fetch])
    except ValueError:
        raise _refuse(rel_fetch, "doesn't parse as FetchOutput (rule 6)") from None
    want = _by_source(fetched.items)
    feeds = {rel.split("/", 1)[1][: -len(".xml")]: rel for rel in files if rel.startswith("feeds/")}
    for sid in sorted(set(want) - set(feeds)):
        raise _refuse(f"feeds/{sid}.xml", "missing: state/fetch.json has items from this source (rule 6)")
    for sid, rel in sorted(feeds.items()):
        if sid not in want:
            raise _refuse(rel, "state/fetch.json has no item from this source (rule 6)")
        try:
            root = ET.fromstring(files[rel])
        except ET.ParseError:
            raise _refuse(rel, "doesn't parse as XML (rule 6)") from None
        channel = root.find("channel")
        if root.tag != "rss" or channel is None or [c.tag for c in root] != ["channel"]:
            raise _refuse(rel, "not an RSS 2.0 document with one channel (rule 6)")
        items = list(channel)
        if any(el.tag != "item" or el.attrib for el in items):
            raise _refuse(rel, "the channel holds something other than plain items (rule 6)")
        for el in items:
            if sorted(c.tag for c in el) != _ITEM_TAGS or any(len(c) or c.attrib for c in el):
                raise _refuse(rel, "an item holds elements other than title, link, pubDate and description (rule 6)")
        expected = want[sid]
        if len(items) != len(expected):
            raise _refuse(rel, f"{len(items)} items, but state/fetch.json has {len(expected)} from this source "
                               "(rule 6)")
        for n, (el, it) in enumerate(zip(items, expected, strict=True), start=1):
            got = (el.findtext("title") or "", el.findtext("link") or "", el.findtext("description") or "",
                   parse_date(el.findtext("pubDate") or ""))
            if got != (it.title, it.url, it.description, it.published_at):
                raise _refuse(rel, f"item {n} differs from state/fetch.json (rule 6)")


def _check_page_windows(files: Mapping[str, bytes], manifest: Manifest) -> None:
    try:
        lines = files[PAGE_WINDOWS].decode("ascii").split("\n")
    except UnicodeDecodeError:
        raise _refuse(PAGE_WINDOWS, "not ASCII hex lines (rule 7)") from None
    if lines and lines[-1] == "":
        lines.pop()
    if any(len(h) != WINDOW_HASH_HEX or not set(h) <= _HEX for h in lines):
        raise _refuse(PAGE_WINDOWS, f"a line is not {WINDOW_HASH_HEX} lower-case hex characters (rule 7)")
    if len(lines) != manifest.page_windows:
        raise _refuse(PAGE_WINDOWS, f"{len(lines)} hashes, but manifest.json says {manifest.page_windows} (rule 7)")
    hashes = frozenset(lines)
    if not hashes:
        return
    for rel, data in sorted(files.items()):
        if rel == PAGE_WINDOWS:
            continue
        try:
            texts = datawriter._searched_texts(rel, data)
        except datawriter.ArticleTextFound:
            raise _refuse(rel, "can't be checked for article text: not UTF-8 or not JSON (rule 7)") from None
        texts += _extra_texts(rel, data)
        if _first_window_hit(texts, lambda w: window_hash(w) in hashes):
            raise _refuse(rel, f"holds a {datawriter.WINDOW_WORDS}-word window from a fetched page "
                               "(its hash is in page-windows.txt) (rule 7)")


def _check_leaks(files: Mapping[str, bytes]) -> None:
    held = load_heldout()
    for rel, data in sorted(files.items()):
        if rel == PAGE_WINDOWS:
            continue
        found = leak.scan_text(Path(rel), data.decode("utf-8", errors="replace"), held)
        if found:
            kinds = ", ".join(sorted({f.kind for f in found}))
            raise _refuse(rel, f"holds a held-out story ({kinds}) (rule 8)")


def import_set(artifact_dir: Path, dest_root: Path = REAL_DIR, prompts_dir: Path = PROMPTS_DIR,
               prices_file: Path | None = None) -> Path:
    """Check an unzipped `dev-recordings-<attempt>` artifact and copy it, without
    `page-windows.txt`, to `<dest_root>/<edition date>/` (which must not exist). Refuses (raises
    `RecordingError`, copies nothing) unless every rule in the README's "Import checks" holds.
    Returns the new folder."""
    files = _read_set(artifact_dir)  # rule 1
    manifest = _parse_manifest(files)  # rule 2
    recs = _parse_replies(files, manifest)  # rules 2 and 3
    _check_prompt_versions(manifest, recs, prompts_dir)  # rule 4
    _check_cost(manifest, recs, prices_file or PRICES_FILE)  # rule 5
    _check_feeds(files)  # rule 6
    _check_page_windows(files, manifest)  # rule 7
    _check_leaks(files)  # rule 8
    dest = dest_root / manifest.edition_date.isoformat()
    if dest.exists() or dest.is_symlink():
        raise _refuse(str(dest), "already exists: a set is new-only; a new day or prompt version gets a new "
                                 "folder (rule 9)")
    dest_root.mkdir(parents=True, exist_ok=True)
    tmp = dest_root / f".{dest.name}.importing"
    if tmp.exists():
        shutil.rmtree(tmp)
    try:
        for rel, data in files.items():
            if rel == PAGE_WINDOWS:
                continue
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        tmp.rename(dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


# ------------------------------------------------------------------------------------- CI check


def check_prompts(prompts_dir: Path = PROMPTS_DIR, real_dir: Path = REAL_DIR) -> list[str]:
    """One problem line per file in `prompts_dir` that no committed set was made by: no
    `<real_dir>/*/manifest.json` lists its version (the file stem) with the SHA-256 of its current
    bytes and has at least one reply file of that version. Empty list = pass. Hand-written
    fixtures outside `real_dir` never count."""
    covered: set[tuple[str, str]] = set()
    for manifest_path in sorted(real_dir.glob("*/manifest.json")) if real_dir.is_dir() else []:
        try:
            manifest = Manifest.model_validate_json(manifest_path.read_bytes())
        except (OSError, ValidationError):
            continue
        replies = manifest_path.parent / "replies"
        made = {v for name, v in manifest.replies.items() if (replies / name).is_file()}
        covered |= {(v, d) for v, d in manifest.prompts.items() if v in made}
    problems = []
    for path in sorted(prompts_dir.glob("*.md")):
        digest = _sha256(path.read_bytes())
        if (path.stem, digest) not in covered:
            problems.append(f"{path.name}: no real recording set made by this prompt text "
                            f"({path.stem}, sha256 {digest[:12]}); record one with dev-run and import it "
                            "(pipeline/README.md, Real recordings)")
    return problems


def main(argv: Sequence[str]) -> int:
    """`import <artifact dir> [--to <dir>]`: exit 0 and print the new folder, or exit 1 with
    `error: RecordingError: ...`. `check`: exit 0, or exit 1 with one line per problem."""
    p = argparse.ArgumentParser(prog="python -m pipeline.recordings")
    sub = p.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="check an unzipped dev-recordings artifact and copy it under real/")
    imp.add_argument("artifact", help="the unzipped dev-recordings-<n> folder")
    imp.add_argument("--to", default=str(REAL_DIR), help="where sets go (default: the committed real/ folder)")
    sub.add_parser("check", help="every prompt file has a real set made by its current text")
    args = p.parse_args(list(argv))
    if args.command == "import":
        try:
            dest = import_set(Path(args.artifact), dest_root=Path(args.to))
        except RecordingError as e:
            print(f"error: RecordingError: {e}", file=sys.stderr)
            return 1
        print(dest)
        return 0
    problems = check_prompts()
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
