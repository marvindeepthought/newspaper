"""O2: the criterion checks on `.github/workflows/daily.yml`, read as text.

Issue O2 (#35, docs/issues.md): "Check: crons `7 5 * * *` and `7 6 * * *` with `timezone: Asia/Kolkata`;
`production` environment; 45-minute timeout; the 6:07 run exits if today's edition is live; final
`if: always()` commits state and `cost.jsonl`; article text uploaded as a 3-day artifact only."
"Check: only this workflow names `ANTHROPIC_API_KEY` (guard passes)." "CI (on the PR): a `pull_request`
dry-run job runs the workflow's steps on recorded replies with no key and no deploy." The contract is
pipeline/README.md, "Daily workflow (`daily.yml`), issue O2" (TDD §6, §9, §10).

No YAML library is in the lockfile, so the file is read with a small indentation-based reader (like
tests/workflows/test_dev_run.py and pipeline/tests/test_deploy_workflows.py). Comments are dropped
before the structural checks; the guard's `LIVE_KEY` check reads the raw text, as the guard does.

`if:` conditions are evaluated, not pattern-matched: a small evaluator for GitHub's expression
language (literals, contexts, `!`, `==`, `!=`, `&&`, `||`, parentheses, `always()`, `success()`,
`failure()`, `cancelled()`, `contains()`, `startsWith()`, `fromJSON()`) walks the `publish` steps for a
scenario, so the checks hold whatever form the conditions take. A few steps (gate, plan, run, probe,
branch creation) are run under bash with `git`, `python` and `date` stubbed in a temp folder: no network,
no real git remote, no model call, a fixed clock.

Until the file exists (O2 step 3, under the owner's `approved-by-owner` label) every test here FAILS
with "daily.yml does not exist yet"; none is skipped.

Two groups are written on readings pending the owner's cards and are marked so they can be changed
alone: READING 1 (`DAILY_LIVE` switch) and READING 2 (`publish` creates the `data` branch).
"""
from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ops.guard_cli import LIVE_KEY, MAY_NAME_LIVE_KEY

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "daily.yml"

SITE = "https://newspaper-6e7.pages.dev"
FIXED_NOW = "2026-12-11T05:07:03+05:30"
TODAY = "2026-12-11"
PLAN_OUT = f"data/runs/{TODAY}/v1/"
PRODUCTION_GROUP = "pages-production"
CLOUDFLARE_SECRETS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
ALLOWED_SECRETS = {"ANTHROPIC_API_KEY", "GITHUB_TOKEN", *CLOUDFLARE_SECRETS}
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
UNTRUSTED = re.compile(r"\$\{\{[^}]*\b(inputs\.|github\.event\.|github\.head_ref|vars\.|steps\.)")
PUBLISHED_CODES = ("0", "5", "6")
FAILED_CODES = ("1", "2", "3", "4", "9")


# ================================================================ reading the file


def raw() -> str:
    if not WORKFLOW.is_file():
        pytest.fail(
            ".github/workflows/daily.yml does not exist yet: O2 step 3 writes it (pipeline/README.md, "
            "'Daily workflow'); this check stays red until then",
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
    pytest.fail("daily.yml has no top-level on:", pytrace=False)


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
        pytest.fail("daily.yml has no top-level jobs:", pytrace=False)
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
    assert name in found, f"daily.yml has a `{name}` job; jobs are {sorted(found)}"
    return found[name]


def job_mapping(j: Job, key: str) -> dict[str, str]:
    if key not in j.blocks:
        return {}
    if j.keys.get(key) and not j.blocks[key]:
        return {"": j.keys[key]}
    return mapping(j.blocks[key])


def joined(text: str) -> str:
    return re.sub(r"\\\n\s*", " ", text)


def python_commands(text: str) -> list[list[str]]:
    """Every `python -m pipeline...` command line in `text`, as shell words from `-m` on."""
    out = []
    for line in joined(text).splitlines():
        for m in re.finditer(r"\bpython3?\s+-m\s+(pipeline[\w.]*)(.*)$", line):
            rest = re.split(r"\s(?:\|\||&&|;|\|)\s", m.group(2))[0]
            try:
                words = shlex.split(rest)
            except ValueError:
                words = rest.split()
            out.append([m.group(1), *words])
    return out


def command_key(words: list[str]) -> str:
    module = words[0]
    sub = words[1] if len(words) > 1 and not words[1].startswith("-") and not words[1].startswith("$") else ""
    return f"{module} {sub}".strip()


def steps_with_command(j: Job, key: str) -> list[Step]:
    return [s for s in j.steps if s.run and any(command_key(c) == key for c in python_commands(strip_run(s)))]


def strip_run(step: Step) -> str:
    return "\n".join(strip_comment(line) for line in (step.run or "").splitlines())


def one(found: list[Step], what: str) -> Step:
    assert len(found) == 1, f"one {what}; found {[s.label for s in found]}"
    return found[0]


def plan_step(j: Job | None = None) -> Step:
    return one(steps_with_command(j or job("publish"), "pipeline.daily plan"), "`python -m pipeline.daily plan` step")


def run_step(j: Job | None = None) -> Step:
    return one(steps_with_command(j or job("publish"), "pipeline run"), "`python -m pipeline run` step")


def commit_step(j: Job | None = None) -> Step:
    return one(steps_with_command(j or job("publish"), "pipeline.datawriter"), "`python -m pipeline.datawriter` step")


def deploy_step(j: Job | None = None) -> Step:
    return one(steps_with_command(j or job("publish"), "pipeline.deploy"), "`python -m pipeline.deploy` step")


def devcost_step() -> Step:
    return one(steps_with_command(job("publish"), "pipeline.devcost fetch"), "`python -m pipeline.devcost fetch` step")


def probe_step() -> Step:
    return one([s for s in job("publish").steps if s.run and re.search(r"\bgit\s+ls-remote\b", strip_run(s))],
               "data-branch probe (`git ls-remote`)")


def create_step() -> Step:
    return one([s for s in job("publish").steps if s.run and "--allow-empty" in strip_run(s)],
               "data-branch creation step (`git commit --allow-empty`)")


def data_checkout() -> Step:
    found = [s for s in job("publish").steps
             if s.uses.startswith("actions/checkout@") and s.with_.get("ref", "") in ("data", "refs/heads/data")]
    return one(found, "checkout of ref: data")


def uploads(j: Job) -> list[Step]:
    return [s for s in j.steps if s.uses.startswith("actions/upload-artifact@")]


def article_uploads(j: Job) -> list[Step]:
    return [s for s in uploads(j) if re.search(r"(?<![\w./-])(?:\./)?artifacts/?(?![\w-])", s.with_.get("path", ""))]


def summary_steps(j: Job) -> list[Step]:
    return [s for s in j.steps if s.run and "GITHUB_STEP_SUMMARY" in strip_run(s)]


# ================================================================ a GitHub expression evaluator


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
    event: str = "schedule", ref: str = "refs/heads/main", mode: str = "", from_: str = "",
    daily_live: str = "true", pages_project: str = "newspaper",
) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "github.event_name": event,
        "github.ref": ref,
        "github.ref_name": ref.rsplit("/", 1)[-1],
        "github.repository": "example-owner/example-repo",
        "github.run_id": "1",
        "github.run_attempt": "1",
        "github.sha": "0" * 40,
        "github.token": "test-placeholder-token",
        "github.workspace": "/tmp/ws",
        "runner.temp": "/tmp/runner-temp",
        "vars.DAILY_LIVE": daily_live,
        "vars.PAGES_PROJECT": pages_project,
        "vars.NEWS_RUNNER": "",
        "env.SITE": SITE,
    }
    if event == "workflow_dispatch":
        for k, v in (("mode", mode), ("from", from_)):
            ctx[f"inputs.{k}"] = v
            ctx[f"github.event.inputs.{k}"] = v
    for name in ALLOWED_SECRETS | {"ANTHROPIC_API_KEY_DEV"}:
        ctx[f"secrets.{name}"] = f"test-placeholder-{name}"
    return ctx


