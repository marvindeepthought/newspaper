"""O2 builder's own tests of `pipeline/daily.py`, beside the test author's `test_daily.py`.

They cover choices the contract leaves to the builder: `out` is empty on a skip, `dry-run-data`'s
usage errors, the fixtures' two disjoint vocabularies and band-naming score reasons, determinism, and
the dry-run job's last step (`pipeline.deploy --dry-run` builds a site holding today's edition).
Offline: `file://` sites, made-up text, git only under tmp_path with global config cut off.
"""
from __future__ import annotations

import filecmp
import json
from pathlib import Path

import pytest

from pipeline import daily
from pipeline.__main__ import main as pipeline_main
from pipeline.datawriter import main as datawriter_main
from pipeline.deploy import main as deploy_main
from pipeline.score import names_band

TODAY = "2026-12-11"


@pytest.fixture(autouse=True)
def _isolated_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY_DEV", raising=False)


def _plan(capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, str]:
    assert daily.main(["plan", *args]) == 0
    return dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())


def test_o2_builder_plan_skip_has_empty_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    site = tmp_path / "site"
    (site / "editions").mkdir(parents=True)
    (site / "editions" / f"{TODAY}.json").write_text(json.dumps({"edition_date": TODAY}), encoding="utf-8")
    (tmp_path / "data" / "runs" / TODAY / "v1").mkdir(parents=True)
    got = _plan(capsys, "--now", "2026-12-11T06:07:00+05:30", "--data", str(tmp_path / "data"),
                "--site", f"file://{site}/")
    assert got == {"action": "skip", "date": TODAY, "out": "", "reason": f"edition {TODAY} already live"}


def test_o2_builder_dry_run_data_needs_the_fixtures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert daily.main(["dry-run-data", "--out", str(tmp_path / "dry")]) == 2
    assert "no editions/ folder" in capsys.readouterr().err
    assert not (tmp_path / "dry" / "origin.git").exists()


def test_o2_builder_dry_run_data_refuses_a_second_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dry = tmp_path / "dry"
    assert daily.main(["dry-run-fixtures", "--out", str(dry)]) == 0
    assert daily.main(["dry-run-data", "--out", str(dry)]) == 0
    capsys.readouterr()
    assert daily.main(["dry-run-data", "--out", str(dry)]) == 2
    assert "origin.git already exists" in capsys.readouterr().err


def test_o2_builder_fixture_vocabularies_share_no_word() -> None:
    assert not set(daily.WORDS) & set(daily.PAGE_WORDS)
    assert not any(ch.isdigit() for w in (*daily.WORDS, *daily.PAGE_WORDS) for ch in w)


def test_o2_builder_fixture_score_reasons_name_a_rubric_band(tmp_path: Path) -> None:
    daily.write_fixtures(tmp_path / "dry")
    files = sorted((tmp_path / "dry" / "replies").glob("score-*.json"))
    assert files
    for f in files:
        reply = json.loads(json.loads(f.read_text(encoding="utf-8"))["response"]["content"][0]["text"])
        assert all(names_band(s["reason"]) for s in reply["scores"])


def test_o2_builder_fixtures_are_deterministic(tmp_path: Path) -> None:
    daily.write_fixtures(tmp_path / "a")
    daily.write_fixtures(tmp_path / "b")
    cmp = filecmp.dircmp(tmp_path / "a", tmp_path / "b")

    def same(c: filecmp.dircmp[str]) -> bool:
        return not (c.left_only or c.right_only or c.diff_files or c.funny_files) and all(
            same(s) for s in c.subdirs.values()
        )

    assert same(cmp)


def test_o2_builder_dry_run_job_builds_a_site_with_todays_edition(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dry-run job's steps in order, ending with its Result check."""
    monkeypatch.chdir(tmp_path)  # pipeline run writes artifacts/ under the working folder
    dry = tmp_path / "dry"
    assert daily.main(["dry-run-fixtures", "--out", str(dry)]) == 0
    assert daily.main(["dry-run-data", "--out", str(dry)]) == 0
    (dry / "site").mkdir()
    capsys.readouterr()
    now = (dry / "now.txt").read_text(encoding="utf-8").strip()
    plan = _plan(capsys, "--now", now, "--data", str(dry / "data"), "--site", f"file://{dry}/site/")
    assert plan["action"] == "run"
    code = pipeline_main([
        "run", "--now", now, "--out", plan["out"], "--sources", str(dry / "sources.yaml"),
        "--feeds", str(dry / "feeds"), "--replies", str(dry / "replies"), "--pages", str(dry / "pages"),
        "--editions", str(dry / "data" / "editions"), "--health", str(dry / "data" / "runs" / "feed-health.json"),
    ])
    assert code == 0
    (tmp_path / "artifacts").mkdir(exist_ok=True)
    assert datawriter_main(["--data", str(dry / "data"), "--artifacts", "artifacts", "--message", "dry run"]) == 0
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>\n", encoding="utf-8")
    assert deploy_main([
        "--app-dist", str(dist), "--editions", str(dry / "data" / "editions"), "--out", str(dry / "built-site"),
        "--project", "newspaper", "--branch", "main", "--production", "--dry-run",
    ]) == 0
    built = json.loads((dry / "built-site" / "editions" / f"{plan['date']}.json").read_text(encoding="utf-8"))
    assert built["edition_date"] == plan["date"]
