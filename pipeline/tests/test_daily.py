"""O2: unit tests of `pipeline/daily.py`, the helpers `.github/workflows/daily.yml` calls.

Written black-box from the module docstring of `pipeline/daily.py` (the unit contract) and
pipeline/README.md, "Daily workflow (`daily.yml`), issue O2". Issue O2 criteria served here:

- "the 6:07 run exits if today's edition is live" -> `plan` (the skip rule, resume folder, --rerun).
- "CI (on the PR): a `pull_request` dry-run job runs the workflow's steps on recorded replies with no
  key and no deploy" -> `dry-run-fixtures` and `dry-run-data`, run end to end here: plan, the pipeline
  on the recorded replies with no key, and the data-branch writer pushing to the local bare repo.

Offline: the live check reads a `file://` site; the fixtures are made-up text on `news.example.test`;
git runs only against folders under tmp_path. The clock is fixed (`--now` is always given) and git's
global and system config are cut off, as on a fresh hosted runner.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import pytest

from pipeline import daily
from pipeline.__main__ import main as pipeline_main
from pipeline.datawriter import main as datawriter_main
from pipeline.edition import validate_edition
from pipeline.sources import load_sources

TODAY = "2026-12-11"
YESTERDAY = "2026-12-10"
NOW_507 = "2026-12-11T05:07:00+05:30"
NOW_607 = "2026-12-11T06:07:00+05:30"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


@pytest.fixture(autouse=True)
def _isolated_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No global or system git config (no identity, no hooks), as on a fresh hosted runner; no key."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("TZ", "UTC")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY_DEV", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------- helpers


def call(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """Run `python -m pipeline.daily <argv>` in process: (exit code, stdout, stderr)."""
    try:
        code = daily.main(argv)
    except SystemExit as stop:  # argparse usage errors
        code = stop.code if isinstance(stop.code, int) else 1
    out, err = capsys.readouterr()
    return code, out, err


def plan_lines(stdout: str) -> dict[str, str]:
    lines = [line for line in stdout.splitlines() if line.strip()]
    found: dict[str, str] = {}
    for line in lines:
        assert re.fullmatch(r"[a-z_]+=.*", line), f"plan prints key=value lines only: {line!r}"
        key, _, value = line.partition("=")
        assert key not in found, f"{key} printed twice"
        found[key] = value
    return found


def site(tmp_path: Path, served: dict[str, object] | None = None) -> str:
    """A `file://` site folder; `served` maps a date to the JSON at `editions/<date>.json`."""
    root = tmp_path / "site"
    (root / "editions").mkdir(parents=True, exist_ok=True)
    for day, body in (served or {}).items():
        (root / "editions" / f"{day}.json").write_text(json.dumps(body) if not isinstance(body, str) else body)
    return root.as_uri()


def data_dir(tmp_path: Path, *versions: str, day: str = TODAY) -> Path:
    data = tmp_path / "data"
    (data / "runs").mkdir(parents=True, exist_ok=True)
    for v in versions:
        (data / "runs" / day / v).mkdir(parents=True, exist_ok=True)
    return data


def plan(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, data: Path, site_url: str, now: str = NOW_507,
    rerun: bool = False,
) -> tuple[int, str, str]:
    argv = ["plan", "--now", now, "--data", str(data), "--site", site_url]
    if rerun:
        argv.append("--rerun")
    return call(argv, capsys)


def same_dir(printed: str, expected: Path) -> bool:
    return Path(printed).resolve() == expected.resolve()


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


# ---------------------------------------------------------------- plan: output format


def test_o2_check_607_plan_prints_only_action_date_out_reason_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), site(tmp_path))
    assert code == 0
    assert set(plan_lines(out)) == {"action", "date", "out", "reason"}, out


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2026-12-10T23:40:00+00:00", "2026-12-11"),  # 05:10 IST on the 11th
        ("2026-12-11T05:07:00+05:30", "2026-12-11"),
        ("2026-12-11T18:29:00+00:00", "2026-12-11"),  # 23:59 IST
        ("2026-12-11T18:31:00+00:00", "2026-12-12"),  # 00:01 IST on the 12th
    ],
    ids=["utc-late-evening", "ist-0507", "ist-2359", "ist-after-midnight"],
)
def test_o2_check_607_plan_date_is_the_ist_date_of_now(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], now: str, expected: str
) -> None:
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), site(tmp_path), now=now)
    assert code == 0
    assert plan_lines(out)["date"] == expected


def test_o2_check_607_plan_now_without_offset_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, _ = plan(capsys, tmp_path, data_dir(tmp_path), site(tmp_path), now="2026-12-11T05:07:00")
    assert code == 2


@pytest.mark.parametrize("bad", ["http://newspaper.example.test", "ftp://x.example.test", "newspaper-6e7.pages.dev"])
def test_o2_check_607_plan_site_must_be_https_or_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    code, _, _ = plan(capsys, tmp_path, data_dir(tmp_path), bad)
    assert code == 2


# ---------------------------------------------------------------- plan: the 6:07 rule


@pytest.mark.parametrize("now", [NOW_507, NOW_607], ids=["0507", "0607"])
def test_o2_check_607_plan_skips_when_todays_edition_is_live(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], now: str
) -> None:
    url = site(tmp_path, {TODAY: {"edition_date": TODAY, "stories": []}})
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path, "v1"), url, now=now)
    assert code == 0
    found = plan_lines(out)
    assert found["action"] == "skip", out
    assert found["date"] == TODAY


def test_o2_check_607_plan_runs_when_the_served_edition_is_another_date(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = site(tmp_path, {TODAY: {"edition_date": YESTERDAY, "stories": []}})
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), url, now=NOW_607)
    assert code == 0
    assert plan_lines(out)["action"] == "run", out


def test_o2_check_607_plan_runs_when_only_yesterdays_edition_is_served(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = site(tmp_path, {YESTERDAY: {"edition_date": YESTERDAY, "stories": []}})
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), url, now=NOW_607)
    assert code == 0
    assert plan_lines(out)["action"] == "run", out


@pytest.mark.parametrize("body", ["not json {", "[]", '{"stories": []}'], ids=["broken", "array", "no-date"])
def test_o2_check_607_plan_failed_live_check_is_not_live_never_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], body: str
) -> None:
    url = site(tmp_path, {TODAY: body})
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), url, now=NOW_607)
    assert code == 0
    assert plan_lines(out)["action"] == "run", out


def test_o2_check_607_plan_missing_site_folder_is_not_live(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = (tmp_path / "no-such-site").as_uri()
    code, out, _ = plan(capsys, tmp_path, data_dir(tmp_path), url, now=NOW_607)
    assert code == 0
    assert plan_lines(out)["action"] == "run", out


# ---------------------------------------------------------------- plan: resume folder


def test_o2_check_607_plan_first_run_of_the_day_goes_to_v1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path)
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path))
    assert code == 0
    found = plan_lines(out)
    assert found["action"] == "run"
    assert same_dir(found["out"], data / "runs" / TODAY / "v1"), found["out"]


def test_o2_check_607_plan_resumes_in_the_existing_v1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = data_dir(tmp_path, "v1")
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path), now=NOW_607)
    assert code == 0
    assert same_dir(plan_lines(out)["out"], data / "runs" / TODAY / "v1")


def test_o2_check_607_plan_resumes_in_the_newest_version_by_number(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path, "v1", "v2", "v10")
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path), now=NOW_607)
    assert code == 0
    assert same_dir(plan_lines(out)["out"], data / "runs" / TODAY / "v10")


def test_o2_check_607_plan_ignores_folders_that_are_not_versions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path, "v2", "v0", "v03", "latest", "v")
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path), now=NOW_607)
    assert code == 0
    assert same_dir(plan_lines(out)["out"], data / "runs" / TODAY / "v2")


def test_o2_check_607_plan_ignores_other_dates_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = data_dir(tmp_path, "v3", day=YESTERDAY)
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path))
    assert code == 0
    assert same_dir(plan_lines(out)["out"], data / "runs" / TODAY / "v1")


def test_o2_check_607_plan_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = data_dir(tmp_path)
    plan(capsys, tmp_path, data, site(tmp_path))
    assert not (data / "runs" / TODAY).exists(), "plan only reads; the run creates the folder"


# ---------------------------------------------------------------- plan: --rerun


def test_o2_check_607_plan_rerun_never_skips_even_when_live(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path, "v1")
    url = site(tmp_path, {TODAY: {"edition_date": TODAY, "stories": []}})
    code, out, _ = plan(capsys, tmp_path, data, url, now=NOW_607, rerun=True)
    assert code == 0
    found = plan_lines(out)
    assert found["action"] == "run", out
    assert same_dir(found["out"], data / "runs" / TODAY / "v1")


def test_o2_check_607_plan_rerun_out_is_the_newest_existing_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path, "v1", "v2")
    code, out, _ = plan(capsys, tmp_path, data, site(tmp_path), rerun=True)
    assert code == 0
    assert same_dir(plan_lines(out)["out"], data / "runs" / TODAY / "v2")


def test_o2_check_607_plan_rerun_with_nothing_for_the_date_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = data_dir(tmp_path, "v1", day=YESTERDAY)
    code, out, err = plan(capsys, tmp_path, data, site(tmp_path), rerun=True)
    assert code == 2
    assert f"nothing to rerun for {TODAY}" in out + err


# ---------------------------------------------------------------- dry-run fixtures


def fixtures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    dry = tmp_path / "dry"
    code, _, err = call(["dry-run-fixtures", "--out", str(dry)], capsys)
    assert code == 0, err
    return dry


def test_o2_ci_dry_run_fixtures_write_the_fixed_clock(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dry = fixtures(tmp_path, capsys)
    assert (dry / "now.txt").read_text().strip() == daily.DRY_RUN_NOW


def test_o2_ci_dry_run_fixtures_have_one_made_up_feed_with_its_feed_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = fixtures(tmp_path, capsys)
    feeds = load_sources(dry / "sources.yaml")
    assert len(feeds) == 1, feeds
    assert urlparse(feeds[0].url).hostname == "news.example.test"
    assert (dry / "feeds" / f"{feeds[0].id}.xml").is_file()


def test_o2_ci_dry_run_fixtures_have_replies_for_cluster_score_and_summarise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = fixtures(tmp_path, capsys)
    names = [p.name for p in (dry / "replies").iterdir()]
    for stage in ("cluster", "score", "summarise"):
        assert any(n.startswith(stage) for n in names), f"no {stage} reply in {names}"
    for p in (dry / "replies").iterdir():
        json.loads(p.read_text())


def test_o2_ci_dry_run_fixtures_have_pages_and_a_valid_yesterdays_edition(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = fixtures(tmp_path, capsys)
    assert list((dry / "pages").glob("*.html")), "pages/<story id>.html"
    yesterday = dry / "editions" / f"{YESTERDAY}.v1.json"
    assert yesterday.is_file(), sorted(p.name for p in (dry / "editions").iterdir())
    edition = json.loads(yesterday.read_text())
    assert validate_edition(edition) == [], validate_edition(edition)
    assert edition["edition_date"] == YESTERDAY


def test_o2_ci_dry_run_fixtures_name_no_real_host(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Offline by contract and never fetched text: every URL in every fixture (XML namespace
    declarations aside) is on a made-up `example.test` host."""
    dry = fixtures(tmp_path, capsys)
    for path in dry.rglob("*"):
        if not path.is_file():
            continue
        text = re.sub(r"""xmlns(?::[\w-]+)?\s*=\s*["'][^"']*["']""", "", path.read_text(encoding="utf-8"))
        for url in re.findall(r"https?://[^\s\"'<>\\)]+", text):
            host = urlparse(url).hostname or ""
            assert host == "example.test" or host.endswith(".example.test"), f"{path.name}: {url}"


