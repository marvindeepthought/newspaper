"""The weekly bug stream (issue O10). Pure: no network, no files.
Contract: ops/README.md, "Bug stream (issue O10)"."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ops.digest import safe
from ops.health import IST

MAX_SIGNATURE = 120
MAX_TITLE = 100
MAX_RUNS = 5
MAX_MERGES = 10
MAX_LISTED = 5  # lines of one kind in the section; the digest is one GitHub comment
WEEK = timedelta(days=7)

URL_TEXT = re.compile(r"""(?:https?://|www\.)[^\s"'`“”‘’)\]<>]*""", re.I)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
HEX_RUN = re.compile(r"[0-9a-f]{8,}", re.I)
IDENTIFIER = re.compile(r"[A-Za-z0-9_$.]{1,40}")
NUMBER = re.compile(r"(?P<exit>\b(?:exit code|exited) \d+)|\d+")
CLOSERS = {'"': '"', "`": "`", "“": "”", "”": "”"}
SINGLE = "'‘’"
BUG_ID = re.compile(r"B(\d+)\b")


@dataclass(frozen=True)
class Case:
    """One time a failure was seen."""

    signature: str
    at: datetime
    url: str


@dataclass(frozen=True)
class Bug:
    """One bug issue, open or closed."""

    number: int
    id: str | None  # "B3", from the title
    title: str
    url: str
    open: bool
    created: datetime
    closed: datetime | None = None
    key: str | None = None  # from the marker, only on issues the job wrote


@dataclass(frozen=True)
class Merged:
    """One pull request merged into main."""

    number: int
    title: str
    url: str
    at: datetime


@dataclass(frozen=True)
class New:
    signature: str
    count: int  # cases in the week


@dataclass(frozen=True)
class Regression:
    signature: str
    before: int
    after: int
    merge: Merged


@dataclass(frozen=True)
class Findings:
    to_file: tuple[New, ...] = ()
    held: tuple[New, ...] = ()
    regressions: tuple[Regression, ...] = ()
    back: tuple[Bug, ...] = ()
    open_count: int | None = 0  # None: the bug issues couldn't be read
    oldest_days: int | None = None
    decide: tuple[tuple[Bug, int], ...] = ()  # the bug and its age in days


def _is_word(text: str, i: int) -> bool:
    return 0 <= i < len(text) and text[i].isalnum()


def _hide_quotes(text: str) -> str:
    """Quoted text becomes <text>, except one plain identifier in single quotes; as app/src/report.ts does."""
    out: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        closer = CLOSERS.get(c)
        single = c in SINGLE and not _is_word(text, i - 1)
        if closer is None and not single:
            out.append(c)
            i += 1
            continue
        if closer is not None:
            end = text.find(closer, i + 1)
        else:  # an apostrophe inside a word doesn't close it
            end = next((j for j in range(i + 1, len(text)) if text[j] in SINGLE and not _is_word(text, j + 1)), -1)
        if end == -1:
            return "".join(out) + "<text>"
        keep = single and IDENTIFIER.fullmatch(text[i + 1:end])
        out.append(text[i:end + 1] if keep else "<text>")
        i = end + 1
    return "".join(out)


def signature(step: str, message: str) -> str:
    """One name for failures that differ only in a number, id, address or quoted text."""
    text = UUID.sub("<id>", URL_TEXT.sub("<url>", message))
    text = HEX_RUN.sub(
        lambda m: "<id>" if re.search(r"\d", m[0]) and re.search(r"[a-f]", m[0], re.I) else m[0], text
    )
    text = NUMBER.sub(lambda m: m["exit"] or "<n>", _hide_quotes(text))
    text = re.sub(r"\s+", " ", text).strip()
    return (f"{step}: {text}" if text else step)[:MAX_SIGNATURE]


def key(signature: str) -> str:
    return hashlib.sha256(signature.encode()).hexdigest()[:16]


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), IST)


def _ist(moment: datetime) -> date:
    return moment.astimezone(IST).date()


def _regression(times: Sequence[datetime], merge: Merged, end: datetime, doubled_min: int) -> tuple[int, int] | None:
    before = sum(merge.at - WEEK <= t < merge.at for t in times)
    after = sum(merge.at <= t < min(merge.at + WEEK, end) for t in times)
    first_ever = after > 0 and not any(t < merge.at for t in times)
    doubled = after >= 2 * before and after >= doubled_min
    return (before, after) if first_ever or doubled else None


