"""
Unit tests: search integrity.

These tests catch the search/index bug class:
  - FTS index not created (migration ordering: analyzer before index)
  - Correlated subqueries not supported in SurrealDB 2.x
  - Multi-value IN() clauses not supported in SurrealDB 2.x
  - Search returns 0 for a ready source with populated full_text

The core invariant: a source with status=ready and populated full_text
must be returned by search for terms appearing in that content.

Each test uses unique IDs (uuid4 suffix) and scopes _fts_search via
accessible_source_ids to its own source, so tests never depend on the
global SurrealDB state shared across the suite.
"""

from __future__ import annotations

import uuid

import pytest

from open_notebook.database.repository import repo_query
from open_notebook.retrieval.fts5_index import FTS5Index
from open_notebook.retrieval.search_hybrid import _fts_search


def _new_ids() -> dict:
    """Generate unique IDs for this test invocation to avoid cross-test
    contamination in the shared SurrealDB instance."""
    suffix = uuid.uuid4().hex[:8]
    return {
        "source_id_ready": f"source:search_integrity_ready_{suffix}",
        "source_id_unsearchable": f"source:search_integrity_unsearchable_{suffix}",
        "chunk_id_ready": f"source_chunk:search_integrity_ready_{suffix}_chunk_1",
        "chunk_id_unsearchable": f"source_chunk:search_integrity_unsearchable_{suffix}_chunk_1",
    }


@pytest.mark.asyncio
async def test_ready_source_is_searchable():
    """A source with status=ready and full_text is returned by _fts_search.

    Inserts a source + chunk directly (bypassing the pipeline) to isolate
    the search layer from extraction/indexing bugs.

    Scopes via accessible_source_ids=[source_id] so the test doesn't depend
    on what other sources exist in the shared SurrealDB instance.
    """
    ids = _new_ids()
    SOURCE_ID_READY = ids["source_id_ready"]
    CHUNK_ID_READY = ids["chunk_id_ready"]

    # Insert a searchable source with active_generation=1
    await repo_query(
        f"""
        CREATE {SOURCE_ID_READY} CONTENT {{
            title: "search-integrity-test",
            full_text: "The quick brown fox jumps over the lazy dog",
            status: "ready",
            searchable: true,
            active_generation: 1
        }}
        """
    )

    # Insert a chunk whose text contains the search term
    await repo_query(
        f"""
        CREATE {CHUNK_ID_READY} CONTENT {{
            source_id: {SOURCE_ID_READY},
            text: "The quick brown fox jumps over the lazy dog",
            chunk_index: 0,
            index_generation: 1
        }}
        """
    )

    try:
        # Index the chunk to FTS5 (as index_stage would in production)
        fts5 = FTS5Index()
        fts5.upsert_chunks([
            {
                "chunk_id": CHUNK_ID_READY,
                "source_id": SOURCE_ID_READY,
                "notebook_id": "",
                "content": "The quick brown fox jumps over the lazy dog",
            }
        ])

        # Scope to our own source only — independent of global SurrealDB state
        results = await _fts_search(
            "quick brown fox", 10, [SOURCE_ID_READY]
        )

        result_source_ids = [str(r.get("source_id", "")) for r in results]
        assert SOURCE_ID_READY in result_source_ids, (
            f"Ready source not in search results: {result_source_ids}"
        )

        found_texts = [r.get("text", "") for r in results if str(r["id"]) == CHUNK_ID_READY]
        assert found_texts, f"Chunk {CHUNK_ID_READY} not found in search results"
        assert "quick brown fox" in found_texts[0].lower()

    finally:
        fts5 = FTS5Index()
        fts5.delete_by_chunk(CHUNK_ID_READY)
        await repo_query(f"DELETE {CHUNK_ID_READY}")
        await repo_query(f"DELETE {SOURCE_ID_READY}")


@pytest.mark.asyncio
async def test_unsearchable_source_not_returned():
    """A source with searchable=false must not appear in search results.

    Scopes via accessible_source_ids=[source_id] so that even though the
    source IS in the accessible set, the searchable=false filter excludes it.
    Independent of global SurrealDB state.
    """
    ids = _new_ids()
    SOURCE_ID_UNSEARCHABLE = ids["source_id_unsearchable"]
    CHUNK_ID_UNSEARCHABLE = ids["chunk_id_unsearchable"]

    await repo_query(
        f"""
        CREATE {SOURCE_ID_UNSEARCHABLE} CONTENT {{
            title: "unsearchable-test",
            full_text: "The quick brown fox jumps over the lazy dog",
            status: "ready",
            searchable: false,
            active_generation: 1
        }}
        """
    )

    await repo_query(
        f"""
        CREATE {CHUNK_ID_UNSEARCHABLE} CONTENT {{
            source_id: {SOURCE_ID_UNSEARCHABLE},
            text: "The quick brown fox jumps over the lazy dog",
            chunk_index: 0,
            index_generation: 1
        }}
        """
    )

    try:
        # Index the chunk to FTS5 (as index_stage would in production)
        fts5 = FTS5Index()
        fts5.upsert_chunks([
            {
                "chunk_id": CHUNK_ID_UNSEARCHABLE,
                "source_id": SOURCE_ID_UNSEARCHABLE,
                "notebook_id": "",
                "content": "The quick brown fox jumps over the lazy dog",
            }
        ])

        # Scope to our own source — the searchable=false filter must exclude it
        results = await _fts_search(
            "quick brown fox", 10, [SOURCE_ID_UNSEARCHABLE]
        )

        result_source_ids = [str(r.get("source_id", "")) for r in results]
        assert SOURCE_ID_UNSEARCHABLE not in result_source_ids, (
            f"Unsearchable source appeared in search results: {result_source_ids}"
        )

    finally:
        fts5 = FTS5Index()
        fts5.delete_by_chunk(CHUNK_ID_UNSEARCHABLE)
        await repo_query(f"DELETE {CHUNK_ID_UNSEARCHABLE}")
        await repo_query(f"DELETE {SOURCE_ID_UNSEARCHABLE}")


@pytest.mark.asyncio
async def test_empty_query_returns_empty():
    """An empty search query returns no results (no crash, no full scan)."""
    results = await _fts_search("", 10, None)
    assert results == []

    results = await _fts_search("   ", 10, None)
    assert results == []
