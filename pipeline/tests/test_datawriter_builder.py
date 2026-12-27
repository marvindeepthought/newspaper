"""P8b builder tests: layer 3 fails closed when a run's artifact is missing but the run shows a sign
of having passed full_text (PR 107, fix round 1; module docstring of pipeline/datawriter.py,
"Layer 3, missing artifact").

A sign is the run's `summary.jsonl`, `edition.json` or `editions/<date>.v<n>.json`, committed or in
the work tree. Lines written after full_text (log, summary.txt) could carry page text that can't be
checked without the artifact, so every changed file of that run is refused (exit 4), except a
`cost.jsonl` whose every line is a strict `CostRow` (cost salvage, PR 107 fix round 2: committed and
pushed alone; the test author's `test_p8b_2_cost_salvage_*`). Also here: JSON nested too deep for
`json.loads` is exit 4, not 1 (fix round 2). Fixtures are the test author's
(pipeline/tests/test_datawriter.py): invented words, never real article text.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from pipeline import datawriter as dw
from pipeline.tests.test_datawriter import (
    FRESH,
    FRUN,
    MESSAGE,
    RUN,
    TODAY,
    YESTERDAY,
    YRUN,
    Recorder,
    Repo,
    _assert_nothing_committed,
    _git_env,
    crash_in_full_text_files,
    edition_json,
    jsonl,
    repo,
    run_main,
    subcommand,
    today_run_files,
)

__all__ = ["_git_env", "repo"]  # fixtures, imported so pytest finds them here


def test_builder_committed_summaries_and_no_artifact_refuse_a_later_cost_line_exit_4(repo: Repo) -> None:
    """Yesterday's run has summaries and an edition committed; its artifact is gone (expired). A new
    cost line for that run that isn't a strict CostRow (here a log-shaped row) is refused, and
    nothing is committed: nothing shows it holds no page text (fix round 2: a valid CostRow line
    would be salvaged instead)."""
    (repo.artifacts / YESTERDAY / "v1" / dw.FULL_TEXT_FILE).unlink()
    old = repo.remote_blob(f"{YRUN}/cost.jsonl")
    repo.write(f"{YRUN}/cost.jsonl", old + jsonl({"stage": "publish", "usd": 0.0}))
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


@pytest.mark.parametrize(
    "sign",
    [f"{FRUN}/summary.jsonl", f"{FRUN}/edition.json", f"editions/{FRESH}.v1.json"],
)
def test_builder_any_committed_sign_refuses_each_pre_full_text_file(repo: Repo, sign: str) -> None:
    """A crashed run's pre-full_text files commit (test author's tests) only while the run shows no
    sign of passing full_text. Here one sign is committed first (artifact present), then the artifact
    is gone, and the run's log line is refused with exit 4."""
    repo.write_artifact(FRESH, 1, b'{"bodies": []}')
    data = jsonl({"story_id": "s1", "summary": "Short."}) if sign.endswith(".jsonl") else edition_json(FRESH, "Short.")
    repo.write(sign, data)
    dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    (repo.artifacts / FRESH / "v1" / dw.FULL_TEXT_FILE).unlink()
    repo.write(f"{FRUN}/log.jsonl", crash_in_full_text_files()[f"{FRUN}/log.jsonl"])
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert f"{FRUN}/log.jsonl" in str(exc.value)
    _assert_nothing_committed(repo, head, tip)


def test_builder_a_sign_in_another_run_does_not_block_a_crashed_run(repo: Repo) -> None:
    """Yesterday's committed summaries are not a sign for the crashed FRESH run: its pre-full_text
    files are pushed."""
    files = crash_in_full_text_files()
    repo.write_all(files)
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()
    assert set(result.paths) == set(files)


def test_builder_sign_committed_by_another_writer_during_a_push_race_fails_the_recheck(repo: Repo) -> None:
    """Our commit holds the crashed run's pre-full_text files. Before our push another writer commits
    that run's summary.jsonl: after the rebase the run shows a sign of passing full_text, so the
    re-check refuses it and nothing is pushed (the local commit stays)."""
    repo.write_all(crash_in_full_text_files())
    competitor: list[str] = []

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "push" and rec.count("push") == 1:
            competitor.append(repo.compete(f"{FRUN}/summary.jsonl", jsonl({"story_id": "s1", "summary": "Short."})))
        return None

    rec = Recorder(hook)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert rec.count("push") == 1
    assert repo.remote_tip() == competitor[0]


def test_builder_unrelated_race_still_pushes_a_crashed_runs_files(repo: Repo) -> None:
    """Control for the test above: a competitor that touches another run doesn't block the re-check."""
    files = crash_in_full_text_files()
    repo.write_all(files)

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "push" and rec.count("push") == 1:
            repo.compete(f"runs/{TODAY}/v2/log.jsonl", jsonl({"competitor": 1}))
        return None

    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder(hook))
    assert result.attempts == 2
    assert result.sha == repo.remote_tip()
    for rel, data in files.items():
        assert repo.remote_blob(rel) == data, rel


@pytest.mark.parametrize("name", ["log.jsonl", "edition.json"])
def test_builder_json_nested_too_deep_is_article_text_exit_4(repo: Repo, name: str) -> None:
    """`json.loads` raises RecursionError on deeply nested JSON; the check can't run, so it fails
    closed with exit 4 (not the catch-all exit 1) and nothing is committed."""
    files = today_run_files()
    depth = 200_000
    files[f"{RUN}/{name}"] = b"[" * depth + b"]" * depth + b"\n"
    repo.write_all(files)
    head, tip = repo.head(), repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert rec.count("commit") == 0 and rec.count("push") == 0


# --- O7 (backup stories): select's reserves and the reserves' page text -------------------------------


def test_builder_o7_state_reserves_json_is_allowed_and_new_only() -> None:
    """`state/reserves.json` is a state file like `state/select.json` (O7): allowed, final once written."""
    path = f"runs/{TODAY}/v1/state/reserves.json"
    assert dw._allowed_match(path) is not None
    assert any(p.fullmatch(path) for p in dw.NEW_ONLY)
    assert dw._allowed_match(f"runs/{TODAY}/v1/{dw.RESERVE_FULL_TEXT_FILE}") is None


def test_builder_o7_reserve_full_text_adds_page_windows(tmp_path: Path) -> None:
    """A promoted reserve's fetched page (`reserve_full_text.json`) is checked like a kept story's."""
    from pipeline.models import Body, FullTextOutput, SourceText

    words = " ".join(f"zorbel{i}" for i in range(25))
    body = Body(story_id="r1", text=words, from_rss=False,
                sources=[SourceText(name="Example", url="https://news.example.test/r1", text=words, from_rss=False)])
    folder = tmp_path / "artifacts" / TODAY / "v1"
    folder.mkdir(parents=True)
    (folder / dw.RESERVE_FULL_TEXT_FILE).write_text(FullTextOutput(bodies=[body]).model_dump_json(), encoding="utf-8")
    (folder / dw.FULL_TEXT_FILE).write_text(FullTextOutput(bodies=[]).model_dump_json(), encoding="utf-8")
    got = dw.page_windows(tmp_path / "artifacts", [(TODAY, 1)], tmp_path / "checkout")
    assert tuple(words.split()[:20]) in got and len(got) == 6