def find(
    cases: Sequence[Case], bugs: Sequence[Bug], merges: Sequence[Merged], today: date, config: Mapping[str, Any]
) -> Findings:
    """`config` is the whole of config/health.toml. "Filed today" is read from the bugs' `created` and `key`."""
    cfg = config["bugs"]
    end = _midnight(today)
    start = end - WEEK
    times: dict[str, list[datetime]] = {}
    for case in cases:
        if case.at < end and not any(re.search(rf"{re.escape(text)}\b", case.signature) for text in cfg["ignore"]):
            times.setdefault(case.signature, []).append(case.at)
    week = Counter({s: n for s, at in times.items() if (n := sum(t >= start for t in at))})

    known = {b.key for b in bugs if b.key}
    new = [New(s, n) for s, n in sorted(week.items(), key=lambda i: (-i[1], i[0])) if key(s) not in known]
    filed_today = sum(b.key is not None and _ist(b.created) == today for b in bugs)
    room = max(0, cfg["max_drafts"] - filed_today)

    regressions = []
    for s in sorted(week):
        found = [
            Regression(s, *counts, m)
            for m in merges
            if end - 2 * WEEK <= m.at < end and (counts := _regression(times[s], m, end, cfg["doubled_min"]))
        ]
        if found:
            regressions.append(max(found, key=lambda r: (r.after - r.before, r.merge.at)))

    last = {key(s): max(times[s]) for s in week}
    back = [b for b in bugs if not b.open and b.closed and b.key in last and last[b.key] > b.closed]
    ages = sorted(((b, (today - _ist(b.created)).days) for b in bugs if b.open), key=lambda a: (-a[1], a[0].number))
    return Findings(
        to_file=tuple(new[:room]),
        held=tuple(new[room:]),
        regressions=tuple(regressions),
        back=tuple(back),
        open_count=len(ages),
        oldest_days=ages[0][1] if ages else None,
        decide=tuple(a for a in ages if a[1] > cfg["decide_days"]),
    )


def bug_id(title: str) -> str | None:
    m = BUG_ID.match(title)
    return m[0] if m else None


def next_number(bugs: Sequence[Bug]) -> int:
    return max((int(b.id[1:]) for b in bugs if b.id), default=0) + 1


def _merge_link(m: Merged) -> str:
    return f"[#{m.number} {safe(m.title)}]({m.url})"


def _day(moment: datetime) -> str:
    d = _ist(moment)
    return f"{d.day} {d:%b %Y}"


def draft(number: int, signature: str, cases: Sequence[Case], merges: Sequence[Merged] | None) -> tuple[str, str]:
    """(title, body). `cases` may hold other signatures too; only this one's are used. `merges` None: unread."""
    mine = sorted((c for c in cases if c.signature == signature), key=lambda c: c.at, reverse=True)
    first, last = mine[-1].at, mine[0].at
    since = _midnight(_ist(first) - timedelta(days=1))
    suspects = sorted((m for m in merges or () if since <= m.at <= first), key=lambda m: m.at, reverse=True)
    none = " couldn't be read" if merges is None else "" if suspects else " none"
    runs = list(dict.fromkeys(c.url for c in mine))[:MAX_RUNS]
    body = [
        f"<!-- bug:{key(signature)} -->",
        "Drafted by the weekly Health job. Not `ready`: Kirushanth decides whether it is worth fixing.",
        "",
        f"`` {signature.replace('`', "'")} ``",  # as code, so nothing in it can link or ping
        "",
        f"- First seen: {_day(first)}",
        f"- Last seen: {_day(last)}",
        f"- Cases in the last 21 days: {len(mine)}",
        "",
        "Runs, newest first:",
        "",
        *(f"- {url}" for url in runs),
        "",
        "Merged between the day before it was first seen and then:" + none,
    ]
    if suspects:
        body += ["", *(f"- {_merge_link(m)}" for m in suspects[:MAX_MERGES])]
    # A title is plain text on GitHub, so `<` stays; the zero-width space stops pings and references.
    title = re.sub(r"([@#])", "\\1\u200b", f"B{number} {signature}")[:MAX_TITLE]
    return title, "\n".join(body)


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _bug_link(b: Bug) -> str:
    return f"[{safe(b.title)}]({b.url})"


def section(findings: Findings, filed: Sequence[tuple[Bug, int]], unread: Sequence[str], today: date) -> str:
    """`filed`: the bugs this job opened today, each with its number of cases in the week."""
    f = findings
    not_filed = [*f.to_file, *f.held]
    opened = "unknown" if f.open_count is None else f.open_count
    head = f"Bugs: {len(filed) + len(not_filed)} new, {_count(len(f.regressions), 'regression')}, {opened} open"
    if f.oldest_days is not None:
        head += f", oldest {_count(f.oldest_days, 'day')}"
    kinds = [
        [f"- New: {_bug_link(b)}, {_count(n, 'case')}" for b, n in filed],
        [f"- New, not filed (the issue couldn't be opened): {safe(n.signature)}, {_count(n.count, 'case')}"
         for n in f.to_file],
        [f"- New, not filed (3 a week): {safe(n.signature)}, {_count(n.count, 'case')}" for n in f.held],
        [f"- After a merge: {safe(r.signature)}, {r.before} before and {r.after} after {_merge_link(r.merge)}"
         for r in sorted(f.regressions, key=lambda r: r.before - r.after)],
        [f"- Back after closing: {_bug_link(b)}" for b in f.back],
        [f"- Decide: {_bug_link(b)} has been open {age} days. Label it `ready` or close it." for b, age in f.decide],
    ]
    lines = []
    for kind in kinds:
        lines += kind[:MAX_LISTED]
        if len(kind) > MAX_LISTED:
            lines.append(f"{kind[0].split(': ')[0]}: and {len(kind) - MAX_LISTED} more")
    if unread:
        lines.append(f"- Couldn't read: {', '.join(unread)}")
    return "\n".join([head, "", *lines] if lines else [head])
