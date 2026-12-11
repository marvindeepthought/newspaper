"""O4: the criterion "check" on `.github/workflows/deploy-app.yml` and `preview.yml`, read as text.

Issue O4 (docs/issues.md): "Check: shares O2's concurrency group; previews always use a
non-production branch name." The contract is pipeline/README.md, "Deploy workflows (issue O4)".

No YAML library is in the lockfile (adding one is a dependency change), so the files are read as
text with a small indentation-based reader below: top-level keys, jobs, a job's own keys, its
steps, and each `concurrency:` block. Full-line comments and ` #` trailing comments are dropped
before the structural checks, so a comment such as "never --production" is not a finding; the
Anthropic-key check reads the raw file, comments included, as the guard does.

The workflow files land in O4's step 3 under `approved-by-owner` (`.github/` is protected, G4);
until then every test here fails with "<file> is missing". `daily.yml` is O2's: while it does not
exist, the shared-group test checks deploy-app's literal `pages-production` (a plain `if`, no skip).
"""
from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
DEPLOY_APP = "deploy-app.yml"
PREVIEW = "preview.yml"
DAILY = "daily.yml"

PRODUCTION_GROUP = "pages-production"
PREVIEW_GROUP = "preview-${{ github.event.pull_request.number }}"
SAME_REPO = "github.event.pull_request.head.repo.full_name == github.repository"
CLOUDFLARE_SECRETS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")


# --- reading -------------------------------------------------------------------------------------


def raw(name: str) -> str:
    path = WORKFLOWS / name
    if not path.is_file():
        pytest.fail(f".github/workflows/{name} is missing: O4 step 3 adds it (under approved-by-owner)")
    return path.read_text(encoding="utf-8")


_TRAILING_COMMENT = re.compile(r"\s+#.*$")


def strip_comments(text: str) -> str:
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            out.append("")
        else:
            out.append(_TRAILING_COMMENT.sub("", line).rstrip())
    return "\n".join(out)


def norm(expr: str) -> str:
    """Collapse whitespace and drop surrounding quotes, so `"${{  x  }}"` equals `${{ x }}`."""
    s = expr.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    s = re.sub(r"\$\{\{\s*", "${{ ", s)
    s = re.sub(r"\s*\}\}", " }}", s)
    return re.sub(r"\s+", " ", s).strip()


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def child_block(lines: list[str], i: int) -> list[str]:
    """The lines after `lines[i]` indented deeper than it (blank lines kept)."""
    base = indent(lines[i])
    out = []
    for line in lines[i + 1:]:
        if line.strip() and indent(line) <= base:
            break
        out.append(line)
    return out


@dataclass
class Workflow:
    name: str
    raw: str
    text: str  # comments stripped
    lines: list[str]

    def top_block(self, key_pattern: str) -> list[str] | None:
        rx = re.compile(rf"^{key_pattern}:\s*(.*)$")
        for i, line in enumerate(self.lines):
            m = rx.match(line)
            if m:
                return [m.group(1), *child_block(self.lines, i)]
        return None

    def jobs(self) -> dict[str, list[str]]:
        block = self.top_block("jobs")
        if block is None:
            pytest.fail(f"{self.name}: no top-level jobs:")
        body = [ln for ln in block[1:]]
        nonblank = [ln for ln in body if ln.strip()]
        if not nonblank:
            pytest.fail(f"{self.name}: jobs: is empty")
        job_indent = indent(nonblank[0])
        jobs: dict[str, list[str]] = {}
        header = re.compile(rf"^ {{{job_indent}}}([A-Za-z0-9_-]+):\s*$")
        for i, line in enumerate(body):
            m = header.match(line)
            if m:
                jobs[m.group(1)] = child_block(body, i)
        return jobs


def load(name: str) -> Workflow:
    text = raw(name)
    stripped = strip_comments(text)
    return Workflow(name, text, stripped, stripped.splitlines())


def job_key(job: list[str], key: str) -> str | None:
    """The value of `key` among the job's own keys (inline value, or the block joined)."""
    nonblank = [ln for ln in job if ln.strip()]
    if not nonblank:
        return None
    body_indent = indent(nonblank[0])
    rx = re.compile(rf"^ {{{body_indent}}}{re.escape(key)}:\s*(.*)$")
    for i, line in enumerate(job):
        m = rx.match(line)
        if m:
            return " ".join([m.group(1), *(ln.strip() for ln in child_block(job, i))]).strip()
    return None


def job_own_lines(job: list[str]) -> list[str]:
    """The job's lines outside its `steps:` block."""
    nonblank = [ln for ln in job if ln.strip()]
    body_indent = indent(nonblank[0]) if nonblank else 0
    out: list[str] = []
    skip_until = -1
    for i, line in enumerate(job):
        if i <= skip_until:
            continue
        if re.match(rf"^ {{{body_indent}}}steps:\s*$", line):
            skip_until = i + len(child_block(job, i))
            continue
        out.append(line)
    return out


