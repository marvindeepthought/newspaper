"""P8b: the data-branch writer (pipeline/datawriter.py), black-box, from the issue and the contract stub.

Issue P8b criteria (docs/issues.md) and how each is covered here:

- P8b-1 Unit (temp git repo): a new run's files are committed and pushed without `--force`; an existing
  path -> refused; a push race -> retried 3 times, never forced. Tests `test_p8b_1_*`. Every repo is a
  temp work tree on the `data` branch whose `origin` is a local bare repo with
  `core.logAllRefUpdates=always` and `receive.denyNonFastForwards=false`, so a forced update would
  succeed there and show in its reflog; `_assert_fast_forward_only` reads that reflog, and
  `_assert_never_forced` reads every `push` argv the writer sent. Push races are staged by a wrapping
  runner (`Recorder`) that makes pushes fail, or pushes a competing commit from a second clone just
  before the writer's push.
- P8b-2 Unit: a file containing fixture article text is refused. Tests `test_p8b_2_*`, with synthetic
  `full_text.json` artifacts: the 20-word window, whitespace normalisation, JSON-escaped text, a match
  in decoded JSON strings (keys, nested values, `.jsonl` lines), the RSS exemption, `feed-health.json`,
  a missing artifact (the run's pre-full_text files, state, score, cost, log, summary.txt and feed
  health, are committed; its summary.jsonl, edition.json and editions file are refused, exit 4),
  unreadable inputs (fail closed), and error messages that never print the matching words.
  Cost salvage (reviewer, PR 107; tests `test_p8b_2_cost_salvage_*`, contract in the comment above
  them): a run with no artifact may always commit its cost.jsonl when every line is a strict
  pipeline.meter CostRow; a run past full_text then commits that file alone and exits 4.
  A salvage push that loses a race is rebased over the refused files left in the work tree and
  pushed within the usual 3 retries, still exit 4, the refused files left exactly as they were
  (tests `test_p8b_2_cost_salvage_push_race_*`).
- The rest of the contract (module docstring of pipeline/datawriter.py): tests `test_p8b_contract_*`:
  path allowlist (layer 1; dates and versions ASCII 0-9 only), `artifacts/`, `full_text.json`,
  symlinks, non-regular files, the size cap,
  the preconditions (top level, branch, index, ancestor, fetch), porcelain classification, staged
  blobs equal to the checked bytes, rebase conflict -> exit 3, re-check after a rebase, CLI exit codes
  and console lines, the message on stdin, hooks not skipped, `subprocess_runner`.
- Option A (pending the owner's card, 10-11 Dec): the tests that only hold under option A (the four
  `.jsonl` files may grow by prefix; `runs/feed-health.json`, a run's `summary.txt` and `edition.json`
  may be replaced) are all in `TestOptionA` below, so a strict add-only choice changes only that class.
  New-only files, refused deletions and the allowlist hold under either option and live outside it.

No network: `origin` is a local bare repo and pytest-socket stays on. Git runs with an isolated
config (`GIT_CONFIG_GLOBAL` in the test's tmp folder, `GIT_CONFIG_NOSYSTEM`), a fixed author and
committer date and a fixed zone. All "article text" here is synthetic: invented two-syllable words
(`quazel`, `morvin`, ...) and invented source names on `example.test`; nothing was fetched.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from pipeline import datawriter as dw
from pipeline.meter import CostRow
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

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = "2026-12-11"
YESTERDAY = "2026-12-10"
FRESH = "2026-12-12"  # a run with nothing committed and no artifact
RUN = f"runs/{TODAY}/v1"
YRUN = f"runs/{YESTERDAY}/v1"
FRUN = f"runs/{FRESH}/v1"
MESSAGE = "-data: run 2026-12-11 v1 $(echo not-a-shell) `uname`\n\nSecond line of the body.\n"

SOURCE_NAME = "Quillmere Gazette"
SOURCE_URL = "https://news.example.test/2026/12/harbour-vote"
RSS_NAME = "Brindle Wire"
RSS_URL = "https://wire.example.test/harbour"

_TODAY_SYLLABLES = ("qua", "zel", "mor", "vin", "tep", "ruk", "sil", "bax")
_YESTERDAY_SYLLABLES = ("dro", "fen", "gal", "hix", "jop", "kev", "lum", "nar")


def _invented_words(syllables: Sequence[str], n: int) -> list[str]:
    """`n` (<= 64) distinct invented tokens; some carry a curly apostrophe or a comma, so a JSON
    `ensure_ascii` dump escapes them and punctuation is part of the verbatim match."""
    out: list[str] = []
    for i in range(n):
        w = syllables[i % 8] + syllables[(i // 8) % 8]
        if i % 5 == 3:
            w += "’s"
        if i % 9 == 8:
            w += ","
        out.append(w.capitalize() if i == 0 else w)
    return out


WORDS = _invented_words(_TODAY_SYLLABLES, 60)  # the fetched page of today's run
YWORDS = _invented_words(_YESTERDAY_SYLLABLES, 60)  # the fetched page of yesterday's run
STANDFIRST = " ".join(WORDS[:25])  # the page repeats its own RSS description (first 25 words)
YSTANDFIRST = " ".join(YWORDS[:25])


def _page_text(words: Sequence[str]) -> str:
    """The page as fetched: single spaces, with a line break after every 10th word."""
    parts: list[str] = []
    for i, w in enumerate(words):
        parts.append(w)
        if i < len(words) - 1:
            parts.append("\n" if i % 10 == 9 else " ")
    return "".join(parts)


def copied(start: int, n: int = dw.WINDOW_WORDS, sep: str = " ") -> str:
    """`n` consecutive page words of today's run, starting at `start`."""
    return sep.join(WORDS[start : start + n])


def _tokens(words: Sequence[str]) -> set[str]:
    return {re.sub(r"[^a-z]", "", w.lower().replace("’s", "")) for w in words}


PAGE_TOKENS = _tokens(WORDS) | _tokens(YWORDS)


def assert_no_page_words(text: str) -> None:
    """Logs and the summary page are public: no word of a fetched page may be printed."""
    low = text.lower()
    leaked = sorted(t for t in PAGE_TOKENS if t in low)
    assert not leaked, f"page words printed: {leaked[:5]}"


# --------------------------------------------------------------------------------------------------
# Synthetic stage files


def full_text_json(
    words: Sequence[str] = WORDS, standfirst: str = STANDFIRST, *, rss_source: bool = True
) -> bytes:
    page = SourceText(name=SOURCE_NAME, url=SOURCE_URL, text=_page_text(words), from_rss=False)
    sources = [page]
    if rss_source:
        sources.append(SourceText(name=RSS_NAME, url=RSS_URL, text=standfirst, from_rss=True))
    body = Body(story_id="s1", text="\n\n".join(s.text for s in sources), from_rss=False, sources=sources)
    return FullTextOutput(bodies=[body]).model_dump_json(indent=2).encode()


def _item(description: str) -> FeedItem:
    return FeedItem(
        source=SOURCE_NAME,
        url=SOURCE_URL,
        title="Harbour council vote",
        description=description,
        published_at=datetime(2026, 12, 11, 4, 0, tzinfo=IST),
    )


def fetch_json(description: str = STANDFIRST) -> bytes:
    return FetchOutput(items=[_item(description)]).model_dump_json().encode()


def cluster_json(description: str = STANDFIRST) -> bytes:
    return ClusterOutput(clusters=[Cluster(id="c1", items=[_item(description)])]).model_dump_json().encode()


def select_json(stories: int = 1) -> bytes:
    chosen = [
        Selected(
            cluster_id="c1",
            story_id="s1",
            topic="World",
            score=7,
            is_update=False,
            sources=[Source(name=SOURCE_NAME, url=SOURCE_URL)],
        )
    ][:stories]
    return SelectOutput(stories=chosen).model_dump_json().encode()


def jsonl(*rows: object) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in rows).encode()


def cost_row(stage: str = "summarise", usd: float = 0.01, input_tokens: int = 900, **over: object) -> dict[str, object]:
    """One `cost.jsonl` row exactly as the meter writes it (pipeline.meter.CostRow, its field order;
    `estimated` only when true), as a dict; `over` replaces or adds keys (to build invalid rows)."""
    row = CostRow(
        stage=stage,  # type: ignore[arg-type]
        prompt_version=f"{stage}_v1",
        model="claude-haiku-4-5",
        input_tokens=input_tokens,
        output_tokens=120,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        usd=usd,
        request_id="req_synthetic_01",
        at=datetime(2026, 12, 11, 0, 40, tzinfo=UTC),
    )
    out: dict[str, object] = json.loads(row.model_dump_json(exclude={"estimated"}))
    out.update(over)
    return out


def bad_row(**over: object) -> dict[str, object]:
    """A valid cost row with keys replaced or added (to build rows the meter refuses)."""
    return {**cost_row(), **over}


def cost_jsonl(*rows: dict[str, object]) -> bytes:
    """A cost.jsonl of the given rows, or of one valid summarise row."""
    return jsonl(*(rows or (cost_row(),)))


def parses_as_cost_row(line: bytes | str) -> bool:
    """The meter's own strict reading of one cost.jsonl line (pipeline/meter.py `_read_rows`)."""
    try:
        CostRow.model_validate_json(line, strict=True)
    except ValueError:
        return False
    return True


def edition_json(date: str, summary: str) -> bytes:
    edition = {
        "schema_version": 1,
        "date": date,
        "version": 1,
        "stories": [
            {
                "id": "s1",
                "headline": "Harbour council votes",
                "summary": summary,
                "sources": [{"name": SOURCE_NAME, "url": SOURCE_URL}],
            }
        ],
    }
    return json.dumps(edition, indent=2).encode()


# A summary that quotes the RSS standfirst whole (exempt) and a short page phrase (under 20 words).
TODAY_SUMMARY = STANDFIRST + " " + " ".join(WORDS[40:48])


def today_run_files() -> dict[str, bytes]:
    """A complete, clean v1 run for TODAY (every allowed run file), as the job leaves it."""
    return {
        f"{RUN}/state/fetch.json": fetch_json(),
        f"{RUN}/state/cluster.json": cluster_json(),
        f"{RUN}/state/select.json": select_json(1),
        f"{RUN}/score.jsonl": jsonl({"cluster_id": "c1", "score": 7, "reason": "civic vote"}),
        f"{RUN}/summary.jsonl": jsonl(
            {"story_id": "s1", "headline": "Harbour council votes", "summary": TODAY_SUMMARY}
        ),
        f"{RUN}/log.jsonl": jsonl({"stage": "fetch", "items": 1, "first": STANDFIRST}, {"stage": "publish"}),
        f"{RUN}/cost.jsonl": cost_jsonl(),
        f"{RUN}/edition.json": edition_json(TODAY, TODAY_SUMMARY),
        f"{RUN}/summary.txt": b"Run 2026-12-11 v1: 1 story published.\n",
        f"editions/{TODAY}.v1.json": edition_json(TODAY, TODAY_SUMMARY),
    }


def seed_files() -> dict[str, bytes]:
    """What `data` already holds: yesterday's run and edition, and the feed health file."""
    return {
        f"editions/{YESTERDAY}.v1.json": edition_json(YESTERDAY, YSTANDFIRST),
        "runs/feed-health.json": json.dumps({SOURCE_NAME: 0}).encode(),
        f"{YRUN}/state/fetch.json": fetch_json(YSTANDFIRST),
        f"{YRUN}/state/select.json": select_json(1),
        f"{YRUN}/score.jsonl": jsonl({"cluster_id": "c1", "score": 6}),
        f"{YRUN}/summary.jsonl": jsonl({"story_id": "s1", "summary": YSTANDFIRST}),
        f"{YRUN}/log.jsonl": jsonl({"stage": "fetch", "items": 1}),
        f"{YRUN}/cost.jsonl": cost_jsonl(cost_row("score", 0.002, 400), cost_row()),
        f"{YRUN}/edition.json": edition_json(YESTERDAY, YSTANDFIRST),
        f"{YRUN}/summary.txt": b"Run 2026-12-10 v1: 1 story published.\n",
    }


# --------------------------------------------------------------------------------------------------
# Git plumbing for the tests themselves (setup and inspection only; the writer uses its runner)


def git(cwd: Path, *args: str, stdin: bytes | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, input=stdin, capture_output=True, check=False)
    if done.returncode != 0:
        raise AssertionError(f"test git {args} failed: {done.stderr.decode(errors='replace')}")
    return done.stdout.decode()


def git_bytes(cwd: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True).stdout


@pytest.fixture(autouse=True)
def _git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolated, deterministic git: own config and identity, fixed dates and zone, no repo discovery
    above the test's tmp folder, no inherited GIT_DIR."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text(
        "[user]\n\tname = Data Writer Test\n\temail = writer@example.test\n"
        "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n[advice]\n\tdetachedHead = false\n"
    )
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2026-12-11T05:30:00+05:30")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-12-11T05:30:00+05:30")
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))


