"""
Unit tests: schema validation for source table.

These tests catch the field-mismatch bug class that has caused bugs across
4+ rounds:
  - full_text never persisted (migration 83+88 added it late)
  - page_type/extraction_quality/classification_confidence set but not in schema
  - command fields missing from schema (app, name, args, context, status, lane, created)
  - source status changed to option<string> but schema not updated

If a domain model field is written but not declared via DEFINE FIELD,
SurrealDB SCHEMAFULL silently drops it — and nothing breaks until a read
comes back missing data.
"""

from __future__ import annotations

from typing import get_args, get_origin

import pytest

from open_notebook.database.repository import repo_create, repo_query
from open_notebook.domain.notebook import Source


# ── Test 1: Schema validation ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_source_schema_matches_domain_model():
    """Every Source domain field has a DEFINE FIELD in the source table schema.

    If the domain model declares a field but the SurrealDB table doesn't
    define it, writes to that field are silently dropped by SCHEMAFULL.
    """
    domain_fields = set(Source.model_fields.keys())

    info = await repo_query("INFO FOR TABLE source")
    schema_fields = set(info["fields"].keys())

    # `id` is implicit (record ID), not DEFINE'd. `created`/`updated` are
    # on ObjectModel base and must be in schema too. `active_generation`
    # and `index_generation` are internal runtime fields not on the model.
    internal = {"id", "active_generation", "index_generation"}
    missing = domain_fields - schema_fields - internal

    assert not missing, (
        f"Source domain fields missing from SurrealDB schema: {sorted(missing)}"
    )


# ── Test 2: Write path roundtrip ───────────────────────────────────────


TEST_VALUES = {
    str: "roundtrip-test-value",
    int: 42,
    float: 0.5,
    bool: True,
}


def _python_value_for(annotation) -> object:
    """Map a Pydantic field annotation to a test value suitable for SurrealDB.

    Handles Optional[X], List[X], Dict[str, X], and concrete types.
    Falls back to a string for unrecognized annotations.
    """
    import datetime as _dt

    origin = get_origin(annotation)

    # Unwrap Optional[X] / X | None (UnionType)
    union_type = getattr(__import__("types"), "UnionType", None)
    if origin is union_type or str(origin) in ("typing.Union", "types.UnionType"):
        args = get_args(annotation)
        non_none = [a for a in args if a is not type(None)]
        if non_none:
            return _python_value_for(non_none[0])
        return None

    # List[X] / list[X]
    if origin is list or str(origin) == "typing.List":
        args = get_args(annotation)
        inner = args[0] if args else str
        sample = _python_value_for(inner)
        return [sample, sample]

    # Dict[str, X] / dict[str, X]
    if origin is dict or str(origin) == "typing.Dict":
        return {"k": "v"}

    # Concrete types
    for py_type, value in TEST_VALUES.items():
        if annotation is py_type:
            return value

    # datetime
    if annotation is _dt.datetime:
        return _dt.datetime(2026, 1, 1, 0, 0, 0)

    # Fallback: string
    return "fallback-string"


@pytest.mark.asyncio
async def test_source_all_fields_roundtrip():
    """Every Source field persists and reads back from SurrealDB.

    Catches SCHEMAFULL silent drops: if save_source writes a field that
    isn't declared via DEFINE FIELD, SurrealDB drops it and the read-back
    will be missing that field.
    """
    from open_notebook.domain.notebook import Source

    kwargs = {}
    for name, field in Source.model_fields.items():
        if name in {
            "id", "created", "updated",  # auto-set by ObjectModel.save()
            "notebook_id", "command", "site_id",  # need valid record<X> references
            "asset",  # needs nested Asset model instance
        }:
            continue

        kwargs[name] = _python_value_for(field.annotation)

    source = Source(**kwargs)
    await source.save()

    assert source.id is not None, "Source was not assigned an ID on save"

    rows = await repo_query(f"SELECT * FROM {source.id}")
    assert rows, f"Source {source.id} not found after save"

    row = rows[0]
    dropped = []
    for name in kwargs:
        if row.get(name) is None:
            dropped.append(name)

    assert not dropped, (
        f"The following fields were silently dropped on write "
        f"(likely missing DEFINE FIELD in migrations): {dropped}"
    )


@pytest.mark.asyncio
async def test_source_save_creates_record():
    """Basic sanity: saving a minimal Source produces a queryable record."""
    from open_notebook.domain.notebook import Source

    source = Source(title="sanity-test")
    await source.save()

    assert source.id is not None
    rows = await repo_query(f"SELECT id, title FROM {source.id}")
    assert rows and rows[0]["title"] == "sanity-test"
