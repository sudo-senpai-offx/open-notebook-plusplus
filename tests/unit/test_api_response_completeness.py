"""
Unit tests: API response completeness.

These tests catch the response-model filtering bug class:
  - page_type/extraction_quality/classification_confidence written to schema
    but not declared in SourceResponse → FastAPI silently strips them
  - Pipeline fields written by index_stage missing from API response

FastAPI's response_model excludes any field not declared in the Pydantic
model. The UI depends on these fields; if they're missing from the response,
the UI shows None/empty with no error.
"""

from __future__ import annotations

import pytest

from api.models import SourceResponse


# ── Test 4: API response completeness ──────────────────────────────────


@pytest.mark.asyncio
async def test_api_response_includes_pipeline_fields():
    """Fields written by the pipeline must appear in SourceResponse.

    index_stage writes these fields on the Source record:
      - full_text, page_type, extraction_quality, classification_confidence
      - warnings, timed_out_pages
    The UI reads them from the API response. If a field isn't declared
    in SourceResponse, FastAPI silently drops it — and nothing breaks
    until the UI renders None with no error.
    """
    PIPELINE_FIELDS = {
        "full_text",
        "page_type",
        "extraction_quality",
        "classification_confidence",
        "warnings",
        "timed_out_pages",
    }

    api_fields = set(SourceResponse.model_fields.keys())

    missing = PIPELINE_FIELDS - api_fields
    assert not missing, (
        f"Pipeline fields not in SourceResponse API model: {sorted(missing)}"
    )


@pytest.mark.asyncio
async def test_api_response_includes_status_fields():
    """Async processing status fields must appear in SourceResponse."""
    STATUS_FIELDS = {"status", "command_id", "processing_info"}

    api_fields = set(SourceResponse.model_fields.keys())

    missing = STATUS_FIELDS - api_fields
    assert not missing, (
        f"Status fields not in SourceResponse API model: {sorted(missing)}"
    )