def steps(job: list[str]) -> list[list[str]]:
    nonblank = [ln for ln in job if ln.strip()]
    if not nonblank:
        return []
    body_indent = indent(nonblank[0])
    for i, line in enumerate(job):
        if re.match(rf"^ {{{body_indent}}}steps:\s*$", line):
            block = child_block(job, i)
            items = [ln for ln in block if ln.strip()]
            if not items:
                return []
            item_indent = min(indent(ln) for ln in items)
            out: list[list[str]] = []
            for ln in block:
                if ln.strip().startswith("- ") and indent(ln) == item_indent:
                    out.append([ln])
                elif out:
                    out[-1].append(ln)
            return out
    return []


def step_env_lines(step: list[str]) -> list[str]:
    """The lines of the step's own `env:` block."""
    first = step[0]
    key_indent = indent(first) + 2
    as_lines = [" " * key_indent + first.strip()[2:], *step[1:]]
    for i, line in enumerate(as_lines):
        if re.match(rf"^ {{{key_indent}}}env:\s*$", line):
            return child_block(as_lines, i)
    return []


@dataclass
class Concurrency:
    group: str | None
    cancel: str | None


def concurrency_blocks(wf: Workflow) -> list[Concurrency]:
    out = []
    for i, line in enumerate(wf.lines):
        m = re.match(r"^\s*concurrency:\s*(.*)$", line)
        if not m:
            continue
        if m.group(1).strip():
            out.append(Concurrency(norm(m.group(1)), None))
            continue
        group = cancel = None
        for ln in child_block(wf.lines, i):
            g = re.match(r"^\s*group:\s*(.+)$", ln)
            c = re.match(r"^\s*cancel-in-progress:\s*(.+)$", ln)
            if g:
                group = norm(g.group(1))
            if c:
                cancel = norm(c.group(1))
        out.append(Concurrency(group, cancel))
    return out


def joined(text: str) -> str:
    """Shell line continuations joined, so one command is on one line."""
    return re.sub(r"\\\n\s*", " ", text)


def deploy_commands(wf: Workflow) -> list[list[str]]:
    """Every `python -m pipeline.deploy ...` command, as shell words."""
    out = []
    for line in joined(wf.text).splitlines():
        idx = line.find("python -m pipeline.deploy")
        if idx < 0:
            continue
        rest = line[idx:]
        try:
            out.append(shlex.split(rest))
        except ValueError:
            pytest.fail(f"{wf.name}: can't read the deploy command: {rest}")
    return out


def arg(words: list[str], flag: str) -> str | None:
    for i, w in enumerate(words):
        if w == flag and i + 1 < len(words):
            return words[i + 1]
        if w.startswith(flag + "="):
            return w.split("=", 1)[1]
    return None


PAGES_PROJECT_VALUE = re.compile(r"^\$\{?PAGES_PROJECT\}?$|^\$\{\{\s*vars\.PAGES_PROJECT\s*\}\}$")


# --- O4-1a: shares O2's concurrency group --------------------------------------------------------


def test_o4_check_deploy_app_concurrency_group_is_pages_production_not_cancelled() -> None:
    wf = load(DEPLOY_APP)
    blocks = concurrency_blocks(wf)
    assert blocks, f"{DEPLOY_APP}: no concurrency: block"
    assert {b.group for b in blocks} == {PRODUCTION_GROUP}, blocks
    for b in blocks:
        assert b.cancel == "false", f"{DEPLOY_APP}: cancel-in-progress must be written as false: {b}"


def test_o4_check_deploy_app_group_matches_daily_when_daily_exists() -> None:
    wf = load(DEPLOY_APP)
    mine = {b.group for b in concurrency_blocks(wf)}
    assert mine == {PRODUCTION_GROUP}, mine
    if (WORKFLOWS / DAILY).is_file():
        daily = load(DAILY)
        theirs = [b for b in concurrency_blocks(daily)]
        assert {b.group for b in theirs} == mine, f"{DAILY} groups {theirs} differ from {DEPLOY_APP}'s {mine}"
        for b in theirs:
            assert b.cancel == "false", f"{DAILY}: cancel-in-progress must be false: {b}"


def test_o4_check_preview_uses_its_own_preview_pr_group() -> None:
    wf = load(PREVIEW)
    blocks = concurrency_blocks(wf)
    assert blocks, f"{PREVIEW}: no concurrency: block"
    assert {b.group for b in blocks} == {PREVIEW_GROUP}, blocks
    for b in blocks:
        assert b.cancel == "true", b
    assert PRODUCTION_GROUP not in wf.text, f"{PREVIEW} must never join {PRODUCTION_GROUP}"


# --- O4-1b: previews always use a non-production branch name -------------------------------------


def test_o4_check_preview_never_passes_production() -> None:
    wf = load(PREVIEW)
    assert "--production" not in wf.text


def test_o4_check_preview_never_passes_branch_main() -> None:
    wf = load(PREVIEW)
    text = joined(wf.text)
    assert not re.search(r"--branch(\s+|=)[\"']?main\b", text), "--branch main in preview.yml"
    for words in deploy_commands(wf):
        assert arg(words, "--branch") != "main", words


