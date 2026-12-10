"""Commit a run's output to the orphan `data` branch and push it, never forced, never article text
(issue P8b; TDD section 2 "data branch" rules, section 6 "Where jobs run", "Why a `data` branch",
"Resume rules", "Reruns", section 10 "GitHub (checkout, commit)"; docs/decisions.md "the job writes
only to an orphan `data` branch" and the 7 Dec public-repo line "fetched article text never
committed"; pipeline/README.md "Run folder", "Data-branch writer").

**Contract, pending the owner's card (10-11 Dec).** TDD section 2 says the job "only adds files ...
it never rewrites a file", but the specs themselves rewrite some: `runs/feed-health.json` is
rewritten by every run (README `--health`), the 6:07 retry and a resumed crashed `v2` append to
`score.jsonl`, `summary.jsonl`, `log.jsonl` and `cost.jsonl` lines already committed (TDD section 6
"Resume rules"), and a retry rewrites the run's `summary.txt` and `edition.json`. This contract is
built on the card's recommended option A (below, "Change rules"). If the owner picks another
option, only `ALLOWED` and the change rules change; the rest stands.

This is the contract P8b's tests are written from. Every body raises NotImplementedError until the
build step.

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
  `<date>` a real calendar date `YYYY-MM-DD`, `<n>` a whole number from 1 with no leading zero):
  - `editions/<date>.v<n>.json`
  - `runs/feed-health.json`
  - `runs/<date>/v<n>/state/fetch.json`, `state/cluster.json`, `state/select.json`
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
    (when layer 3 says it must exist) and parsed as `pipeline.models.FullTextOutput`; a file that
    doesn't parse, or is a symlink, or is over `MAX_FILE_BYTES`, raises `ArticleTextFound` (it can't
    be checked, so it fails closed).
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
    valid UTF-8, or a `.json`/`.jsonl` file that doesn't parse, raises `ArticleTextFound`. Any
    window of `WINDOW_WORDS` words in a searched text that is a page window and not an RSS window
    raises `ArticleTextFound` for that file. `runs/feed-health.json`, which belongs to no run, is
    checked against the page windows of every run touched.
  - The error message names the file and the source (`name`, `url`) the run came from, never the
    matching words: logs and the summary page are public.
- **Layer 3, missing artifact** (fail closed). For each run touched, `full_text.json` must exist
  unless the run **never reached full_text**, meaning all of: `runs/<date>/v<n>/state/select.json`
  is absent from the work tree or parses as `SelectOutput` with no stories (pipeline/run.py
  `_full_text` writes no file for 0 stories); and none of `summary.jsonl`, `edition.json` in the run
  folder or `editions/<date>.v<n>.json` exists. Otherwise a missing file raises `ArticleTextFound`
  (`artifact missing`). A `select.json` that doesn't parse raises it too. Consequence, on purpose:
  a run that crashed during full text (select has stories, no artifact yet) can't commit its state
  or `cost.jsonl` here; that spend is still in the Actions logs and the next run's meter.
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
  REMOTE BRANCH`, then `git rebase REMOTE/BRANCH` (this rewrites only the local, unpushed commit;
  pushed history is never rewritten), then the **re-check**: the commit's change set against its new
  base (`git diff --name-status -z --no-renames REMOTE/BRANCH HEAD`, kinds `A`/`M`/`D`/other) goes
  through layer 1, the change rules (committed bytes now from `REMOTE/BRANCH`) and layers 2 and 3
  (new bytes from `HEAD`). A rebase conflict runs `git rebase --abort` and raises `RefusedChange`
  (someone else changed the same file); a failed re-check raises `RefusedChange` or
  `ArticleTextFound`, and nothing is pushed. A failed fetch counts as a failed try. After the last
  failed push: `PushFailed`; the local commit is left as it is. No waiting between tries: the fetch
  and rebase are what a retry needs.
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
  On 2, 3 and 4 nothing is committed; the index is left as it was found.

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
import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

log = logging.getLogger("pipeline.datawriter")

BRANCH = "data"
REMOTE = "origin"
PUSH_RETRIES = 3  # TDD section 10: 3 retries on push, so at most 4 pushes
WINDOW_WORDS = 20  # a verbatim run this long from a fetched page is article text (choice)
MAX_FILE_BYTES = 5 * 1024 * 1024  # per committed file, and per full_text.json read (choice)
FULL_TEXT_FILE = "full_text.json"  # in <artifacts>/<date>/v<n>/ (pipeline/run.py)

_DATE = r"(?P<date>\d{4}-\d{2}-\d{2})"
_VERSION = r"(?P<version>[1-9]\d*)"
# Layer 1: every path the writer may commit, relative to the checkout (module docstring).
ALLOWED: tuple[re.Pattern[str], ...] = (
    re.compile(rf"editions/{_DATE}\.v{_VERSION}\.json"),
    re.compile(r"runs/feed-health\.json"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/state/(?:fetch|cluster|select)\.json"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/(?:score|summary|log|cost)\.jsonl"),
    re.compile(rf"runs/{_DATE}/v{_VERSION}/(?:edition\.json|summary\.txt)"),
)
# Option A (pending the owner's card): which allowed paths may change once committed, and how.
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
    """A path outside the allowlist, or a change option A forbids; nothing was committed."""


class ArticleTextFound(Exception):
    """A file holds article text, or the check couldn't run (layers 2 and 3); nothing was committed."""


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
    raise NotImplementedError("P8b: subprocess_runner")


