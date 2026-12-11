"""R1 fix round 1: red tests for the gaps a pre-PR review found in the recorder's hooks.

Written from issue R1's criteria, pipeline/README.md "Real recordings (issue R1)" (Flow, step 2:
`run.py` asks `record_dir_for`, `llm.make_meter` wraps the live transport in `RecordingTransport`,
`finish` runs at the end of every run and a guard hit deletes the set and fails the run), the
contract docstrings in pipeline/recordings.py, and the reviewer's findings as relayed:

1. `llm.make_meter` wraps in `RecordingTransport` only with the test key alone; `run.main` with the
   live key leaves no `dev/recordings/`; an in-run guard hit exits 1 and deletes the set, and
   `summary.txt` names the file and quotes no words.
2. `finish` refuses (deletes the set, raises) when `summarise-*` replies exist but `full_text.json`
   is missing, instead of passing with `page_windows` 0.
3. `record_dir_for` with a shallow `--out` (fewer than three parents) returns None, never raises;
   `run.main` still runs.
4. `.gitignore` ignores `/dev/` and `/recordings/` at the repo root.
5. An error from a malformed `full_text.json` names only the exception type, never input text.

Every fixture is synthetic (made-up words on a made-up host). No network (the live transport is
replaced by an in-memory fake), no key (dummy values only), fixed clock and zone.
"""
from __future__ import annotations

import json
import logging
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from pipeline import llm, recordings
from pipeline import run as runner
from pipeline.__main__ import main as cli_main
from pipeline.meter import RecordedTransport
from pipeline.models import Body, FullTextOutput, RunContext, SourceText
from pipeline.recordings import RecordingError, RecordingTransport, record_dir_for
from pipeline.tests.test_recordings import (
    CLUSTERS,
    DAY,
    DAY_S,
    FETCH,
    NOW,
    SELECT,
    SOURCES_YAML,
    STORY_IDS,
    VOCAB,
    Run,
    default_replies,
    recording,
    write_json,
)

ROOT = Path(__file__).resolve().parents[2]
KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_DEV", "ANTHROPIC_AUTH_TOKEN")
LIVE = "sk-ant-dummy-live-key-not-real-1111"
DEV = "sk-ant-dummy-dev-key-not-real-2222"

# Synthetic fetched-page words for the run-level tests: 50 of them, so the story is not thin.
PAGE_WORDS = [f"wombatpage{i:02d}" for i in range(50)]
PAGE_TEXT = " ".join(PAGE_WORDS)
# A distinctive phrase standing in for input text inside a malformed full_text.json.
SECRET = "platypusq velvetq quorumq lanternq elevenq"


def words(n: int, offset: int = 0) -> str:
    return " ".join(VOCAB[(i + offset) % len(VOCAB)] for i in range(n))


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")
    for name, value in (("GITHUB_RUN_ID", "4242"), ("GITHUB_RUN_ATTEMPT", "1"), ("GITHUB_SHA", "f" * 40)):
        monkeypatch.setenv(name, value)


def set_keys(monkeypatch: pytest.MonkeyPatch, keys: Mapping[str, str]) -> None:
    for name, value in keys.items():
        monkeypatch.setenv(name, value)


KEY_CASES = {
    "live-key": {"ANTHROPIC_API_KEY": LIVE},
    "both-keys": {"ANTHROPIC_API_KEY": LIVE, "ANTHROPIC_API_KEY_DEV": DEV},
    "no-key": {},
}


# --- a live transport that never opens a socket -----------------------------------------------------


class FakeLive:
    """Stands in for `AnthropicTransport()` (no network, no key): serves the recorded replies in
    `FakeLive.replies_dir` in the live mapping's shape. `on_send` (if set) runs before each send."""

    replies_dir: Path
    on_send: Any = None
    made = 0

    def __init__(self) -> None:
        type(self).made += 1
        self._inner = RecordedTransport(type(self).replies_dir)

    def count_tokens(self, request: Mapping[str, object]) -> int:
        return self._inner.count_tokens(request)

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        hook = type(self).on_send
        if hook is not None:
            hook(reply_name)
        return self._inner.send(request, reply_name)


