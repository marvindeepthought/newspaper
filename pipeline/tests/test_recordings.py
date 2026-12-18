"""R1 unit tests for the recording machinery (pipeline/recordings.py), written from issue R1's
criteria, TDD section 12 "Recorded replies", docs/decisions.md (O5 dev-key rule) and the contract
only (pipeline/recordings.py docstrings and pipeline/README.md "Real recordings (issue R1)").

Issue R1 criteria covered here (the tests over real sets are in test_recordings_real.py):

- Check: one dev-run records all three steps; recordings hold model output and RSS snippets only,
  no article text; cost under $0.50. Tested as: recording only when live with only the test key
  (`record_dir_for`); reply stripping (`strip_reply`, `RecordingTransport`); the set `finish`
  writes (RSS rebuilt from fetch.json, manifest, page-window hashes); the in-run and import-time
  20-word article-text guards; every import check, including cost under $0.50; new-only sets.
- CI: a prompt file changed without recordings made by that prompt version fails CI
  (`check_prompts`, on synthetic prompt and set folders).

Every fixture is synthetic and built in tmp_path: made-up words on a made-up host, never fetched
article text, never a held-out story (the held-out id used by the leak test is read at run time,
never written into this file). No test opens a socket (pytest-socket). Fixed clock, fixed zone.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import pytest

from pipeline import cluster, recordings, score, summarise
from pipeline.datawriter import MAX_FILE_BYTES, WINDOW_WORDS
from pipeline.eval import split
from pipeline.fetch import parse_date, parse_feed
from pipeline.ids import story_id
from pipeline.meter import RecordedTransport, Usage, cost_usd, load_prices
from pipeline.models import (
    Body,
    Cluster,
    ClusterOutput,
    FeedItem,
    FetchOutput,
    FullTextOutput,
    Selected,
    SelectOutput,
    Source,
    SourceText,
)
from pipeline.recordings import (
    COST_LIMIT_USD,
    Manifest,
    RecordingError,
    RecordingFile,
    RecordingTransport,
    check_prompts,
    finish,
    import_set,
    record_dir_for,
    strip_reply,
)
from pipeline.sources import source_id

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "pipeline" / "prompts"
PRICES_FILE = ROOT / "config" / "prices.toml"

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
DAY = date(2026, 12, 11)
DAY_S = DAY.isoformat()
MODEL = "claude-haiku-5-5"
HOST = "https://news.example.test/story/"
VERSIONS = {"cluster": cluster.PROMPT_VERSION, "score": score.PROMPT_VERSION, "summarise": summarise.PROMPT_VERSION}
ENV = {
    "GITHUB_RUN_ID": "4242",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_SHA": "f" * 40,
    "ANTHROPIC_API_KEY_DEV": "test-key-not-real",
}
ALLOWED_TOP = {"manifest.json", "page-windows.txt", "replies", "feeds", "state"}

VOCAB = "amber birch cobalt dune ember fjord glade heron iris juniper kelp lichen moss nectar opal".split()
# Synthetic "fetched page" words: they exist only in full_text.json, never in RSS text.
PAGE_WORDS = [f"quokkapage{i:02d}" for i in range(30)]
PAGE_TEXT = " ".join(PAGE_WORDS)
# Words in the live reply's thinking block and in the request: they must never reach a file.
THINK_MARK = "quokkathinking"
REQUEST_MARK = "quokkarequest"


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(i + offset) % len(VOCAB)] for i in range(n))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def window_hash(window: list[str] | tuple[str, ...]) -> str:
    """README: the first 16 hex characters of the SHA-256 of the window's words joined by one space."""
    return sha256_hex(" ".join(window).encode("utf-8"))[: recordings.WINDOW_HASH_HEX]


def windows_of(text: str) -> list[tuple[str, ...]]:
    w = text.split()
    return [tuple(w[i : i + WINDOW_WORDS]) for i in range(len(w) - WINDOW_WORDS + 1)]


PAGE_HASHES = sorted({window_hash(w) for w in windows_of(PAGE_TEXT)})


# --- a synthetic day -------------------------------------------------------------------------------


def feed_items() -> list[FeedItem]:
    at = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)  # 01:30 IST on the edition date: inside the window
    return [
        FeedItem(source="Test Wire", url=HOST + "lantern-a", title="Lantern harbour opens a new ladder",
                 description="Synthetic description lantern river stone lamp garden", published_at=at),
        FeedItem(source="Other Wire", url=HOST + "lantern-b", title="Harbour lantern ladder opened",
                 description="Synthetic description harbour pebble moss reed", published_at=at + timedelta(minutes=1)),
        FeedItem(source="Test Wire", url=HOST + "orchard", title="Orchard valley counts its pebbles",
                 description="Synthetic description orchard valley pebble count",
                 published_at=at + timedelta(minutes=2)),
        FeedItem(source="Other Wire", url=HOST + "quarry", title="Quarry kettle ribbon saddle",
                 description="Synthetic description quarry kettle ribbon saddle",
                 published_at=at + timedelta(minutes=3)),
    ]


def day_state() -> tuple[FetchOutput, ClusterOutput, SelectOutput]:
    items = feed_items()
    groups = [[items[0], items[1]], [items[2]], [items[3]]]
    clusters = [Cluster(id=story_id(g[0].url), items=g) for g in groups]
    topics = ["India", "World", "Business"]
    stories = [
        Selected(cluster_id=c.id, story_id=story_id(c.items[0].url), topic=t, score=9 - i, is_update=False,  # type: ignore[arg-type]
                 sources=[Source(name=it.source, url=it.url) for it in c.items])
        for i, (c, t) in enumerate(zip(clusters, topics, strict=True))
    ]
    return FetchOutput(items=items), ClusterOutput(clusters=clusters), SelectOutput(stories=stories)


FETCH, CLUSTERS, SELECT = day_state()
STORY_IDS = [s.story_id for s in SELECT.stories]


def summary_text(middle: str = "") -> str:
    """55 words: synthetic vocabulary, with `middle` (if any) placed inside so its first and last
    words are clean whitespace-separated tokens."""
    if not middle:
        return words(55)
    n = len(middle.split())
    before = 20
    return f"{words(before)} {middle} {words(55 - before - n, offset=3)}"


def reply_json(stage: str, story: str | None = None, *, summary: str | None = None, reason: str | None = None) -> str:
    if stage == "cluster":
        return json.dumps({"clusters": [{"urls": [it.url for it in c.items]} for c in CLUSTERS.clusters]})
    if stage == "score":
        return json.dumps({"scores": [
            {"cluster_id": c.id, "topic": "India", "score": 7, "excluded": False,
             "reason": reason if reason is not None else "7 to 8: synthetic reason lantern harbour meadow",
             "continues": None, "new_fact": None}
            for c in CLUSTERS.clusters]})
    return json.dumps({"headline": "Synthetic amber birch cobalt dune", "summary": summary or summary_text(),
                       "why": words(20, offset=5)})


def recording(stage: str, text: str, *, stop: str = "end_turn", tokens: tuple[int, int] = (800, 200),
              version: str | None = None, rid: str = "req_synthetic") -> dict[str, Any]:
    """One reply file in the README's recorded format, as `strip_reply` writes it."""
    return {
        "prompt_version": version or VERSIONS[stage],
        "model": MODEL,
        "response": {
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop,
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1],
                      "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
        },
        "request_id": rid,
    }


