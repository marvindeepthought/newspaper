"""Shared plumbing for the model steps (cluster and score now; summarise later). TDD section 7.

- `MODEL`: the model id for cluster and score (Claude Haiku 5.5). 🆕 E4: `SUMMARISE_MODEL` is
  summarise's model (Claude Sonnet 5.5; Locked 18 Dec, his card "Live: Haiku scores, Sonnet
  summarises"). Prices live in `config/prices.toml`; the meter refuses a model with no price entry.
- `load_prompt(name)`: a prompt is one versioned file, `pipeline/prompts/<name>.md`; its file
  name is the prompt version that goes on every `cost.jsonl` row (TDD section 7, "Prompts").
- `make_meter(ctx)`: the only path to the model. Offline (`--replies`) it replays recordings
  through `RecordedTransport` and never opens a socket; otherwise it uses `AnthropicTransport`.
  🆕 R1: a live run with only the test key (`recordings.record_dir_for`) wraps it in
  `recordings.RecordingTransport`, which writes each reply, stripped to model output, to the
  dev run's `dev/recordings/replies/`.
- `source_block(name, text)`: untrusted feed text goes into prompts only inside
  `<source name="...">...</source>` blocks (TDD section 7, "Untrusted text"). Angle brackets and
  ampersands in the text are escaped, so a feed can't close the block early.
- `reply_json(reply)`: the reply's text as JSON, or `ReplyError` for a refusal, a `max_tokens`
  stop, no text, or text that isn't JSON.
"""
from __future__ import annotations

import html
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pipeline.meter import AnthropicTransport, Meter, RecordedTransport, Transport, load_prices
from pipeline.models import RunContext

ROOT = Path(__file__).resolve().parents[1]
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"
# Resolved from the package, not the working directory, so a run started anywhere finds it.
PRICES_FILE = ROOT / "config" / "prices.toml"

MODEL = "claude-haiku-5-5"  # cluster and score
# 🆕 E4 (his card, 18 Dec): the daily run summarises with Sonnet. The evals keep their own defaults.
SUMMARISE_MODEL = "claude-sonnet-5-5"


class ReplyError(Exception):
    """A reply the step can't use: refused, cut off at max_tokens, no text, or not JSON."""


@dataclass(frozen=True)
class Prompt:
    version: str  # the file's stem, e.g. "cluster_v1"
    text: str


def load_prompt(version: str, prompts_dir: Path = PROMPTS_DIR) -> Prompt:
    text = (prompts_dir / f"{version}.md").read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"prompt {version} is empty")
    return Prompt(version=version, text=text)


def load_schema(name: str) -> dict[str, object]:
    loaded = json.loads((SCHEMAS_DIR / name).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"schema {name} is not a JSON object")
    return loaded


def make_meter(ctx: RunContext, transport: Transport | None = None) -> Meter:
    if transport is None:
        if ctx.replies_dir is not None:
            transport = RecordedTransport(ctx.replies_dir, ctx.dump_dir)
        else:
            transport = AnthropicTransport()
            from pipeline import recordings  # here, not at the top: recordings imports the stages' versions

            record_dir = recordings.record_dir_for(ctx.out_dir, None, os.environ)
            if record_dir is not None:
                transport = recordings.RecordingTransport(transport, record_dir, recordings.stage_versions())
    return Meter(out_dir=ctx.out_dir, prices=load_prices(PRICES_FILE), transport=transport,
                 clock=lambda: datetime.now(UTC), extra_cost_roots=ctx.month_cost_dirs)


def source_block(name: str, text: str) -> str:
    """One tagged data block. The name is attribute-escaped; the body has &, < and > escaped."""
    return f'<source name="{html.escape(name, quote=True)}">\n{html.escape(text, quote=False)}\n</source>'


def reply_json(reply: Mapping[str, object]) -> object:
    stop = reply.get("stop_reason")
    if stop in ("refusal", "max_tokens"):
        raise ReplyError(f"stop_reason {stop}")
    content = reply.get("content")
    texts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(str(block["text"]))
    if not texts:
        raise ReplyError("the reply has no text block")
    try:
        return json.loads("".join(texts))
    except json.JSONDecodeError as e:
        raise ReplyError(f"the reply is not JSON: {e}") from e