def classify(checkout: Path, runner: GitRunner) -> list[Change]:
    """Parse `git status --porcelain=v1 -z --untracked-files=all --no-renames` into changes, sorted
    by path, before anything is staged (module docstring, "Classify before staging"). Raises
    `RefusedChange` for anything staged already, a type change, an unmerged entry or a submodule."""
    raise NotImplementedError("P8b: classify")


def check_path(checkout: Path, change: Change) -> None:
    """Layer 1: the path allowlist, symlinks, regular files and `MAX_FILE_BYTES` (module docstring).
    Raises `RefusedChange` with the path and reason. A deleted path is checked against the
    allowlist only (it is refused by `check_change` anyway)."""
    raise NotImplementedError("P8b: check_path")


def check_change(change: Change, committed: bytes | None, new: bytes | None) -> None:
    """The option A change rules (module docstring, "Change rules"). `committed` is the file's bytes
    at the base commit (None for a new file); `new` its bytes now (None for a deletion). Raises
    `RefusedChange` for a deletion, a modified new-only file, or a grow-only file whose committed
    bytes are not a strict prefix of its new bytes."""
    raise NotImplementedError("P8b: check_change")


def page_windows(artifacts: Path, runs: Sequence[tuple[str, int]], checkout: Path) -> set[tuple[str, ...]]:
    """Layers 2 and 3 inputs: every `WINDOW_WORDS`-word window of fetched-page text (`from_rss`
    false) in each run's `<artifacts>/<date>/v<n>/full_text.json`, minus every window that occurs in
    RSS text (module docstring, "RSS windows are exempt"). Raises `ArticleTextFound` for a missing
    artifact of a run that reached full_text, or any input that can't be read or parsed."""
    raise NotImplementedError("P8b: page_windows")


def check_article_text(path: str, data: bytes, windows: set[tuple[str, ...]]) -> None:
    """Layer 2 on one file's full new bytes (module docstring, "What is searched in a file").
    Raises `ArticleTextFound` naming the file, never the words, when any searched text holds a
    window in `windows`, or when the file isn't UTF-8 or (for `.json`/`.jsonl`) doesn't parse."""
    raise NotImplementedError("P8b: check_article_text")


def push_with_retries(checkout: Path, artifacts: Path, runner: GitRunner) -> tuple[str, int]:
    """Push `HEAD` to `REMOTE`'s `BRANCH` without force; on failure fetch, rebase, re-check and try
    again, at most `PUSH_RETRIES` more times (module docstring, "Push"). Returns the pushed sha and
    the number of pushes. Raises `PushFailed`, or `RefusedChange` / `ArticleTextFound` when the
    rebase conflicts or the rebased commit fails a check."""
    raise NotImplementedError("P8b: push_with_retries")


def commit_and_push(checkout: Path, artifacts: Path, message: str, runner: GitRunner) -> WriteResult:
    """Check the preconditions, classify, run layers 1 to 3 and the change rules, stage exactly the
    checked paths, commit and push (the whole module docstring). Raises `UsageError`,
    `RefusedChange`, `ArticleTextFound` or `PushFailed`; nothing is staged or committed when a
    check fails before the commit."""
    raise NotImplementedError("P8b: commit_and_push")


def parser() -> argparse.ArgumentParser:
    """`--data <checkout>`, `--artifacts <dir>`, `--message <msg>`, all required."""
    raise NotImplementedError("P8b: parser")


def main(argv: list[str], runner: GitRunner | None = None) -> int:
    """Run the CLI and return an exit code (module docstring, "Exit codes", "Console"). `runner`
    defaults to `subprocess_runner`; tests may pass their own."""
    raise NotImplementedError("P8b: main")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
