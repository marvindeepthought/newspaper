"""R1 tests over the committed real recording sets (pipeline/tests/fixtures/recorded/real/<date>/),
written from issue R1's criteria, TDD section 12 "Recorded replies" and the contract
(pipeline/README.md, "Real recordings (issue R1)") only.

- Criterion 1 (Check), on the real sets: all three steps recorded on one day's feeds; model output
  and RSS snippets only; cost under $0.50.
- Criterion 2 (CI): P2, P3 and P6 tests pass on the real recordings. Every test here runs over
  every set under real/ and FAILS when there is none: real sets come only from an owner-started
  dev-run (G10), so these stay red until the first set is imported and committed. Two of them
  (`real_replay_publishes`, `p3_real_score_replay_gives_the_recorded_selection`) run only on the
  newest set made by the current prompt versions, and FAIL when there is none (selection.THRESHOLD
  2 since Kirushanth's card, 18 Dec: an older set lacks summarise replies for the stories it now
  selects).
- Criterion 3 (CI): the prompt-version check on the repo itself (`check_prompts()` is empty and
  `python -m pipeline.recordings check` exits 0).

The P2, P3 and P6 test files are not changed. The replay is the README's black-box one:
`python -m pipeline run --now <manifest now> --feeds real/<date>/feeds/ --replies
real/<date>/replies/ --out <tmp>/runs/<date>/v1/`, no `--pages` and no `--editions`, run in
process so pytest-socket blocks any network use. It is exact for cluster and score; summarise
replays a subset (README, File layout).
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from pipeline import cluster, recordings, run, score, summarise
from pipeline.__main__ import main as pipeline_main
from pipeline.meter import Usage, cost_usd, load_prices
from pipeline.models import ClusterOutput, FetchOutput, SelectOutput, Summary
from pipeline.recordings import COST_LIMIT_USD, REAL_DIR, STAGES, Manifest, RecordingFile, check_prompts

ROOT = Path(__file__).resolve().parents[2]
PRICES_FILE = ROOT / "config" / "prices.toml"
SOURCES_FILE = ROOT / "config" / "sources.yaml"
SCHEMAS = ROOT / "pipeline" / "schemas"
PROMPTS = ROOT / "pipeline" / "prompts"
STAGE_VERSION = {"cluster": cluster.PROMPT_VERSION, "score": score.PROMPT_VERSION,
                 "summarise": summarise.PROMPT_VERSION}
PUBLISHED = {run.EXIT_OK, run.EXIT_THIN, run.EXIT_SOURCE_DOWN}  # exits that publish an edition
SET_FILES_TOP = {"manifest.json", "replies", "feeds", "state"}

SETS = sorted(p.parent for p in REAL_DIR.glob("*/manifest.json")) if REAL_DIR.is_dir() else []
NO_SET = "no real recording set under pipeline/tests/fixtures/recorded/real/ (R1: the owner's dev-run, then import)"
SET_PARAMS = [pytest.param(s, id=s.name) for s in SETS] or [pytest.param(None, id="no-real-set")]


def need(real: Path | None) -> Path:
    if real is None:
        pytest.fail(NO_SET)
    return real


def need_current(real: Path | None) -> Path:
    if real is None:
        pytest.fail(NO_CURRENT)
    return real


def manifest_of(real: Path) -> Manifest:
    return Manifest.model_validate_json((real / "manifest.json").read_bytes(), strict=False)


def replies_of(real: Path) -> dict[str, RecordingFile]:
    return {p.stem: RecordingFile.model_validate_json(p.read_bytes(), strict=False)
            for p in sorted((real / "replies").glob("*.json"))}


def stage_of(name: str) -> str:
    return name.split("-", 1)[0]


def reply_data(rec: RecordingFile) -> Any:
    return json.loads("".join(b.text for b in rec.response.content))


def usable(rec: RecordingFile) -> bool:
    return rec.response.stop_reason not in ("refusal", "max_tokens")


def schema(stage: str) -> Any:
    return json.loads((SCHEMAS / f"{stage}_reply.schema.json").read_text(encoding="utf-8"))


def made_by_current_prompts(real: Path) -> bool:
    """Every reply in the set was made by its stage's current prompt version, and the manifest
    names each of those versions with the prompt file's current bytes (so a set made before an
    in-place edit, such as score_v2.md's on 18 Dec, does not count)."""
    manifest = manifest_of(real)
    for name, rec in replies_of(real).items():
        if rec.prompt_version != STAGE_VERSION.get(stage_of(name)):
            return False
    for version in STAGE_VERSION.values():
        digest = manifest.prompts.get(version)
        if digest != hashlib.sha256((PROMPTS / f"{version}.md").read_bytes()).hexdigest():
            return False
    return True


