"""O5 criterion (a): "Check: uses only `ANTHROPIC_API_KEY_DEV`; no deploy step" (docs/issues.md O5), plus
the rest of the workflow contract in pipeline/README.md, "Dev runs (`dev-run.yml`), issue O5".

Reads `.github/workflows/dev-run.yml` as text (no YAML library is in the lockfile). Until the file
exists (O5 step 3, under the owner's `approved-by-owner` label) every test here FAILS with a clear
message; none is skipped.

Comments are stripped before the structural checks, so a comment explaining what the workflow never
does doesn't trip them; the guard's `LIVE_KEY` check runs on the raw text, as the guard does.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from ops.guard_cli import LIVE_KEY

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "dev-run.yml"
ALLOWED_SECRETS = {"ANTHROPIC_API_KEY_DEV", "GITHUB_TOKEN"}
OTHER_TRIGGERS = (
    "push",
    "pull_request",
    "pull_request_target",
    "schedule",
    "workflow_run",
    "workflow_call",
    "repository_dispatch",
    "merge_group",
    "issue_comment",
    "issues",
    "release",
    "create",
    "delete",
    "deployment",
    "check_run",
    "check_suite",
    "status",
)


# ---------------------------------------------------------------- reading the file


def raw() -> str:
    if not WORKFLOW.is_file():
        pytest.fail(
            f"{WORKFLOW.relative_to(ROOT)} does not exist yet: O5 step 3 writes it (pipeline/README.md, "
            "'Dev runs'); this check stays red until then",
            pytrace=False,
        )
    return WORKFLOW.read_text(encoding="utf-8")


def strip_comment(line: str) -> str:
    return re.sub(r"(^|\s)#.*$", "", line).rstrip()


def code_lines() -> list[str]:
    return [strip_comment(line) for line in raw().splitlines()]


def code() -> str:
    return "\n".join(code_lines())


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


@dataclass
class Block:
    """A `key:` line, its inline value and the lines nested under it."""

    indent: int
    value: str
    body: list[str]

    def children(self) -> dict[str, str]:
        """`key: value` pairs one level down."""
        lines = [line for line in self.body if line.strip()]
        if not lines:
            return {}
        level = min(indent(line) for line in lines)
        out: dict[str, str] = {}
        for line in lines:
            if indent(line) == level:
                key, _, value = line.strip().partition(":")
                out[key.strip().strip("'\"")] = value.strip().strip("'\"")
        return out


def blocks(key: str, lines: list[str] | None = None, at_indent: int | None = None) -> list[Block]:
    lines = code_lines() if lines is None else lines
    pattern = re.compile(rf"^(\s*)(?:-\s+)?['\"]?{re.escape(key)}['\"]?\s*:(.*)$")
    found = []
    for i, line in enumerate(lines):
        m = pattern.match(line)
        if not m or (at_indent is not None and len(m.group(1)) != at_indent):
            continue
        level = len(m.group(1))
        body = []
        for nxt in lines[i + 1 :]:
            if nxt.strip() and indent(nxt) <= level:
                break
            body.append(nxt)
        found.append(Block(level, m.group(2).strip(), body))
    return found


def list_items() -> list[list[str]]:
    """Every `- ` item (steps included) with the lines nested under it."""
    lines = code_lines()
    items = []
    for i, line in enumerate(lines):
        if not re.match(r"^\s*-\s", line):
            continue
        level = indent(line)
        chunk = [line]
        for nxt in lines[i + 1 :]:
            if nxt.strip() and indent(nxt) <= level:
                break
            chunk.append(nxt)
        items.append(chunk)
    return items


def steps_using(action: str) -> list[str]:
    return [
        "\n".join(chunk)
        for chunk in list_items()
        if re.search(rf"^\s*(?:-\s+)?uses:\s*['\"]?{re.escape(action)}@", "\n".join(chunk), re.M)
    ]


def cost_upload_steps() -> list[str]:
    return [
        step
        for step in steps_using("actions/upload-artifact")
        if re.search(r"^\s*name:\s*['\"]?dev-cost-\$\{\{\s*github\.run_attempt\s*\}\}['\"]?\s*$", step, re.M)
    ]


# ---------------------------------------------------------------- criterion (a): trigger


def test_criterion_a_trigger_is_workflow_dispatch_only() -> None:
    on = blocks("on", at_indent=0)
    assert len(on) == 1, "one top-level on: key"
    block = on[0]
    if block.value:
        assert block.value.strip("[] '\"") == "workflow_dispatch", f"on: {block.value}"
    else:
        assert list(block.children()) == ["workflow_dispatch"], f"on: has {list(block.children())}"


def test_criterion_a_no_other_event_is_named() -> None:
    text = code()
    for event in OTHER_TRIGGERS:
        assert not re.search(rf"^\s*(?:-\s+)?{event}\s*:", text, re.M), f"{event}: appears"
    on = blocks("on", at_indent=0)
    if on and on[0].value:
        assert "," not in on[0].value


# ---------------------------------------------------------------- criterion (a): only the test key


def test_criterion_a_uses_the_test_key_secret() -> None:
    assert re.search(r"\$\{\{\s*secrets\.ANTHROPIC_API_KEY_DEV\s*\}\}", code())


def test_criterion_a_only_the_test_key_and_github_token_secrets_are_read() -> None:
    named = set(re.findall(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)", code()))
    assert named <= ALLOWED_SECRETS, f"other secrets read: {sorted(named - ALLOWED_SECRETS)}"
    assert not re.search(r"secrets\s*\[", code()), "no indexed secrets"
    assert not re.search(r"toJSON\(\s*secrets\s*\)", code(), re.I)


def test_criterion_a_no_live_key_is_named_and_the_guard_regex_passes() -> None:
    """ops/guard_cli.py fails any workflow other than daily.yml and secrets-check.yml whose text
    matches LIVE_KEY, comments included."""
    text = raw()
    found = LIVE_KEY.search(text)
    assert found is None, f"guard's LIVE_KEY matches {found.group(0)!r}" if found else ""
    assert not re.search(r"ANTHROPIC_API_KEY(?!_DEV)", text)


def test_criterion_a_no_environment_so_the_production_key_is_unreachable() -> None:
    assert not re.search(r"^\s*environment\s*:", code(), re.M)
    assert "production" not in code()


def test_criterion_a_no_secrets_inherit() -> None:
    assert not re.search(r"secrets\s*:\s*inherit", raw())


def test_criterion_a_no_cloudflare_secret_or_host() -> None:
    text = code()
    assert not re.search(r"cloudflare", text, re.I)
    assert "pages.dev" not in text


# ---------------------------------------------------------------- criterion (a): no deploy step


def test_criterion_a_no_pipeline_deploy() -> None:
    assert not re.search(r"pipeline[./]deploy", code())


def test_criterion_a_no_wrangler() -> None:
    assert not re.search(r"wrangler", code(), re.I)


def test_criterion_a_no_git_push() -> None:
    assert not re.search(r"git\s+(?:-\S+\s+)*push", code())


def test_criterion_a_permissions_are_exactly_contents_read_and_actions_read() -> None:
    top = blocks("permissions", at_indent=0)
    assert len(top) == 1, "a top-level permissions: block"
    every = blocks("permissions")
    for block in every:
        assert not block.value, f"permissions: {block.value} (use the two-key map)"
        assert block.children() == {"contents": "read", "actions": "read"}, block.children()
    assert not re.search(r":\s*write\b|write-all", code())


def test_criterion_a_every_checkout_persists_no_credentials() -> None:
    checkouts = steps_using("actions/checkout")
    assert len(checkouts) >= 2, "the branch and the data branch are checked out"
    for step in checkouts:
        assert re.search(r"^\s*persist-credentials:\s*false\s*$", step, re.M), step


# ---------------------------------------------------------------- criterion (a): concurrency and timeout


def test_criterion_a_dev_run_concurrency_group_is_set_without_cancelling() -> None:
    groups = blocks("concurrency")
    assert groups, "a concurrency: key"
    ok = []
    for block in groups:
        if block.value:
            ok.append(block.value.strip("'\"") == "dev-run")
        else:
            kids = block.children()
            ok.append(kids.get("group") == "dev-run" and kids.get("cancel-in-progress", "false") == "false")
    assert any(ok), [(b.value, b.children()) for b in groups]
    assert not re.search(r"cancel-in-progress:\s*true", code())


def test_criterion_a_job_timeout_is_45_minutes() -> None:
    # Every target keeps 45 minutes except E4's `e4`, which gets 180 (pipeline/README.md, "Model pick
    # (E4)", "`dev-run.yml` change"): one job, one expression on the target.
    found = re.findall(r"^\s*timeout-minutes:\s*(.+?)\s*$", code(), re.M)
    assert found == ["${{ inputs.target == 'e4' && 180 || 45 }}"], found


# ---------------------------------------------------------------- criterion (a): cost artifact and month cap


def test_criterion_a_dev_cost_artifact_is_uploaded_with_if_always() -> None:
    uploads = cost_upload_steps()
    assert len(uploads) == 1, "one upload-artifact step named dev-cost-${{ github.run_attempt }}"
    step = uploads[0]
    assert re.search(r"^\s*(?:-\s+)?if:\s*(?:\$\{\{\s*)?always\(\)(?:\s*\}\})?\s*$", step, re.M), step
    assert "cost.jsonl" in step


def test_criterion_a_dev_cost_artifact_is_kept_at_least_35_days() -> None:
    [step] = cost_upload_steps() or [""]
    found = re.search(r"^\s*retention-days:\s*(\d+)\s*$", step, re.M)
    assert found and int(found.group(1)) >= 35, step


def test_criterion_a_uploads_never_include_fetched_text_or_other_costs() -> None:
    uploads = steps_using("actions/upload-artifact")
    assert uploads, "the workflow uploads its artifacts"
    for step in uploads:
        for line in step.splitlines():
            item = line.strip().removeprefix("path:").strip()
            if item.startswith("!"):
                continue
            assert "dev-costs" not in item, line
            assert not re.search(r"(?<![\w-])(data|artifacts)/", item), line
            assert "dump" not in item, line


def test_criterion_a_devcost_fetch_runs_before_the_target_with_both_month_cost_roots() -> None:
    text = code()
    fetch = text.find("python -m pipeline.devcost fetch")
    assert fetch >= 0, "the devcost fetch step"
    for flag in ("--month-costs dev-costs/", "--month-costs data/runs/"):
        at = text.find(flag)
        assert at > fetch, f"{flag} after the fetch"


# ---------------------------------------------------------------- KEY RULE (owner's open card, 10 Dec)
# Written on the card's recommended reading: dev-run.yml sets only ANTHROPIC_API_KEY_DEV and the meter
# reads it (pipeline/tests/test_meter_dev_key.py). Drop this section with that file if he chooses otherwise.


def test_key_rule_env_sets_anthropic_api_key_dev_from_the_dev_secret() -> None:
    assert re.search(
        r"^\s*ANTHROPIC_API_KEY_DEV:\s*\$\{\{\s*secrets\.ANTHROPIC_API_KEY_DEV\s*\}\}\s*$", code(), re.M
    ), "env: ANTHROPIC_API_KEY_DEV: ${{ secrets.ANTHROPIC_API_KEY_DEV }}"


def test_key_rule_the_dev_secret_goes_into_no_other_variable() -> None:
    for line in code_lines():
        if re.search(r"secrets\.ANTHROPIC_API_KEY_DEV", line):
            assert re.match(r"^\s*ANTHROPIC_API_KEY_DEV:", line), line


# ---------------------------------------------------------------- DATA BRANCH MAY BE MISSING (review, PR 106)
# The `data` branch first arrives with P8b and O2; `actions/checkout` fails on a missing ref, so the post-merge
# criterion ("one owner-started run completes and uploads cost.jsonl") needs the job to probe for it first.
#
# Contract pinned here:
# * A `run:` step with an `id:` probes the branch with `git ls-remote --exit-code --heads origin data` (or
#   `refs/heads/data`), before the data checkout. Its script holds no `${{ }}` and it has no
#   `continue-on-error`. It writes one output to `$GITHUB_OUTPUT` and exits 0 when git exits 0 (present) or 2
#   (missing), the two values differing; any other git exit fails the step, so the job.
# * The data checkout's `if:` reads `steps.<id>.outputs.<name>` (with `==`, `!=`, `fromJSON()` or `&&`):
#   true when present, false when missing.
# * `--month-costs data/runs/` reaches the target only when present; `--month-costs dev-costs/` always. Either
#   the step holding the flag is gated by the same output in its `if:`, or it reads the output through its
#   `env:` and adds the flag in shell; the second form is run here with `python` stubbed.
# * Every other `run:` step that reads `data/` is gated the same way, so the missing case runs to the end.
# * No `run:` script interpolates `inputs.*` or `github.event.*` (or branch names); values go through `env:`.
#
# The probe and the env-gated target step are run under bash with a fake `git` and `python` on PATH, in a
# temp folder: no network, no real git, no model call.

FIXED_NOW = "2026-12-11T05:00:00+05:30"
INPUTS = {"target": "pipeline", "now": ""}
GIT_PRESENT, GIT_MISSING = 0, 2
UNTRUSTED = re.compile(r"\$\{\{[^}]*\b(inputs\.|github\.event\.|github\.head_ref|github\.ref_name|github\.ref\b)")
STEP_KEYS = ("id", "if", "uses", "run", "shell", "continue-on-error", "name")


@dataclass
class Step:
    index: int
    fields: dict[str, str]
    run: str | None
    env: dict[str, str]
    with_: dict[str, str]
    text: str

    @property
    def id(self) -> str:
        return self.fields.get("id", "")


def _scalar(value: str) -> str:
    """A plain YAML scalar: comment dropped, one pair of matching outer quotes removed."""
    value = strip_comment(value).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _block_scalar(lines: list[str]) -> str:
    body = list(lines)
    while body and not body[-1].strip():
        body.pop()
    real = [line for line in body if line.strip()]
    if not real:
        return ""
    cut = min(indent(line) for line in real)
    return "\n".join(line[cut:] for line in body) + "\n"


def _mapping(lines: list[str]) -> dict[str, str]:
    real = [line for line in lines if line.strip() and not line.strip().startswith("#")]
    if not real:
        return {}
    level = min(indent(line) for line in real)
    out: dict[str, str] = {}
    for line in real:
        if indent(line) == level:
            key, _, value = line.strip().partition(":")
            out[key.strip().strip("'\"")] = _scalar(value)
    return out


def steps() -> list[Step]:
    """Every job step, parsed from the raw text (so `run:` scripts keep their comments and `#` chars)."""
    lines = raw().splitlines()
    starts = [i for i, line in enumerate(lines) if re.match(r"^\s*steps\s*:\s*$", line)]
    assert starts, "a steps: list"
    found: list[Step] = []
    for start in starts:
        level = indent(lines[start])
        body = []
        for nxt in lines[start + 1 :]:
            if nxt.strip() and not nxt.strip().startswith("#") and indent(nxt) <= level:
                break
            body.append(nxt)
        items = [i for i, line in enumerate(body) if re.match(r"^\s*-\s", line)]
        item_level = min(indent(body[i]) for i in items) if items else 0
        heads = [i for i in items if indent(body[i]) == item_level]
        for n, head in enumerate(heads):
            end = heads[n + 1] if n + 1 < len(heads) else len(body)
            chunk = body[head:end]
            first = chunk[0]
            chunk = [first[:item_level] + "  " + first[item_level + 2 :], *chunk[1:]]
            key_level = item_level + 2
            fields: dict[str, str] = {}
            run_text: str | None = None
            env: dict[str, str] = {}
            with_: dict[str, str] = {}
            for i, line in enumerate(chunk):
                m = re.match(r"^(\s*)([A-Za-z_-]+)\s*:(.*)$", line)
                if not m or len(m.group(1)) != key_level:
                    continue
                key, value = m.group(2), m.group(3)
                nested = []
                for nxt in chunk[i + 1 :]:
                    if nxt.strip() and indent(nxt) <= key_level:
                        break
                    nested.append(nxt)
                if key == "run":
                    v = value.strip()
                    run_text = _block_scalar(nested) if v[:1] in ("|", ">") else _scalar(v) + "\n"
                elif key == "env":
                    env = _mapping(nested)
                elif key == "with":
                    with_ = _mapping(nested)
                elif key in STEP_KEYS:
                    fields[key] = _scalar(value)
            found.append(Step(len(found), fields, run_text, env, with_, "\n".join(chunk)))
    return found


def probe_steps() -> list[Step]:
    return [s for s in steps() if s.run is not None and re.search(r"\bgit\s+ls-remote\b", s.run)]


def the_probe() -> Step:
    probes = probe_steps()
    assert len(probes) == 1, (
        "one run: step probes the data branch with `git ls-remote --exit-code --heads origin data` "
        f"before checking it out; found {len(probes)}"
    )
    return probes[0]


def data_checkouts() -> list[Step]:
    return [
        s
        for s in steps()
        if re.match(r"actions/checkout@", s.fields.get("uses", ""))
        and s.with_.get("ref", "") in ("data", "refs/heads/data")
    ]


def the_data_checkout() -> Step:
    found = data_checkouts()
    assert len(found) == 1, f"one actions/checkout step with ref: data; found {len(found)}"
    return found[0]


def shell_flags(step: Step) -> list[str]:
    shell = step.fields.get("shell", "")
    if shell == "":
        return ["-e"]  # GitHub's default on Linux: bash -e {0}
    if shell == "bash":
        return ["-e", "-o", "pipefail"]  # bash --noprofile --norc -eo pipefail {0}
    pytest.fail(f"step {step.id or step.index} uses shell {shell!r}; these checks run bash", pytrace=False)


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


def write_stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def base_env(tmp: Path) -> dict[str, str]:
    for name in ("output", "env", "summary", "path"):
        (tmp / f"gh-{name}").write_text("")
    return {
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
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_RUN_ID": "1",
        "RUNNER_TEMP": str(tmp / "runner-temp"),
        "CI": "true",
        "GITHUB_ACTIONS": "true",
    }


@dataclass
class ProbeResult:
    code: int
    outputs: dict[str, str]
    git_calls: list[list[str]]
    stderr: str


def run_probe(tmp: Path, git_exit: int) -> ProbeResult:
    if shutil.which("bash") is None:
        pytest.fail("bash is needed to run the probe step", pytrace=False)
    step = the_probe()
    assert step.run is not None
    assert "${{" not in step.run, "the probe script interpolates nothing"
    for d in ("bin", "home", "ws", "runner-temp"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    log = tmp / "git-calls"
    write_stub(
        tmp / "bin" / "git",
        f'{{ for a in "$@"; do printf "%s\\037" "$a"; done; printf "\\036"; }} >> "{log}"\n'
        'case " $* " in\n'
        f'  *" ls-remote "*) [ {git_exit} -eq 0 ] && printf "0123abcd\\trefs/heads/data\\n"; exit {git_exit};;\n'
        "esac\nexit 0\n",
    )
    env = base_env(tmp)
    for key, value in step.env.items():
        assert "${{" not in value or not UNTRUSTED.search(value), f"probe env {key}: {value}"
        env[key] = re.sub(r"\$\{\{[^}]*\}\}", "", value)
    script = tmp / "probe.sh"
    script.write_text(step.run)
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", *shell_flags(step), str(script)],
        cwd=tmp / "ws",
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    calls = [c.split("\x1f")[:-1] for c in log.read_text().split("\x1e")[:-1]] if log.exists() else []
    return ProbeResult(done.returncode, read_outputs(tmp / "gh-output"), calls, done.stderr)


def probe_values(tmp: Path) -> tuple[str, dict[str, str], dict[str, str]]:
    """(output name, outputs when present, outputs when missing)."""
    present = run_probe(tmp / "present", GIT_PRESENT)
    missing = run_probe(tmp / "missing", GIT_MISSING)
    assert present.code == 0, f"probe failed with the branch present: {present.stderr}"
    assert missing.code == 0, f"probe failed with the branch missing (git exit 2): {missing.stderr}"
    names = [k for k in set(present.outputs) | set(missing.outputs) if present.outputs.get(k) != missing.outputs.get(k)]
    assert len(names) == 1, (
        f"one output tells present from missing; present={present.outputs} missing={missing.outputs}"
    )
    return names[0], present.outputs, missing.outputs


# ------------------------------------------------ a tiny evaluator for the `if:` forms this contract allows


def _unwrap(expr: str) -> str:
    expr = expr.strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", expr, re.S)
    return (m.group(1) if m else expr).strip()


def _operand(token: str, ctx: dict[str, str]) -> str:
    token = token.strip()
    if re.fullmatch(r"'[^']*'", token):
        return token[1:-1]
    if token in ctx:
        return ctx[token]
    m = re.fullmatch(r"steps\.([\w-]+)\.outputs\.([\w-]+)", token)
    if m:
        return ""  # an unknown or unset output is the empty string
    pytest.fail(f"if: operand {token!r} is outside the forms this check reads", pytrace=False)


def evaluate_if(expr: str, ctx: dict[str, str]) -> bool:
    """GitHub semantics for: terms joined by `&&`; each `success()`, `always()`, `!cancelled()`, `a == b`,
    `a != b` (strings compared case-insensitively), `fromJSON(x)` or a bare `x` (truthy unless empty)."""
    body = _unwrap(expr)
    if "||" in body:
        pytest.fail(f"if: {expr!r}: `||` is outside the forms this check reads", pytrace=False)
    result = True
    for term in body.split("&&"):
        term = term.strip()
        while term.startswith("(") and term.endswith(")"):
            term = term[1:-1].strip()
        if term in ("success()", "always()", "!cancelled()"):
            continue
        m = re.fullmatch(r"(.+?)\s*(==|!=)\s*(.+)", term)
        if m:
            left, right = _operand(m.group(1), ctx).lower(), _operand(m.group(3), ctx).lower()
            result = result and ((left == right) if m.group(2) == "==" else (left != right))
            continue
        m = re.fullmatch(r"fromJSON\((.+)\)", term, re.I)
        if m:
            value = _operand(m.group(1), ctx)
            assert value in ("true", "false"), f"fromJSON of {value!r}"
            result = result and value == "true"
            continue
        if term.startswith("!"):
            result = result and _operand(term[1:], ctx) == ""
            continue
        result = result and _operand(term, ctx) != ""
    return result


def context(probe_id: str, outputs: dict[str, str]) -> dict[str, str]:
    ctx = {f"steps.{probe_id}.outputs.{k}": v for k, v in outputs.items()}
    for key, value in INPUTS.items():
        ctx[f"inputs.{key}"] = value
        ctx[f"github.event.inputs.{key}"] = value
    return ctx


def reads_probe(text: str, probe_id: str, name: str) -> bool:
    return bool(re.search(rf"steps\.{re.escape(probe_id)}\.outputs\.{re.escape(name)}\b", text))


def runs_in(step: Step, ctx: dict[str, str]) -> bool:
    return "if" not in step.fields or evaluate_if(step.fields["if"], ctx)


def env_value(value: str, ctx: dict[str, str]) -> str:
    def sub(m: re.Match[str]) -> str:
        expr = m.group(1).strip()
        if expr in ctx:
            return ctx[expr]
        if expr.startswith("secrets."):
            return "test-placeholder"
        return FIXED_NOW  # other step outputs (a computed --now) and github.* context values

    return re.sub(r"\$\{\{(.*?)\}\}", sub, value)


def run_target_step(tmp: Path, step: Step, ctx: dict[str, str], present: bool) -> list[list[str]]:
    """Run an env-gated target step with `python`/`pip` stubbed; returns every python call's argv."""
    assert step.run is not None
    assert "${{" not in step.run, f"step {step.id or step.index}: values reach the script through env:, not ${{{{ }}}}"
    for d in ("bin", "home", "ws", "runner-temp"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    ws = tmp / "ws"
    if present:
        (ws / "data" / "runs" / "2026-12-01" / "v1").mkdir(parents=True)
        (ws / "data" / "runs" / "2026-12-01" / "v1" / "cost.jsonl").write_text("")
        (ws / "data" / "editions").mkdir(parents=True)
        (ws / "data" / "editions" / "2026-12-01.json").write_text("{}\n")
    (ws / "dev-costs").mkdir()
    log = tmp / "py-calls"
    recorder = f'{{ for a in "$@"; do printf "%s\\037" "$a"; done; printf "\\036"; }} >> "{log}"\nexit 0\n'
    for name in ("python", "python3", "pip", "pip3"):
        write_stub(tmp / "bin" / name, recorder)
        write_stub(ws / ".venv" / "bin" / name, recorder)
    env = base_env(tmp)
    env["GITHUB_WORKSPACE"] = str(ws)
    for key, value in step.env.items():
        env[key] = env_value(value, ctx)
    script = tmp / "target.sh"
    script.write_text(step.run)
    done = subprocess.run(
        ["bash", "--noprofile", "--norc", *shell_flags(step), str(script)],
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, f"step {step.id or step.index} failed (present={present}): {done.stderr}"
    return [c.split("\x1f")[:-1] for c in log.read_text().split("\x1e")[:-1]] if log.exists() else []


def month_cost_roots(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--month-costs"]


def target_roots(tmp: Path, present: bool) -> list[list[str]]:
    """The `--month-costs` roots of every target call that runs, present or missing."""
    probe = the_probe()
    name, on_present, on_missing = probe_values(tmp / "probe")
    ctx = context(probe.id, on_present if present else on_missing)
    holders = [s for s in steps() if s.run is not None and "--month-costs" in s.run]
    assert holders, "a run: step passes --month-costs to the target"
    roots: list[list[str]] = []
    for step in holders:
        if not runs_in(step, ctx):
            continue
        assert step.run is not None
        if any(reads_probe(v, probe.id, name) for v in step.env.values()):
            calls = run_target_step(tmp / f"target-{step.index}-{present}", step, ctx, present)
            targets = [c for c in calls if "--month-costs" in c]
            assert targets, f"step {step.id or step.index} made no call with --month-costs: {calls}"
            roots.extend(month_cost_roots(c) for c in targets)
        else:
            text = step.run
            roots.append(re.findall(r"--month-costs[ =]+(\S+)", text))
    assert roots, f"no target step runs when the data branch is {'present' if present else 'missing'}"
    return roots


# ------------------------------------------------ the probe step


def test_data_branch_probe_is_a_run_step_with_an_id_using_ls_remote_exit_code_for_the_data_head() -> None:
    step = the_probe()
    assert step.id, "the probe step has an id:, so later steps read its output"
    assert step.run is not None
    command = re.search(r"\bgit\s+ls-remote\b[^\n;|&]*", step.run)
    assert command, step.run
    line = command.group(0)
    assert "--exit-code" in line, line
    assert re.search(r"--heads\b.*\bdata\b|\brefs/heads/data\b", line), line


def test_data_branch_probe_runs_before_the_data_checkout() -> None:
    assert the_probe().index < the_data_checkout().index


def test_data_branch_probe_script_interpolates_no_expression() -> None:
    step = the_probe()
    assert step.run is not None and "${{" not in step.run, step.run


def test_data_branch_probe_has_no_continue_on_error() -> None:
    assert "continue-on-error" not in the_probe().fields, "any other ls-remote failure must fail the job"


def test_data_branch_probe_calls_git_ls_remote_with_exit_code_for_the_data_head(tmp_path: Path) -> None:
    result = run_probe(tmp_path, GIT_PRESENT)
    calls = [c for c in result.git_calls if "ls-remote" in c]
    assert len(calls) == 1, result.git_calls
    [argv] = calls
    assert "--exit-code" in argv, argv
    assert ("--heads" in argv and "data" in argv) or "refs/heads/data" in argv, argv


def test_data_branch_probe_present_exit_0_succeeds_and_writes_an_output(tmp_path: Path) -> None:
    result = run_probe(tmp_path, GIT_PRESENT)
    assert result.code == 0, result.stderr
    assert result.outputs, "the probe writes its answer to $GITHUB_OUTPUT"


def test_data_branch_probe_missing_exit_2_succeeds_and_writes_an_output(tmp_path: Path) -> None:
    result = run_probe(tmp_path, GIT_MISSING)
    assert result.code == 0, f"git exit 2 (no such branch) must not fail the job: {result.stderr}"
    assert result.outputs, "the probe writes its answer to $GITHUB_OUTPUT"


def test_data_branch_probe_present_and_missing_write_different_values(tmp_path: Path) -> None:
    probe_values(tmp_path)


@pytest.mark.parametrize("git_exit", [1, 128, 3], ids=["exit-1", "exit-128-auth-or-network", "exit-3"])
def test_data_branch_probe_any_other_ls_remote_failure_fails_the_step(tmp_path: Path, git_exit: int) -> None:
    result = run_probe(tmp_path, git_exit)
    assert result.code != 0, f"git exit {git_exit} must fail the job, not read as 'missing'; outputs {result.outputs}"


# ------------------------------------------------ the data checkout


def test_data_branch_checkout_if_reads_the_probe_output(tmp_path: Path) -> None:
    probe = the_probe()
    name, _, _ = probe_values(tmp_path)
    checkout = the_data_checkout()
    assert "if" in checkout.fields, "the data checkout has an if: on the probe's output"
    assert reads_probe(checkout.fields["if"], probe.id, name), (
        f"if: {checkout.fields['if']!r} reads steps.{probe.id}.outputs.{name}"
    )


@pytest.mark.parametrize("present", [True, False], ids=["present-runs", "missing-skipped"])
def test_data_branch_checkout_runs_when_present_and_is_skipped_when_missing(tmp_path: Path, present: bool) -> None:
    probe = the_probe()
    _, on_present, on_missing = probe_values(tmp_path)
    checkout = the_data_checkout()
    assert "if" in checkout.fields, "the data checkout has an if: on the probe's output"
    ctx = context(probe.id, on_present if present else on_missing)
    assert evaluate_if(checkout.fields["if"], ctx) is present, checkout.fields["if"]


# ------------------------------------------------ the month-cost roots


def test_data_branch_present_target_gets_both_month_cost_roots(tmp_path: Path) -> None:
    for roots in target_roots(tmp_path, present=True):
        assert "dev-costs/" in roots and "data/runs/" in roots, roots


def test_data_branch_missing_target_gets_only_dev_costs(tmp_path: Path) -> None:
    for roots in target_roots(tmp_path, present=False):
        assert "dev-costs/" in roots, roots
        assert "data/runs/" not in roots, f"--month-costs data/runs/ passed with no data checkout: {roots}"


def test_data_branch_missing_every_other_step_reading_data_is_gated(tmp_path: Path) -> None:
    """The editions copy (`dev/editions/` from `data/editions/`) and anything else under `data/` must not
    fail the missing case: each such run: step is skipped by an if: on the probe output, or reads that
    output through env: and handles it in shell."""
    probe = the_probe()
    name, _, on_missing = probe_values(tmp_path)
    ctx = context(probe.id, on_missing)
    for step in steps():
        if step is probe or step.run is None:
            continue
        if not re.search(r"(?<![\w/.-])(?:\./)?data/", step.run):
            continue
        gated_by_if = "if" in step.fields and reads_probe(step.fields["if"], probe.id, name)
        gated_by_env = any(reads_probe(v, probe.id, name) for v in step.env.values())
        assert gated_by_if or gated_by_env, f"step {step.id or step.fields.get('name') or step.index} reads data/"
        if gated_by_if and not gated_by_env:
            assert not runs_in(step, ctx), f"step {step.id or step.index} runs with the data branch missing"


# ------------------------------------------------ untrusted values


def test_untrusted_no_run_script_interpolates_inputs_event_or_ref_values() -> None:
    for step in steps():
        if step.run is None:
            continue
        found = UNTRUSTED.search(step.run)
        assert found is None, f"step {step.id or step.fields.get('name') or step.index}: {found.group(0)}... in run:"
