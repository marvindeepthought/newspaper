"""Synthetic inputs for the E1a scoring-eval tests (not a test module).

Everything here is made up: hosts end in `.test`, titles are invented, and ids are computed at
test time from those invented URLs, so no real label, id, URL or title is ever written into
pipeline/tests (the leak guard, pipeline/eval/leak.py, scans this folder). Recorded replies are
written into each test's tmp folder in the "Recorded replies" format (pipeline/README.md); no
model is called.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline.eval.split import LabelRow
from pipeline.ids import story_id
from pipeline.models import Score

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "eval"
BARS_FIXTURE = FIXTURES / "bars_approved.yaml"

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 11, 7, 0, tzinfo=IST)  # fixed clock; 01:30 UTC
NOW_ARG = "2026-12-11T07:00:00+05:30"
NOW_STAMP = "20261211T0130Z"
MODEL = "claude-haiku-5-5"
PROMPT = "score_v1"

HOST = "news.synthetic.test"
OTHER_HOST = "elsewhere.synthetic.test"  # not in the synthetic feed list
SOURCE = "Synthetic Wire"
FEED_URL = f"https://{HOST}/feed.rss"

BLURB_MARK = "zephyrblurbmark"  # appears only in page meta descriptions (the blurbs)
RAW_MARK = "obsidianrawbodymark"  # appears only in raw page HTML bodies, never in a blurb
REASON_MARK = "synthetic reason"

USAGE = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0,
         "cache_creation_input_tokens": 0}

APPROVED_BARS: dict[str, dict[str, int]] = {
    # agreement 80 and the keep-all margin (Kirushanth's card, 18 Dec, "Filter low, rank for the 20")
    "scoring": {"agreement_min_pct": 80, "must_include_min_pct": 90, "excluded_leaks_max": 0,
                "flips_max_pct": 5, "baseline_margin_min_pct": 0},
    # minor_issues_max is no longer a bar (Kirushanth's card, 13 Dec, "Judge gates major issues only")
    "summaries": {"unsupported_numbers_max": 0, "invented_facts_max": 0, "judged_summaries": 36},
    "judge": {"agree_min": 18, "calibration_grades": 20},
}


def url_for(name: str, host: str = HOST) -> str:
    return f"https://{host}/stories/{name.lower()}-item"


def title_for(name: str) -> str:
    return f"Invented headline {name} about the quillmoor lantern fair"


def blurb_for(name: str) -> str:
    return f"{BLURB_MARK} {name} short invented summary of the lantern fair"


def page_html(name: str, *, meta: bool = True) -> str:
    head = f'<meta property="og:description" content="{blurb_for(name)}">' if meta else ""
    return (f"<html><head><title>x</title>{head}</head><body><article>"
            f"<p>{RAW_MARK} {name} body paragraph that only the raw page holds, never a blurb.</p>"
            f"</article></body></html>")


def make_row(name: str, label: str, *, host: str = HOST, topic: str = "india") -> LabelRow:
    url = url_for(name, host)
    return LabelRow(id=story_id(url)[:12], title=title_for(name), source=SOURCE, topic=topic,
                    batch="b1-2026-12-01", url=url, label=label)  # type: ignore[arg-type]


def cluster_id(row: LabelRow) -> str:
    return story_id(row.url)


def score_for(row: LabelRow, value: int, excluded: bool = False) -> Score:
    return Score(cluster_id=cluster_id(row), topic="India", score=value, excluded=excluded,
                 reason=f"6: {REASON_MARK} for a test story")


def write_sources(path: Path) -> Path:
    path.write_text(f'feeds:\n  - {{name: {SOURCE}, topic: india, url: "{FEED_URL}"}}\n', encoding="utf-8")
    return path


def write_labels(path: Path, rows: Sequence[LabelRow]) -> Path:
    lines = [json.dumps({"id": r.id, "title": r.title, "source": r.source, "topic": r.topic,
                         "batch": r.batch, "url": r.url, "label": r.label}) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_manifest(path: Path, heldout: Sequence[LabelRow]) -> Path:
    ids = sorted(r.id for r in heldout)
    path.write_text(json.dumps({"version": 1, "method": "stratified-label-topic-v1", "seed": 1,
                                "heldout_count": len(ids), "heldout_ids": ids}, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    return path


def write_excluded(path: Path, rows: Sequence[LabelRow]) -> Path:
    path.write_text(json.dumps({"version": 1, "ids": sorted(r.id for r in rows)}) + "\n", encoding="utf-8")
    return path


def reply_file(scores: Sequence[Mapping[str, object]], request_id: str, usage: Mapping[str, int]) -> dict:
    return {
        "prompt_version": PROMPT,
        "model": MODEL,
        "request_id": request_id,
        "response": {
            "content": [{"type": "text", "text": json.dumps({"scores": list(scores)})}],
            "stop_reason": "end_turn",
            "usage": dict(usage),
        },
    }


def write_rep_replies(rep_dir: Path, rows: Sequence[LabelRow], decisions: Mapping[str, tuple[int, bool] | None],
                      usage: Mapping[str, int] = USAGE) -> None:
    """One rep's recorded replies: the sent rows sorted by cluster id, in batches of 15,
    `score-<n>.json`. `decisions[label id]` is (score, excluded), or None to leave the story out
    of the reply (the score stage retries once with the same file, then drops it)."""
    rep_dir.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=cluster_id)
    for n in range(0, len(ordered), 15):
        entries = []
        for row in ordered[n:n + 15]:
            got = decisions[row.id]
            if got is None:
                continue
            value, excluded = got
            entries.append({"cluster_id": cluster_id(row), "topic": "India", "score": value, "excluded": excluded,
                            "reason": f"6: {REASON_MARK} for a test story", "continues": None, "new_fact": None})
        (rep_dir / f"score-{n // 15}.json").write_text(
            json.dumps(reply_file(entries, f"req_synthetic_{rep_dir.name}_{n // 15}", usage), indent=2),
            encoding="utf-8")


@dataclass
class Scenario:
    """A synthetic eval on disk. `by_name` maps a short name (M1, I3, O2, D1...) to its row."""

    root: Path
    by_name: dict[str, LabelRow]
    heldout: list[LabelRow]
    dev: list[LabelRow]
    excluded: list[LabelRow]
    missing: list[str] = field(default_factory=list)  # names with no page file

    @property
    def labels(self) -> Path:
        return self.root / "inputs" / "labels.jsonl"

    @property
    def manifest(self) -> Path:
        return self.root / "inputs" / "split.json"

    @property
    def bars(self) -> Path:
        return self.root / "inputs" / "bars.yaml"

    @property
    def excluded_ids(self) -> Path:
        return self.root / "inputs" / "excluded_ids.json"

    @property
    def sources(self) -> Path:
        return self.root / "inputs" / "sources.yaml"

    @property
    def pages(self) -> Path:
        return self.root / "inputs" / "pages"

    @property
    def replies(self) -> Path:
        return self.root / "inputs" / "replies"

    @property
    def out(self) -> Path:
        return self.root / "evals" / "2026-12-11" / "run-1"

    @property
    def results(self) -> Path:
        return self.root / "results"

    @property
    def artifacts(self) -> Path:
        return self.root / "cache" / "eval-run-1"

    def row(self, name: str) -> LabelRow:
        return self.by_name[name]

    def argv(self, *extra: str, split: str | None = None, excluded: bool = True) -> list[str]:
        args = ["score", "--now", NOW_ARG, "--out", str(self.out), "--model", MODEL, "--prompt", PROMPT,
                "--labels", str(self.labels), "--manifest", str(self.manifest), "--bars", str(self.bars),
                "--excluded-ids", str(self.excluded_ids if excluded else self.root / "inputs" / "absent.json"),
                "--results", str(self.results), "--artifacts", str(self.artifacts), "--sources", str(self.sources),
                "--replies", str(self.replies), "--pages", str(self.pages)]
        if split is not None:
            args += ["--split", split]
        return args + list(extra)

    def write_reps(self, rows: Sequence[LabelRow], reps: Sequence[Mapping[str, tuple[int, bool] | None]],
                   usage: Mapping[str, int] = USAGE) -> None:
        for k, decisions in enumerate(reps, start=1):
            write_rep_replies(self.replies / f"rep-{k}", rows, decisions, usage)

    def correct(self, rows: Sequence[LabelRow]) -> dict[str, tuple[int, bool] | None]:
        """Every row decided as its label says: must/in 8, out 0."""
        return {r.id: ((8, False) if r.label in ("must", "in") else (0, False)) for r in rows}

    def sent(self, rows: Sequence[LabelRow]) -> list[LabelRow]:
        missing_ids = {self.by_name[n].id for n in self.missing}
        return [r for r in rows if r.id not in missing_ids]


def build(root: Path, *, missing: Sequence[str] = (), excluded_names: Sequence[str] = ("O1", "O2", "D2"),
          excluded_file: bool = True, dev_must: bool = False) -> Scenario:
    """20 held-out labels (M1-M4 must, I1-I8 in, O1-O8 out) and 2 dev labels (D1 in, D2 out),
    plus a third dev label D3 (must) when `dev_must`, with a page per label except `missing`,
    and the approved bars."""
    inputs = root / "inputs"
    inputs.mkdir(parents=True)
    by_name: dict[str, LabelRow] = {}
    for i in range(1, 5):
        by_name[f"M{i}"] = make_row(f"M{i}", "must")
    for i in range(1, 9):
        by_name[f"I{i}"] = make_row(f"I{i}", "in")
    for i in range(1, 9):
        by_name[f"O{i}"] = make_row(f"O{i}", "out")
    by_name["D1"] = make_row("D1", "in")
    by_name["D2"] = make_row("D2", "out")
    if dev_must:
        by_name["D3"] = make_row("D3", "must")
    heldout = [r for n, r in by_name.items() if not n.startswith("D")]
    dev = [r for n, r in by_name.items() if n.startswith("D")]
    sc = Scenario(root=root, by_name=by_name, heldout=heldout, dev=dev,
                  excluded=[by_name[n] for n in excluded_names], missing=list(missing))
    write_sources(sc.sources)
    write_labels(sc.labels, list(by_name.values()))
    write_manifest(sc.manifest, heldout)
    sc.bars.write_text(BARS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    if excluded_file:
        write_excluded(sc.excluded_ids, sc.excluded)
    sc.pages.mkdir()
    for name, row in by_name.items():
        if name not in missing:
            (sc.pages / f"{row.id}.html").write_text(page_html(name), encoding="utf-8")
    return sc


def recorded_reps(sc: Scenario) -> list[dict[str, tuple[int, bool] | None]]:
    """The recorded scenario's three reps (test_eval_scoring.py explains the numbers); I8 missing."""
    sent = sc.sent(sc.heldout)
    rep1, rep2, rep3 = sc.correct(sent), sc.correct(sent), sc.correct(sent)
    rep1[sc.row("I1").id] = (1, False)
    rep2[sc.row("M1").id] = (0, False)
    rep2[sc.row("O1").id] = (8, False)
    rep3[sc.row("I2").id] = None
    rep3[sc.row("O3").id] = (9, True)
    return [rep1, rep2, rep3]


def read_result(results: Path) -> tuple[Path, dict]:
    files = sorted(results.glob("*.json"))
    assert len(files) == 1, f"expected one result file in {results}, found {[f.name for f in files]}"
    return files[0], json.loads(files[0].read_text(encoding="utf-8"))


def cost_rows(out: Path) -> list[dict]:
    path = out / "cost.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def files_containing(root: Path, needle: str, skip: Sequence[Path] = ()) -> list[Path]:
    found = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(path.is_relative_to(s) for s in skip):
            continue
        if needle.encode("utf-8") in path.read_bytes():
            found.append(path)
    return found
