"""Unit tests for the owner-label guard (issue H3, docs/gates.md G4).

Behavioural tests against the contract in ops/guard.py: `protected`,
`decide` and `escape`. Each test is named after the rule it checks.
"""
from __future__ import annotations

import pytest

from ops.guard import Decision, Event, decide, escape, protected

UNPROTECTED = ("docs/prd.md", "pipeline/run.py", "README.md")
CONTROL_CHARS = [chr(c) for c in range(0x20) if chr(c) not in "\n\r"] + ["\x7f"]


def _all_text(decision: Decision) -> str:
    return "\n".join(decision.messages)


def _is_workflow_command(line: str) -> bool:
    return line.lstrip().startswith("::")


# --------------------------------------------------------------------------
# protected()
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["pipeline/eval/bars.yaml"],
)
def test_protected_exact_file_entry_matches(path):
    assert protected([path]) == [path]


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/guard.yml",
        ".github/CODEOWNERS",
        "tests/acceptance/test_edition.py",
        "tests/acceptance/deep/nested/case.json",
        "pipeline/eval/heldout/labels.jsonl",
        "config/testset/labels.jsonl",
        "config/testset/other.txt",
        "ops/guard.py",
        "ops/guard_cli.py",
        "ops/__init__.py",
        "ops/anything",
        "ops/guard.py.bak",
        "ops/tests/test_guard.py",
    ],
)
def test_protected_folder_prefix_matches(path):
    assert protected([path]) == [path]


def test_protected_testset_labels_file_is_protected():
    assert protected(["config/testset/labels.jsonl"]) == ["config/testset/labels.jsonl"]


@pytest.mark.parametrize(
    "path",
    [
        "tests/acceptance_old/x",
        "tests/acceptancex/test.py",
        "config/testset2.txt",
        "config/testset2/labels.jsonl",
        "pipeline/eval/bars.yaml.bak",
        "pipeline/eval/bars.yml",
        "pipeline/eval/heldout_old/x.jsonl",
        "pipeline/eval/heldout",
        ".githubx",
        ".githubx/workflows/x.yml",
        "ops",
        "opsx/a",
        "opsx/guard.py",
        "x/ops/a",
        "x/.github/workflows/a.yml",
        "sub/ops/guard.py",
        "docs/prd.md",
    ],
)
def test_protected_near_miss_does_not_match(path):
    assert protected([path]) == []


def test_protected_returns_only_protected_paths_from_mixed_input():
    paths = ["docs/prd.md", "ops/guard.py", "README.md", ".github/workflows/ci.yml"]
    assert protected(paths) == [".github/workflows/ci.yml", "ops/guard.py"]


def test_protected_result_is_sorted():
    paths = ["tests/acceptance/b.py", "config/testset/labels.jsonl", ".github/a.yml", "ops/guard.py"]
    assert protected(paths) == sorted(paths)


def test_protected_result_has_no_duplicates():
    paths = ["ops/guard.py", "ops/guard.py", ".github/a.yml", ".github/a.yml"]
    assert protected(paths) == [".github/a.yml", "ops/guard.py"]


def test_protected_accepts_tuple_and_list_alike():
    paths = ["ops/guard.py", "docs/prd.md"]
    assert protected(tuple(paths)) == protected(list(paths)) == ["ops/guard.py"]


def test_protected_empty_input_gives_empty_list():
    assert protected([]) == []


def test_protected_rename_both_sides_counted():
    # A rename out of a protected folder lists both sides; the old side counts.
    paths = ["tests/acceptance/test_a.py", "tests/moved/test_a.py"]
    assert protected(paths) == ["tests/acceptance/test_a.py"]


# --------------------------------------------------------------------------
# decide(): no protected change
# --------------------------------------------------------------------------

ACTIONS = ["opened", "synchronize", "reopened", "labeled", "unlabeled", "edited"]
LABEL_CHECK_ACTIONS = ["opened", "synchronize", "reopened", "labeled", "edited"]


@pytest.mark.parametrize("labelled", [False, True])
@pytest.mark.parametrize("since", [None, (), UNPROTECTED])
@pytest.mark.parametrize("action", ACTIONS)
def test_decide_no_protected_change_passes_and_keeps_label(action, since, labelled):
    d = decide(Event(action=action, pr_changed=UNPROTECTED, labelled=labelled, since_label=since))
    assert (d.ok, d.remove_label) == (True, False)


def test_decide_no_protected_change_in_pr_passes_even_if_since_label_names_protected():
    # Rule order: no protected path in the pull request passes first (e.g. a
    # protected edit that was later reverted).
    d = decide(
        Event(action="synchronize", pr_changed=UNPROTECTED, labelled=True, since_label=("ops/guard.py",))
    )
    assert (d.ok, d.remove_label) == (True, False)


# --------------------------------------------------------------------------
# decide(): not into main
# --------------------------------------------------------------------------