def job_runs(name: str, ctx: dict[str, Any]) -> bool:
    j = job(name)
    needs = j.keys.get("needs", "")
    sc = Scenario(dict(ctx))
    if "if" not in j.keys:
        return True if not needs else sc.status == "success"
    return condition(j.keys["if"], sc)


# ---------------------------------------------------------------- walking the publish steps


@dataclass
class Walk:
    ran: list[Step]
    skipped: list[Step]

    def did(self, step: Step) -> bool:
        return any(s == step for s in self.ran)


def walk_publish(
    ctx: dict[str, Any],
    outputs: dict[str, dict[str, str]],
    outcomes: dict[int, str] | None = None,
) -> Walk:
    """Evaluate each `publish` step's `if:` in order. `outputs` are by role (plan, data, run): they're
    put under each role's real step id. `outcomes` forces a step's outcome by index (failure or
    cancelled); others succeed. A failure turns the job to failure; a cancel to cancelled."""
    pub = job("publish")
    roles = {"plan": plan_step, "data": probe_step, "run": run_step}
    sc = Scenario(dict(ctx))
    for role, value in outputs.items():
        sid = roles[role]().id
        assert sid, f"the {role} step has an id: so later steps can read its outputs"
        for k, v in value.items():
            sc.ctx[f"steps.{sid}.outputs.{k}"] = v
    walk = Walk([], [])
    for step in pub.steps:
        if condition(step.fields.get("if"), sc):
            walk.ran.append(step)
            outcome = (outcomes or {}).get(step.index, "success")
        else:
            walk.skipped.append(step)
            outcome = "skipped"
        if step.id:
            sc.ctx[f"steps.{step.id}.outcome"] = outcome
            sc.ctx[f"steps.{step.id}.conclusion"] = (
                "success" if step.fields.get("continue-on-error") == "true" and outcome == "failure" else outcome
            )
        if outcome == "failure" and step.fields.get("continue-on-error") != "true" and sc.status == "success":
            sc.status = "failure"
        if outcome == "cancelled":
            sc.status = "cancelled"
    return walk


def normal_outputs(action: str = "run", code: str = "0", present: str = "true") -> dict[str, dict[str, str]]:
    return {
        "plan": {"action": action, "date": TODAY, "out": PLAN_OUT, "reason": "test", "now": FIXED_NOW},
        "data": {"present": present},
        "run": {"code": code},
    }


# ---------------------------------------------------------------- running a step under bash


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


