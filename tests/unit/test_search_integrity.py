"""
Unit tests: search integrity.

These tests catch the search/index bug class:
  - FTS index not created (migration ordering: analyzer before index)
  - Correlated subqueries not supported in SurrealDB 2.x
  - Multi-value IN() clauses not supported in SurrealDB 2.x
  - Search returns 0 for a ready source with populated full_text

The core invariant: a source with status=ready and populated full_text
must be returned by search for terms appearing in that content.
"""

from __future__ import annotations

import pytest

from open_notebook.database.repository import repo_query
from open_notebook.retrieval.search_hybrid import _fts_search

# Use explicit record IDs with underscores (no hyphens to avoid quoting issues)
SOURCE_ID = "source:search_integrity_test"
CHUNK_ID = "source_chunk:search_integrity_test_chunk_1"


@pytest.mark.asyncio
async def test_ready_source_is_searchable():
    """A source with status=ready and full_text is returned by _fts_search.

    Inserts a source + chunk directly (bypassing the pipeline) to isolate
    the search layer from extraction/indexing bugs.
    """
    # Insert a searchable source with active_generation=1
    await repo_query(
        f"""
        CREATE {SOURCE_ID} CONTENT {{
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
        CREATE {CHUNK_ID} CONTENT {{
            source_id: {SOURCE_ID},
            text: "The quick brown fox jumps over the lazy dog",
            chunk_index: 0,
            index_generation: 1
        }}
        """
    )

    try:
        # _fts_search signature: (keyword, results, accessible_source_ids)
        results = await _fts_search("quick brown fox", 10, None)

        # _fts_search returns chunk records; check their source_id field
        result_source_ids = [str(r.get("source_id", "")) for r in results]
        assert SOURCE_ID in result_source_ids, (
            f"Ready source not in search results: {result_source_ids}"
        )

        # Verify the chunk text actually contains the term
        found_texts = [r.get("text", "") for r in results if str(r["id"]) == CHUNK_ID]
        assert found_texts, f"Chunk {CHUNK_ID} not found in search results"
        assert "quick brown fox" in found_texts[0].lower()

    finally:
        # Cleanup
        await repo_query(f"DELETE {CHUNK_ID}")
        await repo_query(f"DELETE {SOURCE_ID}")


@pytest.mark.asyncio
async def test_unsearchable_source_not_returned():
    """A source with searchable=false must not appear in search results."""
    await repo_query(
        f"""
        CREATE {SOURCE_ID} CONTENT {{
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
        CREATE {CHUNK_ID} CONTENT {{
            source_id: {SOURCE_ID},
            text: "The quick brown fox jumps over the lazy dog",
            chunk_index: 0,
            index_generation: 1
        }}
        """
    )

    try:
        results = await _fts_search("quick brown fox", 10, None)

        result_source_ids = [str(r.get("source_id", "")) for r in results]
        assert SOURCE_ID not in result_source_ids, (
            f"Unsearchable source appeared in search results: {result_source_ids}"
        )

    finally:
        await repo_query(f"DELETE {CHUNK_ID}")
        await repo_query(f"DELETE {SOURCE_ID}")


@pytest.mark.asyncio
async def test_empty_query_returns_empty():
    """An empty search query returns no results (no crash, no full scan)."""
    results = await _fts_search("", 10, None)
    assert results == []

    results = await _fts_search("   ", 10, None)
    assert results == []
