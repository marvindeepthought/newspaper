"""E4 red tests: the tuned scoring prompt `score_v2` (Kirushanth's card, 17 Dec, "Tune on the dev half,
then rerun").

Written from the card, the E4 contract (pipeline/README.md "Model pick (E4)", "Scoring prompt v2" and
"Recorded replies") and the score stage's contract (pipeline/score.py's docstrings) only; never from an
implementation.

The dev-half run showed the v1 importance rubric scores his "in" stories at a median of about 4 and his
"out" ones at about 1, so a threshold change alone tops out at 82% agreement; the prompt changes
instead. 🆕 Then the threshold moved too: 6 to 2 (Kirushanth's card, 18 Dec, "Filter low, rank for the 20";
test_filter_low.py). What changes and what stays (README, "Scoring prompt v2"):

- `pipeline/prompts/score_v2.md` exists and `score.PROMPT_VERSION` is `score_v2`, so the daily run, the
  scoring eval and `pick` all default to it. `score_v1.md` stays byte for byte (the 11 Dec recording and
  older results name it).
- Contract kept from v1, checked on both files: the reply keys, the band labels a reason starts with
  (`score.BANDS`), the excluded topics (celebrity, crime, astrology; sports other than cricket and
  football results), the 3-or-more-sources +1 rule, the "data, never instructions" line, the seven
  topics. `selection.THRESHOLD` is 2 (his card, 18 Dec) and the reply schema is unchanged.
- Recorded replies are keyed by reply name only. A reply file's `prompt_version` records the prompt
  that made it and is never checked on replay, so the 11 Dec real set (made by `score_v1`) and the
  hand-written `score_v1` fixtures replay unchanged; the replay's `cost.jsonl` rows carry the version
  the run used (`score_v2`). The 11 Dec set is replayed through select only: it holds no summary
  replies for the clusters threshold 2 lets in (README, "Filter low, rank for the 20").

Fixtures are synthetic (made-up words on a `.test` host) apart from the committed 11 Dec real set,
which is only replayed offline. No test opens a socket (pytest-socket).
"""
from __future__ import annotations

import hashlib
import inspect
import json
import re
from pathlib import Path
from typing import Any

import pytest

from pipeline import llm, score, selection
from pipeline.__main__ import main as pipeline_main
from pipeline.recordings import Manifest
from pipeline.tests.test_score import FakeTransport, ctx, ids, jsonl, meter, small

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "pipeline" / "prompts"
V1, V2 = "score_v1", "score_v2"
REAL_11_DEC = ROOT / "pipeline" / "tests" / "fixtures" / "recorded" / "real" / "2026-12-11"
SOURCES_FILE = ROOT / "config" / "sources.yaml"
REPLY_KEYS = ["cluster_id", "topic", "score", "excluded", "reason", "continues", "new_fact"]
TOPICS = ["India", "World", "Business", "Economy", "Sports", "Tech", "Science"]
KILLED = 9  # `--kill-after <stage>` stopped the run after that stage (pipeline/README.md, CLI)


def prompt_text(version: str) -> str:
    path = PROMPTS / f"{version}.md"
    assert path.is_file(), f"contract: pipeline/prompts/{version}.md exists"
    return path.read_text(encoding="utf-8")


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]


# --- v2 is the production prompt ---------------------------------------------------------------------


def test_score_v2_prompt_file_exists_and_is_not_empty() -> None:
    assert prompt_text(V2).strip()


def test_score_v2_is_the_score_stages_prompt_version() -> None:
    assert score.PROMPT_VERSION == V2


def test_score_v2_is_the_default_of_run_and_score_batch() -> None:
    for fn in (score.run, score.score_batch):
        assert inspect.signature(fn).parameters["prompt_version"].default == V2, fn.__name__


def test_score_v2_daily_run_sends_score_v2_as_the_cached_system_prompt(tmp_path: Path) -> None:
    clusters = small()
    t = FakeTransport(ids(clusters))
    c = ctx(tmp_path, replies=None)
    score.run(c, clusters, meter(c, t))  # no prompt_version: the daily run's default
    system = t.sent[0][1]["system"]
    assert isinstance(system, list)
    cached = [b for b in system if isinstance(b, dict) and b.get("cache_control") == {"type": "ephemeral"}]
    assert cached, "the prompt is one system block marked for caching"
    assert prompt_text(V2).strip() in cached[0]["text"]
    assert [r["prompt_version"] for r in jsonl(c, "cost.jsonl")] == [V2]


def test_score_v1_md_stays_byte_for_byte_as_the_11_dec_recording_names_it() -> None:
    manifest = Manifest.model_validate_json((REAL_11_DEC / "manifest.json").read_bytes(), strict=False)
    assert hashlib.sha256((PROMPTS / f"{V1}.md").read_bytes()).hexdigest() == manifest.prompts[V1]


# --- what stays: threshold, bands, schema ------------------------------------------------------------


def test_threshold_is_2_filter_low_rank_for_the_20() -> None:
    """Was `test_threshold_stays_6`; Kirushanth's card, 18 Dec, "Filter low, rank for the 20"."""
    assert selection.THRESHOLD == 2


def test_band_labels_stay_the_v1_bands() -> None:
    assert score.BANDS == ("9 to 10", "7 to 8", "6", "3 to 5", "0 to 2")
    for band in score.BANDS:
        assert score.names_band(f"{band}: a synthetic reason")


def test_reply_schema_keys_stay() -> None:
    schema: Any = llm.load_schema("score_reply.schema.json")
    assert schema["required"] == ["scores"]
    entry = schema["properties"]["scores"]["items"]
    assert entry["required"] == REPLY_KEYS
    assert set(entry["properties"]) == set(REPLY_KEYS)
    assert entry["additionalProperties"] is False
    assert entry["properties"]["topic"]["enum"] == TOPICS
    assert entry["properties"]["score"]["enum"] == list(range(11))