def test_o4_check_preview_branch_comes_only_from_pipeline_preview() -> None:
    wf = load(PREVIEW)
    cmds = deploy_commands(wf)
    assert cmds, f"{PREVIEW}: no python -m pipeline.deploy command"
    text = joined(wf.text)
    for words in cmds:
        value = arg(words, "--branch")
        assert value is not None, f"no --branch: {words}"
        m = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", value)
        assert m, f"--branch must be a shell variable set from pipeline.preview, got {value!r}"
        var = re.escape(m.group(1))
        assigned = re.search(
            rf"\b{var}=\s*[\"']?\$\(\s*python -m pipeline\.preview branch --pr\s+[\"']?\$\{{?PR_NUMBER\}}?[\"']?\s*\)",
            text,
        )
        assert assigned, f"${m.group(1)} is not set from `python -m pipeline.preview branch --pr \"$PR_NUMBER\"`"


def test_o4_check_preview_never_uses_head_ref_or_title() -> None:
    wf = load(PREVIEW)
    for bad in ("head_ref", "pull_request.head.ref", "pull_request.title", "github.ref_name"):
        assert bad not in wf.text, f"{PREVIEW} reads {bad}, which the PR author picks"


def test_o4_check_preview_pr_number_only_through_env_or_group() -> None:
    wf = load(PREVIEW)
    ok = re.compile(
        r"^\s*(group|[A-Z_][A-Z0-9_]*):\s*[\"']?(preview-)?\$\{\{\s*github\.event\.pull_request\.number\s*\}\}[\"']?\s*$"
    )
    hits = [ln for ln in wf.lines if "github.event.pull_request.number" in ln]
    assert any(re.match(r"^\s*PR_NUMBER:", ln) for ln in hits), "PR_NUMBER is not set from the PR number in env:"
    for ln in hits:
        assert ok.match(ln), f"PR number interpolated outside env:/group: {ln.strip()}"


def test_o4_check_preview_has_no_pull_request_target() -> None:
    wf = load(PREVIEW)
    assert "pull_request_target" not in wf.text
    on = wf.top_block(r"[\"']?on[\"']?")
    assert on is not None, f"{PREVIEW}: no on:"
    assert re.search(r"\bpull_request\b", " ".join(on)), on
    assert "app/**" in " ".join(on), on


def test_o4_check_preview_same_repo_condition_on_every_job() -> None:
    wf = load(PREVIEW)
    jobs = wf.jobs()
    assert {"build", "deploy", "comment"} <= set(jobs), sorted(jobs)
    for name, job in jobs.items():
        cond = job_key(job, "if")
        assert cond is not None, f"job {name} has no if:"
        assert SAME_REPO in norm(cond), f"job {name}: if: {cond!r} lacks the same-repo condition"


def test_o4_check_preview_deploy_job_checks_out_base_sha() -> None:
    wf = load(PREVIEW)
    job = wf.jobs()["deploy"]
    checkouts = [s for s in steps(job) if any(re.search(r"uses:\s*actions/checkout@", ln) for ln in s)]
    assert checkouts, "the deploy job has no checkout step"
    for s in checkouts:
        text = " ".join(ln.strip() for ln in s)
        assert re.search(r"ref:\s*[\"']?\$\{\{\s*github\.event\.pull_request\.base\.sha\s*\}\}", text), (
            f"deploy job checkout is not at the base SHA: {text}"
        )


def test_o4_check_preview_build_job_has_no_secrets() -> None:
    wf = load(PREVIEW)
    job = "\n".join(wf.jobs()["build"])
    assert "secrets" not in job, "the build job runs the PR's code and must see no secrets"
    assert "CLOUDFLARE" not in job


def test_o4_check_preview_comment_job_has_no_cloudflare_secrets() -> None:
    wf = load(PREVIEW)
    job = "\n".join(wf.jobs()["comment"])
    assert "CLOUDFLARE" not in job


def check_secrets_only_on_deploy_step(wf: Workflow, allow_github_token_in: set[str]) -> None:
    assert not re.search(r"secrets\s*\[|toJSON\(\s*secrets\s*\)|secrets:\s*inherit", wf.text)
    # Not at workflow level: every secrets. reference must be inside a job.
    jobs = wf.jobs()
    in_jobs = sum("\n".join(j).count("secrets.") for j in jobs.values())
    assert wf.text.count("secrets.") == in_jobs, f"{wf.name}: secrets referenced outside a job"
    cloudflare_steps: list[str] = []
    for name, job in jobs.items():
        own = "\n".join(job_own_lines(job))
        assert "secrets." not in own, f"{wf.name}: job {name} sets secrets at job level"
        for step in steps(job):
            text = "\n".join(step)
            if "secrets." not in text:
                continue
            env = "\n".join(step_env_lines(step))
            assert text.count("secrets.") == env.count("secrets."), (
                f"{wf.name}: job {name} uses secrets outside a step's env: {text}"
            )
            names = set(re.findall(r"secrets\.([A-Za-z0-9_]+)", text))
            if names & set(CLOUDFLARE_SECRETS):
                cloudflare_steps.append(text)
                assert names == set(CLOUDFLARE_SECRETS), f"{wf.name}: deploy step secrets {names}"
            else:
                assert names == {"GITHUB_TOKEN"} and name in allow_github_token_in, (
                    f"{wf.name}: job {name} uses secrets {names}"
                )
    assert len(cloudflare_steps) == 1, f"{wf.name}: Cloudflare secrets on {len(cloudflare_steps)} steps, want 1"
    assert "python -m pipeline.deploy" in joined(cloudflare_steps[0]), "the secrets step is not the deploy step"
    for key in CLOUDFLARE_SECRETS:
        assert re.search(rf"\b{key}:\s*[\"']?\$\{{\{{\s*secrets\.{key}\s*\}}\}}", cloudflare_steps[0]), key


