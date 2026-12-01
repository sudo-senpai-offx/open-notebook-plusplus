"""
Nightly FTS5 reconciliation job.

Prevents silent drift between SurrealDB (primary store) and SQLite FTS5
(search index). Three failure modes cause drift:

1. **Direct DB delete** — admin script, manual SQL, migration drops sources,
   bypasses the Python `Source.delete()` cleanup path.
2. **Failed upsert in index_stage** — FTS5 failure doesn't fail indexing
   (by design), so FTS5 can lag behind SurrealDB.
3. **Crashed delete** — process killed mid-delete: SurrealDB row gone,
   FTS5 entry remains.

Orphans cause silent wrong results: FTS5 returns chunk_ids that don't exist
in SurrealDB, hydration returns fewer records than expected, search looks
incomplete without an error.

This job runs nightly via APScheduler. It:
- Deletes FTS5 entries for chunks no longer in SurrealDB (orphans)
- Reindexes SurrealDB chunks missing from FTS5 (missing)

Safe to run on every schedule — idempotent, no data loss beyond FTS5 index
(which is always rebuildable from SurrealDB).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Set

from loguru import logger

from open_notebook.database.repository import repo_query
from open_notebook.retrieval.fts5_index import FTS5Index

# Batch size for reconciliation reindexing.
RECONCILE_BATCH_SIZE = 500


def _get_fts5_chunk_ids(fts5: FTS5Index) -> Set[str]:
    """Return all chunk_ids currently in the FTS5 index."""
    fts5.initialize()
    conn = fts5._connect()
    rows = conn.execute("SELECT chunk_id FROM chunk_fts").fetchall()
    return {str(row["chunk_id"]) for row in rows}


async def _get_surreal_chunk_ids() -> Set[str]:
    """Return all chunk_ids currently in SurrealDB."""
    rows = await repo_query("SELECT id FROM source_chunk")
    return {str(r.get("id", "")) for r in rows or []}


async def _fetch_chunks_for_reindex(chunk_ids: List[str]) -> List[Dict[str, Any]]:
    """Fetch chunk records from SurrealDB for reindexing."""
    if not chunk_ids:
        return []

    # SurrealDB doesn't support IN $ids with record references, so chunk
    # in batches and use OR chains.
    results: List[Dict[str, Any]] = []
    for i in range(0, len(chunk_ids), RECONCILE_BATCH_SIZE):
        batch = chunk_ids[i : i + RECONCILE_BATCH_SIZE]
        conditions = " OR ".join(f"id = {cid}" for cid in batch)
        rows = await repo_query(
            f"""
            SELECT id, source_id, text, notebook_id
            FROM source_chunk
            WHERE {conditions}
            """
        )
        for r in rows or []:
            results.append(
                {
                    "chunk_id": str(r.get("id", "")),
                    "source_id": str(r.get("source_id", "")),
                    "notebook_id": str(r.get("notebook_id", "")),
                    "content": r.get("text", ""),
                }
            )
    return results


async def reconcile_fts5() -> Dict[str, int]:
    """Reconcile FTS5 index against SurrealDB truth.

    Returns a dict with keys: orphaned_deleted, missing_inserted,
    fts5_total, surreal_total.

    Safe to run on every schedule — idempotent, no data loss beyond FTS5
    (which is always rebuildable from SurrealDB).
    """
    fts5 = FTS5Index()

    fts5_ids = _get_fts5_chunk_ids(fts5)
    surreal_ids = await _get_surreal_chunk_ids()

    orphans = fts5_ids - surreal_ids  # in FTS5 but not in SurrealDB
    missing = surreal_ids - fts5_ids  # in SurrealDB but not in FTS5

    orphan_count = 0
    if orphans:
        orphan_count = fts5.delete_batch(list(orphans))
        logger.warning(
            f"FTS5 reconcile: deleted {orphan_count} orphaned entries "
            f"(in FTS5, not in SurrealDB)"
        )

    missing_count = 0
    if missing:
        missing_list = list(missing)
        chunks = await _fetch_chunks_for_reindex(missing_list)
        if chunks:
            missing_count = fts5.upsert_chunks(chunks)
            logger.warning(
                f"FTS5 reconcile: reindexed {missing_count} missing chunks "
                f"(in SurrealDB, not in FTS5)"
            )

    logger.info(
        f"FTS5 reconcile complete: {orphan_count} orphans cleaned, "
        f"{missing_count} missing reindexed "
        f"(FTS5={len(fts5_ids)}, SurrealDB={len(surreal_ids)})"
    )

    return {
        "orphaned_deleted": orphan_count,
        "missing_inserted": missing_count,
        "fts5_total": len(fts5_ids),
        "surreal_total": len(surreal_ids),
    }


async def reconcile_fts5_safe() -> Optional[Dict[str, int]]:
    """Wrapper that never raises — for scheduler use.

    Logs errors but returns None on failure so the scheduler stays alive.
    """
    try:
        return await reconcile_fts5()
    except Exception as exc:  # noqa: BLE001 - reconcile must never kill scheduler
        logger.error(f"FTS5 reconcile failed (will retry next run): {exc}")
        logger.exception(exc)
        return None