@dataclass
class Repo:
    root: Path
    origin: Path
    checkout: Path
    artifacts: Path

    def write(self, rel: str, data: bytes | str) -> Path:
        p = self.checkout / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)
        return p

    def write_all(self, files: dict[str, bytes]) -> None:
        for rel, data in files.items():
            self.write(rel, data)

    def write_artifact(self, date: str, n: int, data: bytes) -> Path:
        p = self.artifacts / date / f"v{n}" / dw.FULL_TEXT_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def remote_tip(self) -> str:
        return git(self.origin, "rev-parse", "refs/heads/data").strip()

    def head(self) -> str:
        return git(self.checkout, "rev-parse", "HEAD").strip()

    def staged(self) -> str:
        return git(self.checkout, "diff", "--cached", "--name-status", "HEAD")

    def status(self) -> str:
        return git(self.checkout, "status", "--porcelain=v1", "--untracked-files=all")

    def remote_files(self, ref: str = "refs/heads/data") -> set[str]:
        return set(git(self.origin, "ls-tree", "-r", "--name-only", ref).split())

    def remote_blob(self, rel: str, ref: str = "refs/heads/data") -> bytes:
        return git_bytes(self.origin, "cat-file", "blob", f"{ref}:{rel}")

    def compete(self, rel: str, data: bytes, message: str = "competing run") -> str:
        """Push a commit to origin's `data` from a second clone, as another run would."""
        other = self.root / "other"
        if not other.exists():
            git(self.root, "clone", "-q", "-b", "data", str(self.origin), str(other))
        else:
            git(other, "fetch", "-q", "origin", "data")
            git(other, "reset", "-q", "--hard", "origin/data")
        p = other / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        git(other, "add", "--", rel)
        git(other, "commit", "-q", "-m", message)
        git(other, "push", "-q", "origin", "HEAD:refs/heads/data")
        return git(other, "rev-parse", "HEAD").strip()

    def main_argv(self, message: str = MESSAGE) -> list[str]:
        return ["--data", str(self.checkout), "--artifacts", str(self.artifacts), "--message", message]

    def main_argv_with(self, artifacts: Path, message: str = MESSAGE) -> list[str]:
        return ["--data", str(self.checkout), "--artifacts", str(artifacts), "--message", message]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    root = tmp_path / "w"
    root.mkdir()
    origin = root / "origin.git"
    git(root, "init", "-q", "--bare", str(origin))
    git(origin, "config", "core.logAllRefUpdates", "always")
    git(origin, "config", "receive.denyNonFastForwards", "false")
    seed = root / "seed"
    git(root, "init", "-q", "-b", "data", str(seed))
    for rel, data in seed_files().items():
        p = seed / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed: 2026-12-10 v1")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "data")
    checkout = root / "data"
    git(root, "clone", "-q", "-b", "data", str(origin), str(checkout))
    artifacts = root / "artifacts"
    r = Repo(root=root, origin=origin, checkout=checkout, artifacts=artifacts)
    r.write_artifact(YESTERDAY, 1, full_text_json(YWORDS, YSTANDFIRST))
    r.write_artifact(TODAY, 1, full_text_json())
    return r


# --------------------------------------------------------------------------------------------------
# A recording, optionally meddling, git runner


Hook = Callable[["Recorder", tuple[str, ...], Path, bytes | None], dw.GitResult | None]


def subcommand(args: Sequence[str]) -> str:
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-c", "-C", "--git-dir", "--work-tree", "--namespace"):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        return a
    return ""


class Recorder:
    """A `GitRunner` that records every call, lets a hook answer or meddle first, and otherwise runs
    the real `subprocess_runner`."""

    def __init__(self, hook: Hook | None = None) -> None:
        self.calls: list[tuple[tuple[str, ...], Path, bytes | None]] = []
        self.hook = hook

    def __call__(self, args: Sequence[str], cwd: Path, stdin: bytes | None = None) -> dw.GitResult:
        a = tuple(args)
        self.calls.append((a, Path(cwd), stdin))
        if self.hook is not None:
            answer = self.hook(self, a, Path(cwd), stdin)
            if answer is not None:
                return answer
        return dw.subprocess_runner(a, Path(cwd), stdin)

    def of(self, sub: str) -> list[tuple[str, ...]]:
        return [a for a, _, _ in self.calls if subcommand(a) == sub]

    def count(self, sub: str) -> int:
        return len(self.of(sub))


REJECTED = dw.GitResult(
    1, b"", b"To origin\n ! [rejected]        HEAD -> data (fetch first)\nerror: synthetic push rejection\n"
)


def fail_pushes(times: int | None = None) -> Hook:
    """Every push (or the first `times`) fails without reaching origin."""

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "push" and (times is None or rec.count("push") <= times):
            return REJECTED
        return None

    return hook


def race_pushes(repo: Repo, times: int | None = None) -> Hook:
    """Before every push (or the first `times`), another run pushes a commit of its own, so the
    writer's push is really rejected as non-fast-forward."""

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        k = rec.count("push")
        if subcommand(args) == "push" and (times is None or k <= times):
            repo.compete(f"runs/{TODAY}/v{k + 1}/log.jsonl", jsonl({"competitor": k}), f"competing run {k}")
        return None

    return hook


FORCE_FLAGS = {"-f", "--force", "--mirror", "--delete", "-d", "--prune", "--all", "--tags"}


def _assert_never_forced(rec: Recorder) -> None:
    pushes = rec.of("push")
    assert pushes, "no push was made"
    for args in pushes:
        for a in args:
            assert a not in FORCE_FLAGS, f"push used {a}"
            assert not a.startswith("--force"), f"push used {a}"
            assert not a.startswith("+"), f"push used a forced refspec {a}"
            assert not a.startswith(":"), f"push used a deleting refspec {a}"
        assert dw.REMOTE in args and f"HEAD:refs/heads/{dw.BRANCH}" in args, args


def _assert_fast_forward_only(repo: Repo) -> None:
    """Every update of origin's `data`, from its reflog, was a fast-forward."""
    logfile = repo.origin / "logs" / "refs" / "heads" / "data"
    lines = logfile.read_text().splitlines()
    assert lines
    for line in lines:
        old, new = line.split()[:2]
        if set(old) == {"0"}:
            continue
        done = subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=repo.origin, check=False)
        assert done.returncode == 0, f"forced update on origin: {old} -> {new}"


def _assert_nothing_committed(repo: Repo, head: str, tip: str) -> None:
    assert repo.head() == head, "a commit was made"
    assert repo.remote_tip() == tip, "origin changed"
    assert repo.staged() == "", "something was left staged"


def run_main(argv: list[str], runner: dw.GitRunner | None) -> int:
    try:
        return dw.main(argv, runner)
    except SystemExit as e:  # argparse's own exit counts as the CLI's exit code
        return e.code if isinstance(e.code, int) else 1


# ==================================================================================================
# P8b-1: new run committed and pushed without --force; existing path refused; push race retried 3x


def test_p8b_1_new_run_is_committed_and_pushed_without_force(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    before = repo.remote_tip()
    rec = Recorder()
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)

    assert result.sha is not None
    assert result.sha == repo.remote_tip() == repo.head()
    assert result.paths == tuple(sorted(files))
    assert result.attempts == 1
    assert git(repo.origin, "rev-parse", f"{result.sha}^").strip() == before
    for rel, data in files.items():
        assert repo.remote_blob(rel) == data
    assert repo.remote_files() == set(seed_files()) | set(files)
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)
    assert repo.status() == ""


def test_p8b_1_artifacts_never_reach_the_remote(repo: Repo) -> None:
    repo.write_all(today_run_files())
    dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert not any(p.endswith(dw.FULL_TEXT_FILE) or p.startswith("artifacts/") for p in repo.remote_files())


