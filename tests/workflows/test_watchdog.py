"""O3: the criterion checks on `.github/workflows/watchdog.yml`, read as text.

Issue O3 (#36, docs/issues.md): "Check: crons `11 6 * * *` and `11 7 * * *` with `timezone: Asia/Kolkata`;
no secrets; logic only in the script." "CI (on the PR): the script runs against a simulated missing day and
fails as expected." The contract is pipeline/README.md, "Watchdog workflow (`watchdog.yml`), issue O3"
(TDD §11), plus "Watchdog" above it for the script's command line.

No YAML library is in the lockfile, so the file is read with the same small indentation-based reader as
tests/workflows/test_daily.py (copied here, not imported: test_daily's reader is bound to daily.yml).
Comments are dropped before the structural checks; the guard's `LIVE_KEY` check reads the raw text, as the
guard does. `if:` conditions are evaluated with test_daily.py's expression evaluator (copied).

Steps are run under bash in a temp folder with `git`, `date` and (in most tests) `python` stubbed: no
network, no real git remote, a fixed clock. Where the contract says "the real script", P9's
`python -m ops.watchdog` is run as a black box on `file://` sites only and only at times where it does not
read the live site.

Until the file exists (O3 step 3, under the owner's `approved-by-owner` label) every test here FAILS with
"watchdog.yml does not exist yet"; none is skipped.

One group is written on a reading the owner hasn't confirmed and is marked so it can be changed alone:
READING (`DAILY_LIVE` gate on scheduled runs; dispatch runs regardless), tests `test_reading_daily_live_*`.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ops.guard_cli import LIVE_KEY

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "watchdog.yml"
DAILY = WORKFLOWS / "daily.yml"

SITE = "https://newspaper-6e7.pages.dev"
TODAY = "2026-12-11"
FIXED_NOW = "2026-12-11T06:11:04+05:30"  # the stubbed `date`; before 07:11, so the script never reads the site
COMMAND = 'python -m ops.watchdog --now "$NOW" --data "$DATA" --site "$SITE"'
PR_PATHS = {
    ".github/workflows/watchdog.yml",
    "ops/watchdog.py",
    "pipeline/watchdog.py",
    "pipeline/fetch.py",
    "requirements-ci.txt",
}
NEVER_EVENTS = (
    "push",
    "pull_request_target",
    "workflow_run",
    "workflow_call",
    "repository_dispatch",
    "merge_group",
    "issue_comment",
    "issues",
    "discussion",
    "discussion_comment",
    "pull_request_review",
    "pull_request_review_comment",
    "release",
    "create",
    "delete",
)
# The simulated day's cases (contract table): name -> (NOW, DATA folder under sim/, SITE folder under sim/,
# expected exit, expected stdout).
CASES = {
    "missing-day": ("2026-12-11T06:11:00+05:30", "empty", "no-site", 1, "missing-run 2026-12-11"),
    "missing-edition": ("2026-12-11T07:11:00+05:30", "started", "no-site", 1, "missing-edition 2026-12-11"),
    "ok": ("2026-12-11T07:11:00+05:30", "started", "site", 0, "ok 2026-12-11"),
}


# ================================================================ reading the file


def raw() -> str:
    if not WORKFLOW.is_file():
        pytest.fail(
            ".github/workflows/watchdog.yml does not exist yet: O3 step 3 writes it (pipeline/README.md, "
            "'Watchdog workflow'); this check stays red until then",
            pytrace=False,
        )
    return WORKFLOW.read_text(encoding="utf-8")


def strip_comment(line: str) -> str:
    if line.lstrip().startswith("#"):
        return ""
    return re.sub(r"\s+#.*$", "", line).rstrip()


def code_lines() -> list[str]:
    return [strip_comment(line) for line in raw().splitlines()]


def code() -> str:
    return "\n".join(code_lines())


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def child_block(lines: list[str], i: int) -> list[str]:
    base = indent(lines[i])
    out = []
    for line in lines[i + 1 :]:
        if line.strip() and not line.lstrip().startswith("#") and indent(line) <= base:
            break
        out.append(line)
    return out


def scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def block_scalar(head: str, lines: list[str]) -> str:
    """A `|` or `>` block's text (folded with spaces for `>`)."""
    body = list(lines)
    while body and not body[-1].strip():
        body.pop()
    real = [line for line in body if line.strip()]
    if not real:
        return ""
    cut = min(indent(line) for line in real)
    text = [line[cut:] for line in body]
    if head.startswith(">"):
        return " ".join(t.strip() for t in text if t.strip())
    return "\n".join(text) + "\n"


def value_of(inline: str, nested: list[str]) -> str:
    v = strip_comment(inline).strip() if not inline.strip().startswith(("|", ">")) else inline.strip()
    if v[:1] in ("|", ">"):
        return block_scalar(v, nested)
    if not v and nested:
        return " ".join(scalar(strip_comment(n)) for n in nested if strip_comment(n).strip())
    return scalar(v)


def mapping(lines: list[str]) -> dict[str, str]:
    real = [line for line in lines if strip_comment(line).strip()]
    if not real:
        return {}
    level = min(indent(line) for line in real)
    out: dict[str, str] = {}
    for i, line in enumerate(lines):
        if not strip_comment(line).strip() or indent(line) != level:
            continue
        key, _, rest = line.strip().partition(":")
        out[scalar(key.strip())] = value_of(rest, child_block(lines, i))
    return out


@dataclass
class Step:
    job: str
    index: int
    fields: dict[str, str]
    env: dict[str, str]
    with_: dict[str, str]
    text: str  # raw lines of the step (comments kept)
    code: str  # comments stripped

    @property
    def id(self) -> str:
        return self.fields.get("id", "")

    @property
    def run(self) -> str | None:
        return self.fields.get("run")

    @property
    def uses(self) -> str:
        return self.fields.get("uses", "")

    @property
    def label(self) -> str:
        return f"{self.job} step {self.index} ({self.id or self.fields.get('name') or self.uses or '?'})"


@dataclass
class Job:
    name: str
    lines: list[str]  # raw lines (comments kept)
    keys: dict[str, str] = field(default_factory=dict)
    blocks: dict[str, list[str]] = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)

    @property
    def code(self) -> str:
        return "\n".join(strip_comment(line) for line in self.lines)

    def own_code(self) -> str:
        """The job's lines outside `steps:`."""
        out = []
        for key, value in self.keys.items():
            if key == "steps":
                continue
            out.append(f"{key}: {value}")
            out.extend(strip_comment(line) for line in self.blocks.get(key, []))
        return "\n".join(out)


def top_level() -> dict[str, tuple[str, list[str]]]:
    lines = raw().splitlines()
    out: dict[str, tuple[str, list[str]]] = {}
    for i, line in enumerate(lines):
        m = re.match(r"^(['\"]?[A-Za-z_-]+['\"]?)\s*:(.*)$", line)
        if m and not line.startswith(" "):
            out[scalar(m.group(1))] = (m.group(2), child_block(lines, i))
    return out


def on_block() -> tuple[str, list[str]]:
    top = top_level()
    for key in ("on", "true"):
        if key in top:
            return top[key]
    pytest.fail("watchdog.yml has no top-level on:", pytrace=False)