def fake_live(monkeypatch: pytest.MonkeyPatch, replies_dir: Path, on_send: Any = None) -> type[FakeLive]:
    cls = type("FakeLiveT", (FakeLive,), {"replies_dir": replies_dir, "on_send": on_send, "made": 0})
    monkeypatch.setattr(llm, "AnthropicTransport", cls)
    return cls


def write_replies(folder: Path, replies: Mapping[str, Mapping[str, Any]]) -> Path:
    for name, rec in replies.items():
        write_json(folder / f"{name}.json", rec)
    return folder


def ctx_for(out_dir: Path, tmp_path: Path) -> RunContext:
    return RunContext(now=NOW, edition_date=DAY, edition_version=1, feeds_dir=tmp_path / "feeds",
                      sources_file=tmp_path / "sources.yaml", artifacts_dir=tmp_path / "artifacts" / DAY_S / "v1",
                      out_dir=out_dir)


# =================================================================================================
# Gap 1: make_meter wraps only with the test key alone
# =================================================================================================


def test_criterion_1_make_meter_wraps_the_live_transport_with_the_test_key_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_live(monkeypatch, write_replies(tmp_path / "fake", default_replies()))
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    out = tmp_path / "dev" / "runs" / DAY_S / "v1"
    meter = llm.make_meter(ctx_for(out, tmp_path))
    assert isinstance(meter.transport, RecordingTransport)


@pytest.mark.parametrize("keys", list(KEY_CASES.values()), ids=list(KEY_CASES))
def test_criterion_1_make_meter_never_wraps_with_the_live_key_both_keys_or_no_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keys: dict[str, str]) -> None:
    fake_live(monkeypatch, write_replies(tmp_path / "fake", default_replies()))
    set_keys(monkeypatch, keys)
    out = tmp_path / "dev" / "runs" / DAY_S / "v1"
    meter = llm.make_meter(ctx_for(out, tmp_path))
    assert not isinstance(meter.transport, RecordingTransport)
    assert not (tmp_path / "dev" / "recordings").exists()


def test_criterion_1_make_meter_never_wraps_an_offline_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    out = tmp_path / "dev" / "runs" / DAY_S / "v1"
    ctx = ctx_for(out, tmp_path).model_copy(update={"replies_dir": write_replies(tmp_path / "r", default_replies())})
    meter = llm.make_meter(ctx)
    assert not isinstance(meter.transport, RecordingTransport)


# =================================================================================================
# Gap 1 (run level): a live dev-run layout, driven through `python -m pipeline run`
# =================================================================================================