def run_bash(
    tmp: Path,
    step: Step,
    ctx: dict[str, Any],
    stubs: dict[str, str],
    extra_env: dict[str, str] | None = None,
) -> Ran:
    """Run `step`'s script with `stubs` (name -> bash body, after a call recorder) first on PATH."""
    if shutil.which("bash") is None:
        pytest.fail("bash is needed to run the workflow's steps", pytrace=False)
    assert step.run is not None, f"{step.label} is a run: step"
    for d in ("bin", "home", "ws", "runner-temp"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    log = tmp / "calls"
    for name, body in stubs.items():
        write_stub(
            tmp / "bin" / name,
            f'{{ printf "%s\\037" "{name}"; for a in "$@"; do printf "%s\\037" "$a"; done; '
            f'printf "\\036"; }} >> "{log}"\n'
            + body,
        )
    for name in ("summary", "output", "env", "path"):
        (tmp / f"gh-{name}").write_text("")
    env = {
        "PATH": f"{tmp / 'bin'}:/usr/bin:/bin",
        "HOME": str(tmp / "home"),
        "LC_ALL": "C",
        "TZ": "UTC",
        "GITHUB_OUTPUT": str(tmp / "gh-output"),
        "GITHUB_ENV": str(tmp / "gh-env"),
        "GITHUB_STEP_SUMMARY": str(tmp / "gh-summary"),
        "GITHUB_PATH": str(tmp / "gh-path"),
        "GITHUB_WORKSPACE": str(tmp / "ws"),
        "GITHUB_REPOSITORY": "example-owner/example-repo",
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_EVENT_NAME": as_text(ctx.get("github.event_name", "")),
        "GITHUB_REF": as_text(ctx.get("github.ref", "")),
        "GITHUB_SERVER_URL": "https://github.com",
        "RUNNER_TEMP": str(tmp / "runner-temp"),
        "CI": "true",
        "GITHUB_ACTIONS": "true",
        "NOW": FIXED_NOW,  # as if an earlier step had written it to $GITHUB_ENV
        **(extra_env or {}),
    }
    sc = Scenario(dict(ctx))
    top = top_level()
    layers = [mapping(top["env"][1]) if "env" in top else {}, job_mapping(job(step.job), "env"), step.env]
    for layer in layers:
        for key, value in layer.items():
            env[key] = interpolate(value, sc)
    script = tmp / "step.sh"
    script.write_text(step.run)
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", *shell_flags(step), str(script)],
        cwd=tmp / "ws", env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    calls: dict[str, list[list[str]]] = {}
    if log.exists():
        for rec in log.read_text().split("\x1e")[:-1]:
            parts = rec.split("\x1f")[:-1]
            calls.setdefault(parts[0], []).append(parts[1:])
    return Ran(done.returncode, done.stdout, done.stderr, read_outputs(tmp / "gh-output"), calls,
               (tmp / "gh-summary").read_text())


def flag(argv: list[str], name: str) -> str | None:
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def module_calls(ran: Ran, module: str) -> list[list[str]]:
    out = []
    for name in ("python", "python3"):
        for argv in ran.calls.get(name, []):
            if argv[:2] == ["-m", module.split()[0]] and (
                " " not in module or (len(argv) > 2 and argv[2] == module.split()[1])
            ):
                out.append(argv)
    return out


PLAN_STUB = (
    'if [ "$1 $2 $3" = "-m pipeline.daily plan" ]; then\n'
    f'  printf "action=run\\ndate={TODAY}\\nout={PLAN_OUT}\\nreason=not live\\n"\n'
    "fi\nexit 0\n"
)
DATE_STUB = f'echo "{FIXED_NOW}"\n'


# ================================================================ criterion 1: triggers and crons


def schedule_items() -> list[dict[str, str]]:
    _, body = on_block()
    for i, line in enumerate(body):
        if re.match(r"^\s*schedule\s*:\s*$", strip_comment(line)):
            return [mapping([ln[:indent(ln)] + "  " + ln.strip()[2:] if n == 0 else ln for n, ln in enumerate(item)])
                    for item in split_items(child_block(body, i))]
    return []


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


def test_o2_check_crons_are_exactly_7_5_and_7_6() -> None:
    crons = sorted(item.get("cron", "") for item in schedule_items())
    assert crons == ["7 5 * * *", "7 6 * * *"], f"schedule crons: {crons}"


def test_o2_check_every_cron_has_timezone_asia_kolkata() -> None:
    items = schedule_items()
    assert len(items) == 2, items
    for item in items:
        assert item.get("timezone") == "Asia/Kolkata", f"schedule entry {item} has no timezone: Asia/Kolkata"


def test_o2_check_triggers_are_schedule_dispatch_and_pull_request_only() -> None:
    assert set(events()) == {"schedule", "workflow_dispatch", "pull_request"}, sorted(events())


def test_o2_check_never_a_push_comment_or_target_event() -> None:
    text = code()
    for event in NEVER_EVENTS:
        assert not re.search(rf"^\s*(?:-\s+)?{event}\s*:", text, re.M), f"{event}: appears"
    assert "pull_request_target" not in raw()


def test_o2_check_dispatch_mode_input_is_a_choice_defaulting_to_dry_run() -> None:
    body = "\n".join(strip_comment(ln) for ln in events()["workflow_dispatch"])
    m = re.search(r"^(\s*)mode\s*:\s*$((?:\n\1\s+.*)*)", body, re.M)
    assert m, f"workflow_dispatch has a `mode` input: {body}"
    block = m.group(2)
    assert re.search(r"type\s*:\s*choice", block), block
    assert re.search(r"default\s*:\s*['\"]?dry-run['\"]?\s*$", block, re.M), block
    for option in ("dry-run", "run", "rerun"):
        assert re.search(rf"(^|[\s\[,'\"]){re.escape(option)}(['\"\],]|\s*$)", block, re.M), f"option {option}"


# ================================================================ criterion 1: production environment, 45 minutes


def test_o2_check_publish_uses_the_production_environment() -> None:
    env = job("publish").keys.get("environment", "")
    if not env:
        env = job_mapping(job("publish"), "environment").get("name", "")
    assert scalar(env) == "production", f"publish environment: {env!r}"


def test_o2_check_production_environment_is_on_publish_only() -> None:
    for name, j in jobs().items():
        if name == "publish":
            continue
        assert "environment" not in j.keys, f"job {name} names an environment"
    assert len(re.findall(r"^\s*environment\s*:", code(), re.M)) == 1


def test_o2_check_publish_timeout_is_45_minutes() -> None:
    assert job("publish").keys.get("timeout-minutes") == "45", job("publish").keys.get("timeout-minutes")


def test_o2_check_publish_runs_on_main_only() -> None:
    for event, mode in (("schedule", ""), ("workflow_dispatch", "run"), ("workflow_dispatch", "rerun")):
        ctx = base_ctx(event=event, mode=mode, ref="refs/heads/claude/o2-daily")
        assert not job_runs("publish", ctx), f"publish runs on a non-main ref ({event} {mode})"


def test_o2_check_run_step_timeout_is_35_minutes_within_the_jobs_45() -> None:
    assert run_step().fields.get("timeout-minutes") == "35", run_step().fields


# ================================================================ criterion 1: the 6:07 run exits if today's is live


def test_o2_check_607_plan_step_calls_pipeline_daily_plan_with_the_live_site_and_data(tmp_path: Path) -> None:
    ran = run_bash(tmp_path, plan_step(), base_ctx(), {"python": PLAN_STUB, "python3": PLAN_STUB, "date": DATE_STUB})
    assert ran.code == 0, ran.stderr
    [argv] = module_calls(ran, "pipeline.daily plan") or [[]]
    assert argv, f"plan step made no `python -m pipeline.daily plan` call: {ran.calls}"
    assert flag(argv, "--site") == SITE, argv
    assert flag(argv, "--data") in ("data", "data/", "./data", "./data/"), argv
    assert flag(argv, "--now") == FIXED_NOW, argv


def test_o2_check_607_plan_now_is_the_jobs_start_in_ist() -> None:
    assert "Asia/Kolkata" in strip_run(plan_step()) or any("Asia/Kolkata" in v for v in plan_step().env.values()), (
        "the plan step takes --now from `TZ=Asia/Kolkata date --iso-8601=seconds`"
    )


def test_o2_check_607_plan_outputs_reach_github_output(tmp_path: Path) -> None:
    ran = run_bash(tmp_path, plan_step(), base_ctx(), {"python": PLAN_STUB, "python3": PLAN_STUB, "date": DATE_STUB})
    assert ran.code == 0, ran.stderr
    for key, value in (("action", "run"), ("date", TODAY), ("out", PLAN_OUT)):
        assert ran.outputs.get(key) == value, f"$GITHUB_OUTPUT {key}: {ran.outputs}"


@pytest.mark.parametrize(
    ("event", "mode", "rerun"),
    [("schedule", "", False), ("workflow_dispatch", "run", False), ("workflow_dispatch", "rerun", True)],
    ids=["schedule", "dispatch-run", "dispatch-rerun"],
)
def test_o2_check_607_plan_passes_rerun_only_for_mode_rerun(tmp_path: Path, event: str, mode: str, rerun: bool) -> None:
    ran = run_bash(
        tmp_path, plan_step(), base_ctx(event=event, mode=mode),
        {"python": PLAN_STUB, "python3": PLAN_STUB, "date": DATE_STUB},
    )
    assert ran.code == 0, ran.stderr
    [argv] = module_calls(ran, "pipeline.daily plan") or [[]]
    assert ("--rerun" in argv) is rerun, argv


@pytest.mark.parametrize(
    ("event", "mode"), [("schedule", ""), ("workflow_dispatch", "run")], ids=["schedule", "dispatch-run"]
)
def test_o2_check_607_skip_skips_every_working_step_after_plan(event: str, mode: str) -> None:
    pub = job("publish")
    plan = plan_step()
    walk = walk_publish(base_ctx(event=event, mode=mode), normal_outputs(action="skip"))
    for step in pub.steps[plan.index + 1 :]:
        works = bool(step.uses) or bool(re.search(r"\b(python3?|git|npx|wrangler|pip)\b", strip_run(step))) or bool(
            re.search(r"secrets\.", step.code)
        )
        if works:
            assert not walk.did(step), f"{step.label} runs although the plan said skip"


def test_o2_check_607_skip_never_runs_the_model_commit_or_deploy() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(action="skip"))
    for step in (devcost_step(), run_step(), commit_step(), deploy_step()):
        assert not walk.did(step), f"{step.label} runs on skip"