def test_o2_ci_dry_run_fixtures_into_an_existing_empty_folder_is_allowed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = tmp_path / "dry"
    dry.mkdir()
    code, _, err = call(["dry-run-fixtures", "--out", str(dry)], capsys)
    assert code == 0, err
    assert (dry / "now.txt").is_file()


def test_o2_ci_dry_run_fixtures_refuse_a_non_empty_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dry = tmp_path / "dry"
    dry.mkdir()
    (dry / "keep.txt").write_text("mine\n")
    code, _, _ = call(["dry-run-fixtures", "--out", str(dry)], capsys)
    assert code == 2
    assert sorted(p.name for p in dry.iterdir()) == ["keep.txt"]


def run_on_fixtures(dry: Path, out: Path, editions: Path) -> int:
    argv = [
        "run", "--now", (dry / "now.txt").read_text().strip(),
        "--sources", str(dry / "sources.yaml"), "--feeds", str(dry / "feeds"),
        "--replies", str(dry / "replies"), "--pages", str(dry / "pages"),
        "--editions", str(editions), "--out", str(out),
    ]
    return pipeline_main(argv)


def test_o2_ci_dry_run_fixtures_publish_at_least_5_stories_with_no_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = fixtures(tmp_path, capsys)
    editions = tmp_path / "editions"
    shutil.copytree(dry / "editions", editions)
    out = tmp_path / "runs" / TODAY / "v1"
    code = run_on_fixtures(dry, out, editions)
    summary = (out / "summary.txt").read_text().strip() if (out / "summary.txt").exists() else "(none)"
    assert code == 0, summary
    m = re.fullmatch(r"ok (\d+) stories", summary)
    assert m and int(m.group(1)) >= 5, summary
    published = json.loads((editions / f"{TODAY}.v1.json").read_text())
    assert validate_edition(published) == []
    assert len(published["stories"]) >= 5


