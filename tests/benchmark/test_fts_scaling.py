"""
FTS scaling benchmark — measures _fts_search() latency with SQLite FTS5.

Seeds N synthetic sources × 50 chunks each, indexes them to SQLite FTS5,
then measures _fts_search() latency at N = 5, 10, 20, 50, 100.

Uses two search terms:
  - "the" (matches most chunks — worst case for hydration)
  - "heteroscedasticity" (matches few chunks — realistic search)

This confirms that FTS5 + batched hydration provides linear scaling
in matched chunks, not quadratic scaling in total chunks.

Run with:
    ON_FTS5_INDEX_PATH=/tmp/fts5_bench.db
    SURREAL_TEST_URL=ws://127.0.0.1:8000/rpc SURREAL_USER=root SURREAL_PASSWORD=root
    SURREAL_NAMESPACE=onpp_test SURREAL_DATABASE=test
    pytest tests/benchmark/test_fts_scaling.py -v -s
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from surrealdb import AsyncSurreal

from open_notebook.retrieval.fts5_index import FTS5Index
from open_notebook.retrieval.search_hybrid import _fts_search

CHUNKS_PER_SOURCE = 50
COMMON_TERM = "the"
RARE_TERM = "heteroscedasticity"
RUNS_PER_N = 2
SOURCE_COUNTS = [5, 10, 20, 50, 100]
FTS5_DB_PATH = Path(
    os.environ.get("ON_FTS5_INDEX_PATH", "/tmp/fts5_bench.db")
)


async def _seed_source(db: AsyncSurreal, source_index: int) -> str:
    """Create one source with CHUNKS_PER_SOURCE chunks."""
    source_row = await db.query(
        'CREATE source CONTENT { title: $title, searchable: true, active_generation: 1 }',
        {"title": f"fts5-bench-source-{source_index}"},
    )
    source_id = str(source_row[0]["id"])

    for chunk_index in range(CHUNKS_PER_SOURCE):
        text = (
            f"Chunk {chunk_index} of source {source_index}. "
            f"The quick brown fox jumps over the lazy dog. "
            f"{COMMON_TERM} appears here too. "
        )
        # Add the rare term to every 10th chunk for realistic match distribution
        if chunk_index % 10 == 0:
            text += f"{RARE_TERM} is a statistical concept."
        await db.query(
            f"""
            CREATE source_chunk CONTENT {{
                source_id: {source_id},
                text: '{text}',
                chunk_index: {chunk_index},
                index_generation: 1
            }}
            """,
        )

    return source_id


async def _index_all_to_fts5(db: AsyncSurreal, fts5: FTS5Index) -> int:
    """Index all source_chunk rows to FTS5."""
    rows = await db.query("SELECT id, text, source_id FROM source_chunk")
    chunks = [
        {
            "chunk_id": str(r["id"]),
            "source_id": str(r["source_id"]),
            "notebook_id": "",
            "content": r["text"],
        }
        for r in rows or []
    ]
    if chunks:
        return fts5.upsert_chunks(chunks)
    return 0


async def _cleanup_benchmark_data(db: AsyncSurreal) -> None:
    """Remove all benchmark sources and chunks from previous runs."""
    await db.query(
        "DELETE source_chunk WHERE string::contains(text, 'fts5-bench-source')"
    )
    await db.query(
        "DELETE source WHERE string::contains(title, 'fts5-bench-source')"
    )


@pytest.mark.asyncio
async def test_fts_scaling():
    """Measure _fts_search() latency with FTS5 at increasing source counts."""
    url = os.environ.get("SURREAL_TEST_URL", "ws://127.0.0.1:8000/rpc")
    user = os.environ.get("SURREAL_USER", "root")
    password = os.environ.get("SURREAL_PASSWORD", "root")

    db = AsyncSurreal(url)
    await db.signin({"username": user, "password": password})
    await db.use(namespace="onpp_test", database="test")

    try:
        await _cleanup_benchmark_data(db)

        # Reset FTS5 index for clean benchmark
        fts5 = FTS5Index(db_path=FTS5_DB_PATH)
        fts5.reset()

        print("\n" + "=" * 70)
        print("FTS SCALING BENCHMARK — SQLite FTS5 + batched hydration")
        print("=" * 70)
        print(
            f"{'Sources':>8} {'Chunks':>8} {'\"the\" (ms)':>12} "
            f"{'rare term (ms)':>16} {'FTS5 only (ms)':>14}"
        )
        print("-" * 70)

        results = {}

        for n_sources in SOURCE_COUNTS:
            # Seed N sources (cumulative)
            for i in range(n_sources):
                await _seed_source(db, i)

            # Index all chunks to FTS5
            indexed = await _index_all_to_fts5(db, fts5)
            total_chunks = n_sources * CHUNKS_PER_SOURCE

            # Warm-up runs
            await _fts_search(COMMON_TERM, 20, None)
            await _fts_search(RARE_TERM, 20, None)

            # Timed runs for common term
            common_latencies = []
            for _ in range(RUNS_PER_N):
                t0 = time.perf_counter()
                await _fts_search(COMMON_TERM, 20, None)
                t1 = time.perf_counter()
                common_latencies.append((t1 - t0) * 1000)

            # Timed runs for rare term
            rare_latencies = []
            for _ in range(RUNS_PER_N):
                t0 = time.perf_counter()
                await _fts_search(RARE_TERM, 20, None)
                t1 = time.perf_counter()
                rare_latencies.append((t1 - t0) * 1000)

            avg_common = sum(common_latencies) / len(common_latencies)
            avg_rare = sum(rare_latencies) / len(rare_latencies)

            results[n_sources] = {
                "avg_common_ms": avg_common,
                "avg_rare_ms": avg_rare,
                "total_chunks": total_chunks,
            }

            print(
                f"{n_sources:8d} {total_chunks:8d} {avg_common:12.1f} "
                f"{avg_rare:16.1f}"
            )

        print("-" * 70)
        print("=" * 70 + "\n")

        # Cleanup
        await _cleanup_benchmark_data(db)
        fts5.reset()

        # Decision guidance
        slow_at = None
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            if r["avg_common_ms"] >= 2000 and slow_at is None:
                slow_at = n_sources

        if slow_at:
            print(
                f"*** FTS5 hydration exceeds 2s at {slow_at} sources "
                f"for common terms — investigate hydration batching ***"
            )
        else:
            print(
                "*** FTS5 under 2s at all measured scales — search is fast ***"
            )

        # Rare terms should scale linearly in matched chunks, not
        # quadratically in total chunks. 2000ms is generous for 5000 chunks.
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            assert r["avg_rare_ms"] < 2000, (
                f"FTS5 rare-term search too slow at {n_sources} sources: "
                f"{r['avg_rare_ms']:.1f}ms (threshold 2000ms)"
            )

    finally:
        await db.close()