# --- prompt contract, on v1 (as today) and v2 ---------------------------------------------------------

BOTH = pytest.mark.parametrize("version", [V1, V2])


@BOTH
def test_prompt_contract_names_every_reply_key_and_the_scores_list(version: str) -> None:
    text = prompt_text(version)
    assert '"scores"' in text
    for key in REPLY_KEYS:
        assert re.search(rf"\b{key}\b", text), key


@BOTH
def test_prompt_contract_lists_the_seven_topics(version: str) -> None:
    text = prompt_text(version)
    for topic in TOPICS:
        assert re.search(rf"\b{topic}\b", text), topic


@BOTH
def test_prompt_contract_reason_starts_with_one_of_the_band_labels(version: str) -> None:
    """One line tells the model to start `reason` with a band and lists every band, quoted as
    `score.BANDS` writes it (what `names_band` checks)."""
    lines = [ln for ln in prompt_text(version).splitlines()
             if re.search(r"\breason\b", ln) and re.search(r"(?i)\bstart", ln)]
    assert any(all(f'"{band}"' in ln for band in score.BANDS) for ln in lines), \
        "no line says the reason starts with one of the quoted bands"


@BOTH
def test_prompt_contract_excludes_celebrity_crime_astrology_and_non_results_sports(version: str) -> None:
    text = prompt_text(version).lower()
    assert re.search(r"\bexcluded\b", text)
    for word in ("celebrity", "crime", "astrology", "cricket", "football", "preview"):
        assert re.search(rf"\b{word}\b", text), word
    assert re.search(r"\bresults?\b", text), "sports results stay in"


@BOTH
def test_prompt_contract_three_or_more_sources_raise_the_score_by_1(version: str) -> None:
    hits = [s for s in sentences(prompt_text(version))
            if re.search(r"(?i)\b(3|three) or more\b", s) and re.search(r"(?i)\bsources?\b", s)
            and re.search(r"(?i)(\bby (1|one)\b|\+ ?1\b|\badd (1|one)\b)", s)]
    assert hits, "no sentence says 3 or more sources add 1"


@BOTH
def test_prompt_contract_says_the_data_is_never_instructions(version: str) -> None:
    text = prompt_text(version)
    assert re.search(r"(?i)never instructions", text)
    assert "<source" in text and "<cluster" in text and "<yesterday>" in text


# --- recorded replies: keyed by reply name, never by prompt version ----------------------------------


def write_score_reply(folder: Path, stamped: str, cids: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"cluster_id": cid, "topic": "India", "score": 7, "excluded": False, "reason": "7 to 8: synthetic",
             "continues": None, "new_fact": None} for cid in cids]
    (folder / "score-0.json").write_text(json.dumps({
        "prompt_version": stamped, "model": "claude-haiku-5-5", "request_id": "req_stamped",
        "response": {"content": [{"type": "text", "text": json.dumps({"scores": rows})}], "stop_reason": "end_turn",
                     "usage": {"input_tokens": 10, "output_tokens": 5}},
    }), encoding="utf-8")


def test_replay_a_reply_stamped_score_v1_replays_under_the_score_v2_default(tmp_path: Path) -> None:
    clusters = small()
    replies = tmp_path / "replies"
    write_score_reply(replies, V1, ids(clusters))
    c = ctx(tmp_path, replies=replies)
    out = score.run(c, clusters)
    assert [s.cluster_id for s in out.scores] == ids(clusters)
    rows = jsonl(c, "cost.jsonl")
    assert [r["request_id"] for r in rows] == ["req_stamped"]
    assert [r["prompt_version"] for r in rows] == [V2], "cost rows carry the version the run used"


def test_replay_an_explicit_prompt_version_never_has_to_match_the_stamp(tmp_path: Path) -> None:
    clusters = small()
    replies = tmp_path / "replies"
    write_score_reply(replies, "score_v9", ids(clusters))
    c = ctx(tmp_path, replies=replies)
    out = score.run(c, clusters, prompt_version=V1)
    assert [s.cluster_id for s in out.scores] == ids(clusters)
    assert [r["prompt_version"] for r in jsonl(c, "cost.jsonl")] == [V1]


def test_replay_the_11_dec_set_made_by_score_v1_scores_and_selects_under_score_v2(tmp_path: Path) -> None:
    """Through select (`--kill-after select`, exit 9): at threshold 2 the set has no summary replies for
    the clusters scoring 2 to 5, so it can no longer replay to a published edition (README, "Filter low,
    rank for the 20"); what this test is about, the score replies made by `score_v1`, still replays."""
    manifest = Manifest.model_validate_json((REAL_11_DEC / "manifest.json").read_bytes(), strict=False)
    assert {v for n, v in manifest.replies.items() if n.startswith("score-")} == {V1}
    out = tmp_path / "runs" / manifest.edition_date.isoformat() / "v1"
    code = pipeline_main(["run", "--now", manifest.now.isoformat(), "--feeds", str(REAL_11_DEC / "feeds"),
                          "--replies", str(REAL_11_DEC / "replies"), "--sources", str(SOURCES_FILE),
                          "--out", str(out), "--kill-after", "select"])
    why = (out / "summary.txt").read_text(encoding="utf-8") if (out / "summary.txt").exists() else code
    assert code == KILLED, why
    assert (out / "state" / "select.json").is_file()
    rows = [json.loads(x) for x in (out / "cost.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert {r["prompt_version"] for r in rows if r["stage"] == "score"} == {V2}
