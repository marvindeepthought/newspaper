"""O1: the Pages deploy (pipeline/deploy.py), black-box, from the issue and the contract stub.

Issue O1 criteria (docs/issues.md) and how each is covered here:

- O1-1 Unit: `data` fixtures with `2026-12-11.v1.json` and `.v2.json` -> the build has
  `/editions/2026-12-11.json` equal to v2. Tests `test_o1_unit_*`: newest version per date, every
  date carried, nothing else from `data` uploaded, invalid newest edition refused.
- O1-2 Dry run (a preview deploy loads on a `pages.dev` URL): the URL itself needs the owner's
  Pages project and secrets, so it is checked by hand in the PR. Here, tests `test_o1_dry_run_*`
  cover the offline half (`--dry-run`, DryRunUploader, the CLI), and `test_o1_wrangler_*` cover the
  real uploader's command line through a fake `subprocess.run` (pinned `npx wrangler@<x.y.z>`,
  project and branch from the caller, secrets only in the environment, timeout and retries).
  Tests `test_o1_review_*` (review of PR 101) fix the child's environment (an allowlist with
  WRANGLER_SEND_METRICS="false"), masking of secrets wrangler prints, separate stdout/stderr
  lines, and undecodable output; the contract is spelled out above those tests.
- O1-3 Check (`docs/known-limits.md` records Direct Upload builds and rollback): a document
  check for the reviewer, not a test.

Owner's card, 10 Dec: workflows call `python -m pipeline.deploy`; wrangler runs as a pinned
`npx wrangler@<version>`; the Pages project name comes from config or a CLI argument, never
hardcoded. The project names below are made up.

No network, no real wrangler, no real secret: `subprocess.run` is replaced by a recording fake in
every test that could reach it, and the token values are dummies. Edition fixtures are synthetic
words only; no fetched article text.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from pipeline import deploy
from pipeline.deploy import (
    DryRunUploader,
    EditionFile,
    Site,
    SiteError,
    UploadFailed,
    WranglerUploader,
)

PROJECT = "made-up-news-proj"  # not the real project: the owner names it in the dashboard
OTHER_PROJECT = "another-invented-proj"
FAKE_TOKEN = "dummy-token-0000-not-a-secret"
FAKE_ACCOUNT = "dummy-account-1111"
REPO = Path(__file__).resolve().parents[2]

APP_FILES: dict[str, bytes] = {
    "index.html": b"<!doctype html><title>news</title><script src=/assets/app-1a2b.js></script>\n",
    "assets/app-1a2b.js": b"console.log('app');\n",
    "assets/app-3c4d.css": b"body{margin:0}\n",
    "sw.js": b"self.addEventListener('install',()=>{});\n",
    "manifest.webmanifest": b'{"name":"News"}\n',
    "_headers": b"/editions/*\n  Cache-Control: no-cache\n",
    "icon.svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>\n",
}


# --- fixtures ---------------------------------------------------------------------------------


def words(n: int, stem: str) -> str:
    return " ".join(f"{stem}{i}" for i in range(n))


def make_edition(day: str, version: int, n_stories: int = 3, tag: str = "") -> dict[str, Any]:
    stories = []
    for i in range(n_stories):
        url = f"https://example.test/{day}/v{version}/{tag}{i}"
        stories.append({
            "id": hashlib.sha256(url.encode()).hexdigest()[:16],
            "headline": words(8, f"head{tag}"),
            "summary": words(60, "sum"),
            "why": words(30, "why"),
            "topic": "World",
            "score": 9 - i,
            "is_update": False,
            "sources": [{"name": "Example Source", "url": url}],
        })
    return {
        "schema_version": 1,
        "edition_date": day,
        "edition_version": version,
        "published_at": f"{day}T05:30:00+05:30",
        "stories": stories,
    }


def edition_bytes(day: str, version: int, **kw: Any) -> bytes:
    return (json.dumps(make_edition(day, version, **kw), indent=2) + "\n").encode()


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def app_dist(tmp_path: Path) -> Path:
    root = tmp_path / "app" / "dist"
    for rel, data in APP_FILES.items():
        write(root / rel, data)
    return root


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A `data` branch checkout: editions/ plus the things that must never be uploaded."""
    data = tmp_path / "data"
    ed = data / "editions"
    write(ed / "2026-12-10.v1.json", edition_bytes("2026-12-10", 1))
    write(ed / "2026-12-11.v1.json", edition_bytes("2026-12-11", 1, tag="old"))
    write(ed / "2026-12-11.v2.json", edition_bytes("2026-12-11", 2, tag="new"))
    write(data / "runs" / "2026-12-11" / "v1" / "cost.jsonl", b'{"usd": 0.01}\n')
    write(data / "runs" / "feed-health.json", b"{}\n")
    return data


@pytest.fixture
def editions_dir(data_dir: Path) -> Path:
    return data_dir / "editions"


@pytest.fixture
def out(tmp_path: Path) -> Path:
    return tmp_path / "site"


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


Output = str | bytes


class FakeRun:
    """Stands in for `subprocess.run`. Each call takes the next scripted result: a tuple
    (code, stdout) or (code, stdout, stderr), or an exception to raise. Records argv and keyword
    arguments.

    Decoding follows the real `subprocess.run`: in text mode (`text`, `universal_newlines`,
    `encoding` or `errors` given) bytes are decoded with the caller's `encoding` (default utf-8)
    and `errors` (default "strict"), so undecodable bytes raise UnicodeDecodeError in the caller
    exactly as they would for real; in binary mode the caller gets bytes."""

    def __init__(self, results: list[tuple[int, Output] | tuple[int, Output, Output] | BaseException]) -> None:
        self.results = list(results)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, args: Any, *a: Any, **kw: Any) -> subprocess.CompletedProcess[Any]:
        assert not a, "subprocess.run gets argv positionally and everything else by keyword"
        argv = [os.fspath(x) for x in args] if not isinstance(args, str | bytes) else [str(args)]
        self.calls.append((argv, kw))
        if not self.results:
            raise AssertionError("subprocess.run called more times than scripted")
        res = self.results.pop(0)
        if isinstance(res, BaseException):
            raise res
        code, stdout = res[0], res[1]
        stderr: Output = res[2] if len(res) == 3 else ""
        as_text = bool(kw.get("text") or kw.get("universal_newlines") or kw.get("encoding") or kw.get("errors"))

        def shape(v: Output) -> Output:
            raw = v.encode() if isinstance(v, str) else v
            if not as_text:
                return raw
            return raw.decode(kw.get("encoding") or "utf-8", kw.get("errors") or "strict")

        return subprocess.CompletedProcess(args, code, shape(stdout), shape(stderr))