def test_o2_check_607_skip_writes_the_skipped_line_to_the_summary() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(action="skip"))
    writers = [s for s in summary_steps(job("publish")) if walk.did(s)]
    assert writers, "a summary step still runs on skip"
    assert any("already live" in (s.run or "") for s in writers), "it writes `skipped: edition <date> already live`"


def test_o2_check_607_run_goes_ahead_when_plan_says_run() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(action="run"))
    for step in (devcost_step(), run_step(), commit_step(), deploy_step()):
        assert walk.did(step), f"{step.label} is skipped on a normal run"


# ================================================================ criterion 1: resume, the run step


def run_stub(exit_code: int) -> str:
    return f'if [ "$1 $2" = "-m pipeline" ] && [ "$3" = "run" ]; then exit {exit_code}; fi\nexit 0\n'


def run_ctx_outputs(event: str = "schedule", mode: str = "", from_: str = "") -> dict[str, Any]:
    ctx = base_ctx(event=event, mode=mode, from_=from_)
    sid = plan_step().id
    for k, v in normal_outputs()["plan"].items():
        ctx[f"steps.{sid}.outputs.{k}"] = v
    return ctx


def test_o2_check_resume_run_goes_into_the_plans_folder_with_productions_inputs(tmp_path: Path) -> None:
    ran = run_bash(tmp_path, run_step(), run_ctx_outputs(), {"python": run_stub(0), "python3": run_stub(0)})
    [argv] = module_calls(ran, "pipeline run") or [[]]
    assert argv, f"run step made no `python -m pipeline run` call: {ran.calls} {ran.stderr}"
    assert flag(argv, "--out") == PLAN_OUT, argv
    assert flag(argv, "--now") == FIXED_NOW, argv
    assert flag(argv, "--editions") in ("data/editions", "data/editions/"), argv
    assert flag(argv, "--health") == "data/runs/feed-health.json", argv
    assert "--replies" not in argv and "--pages" not in argv, argv


@pytest.mark.parametrize(
    ("mode", "from_", "rerun", "expected_from"),
    [("run", "", False, None), ("rerun", "", True, None), ("rerun", "score", True, "score")],
    ids=["run", "rerun", "rerun-from-score"],
)
def test_o2_check_resume_run_passes_rerun_and_from_only_for_a_rerun(
    tmp_path: Path, mode: str, from_: str, rerun: bool, expected_from: str | None
) -> None:
    ran = run_bash(
        tmp_path, run_step(), run_ctx_outputs("workflow_dispatch", mode, from_),
        {"python": run_stub(0), "python3": run_stub(0)},
    )
    [argv] = module_calls(ran, "pipeline run") or [[]]
    assert argv, f"no pipeline run call: {ran.stderr}"
    assert ("--rerun" in argv) is rerun, argv
    assert flag(argv, "--from") == expected_from, argv


@pytest.mark.parametrize("exit_code", [0, 2, 3, 6], ids=["ok", "cost-cap", "invalid", "thin"])
def test_o2_check_resume_run_records_its_exit_code_and_exits_0(tmp_path: Path, exit_code: int) -> None:
    stubs = {"python": run_stub(exit_code), "python3": run_stub(exit_code)}
    ran = run_bash(tmp_path, run_step(), run_ctx_outputs(), stubs)
    assert ran.code == 0, f"the run step always exits 0 so the steps below decide: {ran.stderr}"
    assert ran.outputs.get("code") == str(exit_code), ran.outputs


# ================================================================ criterion 1: final if: always() commit


def test_o2_check_commit_step_calls_the_datawriter_on_data_with_artifacts() -> None:
    [argv] = [c for c in python_commands(strip_run(commit_step())) if c[0] == "pipeline.datawriter"]
    assert flag(argv, "--data") in ("data", "data/", "./data"), argv
    assert flag(argv, "--artifacts") in ("artifacts", "artifacts/", "./artifacts"), argv
    assert flag(argv, "--message"), argv


def test_o2_check_commit_step_comes_after_the_run_and_before_the_deploy() -> None:
    assert run_step().index < commit_step().index < deploy_step().index


def test_o2_check_commit_step_if_uses_always() -> None:
    assert re.search(r"\balways\s*\(\s*\)", commit_step().fields.get("if", "")), commit_step().fields.get("if")


@pytest.mark.parametrize("how", ["failure", "cancelled"], ids=["run-failed-or-timed-out", "run-cancelled"])
def test_o2_check_commit_runs_whatever_the_runs_result(how: str) -> None:
    walk = walk_publish(base_ctx(), normal_outputs(code="1"), outcomes={run_step().index: how})
    assert walk.did(commit_step()), f"the commit step is skipped when the run step is {how}"


@pytest.mark.parametrize("code_", ["0", "1", "2", "3", "4", "5", "6"])
def test_o2_check_commit_runs_for_every_run_exit_code(code_: str) -> None:
    walk = walk_publish(base_ctx(), normal_outputs(code=code_))
    assert walk.did(commit_step()), f"commit skipped for run code {code_}"


def test_o2_check_commit_covers_state_and_cost_jsonl_by_writing_the_runs_own_folder() -> None:
    """The writer commits what the run wrote under data/runs/<date>/v<n>/ (state/, cost.jsonl, ...):
    so the plan reads --data data, and the run's --out comes from the plan's `out`."""
    [plan_argv] = [c for c in python_commands(strip_run(plan_step())) if command_key(c) == "pipeline.daily plan"]
    assert flag(plan_argv, "--data") in ("data", "data/", "./data")
    step = run_step()
    out = flag([c for c in python_commands(strip_run(step)) if command_key(c) == "pipeline run"][0], "--out") or ""
    sid = plan_step().id
    via_env = any(re.search(rf"steps\.{re.escape(sid)}\.outputs\.out\b", v) for v in step.env.values())
    assert via_env and out.startswith("$"), f"--out {out!r} comes from steps.{sid}.outputs.out through env:"


def test_o2_check_deploy_runs_only_after_a_published_run_and_a_successful_commit() -> None:
    for c in PUBLISHED_CODES:
        assert walk_publish(base_ctx(), normal_outputs(code=c)).did(deploy_step()), f"no deploy for code {c}"
    for c in FAILED_CODES:
        assert not walk_publish(base_ctx(), normal_outputs(code=c)).did(deploy_step()), f"deploy for code {c}"
    walk = walk_publish(base_ctx(), normal_outputs(code="0"), outcomes={commit_step().index: "failure"})
    assert not walk.did(deploy_step()), "deploy after a failed commit"


