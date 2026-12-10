"""The feed list (`config/sources.yaml`) and source ids (pipeline/README.md, `--sources`).

The file is read with a narrow parser instead of a YAML library, so the pipeline needs no
new dependency. It accepts exactly the shape the file uses: a `feeds:` key, then one
flow mapping per feed, `- {name: ..., topic: ..., url: "..."}`, with optional quotes
around values and `#` comments on their own lines. Anything else is an error, never a guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class SourcesError(ValueError):
    """The feed list can't be read."""


@dataclass(frozen=True)
class Feed:
    name: str
    topic: str
    url: str

    @property
    def id(self) -> str:
        return source_id(self.name)


def source_id(name: str) -> str:
    """`name` lower-cased, every run of non-alphanumeric characters replaced by `-`, trimmed."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


_ENTRY = re.compile(r"^\s*-\s*\{(?P<body>.*)\}\s*$")
_FIELD = re.compile(
    r"""\s*(?P<key>[A-Za-z_]+)\s*:\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<plain>[^,"']*?))\s*(?:,|$)"""
)
_FIELDS = ("name", "topic", "url")


def _parse_entry(body: str, lineno: int) -> Feed:
    values: dict[str, str] = {}
    pos = 0
    while pos < len(body):
        m = _FIELD.match(body, pos)
        if m is None or m.end() == pos:
            raise SourcesError(f"line {lineno}: can't read {body[pos:]!r}")
        key = m.group("key")
        value = next(v for v in (m.group("dq"), m.group("sq"), m.group("plain")) if v is not None).strip()
        if key in values:
            raise SourcesError(f"line {lineno}: {key} given twice")
        values[key] = value
        pos = m.end()
    if set(values) != set(_FIELDS):
        raise SourcesError(f"line {lineno}: expected exactly {', '.join(_FIELDS)}, got {', '.join(sorted(values))}")
    if not values["name"] or not values["url"] or not source_id(values["name"]):
        raise SourcesError(f"line {lineno}: empty name or url")
    return Feed(name=values["name"], topic=values["topic"], url=values["url"])


def parse_sources(text: str) -> list[Feed]:
    feeds: list[Feed] = []
    seen_key = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not seen_key:
            if stripped != "feeds:":
                raise SourcesError(f"line {lineno}: expected 'feeds:', got {stripped!r}")
            seen_key = True
            continue
        m = _ENTRY.match(line)
        if m is None:
            raise SourcesError(f"line {lineno}: expected '- {{name: ..., topic: ..., url: ...}}'")
        feeds.append(_parse_entry(m.group("body"), lineno))
    if not feeds:
        raise SourcesError("no feeds listed")
    ids = [f.id for f in feeds]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SourcesError(f"duplicate source ids: {', '.join(dupes)}")
    return feeds


def load_sources(path: Path) -> list[Feed]:
    return parse_sources(path.read_text(encoding="utf-8"))