def wrangler_ok(url: str) -> tuple[int, str]:
    return (0, f"Uploading... (12/12)\n✨ Success! Uploaded 12 files\n"
               f"✨ Deployment complete! Take a peek over at {url}\n")


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Retries must not slow the suite: any time.sleep is recorded, not slept."""
    import time

    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    return slept


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch, no_sleep: list[float]) -> Iterator[FakeRun]:
    fake = FakeRun([])
    monkeypatch.setattr(subprocess, "run", fake)
    yield fake


@pytest.fixture
def forbid_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **kw: Any) -> Any:
        raise AssertionError(f"no process may be started here: {a!r}")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)


@pytest.fixture
def creds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(deploy.TOKEN_ENV, FAKE_TOKEN)
    monkeypatch.setenv(deploy.ACCOUNT_ENV, FAKE_ACCOUNT)


@pytest.fixture
def no_creds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(deploy.TOKEN_ENV, raising=False)
    monkeypatch.delenv(deploy.ACCOUNT_ENV, raising=False)


class RecordingUploader:
    def __init__(self, url: str | None = "https://abc123.made-up-news-proj.pages.dev",
                 error: Exception | None = None) -> None:
        self.url = url
        self.error = error
        self.calls: list[tuple[Site, str, str, dict[str, bytes]]] = []

    def upload(self, site: Site, project: str, branch: str) -> str | None:
        self.calls.append((site, project, branch, tree(site.root)))
        if self.error is not None:
            raise self.error
        return self.url


def cli(app_dist: Path, editions: Path, out: Path, *extra: str, project: str = PROJECT,
        branch: str = "preview-o1") -> list[str]:
    return ["--app-dist", str(app_dist), "--editions", str(editions), "--out", str(out),
            "--project", project, "--branch", branch, *extra]


def expected_tree(editions_dir: Path) -> dict[str, bytes]:
    want = dict(APP_FILES)
    want["editions/2026-12-10.json"] = (editions_dir / "2026-12-10.v1.json").read_bytes()
    want["editions/2026-12-11.json"] = (editions_dir / "2026-12-11.v2.json").read_bytes()
    return want


# --- O1-1 unit: the newest version per date, every date, nothing else --------------------------


def test_o1_unit_v2_served_at_editions_date_json(app_dist: Path, editions_dir: Path, out: Path) -> None:
    """The issue's own example: v1 and v2 of 2026-12-11 -> /editions/2026-12-11.json equals v2."""
    site = deploy.build_site(app_dist, editions_dir, out)
    v2 = (editions_dir / "2026-12-11.v2.json").read_bytes()
    assert (out / "editions" / "2026-12-11.json").read_bytes() == v2
    assert site.editions[date(2026, 12, 11)] == 2


def test_o1_unit_site_is_exactly_app_plus_newest_edition_per_date(
        app_dist: Path, editions_dir: Path, out: Path) -> None:
    site = deploy.build_site(app_dist, editions_dir, out)
    want = expected_tree(editions_dir)
    assert tree(out) == want
    assert site.root == out
    assert site.files == tuple(sorted(want))
    assert dict(site.editions) == {date(2026, 12, 10): 1, date(2026, 12, 11): 2}


def test_o1_unit_every_date_is_carried_not_just_the_newest(app_dist: Path, editions_dir: Path, out: Path) -> None:
    for day in ("2026-11-01", "2026-11-30", "2026-12-01"):
        write(editions_dir / f"{day}.v1.json", edition_bytes(day, 1))
    site = deploy.build_site(app_dist, editions_dir, out)
    for day in ("2026-11-01", "2026-11-30", "2026-12-01", "2026-12-10", "2026-12-11"):
        assert (out / "editions" / f"{day}.json").is_file(), day
    assert len(site.editions) == 5


def test_o1_unit_version_compared_as_number_v10_beats_v9(app_dist: Path, tmp_path: Path, out: Path) -> None:
    ed = tmp_path / "eds"
    for v in (1, 2, 9, 10):
        write(ed / f"2026-12-11.v{v}.json", edition_bytes("2026-12-11", v, tag=f"t{v}"))
    site = deploy.build_site(app_dist, ed, out)
    assert (out / "editions" / "2026-12-11.json").read_bytes() == (ed / "2026-12-11.v10.json").read_bytes()
    assert site.editions[date(2026, 12, 11)] == 10


def test_o1_unit_nothing_else_from_data_is_uploaded(app_dist: Path, editions_dir: Path, out: Path) -> None:
    """No `.v<n>` file, no runs/ state or costs, no feed-health.json, no stray names or sub-folders."""
    write(editions_dir / "README.md", b"notes\n")
    write(editions_dir / "feed-health.json", b"{}\n")
    write(editions_dir / "2026-12-11.json", edition_bytes("2026-12-11", 1, tag="stray"))
    write(editions_dir / "2026-12-12.v01.json", edition_bytes("2026-12-12", 1))
    write(editions_dir / "2026-12-12.v0.json", edition_bytes("2026-12-12", 0))
    write(editions_dir / "runs" / "2026-12-11" / "v1" / "cost.jsonl", b'{"usd": 0.01}\n')
    write(editions_dir / "old" / "2026-12-09.v1.json", edition_bytes("2026-12-09", 1))
    deploy.build_site(app_dist, editions_dir, out)
    got = tree(out)
    assert got == expected_tree(editions_dir)
    for rel in got:
        assert not re.search(r"\.v\d+\.json$", rel), rel
        assert "runs" not in rel.split("/") and "feed-health" not in rel and "cost" not in rel


def test_o1_unit_app_files_copied_byte_for_byte(app_dist: Path, editions_dir: Path, out: Path) -> None:
    deploy.build_site(app_dist, editions_dir, out)
    for rel, data in APP_FILES.items():
        assert (out / rel).read_bytes() == data, rel