def test_o4_check_preview_secrets_only_on_the_deploy_step() -> None:
    wf = load(PREVIEW)
    check_secrets_only_on_deploy_step(wf, allow_github_token_in={"comment"})
    deploy_job = "\n".join(wf.jobs()["deploy"])
    assert "python -m pipeline.deploy" in joined(deploy_job)


def test_o4_check_deploy_app_secrets_only_on_the_deploy_step() -> None:
    check_secrets_only_on_deploy_step(load(DEPLOY_APP), allow_github_token_in=set())


@pytest.mark.parametrize("name", [DEPLOY_APP, PREVIEW])
def test_o4_check_no_anthropic_key_anywhere(name: str) -> None:
    text = raw(name)
    assert "ANTHROPIC" not in text.upper(), f"{name} names an Anthropic key (comments included)"


@pytest.mark.parametrize("name", [DEPLOY_APP, PREVIEW])
def test_o4_check_no_environment(name: str) -> None:
    wf = load(name)
    for job_name, job in wf.jobs().items():
        assert job_key(job, "environment") is None, f"{name}: job {job_name} uses an environment"


@pytest.mark.parametrize("name", [DEPLOY_APP, PREVIEW])
def test_o4_check_pages_project_from_vars(name: str) -> None:
    wf = load(name)
    assert re.search(r"\$\{\{\s*vars\.PAGES_PROJECT\s*\}\}", wf.text), f"{name} does not use vars.PAGES_PROJECT"
    assert "PAGES_PROJECT is not set" in wf.text, f"{name} lacks the 'PAGES_PROJECT is not set' failure"
    cmds = deploy_commands(wf)
    assert cmds, f"{name}: no python -m pipeline.deploy command"
    for words in cmds:
        value = arg(words, "--project")
        assert value is not None and PAGES_PROJECT_VALUE.match(value), f"--project not from PAGES_PROJECT: {words}"


def test_o4_check_deploy_app_never_allows_no_editions() -> None:
    wf = load(DEPLOY_APP)
    assert "--allow-no-editions" not in wf.text
    assert "allow_no_editions" not in wf.text


def test_o4_check_deploy_app_deploys_production_main() -> None:
    wf = load(DEPLOY_APP)
    cmds = deploy_commands(wf)
    assert len(cmds) == 1, cmds
    words = cmds[0]
    assert arg(words, "--branch") == "main", words
    assert "--production" in words, words
    assert arg(words, "--editions") == "data/editions", words
    assert arg(words, "--app-dist") == "app/dist", words


def test_o4_check_deploy_app_runs_only_on_app_pushes_to_main() -> None:
    wf = load(DEPLOY_APP)
    on = wf.top_block(r"[\"']?on[\"']?")
    assert on is not None, f"{DEPLOY_APP}: no on:"
    on_text = " ".join(on)
    assert re.search(r"\bpush\b", on_text), on_text
    assert re.search(r"\bmain\b", on_text), on_text
    assert "app/**" in on_text, on_text
    for other in ("workflow_dispatch", "pull_request", "schedule", "workflow_run", "repository_dispatch"):
        assert other not in on_text, f"{DEPLOY_APP} must run only on push: found {other}"


@pytest.mark.parametrize("name", [DEPLOY_APP, PREVIEW])
def test_o4_check_top_level_token_is_read_only(name: str) -> None:
    wf = load(name)
    perms = wf.top_block("permissions")
    assert perms is not None, f"{name}: no top-level permissions:"
    text = " ".join(p.strip() for p in perms)
    assert re.search(r"contents:\s*read", text), text
    assert "write" not in text, f"{name}: top-level permissions grant write: {text}"


def test_o4_check_only_comment_job_may_write_pull_requests() -> None:
    for name in (DEPLOY_APP, PREVIEW):
        wf = load(name)
        for job_name, job in wf.jobs().items():
            perms = job_key(job, "permissions") or ""
            if job_name == "comment" and name == PREVIEW:
                assert re.search(r"pull-requests:\s*write", perms), perms
                continue
            assert "write" not in perms, f"{name}: job {job_name} has write permissions: {perms}"


# --- review follow-up: the base is main, PR code runs only on hosted runners, no cache -----------
#
# A same-repo PR may target another agent branch. The deploy job checks out `base.sha` and runs it
# with CLOUDFLARE_API_TOKEN, so the contract's "main's reviewed code" holds only if the base is
# main. Two guards: the trigger's `branches:` filter (which, for pull_request, matches the base
# ref), and the deploy job's own `if:`, next to the secret, so a later edit to the trigger can't
# silently reopen the hole.