def default_replies() -> dict[str, dict[str, Any]]:
    out = {"cluster-0": recording("cluster", reply_json("cluster"), rid="req_syn_cluster_0"),
           "score-0": recording("score", reply_json("score"), rid="req_syn_score_0")}
    for i, sid in enumerate(STORY_IDS):
        out[f"summarise-{sid}"] = recording("summarise", reply_json("summarise"), rid=f"req_syn_sum_{i}")
    return out


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def prompt_hashes(prompts_dir: Path = PROMPTS, versions: Mapping[str, str] = VERSIONS) -> dict[str, str]:
    return {v: sha256_hex((prompts_dir / f"{v}.md").read_bytes()) for v in versions.values()}


def expected_cost(replies_dir: Path) -> float:
    prices = load_prices(PRICES_FILE)
    total = 0.0
    for path in sorted(replies_dir.glob("*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        u = rec["response"]["usage"]
        counts = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        total += cost_usd(prices, rec["model"], Usage(**{k: u[k] for k in counts}))
    return total


def rss_bytes(items: list[FeedItem], extra_item_xml: str = "") -> bytes:
    """An RSS 2.0 file holding exactly title, link, pubDate and description per item."""
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    for it in items:
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = it.title
        ET.SubElement(el, "link").text = it.url
        ET.SubElement(el, "pubDate").text = format_datetime(it.published_at)
        ET.SubElement(el, "description").text = it.description
    body = ET.tostring(rss, encoding="unicode")
    if extra_item_xml:
        body = body.replace("</item>", extra_item_xml + "</item>", 1)
    return ('<?xml version="1.0" encoding="utf-8"?>\n' + body).encode("utf-8")


def by_source(items: list[FeedItem]) -> dict[str, list[FeedItem]]:
    out: dict[str, list[FeedItem]] = {}
    for it in items:
        out.setdefault(source_id(it.source), []).append(it)
    return out


# --- a hand-built artifact (what `finish` leaves in dev/recordings/) --------------------------------


def resync(art: Path) -> None:
    """Make the manifest's `replies` and `cost_usd` agree with the reply files, so a test that
    plants one defect in a reply trips only the rule it is about."""
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    replies = {}
    for path in sorted((art / "replies").glob("*.json")):
        replies[path.name] = json.loads(path.read_text(encoding="utf-8"))["prompt_version"]
    manifest["replies"] = replies
    manifest["cost_usd"] = expected_cost(art / "replies")
    write_json(art / "manifest.json", manifest)


def make_artifact(root: Path, replies: Mapping[str, Mapping[str, Any]] | None = None) -> Path:
    art = root / "artifact"
    for name, rec in (replies or default_replies()).items():
        write_json(art / "replies" / f"{name}.json", rec)
    for sid, items in by_source(FETCH.items).items():
        (art / "feeds").mkdir(parents=True, exist_ok=True)
        (art / "feeds" / f"{sid}.xml").write_bytes(rss_bytes(items))
    (art / "state").mkdir(parents=True, exist_ok=True)
    (art / "state" / "fetch.json").write_text(FETCH.model_dump_json(), encoding="utf-8")
    (art / "state" / "cluster.json").write_text(CLUSTERS.model_dump_json(), encoding="utf-8")
    (art / "state" / "select.json").write_text(SELECT.model_dump_json(), encoding="utf-8")
    (art / "page-windows.txt").write_text("".join(h + "\n" for h in PAGE_HASHES), encoding="utf-8")
    manifest = {
        "format": 1, "made_by": "dev-run.yml", "run_id": ENV["GITHUB_RUN_ID"],
        "run_attempt": ENV["GITHUB_RUN_ATTEMPT"], "head_sha": ENV["GITHUB_SHA"], "now": NOW.isoformat(),
        "edition_date": DAY_S, "model": MODEL, "prompts": prompt_hashes(),
        "sources_sha256": "0" * 64, "replies": {}, "cost_usd": 0.0, "complete": True,
        "page_windows": len(PAGE_HASHES),
    }
    write_json(art / "manifest.json", manifest)
    resync(art)
    return art


def edit_manifest(art: Path, **changes: object) -> None:
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    manifest.update(changes)
    write_json(art / "manifest.json", manifest)


def tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def assert_refused(art: Path, dest_root: Path, names: str | None, prompts_dir: Path = PROMPTS) -> RecordingError:
    """import_set refuses with RecordingError, names the offending file, and copies nothing."""
    with pytest.raises(RecordingError) as err:
        import_set(art, dest_root=dest_root, prompts_dir=prompts_dir, prices_file=PRICES_FILE)
    if names is not None:
        assert names in str(err.value)
    assert not (dest_root / DAY_S).exists()
    return err.value


@pytest.fixture
def art(tmp_path: Path) -> Path:
    return make_artifact(tmp_path)


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    return tmp_path / "real"


# =================================================================================================
# Criterion 1 (Check): one dev-run records; only with the test key, only live
# =================================================================================================


def dev_out(tmp_path: Path) -> Path:
    return tmp_path / "dev" / "runs" / DAY_S / "v1"


@pytest.mark.parametrize("env", [
    {"ANTHROPIC_API_KEY_DEV": "test-key"},
    {"ANTHROPIC_API_KEY_DEV": "test-key", "ANTHROPIC_API_KEY": ""},
], ids=["dev-key-only", "live-key-empty"])
def test_criterion_1_records_when_live_with_only_the_test_key(tmp_path: Path, env: dict[str, str]) -> None:
    assert record_dir_for(dev_out(tmp_path), None, env) == tmp_path / "dev" / "recordings"


def test_criterion_1_record_dir_is_three_levels_above_the_run_folder(tmp_path: Path) -> None:
    out = tmp_path / "x" / "runs" / DAY_S / "v2"
    assert record_dir_for(out, None, {"ANTHROPIC_API_KEY_DEV": "k"}) == out.parents[2] / "recordings"


@pytest.mark.parametrize("env", [
    {"ANTHROPIC_API_KEY": "live-key"},
    {"ANTHROPIC_API_KEY": "live-key", "ANTHROPIC_API_KEY_DEV": "test-key"},
    {},
    {"ANTHROPIC_API_KEY_DEV": ""},
    {"ANTHROPIC_API_KEY": "", "ANTHROPIC_API_KEY_DEV": ""},
], ids=["prod-live-key", "both-keys", "no-key", "dev-key-empty", "both-empty"])
def test_criterion_1_never_records_without_only_the_test_key(tmp_path: Path, env: dict[str, str]) -> None:
    assert record_dir_for(dev_out(tmp_path), None, env) is None


def test_criterion_1_an_offline_run_never_records(tmp_path: Path) -> None:
    replies = tmp_path / "replies"
    replies.mkdir()
    assert record_dir_for(dev_out(tmp_path), replies, {"ANTHROPIC_API_KEY_DEV": "test-key"}) is None


# =================================================================================================
# Criterion 1 (Check): recordings hold model output only (reply stripping)
# =================================================================================================


def live_reply(text: str, *, extra_blocks: list[dict[str, Any]] | None = None, stop: str = "end_turn",
               rid: str | None = "req_live_1") -> dict[str, Any]:
    """`AnthropicTransport.send`'s mapping: `message.to_dict()` plus `request_id`."""
    blocks: list[dict[str, Any]] = [
        {"type": "thinking", "thinking": f"{THINK_MARK} reasoning that may quote the input", "signature": "sig-abc"},
        {"type": "redacted_thinking", "data": "opaque-redacted"},
    ]
    blocks += extra_blocks or []
    blocks.append({"type": "text", "text": text})
    return {
        "id": "msg_synthetic_1", "type": "message", "role": "assistant", "model": MODEL,
        "content": blocks, "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 812, "output_tokens": 164, "cache_read_input_tokens": 5,
                  "cache_creation_input_tokens": 7,
                  "cache_creation": {"ephemeral_5m_input_tokens": 7, "ephemeral_1h_input_tokens": 0},
                  "service_tier": "standard", "server_tool_use": None},
        "container": None,
        "request_id": rid,
    }


def test_criterion_1_strip_reply_keeps_text_blocks_stop_reason_usage_and_request_id() -> None:
    text = reply_json("cluster")
    got = strip_reply(live_reply(text), "cluster_v1", MODEL)
    assert isinstance(got, RecordingFile)
    assert got.model_dump(mode="json") == {
        "prompt_version": "cluster_v1",
        "model": MODEL,
        "response": {
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 812, "output_tokens": 164, "cache_read_input_tokens": 5,
                      "cache_creation_input_tokens": 7},
        },
        "request_id": "req_live_1",
    }