def test_o1_unit_same_inputs_give_identical_tree_and_inputs_unchanged(
        app_dist: Path, data_dir: Path, editions_dir: Path, tmp_path: Path) -> None:
    before_app, before_data = tree(app_dist), tree(data_dir)
    a = deploy.build_site(app_dist, editions_dir, tmp_path / "a")
    b = deploy.build_site(app_dist, editions_dir, tmp_path / "b")
    assert a.files == b.files
    assert tree(tmp_path / "a") == tree(tmp_path / "b")
    assert tree(app_dist) == before_app and tree(data_dir) == before_data


def test_o1_unit_out_may_be_an_existing_empty_folder(app_dist: Path, editions_dir: Path, out: Path) -> None:
    out.mkdir()
    deploy.build_site(app_dist, editions_dir, out)
    assert (out / "editions" / "2026-12-11.json").is_file()


@pytest.mark.parametrize(("name", "want"), [
    ("2026-12-11.v1.json", (date(2026, 12, 11), 1)),
    ("2026-12-11.v2.json", (date(2026, 12, 11), 2)),
    ("2026-12-11.v10.json", (date(2026, 12, 11), 10)),
    ("2026-12-11.v0.json", None),
    ("2026-12-11.v01.json", None),
    ("2026-12-11.json", None),
    ("2026-02-30.v1.json", None),
    ("2026-12-11.v1.json.bak", None),
    ("x2026-12-11.v1.json", None),
    ("feed-health.json", None),
])
def test_o1_unit_parse_edition_name(name: str, want: tuple[date, int] | None) -> None:
    assert deploy.parse_edition_name(name) == want


def test_o1_unit_find_editions_sorted_by_date_then_version(editions_dir: Path) -> None:
    write(editions_dir / "2026-12-09.v3.json", edition_bytes("2026-12-09", 3))
    write(editions_dir / "notes.txt", b"x\n")
    found = deploy.find_editions(editions_dir)
    assert [(e.edition_date, e.version, e.path.name) for e in found] == [
        (date(2026, 12, 9), 3, "2026-12-09.v3.json"),
        (date(2026, 12, 10), 1, "2026-12-10.v1.json"),
        (date(2026, 12, 11), 1, "2026-12-11.v1.json"),
        (date(2026, 12, 11), 2, "2026-12-11.v2.json"),
    ]


def test_o1_unit_newest_per_date_by_number() -> None:
    d = date(2026, 12, 11)
    files = [EditionFile(d, v, Path(f"2026-12-11.v{v}.json")) for v in (10, 2, 9, 1)]
    files.append(EditionFile(date(2026, 12, 10), 1, Path("2026-12-10.v1.json")))
    got = deploy.newest_per_date(files)
    assert {k: v.version for k, v in got.items()} == {d: 10, date(2026, 12, 10): 1}


# --- O1-1 unit: an invalid newest edition is refused, nothing written or uploaded --------------


def test_o1_unit_check_edition_valid_is_empty(editions_dir: Path) -> None:
    e = EditionFile(date(2026, 12, 11), 2, editions_dir / "2026-12-11.v2.json")
    assert deploy.check_edition(e) == []


@pytest.mark.parametrize("case", ["not_json", "schema", "date_mismatch", "version_mismatch"])
def test_o1_unit_check_edition_reports_each_reason(tmp_path: Path, case: str) -> None:
    path = tmp_path / "2026-12-11.v2.json"
    body = make_edition("2026-12-11", 2)
    if case == "not_json":
        write(path, b"{not json")
    else:
        if case == "schema":
            body["stories"][0]["topic"] = "Gossip"
        elif case == "date_mismatch":
            body["edition_date"] = "2026-12-12"
        else:
            body["edition_version"] = 1
        write(path, json.dumps(body).encode())
    reasons = deploy.check_edition(EditionFile(date(2026, 12, 11), 2, path))
    assert reasons and all(isinstance(r, str) and r for r in reasons)


@pytest.mark.parametrize("case", ["not_json", "schema", "date_mismatch", "version_mismatch"])
def test_o1_unit_invalid_newest_edition_refuses_whole_build(
        app_dist: Path, editions_dir: Path, out: Path, case: str) -> None:
    """Contract: a chosen (newest) file that fails any check stops the deploy (SiteError); it is
    neither skipped nor replaced by an older version (owner question in the report)."""
    path = editions_dir / "2026-12-11.v3.json"
    body = make_edition("2026-12-11", 3)
    if case == "not_json":
        write(path, b'{"schema_version": 1,')
    else:
        if case == "schema":
            del body["stories"][0]["summary"]
        elif case == "date_mismatch":
            body["edition_date"] = "2026-12-10"
        else:
            body["edition_version"] = 2
        write(path, json.dumps(body).encode())
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)
    assert not (out / "editions" / "2026-12-11.json").exists() or \
        (out / "editions" / "2026-12-11.json").read_bytes() == path.read_bytes()


def test_o1_unit_invalid_older_version_is_not_checked(app_dist: Path, editions_dir: Path, out: Path) -> None:
    """Only the chosen file of each date is checked; older versions stay in git, unserved."""
    write(editions_dir / "2026-12-11.v1.json", b"{broken")
    deploy.build_site(app_dist, editions_dir, out)
    assert (out / "editions" / "2026-12-11.json").read_bytes() == (editions_dir / "2026-12-11.v2.json").read_bytes()


def test_o1_unit_invalid_edition_cli_exit_3_and_nothing_uploaded(
        app_dist: Path, editions_dir: Path, out: Path, creds: None) -> None:
    write(editions_dir / "2026-12-12.v1.json", b"not json at all")
    up = RecordingUploader()
    assert deploy.main(cli(app_dist, editions_dir, out), uploader=up) == deploy.EXIT_BAD_INPUT == 3
    assert up.calls == []


# --- O1-1 unit: the other input checks --------------------------------------------------------


def test_o1_unit_missing_editions_dir_refused(app_dist: Path, tmp_path: Path, out: Path) -> None:
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, tmp_path / "no-data" / "editions", out)