BASE_IS_MAIN = (
    re.compile(r"github\.event\.pull_request\.base\.ref\s*==\s*'main'"),
    re.compile(r"'main'\s*==\s*github\.event\.pull_request\.base\.ref"),
)
HOSTED_RUNNER = "ubuntu-latest"


def sub_block(lines: list[str], key: str) -> list[str] | None:
    """The first `key:` line among `lines` (any indent) and its children, as [inline, *children]."""
    rx = re.compile(rf"^\s*[\"']?{re.escape(key)}[\"']?:\s*(.*)$")
    for i, line in enumerate(lines):
        m = rx.match(line)
        if m:
            return [m.group(1), *child_block(lines, i)]
    return None


def yaml_list(block: list[str]) -> list[str]:
    """A flow list (`[a, "b"]`), a scalar, or a block list (`- a`), as plain strings."""
    inline = block[0].strip()
    if inline:
        if inline.startswith("[") and inline.endswith("]"):
            items = [s.strip() for s in inline[1:-1].split(",") if s.strip()]
        else:
            items = [inline]
    else:
        items = [ln.strip()[2:].strip() for ln in block[1:] if ln.strip().startswith("- ")]
    return [norm(s) for s in items]


def test_o4_check_preview_pull_request_trigger_is_limited_to_main() -> None:
    wf = load(PREVIEW)
    on = wf.top_block(r"[\"']?on[\"']?")
    assert on is not None, f"{PREVIEW}: no on:"
    on_lines = ["  " + on[0], *on[1:]]
    pr = sub_block(on_lines, "pull_request")
    assert pr is not None and not pr[0].strip(), (
        f"{PREVIEW}: pull_request must be a block with branches: [main], not {on[0]!r}"
    )
    pr_lines = pr[1:]
    assert sub_block(pr_lines, "branches-ignore") is None, f"{PREVIEW}: use branches: [main], not branches-ignore"
    branches = sub_block(pr_lines, "branches")
    assert branches is not None, (
        f"{PREVIEW}: the pull_request trigger has no branches: filter, so a PR based on an agent "
        "branch runs that branch's unreviewed code with the Cloudflare token"
    )
    assert yaml_list(branches) == ["main"], f"{PREVIEW}: pull_request branches must be exactly [main]: {branches}"


def test_o4_check_preview_deploy_job_requires_base_ref_main() -> None:
    wf = load(PREVIEW)
    cond = job_key(wf.jobs()["deploy"], "if")
    assert cond is not None, "the deploy job has no if:"
    c = norm(cond)
    assert any(rx.search(c) for rx in BASE_IS_MAIN), (
        f"deploy job if: {cond!r} must also require github.event.pull_request.base.ref == 'main'"
    )
    assert SAME_REPO in c, f"deploy job if: {cond!r} lost the same-repo condition"
    assert "||" not in c, f"deploy job if: {cond!r}: every condition must be required (no ||)"


def job_checks_out_only_base(job: list[str]) -> bool:
    """True if the job checks nothing out, or every checkout is pinned to the PR's base SHA."""
    for s in steps(job):
        if not any(re.search(r"uses:\s*actions/checkout@", ln) for ln in s):
            continue
        text = " ".join(ln.strip() for ln in s)
        if not re.search(r"ref:\s*[\"']?\$\{\{\s*github\.event\.pull_request\.base\.sha\s*\}\}", text):
            return False
    return True


def test_o4_check_preview_build_job_runs_on_hosted_runner() -> None:
    wf = load(PREVIEW)
    runs_on = job_key(wf.jobs()["build"], "runs-on")
    assert runs_on is not None, "the build job has no runs-on:"
    assert norm(runs_on) == HOSTED_RUNNER, (
        f"the build job runs the PR's code, so it must run on {HOSTED_RUNNER}, never vars.NEWS_RUNNER "
        f"(a self-hosted runner would run untrusted code): runs-on: {runs_on!r}"
    )


def test_o4_check_preview_every_job_running_pr_code_is_on_hosted_runner() -> None:
    wf = load(PREVIEW)
    for name, job in wf.jobs().items():
        if job_checks_out_only_base(job):
            continue
        runs_on = job_key(job, "runs-on") or ""
        assert norm(runs_on) == HOSTED_RUNNER, (
            f"job {name} checks out PR code, so it must run on {HOSTED_RUNNER}: runs-on: {runs_on!r}"
        )
        assert "NEWS_RUNNER" not in runs_on and "self-hosted" not in runs_on, runs_on


def test_o4_check_preview_secret_job_has_no_cache() -> None:
    wf = load(PREVIEW)
    secret_jobs = {n: j for n, j in wf.jobs().items() if any("CLOUDFLARE" in ln for ln in j)}
    assert "deploy" in secret_jobs, sorted(secret_jobs)
    for name, job in secret_jobs.items():
        for s in steps(job):
            text = "\n".join(s)
            assert not re.search(r"uses:\s*actions/cache(/\w+)?@", text), (
                f"job {name} holds the Cloudflare secrets and must not restore a cache: {s[0].strip()}"
            )
            if re.search(r"uses:\s*actions/setup-(python|node)@", text):
                bad = [ln.strip() for ln in s if re.match(r"^\s*cache(-dependency-path)?:", ln)]
                assert not bad, (
                    f"job {name} holds the Cloudflare secrets; its {s[0].strip()} must have no cache: "
                    f"(a PR-scoped cache can be poisoned by the PR's own code): {bad}"
                )