# ---------------------------------------------------------------- dry-run data branch


def data_branch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    dry = fixtures(tmp_path, capsys)
    code, _, err = call(["dry-run-data", "--out", str(dry)], capsys)
    assert code == 0, err
    return dry


def test_o2_ci_dry_run_data_makes_a_bare_origin_with_an_orphan_data_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = data_branch(tmp_path, capsys)
    origin = dry / "origin.git"
    assert git("rev-parse", "--is-bare-repository", cwd=origin) == "true"
    roots = git("rev-list", "--max-parents=0", "refs/heads/data", cwd=origin).split()
    assert len(roots) == 1, roots
    assert git("rev-parse", f"{roots[0]}^{{tree}}", cwd=origin) == EMPTY_TREE, "the root commit is empty"


def test_o2_ci_dry_run_data_clone_is_on_data_with_origin_the_bare_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = data_branch(tmp_path, capsys)
    clone = dry / "data"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone) == "data"
    assert git("remote", cwd=clone).split() == ["origin"], "no other remote"
    url = git("remote", "get-url", "origin", cwd=clone)
    target = Path(url.removeprefix("file://"))
    if not target.is_absolute():
        target = clone / target
    assert target.resolve() == (dry / "origin.git").resolve(), url


def test_o2_ci_dry_run_data_commits_and_pushes_yesterdays_edition(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dry = data_branch(tmp_path, capsys)
    clone, origin = dry / "data", dry / "origin.git"
    rel = f"editions/{YESTERDAY}.v1.json"
    assert (clone / rel).read_bytes() == (dry / "editions" / f"{YESTERDAY}.v1.json").read_bytes()
    assert git("status", "--porcelain", cwd=clone) == "", "committed, nothing left in the work tree"
    assert git("rev-parse", "HEAD", cwd=clone) == git("rev-parse", "refs/heads/data", cwd=origin), "pushed"
    assert rel in git("ls-tree", "-r", "--name-only", "refs/heads/data", cwd=origin).split()


def test_o2_ci_dry_run_steps_plan_run_and_write_end_to_end_with_no_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dry-run job's own sequence (README "dry-run steps" 2 to 7): plan against an empty file://
    site, the run on recorded replies into the plan's folder, then the writer pushing to the bare repo."""
    dry = data_branch(tmp_path, capsys)
    clone, origin = dry / "data", dry / "origin.git"
    before = git("rev-parse", "refs/heads/data", cwd=origin)

    (dry / "site").mkdir(exist_ok=True)
    code, out, err = call(
        ["plan", "--now", daily.DRY_RUN_NOW, "--data", str(clone), "--site", (dry / "site").as_uri()], capsys
    )
    assert code == 0, err
    found = plan_lines(out)
    assert found["action"] == "run", out
    assert same_dir(found["out"], clone / "runs" / TODAY / "v1")

    out_dir = Path(found["out"])
    code = run_on_fixtures(dry, out_dir, clone / "editions")
    assert code == 0, (out_dir / "summary.txt").read_text() if (out_dir / "summary.txt").exists() else ""

    artifacts = tmp_path / "artifacts"  # run.ARTIFACTS, set by conftest
    code = datawriter_main(
        ["--data", str(clone), "--artifacts", str(artifacts), "--message", f"run {TODAY} v1 (dry-run, run 1/1)"]
    )
    assert code == 0
    after = git("rev-parse", "refs/heads/data", cwd=origin)
    assert after != before, "the writer pushed to the local bare repo"
    files = git("ls-tree", "-r", "--name-only", "refs/heads/data", cwd=origin).split()
    assert f"editions/{TODAY}.v1.json" in files
    assert f"runs/{TODAY}/v1/cost.jsonl" in files
    assert not [f for f in files if "full_text" in f or f.startswith("artifacts/")], files