def test_o2_check_deploy_is_production_main_from_pages_project_never_allow_no_editions() -> None:
    [argv] = [c for c in python_commands(strip_run(deploy_step())) if c[0] == "pipeline.deploy"]
    assert "--production" in argv and flag(argv, "--branch") == "main", argv
    assert flag(argv, "--app-dist") in ("app/dist", "app/dist/"), argv
    assert flag(argv, "--editions") in ("data/editions", "data/editions/"), argv
    assert re.fullmatch(r"\$\{?PAGES_PROJECT\}?", flag(argv, "--project") or ""), argv
    assert "--allow-no-editions" not in code()
    assert "--dry-run" not in argv


def test_o2_check_summary_and_result_steps_run_after_a_failure() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(code="1"), outcomes={run_step().index: "failure"})
    after = [s for s in summary_steps(job("publish")) if s.index > run_step().index]
    assert after and all(walk.did(s) for s in after), "the summary runs after a failed run"
    last = job("publish").steps[-1]
    assert walk.did(last), f"the last step ({last.label}, the result) runs after a failure"


# ================================================================ criterion 1: article text only as a 3-day artifact


def test_o2_check_article_text_is_uploaded_once_from_publish() -> None:
    found = article_uploads(job("publish"))
    assert len(found) == 1, f"one upload-artifact of artifacts/ in publish; found {[s.label for s in found]}"


def test_o2_check_article_text_artifact_keeps_3_days() -> None:
    found = article_uploads(job("publish"))
    assert len(found) == 1, [s.label for s in found]
    step = found[0]
    assert step.with_.get("retention-days") == "3", step.with_


def test_o2_check_article_text_artifact_name_and_if_always() -> None:
    found = article_uploads(job("publish"))
    assert len(found) == 1, [s.label for s in found]
    step = found[0]
    assert re.fullmatch(r"full-text-\$\{\{\s*github\.run_attempt\s*\}\}", step.with_.get("name", "")), step.with_
    assert re.search(r"\balways\s*\(\s*\)", step.fields.get("if", "")), step.fields
    assert step.with_.get("if-no-files-found") == "ignore", step.with_


def test_o2_check_article_text_upload_runs_after_a_failed_run() -> None:
    found = article_uploads(job("publish"))
    assert len(found) == 1, [s.label for s in found]
    step = found[0]
    walk = walk_publish(base_ctx(), normal_outputs(code="1"), outcomes={run_step().index: "failure"})
    assert walk.did(step)


def test_o2_check_article_text_never_in_another_upload_git_or_the_summary() -> None:
    for j in jobs().values():
        for step in uploads(j):
            if step in article_uploads(j):
                continue
            path = step.with_.get("path", "")
            assert not re.search(r"(?<![\w-])artifacts\b|full_text", path), f"{step.label} uploads {path}"
        for step in j.steps:
            script = strip_run(step)
            for line in joined(script).splitlines():
                if re.search(r"(?<![\w-])artifacts\b|full_text", line) and "pipeline.datawriter" not in line:
                    assert not re.search(r"\b(git\s+add|cp|mv|rsync|cat|tee|ln)\b|GITHUB_STEP_SUMMARY", line), (
                        f"{step.label}: {line.strip()}"
                    )


def test_o2_check_article_text_dry_run_upload_keeps_at_most_1_day() -> None:
    found = article_uploads(job("dry-run"))
    assert found, "the dry-run job uploads its synthetic artifacts/"
    for step in found:
        assert int(step.with_.get("retention-days", "90")) <= 1, step.with_


# ================================================================ criterion 2: only daily.yml names ANTHROPIC_API_KEY


def test_o2_guard_daily_names_the_live_key_and_may() -> None:
    assert "daily.yml" in MAY_NAME_LIVE_KEY
    assert re.search(r"\$\{\{\s*secrets\.ANTHROPIC_API_KEY\s*\}\}", code()), "daily.yml reads the live key"


def test_o2_guard_no_other_workflow_names_the_live_key() -> None:
    raw()  # daily.yml must exist: it is the one workflow that names the key
    bad = []
    for path in sorted(WORKFLOWS.iterdir()):
        if path.name in MAY_NAME_LIVE_KEY or path.suffix not in (".yml", ".yaml"):
            continue
        if LIVE_KEY.search(path.read_text(encoding="utf-8")):
            bad.append(path.name)
    assert bad == [], f"the guard's LIVE_KEY matches {bad}"


def test_o2_guard_daily_has_no_inherit_tojson_or_indexed_secrets() -> None:
    text = raw()
    assert not re.search(r"secrets\s*:\s*inherit", text)
    assert not re.search(r"toJSON\(\s*secrets\s*\)", text, re.I)
    assert not re.search(r"secrets\s*\[", text)


def test_o2_guard_live_key_is_set_once_on_the_run_step_only() -> None:
    refs = [ln for ln in code_lines() if re.search(r"secrets\.ANTHROPIC_API_KEY\b(?!_)", ln)]
    assert len(refs) == 1, refs
    setting = r"^\s*ANTHROPIC_API_KEY\s*:\s*['\"]?\$\{\{\s*secrets\.ANTHROPIC_API_KEY\s*\}\}['\"]?\s*$"
    assert re.match(setting, refs[0]), refs
    assert run_step().env.get("ANTHROPIC_API_KEY", "").replace(" ", "") == "${{secrets.ANTHROPIC_API_KEY}}"
    for j in jobs().values():
        for step in j.steps:
            if step != run_step():
                assert "ANTHROPIC" not in step.code, f"{step.label} names the key"