def test_p8b_1_stages_exactly_the_classified_paths(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    rec = Recorder()
    dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    adds = rec.of("add")
    assert adds
    staged: set[str] = set()
    for args in adds:
        assert not {"-A", "--all", ".", "-u", "--update", ":/", "*"} & set(args), args
        assert "--" in args, args
        staged |= set(args[args.index("--") + 1 :])
    assert staged == set(files)


def test_p8b_1_nothing_to_commit_makes_no_commit_and_no_push(repo: Repo) -> None:
    head, tip = repo.head(), repo.remote_tip()
    rec = Recorder()
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert result == dw.WriteResult(sha=None, paths=(), attempts=0)
    assert rec.count("push") == 0 and rec.count("commit") == 0
    _assert_nothing_committed(repo, head, tip)


@pytest.mark.parametrize(
    "rel",
    [f"editions/{YESTERDAY}.v1.json", f"{YRUN}/state/fetch.json", f"{YRUN}/state/select.json"],
)
def test_p8b_1_existing_new_only_path_modified_is_refused(repo: Repo, rel: str) -> None:
    head, tip = repo.head(), repo.remote_tip()
    original = (repo.checkout / rel).read_bytes()
    repo.write(rel, original.replace(b"1", b"2", 1) + b"\n")
    with pytest.raises(dw.RefusedChange) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert rel in str(exc.value)
    _assert_nothing_committed(repo, head, tip)


@pytest.mark.parametrize(
    "rel",
    [
        f"editions/{YESTERDAY}.v1.json",
        f"{YRUN}/state/fetch.json",
        f"{YRUN}/log.jsonl",
        "runs/feed-health.json",
        f"{YRUN}/summary.txt",
        f"{YRUN}/edition.json",
    ],
)
def test_p8b_1_deleting_a_committed_path_is_refused(repo: Repo, rel: str) -> None:
    head, tip = repo.head(), repo.remote_tip()
    (repo.checkout / rel).unlink()
    with pytest.raises(dw.RefusedChange) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert rel in str(exc.value)
    _assert_nothing_committed(repo, head, tip)


def test_p8b_1_existing_path_refused_exits_3_and_leaves_the_index_as_found(repo: Repo) -> None:
    repo.write_all(today_run_files())
    repo.write(f"editions/{YESTERDAY}.v1.json", b"{}\n")
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status


def test_p8b_1_push_race_with_a_competing_commit_is_rebased_and_pushed(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    rec = Recorder(race_pushes(repo, times=1))
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert result.attempts == 2
    assert rec.count("push") == 2
    tip = repo.remote_tip()
    assert result.sha == tip
    competitor = git(repo.origin, "rev-parse", f"{tip}^").strip()
    assert git(repo.origin, "log", "-1", "--format=%s", competitor).strip() == "competing run 1"
    assert set(files) <= repo.remote_files()
    assert f"runs/{TODAY}/v2/log.jsonl" in repo.remote_files()
    assert rec.count("fetch") >= 2 and rec.count("rebase") >= 1
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


def test_p8b_1_push_race_is_retried_3_times_then_succeeds_on_the_4th_push(repo: Repo) -> None:
    repo.write_all(today_run_files())
    rec = Recorder(race_pushes(repo, times=3))
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert result.attempts == dw.PUSH_RETRIES + 1 == 4
    assert rec.count("push") == 4
    assert result.sha == repo.remote_tip()
    assert {f"runs/{TODAY}/v{k}/log.jsonl" for k in (2, 3, 4)} <= repo.remote_files()
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


def test_p8b_1_push_race_on_every_push_fails_after_4_pushes_never_forced(repo: Repo) -> None:
    repo.write_all(today_run_files())
    rec = Recorder(race_pushes(repo))
    with pytest.raises(dw.PushFailed):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert rec.count("push") == 4
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)
    assert git(repo.origin, "log", "-1", "--format=%s", "refs/heads/data").strip() == "competing run 4"


def test_p8b_1_failing_push_is_retried_3_times_with_fetch_and_rebase_before_each(repo: Repo) -> None:
    repo.write_all(today_run_files())
    tip = repo.remote_tip()
    rec = Recorder(fail_pushes())
    with pytest.raises(dw.PushFailed):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert rec.count("push") == 4
    # Each retry is preceded by a fetch and a rebase.
    seq = [subcommand(a) for a, _, _ in rec.calls]
    pushes = [i for i, s in enumerate(seq) if s == "push"]
    for prev, nxt in zip(pushes, pushes[1:], strict=False):
        between = seq[prev + 1 : nxt]
        assert "fetch" in between and "rebase" in between, between
    _assert_never_forced(rec)
    assert repo.remote_tip() == tip


def test_p8b_1_push_failed_exits_5_and_keeps_the_local_commit(repo: Repo) -> None:
    repo.write_all(today_run_files())
    tip = repo.remote_tip()
    rec = Recorder(fail_pushes())
    assert run_main(repo.main_argv(), rec) == dw.EXIT_PUSH_FAILED
    assert rec.count("push") == 4
    assert repo.remote_tip() == tip
    assert repo.head() != tip
    assert git(repo.checkout, "log", "-1", "--format=%B").strip() == MESSAGE.strip()
    _assert_never_forced(rec)


def test_p8b_1_failed_fetch_during_retries_counts_as_a_failed_try(repo: Repo) -> None:
    repo.write_all(today_run_files())

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        sub = subcommand(args)
        if sub == "push":
            return REJECTED
        if sub == "fetch" and rec.count("push") >= 1:
            return dw.GitResult(128, b"", b"fatal: synthetic fetch failure\n")
        return None

    rec = Recorder(hook)
    with pytest.raises(dw.PushFailed):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert 1 <= rec.count("push") <= 4


# ==================================================================================================
# P8b-2: a file containing fixture article text is refused


@pytest.mark.parametrize(
    ("rel", "content"),
    [
        (f"{RUN}/summary.txt", ("Run summary. " + copied(30) + "\n").encode()),
        (f"{RUN}/summary.jsonl", jsonl({"story_id": "s1", "summary": copied(30)})),
        (f"{RUN}/log.jsonl", jsonl({"stage": "fetch"}, {"stage": "full_text", "sample": copied(35)})),
        (f"{RUN}/edition.json", edition_json(TODAY, copied(10))),
        (f"editions/{TODAY}.v1.json", edition_json(TODAY, copied(39))),
        (f"{RUN}/score.jsonl", jsonl({"cluster_id": "c1", "reason": copied(6)})),
        (f"{RUN}/cost.jsonl", jsonl({"stage": "summarise", "note": copied(20)})),
        (f"{RUN}/state/cluster.json", json.dumps({"clusters": [], "x": copied(25)}).encode()),
    ],
)
def test_p8b_2_file_with_a_20_word_page_window_is_refused_exit_4(repo: Repo, rel: str, content: bytes) -> None:
    files = today_run_files()
    files[rel] = content
    repo.write_all(files)
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


def test_p8b_2_article_text_raises_naming_file_and_source_never_the_words(
    repo: Repo, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    files = today_run_files()
    files[f"{RUN}/summary.txt"] = (copied(30) + "\n").encode()
    repo.write_all(files)
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    msg = str(exc.value)
    assert f"{RUN}/summary.txt" in msg
    assert SOURCE_URL in msg or SOURCE_NAME in msg
    assert_no_page_words(msg)
    out = capsys.readouterr()
    assert_no_page_words(caplog.text + out.out + out.err)


def test_p8b_2_cli_article_text_line_never_prints_the_words(
    repo: Repo, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    files = today_run_files()
    files[f"{RUN}/log.jsonl"] = jsonl({"stage": "full_text", "sample": copied(30)})
    repo.write_all(files)
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_ARTICLE_TEXT
    out = capsys.readouterr()
    text = caplog.text + out.out + out.err
    assert f"datawriter: article text: {RUN}/log.jsonl: " in text
    assert_no_page_words(text)


def test_p8b_2_19_words_are_not_a_window(repo: Repo) -> None:
    files = today_run_files()
    files[f"{RUN}/summary.txt"] = (copied(30, n=19) + "\n").encode()
    repo.write_all(files)
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()


def test_p8b_2_rss_standfirst_quoted_whole_is_exempt(repo: Repo) -> None:
    """TODAY_SUMMARY in the edition, summary.jsonl and log carries the 25-word RSS standfirst, which the
    page repeats verbatim; it is pushed."""
    files = today_run_files()
    files[f"{RUN}/summary.txt"] = (STANDFIRST + "\n").encode()
    repo.write_all(files)
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()


def test_p8b_2_rss_standfirst_plus_one_more_page_word_is_refused(repo: Repo) -> None:
    files = today_run_files()
    files[f"{RUN}/summary.txt"] = (copied(0, n=26) + "\n").encode()
    repo.write_all(files)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_feed_health_with_page_text_of_a_touched_run_is_refused(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    repo.write("runs/feed-health.json", json.dumps({SOURCE_NAME: 0, "note": copied(31)}).encode())
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    _assert_nothing_committed(repo, head, tip)


def test_p8b_2_json_escaped_text_is_caught_through_decoded_strings(repo: Repo) -> None:
    # ensure_ascii turns the curly apostrophes into \\u2019 and the joiners into \\n: only the decoded
    # string holds the words as they were on the page.
    escaped = json.dumps({"stage": "full_text", "sample": copied(30, sep="\n")}, ensure_ascii=True)
    assert "\\u2019" in escaped and "\\n" in escaped
    files = today_run_files()
    files[f"{RUN}/log.jsonl"] = (escaped + "\n").encode()
    repo.write_all(files)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_missing_artifact_for_a_run_that_reached_full_text_is_refused(repo: Repo) -> None:
    """Every file of the run is refused (exit 4) except its cost.jsonl, which is valid CostRow lines
    and is committed and pushed alone (cost salvage, below)."""
    (repo.artifacts / TODAY / "v1" / dw.FULL_TEXT_FILE).unlink()
    files = today_run_files()
    repo.write_all(files)
    tip = repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_only_these_committed(repo, tip, [f"{RUN}/cost.jsonl"], rec)
    assert _work_tree_changes(repo) == set(files) - {f"{RUN}/cost.jsonl"}


def test_p8b_2_missing_artifact_folder_with_a_run_that_reached_full_text_is_refused(repo: Repo) -> None:
    repo.write_all(today_run_files())
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.root / "no-such-artifacts", MESSAGE, Recorder())


# Layer 3 when a run's full_text.json is missing (reviewer, PR 107; TDD section 6 "always() commits
# state and cost.jsonl so no spend goes unrecorded", section 10 retry resume). Pages are not fetched
# before full_text, so a file from an earlier stage can't hold page text: the pre-full_text files may
# be committed; summary.jsonl, edition.json and editions/<date>.v<n>.json of that run are refused (4).
# A broken, symlinked or oversized artifact still fails closed (tests further down).

PRE_FULL_TEXT = [
    "state/fetch.json",
    "state/cluster.json",
    "state/select.json",
    "score.jsonl",
    "cost.jsonl",
    "log.jsonl",
    "summary.txt",
]


def crash_in_full_text_files(run: str = FRUN) -> dict[str, bytes]:
    """What a run that died after select (stories chosen) and before full_text.json leaves behind."""
    return {
        f"{run}/state/fetch.json": fetch_json(),
        f"{run}/state/cluster.json": cluster_json(),
        f"{run}/state/select.json": select_json(1),
        f"{run}/score.jsonl": jsonl({"cluster_id": "c1", "score": 7, "reason": "civic vote"}),
        f"{run}/cost.jsonl": cost_jsonl(cost_row("score", 0.002, 400)),
        f"{run}/log.jsonl": jsonl({"stage": "select", "stories": 1}, {"stage": "full_text", "error": "crashed"}),
        f"{run}/summary.txt": b"Run 2026-12-12 v1: run failed in full_text.\n",
        "runs/feed-health.json": json.dumps({SOURCE_NAME: 0, RSS_NAME: 1}).encode(),
    }


@pytest.mark.parametrize("artifacts", ["artifacts", "no-such-artifacts"])
def test_p8b_2_missing_artifact_crash_in_full_text_commits_state_cost_and_logs(repo: Repo, artifacts: str) -> None:
    """Replaces the old `..._for_a_crash_in_full_text_is_refused`: select has stories, no artifact yet;
    the run's state, score, cost, log, summary.txt and feed health are committed and pushed (exit 0)."""
    files = crash_in_full_text_files()
    repo.write_all(files)
    art = repo.artifacts if artifacts == "artifacts" else repo.root / artifacts
    rec = Recorder()
    assert run_main(repo.main_argv_with(art), rec) == dw.EXIT_OK
    assert repo.remote_tip() == repo.head()
    assert repo.status() == ""
    for rel, data in files.items():
        assert repo.remote_blob(rel) == data, rel
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


@pytest.mark.parametrize("name", PRE_FULL_TEXT)
def test_p8b_2_missing_artifact_each_pre_full_text_file_may_be_committed(repo: Repo, name: str) -> None:
    """Each allowed pre-full_text file on its own, with select's stories in the work tree, is pushed."""
    repo.write(f"{FRUN}/state/select.json", select_json(1))
    rel = f"{FRUN}/{name}"
    data = crash_in_full_text_files()[rel]
    repo.write(rel, data)
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()
    assert set(result.paths) == {f"{FRUN}/state/select.json", rel}
    assert repo.remote_blob(rel) == data


def test_p8b_2_missing_artifact_feed_health_with_a_crashed_run_may_be_committed(repo: Repo) -> None:
    files = crash_in_full_text_files()
    repo.write(f"{FRUN}/state/select.json", files[f"{FRUN}/state/select.json"])
    repo.write("runs/feed-health.json", files["runs/feed-health.json"])
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.paths == (f"{FRUN}/state/select.json", "runs/feed-health.json")
    assert repo.remote_blob("runs/feed-health.json") == files["runs/feed-health.json"]


@pytest.mark.parametrize(
    ("rel", "data"),
    [
        (f"{FRUN}/summary.jsonl", jsonl({"story_id": "s1", "summary": "Short."})),
        (f"{FRUN}/edition.json", edition_json(FRESH, "Short.")),
        (f"editions/{FRESH}.v1.json", edition_json(FRESH, "Short.")),
    ],
)
def test_p8b_2_missing_artifact_crash_with_summaries_or_an_edition_is_refused_exit_4(
    repo: Repo, rel: str, data: bytes
) -> None:
    """The crashed run's pre-full_text files plus any one of the three post-full_text files: exit 4;
    only its cost.jsonl (valid CostRow lines) is committed and pushed, every other file is refused,
    left in the work tree as it was and not staged."""
    files = crash_in_full_text_files()
    repo.write_all(files)
    repo.write(rel, data)
    tip = repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_only_these_committed(repo, tip, [f"{FRUN}/cost.jsonl"], rec)
    assert _work_tree_changes(repo) == (set(files) | {rel}) - {f"{FRUN}/cost.jsonl"}


def test_p8b_2_missing_artifact_does_not_switch_off_other_runs_checks(repo: Repo) -> None:
    """A crashed run (no artifact) pushed with today's run (artifact present): today's page text in
    the crashed run's log is still found (feed health and every touched run's windows)."""
    files = crash_in_full_text_files()
    files[f"{FRUN}/log.jsonl"] = jsonl({"stage": "full_text", "sample": copied(30)})
    repo.write_all(files)
    repo.write_all(today_run_files())
    head, tip = repo.head(), repo.remote_tip()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)


def test_p8b_2_missing_artifact_crash_then_resume_commits_the_rest(repo: Repo) -> None:
    """TDD section 10 retry resume: the crashed run's state and cost are committed first; the resume
    then writes full_text.json, grows cost.jsonl and log.jsonl, and adds summaries and the edition."""
    files = crash_in_full_text_files()
    repo.write_all(files)
    first = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert first.sha == repo.remote_tip()
    repo.write_artifact(FRESH, 1, full_text_json())
    cost = files[f"{FRUN}/cost.jsonl"] + cost_jsonl()
    log = files[f"{FRUN}/log.jsonl"] + jsonl({"stage": "publish", "resumed": True})
    repo.write(f"{FRUN}/cost.jsonl", cost)
    repo.write(f"{FRUN}/log.jsonl", log)
    repo.write(f"{FRUN}/summary.jsonl", jsonl({"story_id": "s1", "summary": TODAY_SUMMARY}))
    repo.write(f"{FRUN}/edition.json", edition_json(FRESH, TODAY_SUMMARY))
    repo.write(f"editions/{FRESH}.v1.json", edition_json(FRESH, TODAY_SUMMARY))
    second = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert second.sha == repo.remote_tip()
    assert repo.remote_blob(f"{FRUN}/cost.jsonl") == cost
    assert f"editions/{FRESH}.v1.json" in repo.remote_files()


@pytest.mark.parametrize(
    ("rel", "data"),
    [
        (f"{FRUN}/summary.jsonl", jsonl({"story_id": "s1", "summary": "Short."})),
        (f"{FRUN}/edition.json", edition_json(FRESH, "Short.")),
        (f"editions/{FRESH}.v1.json", edition_json(FRESH, "Short.")),
    ],
)
def test_p8b_2_missing_artifact_with_summaries_or_an_edition_is_refused(repo: Repo, rel: str, data: bytes) -> None:
    repo.write(f"{FRUN}/state/fetch.json", fetch_json())
    repo.write(rel, data)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_run_that_stopped_before_select_needs_no_artifact(repo: Repo) -> None:
    repo.write(f"{FRUN}/state/fetch.json", fetch_json())
    repo.write(f"{FRUN}/log.jsonl", jsonl({"stage": "cluster", "error": "crashed"}))
    repo.write(f"{FRUN}/cost.jsonl", cost_jsonl(cost_row("cluster", 0.0, 300)))
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()
    assert f"{FRUN}/log.jsonl" in repo.remote_files()


def test_p8b_2_run_with_zero_selected_stories_needs_no_artifact(repo: Repo) -> None:
    repo.write(f"{FRUN}/state/fetch.json", fetch_json())
    repo.write(f"{FRUN}/state/cluster.json", cluster_json())
    repo.write(f"{FRUN}/state/select.json", select_json(0))
    repo.write(f"{FRUN}/log.jsonl", jsonl({"stage": "select", "stories": 0}))
    repo.write(f"{FRUN}/summary.txt", b"Run 2026-12-12 v1: run failed, 0 stories.\n")
    result = dw.commit_and_push(repo.checkout, repo.root / "no-such-artifacts", MESSAGE, Recorder())
    assert result.sha == repo.remote_tip()


# --- Cost salvage: a run's cost.jsonl is always committable (reviewer, PR 107) ----------------------
#
# Both spend caps read only committed cost.jsonl files (pipeline/meter.py, "Caps"), and TDD section 6
# says no spend goes unrecorded. So, for a run touched whose full_text.json is missing (layer 3):
#
# - Its `runs/<date>/v<n>/cost.jsonl` must be, line by line, what the meter itself accepts: every
#   non-empty line parses with `CostRow.model_validate_json(line, strict=True)` (pipeline.meter;
#   `extra="forbid"`, so a row can't carry an extra free-text field). A line that doesn't is
#   refused with `ArticleTextFound` (exit 4) and nothing at all is committed. This holds whether or
#   not the run passed full_text.
# - A valid cost.jsonl is committable even when the run shows a sign of having passed full_text.
#   Mixed commit (my reading of the reviewer's recommendation): when the only refusals are layer 3's
#   `artifact missing` ones, the writer commits and pushes the changed cost.jsonl files alone (every
#   other changed file is refused: left in the work tree as it was, not staged, not committed,
#   including `runs/feed-health.json` and other runs' files), then raises `ArticleTextFound`, so
#   `main` exits 4. Its message names the committed paths and the pushed sha; the console carries the
#   `datawriter: pushed ...` line and the `datawriter: article text: <first refused path>: ...` line.
#   No page words are ever printed (a pydantic error quotes its input, so the writer must not).
# - The change rules still apply first: a committed cost.jsonl may only grow by prefix (exit 3, and
#   then nothing is committed). Any layer 1, change-rule or layer 2 failure still refuses the whole
#   call with nothing committed; salvage is only for layer 3.
# - A run whose only change is a valid cost.jsonl is an ordinary push, exit 0.


def _work_tree_changes(repo: Repo) -> set[str]:
    """Paths `git status` still lists (untracked or modified, unstaged)."""
    out = git(repo.checkout, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    entries = [e for e in out.split("\0") if e]
    for e in entries:
        assert e[0] in (" ", "?"), f"left staged: {e!r}"
    return {e[3:] for e in entries}


def _assert_only_these_committed(repo: Repo, tip: str, paths: Sequence[str], rec: Recorder) -> None:
    """One new commit on top of `tip`, pushed, that changes exactly `paths` to their work-tree bytes."""
    new = repo.remote_tip()
    assert new != tip, "nothing was pushed"
    assert repo.head() == new, "the local commit is not what was pushed"
    assert git(repo.origin, "rev-parse", f"{new}^").strip() == tip, "not one commit on top of the old tip"
    changed = git(repo.origin, "diff", "--name-only", "--no-renames", tip, new).split()
    assert sorted(changed) == sorted(paths)
    for rel in paths:
        assert repo.remote_blob(rel) == (repo.checkout / rel).read_bytes(), rel
    assert repo.staged() == "", "something was left staged"
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


def _expire_yesterdays_artifact(repo: Repo) -> None:
    """Yesterday's run has its summaries and edition committed (seed); its artifact is now gone."""
    (repo.artifacts / YESTERDAY / "v1" / dw.FULL_TEXT_FILE).unlink()


def _grow(repo: Repo, rel: str, extra: bytes) -> bytes:
    grown = (repo.checkout / rel).read_bytes() + extra
    repo.write(rel, grown)
    return grown


# Invalid cost lines: none of them is a CostRow by the meter's strict reading (checked below).
INVALID_COST_LINES = {
    "extra-free-text-field": jsonl(bad_row(note="retried after a timeout")),
    "extra-empty-field": jsonl(bad_row(comment="")),
    "missing-at": jsonl({k: v for k, v in cost_row().items() if k != "at"}),
    "missing-usd": jsonl({k: v for k, v in cost_row().items() if k != "usd"}),
    "usd-as-string": jsonl(bad_row(usd="0.01")),
    "usd-negative": jsonl(bad_row(usd=-0.01)),
    "tokens-as-float": jsonl(bad_row(input_tokens=900.0)),
    "tokens-as-string": jsonl(bad_row(output_tokens="120")),
    "unknown-stage": jsonl(bad_row(stage="full_text")),
    "estimated-as-string": jsonl(bad_row(estimated="true")),
    "bad-at": jsonl(bad_row(at="yesterday morning")),
    "not-json": b"stage=summarise usd=0.01\n",
    "json-array": b'["summarise", 0.01]\n',
    "json-string": b'"summarise 0.01"\n',
    "log-row-in-cost": jsonl({"stage": "summarise", "usd": 0.01, "input_tokens": 900}),
}


def _page_text_cost_lines(words: Sequence[str]) -> dict[str, bytes]:
    """A run's page text pasted into a cost line, each way making the line an invalid CostRow."""
    text = " ".join(words[5:35])
    return {
        "page-text-in-extra-field": jsonl(bad_row(note=text)),
        "page-text-as-stage": jsonl(bad_row(stage=text)),
        "page-text-as-a-key": jsonl(bad_row(**{text: 1})),
        "page-text-as-raw-line": (text + "\n").encode(),
        "page-text-as-json-string": (json.dumps(text) + "\n").encode(),
        "page-text-replacing-the-row": jsonl({"stage": "summarise", "text": text}),
    }


YPAGE_COST_LINES = _page_text_cost_lines(YWORDS)
PAGE_COST_LINES = _page_text_cost_lines(WORDS)


def test_p8b_2_cost_salvage_fixtures_are_what_they_claim() -> None:
    """The valid rows parse with the meter's own strict parser; every invalid line does not."""
    for data in (cost_jsonl(), seed_files()[f"{YRUN}/cost.jsonl"], crash_in_full_text_files()[f"{FRUN}/cost.jsonl"]):
        assert all(parses_as_cost_row(ln) for ln in data.splitlines() if ln.strip())
    for name, data in {**INVALID_COST_LINES, **YPAGE_COST_LINES, **PAGE_COST_LINES}.items():
        assert not parses_as_cost_row(data.strip()), name


# (a) the artifact is gone and the summaries are committed: new cost lines still commit


@pytest.mark.parametrize("artifacts", ["artifacts", "no-such-artifacts"])
def test_p8b_2_cost_salvage_artifact_gone_summaries_committed_cost_commits_rest_refused_exit_4(
    repo: Repo, artifacts: str
) -> None:
    _expire_yesterdays_artifact(repo)
    cost = _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl(cost_row("summarise", 0.02, 1500)))
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish", "retried": True}))
    repo.write(f"{YRUN}/summary.txt", b"Run 2026-12-10 v1: retried, 1 story published.\n")
    tip = repo.remote_tip()
    art = repo.artifacts if artifacts == "artifacts" else repo.root / artifacts
    rec = Recorder()
    assert run_main(repo.main_argv_with(art), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_only_these_committed(repo, tip, [f"{YRUN}/cost.jsonl"], rec)
    assert repo.remote_blob(f"{YRUN}/cost.jsonl") == cost
    assert _work_tree_changes(repo) == {f"{YRUN}/log.jsonl", f"{YRUN}/summary.txt"}
    assert rec.count("push") == 1


def test_p8b_2_cost_salvage_raises_naming_what_was_committed(
    repo: Repo, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl())
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    sha = repo.remote_tip()
    msg = str(exc.value)
    assert f"{YRUN}/cost.jsonl" in msg and f"{YRUN}/log.jsonl" in msg
    assert sha[:7] in msg
    assert_no_page_words(msg)
    out = capsys.readouterr()
    assert_no_page_words(caplog.text + out.out + out.err)


def test_p8b_2_cost_salvage_cli_prints_the_pushed_and_the_article_text_lines(
    repo: Repo, caplog: pytest.LogCaptureFixture
) -> None:
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl())
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    repo.write(f"{YRUN}/summary.txt", b"Run 2026-12-10 v1: retried.\n")
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_ARTICLE_TEXT
    m = re.search(r"datawriter: pushed ([0-9a-f]{7,40}) \(1 files, 1 pushes\)", caplog.text)
    assert m, caplog.text
    assert repo.remote_tip().startswith(m.group(1))
    assert f"datawriter: article text: {YRUN}/log.jsonl: " in caplog.text


def test_p8b_2_cost_salvage_cost_alone_for_a_run_past_full_text_is_an_ordinary_push(repo: Repo) -> None:
    _expire_yesterdays_artifact(repo)
    cost = _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl(cost_row(estimated=True)))
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_OK
    assert repo.remote_blob(f"{YRUN}/cost.jsonl") == cost
    assert repo.status() == ""
    _assert_never_forced(rec)


def test_p8b_2_cost_salvage_artifact_lost_before_the_first_commit_commits_cost_only(repo: Repo) -> None:
    """The run passed full_text (summaries and edition in the work tree, none committed) and its
    artifact is gone: its new cost.jsonl is committed alone, everything else refused."""
    files = crash_in_full_text_files()
    files[f"{FRUN}/summary.jsonl"] = jsonl({"story_id": "s1", "summary": "Short."})
    files[f"{FRUN}/edition.json"] = edition_json(FRESH, "Short.")
    files[f"editions/{FRESH}.v1.json"] = edition_json(FRESH, "Short.")
    files[f"{FRUN}/cost.jsonl"] = cost_jsonl(cost_row("score", 0.002, 400), cost_row())
    repo.write_all(files)
    tip = repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_only_these_committed(repo, tip, [f"{FRUN}/cost.jsonl"], rec)
    assert _work_tree_changes(repo) == set(files) - {f"{FRUN}/cost.jsonl"}


def test_p8b_2_cost_salvage_feed_health_is_not_committed_with_the_salvaged_cost(repo: Repo) -> None:
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl())
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    repo.write("runs/feed-health.json", json.dumps({SOURCE_NAME: 1}).encode())
    tip = repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_only_these_committed(repo, tip, [f"{YRUN}/cost.jsonl"], rec)
    assert _work_tree_changes(repo) == {f"{YRUN}/log.jsonl", "runs/feed-health.json"}


