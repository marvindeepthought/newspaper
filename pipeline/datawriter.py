"""Commit a run's output to the orphan `data` branch and push it, never forced, never article text
(issue P8b; TDD section 2 "data branch" rules, section 6 "Where jobs run", "Why a `data` branch",
"Resume rules", "Reruns", section 10 "GitHub (checkout, commit)"; docs/decisions.md "the job writes
only to an orphan `data` branch" and the 7 Dec public-repo line "fetched article text never
committed"; pipeline/README.md "Run folder", "Data-branch writer").

**Contract, option A confirmed by the owner's card (11 Dec).** TDD section 2 says the job "only adds files ...
it never rewrites a file", but the specs themselves rewrite some: `runs/feed-health.json` is
rewritten by every run (README `--health`), the 6:07 retry and a resumed crashed `v2` append to
`score.jsonl`, `summary.jsonl`, `log.jsonl` and `cost.jsonl` lines already committed (TDD section 6
"Resume rules"), and a retry rewrites the run's `summary.txt` and `edition.json`. The owner's card
(11 Dec) chose option A (below, "Change rules"); Locked in docs/decisions.md.

This is the contract P8b's tests are written from; the build follows it as written.

- **Inputs.** `commit_and_push(checkout, artifacts, message, runner)`.
  - `checkout`: the top folder of a git work tree with the `data` branch checked out (`./data/` in
    the daily job, TDD section 2). The run has already written its files into it.
  - `artifacts`: the artifact root, `artifacts/` under the job's working directory (`run.ARTIFACTS`),
    laid out `<date>/v<n>/full_text.json` (pipeline/fulltext.py, "Where the text goes"). It is read,
    never written, never committed. A missing folder is treated as empty (layer 3 below then decides);
    a path that exists and is not a folder, or a folder inside `checkout`, is a `UsageError`.
  - `message`: the commit message; non-empty after stripping, else a `UsageError`. Passed to git on
    stdin (`commit -F -`), never on a command line.
  - `runner`: a `GitRunner`, which runs one git command (`args` without the leading `git`) in a
    folder and returns its exit code and output bytes. `subprocess_runner` is the real one; tests
    pass it too, against a temp repo whose `origin` is a local bare repo, or wrap it to stage a push
    race. Every git call goes through `runner`; files in the work tree are read with Python.
- **Preconditions** (checked first, in this order; nothing is staged on failure):
  1. `git rev-parse --show-toplevel` is `checkout` (resolved). Else `UsageError`.
  2. `git symbolic-ref --short HEAD` is exactly `BRANCH` (`data`); a detached HEAD or any other
     branch is a `UsageError`.
  3. The index is clean: nothing staged before the writer runs (every porcelain entry's first
     column is a space or `?`). Else `RefusedChange`.
  4. `git fetch REMOTE BRANCH` succeeds, and `HEAD` is an ancestor of `REMOTE/BRANCH`
     (`merge-base --is-ancestor`): no local commit the remote lacks. A checkout behind the remote is
     fine (the push step rebases). A failed fetch is `PushFailed`; unpushed local commits are
     `RefusedChange`.
- **Classify before staging** (`classify`). `git status --porcelain=v1 -z --untracked-files=all
  --no-renames` lists the changes (`-z`, so no path quoting; `--untracked-files=all`, so every new
  file is listed by itself, never a folder). No entries means **nothing to commit**: no commit, no
  push, exit 0. Each entry becomes a `Change(path, kind)`: `??` → `new`; ` M` → `modified`; ` D` →
  `deleted`; anything else (` T` type change, unmerged `U`/`AA`/`DD`, a submodule) → `RefusedChange`.
  Then every change must pass the **path allowlist** (layer 1) and the **change rules** below; the
  first failure (changes in path order) raises `RefusedChange` naming the path and reason.
- **Layer 1, path allowlist** (`check_path`, the article-text check's first layer; fail closed).
  A path is allowed only if it matches one `ALLOWED` pattern exactly (POSIX, relative to `checkout`,
  `<date>` a real calendar date `YYYY-MM-DD`, `<n>` a whole number from 1 with no leading zero;
  every digit of both is ASCII `0`-`9`, never another script's digits, which `\\d` and `int()`
  would accept):
  - `editions/<date>.v<n>.json`
  - `runs/feed-health.json`
  - `runs/<date>/v<n>/state/fetch.json`, `state/cluster.json`, `state/select.json`, 🆕
    `state/reserves.json` (O7: select's reserves, the same shape as select's stories; new only)
  - `runs/<date>/v<n>/score.jsonl`, `summary.jsonl`, `log.jsonl`, `cost.jsonl`
  - `runs/<date>/v<n>/edition.json`, `runs/<date>/v<n>/summary.txt`
  Nothing else: in particular anything under `artifacts/` and any file named `full_text.json`
  anywhere are refused with their own reason (`article-text artifact`), as are `.gitignore`, a
  README, and any other name. The file itself, and every folder on its path inside `checkout`,
  must not be a symbolic link (`lstat`; links are refused, never followed) and must be a regular
  file. A file over `MAX_FILE_BYTES` is refused (checked with `lstat` before it is read).
- **Change rules, option A** (`check_change`). Committed bytes are read with `git cat-file blob
  HEAD:<path>`; new bytes from the work tree.
  - `editions/*` and `runs/<date>/v<n>/state/*.json`: **new files only**. A modified one is
    refused (`state is final once written`, TDD section 6; publish never rewrites an edition, P7).
  - The four run `.jsonl` files: new, or **grow only**: the committed bytes must be an exact prefix
    of the new bytes, and the new bytes longer. Any other modification is refused (`not append-only`).
  - Exactly `runs/feed-health.json`, `runs/<date>/v<n>/summary.txt` and `runs/<date>/v<n>/edition.json`
    (`REPLACEABLE`): new, or replaced with any bytes.
  - A deletion of any committed file is refused, whatever its path, including replaceable ones.
- **Layer 2, article text** (`check_article_text`; fail closed). Runs after layer 1 and the change
  rules pass, on the full new bytes of every changed file (not only the appended part).
  - The **runs touched** are the `(date, n)` of every changed `runs/<date>/v<n>/...` path and every
    changed `editions/<date>.v<n>.json`. For each, `<artifacts>/<date>/v<n>/full_text.json` is read
    (when it exists; a missing one adds no windows and layer 3 decides) and parsed as
    `pipeline.models.FullTextOutput`; a file that doesn't parse, or is a symlink, or is over
    `MAX_FILE_BYTES`, raises `ArticleTextFound` (it can't be checked, so it fails closed). 🆕 O7:
    `<artifacts>/<date>/v<n>/reserve_full_text.json` (promoted reserves' bodies), when it exists, is
    read the same way and adds its windows too; a missing one adds none.
  - **Page windows**: every run of `WINDOW_WORDS` (20) consecutive words in the text of every
    `Body.sources[]` entry with `from_rss` false, across all runs touched. Words are the result of
    `str.split()` (whitespace normalisation only: runs of any Unicode whitespace become one break;
    case and punctuation are kept, so the match is verbatim).
  - **RSS windows are exempt**: a window that also occurs in RSS text is not flagged, because
    `state/fetch.json`, `log.jsonl` and the edition legitimately carry RSS titles and descriptions
    (a page often repeats its own RSS standfirst). RSS text is every `Body.sources[]` text with
    `from_rss` true, and the `title` and `description` of every item in each touched run's
    `runs/<date>/v<n>/state/fetch.json` in the work tree, parsed as `pipeline.models.FetchOutput`
    (it is written before any page is fetched, and is final once written). A `fetch.json` that
    exists and doesn't parse raises `ArticleTextFound`.
  - **What is searched in a file**: the whole file decoded as UTF-8; and, for `.json` and `.jsonl`
    (each non-empty line), every string in the decoded JSON, keys and values, at any depth, each
    on its own (so JSON escapes such as `\\u2019` or `\\n` can't hide a match). A file that is not
    valid UTF-8, or a `.json`/`.jsonl` file that doesn't parse (JSON nested too deep for
    `json.loads` included: its `RecursionError` is caught), raises `ArticleTextFound`. Any
    window of `WINDOW_WORDS` words in a searched text that is a page window and not an RSS window
    raises `ArticleTextFound` for that file. `runs/feed-health.json`, which belongs to no run, is
    checked against the page windows of every run touched.
  - The error message names the file and the source (`name`, `url`) the run came from, never the
    matching words: logs and the summary page are public.
- **Layer 3, missing artifact** (fail closed). Pages are fetched only in full_text, and a run whose
  `<artifacts>/<date>/v<n>/full_text.json` is missing has no saved page text to check against, so
  it adds no page windows. Its `runs/<date>/v<n>/state/select.json`, if present, must parse as
  `SelectOutput`, else `ArticleTextFound`. Then, for each such run touched:
  - Its **pre-full_text files** may be committed: `state/fetch.json`, `state/cluster.json`,
    `state/select.json`, `score.jsonl`, `cost.jsonl`, `log.jsonl` and `summary.txt` (and
    `runs/feed-health.json`, which belongs to no run). They are still searched (layer 2) for the
    page windows of every other run touched.
  - Its changed **`cost.jsonl`** must be, line by line, what the meter itself accepts: every
    non-empty line (`str.splitlines`, as `pipeline.meter._read_rows`) parses with
    `CostRow.model_validate_json(line, strict=True)` (`extra="forbid"`, so a row can't carry a
    free-text field). A line that doesn't (or a file that isn't UTF-8) raises `ArticleTextFound` and
    nothing is committed, whether or not the run passed full_text. The pydantic error is never
    shown: it quotes its input.
  - If the run shows **any sign of having passed full_text**, every one of its changed files but
    its `cost.jsonl` is refused (`artifact missing`, exit 4). A sign is its `summary.jsonl`,
    `edition.json` or `editions/<date>.v<n>.json`, changed, in the work tree, or committed at the
    base. Lines written after full_text (log, summary.txt) could carry page text that can't be
    checked without the artifact, so they fail closed. A run whose only change is a valid
    `cost.jsonl` is an ordinary commit.
  - **Cost salvage** (reviewer, PR 107; both spend caps read only committed `cost.jsonl`, so no
    spend may go unrecorded, TDD section 6). This refusal is decided last: layer 1, the change
    rules (grow by prefix), the strict cost rows and layer 2 must all pass first, and any failure
    there refuses the whole call with nothing committed. Then, when the only refusals are
    `artifact missing`, the changed `cost.jsonl` of every touched run with no artifact is staged,
    committed and pushed alone (as below, re-check included); every other changed file, including
    `runs/feed-health.json` and other runs' files, is left in the work tree, not staged. A salvage
    push that loses a race follows the ordinary push rules (retries, rebase over those files,
    `PushFailed` after 4 pushes), and those files keep their bytes and status, unstaged. The
    console gets the `pushed` line, then `ArticleTextFound` is raised (exit 4) naming the first
    refused path, the committed paths and the pushed sha. With no such `cost.jsonl` changed,
    nothing is committed.
  - In the re-check after a rebase, there is no salvage: an `artifact missing` refusal, or a path of
    a no-artifact run that another writer changed between the base the commit was first checked
    on and its new base (the run's state moved under the writer), refuses the commit.
  Consequence, on purpose: a run that crashed during full text (select has stories, no artifact
  yet) commits its state, score, cost, log and `summary.txt`, so no spend goes unrecorded (TDD
  section 6); its summaries and edition wait for a resume that has written the artifact. A run whose
  artifact is gone (expired after 3 days) after its summaries were committed can still commit new
  cost rows, but nothing else for that run.
- **Staging and commit.** Only after every check passes: `git add -- <paths>` with exactly the
  classified paths (never `-A` or `.`); then `git diff --cached --name-status -z --no-renames HEAD`
  must list exactly those paths with matching kinds (`A` for new, `M` for modified), and each staged
  blob (`git cat-file blob :<path>`) must equal the bytes that were checked; any difference means the
  work tree changed under the writer: `git reset -q -- <paths>` and `RefusedChange`. Then
  `git commit -q -F -` with `message` on stdin and the repo's configured identity (the workflow sets
  it). No hooks are skipped, nothing is amended.
- **Push** (`push_with_retries`). `git push REMOTE HEAD:refs/heads/BRANCH` with no `--force`,
  `--force-with-lease`, `+` refspec or `--mirror`, ever. On failure, up to `PUSH_RETRIES` (3) more
  tries, so 4 pushes at most (TDD section 10, "3 retries on push"). Before each retry: `git fetch
  REMOTE BRANCH`, then the **work-tree guard**: every path that differs between `HEAD` and
  `REMOTE/BRANCH` must be in the work tree exactly as in `HEAD` (absent when `HEAD` lacks it); a
  path that differs there too (a refused file a cost salvage left behind, an untracked or ignored
  file) raises `RefusedChange` before anything is touched. Then `git rebase --autostash
  REMOTE/BRANCH` (this rewrites only the local, unpushed commit; pushed history is never rewritten).
  The autostash holds only modified tracked files (git never stashes untracked or ignored files
  here) and, by the guard, reapplies cleanly to paths the rebase didn't change, so every file left
  in the work tree keeps its bytes and its unstaged status. Then the **re-check**: the commit's
  change set against its new base (`git diff --name-status -z --no-renames REMOTE/BRANCH HEAD`,
  kinds `A`/`M`/`D`/other) goes through layer 1, the change rules (committed bytes now from
  `REMOTE/BRANCH`) and layers 2 and 3 (new bytes from `HEAD`). A rebase conflict runs `git rebase
  --abort` and raises `RefusedChange` (someone else changed the same file); a failed re-check raises
  `RefusedChange` or `ArticleTextFound`, and nothing is pushed (the local commit is left as it is,
  unpushed). A failed fetch counts as a failed try. After the last failed push: `PushFailed`; the
  local commit is left as it is. No waiting between tries: the fetch and rebase are what a retry
  needs.
- **Result.** `WriteResult(sha, paths, attempts)`: `sha` the pushed commit (after any rebase), or
  None when there was nothing to commit; `paths` the committed paths, sorted; `attempts` the
  number of pushes made (0 when nothing to commit).
- **Console** (logger `pipeline.datawriter`), one line per outcome, never file contents:
  `datawriter: pushed <sha> (<k> files, <a> pushes)`, `datawriter: nothing to commit`,
  `datawriter: refused: <path>: <reason>`, `datawriter: article text: <path>: <reason>`,
  `datawriter: push failed after <a> pushes: <last git stderr line>`.
- **Exit codes** (`main`): `EXIT_OK` 0 pushed, or nothing to commit; `EXIT_USAGE` 2 bad arguments
  (argparse, or a `UsageError`); `EXIT_REFUSED` 3 a refused path or change (`RefusedChange`);
  `EXIT_ARTICLE_TEXT` 4 article text found, or the check couldn't run (`ArticleTextFound`);
  `EXIT_PUSH_FAILED` 5 push failed after its retries (`PushFailed`); `EXIT_ERROR` 1 anything else.
  On 2, 3 and 4 nothing is pushed, except cost salvage (layer 3), which pushes the salvaged
  `cost.jsonl` files and then exits 4. When the refusal comes before the commit (every check on the
  work tree), nothing is committed and the index is left as it was found; after a rebase conflict or
  a failed re-check (3 or 4 during the push), the local commit exists but is not pushed.

Choices made (reversible; logged in the PR): `WINDOW_WORDS` 20, long enough that shared phrases,
names and short quotes in a summary don't trip it, short enough that one copied sentence does; RSS
windows exempt rather than flagged; `MAX_FILE_BYTES` 5 MiB (a day's `state/fetch.json` is well under
1 MiB \\[guess\\]); the artifact root, not one run's folder, is the `--artifacts` argument, so
`feed-health.json` and a rerun's two versions are covered by one call; a rebase conflict is a
refusal (3), not a push failure (5).

CLI:

    python -m pipeline.datawriter --data <checkout> --artifacts <dir> --message <msg>
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, NoReturn, Protocol

from pipeline.meter import CostRow
from pipeline.models import FetchOutput, FullTextOutput, SelectOutput

log = logging.getLogger("pipeline.datawriter")

BRANCH = "data"
REMOTE = "origin"
PUSH_RETRIES = 3  # TDD section 10: 3 retries on push, so at most 4 pushes
WINDOW_WORDS = 20  # a verbatim run this long from a fetched page is article text (choice)
MAX_FILE_BYTES = 5 * 1024 * 1024  # per committed file, and per full_text.json read (choice)
FULL_TEXT_FILE = "full_text.json"  # in <artifacts>/<date>/v<n>/ (pipeline/run.py)
RESERVE_FULL_TEXT_FILE = "reserve_full_text.json"  # 🆕 O7: reserves' bodies, beside it (pipeline/promote.py)

# ASCII 0-9 only, never `\d`: `\d` also matches other Unicode digits and `int()` reads them, so
# `v1\u0660` would pass as a v10 run (reviewer, PR 107).
_DATE = r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})"
_VERSION = r"(?P<version>[1-9][0-9]*)"
# Layer 1: every path the writer may commit, relative to the checkout (module docstring).
ALLOWED: tuple[re.Pattern[str], ...] = (
    re.compile(rf"editions/{_DATE}\.v{_VERSION}\.json"),
    re.compile(r"runs/feed-health\.json"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/state/(?:fetch|cluster|select|reserves)\.json"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/(?:score|summary|log|cost)\.jsonl"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/(?:edition\.json|summary\.txt)"),
)
# Option A (the owner's card, 11 Dec): which allowed paths may change once committed, and how.
NEW_ONLY: tuple[re.Pattern[str], ...] = (ALLOWED[0], ALLOWED[2])
GROW_ONLY: tuple[re.Pattern[str], ...] = (ALLOWED[3],)
REPLACEABLE: tuple[re.Pattern[str], ...] = (ALLOWED[1], ALLOWED[4])

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_ARTICLE_TEXT = 4
EXIT_PUSH_FAILED = 5

ChangeKind = Literal["new", "modified", "deleted"]


class UsageError(Exception):
    """Bad arguments or not a `data` checkout (module docstring, "Inputs", "Preconditions")."""


class RefusedChange(Exception):
    """A path outside the allowlist, or a change option A forbids; nothing was pushed (and nothing
    committed, unless it came from the re-check or a rebase conflict after the commit)."""


class ArticleTextFound(Exception):
    """A file holds article text, or the check couldn't run (layers 2 and 3); nothing was pushed (and
    nothing committed, unless it came from the re-check after the commit)."""


class _ArtifactMissing(ArticleTextFound):
    """Layer 3's `artifact missing` refusal, raised by `_check_changes` only after every other check
    passed. `salvage` holds the changed `cost.jsonl` paths of the runs with no artifact (each line a
    strict `CostRow`), `checked` their checked bytes: `commit_and_push` commits and pushes those
    alone, then raises `ArticleTextFound` (cost salvage, module docstring "Layer 3")."""

    def __init__(self, message: str, salvage: Sequence[str], checked: dict[str, bytes]) -> None:
        super().__init__(message)
        self.salvage = tuple(sorted(salvage))
        self.checked = {p: checked[p] for p in self.salvage}


class PushFailed(Exception):
    """The push failed after `PUSH_RETRIES` retries (or the first fetch failed)."""


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: bytes
    stderr: bytes


class GitRunner(Protocol):
    def __call__(self, args: Sequence[str], cwd: Path, stdin: bytes | None = None) -> GitResult:
        """Run `git <args>` in `cwd`, feeding `stdin`; never raises for a non-zero exit."""
        ...


@dataclass(frozen=True)
class Change:
    """One changed path in the checkout, relative to it (POSIX)."""

    path: str
    kind: ChangeKind


@dataclass(frozen=True)
class WriteResult:
    """`sha` is the pushed commit, or None when there was nothing to commit."""

    sha: str | None
    paths: tuple[str, ...]
    attempts: int


def subprocess_runner(args: Sequence[str], cwd: Path, stdin: bytes | None = None) -> GitResult:
    """The real `GitRunner`: `subprocess.run(["git", *args], cwd=cwd, input=stdin,
    capture_output=True)`, no shell, with `GIT_TERMINAL_PROMPT=0` added to the environment so a
    missing credential fails instead of waiting for input."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    done = subprocess.run(
        ["git", *args], cwd=cwd, input=stdin, capture_output=True, check=False, env=env
    )
    return GitResult(done.returncode, done.stdout, done.stderr)