def parse_steps(job: str, lines: list[str]) -> list[Step]:
    items = [i for i, line in enumerate(lines) if re.match(r"^\s*-\s", line) and not line.lstrip().startswith("#")]
    if not items:
        return []
    level = min(indent(lines[i]) for i in items)
    heads = [i for i in items if indent(lines[i]) == level]
    found = []
    for n, head in enumerate(heads):
        end = heads[n + 1] if n + 1 < len(heads) else len(lines)
        chunk = lines[head:end]
        first = chunk[0]
        as_map = [first[:level] + "  " + first[level + 2 :], *chunk[1:]]
        fields: dict[str, str] = {}
        env: dict[str, str] = {}
        with_: dict[str, str] = {}
        key_level = level + 2
        for i, line in enumerate(as_map):
            m = re.match(r"^(\s*)([A-Za-z_-]+)\s*:(.*)$", line)
            if not m or len(m.group(1)) != key_level:
                continue
            key, rest, nested = m.group(2), m.group(3), child_block(as_map, i)
            if key == "env":
                env = mapping(nested)
            elif key == "with":
                with_ = mapping(nested)
            else:
                fields[key] = value_of(rest, nested)
        text = "\n".join(chunk)
        found.append(Step(job, n, fields, env, with_, text, "\n".join(strip_comment(c) for c in chunk)))
    return found


def jobs() -> dict[str, Job]:
    top = top_level()
    if "jobs" not in top:
        pytest.fail("watchdog.yml has no top-level jobs:", pytrace=False)
    body = top["jobs"][1]
    real = [line for line in body if strip_comment(line).strip()]
    level = min(indent(line) for line in real)
    out: dict[str, Job] = {}
    for i, line in enumerate(body):
        m = re.match(rf"^ {{{level}}}([A-Za-z0-9_-]+)\s*:\s*$", line)
        if not m:
            continue
        lines = child_block(body, i)
        job = Job(m.group(1), lines)
        kreal = [ln for ln in lines if strip_comment(ln).strip()]
        klevel = min(indent(ln) for ln in kreal) if kreal else 0
        for k, ln in enumerate(lines):
            km = re.match(rf"^ {{{klevel}}}([A-Za-z_-]+)\s*:(.*)$", ln)
            if not km:
                continue
            nested = child_block(lines, k)
            job.blocks[km.group(1)] = nested
            job.keys[km.group(1)] = value_of(km.group(2), nested) if km.group(1) != "steps" else ""
            if km.group(1) == "steps":
                job.steps = parse_steps(job.name, nested)
        out[job.name] = job
    return out


def job(name: str) -> Job:
    found = jobs()
    assert name in found, f"watchdog.yml has a `{name}` job; jobs are {sorted(found)}"
    return found[name]


def job_mapping(j: Job, key: str) -> dict[str, str]:
    if key not in j.blocks:
        return {}
    if j.keys.get(key) and not j.blocks[key]:
        return {"": j.keys[key]}
    return mapping(j.blocks[key])


def strip_run(step: Step) -> str:
    return "\n".join(strip_comment(line) for line in (step.run or "").splitlines())


def joined(text: str) -> str:
    return re.sub(r"\\\n\s*", " ", text)


def squash(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text).strip()


def one(found: list[Step], what: str) -> Step:
    assert len(found) == 1, f"one {what}; found {[s.label for s in found]}"
    return found[0]


def run_steps(j: Job) -> list[Step]:
    return [s for s in j.steps if s.run is not None]


def watchdog_steps(j: Job) -> list[Step]:
    return [s for s in run_steps(j) if re.search(r"\bops\.watchdog\b", strip_run(s))]


def check_step() -> Step:
    return one(watchdog_steps(job("watch")), "`python -m ops.watchdog` step in watch")


def probe_step() -> Step:
    return one([s for s in run_steps(job("watch")) if re.search(r"\bgit\s+ls-remote\b", strip_run(s))],
               "data-branch probe (`git ls-remote`) in watch")


def data_checkout() -> Step:
    found = [s for s in job("watch").steps
             if s.uses.startswith("actions/checkout@") and s.with_.get("ref", "") in ("data", "refs/heads/data")]
    return one(found, "checkout of ref: data in watch")


def summary_steps(j: Job) -> list[Step]:
    return [s for s in run_steps(j) if "GITHUB_STEP_SUMMARY" in strip_run(s)]


def summary_step(j: Job) -> Step:
    return one(summary_steps(j), f"step writing $GITHUB_STEP_SUMMARY in {j.name}")


def result_step() -> Step:
    """watch's last step: `if: always()`, after the check, neither the check nor the summary."""
    w = job("watch")
    check = check_step()
    found = [s for s in run_steps(w)
             if s.index > check.index and s not in summary_steps(w) and s != check
             and re.search(r"\balways\s*\(", s.fields.get("if", ""))]
    return one(found, "result step (`if: always()`, after the check) in watch")


def case_steps() -> list[Step]:
    return watchdog_steps(job("simulate"))


def make_sim_step() -> Step:
    found = [s for s in run_steps(job("simulate"))
             if re.search(r"\bmkdir\b", strip_run(s)) and "ops.watchdog" not in strip_run(s)]
    return one(found, "step making the simulated day (`mkdir`) in simulate")


def checkouts() -> list[Step]:
    return [s for j in jobs().values() for s in j.steps if s.uses.startswith("actions/checkout@")]


def setup_pythons(j: Job) -> list[Step]:
    return [s for s in j.steps if s.uses.startswith("actions/setup-python@")]


# ================================================================ a GitHub expression evaluator (from test_daily)


class Null:
    def __repr__(self) -> str:
        return "null"


NULL = Null()
_TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<op>==|!=|<=|>=|&&|\|\||[!<>(),\[\]])"
    r"|(?P<name>[A-Za-z_][\w-]*(?:\.[A-Za-z_*][\w-]*)*))"
)


def unwrap(expr: str) -> str:
    expr = expr.strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", expr, re.S)
    return (m.group(1) if m else expr).strip()