def test_p8b_2_cost_salvage_rewritten_cost_is_still_refused_exit_3_nothing_committed(repo: Repo) -> None:
    """Grow by prefix only: a rewritten cost.jsonl (valid rows, not a prefix) is a refused change."""
    _expire_yesterdays_artifact(repo)
    repo.write(f"{YRUN}/cost.jsonl", cost_jsonl(cost_row("summarise", 0.0, 0)))
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


def test_p8b_2_cost_salvage_never_overrides_a_layer_2_finding(repo: Repo) -> None:
    """Today's run (artifact present) has page text in its log; yesterday's (artifact gone) grows
    a valid cost.jsonl. Layer 2 refuses the whole call: nothing is committed, not even the cost."""
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl())
    files = today_run_files()
    files[f"{RUN}/log.jsonl"] = jsonl({"stage": "full_text", "sample": copied(30)})
    repo.write_all(files)
    head, tip = repo.head(), repo.remote_tip()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert rec.count("commit") == 0 and rec.count("push") == 0


# (a2) the salvage push loses a race (reviewer, PR 107, fix round 3)
#
# Contract reading: a salvage is "staged, committed and pushed alone (as below, re-check included)",
# so its push follows the ordinary push rules: on a rejected push, fetch, rebase the local commit,
# re-check, push again, at most 3 retries, never forced. The refused files are left in the work tree
# on purpose (modified tracked files and untracked new ones), and they must not stop the rebase: when
# the competing commit touches an unrelated path, the salvaged cost.jsonl is pushed within the usual
# retries, the run still exits 4 with the article-text message naming the pushed (rebased) sha, and
# every refused file is left exactly as it was: the same bytes, the same porcelain status, unstaged.
# After 4 rejected pushes the push rules give `PushFailed` (exit 5), and the refused files are still
# untouched.


def _porcelain(repo: Repo) -> dict[str, str]:
    """Each changed path in the work tree and its two-letter porcelain status."""
    out = git(repo.checkout, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    return {e[3:]: e[:2] for e in out.split("\0") if e}


def _snapshot(repo: Repo, paths: Sequence[str]) -> dict[str, bytes]:
    return {rel: (repo.checkout / rel).read_bytes() for rel in paths}


def _salvage_shape(repo: Repo, shape: str) -> tuple[str, list[str]]:
    """Set up a cost salvage; returns the salvaged cost path and the refused paths left behind."""
    if shape == "crashed-run-all-untracked":
        files = crash_in_full_text_files()
        files[f"{FRUN}/summary.jsonl"] = jsonl({"story_id": "s1", "summary": "Short."})
        files[f"{FRUN}/edition.json"] = edition_json(FRESH, "Short.")
        files[f"editions/{FRESH}.v1.json"] = edition_json(FRESH, "Short.")
        repo.write_all(files)
        cost = f"{FRUN}/cost.jsonl"
        return cost, sorted(set(files) - {cost})
    _expire_yesterdays_artifact(repo)
    cost = f"{YRUN}/cost.jsonl"
    _grow(repo, cost, cost_jsonl(cost_row("summarise", 0.02, 1500)))
    refused: list[str] = []
    if shape in ("modified", "modified-and-untracked"):
        _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish", "retried": True}))
        repo.write(f"{YRUN}/summary.txt", b"Run 2026-12-10 v1: retried, 1 story published.\n")
        repo.write("runs/feed-health.json", json.dumps({SOURCE_NAME: 1}).encode())
        refused += [f"{YRUN}/log.jsonl", f"{YRUN}/summary.txt", "runs/feed-health.json"]
    if shape in ("untracked", "modified-and-untracked"):
        repo.write(f"{YRUN}/state/cluster.json", cluster_json(YSTANDFIRST))
        refused.append(f"{YRUN}/state/cluster.json")
    return cost, sorted(refused)


SALVAGE_SHAPES = ["modified", "untracked", "modified-and-untracked", "crashed-run-all-untracked"]


def _assert_salvaged_over_competitors(repo: Repo, cost: str, tip: str, competitors: int, rec: Recorder) -> None:
    """The remote tip is the writer's one commit, changing only `cost`, on top of `competitors`
    competing commits (each on an unrelated path) pushed after `tip`."""
    new = repo.remote_tip()
    assert repo.head() == new, "the salvaged commit was not pushed"
    base = git(repo.origin, "rev-parse", f"{new}^").strip()
    assert git(repo.origin, "log", "-1", "--format=%s", base).strip() == f"competing run {competitors}"
    assert git(repo.origin, "rev-list", "--count", f"{tip}..{new}").strip() == str(competitors + 1)
    assert git(repo.origin, "diff", "--name-only", "--no-renames", base, new).split() == [cost]
    assert repo.remote_blob(cost) == (repo.checkout / cost).read_bytes()
    assert {f"runs/{TODAY}/v{k + 1}/log.jsonl" for k in range(1, competitors + 1)} <= repo.remote_files()
    assert rec.count("push") == competitors + 1
    assert rec.count("rebase") >= competitors
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


def _assert_refused_left_as_they_were(
    repo: Repo, before_bytes: dict[str, bytes], before_status: dict[str, str]
) -> None:
    assert _snapshot(repo, sorted(before_bytes)) == before_bytes, "a refused file's bytes changed"
    assert _porcelain(repo) == before_status, "the refused files' status changed"
    assert repo.staged() == "", "something was left staged"


@pytest.mark.parametrize("shape", SALVAGE_SHAPES)
def test_p8b_2_cost_salvage_push_race_rebases_and_pushes_the_cost_refused_files_untouched(
    repo: Repo, shape: str
) -> None:
    cost, refused = _salvage_shape(repo, shape)
    before_bytes, status = _snapshot(repo, refused), _porcelain(repo)
    assert status.pop(cost) in (" M", "??")
    assert sorted(status) == refused
    tip = repo.remote_tip()
    rec = Recorder(race_pushes(repo, times=1))
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    _assert_salvaged_over_competitors(repo, cost, tip, 1, rec)
    msg = str(exc.value)
    assert cost in msg and refused[0] in msg
    assert repo.remote_tip()[:7] in msg, "the message must name the pushed (rebased) sha"
    assert_no_page_words(msg)
    _assert_refused_left_as_they_were(repo, before_bytes, status)


@pytest.mark.parametrize("shape", SALVAGE_SHAPES)
def test_p8b_2_cost_salvage_push_race_3_times_pushes_on_the_4th_push(repo: Repo, shape: str) -> None:
    cost, refused = _salvage_shape(repo, shape)
    before_bytes, status = _snapshot(repo, refused), _porcelain(repo)
    status.pop(cost)
    tip = repo.remote_tip()
    rec = Recorder(race_pushes(repo, times=3))
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    _assert_salvaged_over_competitors(repo, cost, tip, 3, rec)
    assert rec.count("push") == dw.PUSH_RETRIES + 1 == 4
    _assert_refused_left_as_they_were(repo, before_bytes, status)


@pytest.mark.parametrize("shape", SALVAGE_SHAPES)
def test_p8b_2_cost_salvage_push_race_cli_exits_4_with_the_pushed_and_article_text_lines(
    repo: Repo, shape: str, caplog: pytest.LogCaptureFixture
) -> None:
    cost, refused = _salvage_shape(repo, shape)
    before_bytes, status = _snapshot(repo, refused), _porcelain(repo)
    status.pop(cost)
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    rec = Recorder(race_pushes(repo, times=1))
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    m = re.search(r"datawriter: pushed ([0-9a-f]{7,40}) \(1 files, 2 pushes\)", caplog.text)
    assert m, caplog.text
    assert repo.remote_tip().startswith(m.group(1))
    assert f"datawriter: article text: {refused[0]}: " in caplog.text
    assert "datawriter: refused: " not in caplog.text, "a rebase over refused files is not a refusal"
    assert "datawriter: push failed" not in caplog.text
    _assert_refused_left_as_they_were(repo, before_bytes, status)


@pytest.mark.parametrize("shape", SALVAGE_SHAPES)
def test_p8b_2_cost_salvage_push_race_on_every_push_fails_after_4_pushes_refused_files_untouched(
    repo: Repo, shape: str
) -> None:
    cost, refused = _salvage_shape(repo, shape)
    before_bytes, status = _snapshot(repo, refused), _porcelain(repo)
    status.pop(cost)
    rec = Recorder(race_pushes(repo))
    with pytest.raises(dw.PushFailed):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert rec.count("push") == 4
    assert rec.count("rebase") >= dw.PUSH_RETRIES
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)
    assert git(repo.origin, "log", "-1", "--format=%s", "refs/heads/data").strip() == "competing run 4"
    _assert_refused_left_as_they_were(repo, before_bytes, status)