# Replaying to a published edition, and to the recorded selection, needs a set made by the
# current prompts under the current select rules: the 11 Dec set (score_v1, recorded when
# selection.THRESHOLD was 6) has no summarise replies for clusters scoring 2 to 5, so at threshold
# 2 (Kirushanth's card, 18 Dec, "Filter low, rank for the 20") it cannot publish. These tests use
# the newest set made by the current prompt versions; until one is imported they fail with NO_CURRENT.
CURRENT_SETS = [s for s in SETS if made_by_current_prompts(s)]
NO_CURRENT = (
    "no real recording set made by the current prompt versions ("
    + ", ".join(STAGE_VERSION.values())
    + ", with their current bytes) under pipeline/tests/fixtures/recorded/real/: record one with the owner's"
    " dev-run (target pipeline) from this branch and import it with `python -m pipeline.recordings import`"
    " (pipeline/README.md, Real recordings)"
)
CURRENT_PARAMS = [pytest.param(CURRENT_SETS[-1], id=CURRENT_SETS[-1].name)] if CURRENT_SETS else [
    pytest.param(None, id="no-current-real-set")
]


def replay(real: Path, tmp_path: Path) -> tuple[int, Path]:
    m = manifest_of(real)
    out = tmp_path / "runs" / m.edition_date.isoformat() / "v1"
    code = pipeline_main(["run", "--now", m.now.isoformat(), "--feeds", str(real / "feeds"),
                          "--replies", str(real / "replies"), "--sources", str(SOURCES_FILE), "--out", str(out)])
    return code, out


# =================================================================================================
# There is at least one real set (all three criteria need one)
# =================================================================================================


def test_r1_at_least_one_real_recording_set_is_committed() -> None:
    assert SETS, NO_SET