# --- review follow-up 2: deploy-app builds in one job and deploys in another --------------------
#
# `npm ci` and `npm run build` run the app's dependency tree's install scripts and build plugins.
# In the same job as the deploy step, a compromised dependency could append to $GITHUB_ENV or
# $GITHUB_PATH, or plant a package under ~/.npm/_npx (pipeline.deploy runs `npx --yes wrangler@...`),
# and so run code in the later step that holds CLOUDFLARE_API_TOKEN. Each job gets a fresh hosted
# runner, so the fix is two jobs: `build` (no secrets) uploads `app/dist/` as an artifact; `deploy`
# (`needs: build`) downloads it and runs no npm command, and only its deploy step holds the secrets.
# The deploy job must not restore a cache either: the build job's npm could poison a saved ~/.npm.
#
# The production group moves to the workflow level, so the whole run (build and deploy) holds
# `pages-production`. With the group on the deploy job alone, an older push whose build is slow
# could deploy after a newer one and put stale app code live. The same group must not also be
# set on a job: a job waiting on a group its own run holds never starts.

NPM_TOOL = re.compile(r"(?<![\w./-])(npm|npx|yarn|pnpm)(?![\w-])")
NPM_COMMAND = re.compile(r"(?<![\w./-])(npm|yarn|pnpm)\s+(ci|install|i|add|run|run-script|exec|rebuild|test|start)\b")


def job_text(job: list[str]) -> str:
    return joined("\n".join(job))


def runs_npm(job: list[str]) -> bool:
    return bool(NPM_TOOL.search(job_text(job)))


def step_uses(step: list[str], action: str) -> bool:
    return any(re.search(rf"uses:\s*{re.escape(action)}@", ln) for ln in step)


def step_with(step: list[str], key: str) -> str | None:
    """The value of `key` under the step's `with:` block."""
    first = step[0]
    key_indent = indent(first) + 2
    as_lines = [" " * key_indent + first.strip()[2:], *step[1:]]
    for i, line in enumerate(as_lines):
        if re.match(rf"^ {{{key_indent}}}with:\s*$", line):
            for ln in child_block(as_lines, i):
                m = re.match(rf"^\s*{re.escape(key)}:\s*(.+)$", ln)
                if m:
                    return norm(m.group(1))
    return None


def dist_path(value: str | None) -> str | None:
    return None if value is None else value.rstrip("/")


def deploy_app_jobs() -> dict[str, list[str]]:
    jobs = load(DEPLOY_APP).jobs()
    assert {"build", "deploy"} <= set(jobs), (
        f"{DEPLOY_APP}: want a `build` job (npm, no secrets) and a separate `deploy` job, got {sorted(jobs)}"
    )
    return jobs


def test_o4_check_deploy_app_has_separate_build_and_deploy_jobs() -> None:
    deploy_app_jobs()


def test_o4_check_deploy_app_build_job_has_no_secrets() -> None:
    build = "\n".join(deploy_app_jobs()["build"])
    assert "secrets" not in build, f"{DEPLOY_APP}: the build job runs npm and must see no secrets"
    assert "CLOUDFLARE" not in build, f"{DEPLOY_APP}: the build job names a Cloudflare secret"


def test_o4_check_deploy_app_build_job_runs_npm_ci_and_build() -> None:
    text = job_text(deploy_app_jobs()["build"])
    assert re.search(r"\bnpm ci\b", text), f"{DEPLOY_APP}: the build job does not run npm ci"
    assert re.search(r"\bnpm run build\b", text), f"{DEPLOY_APP}: the build job does not run npm run build"


def test_o4_check_deploy_app_build_job_uploads_dist_artifact() -> None:
    build = deploy_app_jobs()["build"]
    uploads = [s for s in steps(build) if step_uses(s, "actions/upload-artifact")]
    assert len(uploads) == 1, f"{DEPLOY_APP}: the build job must upload app/dist once, found {len(uploads)} uploads"
    assert dist_path(step_with(uploads[0], "path")) == "app/dist", (
        f"{DEPLOY_APP}: the upload's path must be app/dist: {step_with(uploads[0], 'path')!r}"
    )
    assert step_with(uploads[0], "name"), f"{DEPLOY_APP}: the dist artifact has no name:"


def test_o4_check_deploy_app_build_job_checks_pages_project_before_npm() -> None:
    build = steps(deploy_app_jobs()["build"])
    check = [i for i, s in enumerate(build) if "PAGES_PROJECT is not set" in "\n".join(s)]
    npm = [i for i, s in enumerate(build) if NPM_TOOL.search(joined("\n".join(s)))]
    assert check, f"{DEPLOY_APP}: the build job must fail with 'PAGES_PROJECT is not set' before any build"
    assert npm, f"{DEPLOY_APP}: the build job runs no npm"
    assert check[0] < npm[0], f"{DEPLOY_APP}: the PAGES_PROJECT check must come before npm runs"


