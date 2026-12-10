"""H4: each stage is typed with pydantic models from pipeline.models; stages not built yet are stubs.
P1 built fetch and the runner, P2 cluster, ... P5 full text and thin check, P6 summarise, P7 validate and
publish, so a CLI run with no feeds now ends with an empty edition: exit 4, nothing published."""
from __future__ import annotations

import inspect
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, get_type_hints

import pytest
from pydantic import BaseModel

from pipeline import models, stages
from pipeline.__main__ import main

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 11, 5, 7, tzinfo=IST)

STAGE_NAMES = ["fetch", "cluster", "score", "select", "full_text", "thin_check", "summarise", "validate", "publish"]
BUILT = {"fetch", "cluster", "score", "select", "full_text", "thin_check", "summarise", "validate", "publish"}  # P1-P7
STUBS = [name for name in STAGE_NAMES if name not in BUILT]


def stage_functions() -> list[tuple[str, Callable[..., Any]]]:
    return [
        (name, fn)
        for name, fn in inspect.getmembers(stages, inspect.isfunction)
        if fn.__module__ == stages.__name__
    ]


def ctx(tmp_path: Path) -> models.RunContext:
    return models.RunContext(
        now=NOW,
        edition_date=date(2026, 12, 11),
        edition_version=1,
        feeds_dir=tmp_path / "feeds",
        replies_dir=tmp_path / "replies",
        out_dir=tmp_path / "out",
    )


def sample(model: type[BaseModel], tmp_path: Path) -> BaseModel:
    if model is models.RunContext:
        return ctx(tmp_path)
    empties: dict[type[BaseModel], BaseModel] = {
        models.FetchOutput: models.FetchOutput(items=[]),
        models.ClusterOutput: models.ClusterOutput(clusters=[]),
        models.ScoreOutput: models.ScoreOutput(scores=[]),
        models.SelectOutput: models.SelectOutput(stories=[]),
        models.FullTextOutput: models.FullTextOutput(bodies=[]),
        models.ThinOutput: models.ThinOutput(kept=[], thin=[]),
        models.SummariseOutput: models.SummariseOutput(summaries=[]),
        models.ValidateOutput: models.ValidateOutput(edition={}, errors=[]),
    }
    return empties[model]


def is_models_model(tp: object) -> bool:
    return (
        isinstance(tp, type)
        and issubclass(tp, BaseModel)
        and getattr(models, tp.__name__, None) is tp
    )


def test_every_tdd_stage_exists() -> None:
    assert sorted(name for name, _ in stage_functions()) == sorted(STAGE_NAMES)


@pytest.mark.parametrize("name", STAGE_NAMES)
def test_stage_is_typed_with_pipeline_models(name: str) -> None:
    fn = getattr(stages, name)
    hints = get_type_hints(fn)
    params = list(inspect.signature(fn).parameters)
    assert params, f"{name} takes no parameters"
    assert params[0] == "ctx" and hints["ctx"] is models.RunContext
    for p in params:
        assert p in hints, f"{name}: parameter {p} is not annotated"
        assert is_models_model(hints[p]), f"{name}: {p} is {hints[p]!r}, not a pipeline.models model"
    assert "return" in hints, f"{name}: return is not annotated"
    assert is_models_model(hints["return"]), f"{name}: returns {hints['return']!r}"


@pytest.mark.parametrize("name", STUBS)
def test_stage_raises_not_implemented(name: str, tmp_path: Path) -> None:
    fn = getattr(stages, name)
    hints = get_type_hints(fn)
    args = [sample(hints[p], tmp_path) for p in inspect.signature(fn).parameters]
    with pytest.raises(NotImplementedError):
        fn(*args)


def test_cli_run_with_no_stories_exits_4_empty(tmp_path: Path) -> None:
    # P7: with every stage built, a run with no feeds reaches validate with 0 stories (exit 4).
    argv = [
        "run",
        "--now", NOW.isoformat(),
        "--feeds", str(tmp_path / "feeds"),
        "--replies", str(tmp_path / "replies"),
        "--out", str(tmp_path / "out"),
        "--editions", str(tmp_path / "editions"),
    ]
    assert main(argv) == 4
    assert (tmp_path / "out" / "summary.txt").read_text().splitlines() == ["empty: 0 stories"]
    assert not (tmp_path / "out" / "edition.json").exists()
    assert not (tmp_path / "editions").exists() or list((tmp_path / "editions").iterdir()) == []


def test_cli_rerun_with_out_not_named_v_n_exits_1_writing_nothing(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # P8 builds --rerun (was test_cli_rerun_is_not_built_yet): --out "out" isn't a v<n> folder, so
    # planning the rerun fails with a RerunError before anything is written.
    argv = [
        "run",
        "--now", NOW.isoformat(),
        "--feeds", str(tmp_path / "feeds"),
        "--replies", str(tmp_path / "replies"),
        "--out", str(tmp_path / "out"),
        "--rerun", "--from", "summarise", "--kill-after", "validate",
    ]
    assert main(argv) == 1
    assert not (tmp_path / "out").exists()
    assert any(r.getMessage().startswith("error: RerunError: ") for r in caplog.records)
