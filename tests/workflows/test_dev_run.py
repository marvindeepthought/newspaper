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
    assert re.search(r"^\s*timeout-minutes:\s*45\s*$", code(), re.M)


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
