"""Guard: no held-out story appears in a prompt or a test fixture (issue E2; TDD section 12).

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

import bisect
import json
import os
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pipeline.eval.split import LabelRow
from pipeline.ids import canonical_url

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

BINARY_SNIFF_BYTES = 8192
"""A NUL byte in this many leading bytes marks a file as binary (skipped)."""

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)
_JSON_STRING_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
_JSON_SUFFIXES = frozenset({".json", ".jsonl"})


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

    `"Acme’s Widget—Launch"` and `"acme's   widget -- launch!"` both give
    `"acme s widget launch"`.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in folded).split())


def files_to_scan(repo_root: Path, roots: Sequence[Path] = SCAN_ROOTS) -> list[Path]:
    """Every file under `roots` (relative to `repo_root`) minus the exclusions, sorted.

    A root that doesn't exist is skipped (E1b's rubric may not exist yet).
    """
    repo_root = Path(repo_root)
    found: set[Path] = set()
    for root in roots:
        top = repo_root / root
        if top.is_symlink() or not top.is_dir() or _skipped(Path(root)):
            continue
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            here = Path(dirpath).relative_to(repo_root)
            dirnames[:] = sorted(
                d for d in dirnames if not (Path(dirpath, d).is_symlink() or _skipped(here / d))
            )
            for name in filenames:
                rel = here / name
                if Path(dirpath, name).is_symlink() or _skipped(rel):
                    continue
                found.add(rel)
    return sorted(found)


def _skipped(rel: Path) -> bool:
    if any(part in EXCLUDED_DIR_NAMES for part in rel.parts):
        return True
    return any(rel == ex or ex in rel.parents for ex in EXCLUDED)


def scan_text(path: Path, text: str, heldout: Iterable[LabelRow]) -> list[Leak]:
    """Every appearance in one file's name and text, by the rules in the module docstring.

    `path` is used for the file-name check, the `.json`/`.jsonl` rule and the
    returned `Leak.path`; nothing is read from disk. Sorted by line, kind, id.
    """
    rows = list(heldout)
    leaks: set[Leak] = set()
    if not rows:
        return []
    by_id = {row.id.lower(): row.id for row in rows}
    id_re = re.compile(
        "(?<![0-9a-f])(" + "|".join(re.escape(i) for i in sorted(by_id)) + ")", re.IGNORECASE
    )
    by_url: dict[str, list[str]] = {}
    for row in rows:
        by_url.setdefault(canonical_url(row.url), []).append(row.id)
    titles = [(" " + normalise_title(row.title) + " ", row.id) for row in rows if normalise_title(row.title)]

    for match in id_re.finditer(path.name):
        leaks.add(Leak(path, 0, "id", by_id[match.group(1).lower()]))

    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        for match in id_re.finditer(line):
            leaks.add(Leak(path, number, "id", by_id[match.group(1).lower()]))
        for match in _URL_RE.finditer(line):
            for candidate in {match.group(0), match.group(0).rstrip(".,;:!?")}:
                try:
                    canonical = canonical_url(candidate)
                except ValueError:  # malformed (e.g. a bad IPv6 host): can't be a row's URL
                    continue
                for label_id in by_url.get(canonical, []):
                    leaks.add(Leak(path, number, "url", label_id))

    # Titles: the whole file's normalised text, so a title wrapped across lines still counts.
    starts: list[int] = []
    pieces: list[str] = []
    numbers: list[int] = []
    offset = 1
    for number, line in enumerate(lines, start=1):
        norm = normalise_title(line)
        if norm:
            starts.append(offset)
            numbers.append(number)
            pieces.append(norm)
            offset += len(norm) + 1
    haystack = " " + " ".join(pieces) + " "
    for needle, label_id in titles:
        at = haystack.find(needle)
        while at != -1:
            leaks.add(Leak(path, numbers[bisect.bisect_right(starts, at + 1) - 1], "title", label_id))
            at = haystack.find(needle, at + 1)

    # JSON files: every decoded string value too (JSON strings never span lines).
    if path.suffix.lower() in _JSON_SUFFIXES:
        for number, line in enumerate(lines, start=1):
            for literal in _JSON_STRING_RE.findall(line):
                try:
                    value = json.loads(literal)
                except json.JSONDecodeError:
                    continue
                padded = " " + normalise_title(value) + " "
                for needle, label_id in titles:
                    if needle in padded:
                        leaks.add(Leak(path, number, "title", label_id))

    return sorted(leaks, key=lambda leak: (leak.line, leak.kind, leak.label_id))


def find_leaks(
    heldout: Iterable[LabelRow], repo_root: Path = Path("."), roots: Sequence[Path] = SCAN_ROOTS
) -> list[Leak]:
    """All leaks of `heldout` rows across `files_to_scan(repo_root, roots)`; empty means clean.

    The E2 test calls it with the held-out half from
    `split.halves(split.load_labels(), split.load_heldout_ids())` and fails on
    any result, naming each file, line, kind and id.
    """
    rows = list(heldout)
    repo_root = Path(repo_root)
    leaks: list[Leak] = []
    for rel in files_to_scan(repo_root, roots):
        data = (repo_root / rel).read_bytes()
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            leaks.append(Leak(rel, 0, "unreadable", ""))
            leaks.extend(scan_text(rel, "", rows))  # its name is still checked
            continue
        leaks.extend(scan_text(rel, text, rows))
    return leaks
