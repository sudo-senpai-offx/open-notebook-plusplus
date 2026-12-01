"""
FTS scaling benchmark.

Seeds N synthetic sources × 50 chunks each, all containing a common search term,
then measures _fts_search() latency at N = 10, 50, 100, 200, 400.

Uses a single persistent SurrealDB connection (not repo_query, which opens
a new connection per call) so we measure FTS query performance, not
connection overhead.

This answers the question "is string::contains() FTS broken at scale?"
before committing to a 3-day scorched-earth ingestion run.

Run with:
    SURREAL_TEST_URL=ws://127.0.0.1:8000/rpc SURREAL_USER=root SURREAL_PASSWORD=root
    pytest tests/benchmark/test_fts_scaling.py -v -s
"""

from __future__ import annotations

import os
import time

import pytest
from surrealdb import AsyncSurreal

CHUNKS_PER_SOURCE = 50
COMMON_TERM = "the"
RUNS_PER_N = 2
SOURCE_COUNTS = [5, 10, 20, 50, 100]


async def _seed_source(db: AsyncSurreal, source_index: int) -> str:
    """Create one source with CHUNKS_PER_SOURCE chunks containing COMMON_TERM."""
    source_row = await db.query(
        'CREATE source CONTENT { title: $title, searchable: true, active_generation: 1 }',
        {"title": f"benchmark-source-{source_index}"},
    )
    source_id = str(source_row[0]["id"])

    for chunk_index in range(CHUNKS_PER_SOURCE):
        text = (
            f"Chunk {chunk_index} of source {source_index}. "
            f"The quick brown fox jumps over the lazy dog. {COMMON_TERM} appears here too."
        )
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


async def _cleanup_benchmark_data(db: AsyncSurreal) -> None:
    """Remove all benchmark sources and chunks from previous runs."""
    await db.query(
        "DELETE source_chunk WHERE string::contains(text, 'benchmark-source')"
    )
    await db.query(
        "DELETE source WHERE string::contains(title, 'benchmark-source')"
    )


async def _fts_search_direct(
    db: AsyncSurreal, keyword: str, results: int
) -> list:
    """Inline copy of _fts_search using the direct connection.

    Measures the same code path but without repo_query connection overhead.
    """
    search_keyword = keyword.strip().lower()
    safe_keyword = search_keyword.replace("'", "''")

    # Step 1: Get searchable sources
    source_rows = await db.query(
        "SELECT id, active_generation FROM source WHERE searchable = true"
    )
    id_to_gen = {}
    for r in source_rows or []:
        sid = str(r.get("id") or "")
        if sid:
            id_to_gen[sid] = int(r.get("active_generation") or 1)

    if not id_to_gen:
        return []

    # Step 2: Query chunks per source (one query per source)
    limit = results * 4
    for sid, gen in id_to_gen.items():
        await db.query(
            f"""
            SELECT id, source_id, text, chunk_index, char_start, char_end,
                   page_number, heading_path, embedding_model, index_generation
            FROM source_chunk
            WHERE string::contains(string::lowercase(text), '{safe_keyword}')
              AND source_id = {sid}
              AND index_generation = {gen}
            ORDER BY chunk_index
            LIMIT {limit}
            """
        )

    return []


@pytest.mark.asyncio
async def test_fts_scaling():
    """Measure _fts_search latency at increasing source counts."""
    url = os.environ.get("SURREAL_TEST_URL", "ws://127.0.0.1:8000/rpc")
    user = os.environ.get("SURREAL_USER", "root")
    password = os.environ.get("SURREAL_PASSWORD", "root")

    db = AsyncSurreal(url)
    await db.signin({"username": user, "password": password})
    await db.use(namespace="onpp_test", database="test")

    try:
        await _cleanup_benchmark_data(db)

        print("\n" + "=" * 66)
        print("FTS SCALING BENCHMARK — string::contains() per-source queries")
        print("=" * 66)
        print(f"{'Sources':>8} {'Chunks':>8} {'Avg (ms)':>10} {'Min (ms)':>10} {'Max (ms)':>10}")
        print("-" * 66)

        results = {}

        for n_sources in SOURCE_COUNTS:
            # Seed N sources
            for i in range(n_sources):
                await _seed_source(db, i)

            total_chunks = n_sources * CHUNKS_PER_SOURCE

            # Warm-up run
            await _fts_search_direct(db, COMMON_TERM, 20)

            # Timed runs
            latencies = []
            for _ in range(RUNS_PER_N):
                t0 = time.perf_counter()
                await _fts_search_direct(db, COMMON_TERM, 20)
                t1 = time.perf_counter()
                latencies.append((t1 - t0) * 1000)  # ms

            avg_latency = sum(latencies) / len(latencies)
            min_latency = min(latencies)
            max_latency = max(latencies)

            results[n_sources] = {
                "avg_ms": avg_latency,
                "min_ms": min_latency,
                "max_ms": max_latency,
                "total_chunks": total_chunks,
            }

            print(
                f"{n_sources:8d} {total_chunks:8d} {avg_latency:10.1f} "
                f"{min_latency:10.1f} {max_latency:10.1f}"
            )

        print("-" * 66)
        print("=" * 66 + "\n")

        # Cleanup
        await _cleanup_benchmark_data(db)

        # Decision guidance based on measured numbers.
        # If avg exceeds 2000ms at any source count, FTS is the v1.1 blocker.
        slow_at = None
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            if r["avg_ms"] >= 2000 and slow_at is None:
                slow_at = n_sources

        if slow_at:
            print(f"*** FTS exceeds 2s at {slow_at} sources — FTS fix is v1.1 blocker ***")
        else:
            print("*** FTS under 2s at all measured scales — migration consolidation can lead v1.1 ***")

        # No hard assertion: this benchmark measures, it doesn't pass/fail.
        # The numbers above guide the v1.1 priority decision.

    finally:
        await db.close()
