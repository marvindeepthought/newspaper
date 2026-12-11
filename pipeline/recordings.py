"""Real recorded replies (issue R1; TDD section 12 "Recorded replies"; contract: pipeline/README.md,
"Real recordings (issue R1)").

Step 0 of the agent loop: this module is the contract only. Every function raises
NotImplementedError until the builder's step 3. The data models below are part of the contract.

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

import sys
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pipeline.meter import Transport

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


def record_dir_for(out_dir: Path, replies_dir: Path | None, environ: Mapping[str, str]) -> Path | None:
    """Where a run records, or None. Records only when the run is live (`replies_dir` is None) with
    the test key (`ANTHROPIC_API_KEY_DEV` set and non-empty, `ANTHROPIC_API_KEY` unset or empty):
    then `out_dir.parents[2] / "recordings"`, which for dev-run.yml's `dev/runs/<date>/v1/` is the
    `dev/recordings/` folder it uploads. A prod run (live key) and an offline run never record."""
    raise NotImplementedError("R1 recorder: record_dir_for")


def strip_reply(reply: Mapping[str, object], prompt_version: str, model: str) -> RecordingFile:
    """The live reply (`AnthropicTransport.send`'s mapping) reduced to the recorded format: text
    blocks only, `stop_reason`, the four usage counts, `request_id`. Everything else (id, role,
    thinking blocks, signatures, cache breakdown, the request) is dropped."""
    raise NotImplementedError("R1 recorder: strip_reply")


class RecordingTransport:
    """Wraps the live transport in a dev run. `count_tokens` delegates. `send` delegates, then
    writes `strip_reply(...)` to `<record_dir>/replies/<reply_name>.json` (a retry under the same
    reply name overwrites: the last reply wins) and returns the live reply unchanged. The prompt
    version comes from the reply name's stage prefix through `prompt_versions`
    (`{"cluster": cluster.PROMPT_VERSION, ...}`); the model from the request. It never writes the
    request."""

    def __init__(self, inner: Transport, record_dir: Path, prompt_versions: Mapping[str, str]) -> None:
        raise NotImplementedError("R1 recorder: RecordingTransport")

    def count_tokens(self, request: Mapping[str, object]) -> int:
        raise NotImplementedError("R1 recorder: RecordingTransport.count_tokens")

    def send(self, request: Mapping[str, object], reply_name: str) -> Mapping[str, object]:
        raise NotImplementedError("R1 recorder: RecordingTransport.send")


def finish(record_dir: Path, out_dir: Path, artifacts_dir: Path, sources_file: Path, now: datetime,
           environ: Mapping[str, str]) -> Manifest:
    """End of a recording run (called by run.py in a `finally`, so a failed run still leaves a set,
    marked `complete: false`). Writes `state/` (copies of the run's `fetch.json`, `cluster.json`,
    `select.json`), `feeds/<source id>.xml` (RSS rebuilt from `state/fetch.json`: title, link,
    pubDate, description per item, nothing else), `page-windows.txt` and `manifest.json`. Then
    runs the article-text guard on every file of the set against the page windows of
    `<artifacts_dir>/full_text.json` (pipeline.datawriter's 20-word windows, RSS windows exempt).
    On a hit it deletes `record_dir` entirely and raises `RecordingError` naming the file."""
    raise NotImplementedError("R1 recorder: finish")


def import_set(artifact_dir: Path, dest_root: Path = REAL_DIR, prompts_dir: Path = PROMPTS_DIR,
               prices_file: Path | None = None) -> Path:
    """Check an unzipped `dev-recordings-<attempt>` artifact and copy it, without
    `page-windows.txt`, to `<dest_root>/<edition date>/` (which must not exist). Refuses (raises
    `RecordingError`, copies nothing) unless every rule in the README's "Import checks" holds.
    Returns the new folder."""
    raise NotImplementedError("R1 import: import_set")


def check_prompts(prompts_dir: Path = PROMPTS_DIR, real_dir: Path = REAL_DIR) -> list[str]:
    """One problem line per file in `prompts_dir` that no committed set was made by: no
    `<real_dir>/*/manifest.json` lists its version (the file stem) with the SHA-256 of its current
    bytes and has at least one reply file of that version. Empty list = pass. Hand-written
    fixtures outside `real_dir` never count."""
    raise NotImplementedError("R1 check: check_prompts")


def main(argv: Sequence[str]) -> int:
    """`import <artifact dir> [--to <dir>]`: exit 0 and print the new folder, or exit 1 with
    `error: RecordingError: ...`. `check`: exit 0, or exit 1 with one line per problem."""
    raise NotImplementedError("R1 CLI: main")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
