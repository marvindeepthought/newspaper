"""E2 unit tests: the leak guard (pipeline/eval/leak.py).

Issue E2 criterion: "a test fails if any held-out id appears in a prompt or fixture". These tests
pin the guard's rules (id, URL, title, JSON-escaped title, unreadable files, skipped paths) on a
synthetic repo in tmp_path. Every held-out row here is made up; nothing is copied from
config/testset/labels.jsonl.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.eval.leak import (
    EXCLUDED,
    EXCLUDED_DIR_NAMES,
    SCAN_ROOTS,
    Leak,
    files_to_scan,
    find_leaks,
    normalise_title,
    scan_text,
)
from pipeline.eval.split import LabelRow

TITLE = "Acme\u2019s synthetic widget launch stalls in Testland"
ROW = LabelRow(
    id="a1b2c3d4e5f6",
    title=TITLE,
    source="Example Wire",
    topic="tech",
    batch="b0-2000-01-01",
    url="https://example.test/news/acme-widget-launch",
    label="in",
)
OTHER = LabelRow(
    id="0f9e8d7c6b5a",
    title="Zephyr county opens its first synthetic observatory",
    source="Example Wire",
    topic="science",
    batch="b0-2000-01-01",
    url="https://example.test/science/zephyr-observatory",
    label="out",
)
HELDOUT = [ROW, OTHER]
STORY_ID = ROW.id + "0718"  # the 16-hex pipeline id starts with the 12-hex label id

PROMPT = Path("pipeline/prompts/score_v1.md")
FIXTURE_JSON = Path("pipeline/tests/fixtures/recorded/score.json")


def _kinds(leaks: list[Leak]) -> set[tuple[str, str]]:
    return {(leak.kind, leak.label_id) for leak in leaks}


# --- normalise_title ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Acme\u2019s Widget\u2014Launch", "acme s widget launch"),
        ("acme's   widget -- launch!", "acme s widget launch"),
        ("  \u201cQuoted\u201d  title_with_underscores  ", "quoted title with underscores"),
        ("Stra\u00dfe 42 Opens", "strasse 42 opens"),
        ("\ufb01nal \uff21\uff22\uff23 round", "final abc round"),
        ("Caf\u00e9 r\u00e9opens", "caf\u00e9 r\u00e9opens"),
        ("Cafe\u0301 reopens", "caf\u00e9 reopens"),
    ],
    ids=["typographic", "ascii-punct", "quotes-underscore", "casefold", "nfkc", "accents", "combining"],
)
def test_title_normalise(raw: str, expected: str) -> None:
    assert normalise_title(raw) == expected


def test_title_normalise_typographic_and_ascii_forms_agree() -> None:
    assert normalise_title(TITLE) == normalise_title("acme's  SYNTHETIC widget-launch stalls in testland.")


# --- id -------------------------------------------------------------------------------------


def test_leak_id_in_prompt_text_reports_line() -> None:
    text = "Score these stories.\n\nExample:\nid: " + ROW.id + "\n"
    assert scan_text(PROMPT, text, HELDOUT) == [Leak(PROMPT, 4, "id", ROW.id)]


def test_leak_id_is_case_insensitive() -> None:
    leaks = scan_text(PROMPT, "see " + ROW.id.upper() + " here\n", HELDOUT)
    assert _kinds(leaks) == {("id", ROW.id)}


@pytest.mark.parametrize("before", ["", " ", "-", "/", "_", "\"", "story-", "x"])
def test_leak_id_counts_when_not_preceded_by_hex(before: str) -> None:
    leaks = scan_text(PROMPT, f"{before}{ROW.id}\n", HELDOUT)
    assert ("id", ROW.id) in _kinds(leaks)


def test_leak_id_prefix_of_16_hex_story_id_counts() -> None:
    leaks = scan_text(FIXTURE_JSON, json.dumps({"story_id": STORY_ID}) + "\n", HELDOUT)
    assert ("id", ROW.id) in _kinds(leaks)


@pytest.mark.parametrize("before", ["0", "9", "a", "F"])
def test_leak_id_preceded_by_hex_digit_does_not_count(before: str) -> None:
    assert scan_text(PROMPT, f"hash {before}{ROW.id}\n", HELDOUT) == []


def test_leak_id_in_file_name_reports_line_zero() -> None:
    path = Path(f"pipeline/tests/fixtures/recorded/summarise-{STORY_ID}.json")
    leaks = scan_text(path, "{}\n", HELDOUT)
    assert leaks == [Leak(path, 0, "id", ROW.id)]


def test_leak_clean_text_has_no_leaks() -> None:
    text = "A prompt about synthetic widgets in general.\nNo held-out story here.\n"
    assert scan_text(PROMPT, text, HELDOUT) == []


# --- url ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "https://example.test/news/acme-widget-launch",
        "HTTPS://EXAMPLE.TEST/news/acme-widget-launch",
        "https://example.test/news/acme-widget-launch/",
        "https://example.test/news/acme-widget-launch?utm_source=feed",
        "https://example.test/news/acme-widget-launch#comments",
        "https://Example.Test/news/acme-widget-launch/?a=1&b=2#x",
    ],
)
def test_leak_url_variants_of_canonical_url_count(written: str) -> None:
    leaks = scan_text(PROMPT, f"line one\nsource {written} end\n", HELDOUT)
    assert leaks == [Leak(PROMPT, 2, "url", ROW.id)]


def test_leak_url_http_scheme_counts_for_http_row() -> None:
    row = LabelRow("c0ffee000001", "A synthetic plain http story", "Ex", "tech", "b0", "http://example.test/p/1", "in")
    leaks = scan_text(PROMPT, "go to HTTP://example.test/p/1/ now\n", [row])
    assert _kinds(leaks) == {("url", row.id)}


@pytest.mark.parametrize(
    "wrapped",
    [
        '"{u}"',
        "'{u}'",
        "<{u}>",
        "[link]({u})",
        "[{u}]",
        '{{"url": "{u}"}}',
        "{u}\tnext",
    ],
    ids=["dquote", "squote", "angle", "markdown", "bracket", "json", "tab"],
)
def test_leak_url_ends_at_delimiters(wrapped: str) -> None:
    text = wrapped.format(u=ROW.url) + "\n"
    leaks = scan_text(Path("tests/notes.txt"), text, HELDOUT)
    assert ("url", ROW.id) in _kinds(leaks)


@pytest.mark.parametrize(
    "written",
    [
        "https://example.test/news/acme-widget-launch-2",
        "https://example.test/news/ACME-WIDGET-LAUNCH",
        "https://other.test/news/acme-widget-launch",
        "https://example.test/news",
    ],
    ids=["longer-path", "path-case", "other-host", "parent-path"],
)
def test_leak_url_different_canonical_url_does_not_count(written: str) -> None:
    assert scan_text(PROMPT, f"see {written}\n", HELDOUT) == []


# --- title ----------------------------------------------------------------------------------


def test_leak_title_verbatim_reports_line() -> None:
    text = "# Examples\n- " + TITLE + "\n"
    assert scan_text(PROMPT, text, HELDOUT) == [Leak(PROMPT, 2, "title", ROW.id)]


@pytest.mark.parametrize(
    "written",
    [
        "ACME'S SYNTHETIC WIDGET LAUNCH STALLS IN TESTLAND",
        "acme\u2019s synthetic widget-launch stalls in testland!",
        "Headline: \u201cAcme's synthetic widget launch stalls in Testland\u201d, says wire",
        "acme_s synthetic widget launch stalls in testland",
    ],
    ids=["upper", "dash", "embedded", "underscore"],
)
def test_leak_title_after_normalising_counts(written: str) -> None:
    leaks = scan_text(Path("tests/acceptance/pipeline/data.py"), f"x = 1\nT = '{written}'\n", HELDOUT)
    assert ("title", ROW.id) in _kinds(leaks)


@pytest.mark.parametrize(
    "written",
    [
        "Acme's synthetic widget launch stalls",
        "synthetic widget launch stalls in Testland",
        "Acme's synthetic widget launch stalls in Testlandia",
        "MegaAcme's synthetic widget launch stalls in Testland",
    ],
    ids=["prefix", "suffix", "longer-last-word", "longer-first-word"],
)
def test_leak_title_partial_or_off_word_boundary_does_not_count(written: str) -> None:
    assert scan_text(PROMPT, written + "\n", HELDOUT) == []


@pytest.mark.parametrize("suffix", [".json", ".jsonl"])
def test_leak_title_json_escaped_counts_in_json_files(suffix: str) -> None:
    encoded = json.dumps({"title": TITLE}, ensure_ascii=True)
    assert "\\u2019" in encoded
    path = Path("pipeline/tests/fixtures/recorded/escaped" + suffix)
    leaks = scan_text(path, encoded + "\n", HELDOUT)
    assert ("title", ROW.id) in _kinds(leaks)


def test_leak_title_json_escaped_nested_string_value_counts() -> None:
    encoded = json.dumps({"reply": {"items": [{"n": 1}, {"text": "Stories: " + TITLE}]}}, ensure_ascii=True, indent=2)
    leaks = scan_text(FIXTURE_JSON, encoded + "\n", HELDOUT)
    assert ("title", ROW.id) in _kinds(leaks)


def test_leak_title_json_escaped_jsonl_any_line_counts() -> None:
    lines = [json.dumps({"n": i, "title": "clean synthetic line"}) for i in range(3)]
    lines.append(json.dumps({"n": 3, "title": TITLE}, ensure_ascii=True))
    leaks = scan_text(Path("tests/fixtures/rows.jsonl"), "\n".join(lines) + "\n", HELDOUT)
    assert ("title", ROW.id) in _kinds(leaks)


# --- results --------------------------------------------------------------------------------


def test_leak_results_sorted_and_carry_no_matched_text() -> None:
    text = "\n".join(
        [
            OTHER.title,
            f"{OTHER.url} {ROW.id}",
            f"{ROW.url} {OTHER.id}",
            TITLE,
        ]
    ) + "\n"
    leaks = scan_text(PROMPT, text, HELDOUT)
    assert leaks == sorted(leaks, key=lambda leak: (leak.line, leak.kind, leak.label_id))
    assert _kinds(leaks) == {
        ("title", OTHER.id), ("url", OTHER.id), ("id", ROW.id),
        ("url", ROW.id), ("id", OTHER.id), ("title", ROW.id),
    }
    assert [leak.line for leak in leaks] == [1, 2, 2, 3, 3, 4]
    assert all(leak.path == PROMPT for leak in leaks)
    shown = repr(leaks)
    for row in HELDOUT:
        assert row.title not in shown
        assert row.url not in shown


def test_leak_scan_text_reads_nothing_from_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    leaks = scan_text(Path("pipeline/prompts/missing.md"), ROW.id + "\n", HELDOUT)
    assert _kinds(leaks) == {("id", ROW.id)}


# --- the repo scan: find_leaks and files_to_scan --------------------------------------------


def _write(root: Path, rel: str, content: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def _rel(root: Path, paths: list[Path]) -> list[Path]:
    return [p.relative_to(root) if p.is_absolute() else p for p in paths]


def test_leak_scan_roots_and_exclusions_match_the_contract() -> None:
    # Pinned together with a behaviour so the test is red against the stub.
    assert set(SCAN_ROOTS) >= {Path("pipeline/prompts"), Path("pipeline/eval"), Path("pipeline/tests"), Path("tests")}
    assert set(EXCLUDED) >= {Path("pipeline/eval/heldout"), Path("config/testset")}
    assert {"node_modules", "__pycache__"} <= EXCLUDED_DIR_NAMES
    assert normalise_title("A") == "a"


def test_skipped_paths_files_to_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    keep = [
        "pipeline/prompts/score_v1.md",
        "pipeline/eval/judge_v1.md",
        "pipeline/tests/fixtures/recorded/a.json",
        "tests/acceptance/pipeline/test_x.py",
        "app/tests/fixtures/edition.json",
    ]
    skip = [
        "pipeline/eval/heldout/split.json",
        "config/testset/labels.jsonl",
        "pipeline/run.py",
        "app/src/main.ts",
        "docs/notes.md",
        "app/tests/node_modules/pkg/index.js",
        "tests/__pycache__/x.pyc",
        "pipeline/tests/.pytest_cache/v/cache",
        "pipeline/eval/.mypy_cache/x.json",
    ]
    for rel in keep + skip:
        _write(tmp_path, rel, "clean\n")
    found = _rel(tmp_path, files_to_scan(tmp_path))
    assert found == sorted(Path(k) for k in keep)


def test_skipped_paths_missing_root_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "tests/a.py", "clean\n")
    found = _rel(tmp_path, files_to_scan(tmp_path, roots=(Path("tests"), Path("pipeline/prompts"), Path("app/tests"))))
    assert found == [Path("tests/a.py")]


def test_skipped_paths_roots_argument_is_respected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "tests/a.py", ROW.id + "\n")
    _write(tmp_path, "pipeline/prompts/p.md", ROW.id + "\n")
    leaks = find_leaks(HELDOUT, repo_root=tmp_path, roots=(Path("pipeline/prompts"),))
    assert leaks == [Leak(Path("pipeline/prompts/p.md"), 1, "id", ROW.id)]


def test_leak_find_leaks_reports_each_kind_with_repo_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pipeline/prompts/score_v1.md", "Rules.\nExample: " + TITLE + "\n")
    _write(tmp_path, "pipeline/eval/judge_v1.md", "Grade it.\n\nSource: " + OTHER.url + "?ref=x\n")
    _write(tmp_path, "tests/acceptance/pipeline/test_x.py", "ID = '" + STORY_ID + "'\n")
    _write(tmp_path, "app/tests/fixtures/edition.json", json.dumps({"t": OTHER.title}) + "\n")
    _write(tmp_path, f"pipeline/tests/fixtures/recorded/summarise-{STORY_ID}.json", "{}\n")
    leaks = find_leaks(HELDOUT, repo_root=tmp_path)
    assert set(leaks) == {
        Leak(Path("pipeline/prompts/score_v1.md"), 2, "title", ROW.id),
        Leak(Path("pipeline/eval/judge_v1.md"), 3, "url", OTHER.id),
        Leak(Path("tests/acceptance/pipeline/test_x.py"), 1, "id", ROW.id),
        Leak(Path("app/tests/fixtures/edition.json"), 1, "title", OTHER.id),
        Leak(Path(f"pipeline/tests/fixtures/recorded/summarise-{STORY_ID}.json"), 0, "id", ROW.id),
    }


def test_leak_find_leaks_json_escaped_title_in_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pipeline/tests/fixtures/recorded/reply.json", json.dumps({"title": TITLE}, ensure_ascii=True))
    leaks = find_leaks(HELDOUT, repo_root=tmp_path)
    assert _kinds(leaks) == {("title", ROW.id)}
    assert {leak.path for leak in leaks} == {Path("pipeline/tests/fixtures/recorded/reply.json")}


def test_leak_find_leaks_clean_repo_is_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pipeline/prompts/score_v1.md", "Score each story in or out.\n")
    _write(tmp_path, "tests/acceptance/pipeline/test_x.py", "def test_x():\n    assert True\n")
    _write(tmp_path, "pipeline/tests/fixtures/recorded/r.json", json.dumps({"title": "an unrelated synthetic title"}))
    assert find_leaks(HELDOUT, repo_root=tmp_path) == []


def test_unreadable_non_utf8_file_is_reported_not_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pipeline/prompts/latin1.md", "caf\u00e9 ".encode("latin-1") + b"\xff\xfe\x80 text\n")
    leaks = find_leaks(HELDOUT, repo_root=tmp_path)
    assert leaks == [Leak(Path("pipeline/prompts/latin1.md"), 0, "unreadable", "")]


def test_skipped_paths_binary_file_with_nul_in_first_8k_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "app/tests/fixtures/icon.png", b"\x89PNG\x00\x00" + ROW.id.encode() + b"\xff\xfe")
    _write(tmp_path, "tests/blob.bin", b"x" * 8000 + b"\x00" + ROW.id.encode())
    assert find_leaks(HELDOUT, repo_root=tmp_path) == []


def test_leak_nul_only_after_first_8k_is_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "tests/late_nul.txt", b"a" * 9000 + b"\x00\n" + ROW.id.encode() + b"\n")
    leaks = find_leaks(HELDOUT, repo_root=tmp_path)
    assert _kinds(leaks) == {("id", ROW.id)}


def test_skipped_paths_excluded_folders_hold_ids_without_leaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, "pipeline/eval/heldout/split.json", json.dumps({"heldout_ids": [ROW.id, OTHER.id]}))
    _write(tmp_path, "config/testset/labels.jsonl", json.dumps({"id": ROW.id, "title": TITLE, "url": ROW.url}))
    _write(tmp_path, "app/tests/node_modules/pkg/data.json", json.dumps({"title": TITLE}))
    _write(tmp_path, "tests/__pycache__/m.txt", ROW.id + "\n")
    _write(tmp_path, "pipeline/tests/.pytest_cache/v/ids", ROW.id + "\n")
    _write(tmp_path, "pipeline/eval/.mypy_cache/x.json", json.dumps({"u": ROW.url}))
    _write(tmp_path, "pipeline/run.py", "# " + TITLE + " " + ROW.id + "\n")
    _write(tmp_path, "docs/notes.md", ROW.url + "\n")
    assert find_leaks(HELDOUT, repo_root=tmp_path) == []


def test_skipped_paths_symlinks_are_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside"
    _write(tmp_path, "outside/leaky.md", TITLE + " " + ROW.id + "\n")
    _write(tmp_path, "tests/ok.py", "clean\n")
    (tmp_path / "tests" / "linked").symlink_to(outside, target_is_directory=True)
    leaks = find_leaks(HELDOUT, repo_root=tmp_path)
    assert leaks == []
