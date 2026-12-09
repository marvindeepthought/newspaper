"""The edition file contract (TDD section 4): its JSON Schema and a validator.

The schema in `pipeline/schemas/edition.schema.json` is the only contract
between the pipeline and the app; both validate against it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).parent / "schemas" / "edition.schema.json"


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as f:
        schema: dict[str, Any] = json.load(f)
    return schema


def validate_edition(edition: object) -> list[str]:
    """Every way `edition` breaks the schema, as one readable line each (path: message), sorted.
    An empty list means it is valid."""
    raise NotImplementedError