@pytest.mark.parametrize("labelled,since", [(False, None), (True, None), (True, ("ops/guard.py",))])
@pytest.mark.parametrize("action", ACTIONS)
def test_decide_not_into_main_passes_even_with_protected_changes(action, labelled, since):
    d = decide(
        Event(
            action=action,
            pr_changed=("ops/guard.py", ".github/workflows/ci.yml"),
            labelled=labelled,
            since_label=since,
            into_main=False,
        )
    )
    assert (d.ok, d.remove_label) == (True, False)


def test_decide_into_main_defaults_to_true():
    d = decide(Event(action="opened", pr_changed=("ops/guard.py",), labelled=False))
    assert d.ok is False


# --------------------------------------------------------------------------
# decide(): protected change without the label
# --------------------------------------------------------------------------


@pytest.mark.parametrize("since", [None, (), ("ops/guard.py",)])
@pytest.mark.parametrize("action", ACTIONS)
def test_decide_protected_change_without_label_fails(action, since):
    d = decide(
        Event(action=action, pr_changed=("docs/prd.md", "ops/guard.py"), labelled=False, since_label=since)
    )
    assert d.ok is False


@pytest.mark.parametrize("since", [None, ("ops/guard.py",)])
@pytest.mark.parametrize("action", ACTIONS)
def test_decide_protected_change_without_label_does_not_remove_label(action, since):
    d = decide(Event(action=action, pr_changed=("ops/guard.py",), labelled=False, since_label=since))
    assert d.remove_label is False


def test_decide_protected_change_without_label_names_each_path():
    paths = (".github/workflows/ci.yml", "config/testset/labels.jsonl", "tests/acceptance/test_x.py")
    d = decide(Event(action="opened", pr_changed=paths + ("docs/prd.md",), labelled=False))
    text = _all_text(d)
    for p in paths:
        assert p in text


def test_decide_testset_labels_change_without_label_fails_and_names_file():
    d = decide(Event(action="opened", pr_changed=("config/testset/labels.jsonl",), labelled=False))
    assert d.ok is False
    assert "config/testset/labels.jsonl" in _all_text(d)


@pytest.mark.parametrize("path", ["ops/guard.py", "ops/guard_cli.py", "ops/__init__.py", "ops/anything"])
def test_decide_pr_touching_ops_without_label_fails(path):
    d = decide(Event(action="opened", pr_changed=(path,), labelled=False))
    assert d.ok is False
    assert path in _all_text(d)


@pytest.mark.parametrize("path", ["opsx/a", "x/ops/a"])
def test_decide_ops_near_miss_without_label_passes(path):
    d = decide(Event(action="opened", pr_changed=(path,), labelled=False))
    assert (d.ok, d.remove_label) == (True, False)


# --------------------------------------------------------------------------
# decide(): protected change with the label
# --------------------------------------------------------------------------


@pytest.mark.parametrize("action", ACTIONS)
def test_decide_labelled_nothing_since_label_passes_and_keeps_label(action):
    d = decide(
        Event(action=action, pr_changed=("ops/guard.py", "docs/prd.md"), labelled=True, since_label=())
    )
    assert (d.ok, d.remove_label) == (True, False)


@pytest.mark.parametrize("action", ACTIONS)
def test_decide_labelled_only_unprotected_since_label_passes_and_keeps_label(action):
    d = decide(
        Event(
            action=action,
            pr_changed=("ops/guard.py", "docs/prd.md"),
            labelled=True,
            since_label=("docs/prd.md", "pipeline/run.py"),
        )
    )
    assert (d.ok, d.remove_label) == (True, False)


@pytest.mark.parametrize("action", LABEL_CHECK_ACTIONS)
def test_decide_labelled_since_label_touching_protected_fails_and_removes_label(action):
    # Covers "push twice" (second push after labelling) and
    # "close, push, reopen" (reopened event with a changed head).
    d = decide(
        Event(
            action=action,
            pr_changed=("config/testset/labels.jsonl", "docs/prd.md"),
            labelled=True,
            since_label=("config/testset/labels.jsonl",),
        )
    )
    assert (d.ok, d.remove_label) == (False, True)


@pytest.mark.parametrize("action", LABEL_CHECK_ACTIONS)
def test_decide_labelled_since_label_touching_protected_names_file(action):
    d = decide(
        Event(
            action=action,
            pr_changed=("tests/acceptance/test_a.py", "docs/prd.md"),
            labelled=True,
            since_label=("tests/acceptance/test_a.py", "docs/prd.md"),
        )
    )
    assert "tests/acceptance/test_a.py" in _all_text(d)


def test_decide_push_twice_second_push_to_ops_removes_label():
    # Label given on commit A (touching ops/guard.py); a later push edits
    # ops/guard_cli.py. The label no longer covers the head.
    d = decide(
        Event(
            action="synchronize",
            pr_changed=("ops/guard.py", "ops/guard_cli.py"),
            labelled=True,
            since_label=("ops/guard_cli.py",),
        )
    )
    assert (d.ok, d.remove_label) == (False, True)
    assert "ops/guard_cli.py" in _all_text(d)


def test_decide_close_push_reopen_removes_label():
    d = decide(
        Event(
            action="reopened",
            pr_changed=(".github/workflows/ci.yml",),
            labelled=True,
            since_label=(".github/workflows/ci.yml",),
        )
    )
    assert (d.ok, d.remove_label) == (False, True)


