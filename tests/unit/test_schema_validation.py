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

import importlib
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


# ── Test 4: ChatMessage field/DB consistency ───────────────────────────

# Surfaced by recovery test 2: production uses `session: $sid` (DB field is
# `session`, not `session_id`). ChatMessage domain model declares `session:`
# — verify it matches the SurrealDB schema and roundtrips correctly.
# If the domain model declared `session_id` but the DB stores `session`,
# production code reading `message.session_id` would get None — the same
# silent field-mismatch bug class as test_source_all_fields_roundtrip.


@pytest.mark.asyncio
async def test_chat_message_fields_roundtrip():
    """Every ChatMessage field persists and reads back from SurrealDB.

    Catches SCHEMAFULL silent drops: if production writes a field that
    isn't declared via DEFINE FIELD, SurrealDB drops it and the read-back
    will be missing that field.

    Verifies the `session` field (record<chat_session>) matches between
    domain model and DB schema — surfaced by recovery test 2 where
    production uses `session: $sid` but no test confirmed the field name.
    """
    from open_notebook.domain.notebook import ChatMessage

    # Create a parent session first (chat_message.session references it)
    session_row = await repo_query(
        'CREATE chat_session CONTENT { title: "roundtrip-test" }'
    )
    session_id = str(session_row[0]["id"])

    kwargs = {
        "session": session_id,
        "seq": 1,
        "role": "human",
        "content": "roundtrip-test-message",
    }

    message = ChatMessage(**kwargs)
    await message.save()

    assert message.id is not None, "ChatMessage was not assigned an ID on save"

    rows = await repo_query(f"SELECT * FROM {message.id}")
    assert rows, f"ChatMessage {message.id} not found after save"

    row = rows[0]
    dropped = []
    for name, value in kwargs.items():
        if row.get(name) is None:
            dropped.append(name)

    assert not dropped, (
        f"The following fields were silently dropped on write "
        f"(likely missing DEFINE FIELD in migrations): {dropped}"
    )


# ── Test 5: count() as alias requires GROUP ALL ─────────────────────────

# Surfaced by recovery test 3: SurrealDB 2.7.0 ignores `count() as alias`
# without GROUP ALL — it returns per-row `count` (field name "count", not
# the alias) and one row per document instead of one aggregated row.
#
# Production code that omits GROUP ALL reads the wrong field name (KeyError
# or 0/None when the count is nonzero). Fixed in:
#   - open_notebook/scheduler/submit.py:137 (added GROUP ALL)
#   - api/routers/flashcards.py:451 (added GROUP ALL)
#
# All other production count() calls already use GROUP ALL or GROUP BY.


@pytest.mark.asyncio
async def test_count_alias_requires_group_all():
    """`count() as alias` only returns the aliased field with GROUP ALL.

    Without GROUP ALL, SurrealDB 2.7.0 returns per-row `count` fields
    (ignoring the alias), so production code reading `["alias"]` gets
    KeyError or 0 when the count is nonzero.
    """
    # Insert a couple of source_chunk rows (source_id is record<source>)
    source_row = await repo_query(
        'CREATE source CONTENT { title: "count-test-source" }'
    )
    source_id = str(source_row[0]["id"])
    await repo_query(
        f'CREATE source_chunk CONTENT {{ text: "count-test-a", chunk_index: 0, source_id: {source_id} }}'
    )
    await repo_query(
        f'CREATE source_chunk CONTENT {{ text: "count-test-b", chunk_index: 1, source_id: {source_id} }}'
    )

    # With GROUP ALL: one row, aliased field name
    with_group = await repo_query(
        "SELECT count() as my_count FROM source_chunk GROUP ALL"
    )
    assert len(with_group) == 1
    assert with_group[0]["my_count"] == 2, (
        f"Expected my_count=2 with GROUP ALL, got {with_group[0]}"
    )

    # Without GROUP ALL: per-row count, field name is "count" not alias
    without_group = await repo_query("SELECT count() as my_count FROM source_chunk")
    assert len(without_group) == 2
    # The alias is ignored — field is "count", not "my_count"
    assert without_group[0].get("my_count") is None, (
        f"Without GROUP ALL, alias should be ignored. Got keys: {list(without_group[0].keys())}"
    )
    assert without_group[0]["count"] == 1, (
        f"Without GROUP ALL, each row has count=1. Got: {without_group[0]}"
    )


# ── Test 6: PaddleOCR failure is loud (not silent) ───────────────────────

# Surfaced by the Week 3 audit: _try_stt returned empty string on failure,
# causing media files with no transcript to become empty sources with
# status=ready and no error. PaddleOCR had the same silent-failure pattern:
# extract_paddleocr returned empty text when paddleocr wasn't installed or
# the runtime failed. Fix: raise PaddleOCRUnavailable/PaddleOCRFailed so
# extract_stage can fall back to tesseract with a warning.


@pytest.mark.asyncio
async def test_paddleocr_unavailable_raises_loudly(monkeypatch):
    """extract_paddleocr raises PaddleOCRUnavailable when package missing.

    Failure #1 pattern: silent empty-string return on missing capability.
    Fixed by raising PaddleOCRUnavailable so callers can fall back to
    tesseract with an actionable warning.
    """
    from open_notebook.preprocess.tools.paddleocr import (
        extract_paddleocr,
        PaddleOCRUnavailable,
    )

    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name):
        if name == "paddleocr":
            return None
        return real_find_spec(name)

    monkeypatch.setattr("importlib.util.find_spec", fake_find_spec)

    with pytest.raises(PaddleOCRUnavailable):
        await extract_paddleocr(
            command_id=None,
            file_path="/tmp/nonexistent.png",
            page_count=1,
            language="ta",
        )