# =================================================================================================
# Criterion 1 (Check) on the real sets: three steps, model output and RSS snippets only, < $0.50
# =================================================================================================


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_set_holds_only_the_committable_files(real: Path | None) -> None:
    real = need(real)
    top = {p.name for p in real.iterdir()}
    assert top <= SET_FILES_TOP, sorted(top - SET_FILES_TOP)
    assert "page-windows.txt" not in top
    for p in real.rglob("*"):
        assert not p.is_symlink(), p
        if p.is_file():
            rel = p.relative_to(real).as_posix()
            ok = (rel == "manifest.json"
                  or (rel.startswith("replies/") and rel.count("/") == 1 and rel.endswith(".json"))
                  or (rel.startswith("feeds/") and rel.count("/") == 1 and rel.endswith(".xml"))
                  or rel in {f"state/{n}" for n in recordings.STATE_FILES})
            assert ok, rel


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_set_was_made_by_dev_run_and_is_complete(real: Path | None) -> None:
    real = need(real)
    m = manifest_of(real)
    assert m.made_by == "dev-run.yml"
    assert m.complete is True
    assert real.name == m.edition_date.isoformat()


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_set_records_all_three_steps_on_one_days_feeds(real: Path | None) -> None:
    real = need(real)
    replies = replies_of(real)
    for stage in STAGES:
        assert any(stage_of(n) == stage for n in replies), stage
    assert {stage_of(n) for n in replies} <= set(STAGES)
    assert manifest_of(real).replies == {f"{n}.json": r.prompt_version for n, r in replies.items()}
    assert any((real / "feeds").glob("*.xml"))
    FetchOutput.model_validate_json((real / "state" / "fetch.json").read_bytes())


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_replies_hold_model_output_only(real: Path | None) -> None:
    real = need(real)
    for path in sorted((real / "replies").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) == {"prompt_version", "model", "response", "request_id"}, path.name
        assert set(data["response"]) == {"content", "stop_reason", "usage"}, path.name
        assert all(set(b) == {"type", "text"} and b["type"] == "text" for b in data["response"]["content"]), path.name
        RecordingFile.model_validate(data, strict=True)


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_feeds_are_rss_snippets_only(real: Path | None) -> None:
    import xml.etree.ElementTree as ET

    real = need(real)
    for path in sorted((real / "feeds").glob("*.xml")):
        root = ET.fromstring(path.read_bytes())
        channel = root.find("channel")
        assert root.tag == "rss" and channel is not None, path.name
        for item in channel.findall("item"):
            assert sorted(c.tag for c in item) == ["description", "link", "pubDate", "title"], path.name


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_set_cost_matches_its_usage_and_is_under_50_cents(real: Path | None) -> None:
    real = need(real)
    prices = load_prices(PRICES_FILE)
    total = sum(cost_usd(prices, r.model, Usage(**r.response.usage.model_dump())) for r in replies_of(real).values())
    assert manifest_of(real).cost_usd == pytest.approx(total)
    assert total < COST_LIMIT_USD


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_1_real_set_prompt_versions_are_its_stages_unchanged_prompt_files(real: Path | None) -> None:
    """A committed set may record an earlier version of a stage's prompt (the 11 Dec set is
    `score_v1`; `score_v2` since Kirushanth's card, 17 Dec, "Tune on the dev half, then rerun"), as long
    as that file is still in pipeline/prompts with the bytes the manifest names. Import rule 4 still
    takes only the stages' current versions, and the next test needs a set for each current one."""
    real = need(real)
    manifest = manifest_of(real)
    for name, rec in replies_of(real).items():
        assert rec.prompt_version.startswith(f"{stage_of(name)}_v"), name
        assert rec.prompt_version in manifest.prompts, name
    for version, digest in manifest.prompts.items():
        assert digest == hashlib.sha256((PROMPTS / f"{version}.md").read_bytes()).hexdigest(), version


def test_criterion_1_every_stages_current_prompt_version_has_a_real_set() -> None:
    assert SETS, NO_SET
    for stage, version in STAGE_VERSION.items():
        made = [s.name for s in SETS for n, r in replies_of(s).items()
                if stage_of(n) == stage and r.prompt_version == version]
        assert made, f"no real set has a {stage} reply made by {version}"


# =================================================================================================
# Criterion 2 (CI): P2, P3, P6 tests pass on the real recordings
# =================================================================================================


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_real_replies_parse_against_their_stage_reply_schema(real: Path | None) -> None:
    real = need(real)
    for name, rec in replies_of(real).items():
        if usable(rec):
            jsonschema.validate(reply_data(rec), schema(stage_of(name)))