# --------------------------------------------------------------------------------------------------
# Git helpers


class _GitError(Exception):
    """A git command the writer needs failed unexpectedly (exit 1, "anything else")."""


def _last_line(data: bytes) -> str:
    lines = [ln for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
    return lines[-1].strip() if lines else ""


def _git(runner: GitRunner, cwd: Path, args: Sequence[str], stdin: bytes | None = None) -> GitResult:
    """Run git and raise `_GitError` on a non-zero exit."""
    result = runner(list(args), cwd, stdin)
    if result.returncode != 0:
        raise _GitError(f"git {args[0] if args else ''} failed: {_last_line(result.stderr)}")
    return result


def _decode_path(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def _remote_ref() -> str:
    return f"{REMOTE}/{BRANCH}"


# --------------------------------------------------------------------------------------------------
# Classify


_PORCELAIN_KINDS: dict[str, ChangeKind] = {"??": "new", " M": "modified", " D": "deleted"}


def classify(checkout: Path, runner: GitRunner) -> list[Change]:
    """Parse `git status --porcelain=v1 -z --untracked-files=all --no-renames` into changes, sorted
    by path, before anything is staged (module docstring, "Classify before staging"). Raises
    `RefusedChange` for anything staged already, a type change, an unmerged entry or a submodule."""
    result = _git(
        runner, checkout, ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"]
    )
    changes: list[Change] = []
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        code = entry[:2].decode("ascii", "replace")
        path = _decode_path(entry[3:])
        kind = _PORCELAIN_KINDS.get(code)
        if kind is None:
            if code[0] not in (" ", "?"):
                reason = "already staged before the writer ran"
            else:
                reason = f"unsupported change {code.strip() or code!r} (type change, unmerged or submodule)"
            raise RefusedChange(f"{path}: {reason}")
        changes.append(Change(path, kind))
    return sorted(changes, key=lambda c: c.path)


# --------------------------------------------------------------------------------------------------
# Layer 1


def _allowed_match(path: str) -> re.Match[str] | None:
    for pattern in ALLOWED:
        m = pattern.fullmatch(path)
        if m is None:
            continue
        groups = m.groupdict()
        if groups.get("date") is not None:
            try:
                date.fromisoformat(groups["date"])
            except ValueError:
                return None
        return m
    return None


def _run_of(path: str) -> tuple[str, int] | None:
    """The `(date, n)` a changed allowed path belongs to, or None (`runs/feed-health.json`)."""
    m = _allowed_match(path)
    if m is None or m.groupdict().get("date") is None:
        return None
    return m.group("date"), int(m.group("version"))


def check_path(checkout: Path, change: Change) -> None:
    """Layer 1: the path allowlist, symlinks, regular files and `MAX_FILE_BYTES` (module docstring).
    Raises `RefusedChange` with the path and reason. A deleted path is checked against the
    allowlist only (it is refused by `check_change` anyway)."""
    path = change.path
    parts = path.split("/")
    if parts[0] == "artifacts" or parts[-1] == FULL_TEXT_FILE:
        raise RefusedChange(f"{path}: article-text artifact")
    if _allowed_match(path) is None:
        raise RefusedChange(f"{path}: not an allowed path")
    if change.kind == "deleted":
        return
    current = checkout
    for i, part in enumerate(parts):
        current = current / part
        try:
            st = os.lstat(current)
        except OSError:
            raise RefusedChange(f"{path}: missing from the work tree") from None
        if stat.S_ISLNK(st.st_mode):
            raise RefusedChange(f"{path}: symbolic link")
        last = i == len(parts) - 1
        if not last and not stat.S_ISDIR(st.st_mode):
            raise RefusedChange(f"{path}: a folder on its path is not a folder")
        if last:
            if not stat.S_ISREG(st.st_mode):
                raise RefusedChange(f"{path}: not a regular file")
            if st.st_size > MAX_FILE_BYTES:
                raise RefusedChange(f"{path}: over {MAX_FILE_BYTES} bytes")


# --------------------------------------------------------------------------------------------------
# Change rules (option A)


def check_change(change: Change, committed: bytes | None, new: bytes | None) -> None:
    """The option A change rules (module docstring, "Change rules"). `committed` is the file's bytes
    at the base commit (None for a new file); `new` its bytes now (None for a deletion). Raises
    `RefusedChange` for a deletion, a modified new-only file, or a grow-only file whose committed
    bytes are not a strict prefix of its new bytes."""
    path = change.path
    if change.kind == "deleted":
        raise RefusedChange(f"{path}: deleting a committed file")
    if not any(p.fullmatch(path) for p in ALLOWED):
        raise RefusedChange(f"{path}: not an allowed path")
    if change.kind == "new":
        return
    if any(p.fullmatch(path) for p in REPLACEABLE):
        return
    if any(p.fullmatch(path) for p in NEW_ONLY):
        raise RefusedChange(f"{path}: state is final once written (new files only)")
    if any(p.fullmatch(path) for p in GROW_ONLY):
        if committed is None or new is None or len(new) <= len(committed) or not new.startswith(committed):
            raise RefusedChange(f"{path}: not append-only")
        return
    raise RefusedChange(f"{path}: may not change once committed")


# --------------------------------------------------------------------------------------------------
# Layers 2 and 3


def _read_capped(path: Path, what: str) -> bytes | None:
    """A regular file's bytes, None when nothing is there; `ArticleTextFound` for a symlink, a
    non-regular file, one over `MAX_FILE_BYTES`, or one that can't be read (fail closed)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise ArticleTextFound(f"{what}: can't be read") from None
    if stat.S_ISLNK(st.st_mode):
        raise ArticleTextFound(f"{what}: symbolic link")
    if not stat.S_ISREG(st.st_mode):
        raise ArticleTextFound(f"{what}: not a regular file")
    if st.st_size > MAX_FILE_BYTES:
        raise ArticleTextFound(f"{what}: over {MAX_FILE_BYTES} bytes")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise ArticleTextFound(f"{what}: can't be read") from None
    if len(data) > MAX_FILE_BYTES:
        raise ArticleTextFound(f"{what}: over {MAX_FILE_BYTES} bytes")
    return data


def _windows_of(text: str) -> set[tuple[str, ...]]:
    words = text.split()
    return {tuple(words[i : i + WINDOW_WORDS]) for i in range(len(words) - WINDOW_WORDS + 1)}


def _post_full_text_paths(run_date: str, n: int) -> tuple[str, ...]:
    """The files a run writes only after full_text: summaries, its edition and the published edition."""
    folder = f"runs/{run_date}/v{n}"
    return (f"{folder}/summary.jsonl", f"{folder}/edition.json", f"editions/{run_date}.v{n}.json")


def _run_paths(run_date: str, n: int, paths: Sequence[str]) -> list[str]:
    """The paths in `paths` that belong to run `(run_date, n)`, sorted."""
    return sorted(p for p in paths if _run_of(p) == (run_date, n))


def _check_select_parses(checkout: Path, run_date: str, n: int) -> None:
    """A run without an artifact: its `state/select.json`, if present, must parse (fail closed)."""
    label = f"runs/{run_date}/v{n}/state/select.json"
    raw = _read_capped(checkout / label, label)
    if raw is None:
        return
    try:
        SelectOutput.model_validate_json(raw)
    except ValueError:
        raise ArticleTextFound(f"{label}: doesn't parse, so the article-text check can't run") from None


def _check_missing_artifacts(
    checkout: Path,
    missing: Sequence[tuple[str, int]],
    changed: Sequence[str],
    base_has: Callable[[str], bool],
    moved: Set[str] = frozenset(),
) -> str | None:
    """Layer 3 (module docstring): for each touched run with no `full_text.json`, refuse every one of
    its changed files but its `cost.jsonl` (checked line by line elsewhere, `_check_cost_rows`) when
    the run shows any sign of having passed full_text: its `summary.jsonl`, `edition.json` or
    `editions/<date>.v<n>.json` in the work tree or committed at the base. Returns the first such
    refusal's message (raised by the caller once layer 2 has run), or None. A run with no such sign
    never got past full_text, so its pre-full_text files are checked as usual. In a re-check, `moved`
    holds the paths another writer changed between the base the commit was checked on and its new
    base; any of them in such a run raises `ArticleTextFound` at once (fail closed: the run's state
    moved under the writer, and the work tree no longer shows what the commit was checked on)."""
    refusal: str | None = None
    for run_date, n in sorted(set(missing)):
        label = f"{run_date}/v{n}/{FULL_TEXT_FILE}"
        theirs = _run_paths(run_date, n, sorted(moved))
        if theirs:
            raise ArticleTextFound(
                f"{theirs[0]}: changed by another writer while artifact {label} is missing, "
                "so the re-check can't trust the run's state"
            )
        signs = [
            rel
            for rel in _post_full_text_paths(run_date, n)
            if rel in changed or os.path.lexists(checkout / rel) or base_has(rel)
        ]
        cost = _cost_path(run_date, n)
        mine = [p for p in _run_paths(run_date, n, changed) if p != cost]
        if not signs or not mine or refusal is not None:
            continue
        refusal = (
            f"{mine[0]}: artifact {label} missing for a run that passed full_text ({signs[0]} exists), "
            "so its files can't be checked"
        )
    return refusal


def _cost_path(run_date: str, n: int) -> str:
    return f"runs/{run_date}/v{n}/cost.jsonl"


def _check_cost_rows(path: str, data: bytes) -> None:
    """Cost salvage: every non-empty line of a no-artifact run's `cost.jsonl` must be what the meter
    itself accepts (`CostRow.model_validate_json(line, strict=True)`, pipeline/meter.py
    `_read_rows`; `extra="forbid"`, so no free-text field). Else `ArticleTextFound`. The pydantic
    error is never shown: it quotes its input, which could be page text."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ArticleTextFound(f"{path}: not valid UTF-8, so it can't be checked") from None
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            CostRow.model_validate_json(line, strict=True)
        except (ValueError, RecursionError):
            raise ArticleTextFound(
                f"{path}: line {number} is not a cost row the meter accepts, and the run's artifact "
                "is missing, so it can't be checked"
            ) from None


def _sourced_windows(
    artifacts: Path, runs: Sequence[tuple[str, int]], checkout: Path
) -> tuple[dict[tuple[str, ...], str], list[tuple[str, int]]]:
    """Page windows (minus RSS windows), each mapped to the `name (url)` of the source it came from,
    and the runs whose `full_text.json` is missing (they add no page windows; layer 3 decides)."""
    page: dict[tuple[str, ...], str] = {}
    rss: set[tuple[str, ...]] = set()
    missing: list[tuple[str, int]] = []
    for run_date, n in sorted(set(runs)):
        label = f"{run_date}/v{n}/{FULL_TEXT_FILE}"
        raw = _read_capped(artifacts / run_date / f"v{n}" / FULL_TEXT_FILE, f"artifact {label}")
        if raw is None:
            _check_select_parses(checkout, run_date, n)
            missing.append((run_date, n))
        else:
            try:
                full = FullTextOutput.model_validate_json(raw)
            except ValueError:
                raise ArticleTextFound(f"artifact {label}: doesn't parse as FullTextOutput") from None
            for body in full.bodies:
                for source in body.sources:
                    if source.from_rss:
                        rss |= _windows_of(source.text)
                    else:
                        for w in _windows_of(source.text):
                            page.setdefault(w, f"{source.name} ({source.url})")
        reserve_label = f"{run_date}/v{n}/{RESERVE_FULL_TEXT_FILE}"
        reserve_raw = _read_capped(artifacts / run_date / f"v{n}" / RESERVE_FULL_TEXT_FILE, f"artifact {reserve_label}")
        if reserve_raw is not None:  # 🆕 O7: promoted reserves' pages are checked like the kept stories'
            try:
                reserve_full = FullTextOutput.model_validate_json(reserve_raw)
            except ValueError:
                raise ArticleTextFound(f"artifact {reserve_label}: doesn't parse as FullTextOutput") from None
            for body in reserve_full.bodies:
                for source in body.sources:
                    if source.from_rss:
                        rss |= _windows_of(source.text)
                    else:
                        for w in _windows_of(source.text):
                            page.setdefault(w, f"{source.name} ({source.url})")
        fetch_label = f"runs/{run_date}/v{n}/state/fetch.json"
        fetch_raw = _read_capped(checkout / fetch_label, fetch_label)
        if fetch_raw is not None:
            try:
                fetched = FetchOutput.model_validate_json(fetch_raw)
            except ValueError:
                raise ArticleTextFound(f"{fetch_label}: doesn't parse, so RSS text can't be read") from None
            for item in fetched.items:
                rss |= _windows_of(item.title)
                rss |= _windows_of(item.description)
    return {w: src for w, src in page.items() if w not in rss}, missing


def page_windows(artifacts: Path, runs: Sequence[tuple[str, int]], checkout: Path) -> set[tuple[str, ...]]:
    """Layers 2 and 3 inputs: every `WINDOW_WORDS`-word window of fetched-page text (`from_rss`
    false) in each run's `<artifacts>/<date>/v<n>/full_text.json`, minus every window that occurs in
    RSS text (module docstring, "RSS windows are exempt"). A run whose `full_text.json` is missing
    has no saved page text, so it adds no windows; refusing its post-full_text files is layer 3's job
    (`commit_and_push`), not this function's. Raises `ArticleTextFound` for any input that exists
    and can't be read or parsed (an artifact, a `fetch.json`, or a missing-artifact run's
    `select.json`)."""
    return set(_sourced_windows(artifacts, runs, checkout)[0])


def _json_strings(value: object) -> list[str]:
    """Every string in a decoded JSON value, keys and values, at any depth."""
    out: list[str] = []
    stack: list[object] = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for k, item in v.items():
                out.append(str(k))
                stack.append(item)
        elif isinstance(v, list):
            stack.extend(v)
    return out


def _searched_texts(path: str, data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ArticleTextFound(f"{path}: not valid UTF-8, so it can't be checked") from None
    texts = [text]
    try:
        if path.endswith(".json"):
            texts += _json_strings(json.loads(text))
        elif path.endswith(".jsonl"):
            for line in text.split("\n"):
                if line.strip():
                    texts += _json_strings(json.loads(line))
    except (ValueError, RecursionError):  # RecursionError: JSON nested too deep for `json.loads`
        raise ArticleTextFound(f"{path}: doesn't parse as JSON, so it can't be checked") from None
    return texts


def _find_window(path: str, data: bytes, windows: Set[tuple[str, ...]]) -> tuple[str, ...] | None:
    """The first page window found in any searched text of the file, or None. Fails closed."""
    texts = _searched_texts(path, data)
    if not windows:
        return None
    firsts = {w[0] for w in windows}
    for text in texts:
        words = text.split()
        for i in range(len(words) - WINDOW_WORDS + 1):
            if words[i] in firsts:
                candidate = tuple(words[i : i + WINDOW_WORDS])
                if candidate in windows:
                    return candidate
    return None


def _article_text_reason(source: str | None = None) -> str:
    where = f" from {source}" if source else ""
    return f"holds {WINDOW_WORDS} or more words copied verbatim from a fetched page{where}"


def check_article_text(path: str, data: bytes, windows: set[tuple[str, ...]]) -> None:
    """Layer 2 on one file's full new bytes (module docstring, "What is searched in a file").
    Raises `ArticleTextFound` naming the file, never the words, when any searched text holds a
    window in `windows`, or when the file isn't UTF-8 or (for `.json`/`.jsonl`) doesn't parse."""
    if _find_window(path, data, windows) is not None:
        raise ArticleTextFound(f"{path}: {_article_text_reason()}")


# --------------------------------------------------------------------------------------------------
# The whole check on one change set


def _check_changes(
    checkout: Path,
    artifacts: Path,
    changes: Sequence[Change],
    committed_of: Callable[[str], bytes],
    new_of: Callable[[str], bytes],
    base_has: Callable[[str], bool],
    moved: Set[str] = frozenset(),
) -> dict[str, bytes]:
    """Layer 1 and the change rules (path order, first failure raises), then layer 3, the strict
    cost rows of every run with no artifact, and layer 2; a layer 3 `artifact missing` refusal is
    raised last, as `_ArtifactMissing` (so cost salvage never overrides another finding).
    `base_has(path)` says whether the path is committed at the base; `moved` (re-check only) the
    paths another writer changed since the first check. Returns the checked new bytes
    of every path."""
    checked: dict[str, bytes] = {}
    for change in sorted(changes, key=lambda c: c.path):
        check_path(checkout, change)
        new = None if change.kind == "deleted" else new_of(change.path)
        if new is not None and len(new) > MAX_FILE_BYTES:
            raise RefusedChange(f"{change.path}: over {MAX_FILE_BYTES} bytes")
        committed = None if change.kind == "new" else committed_of(change.path)
        check_change(change, committed, new)
        if new is not None:
            checked[change.path] = new
    runs = sorted({r for r in (_run_of(p) for p in checked) if r is not None})
    windows, missing = _sourced_windows(artifacts, runs, checkout)
    refusal = _check_missing_artifacts(checkout, missing, list(checked), base_has, moved)
    costs = [p for p in (_cost_path(d, n) for d, n in sorted(set(missing))) if p in checked]
    for path in costs:
        _check_cost_rows(path, checked[path])
    for path, data in checked.items():
        found = _find_window(path, data, windows.keys())
        if found is not None:
            raise ArticleTextFound(f"{path}: {_article_text_reason(windows[found])}")
    if refusal is not None:
        raise _ArtifactMissing(refusal, costs, checked)
    return checked


def _work_tree_bytes(checkout: Path) -> Callable[[str], bytes]:
    def read(rel: str) -> bytes:
        try:
            fd = os.open(checkout / rel, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as f:
                return f.read(MAX_FILE_BYTES + 1)
        except OSError:
            raise RefusedChange(f"{rel}: can't be read from the work tree") from None

    return read


def _blob_bytes(checkout: Path, runner: GitRunner, rev: str) -> Callable[[str], bytes]:
    def read(rel: str) -> bytes:
        return _git(runner, checkout, ["cat-file", "blob", f"{rev}:{rel}"]).stdout

    return read


def _blob_exists(checkout: Path, runner: GitRunner, rev: str) -> Callable[[str], bool]:
    def has(rel: str) -> bool:
        return runner(["cat-file", "-e", f"{rev}:{rel}"], checkout, None).returncode == 0

    return has


_DIFF_KINDS: dict[str, ChangeKind] = {"A": "new", "M": "modified", "D": "deleted"}


def _parse_name_status(out: bytes) -> list[tuple[str, str]]:
    """`--name-status -z --no-renames` output as `(status letter, path)` pairs."""
    fields = out.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    pairs: list[tuple[str, str]] = []
    for i in range(0, len(fields) - 1, 2):
        pairs.append((fields[i].decode("ascii", "replace"), _decode_path(fields[i + 1])))
    return pairs


# --------------------------------------------------------------------------------------------------
# Push


def push_with_retries(checkout: Path, artifacts: Path, runner: GitRunner) -> tuple[str, int]:
    """Push `HEAD` to `REMOTE`'s `BRANCH` without force; on failure fetch, rebase, re-check and try
    again, at most `PUSH_RETRIES` more times (module docstring, "Push"). Returns the pushed sha and
    the number of pushes. Raises `PushFailed`, or `RefusedChange` / `ArticleTextFound` when the
    work-tree guard refuses, the rebase conflicts or the rebased commit fails a check. Files left in
    the work tree (a cost salvage's refused files) keep their bytes and unstaged status."""
    pushes = 0
    last = ""
    checked_base = _git(runner, checkout, ["rev-parse", "HEAD^"]).stdout.decode().strip()
    for attempt in range(PUSH_RETRIES + 1):
        if attempt > 0:
            fetched = runner(["fetch", "-q", REMOTE, BRANCH], checkout, None)
            if fetched.returncode != 0:
                last = _last_line(fetched.stderr) or "fetch failed"
                continue
            _guard_work_tree(checkout, runner)
            rebased = runner(["rebase", "-q", "--autostash", _remote_ref()], checkout, None)
            if rebased.returncode != 0:
                runner(["rebase", "--abort"], checkout, None)
                raise RefusedChange(
                    f"{BRANCH}: rebase onto {_remote_ref()} conflicted (another run changed the same file)"
                )
            _recheck(checkout, artifacts, runner, checked_base)
        pushes += 1
        pushed = runner(["push", "-q", REMOTE, f"HEAD:refs/heads/{BRANCH}"], checkout, None)
        if pushed.returncode == 0:
            sha = _git(runner, checkout, ["rev-parse", "HEAD"]).stdout.decode().strip()
            return sha, pushes
        last = _last_line(pushed.stderr) or "push failed"
    raise PushFailed(f"push failed after {pushes} pushes: {last}")


def _guard_work_tree(checkout: Path, runner: GitRunner) -> None:
    """Before a rebase: every path the rebase rewrites (any path that differs between `HEAD` and
    `REMOTE/BRANCH`) must be in the work tree exactly as in `HEAD` (absent when `HEAD` lacks it), so
    the files a cost salvage left behind (modified, untracked or ignored) are never touched by the
    rebase or its autostash. Otherwise `RefusedChange`, before anything changes."""
    diff = _git(runner, checkout, ["diff", "--name-only", "-z", "--no-renames", "HEAD", _remote_ref()])
    in_head = _blob_exists(checkout, runner, "HEAD")
    head_bytes = _blob_bytes(checkout, runner, "HEAD")
    for raw in diff.stdout.split(b"\0"):
        if not raw:
            continue
        rel = _decode_path(raw)
        want = head_bytes(rel) if in_head(rel) else None
        try:
            fd = os.open(checkout / rel, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as f:
                same = want is not None and f.read() == want
        except OSError:  # absent, a symlink, a folder, or unreadable
            same = want is None and not os.path.lexists(checkout / rel)
        if not same:
            raise RefusedChange(
                f"{rel}: changed in the work tree and by another run on {_remote_ref()}; not rebased"
            )


def _recheck(checkout: Path, artifacts: Path, runner: GitRunner, checked_base: str) -> None:
    """After a rebase: the commit's change set against its new base goes through every check.
    `checked_base` is the base the commit was first checked on (layer 3's `moved`)."""
    between = _git(
        runner, checkout, ["diff", "--name-status", "-z", "--no-renames", checked_base, _remote_ref()]
    )
    moved = frozenset(path for _, path in _parse_name_status(between.stdout))
    diff = _git(runner, checkout, ["diff", "--name-status", "-z", "--no-renames", _remote_ref(), "HEAD"])
    changes: list[Change] = []
    for letter, path in _parse_name_status(diff.stdout):
        kind = _DIFF_KINDS.get(letter)
        if kind is None:
            raise RefusedChange(f"{path}: unsupported change {letter} after the rebase")
        changes.append(Change(path, kind))
    _check_changes(
        checkout,
        artifacts,
        changes,
        _blob_bytes(checkout, runner, _remote_ref()),
        _blob_bytes(checkout, runner, "HEAD"),
        _blob_exists(checkout, runner, _remote_ref()),
        moved,
    )


# --------------------------------------------------------------------------------------------------
# The whole write


def _preconditions(checkout: Path, artifacts: Path, message: str, runner: GitRunner) -> list[Change]:
    if not message.strip():
        raise UsageError("--message: empty")
    top = checkout.resolve()
    if artifacts.exists() and not artifacts.is_dir():
        raise UsageError(f"--artifacts {artifacts}: not a folder")
    art = artifacts.resolve()
    if art == top or top in art.parents:
        raise UsageError(f"--artifacts {artifacts}: inside the data checkout")
    shown = runner(["rev-parse", "--show-toplevel"], checkout, None)
    if shown.returncode != 0:
        raise UsageError(f"--data {checkout}: not a git work tree")
    if Path(shown.stdout.decode("utf-8", "surrogateescape").strip()).resolve() != top:
        raise UsageError(f"--data {checkout}: not the top folder of its work tree")
    head = runner(["symbolic-ref", "--short", "-q", "HEAD"], checkout, None)
    if head.returncode != 0 or head.stdout.decode("utf-8", "replace").strip() != BRANCH:
        raise UsageError(f"--data {checkout}: the checked-out branch is not {BRANCH}")
    changes = classify(checkout, runner)  # refuses anything already staged
    fetched = runner(["fetch", "-q", REMOTE, BRANCH], checkout, None)
    if fetched.returncode != 0:
        raise PushFailed(f"push failed after 0 pushes: {_last_line(fetched.stderr) or 'fetch failed'}")
    ancestor = runner(["merge-base", "--is-ancestor", "HEAD", _remote_ref()], checkout, None)
    if ancestor.returncode == 1:
        raise RefusedChange(f"HEAD: has local commits {_remote_ref()} lacks")
    if ancestor.returncode != 0:
        raise _GitError(f"git merge-base failed: {_last_line(ancestor.stderr)}")
    return changes


def _stage_and_commit(
    checkout: Path, runner: GitRunner, changes: Sequence[Change], checked: dict[str, bytes], message: str
) -> None:
    paths = [c.path for c in changes]
    _git(runner, checkout, ["add", "--", *paths])
    try:
        staged = _git(runner, checkout, ["diff", "--cached", "--name-status", "-z", "--no-renames", "HEAD"])
        want = {c.path: "A" if c.kind == "new" else "M" for c in changes}
        got = {path: letter for letter, path in _parse_name_status(staged.stdout)}
        if got != want:
            extra = sorted(set(got) ^ set(want)) or sorted(p for p in want if got.get(p) != want[p])
            raise RefusedChange(f"{extra[0]}: the index changed under the writer")
        for path in paths:
            blob = _git(runner, checkout, ["cat-file", "blob", f":{path}"]).stdout
            if blob != checked[path]:
                raise RefusedChange(f"{path}: changed in the work tree after it was checked")
        _git(runner, checkout, ["commit", "-q", "-F", "-"], stdin=message.encode("utf-8"))
    except BaseException:
        runner(["reset", "-q", "--", *paths], checkout, None)
        raise


def commit_and_push(checkout: Path, artifacts: Path, message: str, runner: GitRunner) -> WriteResult:
    """Check the preconditions, classify, run layers 1 to 3 and the change rules, stage exactly the
    checked paths, commit and push (the whole module docstring). Raises `UsageError`,
    `RefusedChange`, `ArticleTextFound` or `PushFailed`; nothing is staged or committed when a
    check fails before the commit."""
    changes = _preconditions(checkout, artifacts, message, runner)
    if not changes:
        return WriteResult(sha=None, paths=(), attempts=0)
    try:
        checked = _check_changes(
            checkout,
            artifacts,
            changes,
            _blob_bytes(checkout, runner, "HEAD"),
            _work_tree_bytes(checkout),
            _blob_exists(checkout, runner, "HEAD"),
        )
    except _ArtifactMissing as refused:
        if not refused.salvage:
            raise ArticleTextFound(str(refused)) from None
        _salvage_costs(checkout, artifacts, runner, changes, refused, message)
    _stage_and_commit(checkout, runner, changes, checked, message)
    sha, attempts = push_with_retries(checkout, artifacts, runner)
    return WriteResult(sha=sha, paths=tuple(sorted(c.path for c in changes)), attempts=attempts)


def _salvage_costs(
    checkout: Path,
    artifacts: Path,
    runner: GitRunner,
    changes: Sequence[Change],
    refused: _ArtifactMissing,
    message: str,
) -> NoReturn:
    """Cost salvage (module docstring, "Layer 3"): commit and push the checked `cost.jsonl` files of
    the runs with no artifact alone, leaving every other change in the work tree unstaged, then
    raise `ArticleTextFound` naming the refused file, the committed paths and the pushed sha."""
    kept = [c for c in changes if c.path in refused.salvage]
    _stage_and_commit(checkout, runner, kept, refused.checked, message)
    sha, attempts = push_with_retries(checkout, artifacts, runner)
    log.info("datawriter: pushed %s (%d files, %d pushes)", sha, len(kept), attempts)
    raise ArticleTextFound(
        f"{refused}; committed and pushed only {', '.join(refused.salvage)} as {sha}, "
        "every other change is left in the work tree"
    )


# --------------------------------------------------------------------------------------------------
# CLI


def parser() -> argparse.ArgumentParser:
    """`--data <checkout>`, `--artifacts <dir>`, `--message <msg>`, all required."""
    p = argparse.ArgumentParser(
        prog="python -m pipeline.datawriter",
        description="Commit a run's files in the data checkout and push them to the data branch, never forced.",
    )
    p.add_argument("--data", type=Path, required=True, help="the data branch's work tree (./data/)")
    p.add_argument("--artifacts", type=Path, required=True, help="the artifact root (artifacts/), read only")
    p.add_argument("--message", required=True, help="the commit message")
    return p


def main(argv: list[str], runner: GitRunner | None = None) -> int:
    """Run the CLI and return an exit code (module docstring, "Exit codes", "Console"). `runner`
    defaults to `subprocess_runner`; tests may pass their own."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    try:
        result = commit_and_push(args.data, args.artifacts, args.message, runner or subprocess_runner)
    except UsageError as e:
        log.error("datawriter: usage: %s", e)
        return EXIT_USAGE
    except RefusedChange as e:
        log.error("datawriter: refused: %s", e)
        return EXIT_REFUSED
    except ArticleTextFound as e:
        log.error("datawriter: article text: %s", e)
        return EXIT_ARTICLE_TEXT
    except PushFailed as e:
        log.error("datawriter: %s", e)
        return EXIT_PUSH_FAILED
    except Exception as e:  # the CLI's catch-all: exit 1
        log.error("datawriter: error: %s: %s", type(e).__name__, e)
        return EXIT_ERROR
    if result.sha is None:
        log.info("datawriter: nothing to commit")
    else:
        log.info("datawriter: pushed %s (%d files, %d pushes)", result.sha, len(result.paths), result.attempts)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