def test_o1_unit_editions_path_is_a_file_refused(app_dist: Path, tmp_path: Path, out: Path) -> None:
    f = write(tmp_path / "editions", b"")
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, f, out)


def test_o1_unit_missing_app_dist_refused(editions_dir: Path, tmp_path: Path, out: Path) -> None:
    with pytest.raises(SiteError):
        deploy.build_site(tmp_path / "app" / "nodist", editions_dir, out)


def test_o1_unit_app_without_index_html_refused(app_dist: Path, editions_dir: Path, out: Path) -> None:
    (app_dist / "index.html").unlink()
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)


def test_o1_unit_app_holding_editions_folder_refused(app_dist: Path, editions_dir: Path, out: Path) -> None:
    write(app_dist / "editions" / "2026-12-11.json", b"{}")
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)


def test_o1_unit_non_empty_out_refused(app_dist: Path, editions_dir: Path, out: Path) -> None:
    write(out / "left-over.txt", b"x")
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)
    assert tree(out) == {"left-over.txt": b"x"}


def test_o1_unit_symlink_in_editions_refused(app_dist: Path, editions_dir: Path, tmp_path: Path,
                                             out: Path) -> None:
    target = write(tmp_path / "elsewhere" / "secret.txt", b"not for upload")
    (editions_dir / "2026-12-12.v1.json").symlink_to(target)
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)


def test_o1_unit_symlink_in_app_dist_refused(app_dist: Path, editions_dir: Path, tmp_path: Path,
                                             out: Path) -> None:
    target = write(tmp_path / "elsewhere" / "secret.txt", b"not for upload")
    (app_dist / "assets" / "linked.js").symlink_to(target)
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)


def test_o1_unit_no_editions_refused_unless_allowed(app_dist: Path, tmp_path: Path) -> None:
    empty = tmp_path / "empty-editions"
    empty.mkdir()
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, empty, tmp_path / "s1")
    site = deploy.build_site(app_dist, empty, tmp_path / "s2", allow_no_editions=True)
    assert tree(tmp_path / "s2") == APP_FILES
    assert dict(site.editions) == {}


def test_o1_unit_too_many_files_refused(app_dist: Path, editions_dir: Path, out: Path,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy, "MAX_FILES", len(APP_FILES) + 1)  # the site would hold +2
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)
    assert not out.exists() or not any(out.iterdir())