@pytest.mark.parametrize("action", LABEL_CHECK_ACTIONS)
def test_decide_labelled_unknown_since_label_fails_and_removes_label(action):
    d = decide(Event(action=action, pr_changed=(".github/workflows/ci.yml",), labelled=True, since_label=None))
    assert (d.ok, d.remove_label) == (False, True)


def test_decide_labelled_since_label_defaults_to_unknown():
    d = decide(Event(action="opened", pr_changed=("ops/guard.py",), labelled=True))
    assert (d.ok, d.remove_label) == (False, True)


def test_decide_labelled_since_label_protected_near_miss_passes():
    d = decide(
        Event(
            action="synchronize",
            pr_changed=("ops/guard.py", "pipeline/eval/bars.yaml.bak", "opsx/a"),
            labelled=True,
            since_label=("pipeline/eval/bars.yaml.bak", "opsx/a", "x/ops/a"),
        )
    )
    assert (d.ok, d.remove_label) == (True, False)


# --------------------------------------------------------------------------
# decide(): messages are escaped
# --------------------------------------------------------------------------

EVIL_PATH = ".github/evil\n::error::pwned"


def test_decide_messages_contain_no_newline_from_untrusted_path():
    d = decide(Event(action="opened", pr_changed=(EVIL_PATH,), labelled=False))
    for m in d.messages:
        assert "\n" not in m and "\r" not in m


def test_decide_messages_never_start_a_workflow_command():
    d = decide(Event(action="opened", pr_changed=(EVIL_PATH,), labelled=False))
    for m in d.messages:
        for line in m.splitlines() or [m]:
            assert not _is_workflow_command(line)


def test_decide_messages_name_untrusted_path_only_in_escaped_form():
    d = decide(Event(action="opened", pr_changed=(EVIL_PATH,), labelled=False))
    text = _all_text(d)
    assert escape(EVIL_PATH) in text
    assert EVIL_PATH not in text


@pytest.mark.parametrize("action", LABEL_CHECK_ACTIONS)
def test_decide_since_label_messages_escape_untrusted_path(action):
    path = "tests/acceptance/x\r::warning::fake"
    d = decide(Event(action=action, pr_changed=(path,), labelled=True, since_label=(path,)))
    assert (d.ok, d.remove_label) == (False, True)
    text = _all_text(d)
    assert escape(path) in text and path not in text
    for m in d.messages:
        assert "\n" not in m and "\r" not in m
        assert not _is_workflow_command(m)


def test_decide_unknown_since_label_messages_are_single_safe_lines():
    d = decide(Event(action="synchronize", pr_changed=(EVIL_PATH,), labelled=True, since_label=None))
    for m in d.messages:
        assert "\n" not in m and "\r" not in m
        assert not _is_workflow_command(m)
    assert EVIL_PATH not in _all_text(d)


# --------------------------------------------------------------------------
# escape()
# --------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["docs/prd.md", "ops/guard.py", "Fix typo in README", "a-b_c.d/e f"])
def test_escape_leaves_ordinary_text_unchanged(text):
    assert escape(text) == text


@pytest.mark.parametrize(
    "text",
    ["::set-output name=x::y", "::warning::x", "::error file=a::boom", "  ::add-mask::secret"],
)
def test_escape_line_starting_with_double_colon_is_not_a_workflow_command(text):
    out = escape(text)
    for line in out.splitlines() or [out]:
        assert not _is_workflow_command(line)


@pytest.mark.parametrize("text", ["a\nb", "a\n::error::x", "\n"])
def test_escape_removes_newline(text):
    assert "\n" not in escape(text)


@pytest.mark.parametrize("text", ["a\rb", "a\r::error::x", "a\r\nb"])
def test_escape_removes_carriage_return(text):
    assert "\r" not in escape(text)


@pytest.mark.parametrize("text", ["a\n::error::x", "a\r::error::x", "a\r\n::warning::x"])
def test_escape_newline_cannot_start_new_log_line_with_command(text):
    out = escape(text)
    assert len(out.splitlines()) <= 1
    assert not _is_workflow_command(out)


@pytest.mark.parametrize("ch", CONTROL_CHARS, ids=[f"0x{ord(c):02x}" for c in CONTROL_CHARS])
def test_escape_removes_other_control_characters(ch):
    out = escape(f"a{ch}b")
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in out)


@pytest.mark.parametrize("text", ["\x00::warning::x", "\t::error::x", "\x1b::set-output name=a::b"])
def test_escape_control_char_before_double_colon_cannot_form_command(text):
    out = escape(text)
    assert not _is_workflow_command(out)
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in out)


@pytest.mark.parametrize("text", ["::warning::x", "a\n::error::x", "docs/prd.md"])
def test_escape_is_idempotent_on_safety(text):
    # Escaping twice is still safe: no control characters, no command line.
    out = escape(escape(text))
    assert not _is_workflow_command(out)
    assert "\n" not in out and "\r" not in out
