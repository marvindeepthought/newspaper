"""Guard: no held-out story appears in a prompt or a test fixture (issue E2; TDD section 12).

Contract only (agent loop step 0): every body raises NotImplementedError until
step 3.

"Never shown in a prompt" means no held-out story is written into a committed
prompt or a committed fixture, where it could become a few-shot example or tune
a prompt. The eval itself sends held-out stories to the model to score them;
that is the point of the set and is not a leak. Requests built at run time are
not files in the repo and are not scanned.

What is scanned
---------------
Every file under `SCAN_ROOTS` (repo-relative), recursively, except paths under
`EXCLUDED` and directories named in `EXCLUDED_DIR_NAMES`. A file with a NUL
byte in its first 8 KiB is binary and skipped. Any other file is read as UTF-8;
one that doesn't decode is reported as a `Leak` of kind `"unreadable"` rather
than silently passed. Symlinks are not followed.

What counts as an appearance of a held-out row
----------------------------------------------
- **id**: the row's 12-hex `id`, case-insensitive, not preceded by a hex digit.
  It may be followed by anything, so the story's 16-hex pipeline id (which
  starts with it, `pipeline.ids.story_id`) counts too, in text or in a file
  name (`summarise-<story id>.json`).
- **url**: any `http://` or `https://` URL in the text whose
  `pipeline.ids.canonical_url` equals the row's canonical URL (so a changed
  scheme or host case, an added query or fragment, or a trailing slash still
  counts). URLs end at whitespace, a quote, `<`, `>`, `)` or `]`.
- **title**: the row's title after `normalise_title` appears in the file's
  normalised text on word boundaries (padded with spaces on both sides). For
  `.json` and `.jsonl` files every decoded string value is scanned too, so a
  title written with JSON escapes (`\\u2019`) still counts. Only whole titles
  count; a shared phrase does not.

File names are checked for ids as well as contents.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pipeline.eval.split import LabelRow

LeakKind = Literal["id", "url", "title", "unreadable"]

SCAN_ROOTS: tuple[Path, ...] = (
    Path("pipeline/prompts"),
    Path("pipeline/eval"),
    Path("pipeline/tests"),
    Path("tests"),
    Path("app/tests"),
)
"""Where prompts (pipeline/prompts, and eval rubrics such as pipeline/eval/judge_v1.md)
and fixtures (pipeline/tests/fixtures, tests/acceptance, app/tests/fixtures and
inline test data) live. Scanning a protected folder only reads it."""

EXCLUDED: tuple[Path, ...] = (
    Path("pipeline/eval/heldout"),
    Path("config/testset"),
)
"""Where held-out ids are meant to be."""

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset({"node_modules", "__pycache__", ".pytest_cache", ".mypy_cache"})


@dataclass(frozen=True)
class Leak:
    """One appearance of a held-out row in a scanned file.

    `path` is relative to the scan's `repo_root`; `line` is 1-based, or 0 for a
    match in the file name or an `"unreadable"` file; `label_id` is the
    held-out row's id (empty for `"unreadable"`). Never carries the matched
    text, so a failure message doesn't repeat a title.
    """

    path: Path
    line: int
    kind: LeakKind
    label_id: str


def normalise_title(text: str) -> str:
    """Text as titles are compared: NFKC, case-folded, every run of characters that
    aren't letters or digits (Unicode-aware; typographic quotes, dashes and `_`
    included) replaced by one space, then stripped.

    `"Tech Mahindra to deploy Google’s Gemini"` and
    `"tech mahindra to deploy google's  gemini"` both give
    `"tech mahindra to deploy google s gemini"`.
    """
    raise NotImplementedError("E2: normalise_title")


def files_to_scan(repo_root: Path, roots: Sequence[Path] = SCAN_ROOTS) -> list[Path]:
    """Every file under `roots` (relative to `repo_root`) minus the exclusions, sorted.

    A root that doesn't exist is skipped (E1b's rubric may not exist yet).
    """
    raise NotImplementedError("E2: files_to_scan")


def scan_text(path: Path, text: str, heldout: Iterable[LabelRow]) -> list[Leak]:
    """Every appearance in one file's name and text, by the rules in the module docstring.

    `path` is used for the file-name check, the `.json`/`.jsonl` rule and the
    returned `Leak.path`; nothing is read from disk. Sorted by line, kind, id.
    """
    raise NotImplementedError("E2: scan_text")


def find_leaks(
    heldout: Iterable[LabelRow], repo_root: Path = Path("."), roots: Sequence[Path] = SCAN_ROOTS
) -> list[Leak]:
    """All leaks of `heldout` rows across `files_to_scan(repo_root, roots)`; empty means clean.

    The E2 test calls it with the held-out half from
    `split.halves(split.load_labels(), split.load_heldout_ids())` and fails on
    any result, naming each file, line, kind and id.
    """
    raise NotImplementedError("E2: find_leaks")