def test_o2_guard_no_dev_key_and_no_unknown_secret() -> None:
    named = set(re.findall(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)", code()))
    assert named <= ALLOWED_SECRETS, f"other secrets: {sorted(named - ALLOWED_SECRETS)}"
    assert "ANTHROPIC_API_KEY_DEV" not in raw()


# ================================================================ secrets only on their steps


def secret_lines_outside_step_env() -> list[str]:
    """Places naming a secret or the token that are not inside some step's own env: block."""
    pattern = r"secrets\.|github\.token"
    bad = []
    for j in jobs().values():
        if re.search(pattern, j.own_code()):
            bad.append(f"job {j.name} (outside its steps)")
        for step in j.steps:
            rest = step.code
            for value in step.env.values():
                rest = rest.replace(value, "")
            if re.search(pattern, rest):
                bad.append(step.label)
    for key, (inline, body) in top_level().items():
        if key != "jobs" and re.search(pattern, inline + "\n".join(strip_comment(b) for b in body)):
            bad.append(f"top-level {key}")
    return bad


def test_o2_secrets_appear_only_in_step_env_blocks() -> None:
    assert secret_lines_outside_step_env() == []


def test_o2_secrets_cloudflare_only_on_the_deploy_step() -> None:
    for j in jobs().values():
        for step in j.steps:
            for name in CLOUDFLARE_SECRETS:
                if name in step.code:
                    assert step == deploy_step(), f"{step.label} names {name}"
    for name in CLOUDFLARE_SECRETS:
        assert re.search(rf"secrets\.{name}\b", deploy_step().env.get(name, "")), f"deploy env {name}"


def token_steps() -> list[Step]:
    return [s for j in jobs().values() for s in j.steps if re.search(r"secrets\.GITHUB_TOKEN|github\.token", s.code)]


def test_o2_secrets_github_token_only_on_devcost_create_and_commit() -> None:
    allowed = [devcost_step(), create_step(), commit_step()]
    for step in token_steps():
        assert step in allowed, f"{step.label} gets the GITHUB_TOKEN"
    for step in (devcost_step(), commit_step()):
        assert step in token_steps(), f"{step.label} needs GITHUB_TOKEN in its env"


def test_o2_secrets_run_and_deploy_steps_get_no_github_token() -> None:
    for step in (run_step(), deploy_step()):
        assert not re.search(r"GITHUB_TOKEN|github\.token", step.code), step.label


def test_o2_secrets_build_job_holds_none() -> None:
    assert not re.search(r"secrets\.|github\.token", job("build").code)


def test_o2_secrets_every_checkout_persists_no_credentials() -> None:
    found = [s for j in jobs().values() for s in j.steps if s.uses.startswith("actions/checkout@")]
    assert found
    for step in found:
        assert step.with_.get("persist-credentials") == "false", step.label


def test_o2_secrets_actions_pinned_to_commit_shas() -> None:
    used = [s.uses for j in jobs().values() for s in j.steps if s.uses]
    assert used
    for u in used:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), u


def test_o2_secrets_no_run_script_interpolates_expressions() -> None:
    for j in jobs().values():
        for step in j.steps:
            if step.run is None:
                continue
            found = UNTRUSTED.search(step.run)
            assert found is None, f"{step.label}: {found.group(0)}... in run: (use env:)"


def test_o2_secrets_publish_runs_no_npm_and_no_cache() -> None:
    pub = job("publish")
    for step in pub.steps:
        script = strip_run(step)
        assert not re.search(r"\b(npm|npx|yarn|pnpm)\b", script), f"{step.label}: {script.strip()}"
        assert not step.uses.startswith("actions/cache"), step.label
        assert "cache" not in step.with_, f"{step.label} sets cache:"


def test_o2_secrets_top_level_permissions_read_and_publish_write_with_actions_read() -> None:
    top = top_level()
    assert "permissions" in top, "top-level permissions:"
    assert mapping(top["permissions"][1]) == {"contents": "read"}, top["permissions"]
    pub = job_mapping(job("publish"), "permissions")
    assert pub == {"contents": "write", "actions": "read"}, pub
    for name, j in jobs().items():
        if name != "publish":
            assert "write" not in j.own_code(), f"job {name} asks for write"


# ================================================================ devcost fetch and --month-costs


def test_o2_devcost_fetch_writes_dev_costs_before_the_run() -> None:
    step = devcost_step()
    [argv] = [c for c in python_commands(strip_run(step)) if command_key(c) == "pipeline.devcost fetch"]
    assert flag(argv, "--out") in ("dev-costs", "dev-costs/"), argv
    assert flag(argv, "--now"), argv
    assert step.index < run_step().index


def test_o2_devcost_fetch_has_token_and_repository_in_its_env() -> None:
    env = devcost_step().env
    assert re.search(r"secrets\.GITHUB_TOKEN|github\.token", env.get("GITHUB_TOKEN", "")), env
    assert "GITHUB_REPOSITORY" in env, env


def test_o2_devcost_fetch_runs_only_when_the_plan_says_run() -> None:
    assert walk_publish(base_ctx(), normal_outputs(action="run")).did(devcost_step())
    assert not walk_publish(base_ctx(), normal_outputs(action="skip")).did(devcost_step())


def test_o2_devcost_failure_stops_the_job_before_any_model_call() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(), outcomes={devcost_step().index: "failure"})
    assert not walk.did(run_step()), "the run step runs after a failed devcost fetch"
    assert devcost_step().fields.get("continue-on-error") != "true"


def test_o2_devcost_run_step_passes_month_costs_dev_costs(tmp_path: Path) -> None:
    ran = run_bash(tmp_path, run_step(), run_ctx_outputs(), {"python": run_stub(0), "python3": run_stub(0)})
    [argv] = module_calls(ran, "pipeline run") or [[]]
    roots = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--month-costs"]
    assert roots and all(r in ("dev-costs", "dev-costs/") for r in roots), argv


# ================================================================ concurrency: pages-production on publish only


def concurrency_lines() -> list[tuple[int, str, list[str]]]:
    lines = code_lines()
    return [(i, ln, child_block(lines, i)) for i, ln in enumerate(lines) if re.match(r"^\s*concurrency\s*:", ln)]


def test_o2_concurrency_one_block_on_publish_pages_production_not_cancelled() -> None:
    found = concurrency_lines()
    assert len(found) == 1, f"one concurrency: block; found {len(found)}"
    block = job_mapping(job("publish"), "concurrency")
    assert block.get("group") == PRODUCTION_GROUP, block
    assert block.get("cancel-in-progress") == "false", block


def test_o2_concurrency_never_at_workflow_level_or_on_other_jobs() -> None:
    assert "concurrency" not in top_level(), "workflow-level concurrency would put dry-run in the group"
    for name, j in jobs().items():
        if name != "publish":
            assert "concurrency" not in j.keys, f"job {name} has a concurrency: block"
    assert not re.search(r"cancel-in-progress\s*:\s*true", code())


# ================================================================ build job


def test_o2_build_job_builds_the_app_and_uploads_app_dist() -> None:
    b = job("build")
    assert re.search(r"npm ci", b.code) and re.search(r"npm run build", b.code), "build runs npm ci && npm run build"
    ups = [s for s in uploads(b) if s.with_.get("name") == "app-dist"]
    assert len(ups) == 1, "build uploads app-dist"
    assert ups[0].with_.get("path", "").rstrip("/") == "app/dist"
    assert ups[0].with_.get("if-no-files-found") == "error"


def test_o2_build_publish_needs_build_and_downloads_app_dist() -> None:
    pub = job("publish")
    assert "build" in pub.keys.get("needs", ""), pub.keys.get("needs")
    downs = [
        s for s in pub.steps if s.uses.startswith("actions/download-artifact@") and s.with_.get("name") == "app-dist"
    ]
    assert len(downs) == 1
    assert downs[0].index < deploy_step().index


def test_o2_build_job_checks_pages_project_first(tmp_path: Path) -> None:
    b = job("build")
    first = b.steps[0]
    ran = run_bash(tmp_path, first, base_ctx(pages_project=""), {})
    assert ran.code != 0 and "PAGES_PROJECT is not set" in ran.stdout + ran.stderr, (ran.code, ran.stderr)


