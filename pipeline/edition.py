"""The edition file contract (TDD section 4): its JSON Schema and a validator.

The schema in `pipeline/schemas/edition.schema.json` is the only contract
between the pipeline and the app; both validate against it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parent / "schemas" / "edition.schema.json"


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as f:
        schema: dict[str, Any] = json.load(f)
    return schema


def validate_edition(edition: object) -> list[str]:
    """Every way `edition` breaks the schema, as one readable line each (path: message), sorted.
    An empty list means it is valid."""
    validator = Draft202012Validator(load_schema())
    out = []
    for err in validator.iter_errors(edition):
        path = "/".join(str(p) for p in err.absolute_path) or "(root)"
        out.append(f"{path}: {err.message}")
    return sorted(out)