def seed_run(tmp_path: Path, out: Path, *, full_text: FullTextOutput | None = None) -> list[str]:
    """A resumable run folder: fetch, cluster and select state already written, and the run's
    full_text.json already in its artifact folder (so the run never fetches a page). Score and
    summarise still call the (fake) live transport."""
    (tmp_path / "feeds").mkdir(exist_ok=True)
    (tmp_path / "sources.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    state = out / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "fetch.json").write_text(FETCH.model_dump_json(), encoding="utf-8")
    (state / "cluster.json").write_text(CLUSTERS.model_dump_json(), encoding="utf-8")
    (state / "select.json").write_text(SELECT.model_dump_json(), encoding="utf-8")
    art = runner.ARTIFACTS / DAY_S / "v1"
    art.mkdir(parents=True, exist_ok=True)
    (art / "full_text.json").write_text((full_text or run_full_text()).model_dump_json(), encoding="utf-8")
    return ["run", "--now", NOW.isoformat(), "--feeds", str(tmp_path / "feeds"),
            "--sources", str(tmp_path / "sources.yaml"), "--out", str(out)]


def run_full_text() -> FullTextOutput:
    """Story 1 has a 50-word fetched page; stories 2 and 3 fell back to RSS (thin)."""
    bodies = []
    for i, c in enumerate(CLUSTERS.clusters):
        it = c.items[0]
        if i == 0:
            page = SourceText(name=it.source, url=it.url, text=PAGE_TEXT, from_rss=False)
            bodies.append(Body(story_id=STORY_IDS[0], text=page.text, from_rss=False, sources=[page]))
        else:
            rss = SourceText(name=it.source, url=it.url, text=it.description, from_rss=True)
            bodies.append(Body(story_id=STORY_IDS[i], text=rss.text, from_rss=True, sources=[rss]))
    return FullTextOutput(bodies=bodies)


def summarise_reply(summary: str) -> dict[str, Any]:
    text = json.dumps({"headline": "Synthetic amber birch cobalt dune", "summary": summary,
                       "why": words(30, offset=5)})
    return recording("summarise", text)


def copying_summary() -> str:
    """55 words, 25 of them copied in order from the synthetic fetched page."""
    return f"{words(15)} {' '.join(PAGE_WORDS[5:30])} {words(15, offset=4)}"


def live_replies(tmp_path: Path, summary: str | None = None) -> Path:
    replies = default_replies()
    replies[f"summarise-{STORY_IDS[0]}"] = summarise_reply(summary or words(55, offset=2))
    return write_replies(tmp_path / "fake", replies)


def dev_layout(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "dev" / "runs" / DAY_S / "v1", tmp_path / "dev" / "recordings"


@pytest.mark.parametrize("keys", [KEY_CASES["live-key"], KEY_CASES["both-keys"]], ids=["live-key", "both-keys"])
def test_criterion_1_run_with_the_live_key_leaves_no_recordings_folder(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keys: dict[str, str]) -> None:
    monkeypatch.chdir(tmp_path)
    out, record = dev_layout(tmp_path)
    argv = seed_run(tmp_path, out)
    fake = fake_live(monkeypatch, live_replies(tmp_path))
    set_keys(monkeypatch, keys)
    assert cli_main([*argv, "--kill-after", "score"]) == runner.EXIT_KILLED
    assert fake.made >= 1  # the run went live (through the fake), so the recorder had its chance
    assert not record.exists()
    assert not (tmp_path / "recordings").exists()


def test_criterion_1_run_in_run_guard_hit_exits_1_and_deletes_the_set(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    out, record = dev_layout(tmp_path)
    argv = seed_run(tmp_path, out)
    fake_live(monkeypatch, live_replies(tmp_path, summary=copying_summary()))
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    with caplog.at_level(logging.DEBUG):
        code = cli_main(argv)
    assert code == runner.EXIT_ERROR
    assert not record.exists()
    line = (out / "summary.txt").read_text(encoding="utf-8")
    assert line.startswith("error:")
    assert f"summarise-{STORY_IDS[0]}" in line
    seen = line + caplog.text + "".join(capsys.readouterr())
    assert not any(w in seen for w in PAGE_WORDS)


# =================================================================================================
# Gap 2: summarise replies with no full_text.json is refused
# =================================================================================================


def test_criterion_1_finish_refuses_summarise_replies_without_full_text_json(tmp_path: Path) -> None:
    run = Run(tmp_path)
    (run.artifacts / "full_text.json").unlink()
    with pytest.raises(RecordingError) as err:
        run.finish()
    assert "full_text.json" in str(err.value)
    assert not run.record.exists()


def test_criterion_1_finish_refuses_summarise_replies_with_no_artifact_folder(tmp_path: Path) -> None:
    run = Run(tmp_path)
    (run.artifacts / "full_text.json").unlink()
    run.artifacts.rmdir()
    with pytest.raises(RecordingError):
        run.finish()
    assert not run.record.exists()


# =================================================================================================
# Gap 3: a shallow --out never crashes the recorder
# =================================================================================================


@pytest.mark.parametrize("out", [Path("v1"), Path("runs/v1"), Path("a/b"), Path(".")],
                         ids=["v1", "runs-v1", "a-b", "dot"])
def test_criterion_1_record_dir_for_a_shallow_out_is_none(out: Path) -> None:
    assert record_dir_for(out, None, {"ANTHROPIC_API_KEY_DEV": DEV}) is None


def test_criterion_1_run_with_a_shallow_out_and_the_test_key_still_runs(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    argv = seed_run(tmp_path, Path("v1"))
    fake_live(monkeypatch, live_replies(tmp_path))
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    assert cli_main([*argv, "--kill-after", "score"]) == runner.EXIT_KILLED
    assert not (tmp_path / "v1" / "summary.txt").exists()
    assert not (tmp_path / "recordings").exists()


# =================================================================================================
# Gap 4: the recorder's output folders are git-ignored at the repo root
# =================================================================================================


def ignored(path: str) -> bool:
    got = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", path],
                         capture_output=True, text=True, check=False)
    assert got.returncode in (0, 1), got.stderr
    return got.returncode == 0


@pytest.mark.parametrize("path", ["dev/", "dev/recordings/manifest.json", "dev/runs/2026-12-11/v1/summary.txt",
                                  "recordings/", "recordings/replies/cluster-0.json"])
def test_criterion_1_gitignore_ignores_dev_and_recordings_at_the_root(path: str) -> None:
    assert ignored(path)


def test_criterion_1_gitignore_keeps_committed_real_sets_and_nested_names(tmp_path: Path) -> None:
    assert ignored("dev/recordings/manifest.json")
    assert not ignored("pipeline/tests/fixtures/recorded/real/2026-12-11/manifest.json")
    assert not ignored("pipeline/dev/x.py")
    assert not ignored("pipeline/recordings.py")


# =================================================================================================
# Gap 5: a malformed full_text.json is reported by exception type only
# =================================================================================================


MALFORMED = {
    "truncated-json": '{"bodies": [{"story_id": "x", "text": "' + SECRET,
    "wrong-type": json.dumps({"bodies": [{"story_id": STORY_IDS[0], "text": SECRET, "from_rss": SECRET,
                                          "sources": [{"name": SECRET, "url": SECRET, "text": SECRET,
                                                       "from_rss": SECRET}]}]}),
    "not-an-object": json.dumps([SECRET]),
}


@pytest.mark.parametrize("raw", list(MALFORMED.values()), ids=list(MALFORMED))
def test_criterion_1_finish_malformed_full_text_error_quotes_no_input(tmp_path: Path, raw: str) -> None:
    run = Run(tmp_path)
    (run.artifacts / "full_text.json").write_text(raw, encoding="utf-8")
    with pytest.raises(RecordingError) as err:
        run.finish()
    assert SECRET not in str(err.value)
    assert not any(w in str(err.value) for w in SECRET.split())
    assert not run.record.exists()


def raise_secret(*_args: object, **_kwargs: object) -> Any:
    raise ValueError(f"cannot read input: {SECRET}")


def patch_full_text_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every documented way `finish` can read full_text.json raises a ValueError quoting SECRET."""
    monkeypatch.setattr(FullTextOutput, "model_validate_json", classmethod(raise_secret))
    monkeypatch.setattr(FullTextOutput, "model_validate", classmethod(raise_secret))
    from pipeline import datawriter
    monkeypatch.setattr(datawriter, "page_windows", raise_secret)
    monkeypatch.setattr(recordings, "page_windows", raise_secret, raising=False)


def test_criterion_1_finish_value_error_names_only_its_type(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                            caplog: pytest.LogCaptureFixture) -> None:
    run = Run(tmp_path)
    patch_full_text_readers(monkeypatch)
    with caplog.at_level(logging.DEBUG), pytest.raises(RecordingError) as err:
        run.finish()
    assert "ValueError" in str(err.value)
    assert SECRET not in str(err.value)
    assert "cannot read input" not in str(err.value)
    assert SECRET not in caplog.text
    assert not run.record.exists()


def test_criterion_1_run_malformed_full_text_at_finish_quotes_no_input(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str]) -> None:
    """The run reads a good full_text.json; by the time the recorder's `finish` reads it, it is
    malformed (and every reader raises a ValueError quoting SECRET). summary.txt and the logs
    name the exception type only."""
    monkeypatch.chdir(tmp_path)
    out, record = dev_layout(tmp_path)
    argv = seed_run(tmp_path, out)
    art = runner.ARTIFACTS / DAY_S / "v1" / "full_text.json"

    def corrupt(reply_name: str) -> None:
        if reply_name.startswith("summarise-"):
            art.write_text(MALFORMED["wrong-type"], encoding="utf-8")
            patch_full_text_readers(monkeypatch)

    fake_live(monkeypatch, live_replies(tmp_path), on_send=corrupt)
    set_keys(monkeypatch, {"ANTHROPIC_API_KEY_DEV": DEV})
    with caplog.at_level(logging.DEBUG):
        code = cli_main(argv)
    assert code == runner.EXIT_ERROR
    assert not record.exists()
    line = (out / "summary.txt").read_text(encoding="utf-8")
    assert line.startswith("error:")
    assert "ValueError" in line
    seen = line + caplog.text + "".join(capsys.readouterr())
    assert SECRET not in seen
    assert "cannot read input" not in seen
