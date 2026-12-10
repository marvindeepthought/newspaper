"""The feed list (`config/sources.yaml`) and source ids (pipeline/README.md, `--sources`).

The file is read with a narrow parser instead of a YAML library, so the pipeline needs no
new dependency. It accepts exactly the shape the file uses: a `feeds:` key, then one
flow mapping per feed, `- {name: ..., topic: ..., url: "...", hosts: [..., ...]}`, with optional
quotes around values and `#` comments on their own lines. Anything else is an error, never a guess.

🆕 `hosts` is optional: the article hosts a feed's links may point at besides the feed URL's own host
(Kirushanth's card, 10 Dec; docs/decisions.md). It must be a flow list of plain host names, each
optionally quoted and optionally with a `:port`; a scalar, a mapping, a nested list or mapping, a
number, a boolean, a scheme, a path (even a lone `/`) or an empty item is an error.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class SourcesError(ValueError):
    """The feed list can't be read."""


@dataclass(frozen=True)
class Feed:
    name: str
    topic: str
    url: str
    hosts: tuple[str, ...] = field(default=())  # listed article hosts, file order (module docstring)

    def __post_init__(self) -> None:
        # Stored as a tuple so the frozen Feed stays hashable whatever sequence the caller passes.
        object.__setattr__(self, "hosts", tuple(self.hosts))

    @property
    def id(self) -> str:
        return source_id(self.name)


def source_id(name: str) -> str:
    """`name` lower-cased, every run of non-alphanumeric characters replaced by `-`, trimmed."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


_ENTRY = re.compile(r"^\s*-\s*\{(?P<body>.*)\}\s*$")
_KEY = re.compile(r"\s*(?P<key>[A-Za-z_]+)\s*:\s*")
_SCALAR = re.compile(r""""(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<plain>[^,"'\[\]{}]*)""")
_SEP = re.compile(r"\s*(?:,|$)")
_FIELDS = ("name", "topic", "url")
_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$")
# Plain (unquoted) items YAML would read as something other than a string.
_NOT_A_STRING = re.compile(
    r"^(?:[-+]?[0-9][0-9_]*(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
    r"|true|True|TRUE|false|False|FALSE|yes|Yes|YES|no|No|NO|on|On|ON|off|Off|OFF|null|Null|NULL|~)$"
)


def _scalar(body: str, pos: int, lineno: int) -> tuple[str, bool, int]:
    """The scalar at `pos`: (value, quoted, end). Raises on a list or mapping."""
    if pos < len(body) and body[pos] in "[{":
        raise SourcesError(f"line {lineno}: expected a plain value, got {body[pos:]!r}")
    m = _SCALAR.match(body, pos)
    if m is None:
        raise SourcesError(f"line {lineno}: can't read {body[pos:]!r}")
    quoted = m.group("plain") is None
    value = next(v for v in (m.group("dq"), m.group("sq"), m.group("plain")) if v is not None).strip()
    return value, quoted, m.end()


def _host_item(value: str, quoted: bool, lineno: int) -> str:
    if not quoted and _NOT_A_STRING.match(value):
        raise SourcesError(f"line {lineno}: hosts item {value!r} is not a string")
    if not value:
        raise SourcesError(f"line {lineno}: empty hosts item")
    if "://" in value:
        raise SourcesError(f"line {lineno}: hosts item {value!r} has a scheme; give the host only")
    if "/" in value:
        raise SourcesError(f"line {lineno}: hosts item {value!r} has a path; give the host only")
    if not _HOST.match(value):
        raise SourcesError(f"line {lineno}: hosts item {value!r} is not a host name")
    return value


def _hosts_list(body: str, pos: int, lineno: int) -> tuple[list[str], int]:
    """The flow list `[a, "b", 'c']` starting at `pos` (which is `[`): (items, end after `]`)."""
    if pos >= len(body) or body[pos] != "[":
        raise SourcesError(f"line {lineno}: hosts must be a list like [www.example.com], got {body[pos:]!r}")
    pos += 1
    items: list[str] = []
    while True:
        while pos < len(body) and body[pos] == " ":
            pos += 1
        if pos < len(body) and body[pos] == "]" and not items:
            return items, pos + 1
        value, quoted, pos = _scalar(body, pos, lineno)
        items.append(_host_item(value, quoted, lineno))
        while pos < len(body) and body[pos] == " ":
            pos += 1
        if pos < len(body) and body[pos] == ",":
            pos += 1
            continue
        if pos < len(body) and body[pos] == "]":
            return items, pos + 1
        raise SourcesError(f"line {lineno}: can't read hosts list at {body[pos:]!r}")


def _parse_entry(body: str, lineno: int) -> Feed:
    values: dict[str, str] = {}
    hosts: list[str] | None = None
    pos = 0
    while pos < len(body):
        k = _KEY.match(body, pos)
        if k is None:
            raise SourcesError(f"line {lineno}: can't read {body[pos:]!r}")
        key = k.group("key")
        if key in values or (key == "hosts" and hosts is not None):
            raise SourcesError(f"line {lineno}: {key} given twice")
        if key == "hosts":
            hosts, pos = _hosts_list(body, k.end(), lineno)
        else:
            values[key], _, pos = _scalar(body, k.end(), lineno)
        sep = _SEP.match(body, pos)
        if sep is None:
            raise SourcesError(f"line {lineno}: can't read {body[pos:]!r}")
        pos = sep.end()
    if set(values) != set(_FIELDS):
        given = sorted([*values, *(["hosts"] if hosts is not None else [])])
        raise SourcesError(f"line {lineno}: expected exactly {', '.join(_FIELDS)} (and optional hosts), "
                           f"got {', '.join(given)}")
    if not values["name"] or not values["url"] or not source_id(values["name"]):
        raise SourcesError(f"line {lineno}: empty name or url")
    return Feed(name=values["name"], topic=values["topic"], url=values["url"], hosts=tuple(hosts or ()))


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