def test_p8b_1_push_race_leaves_ignored_files_in_the_work_tree_untouched(repo: Repo) -> None:
    """An ordinary (non-salvage) push commits every change `git status` lists or refuses the whole
    call, so the only files it can leave behind are ignored ones (here via `.git/info/exclude`,
    since `.gitignore` itself can't be committed). A race must rebase over them, push, and leave
    them as they were."""
    exclude = repo.checkout / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("scratch/\n*.tmp\n")
    ignored = {"scratch/notes.txt": b"local scratch\n", f"{RUN}/partial.tmp": b"half-written\n"}
    files = today_run_files()
    repo.write_all({**files, **ignored})
    rec = Recorder(race_pushes(repo, times=1))
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert result.attempts == 2 and result.sha == repo.remote_tip()
    assert set(files) <= repo.remote_files()
    assert not set(ignored) & repo.remote_files()
    assert _snapshot(repo, sorted(ignored)) == ignored
    assert repo.status() == ""
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


# (b) a cost line that isn't a valid CostRow, or has an extra free-text field, is refused


@pytest.mark.parametrize("name", sorted(INVALID_COST_LINES))
def test_p8b_2_cost_salvage_invalid_cost_row_after_full_text_is_refused_exit_4_nothing_committed(
    repo: Repo, name: str
) -> None:
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", cost_jsonl() + INVALID_COST_LINES[name])
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


@pytest.mark.parametrize("name", sorted(INVALID_COST_LINES))
def test_p8b_2_cost_salvage_invalid_cost_row_alone_after_full_text_is_refused(repo: Repo, name: str) -> None:
    """The cost.jsonl is the run's only change: still refused, with ArticleTextFound."""
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", INVALID_COST_LINES[name])
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert f"{YRUN}/cost.jsonl" in str(exc.value)
    _assert_nothing_committed(repo, head, tip)


# (c) page text pasted into a cost line (which makes it invalid) is refused, and never printed


@pytest.mark.parametrize("name", sorted(YPAGE_COST_LINES))
def test_p8b_2_cost_salvage_page_text_in_a_cost_line_is_refused_and_never_printed(
    repo: Repo, name: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Yesterday's artifact is gone, so its page windows can't be built; the strict CostRow parse is
    what refuses the pasted text. The refusal never quotes the line (pydantic errors quote input)."""
    _expire_yesterdays_artifact(repo)
    _grow(repo, f"{YRUN}/cost.jsonl", YPAGE_COST_LINES[name])
    _grow(repo, f"{YRUN}/log.jsonl", jsonl({"stage": "publish"}))
    head, tip = repo.head(), repo.remote_tip()
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert rec.count("push") == 0
    out = capsys.readouterr()
    text = caplog.text + out.out + out.err
    assert f"datawriter: article text: {YRUN}/cost.jsonl: " in text
    assert_no_page_words(text)


@pytest.mark.parametrize("name", sorted(PAGE_COST_LINES))
def test_p8b_2_cost_salvage_page_text_in_a_crashed_runs_cost_line_is_refused(
    repo: Repo, name: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run that passed full_text (summaries in the work tree) and lost its artifact before the
    writer ran, with its own page text pasted into a cost line: nothing is committed."""
    (repo.artifacts / TODAY / "v1" / dw.FULL_TEXT_FILE).unlink()
    files = today_run_files()
    files[f"{RUN}/cost.jsonl"] = cost_jsonl() + PAGE_COST_LINES[name]
    repo.write_all(files)
    head, tip = repo.head(), repo.remote_tip()
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    _assert_nothing_committed(repo, head, tip)
    out = capsys.readouterr()
    assert_no_page_words(str(exc.value) + caplog.text + out.out + out.err)


# (d) the same rule for a run that never reached full_text


def _never_reached_full_text(shape: str) -> dict[str, bytes]:
    """`crashed-in-full-text`: select has stories, no artifact; `stopped-before-select`: fetch only."""
    if shape == "crashed-in-full-text":
        return crash_in_full_text_files()
    return {
        f"{FRUN}/state/fetch.json": fetch_json(),
        f"{FRUN}/log.jsonl": jsonl({"stage": "cluster", "error": "crashed"}),
        f"{FRUN}/cost.jsonl": cost_jsonl(cost_row("cluster", 0.0, 300)),
    }


SHAPES = ["crashed-in-full-text", "stopped-before-select"]


@pytest.mark.parametrize("shape", SHAPES)
def test_p8b_2_cost_salvage_before_full_text_valid_cost_rows_commit_with_the_run(repo: Repo, shape: str) -> None:
    files = _never_reached_full_text(shape)
    files[f"{FRUN}/cost.jsonl"] = cost_jsonl(cost_row("cluster", 0.001, 300), cost_row("score", 0.002, 400))
    repo.write_all(files)
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_OK
    for rel, data in files.items():
        assert repo.remote_blob(rel) == data, rel
    assert repo.status() == ""


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", sorted(INVALID_COST_LINES))
def test_p8b_2_cost_salvage_before_full_text_invalid_cost_row_is_refused_exit_4_nothing_committed(
    repo: Repo, shape: str, name: str
) -> None:
    files = _never_reached_full_text(shape)
    files[f"{FRUN}/cost.jsonl"] = files[f"{FRUN}/cost.jsonl"] + INVALID_COST_LINES[name]
    repo.write_all(files)
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", sorted(PAGE_COST_LINES))
def test_p8b_2_cost_salvage_before_full_text_page_text_in_a_cost_line_is_refused(
    repo: Repo, shape: str, name: str, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    files = _never_reached_full_text(shape)
    files[f"{FRUN}/cost.jsonl"] = PAGE_COST_LINES[name]
    repo.write_all(files)
    head, tip = repo.head(), repo.remote_tip()
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_ARTICLE_TEXT
    _assert_nothing_committed(repo, head, tip)
    out = capsys.readouterr()
    assert_no_page_words(caplog.text + out.out + out.err)


@pytest.mark.parametrize("shape", SHAPES)
def test_p8b_2_cost_salvage_before_full_text_rewritten_cost_is_refused_exit_3(repo: Repo, shape: str) -> None:
    """Committed first, then rewritten (valid rows, not a prefix): the change rule refuses it."""
    files = _never_reached_full_text(shape)
    repo.write_all(files)
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_OK
    repo.write(f"{FRUN}/cost.jsonl", cost_jsonl(cost_row("cluster", 0.0, 1)))
    head, tip = repo.head(), repo.remote_tip()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)


def test_p8b_2_unparseable_artifact_is_refused(repo: Repo) -> None:
    repo.write_artifact(TODAY, 1, b'{"bodies": [ not json')
    repo.write_all(today_run_files())
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_artifact_of_the_wrong_shape_is_refused(repo: Repo) -> None:
    repo.write_artifact(TODAY, 1, json.dumps({"stories": []}).encode())
    repo.write_all(today_run_files())
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_symlinked_artifact_is_refused(repo: Repo) -> None:
    real = repo.root / "elsewhere.json"
    real.write_bytes(full_text_json())
    art = repo.artifacts / TODAY / "v1" / dw.FULL_TEXT_FILE
    art.unlink()
    art.symlink_to(real)
    repo.write_all(today_run_files())
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_unparseable_fetch_state_is_refused(repo: Repo) -> None:
    files = today_run_files()
    files[f"{RUN}/state/fetch.json"] = b'{"items": [ broken'
    repo.write_all(files)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_unparseable_select_state_is_refused(repo: Repo) -> None:
    repo.write(f"{FRUN}/state/fetch.json", fetch_json())
    repo.write(f"{FRUN}/state/select.json", b"{not json")
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.root / "no-such-artifacts", MESSAGE, Recorder())


def test_p8b_2_non_utf8_file_is_refused(repo: Repo) -> None:
    files = today_run_files()
    files[f"{RUN}/summary.txt"] = b"Run summary \xff\xfe\n"
    repo.write_all(files)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_2_jsonl_with_a_bad_line_is_refused(repo: Repo) -> None:
    files = today_run_files()
    files[f"{RUN}/log.jsonl"] = b'{"stage": "fetch"}\n{"stage": broken}\n'
    repo.write_all(files)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


# --- page_windows: layers 2 and 3 inputs -----------------------------------------------------------


def _plain_checkout(tmp_path: Path) -> tuple[Path, Path]:
    checkout = tmp_path / "plain-data"
    artifacts = tmp_path / "plain-artifacts"
    checkout.mkdir()
    artifacts.mkdir()
    return checkout, artifacts


def _put(root: Path, rel: str, data: bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def _windows(words: Sequence[str], starts: range) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + dw.WINDOW_WORDS]) for i in starts}


ALL_STARTS = range(len(WORDS) - dw.WINDOW_WORDS + 1)  # 41 windows in a 60-word page
NON_RSS_STARTS = range(25 - dw.WINDOW_WORDS + 1, len(WORDS) - dw.WINDOW_WORDS + 1)  # 6..40