@pytest.mark.asyncio
async def test_paddleocr_failed_raises_loudly(monkeypatch, tmp_path):
    """extract_paddleocr raises PaddleOCRFailed when subprocess fails.

    Even when paddleocr is installed, a runtime error (e.g. PaddlePaddle
    version incompatibility) must raise, not silently return empty text.
    """
    from open_notebook.preprocess.tools.paddleocr import (
        extract_paddleocr,
        PaddleOCRFailed,
    )

    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name):
        if name == "paddleocr":
            import types

            return types.ModuleType("paddleocr")
        return real_find_spec(name)

    monkeypatch.setattr("importlib.util.find_spec", fake_find_spec)

    async def fake_create_subprocess_exec(*args, **kwargs):
        raise OSError("PaddlePaddle runtime error")

    monkeypatch.setattr(
        "open_notebook.preprocess.tools.paddleocr.asyncio.create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    fake_path = tmp_path / "scanned.png"
    fake_path.write_bytes(b"\x89PNG\r\n\x1a\n")

    with pytest.raises(PaddleOCRFailed):
        await extract_paddleocr(
            command_id=None,
            file_path=str(fake_path),
            page_count=1,
            language="ta",
        )


# ── Test 7: PaddleOCR fallback warning surfaces at stage layer ─────────────

# Failure #1 at layer 2: if extract_stage's warnings.append(...) is removed
# during a refactor, PaddleOCR silently falls back to tesseract with no
# user-visible warning. This test guards against that regression.


@pytest.mark.asyncio
async def test_paddleocr_fallback_warning_surfaces(monkeypatch):
    """extract_stage appends a PaddleOCR warning when fallback to tesseract occurs.

    This is the Layer 2 counterpart to test_paddleocr_unavailable_raises_loudly
    (layer 1) and test_paddleocr_failed_raises_loudly (layer 1). It verifies
    that when PaddleOCR raises, the stage adds a user-visible warning so the
    silent-failure class is closed at every layer.
    """
    from open_notebook.graphs.source import _dispatch_extract
    from open_notebook.preprocess.tools.paddleocr import PaddleOCRUnavailable

    # Force capabilities so the PaddleOCR path is taken (non-Latin language).
    def fake_has_capability(cap):
        return cap in ("pdftotext", "pdftoppm", "tesseract", "paddleocr")

    monkeypatch.setattr("open_notebook.graphs.source.has_capability", fake_has_capability)
    monkeypatch.setattr(
        "open_notebook.graphs.source.should_use_paddleocr",
        lambda lang: lang == "ta",
    )

    # _extract_pdf_stage returns a "scanned" result (< 50 chars → OCR path).
    class _FakeExtraction:
        content = "hi"

    async def fake_extract_pdf_stage(*args, **kwargs):
        return {"extraction": _FakeExtraction()}

    monkeypatch.setattr("open_notebook.graphs.source._extract_pdf_stage", fake_extract_pdf_stage)

    # extract_paddleocr raises → triggers the except branch at lines 1508-1522.
    async def fake_extract_paddleocr(*args, **kwargs):
        raise PaddleOCRUnavailable("paddleocr not installed")

    monkeypatch.setattr(
        "open_notebook.graphs.source.extract_paddleocr", fake_extract_paddleocr
    )

    # extract_ocr (tesseract fallback) returns a valid result.
    async def fake_extract_ocr(*args, **kwargs):
        return {
            "text": "tesseract fallback text",
            "warnings": [],
            "timed_out_pages": [],
            "checkpoint_position": 1,
        }

    monkeypatch.setattr("open_notebook.graphs.source.extract_ocr", fake_extract_ocr)

    # _ocr_result_to_extract_dict returns the same warnings list that was
    # passed in (with OCR warnings appended). Capture and return it.
    captured_warnings = []

    def fake_ocr_result_to_extract_dict(*args, **kwargs):
        # args: (state, cmd_id, errors, warnings, timed_out_pages, ocr_result, content_state, source_kind)
        if len(args) >= 4:
            captured_warnings.extend(args[3])
        return {
            "extraction": None,
            "normalized_text": "tesseract fallback text",
            "errors": [],
            "warnings": captured_warnings or [],
            "timed_out_pages": [],
            "stage": "extract",
        }

    monkeypatch.setattr(
        "open_notebook.graphs.source._ocr_result_to_extract_dict",
        fake_ocr_result_to_extract_dict,
    )

    result = await _dispatch_extract(
        state={},
        cmd_id="test-cmd",
        errors=[],
        warnings=[],
        timed_out_pages=[],
        content_type="pdf",
        lane="heavy",
        file_path="/tmp/scanned.pdf",
        content_state={"file_path": "/tmp/scanned.pdf", "page_count": 1, "language": "ta"},
        url="",
    )

    assert any("PaddleOCR" in w for w in result.get("warnings", [])), (
        "Expected PaddleOCR fallback warning in result warnings — "
        "silent-failure class not closed at stage layer"
    )