# ================================================================ criterion 3: the pull_request dry-run job


def test_o2_ci_dry_run_pull_request_trigger_is_main_with_the_paths() -> None:
    body = "\n".join(strip_comment(ln) for ln in events()["pull_request"])
    assert re.search(r"branches\s*:\s*\[\s*['\"]?main['\"]?\s*\]|branches\s*:\s*\n\s*-\s*['\"]?main['\"]?", body), body
    for path in (".github/workflows/daily.yml", "pipeline/**", "config/**", "app/**", "requirements-ci.txt"):
        assert path in body, f"pull_request paths include {path}"


def test_o2_ci_dry_run_job_runs_on_pull_requests_and_dispatched_dry_runs_only() -> None:
    assert job_runs("dry-run", base_ctx(event="pull_request"))
    assert job_runs("dry-run", base_ctx(event="workflow_dispatch", mode="dry-run"))
    for ctx in (base_ctx(event="schedule"), base_ctx(event="workflow_dispatch", mode="run"),
                base_ctx(event="workflow_dispatch", mode="rerun")):
        assert not job_runs("dry-run", ctx), ctx["github.event_name"]


def test_o2_ci_dry_run_build_and_publish_never_run_on_a_pull_request() -> None:
    for live in ("true", ""):
        ctx = base_ctx(event="pull_request", daily_live=live, ref="refs/pull/1/merge")
        assert not job_runs("build", ctx) and not job_runs("publish", ctx)
        ctx = base_ctx(event="pull_request", daily_live=live, ref="refs/heads/main")
        assert not job_runs("publish", ctx), "publish on a pull_request even with ref main"


def test_o2_ci_dry_run_job_has_no_secret_no_token_and_no_environment() -> None:
    d = job("dry-run")
    assert not re.search(r"secrets\.|github\.token|GITHUB_TOKEN", d.code), "dry-run names a secret or the token"
    assert "environment" not in d.keys
    assert "ANTHROPIC" not in d.code, "no key in the dry-run job's environment"


def test_o2_ci_dry_run_job_is_hosted_read_only_without_concurrency() -> None:
    d = job("dry-run")
    assert scalar(d.keys.get("runs-on", "")) == "ubuntu-latest", d.keys.get("runs-on")
    perms = job_mapping(d, "permissions")
    assert perms in ({}, {"contents": "read"}), perms
    assert "concurrency" not in d.keys
    assert d.keys.get("timeout-minutes") == "30", d.keys.get("timeout-minutes")


def test_o2_ci_dry_run_never_deploys_or_pushes() -> None:
    d = job("dry-run")
    deploys = [c for s in d.steps for c in python_commands(strip_run(s)) if c[0] == "pipeline.deploy"]
    assert deploys, "the dry-run job builds the site with pipeline.deploy --dry-run"
    for argv in deploys:
        assert "--dry-run" in argv, argv
    assert not re.search(r"wrangler|cloudflare", d.code, re.I)
    assert not re.search(r"git\s+(?:-\S+\s+)*push", d.code)


def test_o2_ci_dry_run_uses_the_fixtures_the_local_data_branch_and_a_file_site() -> None:
    d = job("dry-run")
    keys = [command_key(c) for s in d.steps for c in python_commands(strip_run(s))]
    assert "pipeline.daily dry-run-fixtures" in keys and "pipeline.daily dry-run-data" in keys, keys
    assert keys.index("pipeline.daily dry-run-fixtures") < keys.index("pipeline.daily dry-run-data")
    plans = [c for s in d.steps for c in python_commands(strip_run(s)) if command_key(c) == "pipeline.daily plan"]
    assert len(plans) == 1, plans
    plan = plans[0]
    assert plan and (flag(plan, "--site") or "").startswith(("file://", '"file://', "$")), plan
    assert SITE not in d.code, "the dry run never checks the live site"


def test_o2_ci_dry_run_runs_on_recorded_replies_and_pages_without_month_costs() -> None:
    argv = [c for s in job("dry-run").steps for c in python_commands(strip_run(s)) if command_key(c) == "pipeline run"]
    assert len(argv) == 1, argv
    for f in ("--replies", "--pages", "--sources", "--editions", "--health", "--out", "--now", "--feeds"):
        assert flag(argv[0], f), f"dry-run's pipeline run has {f}: {argv[0]}"
    assert "--month-costs" not in argv[0]


def test_o2_ci_dry_run_runs_the_same_commands_in_the_same_order_as_publish() -> None:
    def seq(j: Job, drop: tuple[str, ...]) -> list[str]:
        keys = [command_key(c) for s in j.steps for c in python_commands(strip_run(s))]
        return [k for k in keys if k not in drop]

    pub = seq(job("publish"), ("pipeline.devcost fetch",))
    dry = seq(job("dry-run"), ("pipeline.daily dry-run-fixtures", "pipeline.daily dry-run-data"))
    assert pub == ["pipeline.daily plan", "pipeline run", "pipeline.datawriter", "pipeline.deploy"], pub
    assert dry == pub, f"dry-run {dry} vs publish {pub}"


def test_o2_ci_dry_run_writer_and_upload_run_after_a_failed_run() -> None:
    d = job("dry-run")
    writer = one(steps_with_command(d, "pipeline.datawriter"), "dry-run writer step")
    sc = Scenario(base_ctx(event="pull_request"), status="failure")
    assert condition(writer.fields.get("if"), sc), "the dry-run writer is if: always()"
    for up in article_uploads(d):
        assert condition(up.fields.get("if"), sc), f"{up.label} is if: always()"


# ================================================================ READING 1 (owner's card pending): DAILY_LIVE switch
# Reading: scheduled runs do nothing until the repo variable DAILY_LIVE is 'true' (decisions.md 8 Dec:
# "daily.yml stays off for real editions until E4 passes"); a dispatched run/rerun fails at publish's
# first step with the README's message. Change or drop this group alone if he chooses otherwise.

DAILY_LIVE_MESSAGE = "DAILY_LIVE is not true: daily.yml is off for real editions until E4 passes"


@pytest.mark.parametrize("live", ["", "false", "TRUE-ish", "1"], ids=["unset", "false", "other", "one"])
def test_reading_daily_live_schedule_skips_every_job_until_true(live: str) -> None:
    ctx = base_ctx(event="schedule", daily_live=live)
    for name in jobs():
        assert not job_runs(name, ctx), f"job {name} runs on a schedule with DAILY_LIVE={live!r}"


def test_reading_daily_live_schedule_runs_build_and_publish_when_true() -> None:
    ctx = base_ctx(event="schedule", daily_live="true")
    assert job_runs("build", ctx) and job_runs("publish", ctx)
    assert not job_runs("dry-run", ctx)