def test_p8b_2_page_windows_are_every_20_word_run_of_page_text_minus_rss_windows(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(artifacts, f"{TODAY}/v1/{dw.FULL_TEXT_FILE}", full_text_json())
    _put(checkout, f"{RUN}/state/fetch.json", fetch_json("Unrelated description."))
    _put(checkout, f"{RUN}/state/select.json", select_json(1))
    got = dw.page_windows(artifacts, [(TODAY, 1)], checkout)
    assert got == _windows(WORDS, NON_RSS_STARTS)


def test_p8b_2_rss_text_in_fetch_state_exempts_its_windows(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(artifacts, f"{TODAY}/v1/{dw.FULL_TEXT_FILE}", full_text_json(rss_source=False))
    _put(checkout, f"{RUN}/state/fetch.json", fetch_json(STANDFIRST))
    got = dw.page_windows(artifacts, [(TODAY, 1)], checkout)
    assert got == _windows(WORDS, NON_RSS_STARTS)


def test_p8b_2_without_rss_text_every_page_window_counts(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(artifacts, f"{TODAY}/v1/{dw.FULL_TEXT_FILE}", full_text_json(rss_source=False))
    _put(checkout, f"{RUN}/state/fetch.json", fetch_json("Unrelated description."))
    got = dw.page_windows(artifacts, [(TODAY, 1)], checkout)
    assert got == _windows(WORDS, ALL_STARTS)


def test_p8b_2_page_windows_cover_every_run_touched(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(artifacts, f"{TODAY}/v1/{dw.FULL_TEXT_FILE}", full_text_json(rss_source=False))
    _put(artifacts, f"{YESTERDAY}/v1/{dw.FULL_TEXT_FILE}", full_text_json(YWORDS, YSTANDFIRST, rss_source=False))
    got = dw.page_windows(artifacts, [(TODAY, 1), (YESTERDAY, 1)], checkout)
    assert got == _windows(WORDS, ALL_STARTS) | _windows(YWORDS, ALL_STARTS)


def test_p8b_2_page_windows_missing_artifact_never_reached_full_text_is_empty(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(checkout, f"{FRUN}/state/fetch.json", fetch_json())
    _put(checkout, f"{FRUN}/state/select.json", select_json(0))
    assert dw.page_windows(artifacts, [(FRESH, 1)], checkout) == set()


def test_p8b_2_page_windows_missing_artifact_after_select_with_stories_is_empty(tmp_path: Path) -> None:
    """Replaces the old `..._after_select_with_stories_raises`: no full_text.json means no page was
    fetched, so the run has no page windows; refusing its post-full_text files is layer 3's job."""
    checkout, artifacts = _plain_checkout(tmp_path)
    _put(checkout, f"{FRUN}/state/fetch.json", fetch_json())
    _put(checkout, f"{FRUN}/state/select.json", select_json(1))
    assert dw.page_windows(artifacts, [(FRESH, 1)], checkout) == set()


def test_p8b_2_page_windows_oversized_artifact_raises(tmp_path: Path) -> None:
    checkout, artifacts = _plain_checkout(tmp_path)
    p = _put(artifacts, f"{TODAY}/v1/{dw.FULL_TEXT_FILE}", b"")
    with p.open("wb") as f:
        f.truncate(dw.MAX_FILE_BYTES + 1)
    with pytest.raises(dw.ArticleTextFound):
        dw.page_windows(artifacts, [(TODAY, 1)], checkout)


# --- check_article_text: what is searched in one file -----------------------------------------------

WINDOWS = _windows(WORDS, NON_RSS_STARTS)


def test_p8b_2_check_text_finds_a_window_in_plain_text() -> None:
    with pytest.raises(dw.ArticleTextFound) as exc:
        dw.check_article_text(f"{RUN}/summary.txt", ("Intro. " + copied(30) + " Outro.").encode(), WINDOWS)
    assert f"{RUN}/summary.txt" in str(exc.value)
    assert_no_page_words(str(exc.value))


@pytest.mark.parametrize("sep", ["\n", "\t", "  \n\t ", " ", " ", "\r\n"])
def test_p8b_2_check_text_normalises_whitespace(sep: str) -> None:
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(f"{RUN}/summary.txt", copied(30, sep=sep).encode(), WINDOWS)


def test_p8b_2_check_text_is_verbatim_case_matters() -> None:
    dw.check_article_text(f"{RUN}/summary.txt", copied(30).upper().encode(), WINDOWS)


def test_p8b_2_check_text_is_verbatim_punctuation_matters() -> None:
    altered = " ".join(w.replace(",", "").replace("’", "'") for w in WORDS[30:50])
    dw.check_article_text(f"{RUN}/summary.txt", altered.encode(), WINDOWS)


def test_p8b_2_check_text_ignores_19_words_and_rss_windows() -> None:
    dw.check_article_text(f"{RUN}/summary.txt", (copied(30, n=19) + "\n" + STANDFIRST).encode(), WINDOWS)


def test_p8b_2_check_text_ignores_an_empty_window_set() -> None:
    dw.check_article_text(f"{RUN}/summary.txt", copied(30).encode(), set())


def test_p8b_2_check_text_json_escaped_value_is_decoded() -> None:
    data = json.dumps({"summary": copied(30, sep="\n")}, ensure_ascii=True).encode()
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(f"{RUN}/edition.json", data, WINDOWS)


def test_p8b_2_check_text_json_key_is_searched() -> None:
    data = json.dumps({copied(30): 1}, ensure_ascii=True).encode()
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(f"{RUN}/state/cluster.json", data, WINDOWS)


def test_p8b_2_check_text_nested_json_string_is_searched() -> None:
    data = json.dumps({"a": [{"b": [1, None, {"c": copied(33, sep="\t")}]}]}, ensure_ascii=True).encode()
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(f"editions/{TODAY}.v1.json", data, WINDOWS)


def test_p8b_2_check_text_jsonl_later_line_is_searched() -> None:
    data = (
        json.dumps({"stage": "fetch"}) + "\n\n" + json.dumps({"x": copied(36, sep="\n")}, ensure_ascii=True) + "\n"
    ).encode()
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(f"{RUN}/log.jsonl", data, WINDOWS)


def test_p8b_2_check_text_clean_json_and_jsonl_pass() -> None:
    dw.check_article_text(f"{RUN}/edition.json", edition_json(TODAY, TODAY_SUMMARY), WINDOWS)
    dw.check_article_text(f"{RUN}/log.jsonl", jsonl({"a": 1}, {"b": TODAY_SUMMARY}) + b"\n", WINDOWS)


@pytest.mark.parametrize(
    ("path", "data"),
    [
        (f"{RUN}/summary.txt", b"bad \xff bytes"),
        (f"{RUN}/edition.json", b'{"a": '),
        (f"{RUN}/log.jsonl", b'{"a": 1}\nnot json\n'),
    ],
)
def test_p8b_2_check_text_unreadable_file_fails_closed(path: str, data: bytes) -> None:
    with pytest.raises(dw.ArticleTextFound):
        dw.check_article_text(path, data, WINDOWS)


# ==================================================================================================
# Contract: layer 1, the path allowlist


ALLOWED_PATHS = [
    f"editions/{TODAY}.v1.json",
    f"editions/{TODAY}.v12.json",
    "runs/feed-health.json",
    f"{RUN}/state/fetch.json",
    f"{RUN}/state/cluster.json",
    f"{RUN}/state/select.json",
    f"{RUN}/score.jsonl",
    f"{RUN}/summary.jsonl",
    f"{RUN}/log.jsonl",
    f"{RUN}/cost.jsonl",
    f"{RUN}/edition.json",
    f"{RUN}/summary.txt",
    "runs/2024-02-29/v3/log.jsonl",
]

REFUSED_PATHS = [
    ".gitignore",
    "README.md",
    "notes.txt",
    f"editions/{TODAY}.json",
    f"editions/{TODAY}.v0.json",
    f"editions/{TODAY}.v01.json",
    f"editions/{TODAY}.V1.json",
    f"editions/{TODAY}.v1.jsonx",
    f"editions/{TODAY}.v1.json.tmp",
    "editions/2026-13-01.v1.json",
    "editions/2026-02-30.v1.json",
    "editions/2025-02-29.v1.json",
    "editions/26-12-11.v1.json",
    f"xeditions/{TODAY}.v1.json",
    f"old/editions/{TODAY}.v1.json",
    "runs/feed-health.json.bak",
    "runs/feed-health.jsonl",
    "Runs/feed-health.json",
    f"runs/{TODAY}/v0/log.jsonl",
    f"runs/{TODAY}/v01/log.jsonl",
    f"runs/{TODAY}/1/log.jsonl",
    "runs/2026-02-30/v1/log.jsonl",
    f"{RUN}/state/score.json",
    f"{RUN}/state/summarise.json",
    f"{RUN}/state/fetch.jsonl",
    f"{RUN}/notes.txt",
    f"{RUN}/summary.txt.bak",
    f"{RUN}/log.json",
    f"{RUN}/extra/log.jsonl",
    f"runs/{TODAY}/log.jsonl",
    f"runs/{TODAY}/v1/state/fetch.json/x",
]

ARTIFACT_PATHS = [
    f"artifacts/{TODAY}/v1/{dw.FULL_TEXT_FILE}",
    f"artifacts/{TODAY}/v1/notes.json",
    f"{RUN}/{dw.FULL_TEXT_FILE}",
    f"{RUN}/state/{dw.FULL_TEXT_FILE}",
    dw.FULL_TEXT_FILE,
    f"editions/{dw.FULL_TEXT_FILE}",
]


# Every date and version in an allowed path is ASCII 0-9 only (reviewer, PR 107): `\\d` also matches
# other Unicode digits, and `int()` reads them, so `v1\u0660` would be checked as a v10 run that has no
# artifact. Arabic-Indic (U+0660..), extended Arabic-Indic (U+06F0..), Devanagari (U+0966..),
# Bengali (U+09E6..) and fullwidth (U+FF10..) digits, in dates and in versions.
_DIGIT_KINDS = {
    "arabic-indic": 0x0660,
    "extended-arabic-indic": 0x06F0,
    "devanagari": 0x0966,
    "bengali": 0x09E6,
    "fullwidth": 0xFF10,
}


def _uni(text: str, zero: int) -> str:
    """`text` with every ASCII digit replaced by the same digit of another script."""
    return "".join(chr(zero + int(c)) if c.isascii() and c.isdigit() else c for c in text)


def _last_digit(text: str, zero: int) -> str:
    """`text` with only its last ASCII digit replaced, so the rest still looks like a valid path."""
    i = max(k for k, c in enumerate(text) if c.isascii() and c.isdigit())
    return text[:i] + chr(zero + int(text[i])) + text[i + 1 :]


def _non_ascii_digit_paths() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for kind, zero in _DIGIT_KINDS.items():
        out += [
            (f"{kind}-version-appended", f"runs/{YESTERDAY}/v1{chr(zero)}/summary.jsonl"),
            (f"{kind}-version-whole", f"runs/{TODAY}/v{_uni('2', zero)}/log.jsonl"),
            (f"{kind}-version-first", f"runs/{TODAY}/v{_uni('1', zero)}0/cost.jsonl"),
            (f"{kind}-edition-version", f"editions/{TODAY}.v{_uni('1', zero)}.json"),
            (f"{kind}-edition-version-appended", f"editions/{TODAY}.v1{chr(zero)}.json"),
            (f"{kind}-date-last-digit", f"{_last_digit(f'runs/{TODAY}', zero)}/v1/state/fetch.json"),
            (f"{kind}-date-whole", f"runs/{_uni(TODAY, zero)}/v1/summary.txt"),
            (f"{kind}-date-year", f"runs/{_uni('2026', zero)}-12-11/v1/edition.json"),
            (f"{kind}-edition-date", f"editions/{_uni(TODAY, zero)}.v1.json"),
            (f"{kind}-edition-date-month", f"editions/2026-{_uni('12', zero)}-11.v1.json"),
        ]
    return out


NON_ASCII_DIGIT_PATHS = _non_ascii_digit_paths()
_NON_ASCII_IDS = [k for k, _ in NON_ASCII_DIGIT_PATHS]


def test_p8b_contract_layer1_non_ascii_digit_fixtures_are_what_they_claim() -> None:
    for _, rel in NON_ASCII_DIGIT_PATHS:
        digits = [c for c in rel if c.isdigit() and not c.isascii()]
        assert digits, rel


@pytest.mark.parametrize("rel", [r for _, r in NON_ASCII_DIGIT_PATHS], ids=_NON_ASCII_IDS)
def test_p8b_contract_layer1_refuses_non_ascii_digits_in_dates_and_versions(tmp_path: Path, rel: str) -> None:
    _put(tmp_path, rel, b"{}\n")
    kinds: tuple[dw.ChangeKind, ...] = ("new", "modified", "deleted")
    for kind in kinds:
        with pytest.raises(dw.RefusedChange) as exc:
            dw.check_path(tmp_path, dw.Change(rel, kind))
        assert rel in str(exc.value)


@pytest.mark.parametrize("rel", [r for _, r in NON_ASCII_DIGIT_PATHS], ids=_NON_ASCII_IDS)
def test_p8b_contract_non_ascii_digit_path_in_the_checkout_exits_3(repo: Repo, rel: str) -> None:
    """The reviewer's case and its kin: page text in a file whose path has a non-ASCII digit is
    refused at layer 1 (exit 3), never checked against some other run and pushed."""
    data = jsonl({"story_id": "s1", "summary": copied(30)}) if rel.endswith(".jsonl") else b"{}\n"
    repo.write(rel, data)
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status
    assert rec.count("commit") == 0 and rec.count("push") == 0


def test_p8b_contract_reviewer_case_arabic_indic_zero_in_version_exits_3(repo: Repo) -> None:
    rel = f"runs/{YESTERDAY}/v1\u0660/summary.jsonl"
    repo.write(rel, jsonl({"story_id": "s1", "summary": " ".join(YWORDS[30:55])}))
    head, tip = repo.head(), repo.remote_tip()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)
    assert rel not in repo.remote_files()


@pytest.mark.parametrize("rel", ALLOWED_PATHS)
def test_p8b_contract_layer1_allows_exactly_the_listed_paths(tmp_path: Path, rel: str) -> None:
    _put(tmp_path, rel, b"{}\n")
    dw.check_path(tmp_path, dw.Change(rel, "new"))
    dw.check_path(tmp_path, dw.Change(rel, "modified"))


@pytest.mark.parametrize("rel", REFUSED_PATHS)
def test_p8b_contract_layer1_refuses_any_other_path(tmp_path: Path, rel: str) -> None:
    _put(tmp_path, rel, b"{}\n")
    with pytest.raises(dw.RefusedChange) as exc:
        dw.check_path(tmp_path, dw.Change(rel, "new"))
    assert rel in str(exc.value)


@pytest.mark.parametrize("rel", ARTIFACT_PATHS)
def test_p8b_contract_layer1_refuses_artifacts_and_full_text_with_their_own_reason(tmp_path: Path, rel: str) -> None:
    _put(tmp_path, rel, b"{}\n")
    with pytest.raises(dw.RefusedChange) as exc:
        dw.check_path(tmp_path, dw.Change(rel, "new"))
    assert "article-text artifact" in str(exc.value)


def test_p8b_contract_layer1_deleted_path_checked_against_allowlist_only(tmp_path: Path) -> None:
    dw.check_path(tmp_path, dw.Change(f"editions/{YESTERDAY}.v1.json", "deleted"))
    with pytest.raises(dw.RefusedChange):
        dw.check_path(tmp_path, dw.Change("notes.txt", "deleted"))


def test_p8b_contract_layer1_refuses_a_symlinked_file(tmp_path: Path) -> None:
    target = tmp_path / "outside.json"
    target.write_text("{}")
    link = tmp_path / "runs" / "feed-health.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    with pytest.raises(dw.RefusedChange):
        dw.check_path(tmp_path, dw.Change("runs/feed-health.json", "new"))


def test_p8b_contract_layer1_refuses_a_path_through_a_symlinked_folder(tmp_path: Path) -> None:
    real = tmp_path / "real-run"
    (real / "v1").mkdir(parents=True)
    (real / "v1" / "log.jsonl").write_text("{}\n")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / TODAY).symlink_to(real, target_is_directory=True)
    with pytest.raises(dw.RefusedChange):
        dw.check_path(tmp_path, dw.Change(f"{RUN}/log.jsonl", "new"))


def test_p8b_contract_layer1_refuses_a_non_regular_file(tmp_path: Path) -> None:
    p = tmp_path / RUN / "log.jsonl"
    p.parent.mkdir(parents=True)
    os.mkfifo(p)
    with pytest.raises(dw.RefusedChange):
        dw.check_path(tmp_path, dw.Change(f"{RUN}/log.jsonl", "new"))


def test_p8b_contract_layer1_size_cap(tmp_path: Path) -> None:
    at_cap = _put(tmp_path, f"{RUN}/log.jsonl", b"")
    with at_cap.open("wb") as f:
        f.truncate(dw.MAX_FILE_BYTES)
    dw.check_path(tmp_path, dw.Change(f"{RUN}/log.jsonl", "new"))
    over = _put(tmp_path, f"{RUN}/cost.jsonl", b"")
    with over.open("wb") as f:
        f.truncate(dw.MAX_FILE_BYTES + 1)
    with pytest.raises(dw.RefusedChange):
        dw.check_path(tmp_path, dw.Change(f"{RUN}/cost.jsonl", "new"))


@pytest.mark.parametrize(
    "rel", [f"artifacts/{TODAY}/v1/{dw.FULL_TEXT_FILE}", f"{RUN}/{dw.FULL_TEXT_FILE}", "notes.txt", ".gitignore"]
)
def test_p8b_contract_disallowed_path_in_the_checkout_exits_3(repo: Repo, rel: str) -> None:
    repo.write_all(today_run_files())
    repo.write(rel, full_text_json() if rel.endswith(".json") else b"x\n")
    head, tip, status = repo.head(), repo.remote_tip(), repo.status()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
    _assert_nothing_committed(repo, head, tip)
    assert repo.status() == status


def test_p8b_contract_symlink_in_the_checkout_exits_3(repo: Repo) -> None:
    files = today_run_files()
    del files[f"{RUN}/summary.txt"]
    repo.write_all(files)
    outside = repo.root / "outside.txt"
    outside.write_text("Run summary.\n")
    (repo.checkout / RUN / "summary.txt").symlink_to(outside)
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    _assert_nothing_committed(repo, head, tip)


def test_p8b_contract_oversized_file_in_the_checkout_exits_3(repo: Repo) -> None:
    repo.write_all(today_run_files())
    big = repo.checkout / RUN / "log.jsonl"
    with big.open("wb") as f:
        f.truncate(dw.MAX_FILE_BYTES + 1)
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    _assert_nothing_committed(repo, head, tip)


def test_p8b_contract_first_refusal_in_path_order_is_named(repo: Repo) -> None:
    repo.write("zzz.txt", b"z\n")
    repo.write("aaa.txt", b"a\n")
    with pytest.raises(dw.RefusedChange) as exc:
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert "aaa.txt" in str(exc.value)
    assert "zzz.txt" not in str(exc.value)


# ==================================================================================================
# Contract: change rules that hold under any option (new-only files, deletions)


@pytest.mark.parametrize(
    "rel",
    [f"editions/{TODAY}.v1.json", f"{RUN}/state/fetch.json", f"{RUN}/state/cluster.json", f"{RUN}/state/select.json"],
)
def test_p8b_contract_new_only_files_new_is_fine_modified_is_refused(rel: str) -> None:
    dw.check_change(dw.Change(rel, "new"), None, b"{}")
    with pytest.raises(dw.RefusedChange):
        dw.check_change(dw.Change(rel, "modified"), b"{}", b'{"a": 1}')
    with pytest.raises(dw.RefusedChange):
        dw.check_change(dw.Change(rel, "modified"), b"{}", b"{}\n")  # even a grown one


@pytest.mark.parametrize("rel", [*ALLOWED_PATHS])
def test_p8b_contract_every_deletion_is_refused(rel: str) -> None:
    with pytest.raises(dw.RefusedChange):
        dw.check_change(dw.Change(rel, "deleted"), b"{}\n", None)


@pytest.mark.parametrize("rel", ALLOWED_PATHS)
def test_p8b_contract_any_allowed_new_file_passes_the_change_rules(rel: str) -> None:
    dw.check_change(dw.Change(rel, "new"), None, b'{"a": 1}\n')


# ==================================================================================================
# Option A (pending the owner's card): grow-only .jsonl and the three replaceable files.
# If he picks strict add-only, this class is what changes.


class TestOptionA:
    GROW = [f"{RUN}/score.jsonl", f"{RUN}/summary.jsonl", f"{RUN}/log.jsonl", f"{RUN}/cost.jsonl"]
    REPLACE = ["runs/feed-health.json", f"{RUN}/summary.txt", f"{RUN}/edition.json"]

    @pytest.mark.parametrize("rel", GROW)
    def test_p8b_option_a_jsonl_may_grow_by_prefix(self, rel: str) -> None:
        dw.check_change(dw.Change(rel, "modified"), b'{"a": 1}\n', b'{"a": 1}\n{"b": 2}\n')

    @pytest.mark.parametrize("rel", GROW)
    @pytest.mark.parametrize(
        ("committed", "new"),
        [
            (b'{"a": 1}\n', b'{"a": 1}\n'[:-1]),  # shrunk
            (b'{"a": 1}\n{"b": 2}\n', b'{"a": 1}\n'),  # line dropped
            (b'{"a": 1}\n', b'{"a": 2}\n{"b": 2}\n'),  # earlier line changed, then grown
            (b'{"a": 1}\n', b'{"z": 0}\n{"a": 1}\n'),  # prepended
            (b'{"a": 1}\n', b'{"a": 1}\n'),  # same bytes are not growth
        ],
    )
    def test_p8b_option_a_jsonl_other_modification_is_refused(self, rel: str, committed: bytes, new: bytes) -> None:
        with pytest.raises(dw.RefusedChange) as exc:
            dw.check_change(dw.Change(rel, "modified"), committed, new)
        assert "not append-only" in str(exc.value)

    @pytest.mark.parametrize("rel", REPLACE)
    def test_p8b_option_a_replaceable_files_may_be_replaced(self, rel: str) -> None:
        dw.check_change(dw.Change(rel, "modified"), b'{"old": true, "long": "xxxxxxxx"}', b"{}")

    @pytest.mark.parametrize("rel", REPLACE)
    def test_p8b_option_a_replaceable_files_still_may_not_be_deleted(self, rel: str) -> None:
        with pytest.raises(dw.RefusedChange):
            dw.check_change(dw.Change(rel, "deleted"), b"{}", None)

    def test_p8b_option_a_resumed_run_appends_to_committed_jsonl_and_pushes(self, repo: Repo) -> None:
        rel = f"{YRUN}/log.jsonl"
        old = (repo.checkout / rel).read_bytes()
        grown = old + jsonl({"stage": "summarise", "resumed": True})
        repo.write(rel, grown)
        rec = Recorder()
        result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
        assert result.paths == (rel,)
        assert repo.remote_blob(rel) == grown
        _assert_never_forced(rec)
        _assert_fast_forward_only(repo)

    def test_p8b_option_a_rewritten_jsonl_is_refused_exit_3(self, repo: Repo) -> None:
        repo.write(f"{YRUN}/log.jsonl", jsonl({"stage": "rewritten"}))
        head, tip = repo.head(), repo.remote_tip()
        assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
        _assert_nothing_committed(repo, head, tip)

    def test_p8b_option_a_feed_health_replaced_alone_needs_no_artifact(self, repo: Repo) -> None:
        new = json.dumps({SOURCE_NAME: 1, RSS_NAME: 0}).encode()
        repo.write("runs/feed-health.json", new)
        result = dw.commit_and_push(repo.checkout, repo.root / "no-such-artifacts", MESSAGE, Recorder())
        assert result.paths == ("runs/feed-health.json",)
        assert repo.remote_blob("runs/feed-health.json") == new

    def test_p8b_option_a_retry_replaces_summary_and_edition_of_its_run(self, repo: Repo) -> None:
        repo.write(f"{YRUN}/summary.txt", b"Run 2026-12-10 v1: retried, 1 story published.\n")
        repo.write(f"{YRUN}/edition.json", edition_json(YESTERDAY, "Retried summary."))
        result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
        assert result.paths == (f"{YRUN}/edition.json", f"{YRUN}/summary.txt")
        assert result.sha == repo.remote_tip()

    def test_p8b_option_a_grown_jsonl_is_checked_whole_for_article_text(self, repo: Repo) -> None:
        rel = f"{YRUN}/log.jsonl"
        old = (repo.checkout / rel).read_bytes()
        repo.write(rel, old + jsonl({"sample": " ".join(YWORDS[30:50])}))
        with pytest.raises(dw.ArticleTextFound):
            dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


# ==================================================================================================
# Contract: preconditions


def test_p8b_contract_checkout_must_be_the_top_level(repo: Repo) -> None:
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout / "runs", repo.artifacts, MESSAGE, Recorder())
    assert repo.staged() == ""


def test_p8b_contract_checkout_not_a_repo_is_usage(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(plain, tmp_path / "artifacts", MESSAGE, Recorder())


def test_p8b_contract_other_branch_is_usage(repo: Repo) -> None:
    git(repo.checkout, "checkout", "-q", "-b", "data-old")
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert repo.staged() == ""


def test_p8b_contract_detached_head_is_usage(repo: Repo) -> None:
    git(repo.checkout, "checkout", "-q", "--detach")
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_contract_branch_is_checked_before_the_index(repo: Repo) -> None:
    git(repo.checkout, "checkout", "-q", "-b", "main")
    repo.write("notes.txt", b"x\n")
    git(repo.checkout, "add", "notes.txt")
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())


def test_p8b_contract_anything_already_staged_is_refused_and_left_staged(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    git(repo.checkout, "add", "--", f"{RUN}/summary.txt")
    head, tip, staged = repo.head(), repo.remote_tip(), repo.staged()
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert repo.head() == head and repo.remote_tip() == tip
    assert repo.staged() == staged


def test_p8b_contract_unpushed_local_commit_is_refused(repo: Repo) -> None:
    repo.write(f"{FRUN}/log.jsonl", jsonl({"stage": "fetch"}))
    git(repo.checkout, "add", "--", f"{FRUN}/log.jsonl")
    git(repo.checkout, "commit", "-q", "-m", "local only")
    repo.write_all(today_run_files())
    head, tip = repo.head(), repo.remote_tip()
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    _assert_nothing_committed(repo, head, tip)


def test_p8b_contract_checkout_behind_the_remote_is_fine(repo: Repo) -> None:
    competitor = repo.compete(f"runs/{TODAY}/v2/log.jsonl", jsonl({"other": 1}))
    files = today_run_files()
    repo.write_all(files)
    rec = Recorder()
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert result.sha == repo.remote_tip()
    assert git(repo.origin, "merge-base", "--is-ancestor", competitor, result.sha) == ""
    assert set(files) <= repo.remote_files()
    _assert_never_forced(rec)
    _assert_fast_forward_only(repo)


def test_p8b_contract_failed_first_fetch_is_push_failed_and_stages_nothing(repo: Repo) -> None:
    repo.write_all(today_run_files())
    git(repo.checkout, "remote", "set-url", "origin", str(repo.root / "missing.git"))
    head = repo.head()
    rec = Recorder()
    with pytest.raises(dw.PushFailed):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert repo.head() == head and repo.staged() == ""
    assert rec.count("push") == 0 and rec.count("add") == 0


@pytest.mark.parametrize("message", ["", "   ", "\n\t\n"])
def test_p8b_contract_empty_message_is_usage(repo: Repo, message: str) -> None:
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, repo.artifacts, message, Recorder())
    assert repo.staged() == ""


def test_p8b_contract_artifacts_that_is_a_file_is_usage(repo: Repo) -> None:
    f = repo.root / "artifacts-file"
    f.write_text("x")
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, f, MESSAGE, Recorder())


def test_p8b_contract_artifacts_inside_the_checkout_is_usage(repo: Repo) -> None:
    inside = repo.checkout / "artifacts"
    (inside / TODAY / "v1").mkdir(parents=True)
    (inside / TODAY / "v1" / dw.FULL_TEXT_FILE).write_bytes(full_text_json())
    repo.write_all(today_run_files())
    with pytest.raises(dw.UsageError):
        dw.commit_and_push(repo.checkout, inside, MESSAGE, Recorder())
    assert repo.staged() == ""


# ==================================================================================================
# Contract: porcelain classification


def test_p8b_contract_classify_nothing_is_empty(repo: Repo) -> None:
    assert dw.classify(repo.checkout, dw.subprocess_runner) == []


def test_p8b_contract_classify_new_modified_deleted_sorted_and_file_by_file(repo: Repo) -> None:
    files = today_run_files()
    repo.write_all(files)
    repo.write("runs/feed-health.json", b"{}")
    (repo.checkout / f"{YRUN}/summary.txt").unlink()
    got = dw.classify(repo.checkout, dw.subprocess_runner)
    expected = [dw.Change(p, "new") for p in files]
    expected += [dw.Change("runs/feed-health.json", "modified"), dw.Change(f"{YRUN}/summary.txt", "deleted")]
    assert got == sorted(expected, key=lambda c: c.path)


def test_p8b_contract_classify_keeps_odd_names_unquoted(repo: Repo) -> None:
    repo.write("runs/odd name.txt", b"x")
    repo.write("runs/café.txt", b"x")
    repo.write('runs/quo"te.txt', b"x")
    got = dw.classify(repo.checkout, dw.subprocess_runner)
    assert {c.path for c in got} == {"runs/odd name.txt", "runs/café.txt", 'runs/quo"te.txt'}
    assert all(c.kind == "new" for c in got)


def test_p8b_contract_classify_refuses_a_staged_entry(repo: Repo) -> None:
    repo.write(f"{RUN}/log.jsonl", b"{}\n")
    git(repo.checkout, "add", "--", f"{RUN}/log.jsonl")
    with pytest.raises(dw.RefusedChange):
        dw.classify(repo.checkout, dw.subprocess_runner)


def test_p8b_contract_classify_refuses_a_type_change(repo: Repo) -> None:
    rel = "runs/feed-health.json"
    target = repo.root / "outside.json"
    target.write_text("{}")
    (repo.checkout / rel).unlink()
    (repo.checkout / rel).symlink_to(target)
    with pytest.raises(dw.RefusedChange):
        dw.classify(repo.checkout, dw.subprocess_runner)


def _canned_status(output: bytes) -> dw.GitRunner:
    rec = Recorder(
        lambda _r, args, _c, _s: dw.GitResult(0, output, b"") if subcommand(args) == "status" else None
    )
    return rec


@pytest.mark.parametrize("code", [b"UU", b"AA", b"DD", b"AU", b"UD", b" T", b"T ", b"M ", b"A ", b"MM", b"R "])
def test_p8b_contract_classify_refuses_unmerged_typechanged_and_staged_codes(repo: Repo, code: bytes) -> None:
    with pytest.raises(dw.RefusedChange):
        dw.classify(repo.checkout, _canned_status(code + b" runs/feed-health.json\0"))


def test_p8b_contract_classify_parses_z_output(repo: Repo) -> None:
    out = b"?? runs/b c.txt\0 M runs/feed-health.json\0 D editions/2026-12-10.v1.json\0?? runs/a\nb.txt\0"
    got = dw.classify(repo.checkout, _canned_status(out))
    assert got == [
        dw.Change("editions/2026-12-10.v1.json", "deleted"),
        dw.Change("runs/a\nb.txt", "new"),
        dw.Change("runs/b c.txt", "new"),
        dw.Change("runs/feed-health.json", "modified"),
    ]


def test_p8b_contract_classify_asks_git_for_the_documented_status(repo: Repo) -> None:
    rec = Recorder()
    dw.classify(repo.checkout, rec)
    statuses = rec.of("status")
    assert statuses
    args = statuses[-1]
    for flag in ("--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"):
        assert flag in args, args


# ==================================================================================================
# Contract: staged blobs equal the checked bytes


def test_p8b_contract_file_changed_between_check_and_add_is_refused_and_unstaged(repo: Repo) -> None:
    repo.write_all(today_run_files())
    head, tip = repo.head(), repo.remote_tip()

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "add" and rec.count("add") == 1:
            repo.write(f"{RUN}/summary.txt", (copied(30) + "\n").encode())  # swapped in after the check
        return None

    rec = Recorder(hook)
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    _assert_nothing_committed(repo, head, tip)
    assert rec.count("commit") == 0 and rec.count("push") == 0
    assert any(subcommand(a) == "reset" for a, _, _ in rec.calls)


def test_p8b_contract_extra_path_staged_under_the_writer_is_refused(repo: Repo) -> None:
    repo.write_all(today_run_files())
    head, tip = repo.head(), repo.remote_tip()

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "add" and rec.count("add") == 1:
            repo.write("notes.txt", b"slipped in\n")
            git(repo.checkout, "add", "--", "notes.txt")
        return None

    rec = Recorder(hook)
    with pytest.raises(dw.RefusedChange):
        dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    assert repo.head() == head and repo.remote_tip() == tip
    assert rec.count("commit") == 0


# ==================================================================================================
# Contract: rebase conflict, and the re-check after a rebase


def test_p8b_contract_rebase_conflict_is_refused_exit_3_and_aborted(repo: Repo) -> None:
    repo.write_all(today_run_files())
    competitor: list[str] = []

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "push" and rec.count("push") == 1:
            competitor.append(repo.compete(f"{RUN}/summary.txt", b"Another run wrote this summary.\n"))
        return None

    rec = Recorder(hook)
    assert run_main(repo.main_argv(), rec) == dw.EXIT_REFUSED
    assert rec.count("push") == 1
    assert repo.remote_tip() == competitor[0]
    assert any(subcommand(a) == "rebase" and "--abort" in a for a, _, _ in rec.calls)
    gitdir = repo.checkout / ".git"
    assert not (gitdir / "rebase-merge").exists() and not (gitdir / "rebase-apply").exists()
    _assert_fast_forward_only(repo)


def test_p8b_contract_rebased_commit_failing_the_recheck_is_not_pushed(repo: Repo) -> None:
    """Our commit holds only a crashed run's log (no artifact needed). Meanwhile another run commits
    that run's select.json with stories. After the rebase the run has reached full_text and has no
    artifact, so layer 3 refuses the re-check."""
    repo.write(f"{FRUN}/log.jsonl", jsonl({"stage": "fetch", "error": "crashed"}))
    competitor: list[str] = []

    def hook(rec: Recorder, args: tuple[str, ...], cwd: Path, stdin: bytes | None) -> dw.GitResult | None:
        if subcommand(args) == "push" and rec.count("push") == 1:
            competitor.append(repo.compete(f"{FRUN}/state/select.json", select_json(1)))
        return None

    rec = Recorder(hook)
    with pytest.raises(dw.ArticleTextFound):
        dw.commit_and_push(repo.checkout, repo.root / "no-such-artifacts", MESSAGE, rec)
    assert rec.count("push") == 1
    assert repo.remote_tip() == competitor[0]


# ==================================================================================================
# Contract: the message on stdin, hooks, identity


def test_p8b_contract_message_is_passed_on_stdin_never_on_the_command_line(repo: Repo) -> None:
    repo.write_all(today_run_files())
    rec = Recorder()
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, rec)
    commits = [(a, s) for a, _, s in rec.calls if subcommand(a) == "commit"]
    assert len(commits) == 1
    args, stdin = commits[0]
    assert "-F" in args and args[args.index("-F") + 1] == "-"
    assert stdin is not None and MESSAGE.strip() in stdin.decode()
    for a, _, _ in rec.calls:
        assert not any("not-a-shell" in x or "Second line" in x for x in a), a
    assert "--amend" not in args and "--no-verify" not in args and "-n" not in args
    assert git(repo.origin, "log", "-1", "--format=%B", str(result.sha)).strip() == MESSAGE.strip()