def test_criterion_1_strip_reply_drops_thinking_blocks_signatures_and_message_fields() -> None:
    dumped = strip_reply(live_reply(reply_json("score")), "score_v1", MODEL).model_dump_json()
    for gone in (THINK_MARK, "sig-abc", "opaque-redacted", "thinking", "msg_synthetic_1", "assistant",
                 "cache_creation\"", "ephemeral", "service_tier", "stop_sequence", "container"):
        assert gone not in dumped


def test_criterion_1_strip_reply_keeps_every_text_block_in_order() -> None:
    first = {"type": "text", "text": "first part"}
    got = strip_reply(live_reply("second part", extra_blocks=[first]), "score_v1", MODEL)
    assert [b.text for b in got.response.content] == ["first part", "second part"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_criterion_1_strip_reply_keeps_a_refusal_or_max_tokens_stop(stop: str) -> None:
    assert strip_reply(live_reply("not json", stop=stop), "score_v1", MODEL).response.stop_reason == stop


class FakeInner:
    """The live transport stand-in: no network. Counts tokens and returns scripted replies."""

    def __init__(self, *replies: Mapping[str, object]) -> None:
        self.replies = list(replies)
        self.counted: list[Mapping[str, object]] = []
        self.sent: list[tuple[Mapping[str, object], str]] = []

    def count_tokens(self, request: Mapping[str, object]) -> int:
        self.counted.append(request)
        return 4321

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        self.sent.append((request, reply_name))
        return self.replies.pop(0)


def request(stage: str) -> dict[str, Any]:
    return {"model": MODEL, "max_tokens": 1000,
            "system": [{"type": "text", "text": f"system prompt {REQUEST_MARK}"}],
            "messages": [{"role": "user", "content": f'<source name="Test Wire">{REQUEST_MARK} {PAGE_TEXT}</source>'}]}


def test_criterion_1_recording_transport_count_tokens_delegates(tmp_path: Path) -> None:
    inner = FakeInner()
    t = RecordingTransport(inner, tmp_path / "rec", VERSIONS)
    req = request("cluster")
    assert t.count_tokens(req) == 4321
    assert inner.counted == [req]
    assert not (tmp_path / "rec" / "replies").exists() or not any((tmp_path / "rec" / "replies").iterdir())


def test_criterion_1_recording_transport_writes_the_stripped_reply_and_returns_the_live_one(tmp_path: Path) -> None:
    live = live_reply(reply_json("cluster"))
    untouched = copy.deepcopy(live)
    inner = FakeInner(live)
    rec = tmp_path / "rec"
    t = RecordingTransport(inner, rec, VERSIONS)
    got = t.send(request("cluster"), "cluster-0")
    assert got == untouched
    assert inner.sent[0][1] == "cluster-0"
    written = json.loads((rec / "replies" / "cluster-0.json").read_text(encoding="utf-8"))
    assert RecordingFile.model_validate(written, strict=True) == strip_reply(untouched, cluster.PROMPT_VERSION, MODEL)


@pytest.mark.parametrize("name,stage", [("cluster-0", "cluster"), ("score-3", "score"),
                                        ("summarise-a1a1a1a1a1a1a1a1", "summarise")])
def test_criterion_1_recording_transport_version_from_the_stage_prefix_model_from_the_request(
        tmp_path: Path, name: str, stage: str) -> None:
    versions = {"cluster": "cluster_vX", "score": "score_vY", "summarise": "summarise_vZ"}
    t = RecordingTransport(FakeInner(live_reply("{}")), tmp_path / "rec", versions)
    req = request(stage) | {"model": "claude-sonnet-5-5"}
    t.send(req, name)
    written = json.loads((tmp_path / "rec" / "replies" / f"{name}.json").read_text(encoding="utf-8"))
    assert written["prompt_version"] == versions[stage]
    assert written["model"] == "claude-sonnet-5-5"


def test_criterion_1_recording_transport_never_writes_the_request_or_thinking(tmp_path: Path) -> None:
    rec = tmp_path / "rec"
    t = RecordingTransport(FakeInner(live_reply(reply_json("summarise"))), rec, VERSIONS)
    t.send(request("summarise"), f"summarise-{STORY_IDS[0]}")
    files = [p for p in rec.rglob("*") if p.is_file()]
    assert [p.relative_to(rec).as_posix() for p in files] == [f"replies/summarise-{STORY_IDS[0]}.json"]
    blob = files[0].read_text(encoding="utf-8")
    for gone in (REQUEST_MARK, THINK_MARK, PAGE_WORDS[0], "system prompt", "messages"):
        assert gone not in blob


def test_criterion_1_recording_transport_a_retry_under_the_same_name_overwrites(tmp_path: Path) -> None:
    rec = tmp_path / "rec"
    t = RecordingTransport(FakeInner(live_reply("first", stop="max_tokens", rid="req_a"),
                                     live_reply(reply_json("score"), rid="req_b")), rec, VERSIONS)
    t.send(request("score"), "score-0")
    t.send(request("score"), "score-0")
    written = json.loads((rec / "replies" / "score-0.json").read_text(encoding="utf-8"))
    assert written["request_id"] == "req_b"
    assert written["response"]["stop_reason"] == "end_turn"
    assert len(list((rec / "replies").iterdir())) == 1


def test_criterion_1_a_recorded_reply_replays_through_the_offline_transport(tmp_path: Path) -> None:
    """`real/<date>/replies/` is a `--replies` folder as it stands (README, File layout)."""
    rec = tmp_path / "rec"
    text = reply_json("cluster")
    RecordingTransport(FakeInner(live_reply(text)), rec, VERSIONS).send(request("cluster"), "cluster-0")
    replayed = RecordedTransport(rec / "replies").send(request("cluster"), "cluster-0")
    assert replayed["content"] == [{"type": "text", "text": text}]
    assert replayed["stop_reason"] == "end_turn"
    assert replayed["request_id"] == "req_live_1"


# =================================================================================================
# Criterion 1 (Check): `finish` writes RSS snippets, manifest and page-window hashes only
# =================================================================================================


SOURCES_YAML = (
    "feeds:\n"
    '  - {name: Test Wire, topic: india, url: "https://news.example.test/feed/test.rss"}\n'
    '  - {name: Other Wire, topic: world, url: "https://news.example.test/feed/other.rss"}\n'
)


class Run:
    """A finished synthetic dev run: dev/runs/<date>/v1/, dev/recordings/replies/, artifacts/."""

    def __init__(self, tmp_path: Path, *, replies: Mapping[str, Mapping[str, Any]] | None = None,
                 full_text: FullTextOutput | None = None, reached_validate: bool = True) -> None:
        self.tmp = tmp_path
        self.out = tmp_path / "dev" / "runs" / DAY_S / "v1"
        self.record = tmp_path / "dev" / "recordings"
        self.artifacts = tmp_path / "artifacts" / DAY_S / "v1"
        self.sources = tmp_path / "sources.yaml"
        self.sources.write_text(SOURCES_YAML, encoding="utf-8")
        state = self.out / "state"
        state.mkdir(parents=True)
        (state / "fetch.json").write_text(FETCH.model_dump_json(), encoding="utf-8")
        (state / "cluster.json").write_text(CLUSTERS.model_dump_json(indent=2), encoding="utf-8")
        (state / "select.json").write_text(SELECT.model_dump_json(), encoding="utf-8")
        (self.out / "log.jsonl").write_text('{"stage": "fetch", "id": "x", "topic": null, "score": null, '
                                            '"kept": true, "decision": "in_window", "reason": "test-wire"}\n')
        (self.out / "cost.jsonl").write_text("")
        if reached_validate:
            (self.out / "summary.jsonl").write_text(
                "".join(json.dumps({"story_id": s, "headline": "h", "summary": words(55), "why": None}) + "\n"
                        for s in STORY_IDS))
            (self.out / "edition.json").write_text('{"synthetic": true}')
            (self.out / "summary.txt").write_text("ok 3 stories\n")
        else:
            (self.out / "summary.txt").write_text("error: synthetic failure\n")
        for name, rec in (replies if replies is not None else default_replies()).items():
            write_json(self.record / "replies" / f"{name}.json", rec)
        self.artifacts.mkdir(parents=True)
        (self.artifacts / "full_text.json").write_text((full_text or default_full_text()).model_dump_json())

    def finish(self) -> Manifest:
        return finish(self.record, self.out, self.artifacts, self.sources, NOW, ENV)


def default_full_text(rss_shared: str = "") -> FullTextOutput:
    """Story 1 has a fetched page (PAGE_TEXT); story 2 fell back to RSS; story 3 has a page that
    repeats `rss_shared` (an RSS description) when given."""
    c1, c2, c3 = CLUSTERS.clusters
    page = SourceText(name=c1.items[0].source, url=c1.items[0].url, text=PAGE_TEXT, from_rss=False)
    rss1 = SourceText(name=c1.items[1].source, url=c1.items[1].url, text=c1.items[1].description, from_rss=True)
    rss2 = SourceText(name=c2.items[0].source, url=c2.items[0].url, text=c2.items[0].description, from_rss=True)
    bodies = [
        Body(story_id=STORY_IDS[0], text=page.text + "\n\n" + rss1.text, from_rss=False, sources=[page, rss1]),
        Body(story_id=STORY_IDS[1], text=rss2.text, from_rss=True, sources=[rss2]),
    ]
    if rss_shared:
        p3 = SourceText(name=c3.items[0].source, url=c3.items[0].url, text=rss_shared, from_rss=False)
        bodies.append(Body(story_id=STORY_IDS[2], text=p3.text, from_rss=False, sources=[p3]))
    return FullTextOutput(bodies=bodies)


def set_files(record: Path) -> list[str]:
    return sorted(p.relative_to(record).as_posix() for p in record.rglob("*") if p.is_file())


def test_criterion_1_finish_writes_only_the_allowed_files(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    expected = ["feeds/other-wire.xml", "feeds/test-wire.xml", "manifest.json", "page-windows.txt"]
    expected += [f"replies/{n}.json" for n in default_replies()]
    expected += ["state/cluster.json", "state/fetch.json", "state/select.json"]
    assert set_files(run.record) == sorted(expected)
    assert not any(p.is_symlink() for p in run.record.rglob("*"))


def test_criterion_1_finish_copies_the_state_files_as_written(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    for name in recordings.STATE_FILES:
        assert (run.record / "state" / name).read_bytes() == (run.out / "state" / name).read_bytes()


def test_criterion_1_finish_never_copies_page_text_summaries_or_costs(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    for p in run.record.rglob("*"):
        assert p.name not in {"full_text.json", "summary.jsonl", "cost.jsonl", "log.jsonl", "edition.json",
                              "summary.txt"}
    for p in run.record.rglob("*"):
        if p.is_file() and p.name != "page-windows.txt":
            text = p.read_text(encoding="utf-8")
            assert not any(w in text for w in PAGE_WORDS), p


def feed_doc(path: Path) -> list[ET.Element]:
    root = ET.fromstring(path.read_bytes())
    assert root.tag == "rss"
    channel = root.find("channel")
    assert channel is not None
    return channel.findall("item")


def test_criterion_1_finish_rebuilds_each_feed_from_fetch_json_with_four_elements_per_item(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    for sid, items in by_source(FETCH.items).items():
        got = feed_doc(run.record / "feeds" / f"{sid}.xml")
        assert len(got) == len(items)
        for el, it in zip(got, items, strict=True):
            assert sorted(child.tag for child in el) == ["description", "link", "pubDate", "title"]
            assert (el.findtext("title"), el.findtext("link"), el.findtext("description")) == (
                it.title, it.url, it.description)
            assert parse_date(el.findtext("pubDate") or "") == it.published_at


def test_criterion_1_finish_feeds_parse_back_to_the_recorded_items(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    for sid, items in by_source(FETCH.items).items():
        raw = parse_feed((run.record / "feeds" / f"{sid}.xml").read_bytes())
        assert [(r.url, r.title, r.description, r.published) for r in raw] == [
            (it.url, it.title, it.description, it.published_at) for it in items]


def test_criterion_1_finish_writes_the_manifest(tmp_path: Path) -> None:
    run = Run(tmp_path)
    got = run.finish()
    on_disk = Manifest.model_validate_json((run.record / "manifest.json").read_bytes(), strict=False)
    assert on_disk == got
    assert got.format == 1
    assert got.made_by == "dev-run.yml"
    assert (got.run_id, got.run_attempt, got.head_sha) == ("4242", "1", "f" * 40)
    assert got.now == NOW
    assert got.edition_date == DAY
    assert got.model == MODEL
    assert got.prompts == prompt_hashes()
    assert got.sources_sha256 == sha256_hex(SOURCES_YAML.encode("utf-8"))
    assert got.replies == {f"{n}.json": r["prompt_version"] for n, r in default_replies().items()}
    assert got.cost_usd == pytest.approx(expected_cost(run.record / "replies"))
    assert got.cost_usd < COST_LIMIT_USD
    assert got.complete is True
    assert got.page_windows == len(PAGE_HASHES)


def test_criterion_1_finish_writes_sorted_page_window_hashes(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    lines = (run.record / "page-windows.txt").read_text(encoding="utf-8").splitlines()
    assert lines == PAGE_HASHES
    assert all(len(h) == recordings.WINDOW_HASH_HEX for h in lines)


def test_criterion_1_finish_on_a_failed_run_still_leaves_a_set_marked_incomplete(tmp_path: Path) -> None:
    replies = {k: v for k, v in default_replies().items() if not k.startswith("summarise-")}
    run = Run(tmp_path, replies=replies, reached_validate=False)
    got = run.finish()
    assert got.complete is False
    assert json.loads((run.record / "manifest.json").read_text(encoding="utf-8"))["complete"] is False
    assert (run.record / "state" / "select.json").is_file()


def test_criterion_1_finish_with_no_page_fetched_records_zero_page_windows(tmp_path: Path) -> None:
    c2 = CLUSTERS.clusters[1]
    rss = SourceText(name=c2.items[0].source, url=c2.items[0].url, text=c2.items[0].description, from_rss=True)
    full = FullTextOutput(bodies=[Body(story_id=STORY_IDS[1], text=rss.text, from_rss=True, sources=[rss])])
    run = Run(tmp_path, full_text=full)
    got = run.finish()
    assert got.page_windows == 0
    assert (run.record / "page-windows.txt").read_text(encoding="utf-8").split() == []


# --- the in-run article-text guard ----------------------------------------------------------------


def with_reply(name: str, rec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    replies = default_replies()
    replies[name] = rec
    return replies


def page_copy(n: int = WINDOW_WORDS, start: int = 3) -> str:
    return " ".join(PAGE_WORDS[start : start + n])


def test_criterion_1_in_run_guard_deletes_the_set_when_a_summary_copies_20_page_words(tmp_path: Path) -> None:
    name = f"summarise-{STORY_IDS[0]}"
    run = Run(tmp_path, replies=with_reply(name, recording("summarise", reply_json(
        "summarise", summary=summary_text(page_copy())))))
    with pytest.raises(RecordingError) as err:
        run.finish()
    assert name in str(err.value)
    assert not any(w in str(err.value) for w in PAGE_WORDS)
    assert not run.record.exists()


def test_criterion_1_in_run_guard_checks_every_file_not_only_summaries(tmp_path: Path) -> None:
    run = Run(tmp_path, replies=with_reply("score-0", recording("score", reply_json(
        "score", reason=f"7 to 8: {page_copy(25, start=0)}"))))
    with pytest.raises(RecordingError) as err:
        run.finish()
    assert "score-0" in str(err.value)
    assert not run.record.exists()


def test_criterion_1_in_run_guard_allows_19_page_words(tmp_path: Path) -> None:
    run = Run(tmp_path, replies=with_reply(f"summarise-{STORY_IDS[0]}", recording("summarise", reply_json(
        "summarise", summary=summary_text(page_copy(WINDOW_WORDS - 1))))))
    run.finish()
    assert (run.record / "manifest.json").is_file()


def test_criterion_1_in_run_guard_exempts_windows_that_are_also_rss_text(tmp_path: Path) -> None:
    """A page that repeats its RSS standfirst: those words are RSS text, and may be recorded."""
    rss_words = f"{CLUSTERS.clusters[2].items[0].description} {words(20, offset=7)}"
    shared = " ".join(rss_words.split()[:WINDOW_WORDS])
    items = [it.model_copy(update={"description": rss_words}) if it.url == HOST + "quarry" else it
             for it in FETCH.items]
    run = Run(tmp_path, replies=with_reply(f"summarise-{STORY_IDS[2]}", recording("summarise", reply_json(
        "summarise", summary=summary_text(shared)))), full_text=default_full_text(rss_shared=rss_words))
    (run.out / "state" / "fetch.json").write_text(FetchOutput(items=items).model_dump_json(), encoding="utf-8")
    run.finish()
    assert (run.record / "manifest.json").is_file()


# --- round trip: what finish writes, import accepts -----------------------------------------------


def test_criterion_1_a_set_written_by_finish_imports_without_page_windows(tmp_path: Path) -> None:
    run = Run(tmp_path)
    run.finish()
    before = tree(run.record)
    dest_root = tmp_path / "real"
    got = import_set(run.record, dest_root=dest_root, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert got == dest_root / DAY_S
    assert tree(got) == {k: v for k, v in before.items() if k != "page-windows.txt"}


# =================================================================================================
# Criterion 1 (Check): import checks (README "Import checks", rules 1 to 9)
# =================================================================================================


def test_import_happy_path_copies_the_set_without_page_windows(art: Path, dest: Path) -> None:
    before = tree(art)
    got = import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert got == dest / DAY_S
    assert tree(got) == {k: v for k, v in before.items() if k != "page-windows.txt"}
    assert tree(art) == before  # the artifact is read, never changed


# Rule 1: only the allowed files, no symlinks, each under MAX_FILE_BYTES.


@pytest.mark.parametrize("extra", [
    "full_text.json", "summary.jsonl", "cost.jsonl", "requests/cluster-0.json", "replies/notes.txt",
    "feeds/test-wire.rss", "state/score.jsonl", "state/full_text.json", "README.md",
], ids=lambda p: p.replace("/", "_"))
def test_criterion_1_import_rule_1_refuses_any_other_file(art: Path, dest: Path, extra: str) -> None:
    (art / extra).parent.mkdir(parents=True, exist_ok=True)
    (art / extra).write_text("{}", encoding="utf-8")
    assert_refused(art, dest, Path(extra).name)


def test_criterion_1_import_rule_1_refuses_a_symlink(art: Path, dest: Path, tmp_path: Path) -> None:
    target = tmp_path / "outside.json"
    target.write_text((art / "state" / "select.json").read_text(encoding="utf-8"), encoding="utf-8")
    (art / "state" / "select.json").unlink()
    os.symlink(target, art / "state" / "select.json")
    assert_refused(art, dest, "select.json")


def test_criterion_1_import_rule_1_refuses_a_symlinked_folder(art: Path, dest: Path, tmp_path: Path) -> None:
    moved = tmp_path / "feeds-elsewhere"
    shutil.move(str(art / "feeds"), moved)
    os.symlink(moved, art / "feeds", target_is_directory=True)
    assert_refused(art, dest, "feeds")


def test_criterion_1_import_rule_1_refuses_a_file_over_the_size_cap(art: Path, dest: Path) -> None:
    path = art / "state" / "fetch.json"
    data = path.read_bytes()
    path.write_bytes(data[:-1] + b" " * (MAX_FILE_BYTES + 1 - len(data)) + data[-1:])
    assert path.stat().st_size > MAX_FILE_BYTES
    assert_refused(art, dest, "fetch.json")


# Rule 2: manifest strict, complete, replies listed exactly with their versions.


def test_criterion_1_import_rule_2_refuses_an_incomplete_set(art: Path, dest: Path) -> None:
    edit_manifest(art, complete=False)
    assert_refused(art, dest, "manifest.json")


@pytest.mark.parametrize("change", [
    {"extra_key": 1}, {"format": 2}, {"made_by": "by-hand"}, {"page_windows": -1}, {"cost_usd": "0.01"},
], ids=["extra-key", "format-2", "made-by-hand", "negative-windows", "cost-as-string"])
def test_criterion_1_import_rule_2_refuses_a_manifest_that_is_not_strict(
        art: Path, dest: Path, change: dict[str, object]) -> None:
    edit_manifest(art, **change)
    assert_refused(art, dest, "manifest.json")


def test_criterion_1_import_rule_2_refuses_a_missing_manifest(art: Path, dest: Path) -> None:
    (art / "manifest.json").unlink()
    assert_refused(art, dest, "manifest.json")


def test_criterion_1_import_rule_2_refuses_a_reply_file_the_manifest_does_not_list(art: Path, dest: Path) -> None:
    write_json(art / "replies" / "score-1.json", recording("score", reply_json("score")))
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    manifest["cost_usd"] = expected_cost(art / "replies")
    write_json(art / "manifest.json", manifest)
    assert_refused(art, dest, "score-1.json")


def test_criterion_1_import_rule_2_refuses_a_listed_reply_that_is_missing(art: Path, dest: Path) -> None:
    (art / "replies" / "score-0.json").unlink()
    write_json(art / "replies" / "score-1.json", recording("score", reply_json("score")))
    resync(art)
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    manifest["replies"]["score-0.json"] = score.PROMPT_VERSION
    write_json(art / "manifest.json", manifest)
    assert_refused(art, dest, "score-0.json")


def test_criterion_1_import_rule_2_refuses_a_listed_version_that_differs_from_the_file(art: Path, dest: Path) -> None:
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    manifest["replies"]["cluster-0.json"] = score.PROMPT_VERSION
    write_json(art / "manifest.json", manifest)
    assert_refused(art, dest, "cluster-0.json")


# Rule 3: reply files strict, text blocks only, schema-valid text, all three stages.


def plant(art: Path, name: str, rec: dict[str, Any]) -> None:
    write_json(art / "replies" / f"{name}.json", rec)
    resync(art)


def test_criterion_1_import_rule_3_refuses_a_thinking_block(art: Path, dest: Path) -> None:
    rec = recording("cluster", reply_json("cluster"))
    rec["response"]["content"].insert(0, {"type": "thinking", "thinking": "synthetic", "signature": "s"})
    plant(art, "cluster-0", rec)
    assert_refused(art, dest, "cluster-0.json")


@pytest.mark.parametrize("where", ["top", "response", "usage", "block"])
def test_criterion_1_import_rule_3_refuses_extra_keys(art: Path, dest: Path, where: str) -> None:
    rec = recording("score", reply_json("score"))
    target = {"top": rec, "response": rec["response"], "usage": rec["response"]["usage"],
              "block": rec["response"]["content"][0]}[where]
    target["id" if where != "usage" else "cache_creation"] = "msg_synthetic"
    plant(art, "score-0", rec)
    assert_refused(art, dest, "score-0.json")


def test_criterion_1_import_rule_3_refuses_a_request_stored_in_a_reply(art: Path, dest: Path) -> None:
    rec = recording("score", reply_json("score"))
    rec["request"] = {"model": MODEL, "messages": []}
    plant(art, "score-0", rec)
    assert_refused(art, dest, "score-0.json")


@pytest.mark.parametrize("stage,text", [
    ("cluster", json.dumps({"clusters": [{"urls": "not a list"}]})),
    ("score", json.dumps({"scores": [{"cluster_id": "x"}]})),
    ("summarise", json.dumps({"headline": "h", "summary": "s"})),
    ("summarise", "not json at all"),
], ids=["cluster-bad", "score-missing-keys", "summarise-no-why", "not-json"])
def test_criterion_1_import_rule_3_refuses_text_off_the_stage_reply_schema(
        art: Path, dest: Path, stage: str, text: str) -> None:
    name = {"cluster": "cluster-0", "score": "score-0", "summarise": f"summarise-{STORY_IDS[0]}"}[stage]
    plant(art, name, recording(stage, text))
    assert_refused(art, dest, f"{name}.json")


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_criterion_1_import_rule_3_accepts_off_schema_text_on_a_refusal_or_max_tokens_stop(
        art: Path, dest: Path, stop: str) -> None:
    plant(art, "score-1", recording("score", "I can't help with that", stop=stop))
    got = import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert (got / "replies" / "score-1.json").is_file()


@pytest.mark.parametrize("stage", ["cluster", "score", "summarise"])
def test_criterion_1_import_rule_3_refuses_a_set_missing_a_stage(art: Path, dest: Path, stage: str) -> None:
    for p in (art / "replies").glob(f"{stage}-*.json"):
        p.unlink()
    resync(art)
    assert_refused(art, dest, None)


def test_criterion_1_import_rule_3_refuses_a_reply_named_for_no_stage(art: Path, dest: Path) -> None:
    plant(art, "select-0", recording("score", reply_json("score")))
    assert_refused(art, dest, "select-0.json")


# Rule 4: each prompt version is the stage's PROMPT_VERSION and its hash is the current file's.


def prompts_copy(tmp_path: Path) -> Path:
    out = tmp_path / "prompts"
    shutil.copytree(PROMPTS, out)
    return out


def test_criterion_1_import_rule_4_refuses_a_set_made_by_different_prompt_text(
        art: Path, dest: Path, tmp_path: Path) -> None:
    prompts = prompts_copy(tmp_path)
    with (prompts / f"{score.PROMPT_VERSION}.md").open("a", encoding="utf-8") as f:
        f.write("\nOne more synthetic instruction line.\n")
    assert_refused(art, dest, score.PROMPT_VERSION, prompts_dir=prompts)


def test_criterion_1_import_rule_4_refuses_a_manifest_hash_that_is_not_the_files(art: Path, dest: Path) -> None:
    hashes = prompt_hashes()
    hashes[cluster.PROMPT_VERSION] = "0" * 64
    edit_manifest(art, prompts=hashes)
    assert_refused(art, dest, cluster.PROMPT_VERSION)


def test_criterion_1_import_rule_4_refuses_a_version_that_is_not_the_stages_current_one(
        art: Path, dest: Path, tmp_path: Path) -> None:
    prompts = prompts_copy(tmp_path)
    (prompts / "score_v9.md").write_text("Synthetic score prompt, version 9.\n", encoding="utf-8")
    rec = recording("score", reply_json("score"), version="score_v9")
    plant(art, "score-0", rec)
    hashes = prompt_hashes()
    del hashes[score.PROMPT_VERSION]
    hashes["score_v9"] = sha256_hex((prompts / "score_v9.md").read_bytes())
    edit_manifest(art, prompts=hashes)
    assert_refused(art, dest, "score_v9", prompts_dir=prompts)


def test_criterion_1_import_rule_4_refuses_a_version_with_no_prompt_file(art: Path, dest: Path) -> None:
    plant(art, "score-0", recording("score", reply_json("score"), version="score_v9"))
    edit_manifest(art, prompts=prompt_hashes() | {"score_v9": "1" * 64})
    assert_refused(art, dest, "score_v9")


# Rule 5: cost recomputed from usage matches the manifest and is under $0.50.


def test_criterion_1_import_rule_5_refuses_a_cost_that_does_not_match_the_usage(art: Path, dest: Path) -> None:
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    edit_manifest(art, cost_usd=manifest["cost_usd"] + 0.01)
    assert_refused(art, dest, "manifest.json")


def test_criterion_1_import_rule_5_refuses_a_set_costing_50_cents_or_more(art: Path, dest: Path) -> None:
    # 1,000,000 output tokens on Haiku 5.5 at $0.50 a million: the set costs over $0.50 by itself.
    name = f"summarise-{STORY_IDS[1]}"
    plant(art, name, recording("summarise", reply_json("summarise"), tokens=(1000, 1_000_000)))
    manifest = json.loads((art / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cost_usd"] >= COST_LIMIT_USD
    assert_refused(art, dest, None)


def test_criterion_1_import_rule_5_refuses_an_unpriced_model(art: Path, dest: Path) -> None:
    rec = recording("score", reply_json("score"))
    rec["model"] = "claude-unknown-0"
    write_json(art / "replies" / "score-0.json", rec)
    assert_refused(art, dest, None)


# Rule 6: each feed parses, has only the four item elements, and matches fetch.json item for item.


def test_criterion_1_import_rule_6_refuses_full_text_elements_in_a_feed(art: Path, dest: Path) -> None:
    items = by_source(FETCH.items)["test-wire"]
    extra = '<encoded xmlns="http://purl.org/rss/1.0/modules/content/">synthetic body</encoded>'
    (art / "feeds" / "test-wire.xml").write_bytes(rss_bytes(items, extra_item_xml=extra))
    assert_refused(art, dest, "test-wire.xml")


@pytest.mark.parametrize("element", ["guid", "author", "category"])
def test_criterion_1_import_rule_6_refuses_any_fifth_item_element(art: Path, dest: Path, element: str) -> None:
    items = by_source(FETCH.items)["other-wire"]
    (art / "feeds" / "other-wire.xml").write_bytes(rss_bytes(items, extra_item_xml=f"<{element}>x</{element}>"))
    assert_refused(art, dest, "other-wire.xml")


def test_criterion_1_import_rule_6_refuses_a_feed_that_does_not_parse(art: Path, dest: Path) -> None:
    (art / "feeds" / "test-wire.xml").write_bytes(b"<rss><channel><item>")
    assert_refused(art, dest, "test-wire.xml")


@pytest.mark.parametrize("change", ["title", "description", "link", "published_at"])
def test_criterion_1_import_rule_6_refuses_an_item_that_differs_from_fetch_json(
        art: Path, dest: Path, change: str) -> None:
    items = by_source(FETCH.items)["test-wire"]
    value: object = {"title": "A different synthetic title", "description": "A different synthetic description",
                     "link": HOST + "elsewhere", "published_at": items[0].published_at + timedelta(hours=1)}[change]
    first = items[0].model_copy(update={"url" if change == "link" else change: value})
    (art / "feeds" / "test-wire.xml").write_bytes(rss_bytes([first, *items[1:]]))
    assert_refused(art, dest, "test-wire.xml")


def test_criterion_1_import_rule_6_refuses_a_feed_missing_an_item(art: Path, dest: Path) -> None:
    items = by_source(FETCH.items)["test-wire"]
    (art / "feeds" / "test-wire.xml").write_bytes(rss_bytes(items[:1]))
    assert_refused(art, dest, "test-wire.xml")


def test_criterion_1_import_rule_6_refuses_a_feed_with_an_item_fetch_json_lacks(art: Path, dest: Path) -> None:
    items = by_source(FETCH.items)["test-wire"]
    added = items[0].model_copy(update={"url": HOST + "extra", "title": "Extra synthetic item"})
    (art / "feeds" / "test-wire.xml").write_bytes(rss_bytes([*items, added]))
    assert_refused(art, dest, "test-wire.xml")


def test_criterion_1_import_rule_6_refuses_a_feed_for_a_source_fetch_json_lacks(art: Path, dest: Path) -> None:
    (art / "feeds" / "third-wire.xml").write_bytes(rss_bytes(by_source(FETCH.items)["test-wire"]))
    assert_refused(art, dest, "third-wire.xml")


# Rule 7: no 20-word window of the set hashes to a line of page-windows.txt.


def test_criterion_1_import_rule_7_refuses_a_reply_holding_a_hashed_page_window(art: Path, dest: Path) -> None:
    name = f"summarise-{STORY_IDS[0]}"
    plant(art, name, recording("summarise", reply_json("summarise", summary=summary_text(page_copy()))))
    err = assert_refused(art, dest, f"{name}.json")
    assert not any(w in str(err) for w in PAGE_WORDS)


def test_criterion_1_import_rule_7_hashes_any_planted_window(art: Path, dest: Path) -> None:
    """The hash file is all import knows of the page: plant a window's hash, then the window."""
    window = [f"zebrasyn{i:02d}" for i in range(WINDOW_WORDS)]  # words found nowhere else in the set
    with (art / "page-windows.txt").open("a", encoding="utf-8") as f:
        f.write(window_hash(window) + "\n")
    lines = sorted((art / "page-windows.txt").read_text(encoding="utf-8").split())
    (art / "page-windows.txt").write_text("".join(h + "\n" for h in lines), encoding="utf-8")
    edit_manifest(art, page_windows=len(lines))
    plant(art, "score-0", recording("score", reply_json("score", reason="7 to 8: " + " ".join(window))))
    assert_refused(art, dest, "score-0.json")


def test_criterion_1_import_rule_7_allows_19_page_words(art: Path, dest: Path) -> None:
    plant(art, f"summarise-{STORY_IDS[0]}", recording("summarise", reply_json(
        "summarise", summary=summary_text(page_copy(WINDOW_WORDS - 1)))))
    assert import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE) == dest / DAY_S


# Rule 8: pipeline.eval.leak finds no held-out id, URL or title in the set.


def heldout_id() -> str:
    """A real held-out id, read at run time so it is never written into a committed file."""
    return sorted(split.load_heldout_ids(ROOT / split.MANIFEST_PATH))[0]


def test_criterion_1_import_rule_8_refuses_a_held_out_id_in_the_set(art: Path, dest: Path) -> None:
    plant(art, "score-0", recording("score", reply_json("score", reason=f"7 to 8: compare {heldout_id()}")))
    assert_refused(art, dest, "score-0.json")


def test_criterion_1_import_rule_8_refuses_a_held_out_id_in_a_file_name(art: Path, dest: Path) -> None:
    name = f"summarise-{heldout_id()}abcd"
    plant(art, name, recording("summarise", reply_json("summarise")))
    assert_refused(art, dest, None)


# Rule 9: the destination folder must not exist (new-only sets).


def test_criterion_1_import_rule_9_refuses_an_existing_destination(art: Path, dest: Path) -> None:
    existing = dest / DAY_S
    existing.mkdir(parents=True)
    (existing / "manifest.json").write_text('{"kept": true}', encoding="utf-8")
    with pytest.raises(RecordingError):
        import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert tree(existing) == {"manifest.json": b'{"kept": true}'}


def test_criterion_1_import_rule_9_a_second_import_of_the_same_day_is_refused(art: Path, dest: Path) -> None:
    first = import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    kept = tree(first)
    with pytest.raises(RecordingError):
        import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert tree(first) == kept


def test_criterion_1_import_the_set_goes_under_its_edition_date(art: Path, dest: Path) -> None:
    edit_manifest(art, edition_date="2026-12-12", now=(NOW + timedelta(days=1)).isoformat())
    got = import_set(art, dest_root=dest, prompts_dir=PROMPTS, prices_file=PRICES_FILE)
    assert got == dest / "2026-12-12"


# --- the import CLI -------------------------------------------------------------------------------


def test_criterion_1_cli_import_prints_the_new_folder_and_exits_0(
        art: Path, dest: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert recordings.main(["import", str(art), "--to", str(dest)]) == 0
    assert str(dest / DAY_S) in capsys.readouterr().out
    assert (dest / DAY_S / "manifest.json").is_file()


def test_criterion_1_cli_import_refusal_exits_1_with_an_error_line_and_no_words(
        art: Path, dest: Path, capsys: pytest.CaptureFixture[str]) -> None:
    name = f"summarise-{STORY_IDS[0]}"
    plant(art, name, recording("summarise", reply_json("summarise", summary=summary_text(page_copy()))))
    assert recordings.main(["import", str(art), "--to", str(dest)]) == 1
    captured = capsys.readouterr()
    shown = captured.out + captured.err
    assert "error: RecordingError:" in shown
    assert name in shown
    assert not any(w in shown for w in PAGE_WORDS)
    assert not (dest / DAY_S).exists()


# =================================================================================================
# Criterion 3 (CI): a prompt file changed without recordings made by that version fails
# =================================================================================================


def real_set(real_dir: Path, day: str, prompts_dir: Path, versions: Mapping[str, str] = VERSIONS,
             reply_versions: Mapping[str, str] | None = None) -> Path:
    """A minimal committed set for check_prompts: a manifest and reply files."""
    folder = real_dir / day
    reply_versions = dict(reply_versions if reply_versions is not None else
                          {"cluster-0": versions["cluster"], "score-0": versions["score"],
                           f"summarise-{STORY_IDS[0]}": versions["summarise"]})
    for name, version in reply_versions.items():
        stage = name.split("-", 1)[0]
        write_json(folder / "replies" / f"{name}.json",
                   recording(stage, reply_json(stage), version=version))
    write_json(folder / "manifest.json", {
        "format": 1, "made_by": "dev-run.yml", "run_id": "1", "run_attempt": "1", "head_sha": "f" * 40,
        "now": NOW.isoformat(), "edition_date": day, "model": MODEL,
        "prompts": prompt_hashes(prompts_dir, versions), "sources_sha256": "0" * 64,
        "replies": {f"{n}.json": v for n, v in reply_versions.items()},
        "cost_usd": expected_cost(folder / "replies"), "complete": True, "page_windows": 0,
    })
    return folder


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    """A prompts folder holding only each stage's current prompt file.

    Older versions that sit in pipeline/prompts/ are covered by older real sets in the repo; these
    synthetic tests start from one set made by the current versions, so they copy only those files
    and stay independent of how many versions the folder holds.
    """
    out = tmp_path / "prompts"
    out.mkdir()
    for version in VERSIONS.values():
        shutil.copyfile(PROMPTS / f"{version}.md", out / f"{version}.md")
    return out


def next_version(stage: str) -> str:
    """A prompt version for the stage that is newer than its current one and not yet a file."""
    current = VERSIONS[stage]
    number = int(current.rsplit("_v", 1)[1])
    return f"{stage}_v{number + 1}"


def test_criterion_3_passes_when_every_prompt_file_has_a_set_made_by_it(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts)
    assert check_prompts(prompts, real) == []


def test_criterion_3_a_prompt_edited_in_place_fails(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts)
    with (prompts / f"{score.PROMPT_VERSION}.md").open("a", encoding="utf-8") as f:
        f.write("\nA synthetic edit.\n")
    problems = check_prompts(prompts, real)
    assert len(problems) == 1
    assert score.PROMPT_VERSION in problems[0]


def test_criterion_3_a_new_version_without_a_set_fails(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts)
    new = next_version("score")
    assert not (prompts / f"{new}.md").exists()
    (prompts / f"{new}.md").write_text("A synthetic new-version prompt.\n", encoding="utf-8")
    problems = check_prompts(prompts, real)
    assert len(problems) == 1
    assert new in problems[0]


def test_criterion_3_a_new_version_with_its_own_set_passes(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts)
    new = next_version("score")
    assert not (prompts / f"{new}.md").exists()
    (prompts / f"{new}.md").write_text("A synthetic new-version prompt.\n", encoding="utf-8")
    real_set(real, "2026-12-12", prompts, versions=VERSIONS | {"score": new})
    assert check_prompts(prompts, real) == []


def test_criterion_3_a_listed_version_with_no_reply_file_of_it_fails(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts, reply_versions={"cluster-0": VERSIONS["cluster"], "score-0": VERSIONS["score"]})
    problems = check_prompts(prompts, real)
    assert len(problems) == 1
    assert summarise.PROMPT_VERSION in problems[0]


def test_criterion_3_no_real_sets_fails_for_every_prompt_file(tmp_path: Path, prompts: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    problems = check_prompts(prompts, real)
    assert len(problems) == len(list(prompts.glob("*.md")))
    for path in prompts.glob("*.md"):
        assert any(path.stem in p for p in problems)


def test_criterion_3_hand_written_fixtures_outside_real_never_count(tmp_path: Path, prompts: Path) -> None:
    recorded = tmp_path / "recorded"
    real_set(recorded, "cluster", prompts)  # a sibling folder of real/, like fixtures/recorded/cluster/
    shutil.copytree(ROOT / "pipeline" / "tests" / "fixtures" / "recorded" / "score", recorded / "score")
    real = recorded / "real"
    real.mkdir()
    assert len(check_prompts(prompts, real)) == len(list(prompts.glob("*.md")))


def test_criterion_3_an_older_set_does_not_cover_an_edited_prompt(tmp_path: Path, prompts: Path) -> None:
    """Sets are new-only: the set made by the old text stays, and the edited text needs its own."""
    real = tmp_path / "real"
    real_set(real, DAY_S, prompts)
    path = prompts / f"{cluster.PROMPT_VERSION}.md"
    path.write_bytes(path.read_bytes() + b"\nedit\n")
    assert [p for p in check_prompts(prompts, real) if cluster.PROMPT_VERSION in p]
    real_set(real, "2026-12-12", prompts)
    assert check_prompts(prompts, real) == []