def test_o1_unit_oversized_file_refused(app_dist: Path, editions_dir: Path, out: Path,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    write(app_dist / "assets" / "big.bin", b"x" * 2048)
    monkeypatch.setattr(deploy, "MAX_FILE_BYTES", 1024)
    with pytest.raises(SiteError):
        deploy.build_site(app_dist, editions_dir, out)
    assert not out.exists() or not any(out.iterdir())


# --- O1-2 dry run: offline deploy, no secret, no network --------------------------------------


def test_o1_dry_run_uploader_uploads_nothing(app_dist: Path, editions_dir: Path, out: Path,
                                             forbid_subprocess: None, creds: None,
                                             caplog: pytest.LogCaptureFixture,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.INFO, logger="pipeline.deploy")
    site = deploy.build_site(app_dist, editions_dir, out)
    result = deploy.deploy(site, PROJECT, "preview-o1", DryRunUploader())
    assert result.url is None
    assert result.files == site.files
    seen = caplog.text + "".join(capsys.readouterr())
    assert "editions/2026-12-11.json" in seen  # the dry run lists what would go up
    assert FAKE_TOKEN not in seen and FAKE_ACCOUNT not in seen


def test_o1_dry_run_cli_builds_and_logs_without_credentials(
        app_dist: Path, editions_dir: Path, out: Path, no_creds: None, forbid_subprocess: None,
        caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.INFO, logger="pipeline.deploy")
    code = deploy.main(cli(app_dist, editions_dir, out, "--dry-run"))
    assert code == deploy.EXIT_OK == 0
    assert tree(out) == expected_tree(editions_dir)
    seen = caplog.text + "".join(capsys.readouterr())
    n = len(expected_tree(editions_dir))
    assert f"deploy: site {n} files, 2 editions (newest 2026-12-11)" in seen
    assert "deploy: dry run, nothing uploaded" in seen


def test_o1_dry_run_cli_allow_no_editions(app_dist: Path, tmp_path: Path, out: Path, no_creds: None,
                                          forbid_subprocess: None) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert deploy.main(cli(app_dist, empty, out, "--dry-run")) == deploy.EXIT_BAD_INPUT
    out2 = tmp_path / "site2"
    assert deploy.main(cli(app_dist, empty, out2, "--dry-run", "--allow-no-editions")) == deploy.EXIT_OK
    assert tree(out2) == APP_FILES


def test_o1_dry_run_module_entry_point(app_dist: Path, editions_dir: Path, out: Path, tmp_path: Path) -> None:
    """`python -m pipeline.deploy` is what the workflows call (owner's card, 10 Dec)."""
    env = {k: v for k, v in os.environ.items() if k not in (deploy.TOKEN_ENV, deploy.ACCOUNT_ENV)}
    env["PYTHONPATH"] = str(REPO)
    proc = subprocess.run([sys.executable, "-m", "pipeline.deploy",
                           *cli(app_dist, editions_dir, out, "--dry-run")],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert tree(out) == expected_tree(editions_dir)


# --- O1-2 CLI: project and branch come from arguments; production needs --production ----------


def test_o1_cli_preview_passes_project_and_branch_to_uploader(
        app_dist: Path, editions_dir: Path, out: Path, creds: None) -> None:
    up = RecordingUploader()
    code = deploy.main(cli(app_dist, editions_dir, out, project=OTHER_PROJECT, branch="pr-123"), uploader=up)
    assert code == deploy.EXIT_OK
    assert len(up.calls) == 1
    site, project, branch, uploaded = up.calls[0]
    assert (project, branch) == (OTHER_PROJECT, "pr-123")
    assert uploaded == expected_tree(editions_dir)


def test_o1_cli_production_needs_main_and_flag(app_dist: Path, editions_dir: Path, tmp_path: Path,
                                               creds: None) -> None:
    up = RecordingUploader()
    assert deploy.main(cli(app_dist, editions_dir, tmp_path / "a", branch="main"), uploader=up) == deploy.EXIT_USAGE
    assert deploy.main(cli(app_dist, editions_dir, tmp_path / "b", "--production", branch="pr-1"),
                       uploader=up) == deploy.EXIT_USAGE
    assert up.calls == []
    assert deploy.main(cli(app_dist, editions_dir, tmp_path / "c", "--production", branch="main"),
                       uploader=up) == deploy.EXIT_OK
    assert [(p, b) for _, p, b, _ in up.calls] == [(PROJECT, "main")]


def test_o1_cli_project_is_required(app_dist: Path, editions_dir: Path, out: Path, creds: None) -> None:
    up = RecordingUploader()
    argv = ["--app-dist", str(app_dist), "--editions", str(editions_dir), "--out", str(out),
            "--branch", "pr-1"]
    try:
        code = deploy.main(argv, uploader=up)
    except SystemExit as e:  # argparse may exit instead of returning
        code = int(e.code or 0)
    assert code == deploy.EXIT_USAGE
    assert up.calls == []


def test_o1_cli_last_stdout_line_is_the_url(app_dist: Path, editions_dir: Path, out: Path, creds: None,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    url = "https://f00d.made-up-news-proj.pages.dev"
    assert deploy.main(cli(app_dist, editions_dir, out), uploader=RecordingUploader(url=url)) == deploy.EXIT_OK
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert lines and lines[-1].strip() == url


def test_o1_cli_upload_failure_exit_5(app_dist: Path, editions_dir: Path, out: Path, creds: None) -> None:
    up = RecordingUploader(error=UploadFailed("wrangler failed 3 times"))
    assert deploy.main(cli(app_dist, editions_dir, out), uploader=up) == deploy.EXIT_UPLOAD_FAILED == 5


def test_o1_cli_real_upload_without_credentials_exit_4(
        app_dist: Path, editions_dir: Path, out: Path, no_creds: None, forbid_subprocess: None) -> None:
    assert deploy.main(cli(app_dist, editions_dir, out)) == deploy.EXIT_NO_CREDENTIALS == 4


def test_o1_cli_only_account_id_set_exit_4(app_dist: Path, editions_dir: Path, out: Path,
                                           monkeypatch: pytest.MonkeyPatch, forbid_subprocess: None) -> None:
    monkeypatch.delenv(deploy.TOKEN_ENV, raising=False)
    monkeypatch.setenv(deploy.ACCOUNT_ENV, FAKE_ACCOUNT)
    assert deploy.main(cli(app_dist, editions_dir, out)) == deploy.EXIT_NO_CREDENTIALS


# --- O1-2 the real uploader's command line (fake subprocess.run) -------------------------------


def built(app_dist: Path, editions_dir: Path, out: Path) -> Site:
    return deploy.build_site(app_dist, editions_dir, out)


def opt(argv: list[str], name: str) -> str | None:
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


ENV = {deploy.TOKEN_ENV: FAKE_TOKEN, deploy.ACCOUNT_ENV: FAKE_ACCOUNT, "PATH": "/usr/bin:/bin"}


def test_o1_wrangler_command_is_pinned_npx_pages_deploy(app_dist: Path, editions_dir: Path, out: Path,
                                                        fake_run: FakeRun) -> None:
    site = built(app_dist, editions_dir, out)
    url = "https://1a2b3c4d.made-up-news-proj.pages.dev"
    fake_run.results = [wrangler_ok(url)]
    assert WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7") == url
    assert len(fake_run.calls) == 1
    argv, kw = fake_run.calls[0]
    assert Path(argv[0]).name == "npx"
    pinned = [a for a in argv if a.startswith("wrangler")]
    assert len(pinned) == 1 and re.fullmatch(r"wrangler@\d+\.\d+\.\d+", pinned[0]), argv
    rest = argv[argv.index(pinned[0]) + 1:]
    assert rest[:2] == ["pages", "deploy"]
    assert any(Path(a) == site.root or Path(a).resolve() == site.root.resolve() for a in rest[2:]), argv
    assert opt(argv, "--project-name") == PROJECT
    assert opt(argv, "--branch") == "pr-7"
    assert not kw.get("shell"), "argv list, never a shell string"


def test_o1_wrangler_project_name_comes_from_caller(app_dist: Path, editions_dir: Path, out: Path,
                                                    fake_run: FakeRun) -> None:
    site = built(app_dist, editions_dir, out)
    fake_run.results = [wrangler_ok("https://x.another-invented-proj.pages.dev")]
    WranglerUploader(env=ENV).upload(site, OTHER_PROJECT, "main")
    argv, _ = fake_run.calls[0]
    assert opt(argv, "--project-name") == OTHER_PROJECT
    assert opt(argv, "--branch") == "main"
    assert PROJECT not in " ".join(argv)


def test_o1_wrangler_secrets_only_in_environment(app_dist: Path, editions_dir: Path, out: Path,
                                                 fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    site = built(app_dist, editions_dir, out)
    fake_run.results = [wrangler_ok("https://1a2b.made-up-news-proj.pages.dev")]
    WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7")
    argv, kw = fake_run.calls[0]
    joined = "\0".join(argv)
    assert FAKE_TOKEN not in joined and FAKE_ACCOUNT not in joined
    env = kw.get("env")
    assert env is not None, "the token reaches wrangler through env=, not argv or the parent's environ"
    assert env.get(deploy.TOKEN_ENV) == FAKE_TOKEN
    assert env.get(deploy.ACCOUNT_ENV) == FAKE_ACCOUNT
    seen = caplog.text + "".join(capsys.readouterr())
    assert FAKE_TOKEN not in seen
    for rel, data in tree(out).items():
        assert FAKE_TOKEN.encode() not in data, rel


def test_o1_wrangler_env_default_source_is_process_environment_filtered(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun, creds: None,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Changed 10 Dec (review of PR 101): with no `env=`, the source is os.environ, but the child
    still gets only the allowlist, never a copy of the parent's environment."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", LEAK_VALUES["ANTHROPIC_API_KEY"])
    monkeypatch.setenv("OTHER_SECRET", LEAK_VALUES["OTHER_SECRET"])
    site = built(app_dist, editions_dir, out)
    fake_run.results = [wrangler_ok("https://1a2b.made-up-news-proj.pages.dev")]
    WranglerUploader().upload(site, PROJECT, "pr-7")
    argv, kw = fake_run.calls[0]
    env = kw.get("env")
    assert env is not None, "never inherit the parent's environment"
    assert env is not os.environ
    want = {k: os.environ[k] for k in CHILD_ENV_ALLOWLIST if k in os.environ}
    want["WRANGLER_SEND_METRICS"] = "false"
    assert dict(env) == want
    assert env.get(deploy.TOKEN_ENV) == FAKE_TOKEN
    assert FAKE_TOKEN not in "\0".join(argv)


@pytest.mark.parametrize("env", [
    {},
    {deploy.TOKEN_ENV: FAKE_TOKEN},
    {deploy.ACCOUNT_ENV: FAKE_ACCOUNT},
    {deploy.TOKEN_ENV: "", deploy.ACCOUNT_ENV: FAKE_ACCOUNT},
])
def test_o1_wrangler_missing_credentials_raises_before_running(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun, env: dict[str, str]) -> None:
    site = built(app_dist, editions_dir, out)
    with pytest.raises(deploy.CredentialsMissing):
        WranglerUploader(env=env).upload(site, PROJECT, "pr-7")
    assert fake_run.calls == []


def test_o1_wrangler_timeout_per_try_is_five_minutes(app_dist: Path, editions_dir: Path, out: Path,
                                                     fake_run: FakeRun) -> None:
    site = built(app_dist, editions_dir, out)
    fake_run.results = [wrangler_ok("https://1a2b.made-up-news-proj.pages.dev")]
    WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7")
    _, kw = fake_run.calls[0]
    assert kw.get("timeout") == deploy.UPLOAD_TIMEOUT_SECONDS == 300


def test_o1_wrangler_retries_twice_then_fails(app_dist: Path, editions_dir: Path, out: Path,
                                              fake_run: FakeRun) -> None:
    site = built(app_dist, editions_dir, out)
    fake_run.results = [(1, "error: boom\n"),
                        subprocess.TimeoutExpired(["npx"], 300),
                        (1, "error: boom\n")]
    with pytest.raises(UploadFailed):
        WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7")
    assert len(fake_run.calls) == 1 + deploy.UPLOAD_RETRIES == 3
    assert fake_run.results == []


def test_o1_wrangler_retry_then_success_returns_url(app_dist: Path, editions_dir: Path, out: Path,
                                                    fake_run: FakeRun) -> None:
    site = built(app_dist, editions_dir, out)
    url = "https://beef.made-up-news-proj.pages.dev"
    fake_run.results = [subprocess.TimeoutExpired(["npx"], 300), wrangler_ok(url)]
    assert WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7") == url
    assert len(fake_run.calls) == 2
    assert fake_run.calls[0][0] == fake_run.calls[1][0]


def test_o1_wrangler_success_without_url_fails(app_dist: Path, editions_dir: Path, out: Path,
                                               fake_run: FakeRun) -> None:
    """Exit 0 but no deployment URL printed is not a deployment the PR can link."""
    site = built(app_dist, editions_dir, out)
    fake_run.results = [(0, "done\n")] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed):
        WranglerUploader(env=ENV).upload(site, PROJECT, "pr-7")


def test_o1_wrangler_cli_end_to_end_with_fake_runner(app_dist: Path, editions_dir: Path, out: Path,
                                                     fake_run: FakeRun, creds: None,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    url = "https://cafe.made-up-news-proj.pages.dev"
    fake_run.results = [wrangler_ok(url)]
    assert deploy.main(cli(app_dist, editions_dir, out, branch="pr-9")) == deploy.EXIT_OK
    argv, _ = fake_run.calls[0]
    assert opt(argv, "--project-name") == PROJECT and opt(argv, "--branch") == "pr-9"
    assert capsys.readouterr().out.strip().splitlines()[-1].strip() == url


def test_o1_wrangler_cli_failure_exit_5(app_dist: Path, editions_dir: Path, out: Path,
                                        fake_run: FakeRun, creds: None) -> None:
    fake_run.results = [(1, "Project not found\n")] * (1 + deploy.UPLOAD_RETRIES)
    assert deploy.main(cli(app_dist, editions_dir, out)) == deploy.EXIT_UPLOAD_FAILED


# --- O1-2 review of PR 101: the child's environment, masking and odd output -------------------
#
# Contract fixed here (reviewer's findings on PR 101, 10 Dec):
#
# 1. The env given to subprocess.run always holds WRANGLER_SEND_METRICS="false", whatever the
#    source says, so wrangler never posts usage metrics to a host TDD §13 doesn't list.
# 2. The env is an allowlist, never a copy: from the source (`env=`, else os.environ) it copies
#    exactly the names in CHILD_ENV_ALLOWLIST that are present, adds WRANGLER_SEND_METRICS, and
#    nothing else. A name absent from the source is not invented. The source is not changed.
# 3. If wrangler prints the token or the account id on stdout or stderr, each value is replaced by
#    `***` in every logged line, in what is printed, and in the UploadFailed message (and its
#    traceback chain). The UploadFailed message carries at least the last line of wrangler's
#    stderr (masked), so the failure says why; without it the masking check would be empty.
# 4. stdout and stderr stay separate lines when joined: the last stdout line never runs into the
#    first stderr line, and the deploy URL is read exactly.
# 5. Output that is not valid UTF-8 never crashes the uploader: the try counts like any other
#    (success if exit 0 with a URL, else a failed try that is retried). Checked with a FakeRun
#    that returns raw bytes and decodes them the way the real subprocess.run does (strict, unless
#    the caller passes `errors=`), plus a TimeoutExpired carrying undecodable bytes.

CHILD_ENV_ALLOWLIST = (
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "PATH",
    "HOME",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "NO_PROXY",
    "no_proxy",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
)

LEAK_VALUES = {
    "ANTHROPIC_API_KEY": "dummy-anthropic-key-2222-not-real",
    "ANTHROPIC_API_KEY_DEV": "dummy-anthropic-dev-key-3333-not-real",
    "OTHER_SECRET": "dummy-other-secret-4444-not-real",
}

FULL_SOURCE = {
    "CLOUDFLARE_API_TOKEN": FAKE_TOKEN,
    "CLOUDFLARE_ACCOUNT_ID": FAKE_ACCOUNT,
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": "/home/runner",
    "HTTPS_PROXY": "http://proxy.invalid:3128",
    "https_proxy": "http://proxy.invalid:3128",
    "HTTP_PROXY": "http://proxy.invalid:3128",
    "http_proxy": "http://proxy.invalid:3128",
    "NO_PROXY": "localhost,127.0.0.1",
    "no_proxy": "localhost,127.0.0.1",
    "NODE_EXTRA_CA_CERTS": "/etc/ssl/extra-ca.pem",
    "SSL_CERT_FILE": "/etc/ssl/certs/ca.pem",
    **LEAK_VALUES,
    "GITHUB_TOKEN": "dummy-gh-token-5555-not-real",
    "NODE_OPTIONS": "--require /tmp/evil.js",
    "npm_config_registry": "https://registry.invalid/",
    "WRANGLER_SEND_METRICS": "true",
    "LANG": "C.UTF-8",
}

URL = "https://d00d.made-up-news-proj.pages.dev"


def child_env(fake: FakeRun, i: int = 0) -> dict[str, str]:
    env = fake.calls[i][1].get("env")
    assert env is not None, "the child gets an explicit env=, never the parent's environment"
    return dict(env)


def seen_text(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
              exc: BaseException | None = None) -> str:
    parts = [caplog.text, *capsys.readouterr()]
    parts += [r.getMessage() for r in caplog.records]
    if exc is not None:
        parts += [str(exc), repr(exc.args), "".join(traceback.format_exception(exc))]
    return "\n".join(parts)


# 1. WRANGLER_SEND_METRICS="false"

@pytest.mark.parametrize("source_value", [None, "true", "1", ""])
def test_o1_review_env_wrangler_send_metrics_false(app_dist: Path, editions_dir: Path, out: Path,
                                                   fake_run: FakeRun, source_value: str | None) -> None:
    source = dict(ENV)
    if source_value is not None:
        source["WRANGLER_SEND_METRICS"] = source_value
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader(env=source).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert child_env(fake_run)["WRANGLER_SEND_METRICS"] == "false"


def test_o1_review_env_wrangler_send_metrics_false_on_every_try(app_dist: Path, editions_dir: Path, out: Path,
                                                                fake_run: FakeRun) -> None:
    fake_run.results = [(1, "error: boom\n"), subprocess.TimeoutExpired(["npx"], 300), wrangler_ok(URL)]
    WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert len(fake_run.calls) == 3
    for i in range(3):
        assert child_env(fake_run, i)["WRANGLER_SEND_METRICS"] == "false"


def test_o1_review_env_wrangler_send_metrics_false_with_default_source(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun, creds: None,
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WRANGLER_SEND_METRICS", "true")
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader().upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert child_env(fake_run)["WRANGLER_SEND_METRICS"] == "false"
    assert os.environ["WRANGLER_SEND_METRICS"] == "true", "the parent's environment is not changed"


# 2. The env is an allowlist

def test_o1_review_env_is_exactly_the_allowlist(app_dist: Path, editions_dir: Path, out: Path,
                                                fake_run: FakeRun) -> None:
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader(env=FULL_SOURCE).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    want = {k: FULL_SOURCE[k] for k in CHILD_ENV_ALLOWLIST}
    want["WRANGLER_SEND_METRICS"] = "false"
    assert child_env(fake_run) == want


@pytest.mark.parametrize("name", sorted(LEAK_VALUES))
def test_o1_review_env_anthropic_keys_and_other_secrets_do_not_reach_child(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun, name: str) -> None:
    fake_run.results = [(1, "error: boom\n"), wrangler_ok(URL)]
    WranglerUploader(env=FULL_SOURCE).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert len(fake_run.calls) == 2
    for i in range(2):
        env = child_env(fake_run, i)
        assert name not in env
        assert all(LEAK_VALUES[name] not in v for v in env.values())
        assert LEAK_VALUES[name] not in "\0".join(fake_run.calls[i][0])


def test_o1_review_env_leaks_blocked_when_source_is_process_environment(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun, creds: None,
        monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in LEAK_VALUES.items():
        monkeypatch.setenv(k, v)
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader().upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    env = child_env(fake_run)
    assert set(env) <= set(CHILD_ENV_ALLOWLIST) | {"WRANGLER_SEND_METRICS"}
    for k, v in LEAK_VALUES.items():
        assert k not in env and all(v not in x for x in env.values())


def test_o1_review_env_absent_names_are_not_invented(app_dist: Path, editions_dir: Path, out: Path,
                                                     fake_run: FakeRun) -> None:
    """No HOME, no proxy, no CA in the source: the child gets only what was there, plus metrics off."""
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert child_env(fake_run) == {
        "CLOUDFLARE_API_TOKEN": FAKE_TOKEN,
        "CLOUDFLARE_ACCOUNT_ID": FAKE_ACCOUNT,
        "PATH": "/usr/bin:/bin",
        "WRANGLER_SEND_METRICS": "false",
    }


def test_o1_review_env_source_mapping_is_not_changed(app_dist: Path, editions_dir: Path, out: Path,
                                                     fake_run: FakeRun) -> None:
    source = dict(FULL_SOURCE)
    fake_run.results = [wrangler_ok(URL)]
    WranglerUploader(env=source).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert source == FULL_SOURCE
    assert fake_run.calls[0][1].get("env") is not source


# 3. Secrets wrangler prints are masked

AUTH_FAIL_OUT = f"Using account {FAKE_ACCOUNT}\nUploading... (0/12)\n"
AUTH_FAIL_ERR = (f"X [ERROR] A request to the Cloudflare API (/accounts/{FAKE_ACCOUNT}/pages/projects) failed.\n"
                 f"X [ERROR] Authentication failed for token {FAKE_TOKEN} (code 10000)\n")


def test_o1_review_mask_secrets_in_upload_failed_message(app_dist: Path, editions_dir: Path, out: Path,
                                                         fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    fake_run.results = [(1, AUTH_FAIL_OUT, AUTH_FAIL_ERR)] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed) as info:
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    msg = str(info.value)
    assert FAKE_TOKEN not in msg and FAKE_ACCOUNT not in msg
    assert "Authentication failed for token *** (code 10000)" in msg
    chain = "".join(traceback.format_exception(info.value))
    assert FAKE_TOKEN not in chain and FAKE_ACCOUNT not in chain


def test_o1_review_mask_secrets_in_logged_lines_on_failure(app_dist: Path, editions_dir: Path, out: Path,
                                                           fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    fake_run.results = [(1, AUTH_FAIL_OUT, AUTH_FAIL_ERR)] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed) as info:
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    seen = seen_text(caplog, capsys, info.value)
    assert FAKE_TOKEN not in seen and FAKE_ACCOUNT not in seen
    assert "Authentication failed for token ***" in caplog.text + str(info.value)


def test_o1_review_mask_secrets_in_cli_failure_output(app_dist: Path, editions_dir: Path, out: Path,
                                                      fake_run: FakeRun, creds: None,
                                                      caplog: pytest.LogCaptureFixture,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    fake_run.results = [(1, AUTH_FAIL_OUT, AUTH_FAIL_ERR)] * (1 + deploy.UPLOAD_RETRIES)
    assert deploy.main(cli(app_dist, editions_dir, out)) == deploy.EXIT_UPLOAD_FAILED
    seen = seen_text(caplog, capsys)
    assert FAKE_TOKEN not in seen and FAKE_ACCOUNT not in seen
    assert "***" in seen


def test_o1_review_mask_secrets_in_logged_lines_on_success(app_dist: Path, editions_dir: Path, out: Path,
                                                           fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    stdout = f"Account {FAKE_ACCOUNT}\n" + wrangler_ok(URL)[1]
    stderr = f"▲ [WARNING] token {FAKE_TOKEN} expires soon\n"
    fake_run.results = [(0, stdout, stderr)]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL
    seen = seen_text(caplog, capsys)
    assert FAKE_TOKEN not in seen and FAKE_ACCOUNT not in seen


def test_o1_review_mask_secrets_in_timeout_output(app_dist: Path, editions_dir: Path, out: Path,
                                                  fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """subprocess.TimeoutExpired carries the partial output (as bytes, even in text mode)."""
    caplog.set_level(logging.DEBUG)
    timeout = subprocess.TimeoutExpired(["npx"], 300, output=f"account {FAKE_ACCOUNT}\n".encode(),
                                        stderr=f"token {FAKE_TOKEN}\n".encode())
    fake_run.results = [timeout] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed) as info:
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    seen = seen_text(caplog, capsys, info.value)
    assert FAKE_TOKEN not in seen and FAKE_ACCOUNT not in seen


# 4. stdout and stderr stay separate lines

def test_o1_review_stdout_stderr_url_read_exactly_when_stdout_has_no_trailing_newline(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun) -> None:
    stdout = f"✨ Success! Uploaded 12 files\n✨ Deployment complete! Take a peek over at {URL}"
    stderr = "warning: stderr-first-line\n"
    fake_run.results = [(0, stdout, stderr)]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL


def test_o1_review_stdout_stderr_never_run_together(app_dist: Path, editions_dir: Path, out: Path,
                                                    fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    fake_run.results = [(1, "Uploading...\nout-tail-line", "err-head-line\nX [ERROR] err-last-line")] \
        * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed) as info:
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    seen = seen_text(caplog, capsys, info.value)
    assert "err-last-line" in seen
    for glued in ("out-tail-lineerr-head-line", "err-last-lineUploading", "err-last-lineout-tail",
                  "out-tail-lineX [ERROR]", "out-tail-line err-head-line"):
        assert glued not in seen


# 5. Undecodable output is a normal try

BAD = b"\xff\xfe\x80 progress \xc3\x28 \xed\xa0\x80\n"


def test_o1_review_undecodable_output_success(app_dist: Path, editions_dir: Path, out: Path,
                                              fake_run: FakeRun) -> None:
    fake_run.results = [(0, BAD + wrangler_ok(URL)[1].encode(), b"\x80\x81 warn\n")]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL
    assert len(fake_run.calls) == 1


def test_o1_review_undecodable_output_failed_try_is_retried(app_dist: Path, editions_dir: Path, out: Path,
                                                            fake_run: FakeRun) -> None:
    fake_run.results = [(1, BAD, BAD), wrangler_ok(URL)]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL
    assert len(fake_run.calls) == 2


def test_o1_review_undecodable_output_every_try_raises_upload_failed(
        app_dist: Path, editions_dir: Path, out: Path, fake_run: FakeRun) -> None:
    fake_run.results = [(1, BAD, BAD)] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed):
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    assert len(fake_run.calls) == 1 + deploy.UPLOAD_RETRIES


def test_o1_review_undecodable_output_with_secret_is_masked(app_dist: Path, editions_dir: Path, out: Path,
                                                            fake_run: FakeRun, caplog: pytest.LogCaptureFixture,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    caplog.set_level(logging.DEBUG)
    err = BAD + f"token {FAKE_TOKEN}\n".encode() + b"\xff end\n"
    fake_run.results = [(1, BAD, err)] * (1 + deploy.UPLOAD_RETRIES)
    with pytest.raises(UploadFailed) as info:
        WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7")
    seen = seen_text(caplog, capsys, info.value)
    assert FAKE_TOKEN not in seen


def test_o1_review_replacement_characters_in_text_output(app_dist: Path, editions_dir: Path, out: Path,
                                                         fake_run: FakeRun) -> None:
    fake_run.results = [(0, "�� progress\n" + wrangler_ok(URL)[1], "�\n")]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL


def test_o1_review_undecodable_timeout_output_then_success(app_dist: Path, editions_dir: Path, out: Path,
                                                           fake_run: FakeRun) -> None:
    fake_run.results = [subprocess.TimeoutExpired(["npx"], 300, output=BAD, stderr=BAD), wrangler_ok(URL)]
    assert WranglerUploader(env=ENV).upload(built(app_dist, editions_dir, out), PROJECT, "pr-7") == URL
    assert len(fake_run.calls) == 2
