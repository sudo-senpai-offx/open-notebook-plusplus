"""
One-time FTS5 backfill for existing installs.

Any user upgrading to the FTS5 release (commit e1c77dff+) who has sources
indexed before that commit will have SurrealDB chunks but no FTS5 entries.
Without backfill, search returns **nothing** for those users — a regression
from "slow but correct" to "fast but empty".

This script runs once on first startup after migration (hooked into
``api/main.py`` lifespan). It indexes all existing SurrealDB chunks into
SQLite FTS5 so search works immediately after upgrade.

Idempotent: skips chunks already in FTS5. Safe to run on every startup
(the check is cheap — a single COUNT query).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.database.repository import repo_query
from open_notebook.retrieval.fts5_index import FTS5Index

# Batch size for backfill — balances memory usage vs round-trips.
BACKFILL_BATCH_SIZE = 500


async def _count_chunks() -> int:
    """Return total chunk count in SurrealDB."""
    rows = await repo_query(
        "SELECT count() AS n FROM source_chunk GROUP ALL"
    )
    if not rows:
        return 0
    return int(rows[0].get("n", 0))


async def _count_fts5(fts5: FTS5Index) -> int:
    """Return total chunk count in FTS5 index."""
    # FTS5Index doesn't expose a total count; count all rows.
    fts5.initialize()
    conn = fts5._connect()
    row = conn.execute("SELECT COUNT(*) AS cnt FROM chunk_fts").fetchone()
    return int(row["cnt"]) if row else 0


async def _fetch_chunk_batch(
    offset: int, limit: int
) -> List[Dict[str, Any]]:
    """Fetch a batch of chunks with their source notebook_id.

    Uses two queries: one for chunks, one for source notebook_ids (built
    into a lookup map), avoiding N+1 queries.
    """
    chunks = await repo_query(
        """
        SELECT id, source_id, text
        FROM source_chunk
        ORDER BY id
        LIMIT $limit START $offset
        """,
        {"limit": limit, "offset": offset},
    )
    if not chunks:
        return []

    # Build source_id -> notebook_id lookup map (single query)
    sources = await repo_query(
        "SELECT id, notebook_id FROM source"
    )
    notebook_by_source: Dict[str, str] = {}
    for s in sources or []:
        sid = str(s.get("id", ""))
        nb = s.get("notebook_id")
        notebook_by_source[sid] = str(nb) if nb else ""

    result: List[Dict[str, Any]] = []
    for c in chunks or []:
        cid = str(c.get("id", ""))
        sid = str(c.get("source_id", ""))
        result.append(
            {
                "chunk_id": cid,
                "source_id": sid,
                "notebook_id": notebook_by_source.get(sid, ""),
                "content": c.get("text", ""),
            }
        )
    return result


async def backfill_fts5() -> Dict[str, int]:
    """Backfill FTS5 index with all existing SurrealDB chunks.

    Returns a dict with keys: total_chunks, already_indexed, newly_indexed,
    skipped_empty.

    Safe to call on every startup — idempotent and skips chunks already in
    FTS5. Raises on error so the lifespan can decide whether to fail fast.
    """
    fts5 = FTS5Index()
    total_chunks = await _count_chunks()
    already_indexed = await _count_fts5(fts5)

    logger.info(
        f"FTS5 backfill check: {already_indexed}/{total_chunks} chunks indexed"
    )

    if already_indexed >= total_chunks:
        logger.info("FTS5 backfill: already up to date — skipping")
        return {
            "total_chunks": total_chunks,
            "already_indexed": already_indexed,
            "newly_indexed": 0,
            "skipped_empty": 0,
        }

    newly_indexed = 0
    skipped_empty = 0
    offset = 0

    while offset < total_chunks:
        batch = await _fetch_chunk_batch(offset, BACKFILL_BATCH_SIZE)
        if not batch:
            break

        # Filter out empty content chunks
        indexable = [c for c in batch if c["content"].strip()]
        skipped_empty += len(batch) - len(indexable)

        if indexable:
            fts5.upsert_chunks(indexable)
            newly_indexed += len(indexable)
            logger.info(
                f"FTS5 backfill: {min(offset + BACKFILL_BATCH_SIZE, total_chunks)}/{total_chunks} "
                f"({newly_indexed} newly indexed)"
            )

        offset += BACKFILL_BATCH_SIZE

    logger.success(
        f"FTS5 backfill complete: {newly_indexed} newly indexed, "
        f"{skipped_empty} empty chunks skipped, {total_chunks} total"
    )

    return {
        "total_chunks": total_chunks,
        "already_indexed": already_indexed,
        "newly_indexed": newly_indexed,
        "skipped_empty": skipped_empty,
    }


async def backfill_fts5_safe() -> Optional[Dict[str, int]]:
    """Wrapper that never raises — for use in lifespan where boot must not fail.

    Logs errors but returns None on failure so the API can still start.
    Search will degrade gracefully until backfill succeeds on a later boot.
    """
    try:
        return await backfill_fts5()
    except Exception as exc:  # noqa: BLE001 - backfill must never block boot
        logger.error(f"FTS5 backfill failed (will retry on next boot): {exc}")
        logger.exception(exc)
        return None