@pytest.mark.parametrize("mode", ["run", "rerun"])
def test_reading_daily_live_dispatch_reaches_publish_whatever_daily_live(mode: str) -> None:
    for live in ("", "true"):
        ctx = base_ctx(event="workflow_dispatch", mode=mode, daily_live=live)
        assert job_runs("build", ctx) and job_runs("publish", ctx), (mode, live)


def test_reading_daily_live_dispatch_dry_run_runs_only_the_dry_run_job() -> None:
    ctx = base_ctx(event="workflow_dispatch", mode="dry-run", daily_live="true")
    assert not job_runs("build", ctx) and not job_runs("publish", ctx)
    assert job_runs("dry-run", ctx)


@pytest.mark.parametrize("live", ["", "false"])
def test_reading_daily_live_gate_is_publishs_first_step_and_fails_with_the_message(tmp_path: Path, live: str) -> None:
    gate = job("publish").steps[0]
    assert gate.run is not None, "publish's first step is the run: gate"
    ran = run_bash(tmp_path, gate, base_ctx(event="workflow_dispatch", mode="run", daily_live=live), {})
    assert ran.code != 0, "the gate fails when DAILY_LIVE is not true"
    assert DAILY_LIVE_MESSAGE in ran.stdout + ran.stderr, ran.stdout + ran.stderr


def test_reading_daily_live_gate_passes_when_true_and_pages_project_set(tmp_path: Path) -> None:
    gate = job("publish").steps[0]
    ran = run_bash(tmp_path, gate, base_ctx(event="workflow_dispatch", mode="run", daily_live="true"), {})
    assert ran.code == 0, ran.stdout + ran.stderr


def test_reading_daily_live_gate_fails_on_empty_pages_project(tmp_path: Path) -> None:
    gate = job("publish").steps[0]
    ran = run_bash(tmp_path, gate, base_ctx(event="schedule", daily_live="true", pages_project=""), {})
    assert ran.code != 0 and "PAGES_PROJECT is not set" in ran.stdout + ran.stderr, ran.stdout + ran.stderr


def test_reading_daily_live_is_read_as_a_variable_never_written() -> None:
    assert re.search(r"vars\.DAILY_LIVE", code())
    assert not re.search(r"gh\s+variable|/actions/variables", code()), "the workflow never sets DAILY_LIVE"


# ================================================================ READING 2 (card pending): publish creates `data`
# Reading (README option A): when the probe finds no `data` branch, publish makes one orphan root commit
# in a fresh `data/` and pushes it with GITHUB_TOKEN, never forced. Option B (he creates it by hand) would
# replace the creation step with a failure; change or drop this group alone if he chooses B.

GIT_PRESENT, GIT_MISSING = 0, 2


def git_stub(ls_remote_exit: int) -> str:
    return (
        'case " $* " in\n'
        f'  *" ls-remote "*) [ {ls_remote_exit} -eq 0 ] && printf "0123abcd\\trefs/heads/data\\n"; '
        f'exit {ls_remote_exit};;\n'
        "esac\nexit 0\n"
    )


def test_reading_create_probe_has_id_data_and_lists_the_data_head() -> None:
    step = probe_step()
    assert step.id == "data", step.id
    line = re.search(r"\bgit\s+ls-remote\b[^\n;|&]*", strip_run(step))
    assert line and "--exit-code" in line.group(0), line
    assert re.search(r"--heads\b.*\bdata\b|\brefs/heads/data\b", line.group(0)), line.group(0)
    assert "continue-on-error" not in step.fields


@pytest.mark.parametrize(("git_exit", "present"), [(GIT_PRESENT, "true"), (GIT_MISSING, "false")])
def test_reading_create_probe_writes_present(tmp_path: Path, git_exit: int, present: str) -> None:
    ran = run_bash(tmp_path, probe_step(), base_ctx(), {"git": git_stub(git_exit)})
    assert ran.code == 0, ran.stderr
    assert ran.outputs.get("present") == present, ran.outputs


@pytest.mark.parametrize("git_exit", [1, 128])
def test_reading_create_probe_fails_on_any_other_git_exit(tmp_path: Path, git_exit: int) -> None:
    ran = run_bash(tmp_path, probe_step(), base_ctx(), {"git": git_stub(git_exit)})
    assert ran.code != 0, f"git exit {git_exit} must fail the job; outputs {ran.outputs}"


def test_reading_create_runs_only_when_missing_and_checkout_only_when_present() -> None:
    missing = walk_publish(base_ctx(), normal_outputs(present="false"))
    present = walk_publish(base_ctx(), normal_outputs(present="true"))
    assert missing.did(create_step()) and not missing.did(data_checkout())
    assert present.did(data_checkout()) and not present.did(create_step())
    assert probe_step().index < create_step().index and probe_step().index < data_checkout().index
    assert create_step().index < plan_step().index and data_checkout().index < plan_step().index


def test_reading_create_makes_one_empty_orphan_root_and_pushes_without_force(tmp_path: Path) -> None:
    ran = run_bash(tmp_path, create_step(), base_ctx(), {"git": "exit 0\n"})
    assert ran.code == 0, ran.stderr
    calls = ran.calls.get("git", [])
    inits = [c for c in calls if "init" in c]
    assert len(inits) == 1, calls
    assert ("-b" in inits[0] and "data" in inits[0]) or "--initial-branch=data" in inits[0], inits[0]
    commits = [c for c in calls if "commit" in c]
    assert len(commits) == 1 and "--allow-empty" in commits[0], commits
    assert not [c for c in calls if "add" in c or "fetch" in c or "pull" in c], calls
    pushes = [c for c in calls if "push" in c]
    assert len(pushes) == 1, pushes
    push = pushes[0]
    assert not {"--force", "-f", "--force-with-lease", "--mirror", "--delete", "-d"} & set(push), push
    assert not [a for a in push if a.startswith(("+", "--force"))], push
    assert any(re.fullmatch(r"HEAD:(refs/heads/)?data", a) for a in push), push


def test_reading_create_never_force_pushes_anywhere() -> None:
    for j in jobs().values():
        assert not re.search(r"--force|\bpush\b[^\n]*\s-f\b|\bpush\b[^\n]*\s\+", j.code), j.name


def test_reading_create_step_gets_the_token_and_runs_from_main_in_production() -> None:
    step = create_step()
    assert re.search(r"secrets\.GITHUB_TOKEN|github\.token", "\n".join(step.env.values())), step.env
    assert step.job == "publish"


def test_reading_create_then_commit_and_deploy_run_on_the_first_day() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(present="false"))
    assert walk.did(commit_step()) and walk.did(deploy_step())


def test_reading_create_failed_creation_skips_the_commit() -> None:
    walk = walk_publish(base_ctx(), normal_outputs(present="false"), outcomes={create_step().index: "failure"})
    assert not walk.did(commit_step()), "no data/ checkout, so no commit"
    assert not walk.did(run_step())