def test_p8b_contract_hooks_are_not_skipped(repo: Repo) -> None:
    marker = repo.root / "hook-ran"
    hook = repo.checkout / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker}'\n")
    hook.chmod(0o755)
    repo.write_all(today_run_files())
    dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    assert marker.exists()


def test_p8b_contract_commit_uses_the_configured_identity(repo: Repo) -> None:
    git(repo.checkout, "config", "user.name", "Daily Job")
    git(repo.checkout, "config", "user.email", "daily@example.test")
    repo.write_all(today_run_files())
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, Recorder())
    who = git(repo.origin, "log", "-1", "--format=%an <%ae>|%cn <%ce>", str(result.sha)).strip()
    assert who == "Daily Job <daily@example.test>|Daily Job <daily@example.test>"


def test_p8b_contract_every_git_call_goes_through_the_runner(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write_all(today_run_files())
    real_run = subprocess.run

    def no_direct_run(*a: object, **kw: object) -> object:
        raise AssertionError("the writer ran a subprocess itself")

    def runner(args: Sequence[str], cwd: Path, stdin: bytes | None = None) -> dw.GitResult:
        done = real_run(["git", *args], cwd=cwd, input=stdin, capture_output=True, check=False)
        return dw.GitResult(done.returncode, done.stdout, done.stderr)

    monkeypatch.setattr(subprocess, "run", no_direct_run)
    result = dw.commit_and_push(repo.checkout, repo.artifacts, MESSAGE, runner)
    monkeypatch.undo()
    assert result.sha == repo.remote_tip()


# ==================================================================================================
# Contract: subprocess_runner


def test_p8b_contract_subprocess_runner_runs_git_in_cwd(repo: Repo) -> None:
    r = dw.subprocess_runner(["rev-parse", "--show-toplevel"], repo.checkout)
    assert r.returncode == 0
    assert Path(r.stdout.decode().strip()).resolve() == repo.checkout.resolve()


def test_p8b_contract_subprocess_runner_feeds_stdin(repo: Repo) -> None:
    data = b"synthetic blob\n"
    r = dw.subprocess_runner(["hash-object", "--stdin"], repo.checkout, data)
    assert r.returncode == 0
    assert r.stdout.decode().strip() == git(repo.checkout, "hash-object", "--stdin", stdin=data).strip()


def test_p8b_contract_subprocess_runner_never_raises_on_failure(repo: Repo) -> None:
    r = dw.subprocess_runner(["cat-file", "blob", "HEAD:no-such-file"], repo.checkout)
    assert r.returncode != 0
    assert r.stderr


def test_p8b_contract_subprocess_runner_sets_git_terminal_prompt_0(repo: Repo) -> None:
    r = dw.subprocess_runner(["-c", "alias.showprompt=!printenv GIT_TERMINAL_PROMPT", "showprompt"], repo.checkout)
    assert r.returncode == 0
    assert r.stdout.decode().strip() == "0"


# ==================================================================================================
# Contract: CLI, exit codes and console lines


def test_p8b_contract_parser_takes_the_three_required_options(tmp_path: Path) -> None:
    ns = dw.parser().parse_args(["--data", "d", "--artifacts", "a", "--message", "m"])
    assert str(ns.data) == "d" and str(ns.artifacts) == "a" and ns.message == "m"


@pytest.mark.parametrize("drop", ["--data", "--artifacts", "--message"])
def test_p8b_contract_parser_requires_each_option(drop: str) -> None:
    argv = {"--data": "d", "--artifacts": "a", "--message": "m"}
    del argv[drop]
    with pytest.raises(SystemExit) as exc:
        dw.parser().parse_args([x for kv in argv.items() for x in kv])
    assert exc.value.code == 2


def test_p8b_contract_cli_exit_0_pushed_with_its_line(repo: Repo, caplog: pytest.LogCaptureFixture) -> None:
    files = today_run_files()
    repo.write_all(files)
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_OK
    tip = repo.remote_tip()
    m = re.search(r"datawriter: pushed ([0-9a-f]{7,40}) \((\d+) files, (\d+) pushes\)", caplog.text)
    assert m, caplog.text
    assert tip.startswith(m.group(1))
    assert int(m.group(2)) == len(files) and int(m.group(3)) == 1


def test_p8b_contract_cli_exit_0_nothing_to_commit(repo: Repo, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    rec = Recorder()
    assert run_main(repo.main_argv(), rec) == dw.EXIT_OK
    assert "datawriter: nothing to commit" in caplog.text
    assert rec.count("push") == 0


def test_p8b_contract_cli_exit_2_on_missing_arguments(repo: Repo) -> None:
    assert run_main(["--data", str(repo.checkout)], Recorder()) == dw.EXIT_USAGE


def test_p8b_contract_cli_exit_2_on_usage_error(repo: Repo) -> None:
    git(repo.checkout, "checkout", "-q", "-b", "main")
    repo.write_all(today_run_files())
    status = repo.status()
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_USAGE
    assert run_main(repo.main_argv(message="  "), Recorder()) == dw.EXIT_USAGE
    assert repo.status() == status


def test_p8b_contract_cli_exit_3_with_refused_line(repo: Repo, caplog: pytest.LogCaptureFixture) -> None:
    repo.write("notes.txt", b"x\n")
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_REFUSED
    assert "datawriter: refused: notes.txt: " in caplog.text


def test_p8b_contract_cli_exit_5_with_push_failed_line(repo: Repo, caplog: pytest.LogCaptureFixture) -> None:
    repo.write_all(today_run_files())
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder(fail_pushes())) == dw.EXIT_PUSH_FAILED
    line = next((ln for ln in caplog.text.splitlines() if "datawriter: push failed after 4 pushes: " in ln), "")
    assert "synthetic push rejection" in line, caplog.text


def test_p8b_contract_cli_exit_1_on_anything_else(repo: Repo) -> None:
    def broken(args: Sequence[str], cwd: Path, stdin: bytes | None = None) -> dw.GitResult:
        raise RuntimeError("synthetic runner fault")

    repo.write_all(today_run_files())
    assert run_main(repo.main_argv(), broken) == dw.EXIT_ERROR


def test_p8b_contract_console_never_prints_file_contents(
    repo: Repo, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.write_all(today_run_files())
    caplog.set_level(logging.DEBUG, logger="pipeline.datawriter")
    assert run_main(repo.main_argv(), Recorder()) == dw.EXIT_OK
    out = capsys.readouterr()
    assert_no_page_words(caplog.text + out.out + out.err)