def tokens(expr: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    expr = expr.rstrip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            pytest.fail(f"can't read expression {expr!r} at {expr[pos:]!r}", pytrace=False)
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


def to_number(v: Any) -> float:
    if v is NULL:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if s == "":
            return 0.0
        try:
            return float(int(s, 16)) if s.lower().startswith("0x") else float(s)
        except ValueError:
            return float("nan")
    return float("nan")


def truthy(v: Any) -> bool:
    if v is NULL or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v == v and v != 0
    return True


def equal(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    if a is NULL and b is NULL:
        return True
    if isinstance(a, bool) and isinstance(b, bool):
        return a == b
    return to_number(a) == to_number(b)


def as_text(v: Any) -> str:
    if v is NULL:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


@dataclass
class Scenario:
    ctx: dict[str, Any]
    status: str = "success"  # the job's status so far: success, failure, cancelled


class Parser:
    def __init__(self, expr: str, sc: Scenario) -> None:
        self.toks = tokens(expr)
        self.i = 0
        self.sc = sc
        self.status_fn = False

    def peek(self) -> tuple[str, str] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, value: str | None = None) -> tuple[str, str]:
        tok = self.peek()
        if tok is None or (value is not None and tok[1] != value):
            pytest.fail(f"expression: expected {value!r}, got {tok!r}", pytrace=False)
        self.i += 1
        return tok

    def parse(self) -> Any:
        v = self.or_()
        if self.peek() is not None:
            pytest.fail(f"expression: trailing {self.toks[self.i:]!r}", pytrace=False)
        return v

    def or_(self) -> Any:
        v = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            right = self.and_()
            v = v if truthy(v) else right
        return v

    def and_(self) -> Any:
        v = self.cmp()
        while self.peek() == ("op", "&&"):
            self.take()
            right = self.cmp()
            v = right if truthy(v) else v
        return v

    def cmp(self) -> Any:
        v = self.unary()
        while self.peek() and self.peek()[1] in ("==", "!=", "<", ">", "<=", ">="):  # type: ignore[index]
            op = self.take()[1]
            right = self.unary()
            if op == "==":
                v = equal(v, right)
            elif op == "!=":
                v = not equal(v, right)
            else:
                a, b = to_number(v), to_number(right)
                v = {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        return v

    def unary(self) -> Any:
        if self.peek() == ("op", "!"):
            self.take()
            return not truthy(self.unary())
        return self.primary()

    def primary(self) -> Any:
        kind, value = self.take()
        if kind == "str":
            return value[1:-1].replace("''", "'")
        if kind == "num":
            return float(value)
        if value == "(":
            v = self.or_()
            self.take(")")
            return v
        if kind == "name":
            if self.peek() == ("op", "("):
                self.take("(")
                args = []
                if self.peek() != ("op", ")"):
                    args.append(self.or_())
                    while self.peek() == ("op", ","):
                        self.take()
                        args.append(self.or_())
                self.take(")")
                return self.call(value, args)
            if value == "true":
                return True
            if value == "false":
                return False
            if value == "null":
                return NULL
            v = self.sc.ctx.get(value, NULL)
            while self.peek() == ("op", "["):
                self.take("[")
                key = self.or_()
                self.take("]")
                v = self.sc.ctx.get(f"{value}.{as_text(key)}", NULL)
            return v
        pytest.fail(f"expression: unexpected {value!r}", pytrace=False)

    def call(self, name: str, args: list[Any]) -> Any:
        low = name.lower()
        if low in ("always", "success", "failure", "cancelled"):
            self.status_fn = True
            return {
                "always": True,
                "success": self.sc.status == "success",
                "failure": self.sc.status == "failure",
                "cancelled": self.sc.status == "cancelled",
            }[low]
        if low == "contains":
            hay, needle = args
            if isinstance(hay, list):
                return any(equal(x, needle) for x in hay)
            return as_text(needle).lower() in as_text(hay).lower()
        if low == "startswith":
            return as_text(args[0]).lower().startswith(as_text(args[1]).lower())
        if low == "endswith":
            return as_text(args[0]).lower().endswith(as_text(args[1]).lower())
        if low == "fromjson":
            parsed = json.loads(as_text(args[0]))
            return NULL if parsed is None else parsed
        if low == "format":
            text = as_text(args[0])
            for n, a in enumerate(args[1:]):
                text = text.replace("{" + str(n) + "}", as_text(a))
            return text
        pytest.fail(f"expression: function {name}() is outside what this check reads", pytrace=False)


def evaluate(expr: str, sc: Scenario) -> Any:
    return Parser(unwrap(expr), sc).parse()


def condition(expr: str | None, sc: Scenario) -> bool:
    """A job's or step's `if:` with GitHub's rule: no status function means `success() && (...)`."""
    if expr is None or not expr.strip():
        return sc.status == "success"
    p = Parser(unwrap(expr), sc)
    v = truthy(p.parse())
    if not p.status_fn:
        return sc.status == "success" and v
    if sc.status == "cancelled" and not re.search(r"\b(always|cancelled)\s*\(", expr, re.I):
        return False
    return v


def interpolate(value: str, sc: Scenario) -> str:
    return re.sub(r"\$\{\{(.*?)\}\}", lambda m: as_text(evaluate(m.group(1), sc)), value, flags=re.S)


def base_ctx(
    event: str = "schedule", ref: str = "refs/heads/main", daily_live: str = "true", runner_temp: str = "/tmp/rt",
    workspace: str = "/tmp/ws",
) -> dict[str, Any]:
    return {
        "github.event_name": event,
        "github.ref": ref,
        "github.ref_name": ref.rsplit("/", 1)[-1],
        "github.repository": "example-owner/example-repo",
        "github.run_id": "1",
        "github.run_attempt": "1",
        "github.sha": "0" * 40,
        "github.workspace": workspace,
        "runner.temp": runner_temp,
        "vars.DAILY_LIVE": daily_live,
        "vars.NEWS_RUNNER": "self-hosted-mac",
    }


def job_runs(name: str, ctx: dict[str, Any]) -> bool:
    j = job(name)
    sc = Scenario(dict(ctx))
    if "if" not in j.keys:
        return True
    return condition(j.keys["if"], sc)


# ---------------------------------------------------------------- running steps under bash


@dataclass
class Ran:
    code: int
    stdout: str
    stderr: str
    outputs: dict[str, str]
    calls: dict[str, list[list[str]]]
    summary: str


def write_stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def read_outputs(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    lines = path.read_text().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "<<" in line and "=" not in line.split("<<", 1)[0]:
            key, delim = line.split("<<", 1)
            value = []
            i += 1
            while i < len(lines) and lines[i] != delim:
                value.append(lines[i])
                i += 1
            out[key] = "\n".join(value)
        elif "=" in line:
            key, _, text = line.partition("=")
            out[key] = text
        i += 1
    return out


def shell_flags(step: Step) -> list[str]:
    shell = step.fields.get("shell", "")
    if shell == "":
        return ["-e"]
    if shell == "bash":
        return ["-e", "-o", "pipefail"]
    pytest.fail(f"{step.label} uses shell {shell!r}; these checks run bash", pytrace=False)


REAL_PYTHON = f'exec "{sys.executable}" "$@"\n'


class Runner:
    """One job's runner: a temp workspace, RUNNER_TEMP and step summary shared by the steps it runs."""

    def __init__(self, tmp: Path, stubs: dict[str, str], real_python: bool = False) -> None:
        if shutil.which("bash") is None:
            pytest.fail("bash is needed to run the workflow's steps", pytrace=False)
        self.tmp = tmp
        for d in ("bin", "home", "ws", "runner-temp"):
            (tmp / d).mkdir(parents=True, exist_ok=True)
        self.log = tmp / "calls"
        all_stubs = dict(stubs)
        if real_python:
            all_stubs.setdefault("python", REAL_PYTHON)
            all_stubs.setdefault("python3", REAL_PYTHON)
        for name, body in all_stubs.items():
            write_stub(
                tmp / "bin" / name,
                f'{{ printf "%s\\037" "{name}"; for a in "$@"; do printf "%s\\037" "$a"; done; '
                f'printf "\\036"; }} >> "{self.log}"\n'
                + body,
            )
        (tmp / "gh-summary").write_text("")
        self.n = 0

    @property
    def runner_temp(self) -> Path:
        return self.tmp / "runner-temp"

    @property
    def workspace(self) -> Path:
        return self.tmp / "ws"

    def ctx(self, **kw: Any) -> dict[str, Any]:
        return base_ctx(runner_temp=str(self.runner_temp), workspace=str(self.workspace), **kw)

    def run(self, step: Step, ctx: dict[str, Any]) -> Ran:
        assert step.run is not None, f"{step.label} is a run: step"
        self.n += 1
        out_file = self.tmp / f"gh-output-{self.n}"
        out_file.write_text("")
        if self.log.exists():
            self.log.unlink()
        env = {
            "PATH": f"{self.tmp / 'bin'}:/usr/bin:/bin",
            "HOME": str(self.tmp / "home"),
            "LC_ALL": "C",
            "TZ": "UTC",
            "PYTHONPATH": str(ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            # Any stray HTTP request fails fast on a closed local port instead of reaching the network.
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9",
            "http_proxy": "http://127.0.0.1:9",
            "GITHUB_OUTPUT": str(out_file),
            "GITHUB_ENV": str(self.tmp / "gh-env"),
            "GITHUB_STEP_SUMMARY": str(self.tmp / "gh-summary"),
            "GITHUB_PATH": str(self.tmp / "gh-path"),
            "GITHUB_WORKSPACE": str(self.workspace),
            "GITHUB_REPOSITORY": "example-owner/example-repo",
            "GITHUB_RUN_ID": "1",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_EVENT_NAME": as_text(ctx.get("github.event_name", "")),
            "GITHUB_REF": as_text(ctx.get("github.ref", "")),
            "GITHUB_SERVER_URL": "https://github.com",
            "RUNNER_TEMP": str(self.runner_temp),
            "CI": "true",
            "GITHUB_ACTIONS": "true",
        }
        sc = Scenario(dict(ctx))
        top = top_level()
        layers = [mapping(top["env"][1]) if "env" in top else {}, job_mapping(job(step.job), "env"), step.env]
        for layer in layers:
            for key, value in layer.items():
                env[key] = interpolate(value, sc)
        script = self.tmp / f"step-{self.n}.sh"
        script.write_text(step.run)
        done = subprocess.run(
            ["bash", "--noprofile", "--norc", *shell_flags(step), str(script)],
            cwd=self.workspace, env=env, capture_output=True, text=True, timeout=60, check=False,
        )
        calls: dict[str, list[list[str]]] = {}
        if self.log.exists():
            for rec in self.log.read_text().split("\x1e")[:-1]:
                parts = rec.split("\x1f")[:-1]
                calls.setdefault(parts[0], []).append(parts[1:])
        return Ran(done.returncode, done.stdout, done.stderr, read_outputs(out_file), calls,
                   (self.tmp / "gh-summary").read_text())


def flag(argv: list[str], name: str) -> str | None:
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def watchdog_calls(ran: Ran) -> list[list[str]]:
    return [argv for name in ("python", "python3") for argv in ran.calls.get(name, [])
            if argv[:2] == ["-m", "ops.watchdog"]]


def date_stub(now: str = FIXED_NOW) -> str:
    return f'printf "%s\\n" "${{TZ:-}}" >> "$(dirname "$0")/../date-tz"\necho "{now}"\n'


def git_stub(exit_code: int) -> str:
    return f"exit {exit_code}\n"


def fixed_python(line: str, exit_code: int) -> str:
    """A `python` that prints `line` and exits `exit_code` for `-m ops.watchdog`; anything else exits 0."""
    return f'if [ "$1 $2" = "-m ops.watchdog" ]; then printf "%s\\n" "{line}"; exit {exit_code}; fi\nexit 0\n'


# A `python` that answers each simulated case as the contract's table says, keyed on its own arguments.
TABLE_PYTHON = r"""
if [ "$1 $2" != "-m ops.watchdog" ]; then exit 0; fi
now= data= site=
while [ $# -gt 0 ]; do
  case "$1" in
    --now) now=$2; shift 2;;
    --data) data=${2%/}; shift 2;;
    --site) site=${2%/}; shift 2;;
    *) shift;;
  esac
done
case "$now|${data##*/}|${site##*/}" in
  2026-12-11T06:11:00+05:30\|empty\|no-site) echo "missing-run 2026-12-11"; exit 1;;
  2026-12-11T07:11:00+05:30\|started\|no-site) echo "missing-edition 2026-12-11"; exit 1;;
  2026-12-11T07:11:00+05:30\|started\|site) echo "ok 2026-12-11"; exit 0;;
esac
echo "unexpected case $now $data $site"; exit 7
"""


def case_of(argv: list[str]) -> str | None:
    now = flag(argv, "--now") or ""
    data = (flag(argv, "--data") or "").rstrip("/").rsplit("/", 1)[-1]
    site = (flag(argv, "--site") or "").rstrip("/").rsplit("/", 1)[-1]
    for name, (c_now, c_data, c_site, _, _) in CASES.items():
        if (now, data, site) == (c_now, c_data, c_site):
            return name
    return None


def simulate_prefix(r: Runner, ctx: dict[str, Any]) -> None:
    """Run simulate's steps before the cases (install skipped, uses: steps skipped)."""
    first_case = min(s.index for s in case_steps())
    for step in run_steps(job("simulate")):
        if step.index >= first_case:
            break
        if re.search(r"\bpip3?\s+install\b|\bpython3?\s+-m\s+pip\b", strip_run(step)):
            continue
        ran = r.run(step, ctx)
        assert ran.code == 0, f"{step.label} fails: {ran.stdout} {ran.stderr}"


def identify_cases(tmp: Path) -> dict[str, Step]:
    """Map each simulate case step to its case by the arguments it passes (recording, table-faithful python)."""
    r = Runner(tmp, {"python": TABLE_PYTHON, "python3": TABLE_PYTHON})
    ctx = r.ctx(event="pull_request", ref="refs/pull/1/merge")
    simulate_prefix(r, ctx)
    found: dict[str, Step] = {}
    for step in case_steps():
        ran = r.run(step, ctx)
        calls = watchdog_calls(ran)
        assert len(calls) == 1, f"{step.label} runs the script once: {ran.calls} {ran.stderr}"
        name = case_of(calls[0])
        assert name is not None, f"{step.label} runs a case outside the contract's table: {calls[0]}"
        assert name not in found, f"case {name} runs twice ({found[name].label}, {step.label})"
        found[name] = step
    return found


def run_case(tmp: Path, step: Step, python: str) -> Ran:
    r = Runner(tmp, {"python": python, "python3": python})
    ctx = r.ctx(event="pull_request", ref="refs/pull/1/merge")
    simulate_prefix(r, ctx)
    return r.run(step, ctx)


# ================================================================ criterion 1 "check": triggers and crons


def split_items(lines: list[str]) -> list[list[str]]:
    real = [ln for ln in lines if strip_comment(ln).strip()]
    if not real:
        return []
    level = min(indent(ln) for ln in real)
    items: list[list[str]] = []
    for ln in lines:
        if not strip_comment(ln).strip():
            continue
        if indent(ln) == level and ln.strip().startswith("- "):
            items.append([ln])
        elif items:
            items[-1].append(ln)
    return items


def events() -> dict[str, list[str]]:
    inline, body = on_block()
    if inline.strip():
        return {e.strip(" '\""): [] for e in inline.strip().strip("[]").split(",")}
    real = [ln for ln in body if strip_comment(ln).strip()]
    level = min(indent(ln) for ln in real)
    out = {}
    for i, ln in enumerate(body):
        m = re.match(rf"^ {{{level}}}([A-Za-z_]+)\s*:", strip_comment(ln))
        if m:
            out[m.group(1)] = child_block(body, i)
    return out


def schedule_items() -> list[dict[str, str]]:
    _, body = on_block()
    for i, line in enumerate(body):
        if re.match(r"^\s*schedule\s*:\s*$", strip_comment(line)):
            return [mapping([ln[:indent(ln)] + "  " + ln.strip()[2:] if n == 0 else ln for n, ln in enumerate(item)])
                    for item in split_items(child_block(body, i))]
    return []


def list_value(lines: list[str], key: str) -> list[str] | None:
    """`key: [a, b]` or `key:` followed by `- a` items, at the block's own level."""
    real = [ln for ln in lines if strip_comment(ln).strip()]
    if not real:
        return None
    level = min(indent(ln) for ln in real)
    for i, ln in enumerate(lines):
        m = re.match(rf"^ {{{level}}}{re.escape(key)}\s*:(.*)$", strip_comment(ln))
        if not m:
            continue
        inline = m.group(1).strip()
        if inline:
            return [scalar(x) for x in inline.strip("[]").split(",") if x.strip()]
        return [scalar(strip_comment(c).strip()[2:]) for c in child_block(lines, i)
                if strip_comment(c).strip().startswith("- ")]
    return None


def test_o3_check_crons_are_exactly_11_6_and_11_7() -> None:
    crons = sorted(item.get("cron", "") for item in schedule_items())
    assert crons == ["11 6 * * *", "11 7 * * *"], f"schedule crons: {crons}"


def test_o3_check_every_cron_has_timezone_asia_kolkata() -> None:
    items = schedule_items()
    assert len(items) == 2, items
    for item in items:
        assert item.get("timezone") == "Asia/Kolkata", f"schedule entry {item} has no timezone: Asia/Kolkata"


def test_o3_check_triggers_are_schedule_dispatch_and_pull_request_only() -> None:
    assert set(events()) == {"schedule", "workflow_dispatch", "pull_request"}, sorted(events())


def test_o3_check_never_a_push_call_comment_or_target_event() -> None:
    text = code()
    for event in NEVER_EVENTS:
        assert not re.search(rf"^\s*(?:-\s+)?{event}\s*:", text, re.M), f"{event}: appears"
    assert "pull_request_target" not in raw()
    assert "workflow_call" not in text and "repository_dispatch" not in text


def test_o3_check_dispatch_has_no_inputs() -> None:
    body = "\n".join(strip_comment(ln) for ln in events()["workflow_dispatch"])
    assert not re.search(r"^\s*inputs\s*:", body, re.M), f"workflow_dispatch has inputs: {body}"
    assert not re.search(r"\binputs\.|github\.event\.inputs", code()), "the file reads a dispatch input"


def test_o3_check_pull_request_is_main_with_the_contracts_paths() -> None:
    body = events()["pull_request"]
    assert list_value(body, "branches") == ["main"], f"pull_request branches: {list_value(body, 'branches')}"
    paths = list_value(body, "paths")
    assert paths is not None and set(paths) == PR_PATHS and len(paths) == len(PR_PATHS), f"paths: {paths}"


def test_o3_check_pull_request_paths_include_the_workflow_itself() -> None:
    paths = list_value(events()["pull_request"], "paths") or []
    assert ".github/workflows/watchdog.yml" in paths, paths


def test_o3_check_jobs_are_watch_and_simulate() -> None:
    assert set(jobs()) == {"watch", "simulate"}, sorted(jobs())


def test_o3_check_job_timeouts_are_5_and_10_minutes() -> None:
    assert job("watch").keys.get("timeout-minutes") == "5", job("watch").keys.get("timeout-minutes")
    assert job("simulate").keys.get("timeout-minutes") == "10", job("simulate").keys.get("timeout-minutes")


# ================================================================ criterion 1 "no secrets"


def test_o3_no_secrets_no_secret_named_anywhere() -> None:
    assert not re.search(r"\bsecrets\s*\.|\bsecrets\s*\[", code()), "watchdog.yml names a secret"
    assert not re.search(r"\bsecrets\s*:", code()), "watchdog.yml passes secrets"


def test_o3_no_secrets_no_github_token_in_the_file() -> None:
    assert not re.search(r"GITHUB_TOKEN|github\.token|\btoken\s*:", code()), "watchdog.yml names a token"


def test_o3_no_secrets_no_environment() -> None:
    assert not re.search(r"^\s*environment\s*:", code(), re.M), "watchdog.yml names an environment"


def test_o3_no_secrets_guard_live_key_pattern_does_not_match() -> None:
    assert not LIVE_KEY.search(raw()), "the guard's LIVE_KEY pattern matches watchdog.yml"


def test_o3_no_secrets_top_level_permissions_are_contents_read_only() -> None:
    top = top_level()
    assert "permissions" in top, "top-level permissions:"
    inline, body = top["permissions"]
    assert not strip_comment(inline).strip(), f"permissions is a mapping, not {inline.strip()!r}"
    assert mapping(body) == {"contents": "read"}, mapping(body)


def test_o3_no_secrets_no_job_sets_permissions() -> None:
    for name, j in jobs().items():
        assert "permissions" not in j.keys, f"job {name} sets permissions:"


def test_o3_no_secrets_every_checkout_persists_no_credentials() -> None:
    found = checkouts()
    assert found, "watchdog.yml checks out the repo"
    for step in found:
        assert step.with_.get("persist-credentials") == "false", step.label


def test_o3_no_secrets_actions_pinned_to_commit_shas() -> None:
    used = [s.uses for j in jobs().values() for s in j.steps if s.uses]
    assert used
    for u in used:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), u


def test_o3_no_secrets_actions_pinned_to_the_same_shas_as_daily() -> None:
    daily = DAILY.read_text(encoding="utf-8")
    pins = dict(re.findall(r"uses:\s*([\w.-]+/[\w.-]+)@([0-9a-f]{40})", daily))
    for j in jobs().values():
        for s in j.steps:
            if not s.uses:
                continue
            action, _, sha = s.uses.partition("@")
            assert action in pins, f"{s.label} uses {action}, which daily.yml doesn't pin"
            assert sha == pins[action], f"{s.label}: {action}@{sha}, daily.yml pins {pins[action]}"


def test_o3_no_secrets_only_checkout_and_setup_python_actions() -> None:
    for j in jobs().values():
        for s in j.steps:
            if s.uses:
                assert s.uses.split("@")[0] in ("actions/checkout", "actions/setup-python"), s.label


def test_o3_no_secrets_no_concurrency() -> None:
    assert not re.search(r"^\s*concurrency\s*:", code(), re.M), "watchdog.yml has a concurrency: block"
    assert "pages-production" not in code()


def test_o3_no_secrets_both_jobs_run_on_ubuntu_latest_literally() -> None:
    for name in ("watch", "simulate"):
        assert job(name).keys.get("runs-on") == "ubuntu-latest", f"{name} runs-on: {job(name).keys.get('runs-on')!r}"
    assert "NEWS_RUNNER" not in code(), "the watchdog never follows vars.NEWS_RUNNER"


def test_o3_no_secrets_no_expression_inside_any_run_script() -> None:
    for j in jobs().values():
        for step in run_steps(j):
            assert "${{" not in strip_run(step), f"{step.label} has ${{{{ }}}} inside run: (use env:)"


def test_o3_no_secrets_watch_setup_python_has_no_cache() -> None:
    found = setup_pythons(job("watch"))
    assert len(found) == 1, [s.label for s in found]
    assert found[0].with_.get("python-version") == "3.12", found[0].with_
    assert "cache" not in found[0].with_, f"{found[0].label} sets cache:"
    assert not any(s.uses.startswith("actions/cache") for s in job("watch").steps)


def test_o3_no_secrets_simulate_uses_python_3_12() -> None:
    found = setup_pythons(job("simulate"))
    assert len(found) == 1, [s.label for s in found]
    assert found[0].with_.get("python-version") == "3.12", found[0].with_


def test_o3_no_secrets_writes_nothing_outside_the_runner() -> None:
    text = code()
    for pattern, what in (
        (r"actions/upload-artifact", "an artifact upload"),
        (r"\bgit\s+(push|commit|tag)\b", "a git write"),
        (r"\bgh\s", "the gh CLI"),
        (r"\bwrangler\b|pipeline\.deploy", "a deploy"),
        (r"\bnpm\b|\bnpx\b", "npm"),
    ):
        assert not re.search(pattern, text), f"watchdog.yml has {what}"


# ================================================================ criterion 1 "logic only in the script"


def all_run_text() -> str:
    return "\n".join(joined(strip_run(s)) for j in jobs().values() for s in run_steps(j))


def test_o3_logic_only_python_is_pip_install_and_ops_watchdog() -> None:
    for line in all_run_text().splitlines():
        for m in re.finditer(r"(?<![\w./-])(python3?|pip3?)(?![\w.-])(.*)$", line):
            what, rest = m.group(1), m.group(2).strip()
            if what.startswith("pip"):
                assert re.match(r"install\s+--require-hashes\s+-r\s+requirements-ci\.txt\b", rest), line
            else:
                assert re.match(r"-m\s+(ops\.watchdog|pip\s+install\s+--require-hashes)\b", rest), line


def test_o3_logic_both_jobs_install_with_require_hashes() -> None:
    for name in ("watch", "simulate"):
        text = "\n".join(joined(strip_run(s)) for s in run_steps(job(name)))
        assert re.search(r"\bpip3?\s+install\s+--require-hashes\s+-r\s+requirements-ci\.txt\b", text), name


def test_o3_logic_no_inline_code_or_fetch_tools() -> None:
    text = all_run_text()
    for pattern, what in (
        (r"\bpython3?\s+-c\b", "python -c"),
        (r"(?<!\w)<<-?\s*['\"]?\w", "a heredoc"),
        (r"(?<![\w-])curl\b", "curl"),
        (r"(?<![\w-])wget\b", "wget"),
        (r"(?<![\w-])jq\b", "jq"),
        (r"(?<![\w-])node\b", "node"),
        (r"(?<![\w-])(perl|ruby|awk|gawk)\b", "another interpreter"),
    ):
        assert not re.search(pattern, text), f"a run: script uses {what}"


def test_o3_logic_date_is_only_read_never_compared() -> None:
    text = all_run_text()
    uses = list(re.finditer(r"(?:^|[\s;&|($`])date(?=\s|$|\))(.*)", text, re.M))
    for m in uses:
        assert m.group(1).strip().startswith("--iso-8601=seconds"), f"`date` used as: date{m.group(1)}"
    assert len(uses) <= 1, "only the check step reads the clock"
    assert not re.search(r"\$\(\s*date\b[^)]*\+%|\bdate\s+-d\b|\bdate\s+\+", text)


def test_o3_logic_the_check_step_is_the_only_watch_step_running_the_script() -> None:
    assert check_step().id == "check", f"{check_step().label}: the check step has `id: check`"


def test_o3_logic_check_and_every_case_use_the_identical_command_line() -> None:
    steps = [check_step(), *case_steps()]
    assert len(case_steps()) == 3, f"simulate has three case steps: {[s.label for s in case_steps()]}"
    for step in steps:
        lines = [squash(ln) for ln in joined(strip_run(step)).splitlines() if "ops.watchdog" in ln]
        assert len(lines) == 1, f"{step.label} runs the script once: {lines}"
        assert COMMAND in lines[0], f"{step.label}: {lines[0]!r} doesn't hold `{COMMAND}`"


def test_o3_logic_watch_site_is_the_literal_live_url() -> None:
    assert check_step().env.get("SITE") == SITE, f"check env SITE: {check_step().env.get('SITE')!r}"


def test_o3_logic_watch_never_reads_runs_or_editions_itself() -> None:
    w = job("watch")
    for step in run_steps(w):
        script = strip_run(step)
        for pattern in (r"\bruns/", r"\beditions/", r"edition_date", r"\b20\d\d-\d\d-\d\d\b", r"pages\.dev/"):
            assert not re.search(pattern, script), f"{step.label} reads {pattern} itself: logic belongs in the script"


@pytest.mark.parametrize("code_", ["0", "1", "2"])
def test_o3_logic_check_step_records_line_and_code_and_exits_0(tmp_path: Path, code_: str) -> None:
    line = {"0": "ok 2026-12-11", "1": "missing-run 2026-12-11", "2": "usage: bad flag"}[code_]
    stub = fixed_python(line, int(code_))
    r = Runner(tmp_path, {"python": stub, "python3": stub, "date": date_stub()})
    ran = r.run(check_step(), {**r.ctx(), "steps.data.outputs.present": "false"})
    assert ran.code == 0, f"the check step always exits 0: {ran.stdout} {ran.stderr}"
    assert ran.outputs.get("code") == code_, ran.outputs
    assert ran.outputs.get("line") == line, ran.outputs


def test_o3_logic_check_now_is_the_jobs_start_in_ist(tmp_path: Path) -> None:
    stub = fixed_python("ok 2026-12-11", 0)
    r = Runner(tmp_path, {"python": stub, "python3": stub, "date": date_stub()})
    ran = r.run(check_step(), {**r.ctx(), "steps.data.outputs.present": "true"})
    [argv] = watchdog_calls(ran) or [[]]
    assert argv, f"check made no `python -m ops.watchdog` call: {ran.calls} {ran.stderr}"
    assert flag(argv, "--now") == FIXED_NOW, argv
    assert ran.calls.get("date") == [["--iso-8601=seconds"]], ran.calls.get("date")
    tz = (tmp_path / "date-tz").read_text().split()
    assert tz == ["Asia/Kolkata"], f"date runs with TZ=Asia/Kolkata, got {tz}"


def test_o3_logic_check_passes_the_live_site_and_data_when_present(tmp_path: Path) -> None:
    stub = fixed_python("ok 2026-12-11", 0)
    r = Runner(tmp_path, {"python": stub, "python3": stub, "date": date_stub()})
    ran = r.run(check_step(), {**r.ctx(), "steps.data.outputs.present": "true"})
    [argv] = watchdog_calls(ran) or [[]]
    assert argv, f"no call: {ran.stderr}"
    assert flag(argv, "--site") == SITE, argv
    data = flag(argv, "--data") or ""
    assert data.rstrip("/") in ("data", "./data", str(r.workspace / "data")), argv


def test_o3_logic_check_passes_an_empty_folder_when_data_is_missing(tmp_path: Path) -> None:
    stub = fixed_python("missing-run 2026-12-11", 1)
    r = Runner(tmp_path, {"python": stub, "python3": stub, "date": date_stub()})
    ran = r.run(check_step(), {**r.ctx(), "steps.data.outputs.present": "false"})
    [argv] = watchdog_calls(ran) or [[]]
    assert argv, f"no call: {ran.stderr}"
    data = Path((flag(argv, "--data") or "").rstrip("/"))
    assert data == r.runner_temp / "no-data", f"--data {data}, expected $RUNNER_TEMP/no-data"
    assert data.is_dir() and not any(data.iterdir()), "the step creates $RUNNER_TEMP/no-data, empty"


@pytest.mark.parametrize(("code_", "expected"), [("0", 0), ("1", 1)])
def test_o3_logic_result_step_exits_with_the_scripts_code(tmp_path: Path, code_: str, expected: int) -> None:
    line = "ok 2026-12-11" if code_ == "0" else "missing-run 2026-12-11"
    r = Runner(tmp_path, {})
    check = check_step()
    ctx = {**r.ctx(), f"steps.{check.id}.outputs.code": code_, f"steps.{check.id}.outputs.line": line,
           f"steps.{check.id}.outcome": "success", f"steps.{check.id}.conclusion": "success"}
    ran = r.run(result_step(), ctx)
    assert ran.code == expected, f"result exits {ran.code} for script code {code_}: {ran.stdout} {ran.stderr}"


def test_o3_logic_result_step_annotates_the_line_on_failure(tmp_path: Path) -> None:
    r = Runner(tmp_path, {})
    check = check_step()
    ctx = {**r.ctx(), f"steps.{check.id}.outputs.code": "1",
           f"steps.{check.id}.outputs.line": "missing-edition 2026-12-11"}
    ran = r.run(result_step(), ctx)
    assert "::error::missing-edition 2026-12-11" in ran.stdout + ran.stderr, ran.stdout


@pytest.mark.parametrize("code_", ["2", ""], ids=["usage-error", "check-never-ran"])
def test_o3_logic_result_step_fails_on_any_other_or_missing_code(tmp_path: Path, code_: str) -> None:
    r = Runner(tmp_path, {})
    check = check_step()
    ctx = r.ctx()
    if code_:
        ctx[f"steps.{check.id}.outputs.code"] = code_
        ctx[f"steps.{check.id}.outputs.line"] = "usage: something"
    else:
        ctx[f"steps.{check.id}.outcome"] = "skipped"
    ran = r.run(result_step(), ctx)
    assert ran.code != 0, f"result passes with code {code_!r}: {ran.stdout}"


def test_o3_logic_summary_writes_the_scripts_line(tmp_path: Path) -> None:
    r = Runner(tmp_path, {})
    check = check_step()
    ctx = {**r.ctx(), f"steps.{check.id}.outputs.code": "1",
           f"steps.{check.id}.outputs.line": "missing-run 2026-12-11"}
    ran = r.run(summary_step(job("watch")), ctx)
    assert ran.code == 0, ran.stderr
    assert "watchdog: missing-run 2026-12-11" in ran.summary, ran.summary


def test_o3_logic_summary_says_no_result_when_the_check_did_not_run(tmp_path: Path) -> None:
    r = Runner(tmp_path, {})
    ctx = {**r.ctx(), f"steps.{check_step().id}.outcome": "skipped"}
    ran = r.run(summary_step(job("watch")), ctx)
    assert ran.code == 0, ran.stderr
    assert "watchdog: no result (the check did not run)" in ran.summary, ran.summary


def test_o3_logic_summary_and_result_run_after_a_failed_step() -> None:
    sc = Scenario(base_ctx(), status="failure")
    for step in (summary_step(job("watch")), result_step()):
        assert condition(step.fields.get("if"), sc), f"{step.label} runs after a failure (`if: always()`)"


def test_o3_logic_summary_and_result_come_after_the_check() -> None:
    check = check_step()
    assert summary_step(job("watch")).index > check.index
    assert result_step().index > check.index


# ---------------------------------------------------------------- watch: probe and data checkout


@pytest.mark.parametrize(("git_exit", "present"), [(0, "true"), (2, "false")])
def test_o3_watch_probe_writes_present(tmp_path: Path, git_exit: int, present: str) -> None:
    r = Runner(tmp_path, {"git": git_stub(git_exit)})
    ran = r.run(probe_step(), r.ctx())
    assert ran.code == 0, f"probe with git exit {git_exit}: {ran.stderr}"
    assert ran.outputs.get("present") == present, ran.outputs
    argv = ran.calls.get("git", [[]])[0]
    assert argv[:1] == ["ls-remote"] and "--exit-code" in argv and "--heads" in argv, argv
    assert argv[-2:] == ["origin", "data"], argv


@pytest.mark.parametrize("git_exit", [1, 128])
def test_o3_watch_probe_fails_on_any_other_git_exit(tmp_path: Path, git_exit: int) -> None:
    r = Runner(tmp_path, {"git": git_stub(git_exit)})
    ran = r.run(probe_step(), r.ctx())
    assert ran.code != 0, f"probe passes with git exit {git_exit}"


def test_o3_watch_probe_has_id_data() -> None:
    assert probe_step().id == "data", probe_step().label


def test_o3_watch_data_checkout_is_read_only_shallow_at_data() -> None:
    s = data_checkout()
    assert s.with_.get("path", "").rstrip("/") in ("data", "./data"), s.with_
    assert s.with_.get("fetch-depth") == "1", s.with_
    assert s.with_.get("persist-credentials") == "false", s.with_


@pytest.mark.parametrize(("present", "runs"), [("true", True), ("false", False), ("", False)])
def test_o3_watch_data_checkout_only_when_present(present: str, runs: bool) -> None:
    sc = Scenario({**base_ctx(), "steps.data.outputs.present": present})
    assert condition(data_checkout().fields.get("if"), sc) is runs, f"present={present!r}"


def test_o3_watch_steps_in_order_probe_checkout_check() -> None:
    assert probe_step().index < data_checkout().index < check_step().index


def test_o3_watch_missing_branch_gives_missing_run_and_a_red_run(tmp_path: Path) -> None:
    """Contract: probe, check and result under bash, git stubbed to exit 2, the real script: exit 1."""
    r = Runner(tmp_path, {"git": git_stub(2), "date": date_stub()}, real_python=True)
    ctx = r.ctx()
    probe = r.run(probe_step(), ctx)
    assert probe.code == 0 and probe.outputs.get("present") == "false", (probe.outputs, probe.stderr)
    ctx["steps.data.outputs.present"] = "false"
    ctx["steps.data.outcome"] = "success"
    assert not condition(data_checkout().fields.get("if"), Scenario(ctx)), "data checkout runs without a branch"
    check = r.run(check_step(), ctx)
    assert check.code == 0, check.stderr
    assert (check.outputs.get("code"), check.outputs.get("line")) == ("1", f"missing-run {TODAY}"), (
        check.outputs, check.stderr)
    for k, v in check.outputs.items():
        ctx[f"steps.check.outputs.{k}"] = v
    ctx["steps.check.outcome"] = "success"
    summary = r.run(summary_step(job("watch")), ctx)
    assert f"watchdog: missing-run {TODAY}" in summary.summary, summary.summary
    result = r.run(result_step(), ctx)
    assert result.code == 1, f"result exits {result.code}: {result.stdout} {result.stderr}"


def test_o3_watch_branch_with_todays_run_is_green_before_711(tmp_path: Path) -> None:
    r = Runner(tmp_path, {"git": git_stub(0), "date": date_stub()}, real_python=True)
    (r.workspace / "data" / "runs" / TODAY / "v1").mkdir(parents=True)
    ctx = r.ctx()
    probe = r.run(probe_step(), ctx)
    assert probe.outputs.get("present") == "true", (probe.outputs, probe.stderr)
    ctx["steps.data.outputs.present"] = "true"
    check = r.run(check_step(), ctx)
    assert (check.outputs.get("code"), check.outputs.get("line")) == ("0", f"ok {TODAY}"), (
        check.outputs, check.stderr)
    for k, v in check.outputs.items():
        ctx[f"steps.check.outputs.{k}"] = v
    result = r.run(result_step(), ctx)
    assert result.code == 0, f"result exits {result.code}: {result.stdout} {result.stderr}"


# ---------------------------------------------------------------- job conditions (not the gate)


def test_o3_watch_is_skipped_for_a_pull_request() -> None:
    assert not job_runs("watch", base_ctx(event="pull_request", ref="refs/pull/1/merge"))


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_o3_watch_is_skipped_off_main(event: str) -> None:
    assert not job_runs("watch", base_ctx(event=event, ref="refs/heads/claude/o3-watchdog"))


@pytest.mark.parametrize(("event", "runs"), [("pull_request", True), ("schedule", False), ("workflow_dispatch", False)])
def test_o3_simulate_runs_only_for_a_pull_request(event: str, runs: bool) -> None:
    ref = "refs/pull/1/merge" if event == "pull_request" else "refs/heads/main"
    assert job_runs("simulate", base_ctx(event=event, ref=ref)) is runs, event


# ================================================================ READING (owner not yet confirmed): DAILY_LIVE gate
# Contract reading: scheduled `watch` runs only when vars.DAILY_LIVE == 'true'; a dispatch runs whatever it says.
# If the owner chooses "no gate", change this group alone.


@pytest.mark.parametrize("live", ["", "false", "no"])
def test_reading_daily_live_schedule_skips_watch_until_true(live: str) -> None:
    assert not job_runs("watch", base_ctx(event="schedule", daily_live=live)), f"DAILY_LIVE={live!r}"
    assert not job_runs("simulate", base_ctx(event="schedule", daily_live=live))


def test_reading_daily_live_schedule_runs_watch_when_true() -> None:
    assert job_runs("watch", base_ctx(event="schedule", daily_live="true"))


@pytest.mark.parametrize("live", ["", "false", "true"])
def test_reading_daily_live_dispatch_runs_watch_whatever_daily_live(live: str) -> None:
    assert job_runs("watch", base_ctx(event="workflow_dispatch", daily_live=live)), f"DAILY_LIVE={live!r}"


def test_reading_daily_live_is_read_as_a_variable_never_written() -> None:
    assert re.search(r"vars\.DAILY_LIVE", job("watch").keys.get("if", "")), "watch's if: reads vars.DAILY_LIVE"
    assert not re.search(r"\bgh\s+variable\b|DAILY_LIVE\s*=", all_run_text())


# ================================================================ criterion 2 "CI (on the PR)": the simulated day


def test_o3_ci_simulate_has_no_secret_environment_or_concurrency() -> None:
    s = job("simulate")
    assert not re.search(r"secrets\.|github\.token|^\s*environment\s*:|^\s*concurrency\s*:", s.code, re.M)


def test_o3_ci_simulate_has_three_case_steps() -> None:
    assert len(case_steps()) == 3, [s.label for s in case_steps()]


def test_o3_ci_simulate_runs_on_a_fixed_clock() -> None:
    text = "\n".join(strip_run(s) for s in run_steps(job("simulate")))
    assert not re.search(r"(?:^|[\s;&|($`])date(?=\s|$)", text, re.M), "simulate reads the real clock"
    for name, (now, *_rest) in CASES.items():
        assert now in job("simulate").code, f"case {name}'s fixed NOW {now} is in the simulate job"


def test_o3_ci_simulate_makes_the_simulated_day(tmp_path: Path) -> None:
    r = Runner(tmp_path, {})
    ran = r.run(make_sim_step(), r.ctx(event="pull_request", ref="refs/pull/1/merge"))
    assert ran.code == 0, ran.stderr
    sim = r.runner_temp / "sim"
    assert (sim / "empty").is_dir() and not (sim / "empty" / "runs").exists(), "sim/empty has no runs/"
    assert (sim / "started" / "runs" / TODAY / "v1").is_dir(), "sim/started/runs/2026-12-11/v1/"
    assert (sim / "no-site").is_dir() and not (sim / "no-site" / "editions").exists(), "sim/no-site has no editions/"
    edition = sim / "site" / "editions" / f"{TODAY}.json"
    assert edition.is_file(), "sim/site/editions/2026-12-11.json"
    assert json.loads(edition.read_text()) == {"edition_date": TODAY}, edition.read_text()


def test_o3_ci_simulate_day_is_made_with_mkdir_and_printf_only() -> None:
    script = joined(strip_run(make_sim_step()))
    words = set()
    for command in re.split(r"\n|;|&&|\|\||\|", script):
        command = re.sub(r"^\s*(?:[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|\S*)\s*)*", "", command)
        if command.strip():
            words.add(command.split()[0])
    assert words <= {"mkdir", "printf", "set", "cd"}, f"the simulated day uses {sorted(words)}"
    assert len(re.findall(r"\bprintf\b", script)) == 1, "one printf"


def test_o3_ci_simulate_cases_are_the_contracts_table(tmp_path: Path) -> None:
    found = identify_cases(tmp_path)
    assert set(found) == set(CASES), f"cases run: {sorted(found)}"


def test_o3_ci_simulate_sites_are_file_urls_under_sim(tmp_path: Path) -> None:
    r = Runner(tmp_path, {"python": TABLE_PYTHON, "python3": TABLE_PYTHON})
    ctx = r.ctx(event="pull_request", ref="refs/pull/1/merge")
    simulate_prefix(r, ctx)
    sim = r.runner_temp / "sim"
    for step in case_steps():
        ran = r.run(step, ctx)
        [argv] = watchdog_calls(ran) or [[]]
        assert argv, f"{step.label}: {ran.stderr}"
        site = flag(argv, "--site") or ""
        assert site.rstrip("/") in (f"file://{sim}/no-site", f"file://{sim}/site"), site
        assert Path((flag(argv, "--data") or "").rstrip("/")).parent == sim, argv


def test_o3_ci_simulate_passes_when_the_script_answers_as_the_table(tmp_path: Path) -> None:
    r = Runner(tmp_path, {"python": TABLE_PYTHON, "python3": TABLE_PYTHON})
    ctx = r.ctx(event="pull_request", ref="refs/pull/1/merge")
    simulate_prefix(r, ctx)
    for step in case_steps():
        ran = r.run(step, ctx)
        assert ran.code == 0, f"{step.label} fails on the expected answer: {ran.stdout} {ran.stderr}"


def test_o3_ci_simulate_missing_day_with_the_real_script_fails_as_expected_and_passes(tmp_path: Path) -> None:
    """The criterion: the real script, the missing day, exit 1 `missing-run 2026-12-11`; the step passes."""
    step = identify_cases(tmp_path / "id")["missing-day"]
    ran = run_case(tmp_path / "real", step, REAL_PYTHON)
    assert ran.code == 0, f"{step.label} with the real script: {ran.stdout} {ran.stderr}"


def test_o3_ci_simulate_whole_job_passes_with_the_real_script(tmp_path: Path) -> None:
    r = Runner(tmp_path, {}, real_python=True)
    ctx = r.ctx(event="pull_request", ref="refs/pull/1/merge")
    simulate_prefix(r, ctx)
    sc = Scenario(dict(ctx))
    first_case = min(s.index for s in case_steps())
    for step in run_steps(job("simulate")):
        if step.index < first_case or not condition(step.fields.get("if"), sc):
            continue
        ran = r.run(step, ctx)
        assert ran.code == 0, f"{step.label} fails with the real script: {ran.stdout} {ran.stderr}"
    summary = (tmp_path / "gh-summary").read_text()
    for name, (_, _, _, code_, line) in CASES.items():
        assert f"{name}: {code_} {line}" in summary, f"summary line for {name}: {summary!r}"


def test_o3_ci_simulate_summary_runs_after_a_failed_case() -> None:
    sc = Scenario(base_ctx(event="pull_request", ref="refs/pull/1/merge"), status="failure")
    step = summary_step(job("simulate"))
    assert condition(step.fields.get("if"), sc), f"{step.label} runs after a failed case (`if: always()`)"
    assert step.index > max(s.index for s in case_steps())


def test_o3_ci_simulate_fails_when_the_script_always_passes(tmp_path: Path) -> None:
    found = identify_cases(tmp_path / "id")
    stub = fixed_python("ok 2026-12-11", 0)
    for name in ("missing-day", "missing-edition"):
        ran = run_case(tmp_path / name, found[name], stub)
        assert ran.code != 0, f"case {name} passes although the script said ok"


def test_o3_ci_simulate_fails_when_the_script_always_fails(tmp_path: Path) -> None:
    found = identify_cases(tmp_path / "id")
    stub = fixed_python("missing-run 2026-12-11", 1)
    for name in ("missing-edition", "ok"):
        ran = run_case(tmp_path / name, found[name], stub)
        assert ran.code != 0, f"case {name} passes although the script always says missing-run"


def test_o3_ci_simulate_fails_on_the_right_line_with_another_code(tmp_path: Path) -> None:
    found = identify_cases(tmp_path / "id")
    ran = run_case(tmp_path / "c", found["missing-day"], fixed_python("missing-run 2026-12-11", 2))
    assert ran.code != 0, "missing-day passes on exit 2"


def test_o3_ci_simulate_fails_on_extra_output(tmp_path: Path) -> None:
    found = identify_cases(tmp_path / "id")
    stub = ('if [ "$1 $2" = "-m ops.watchdog" ]; then echo "missing-run 2026-12-11"; echo "debug"; exit 1; fi\n'
            "exit 0\n")
    ran = run_case(tmp_path / "c", found["missing-day"], stub)
    assert ran.code != 0, "missing-day passes although the script printed a second line"


def test_o3_ci_simulate_failure_message_names_case_expected_and_got(tmp_path: Path) -> None:
    found = identify_cases(tmp_path / "id")
    ran = run_case(tmp_path / "c", found["missing-day"], fixed_python("ok 2026-12-11", 0))
    expected = '::error::case missing-day: expected 1 "missing-run 2026-12-11", got 0 "ok 2026-12-11"'
    assert expected in ran.stdout + ran.stderr, ran.stdout + ran.stderr