def test_o4_check_deploy_app_deploy_job_needs_build() -> None:
    needs = job_key(deploy_app_jobs()["deploy"], "needs")
    assert needs is not None, f"{DEPLOY_APP}: the deploy job has no needs:"
    items = re.findall(r"[A-Za-z0-9_-]+", needs)  # `build`, `[build]` or a block list
    assert "build" in items, f"{DEPLOY_APP}: the deploy job must need build: {needs!r}"


def test_o4_check_deploy_app_deploy_job_downloads_the_build_artifact() -> None:
    jobs = deploy_app_jobs()
    uploads = [s for s in steps(jobs["build"]) if step_uses(s, "actions/upload-artifact")]
    downloads = [s for s in steps(jobs["deploy"]) if step_uses(s, "actions/download-artifact")]
    assert len(downloads) == 1, f"{DEPLOY_APP}: the deploy job must download the dist artifact once: {len(downloads)}"
    assert uploads, f"{DEPLOY_APP}: the build job uploads no artifact"
    assert step_with(downloads[0], "name") == step_with(uploads[0], "name"), (
        f"{DEPLOY_APP}: download name {step_with(downloads[0], 'name')!r} "
        f"differs from upload name {step_with(uploads[0], 'name')!r}"
    )
    cmds = deploy_commands(Workflow(DEPLOY_APP, "", job_text(jobs["deploy"]), []))
    assert len(cmds) == 1, f"{DEPLOY_APP}: the deploy job must run python -m pipeline.deploy once: {cmds}"
    assert dist_path(step_with(downloads[0], "path")) == dist_path(arg(cmds[0], "--app-dist")), (
        f"{DEPLOY_APP}: the artifact is downloaded to {step_with(downloads[0], 'path')!r} but deployed from "
        f"{arg(cmds[0], '--app-dist')!r}"
    )


def test_o4_check_deploy_app_deploy_job_runs_no_npm() -> None:
    text = job_text(deploy_app_jobs()["deploy"])
    bad = NPM_COMMAND.search(text)
    assert not bad, f"{DEPLOY_APP}: the deploy job holds the Cloudflare token and must not run {bad.group(0)!r}"
    assert not runs_npm(deploy_app_jobs()["deploy"]), (
        f"{DEPLOY_APP}: the deploy job names npm/npx/yarn/pnpm (wrangler runs only inside pipeline.deploy)"
    )


def test_o4_check_deploy_app_cloudflare_secrets_only_on_deploy_jobs_deploy_step() -> None:
    wf = load(DEPLOY_APP)
    jobs = deploy_app_jobs()
    for name, job in jobs.items():
        if name == "deploy":
            continue
        assert "CLOUDFLARE" not in "\n".join(job), f"{DEPLOY_APP}: job {name} names a Cloudflare secret"
    holders = [s for s in steps(jobs["deploy"]) if "CLOUDFLARE" in "\n".join(s)]
    assert len(holders) == 1, f"{DEPLOY_APP}: Cloudflare secrets on {len(holders)} deploy-job steps, want 1"
    assert "python -m pipeline.deploy" in joined("\n".join(holders[0])), "the secrets step is not the deploy step"
    in_jobs = sum("\n".join(j).count("CLOUDFLARE") for j in jobs.values())
    assert wf.text.count("CLOUDFLARE") == in_jobs, f"{DEPLOY_APP}: Cloudflare named outside a job"


@pytest.mark.parametrize("name", [DEPLOY_APP, PREVIEW])
def test_o4_check_no_job_that_runs_npm_holds_a_cloudflare_secret(name: str) -> None:
    wf = load(name)
    for job_name, job in wf.jobs().items():
        if not runs_npm(job):
            continue
        text = "\n".join(job)
        assert "CLOUDFLARE" not in text, (
            f"{name}: job {job_name} runs npm and also holds a Cloudflare secret; an npm dependency "
            "could capture the token through $GITHUB_ENV, $GITHUB_PATH or ~/.npm"
        )


def test_o4_check_deploy_app_cloudflare_job_restores_no_npm_cache() -> None:
    # The build job's npm could write a poisoned ~/.npm; pipeline.deploy's `npx --yes wrangler@...`
    # would then run it beside the token. preview.yml's secret job is held to no cache at all (above);
    # here a hash-checked pip cache is allowed, but no npm cache and no actions/cache.
    wf = load(DEPLOY_APP)
    secret_jobs = {n: j for n, j in wf.jobs().items() if any("CLOUDFLARE" in ln for ln in j)}
    assert secret_jobs, f"{DEPLOY_APP}: no job holds the Cloudflare secrets"
    for job_name, job in secret_jobs.items():
        for s in steps(job):
            text = "\n".join(s)
            assert not re.search(r"uses:\s*actions/cache(/\w+)?@", text), (
                f"{DEPLOY_APP}: job {job_name} holds the Cloudflare secrets and must not restore actions/cache"
            )
            assert not step_uses(s, "actions/setup-node") or step_with(s, "cache") is None, (
                f"{DEPLOY_APP}: job {job_name} holds the Cloudflare secrets; setup-node must have no cache:"
            )
            bad = [ln.strip() for ln in s if re.match(r"^\s*cache:\s*[\"']?(npm|yarn|pnpm)\b", ln)]
            bad += [ln.strip() for ln in s if re.match(r"^\s*cache-dependency-path:.*(package|yarn|pnpm)", ln)]
            assert not bad, f"{DEPLOY_APP}: job {job_name} holds the Cloudflare secrets and restores npm cache: {bad}"