@pytest.mark.parametrize("real", CURRENT_PARAMS)
def test_criterion_2_real_replay_publishes(real: Path | None, tmp_path: Path) -> None:
    """On the newest set made by the current prompt versions (CURRENT_SETS, above)."""
    code, out = replay(need_current(real), tmp_path)
    why = (out / "summary.txt").read_text(encoding="utf-8") if (out / "summary.txt").exists() else code
    assert code in PUBLISHED, why
    assert (out / "edition.json").is_file()


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p1_real_feeds_replay_to_the_recorded_fetch_state(real: Path | None, tmp_path: Path) -> None:
    """The RSS snippets are faithful: fetch on them gives the items the live run fetched."""
    real = need(real)
    _, out = replay(real, tmp_path)
    got = FetchOutput.model_validate_json((out / "state" / "fetch.json").read_bytes())
    assert got == FetchOutput.model_validate_json((real / "state" / "fetch.json").read_bytes())


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p2_real_cluster_replay_gives_the_recorded_clusters(real: Path | None, tmp_path: Path) -> None:
    real = need(real)
    _, out = replay(real, tmp_path)
    got = ClusterOutput.model_validate_json((out / "state" / "cluster.json").read_bytes())
    assert got == ClusterOutput.model_validate_json((real / "state" / "cluster.json").read_bytes())


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p2_real_cluster_replies_name_every_fetched_url_once(real: Path | None) -> None:
    real = need(real)
    fetched = [it.url for it in FetchOutput.model_validate_json((real / "state" / "fetch.json").read_bytes()).items]
    clusters = ClusterOutput.model_validate_json((real / "state" / "cluster.json").read_bytes())
    placed = [it.url for c in clusters.clusters for it in c.items]
    assert sorted(placed) == sorted(fetched)


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p3_real_score_replies_score_every_recorded_cluster(real: Path | None) -> None:
    real = need(real)
    ids = {c.id for c in ClusterOutput.model_validate_json((real / "state" / "cluster.json").read_bytes()).clusters}
    scored: list[str] = []
    calls = 0
    for name, rec in replies_of(real).items():
        if stage_of(name) == "score":
            calls += 1
            if usable(rec):
                scored += [s["cluster_id"] for s in reply_data(rec)["scores"]]
    assert set(scored) <= ids
    assert set(scored) == ids
    assert calls >= math.ceil(len(ids) / score.BATCH_SIZE)


@pytest.mark.parametrize("real", CURRENT_PARAMS)
def test_criterion_2_p3_real_score_replay_gives_the_recorded_selection(real: Path | None, tmp_path: Path) -> None:
    """On the newest set made by the current prompt versions (CURRENT_SETS, above), whose recorded
    selection was made under the current select rules. Exact when no recorded score continues a
    story: the replay has no `--editions`, so a `continues` would be cleared and the selection may
    differ (README: exact for cluster and score)."""
    real = need_current(real)
    _, out = replay(real, tmp_path)
    got = SelectOutput.model_validate_json((out / "state" / "select.json").read_bytes())
    want = SelectOutput.model_validate_json((real / "state" / "select.json").read_bytes())
    continuing = any(s.get("continues") for n, r in replies_of(real).items()
                     if stage_of(n) == "score" and usable(r) for s in reply_data(r)["scores"])
    if continuing:
        assert {s.cluster_id for s in got.stories} <= {c.id for c in ClusterOutput.model_validate_json(
            (real / "state" / "cluster.json").read_bytes()).clusters}
    else:
        assert got == want


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p6_real_summarise_replies_are_for_selected_stories(real: Path | None) -> None:
    real = need(real)
    chosen = SelectOutput.model_validate_json((real / "state" / "select.json").read_bytes())
    selected = {s.story_id for s in chosen.stories}
    names = [n for n in replies_of(real) if stage_of(n) == "summarise"]
    assert names
    for n in names:
        assert n.split("-", 1)[1] in selected, n


@pytest.mark.parametrize("real", SET_PARAMS)
def test_criterion_2_p6_real_replay_summaries_hold_the_word_limits(real: Path | None, tmp_path: Path) -> None:
    real = need(real)
    _, out = replay(real, tmp_path)
    lines = [ln for ln in (out / "summary.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines
    recorded = {n.split("-", 1)[1] for n in replies_of(real) if stage_of(n) == "summarise"}
    for line in lines:
        s = Summary.model_validate_json(line)
        assert s.story_id in recorded
        assert 1 <= summarise.words(s.headline) <= summarise.HEADLINE_MAX_WORDS
        assert summarise.SUMMARY_MIN_WORDS <= summarise.words(s.summary) <= summarise.SUMMARY_MAX_WORDS
        assert s.why is None or summarise.words(s.why) <= summarise.WHY_MAX_WORDS


# =================================================================================================
# Criterion 3 (CI): every prompt file has a real set made by its current bytes
# =================================================================================================


def test_criterion_3_every_prompt_file_has_a_real_set_made_by_it() -> None:
    assert check_prompts() == []


def test_criterion_3_cli_check_exits_0_on_the_repo(capsys: pytest.CaptureFixture[str]) -> None:
    code = recordings.main(["check"])
    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