def test_o4_check_deploy_app_concurrency_is_at_workflow_level_only() -> None:
    wf = load(DEPLOY_APP)
    top = wf.top_block("concurrency")
    assert top is not None, (
        f"{DEPLOY_APP}: the {PRODUCTION_GROUP} group must be at the workflow level, so build and deploy "
        "of one push hold it together and an older push can't deploy after a newer one"
    )
    assert len(concurrency_blocks(wf)) == 1, (
        f"{DEPLOY_APP}: concurrency must be set once, at the workflow level (a job in the same group as its "
        f"own run waits forever): {concurrency_blocks(wf)}"
    )


# --- O1b live finding: the branch alias comes from the deployment URL's host ---------------------
#
# Cloudflare gives a Pages project a subdomain that may differ from its name (`newspaper` got
# `newspaper-6e7.pages.dev`, the name being taken). PR 108's comment said
# https://pr-108.newspaper.pages.dev while the deployment was https://78631fab.newspaper-6e7.pages.dev.
# The alias must be the deployment URL with its first host label replaced by the branch, never
# built from PAGES_PROJECT.

LIVE_URL = "https://78631fab.newspaper-6e7.pages.dev"
LIVE_BRANCH = "pr-108"
LIVE_PROJECT = "newspaper"
LIVE_ALIAS = "https://pr-108.newspaper-6e7.pages.dev"


def preview_comment_step() -> list[str]:
    """The comment job's step that posts the link, read from the raw file (shell kept intact)."""
    text = raw(PREVIEW)
    wf = Workflow(PREVIEW, text, text, text.splitlines())
    job = wf.jobs().get("comment")
    assert job is not None, f"{PREVIEW}: no comment job"
    hits = [s for s in steps(job) if any("Branch alias" in ln for ln in s)]
    assert len(hits) == 1, f"{PREVIEW}: want one comment step naming the branch alias, found {len(hits)}"
    return hits[0]


def step_run_script(step: list[str]) -> str:
    first = step[0]
    key_indent = indent(first) + 2
    as_lines = [" " * key_indent + first.strip()[2:], *step[1:]]
    for i, line in enumerate(as_lines):
        if re.match(rf"^ {{{key_indent}}}run:\s*[|>]-?\s*$", line):
            block = child_block(as_lines, i)
            body = [ln for ln in block if ln.strip()]
            base = min(indent(ln) for ln in body) if body else 0
            return "\n".join(ln[base:] for ln in block)
    pytest.fail(f"{PREVIEW}: the comment step has no `run: |` block")


def test_o1b_preview_alias_is_not_built_from_pages_project() -> None:
    script = step_run_script(preview_comment_step())
    assert not re.search(r"\$\{?PAGES_PROJECT\}?\.pages\.dev", script), (
        "the branch alias is built from PAGES_PROJECT; Cloudflare may give the project a different "
        "subdomain (newspaper -> newspaper-6e7.pages.dev), so derive it from $URL's host"
    )


def test_o1b_preview_alias_replaces_first_label_of_deployment_url(tmp_path: Path) -> None:
    script = step_run_script(preview_comment_step())
    lines = script.splitlines()
    # Run the step up to its first `gh` call: that part builds the body and writes the summary.
    cut = next((i for i, ln in enumerate(lines) if re.search(r"(?<![\w-])gh\s", ln)), len(lines))
    prefix = "\n".join(lines[:cut])
    assert "GITHUB_STEP_SUMMARY" in prefix, "the comment step no longer writes the body to the summary first"
    summary = tmp_path / "summary.md"
    env = {
        "PATH": "/usr/bin:/bin",
        "URL": LIVE_URL,
        "BRANCH": LIVE_BRANCH,
        "PAGES_PROJECT": LIVE_PROJECT,
        "HEAD_SHA": "0" * 40,
        "PR_NUMBER": "108",
        "REPO": "owner/newspaper",
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    done = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", prefix],
        env=env, capture_output=True, text=True, timeout=30, cwd=tmp_path,
    )
    assert done.returncode == 0, f"the comment step's shell failed: {done.stderr}"
    body = summary.read_text(encoding="utf-8")
    assert f"- Deployment: {LIVE_URL}" in body, body
    assert f"- Branch alias: {LIVE_ALIAS}" in body, (
        f"with URL={LIVE_URL} BRANCH={LIVE_BRANCH} PAGES_PROJECT={LIVE_PROJECT}, the alias must be "
        f"{LIVE_ALIAS}; the comment body was:\n{body}"
    )
