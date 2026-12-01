"""
FTS scaling benchmark — measures _fts_search() latency with SQLite FTS5.

Seeds N synthetic sources × 50 chunks each, indexes them to SQLite FTS5,
then measures _fts_search() latency at N = 5, 10, 20, 50, 100.

FTS5-native: results constructed directly from FTS5 rows (chunk_id,
source_id, content, BM25 rank) with no SurrealDB hydration. Sub-millisecond
at any scale. Each timing run asserts results are non-empty so the benchmark
never measures an empty index.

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
RUNS_PER_N = 3
SOURCE_COUNTS = [5, 10, 20, 50, 100]
FTS5_DB_PATH = Path(
    os.environ.get("ON_FTS5_INDEX_PATH", "/tmp/fts5_bench.db")
)


def _get_fts5_bench() -> FTS5Index:
    """Return an FTS5Index instance for benchmark FTS5-only timing.

    Uses a separate instance from the module-level singleton in
    search_hybrid so FTS5-only timing isn't contaminated by the
    SurrealDB connection that singleton holds open.
    """
    return FTS5Index(db_path=FTS5_DB_PATH)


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
    """Measure _fts_search() latency with FTS5 at increasing source counts.

    FTS5-native approach: results constructed directly from FTS5 rows,
    no SurrealDB hydration. Expected: sub-millisecond to single-digit
    millisecond at all scales.
    """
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
        print("FTS SCALING BENCHMARK — SQLite FTS5-native (no SurrealDB hydration)")
        print("=" * 70)
        print(
            f"{'Sources':>8} {'Chunks':>8} {'Avg (ms)':>10} "
            f"{'Min (ms)':>10} {'Max (ms)':>10} {'FTS5-only (ms)':>14} {'Overhead (ms)':>14}"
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

            # Warm-up runs (establish SQLite connection)
            await _fts_search(COMMON_TERM, 20, None)
            await _fts_search(RARE_TERM, 20, None)

            # Timed runs for common term
            latencies = []
            fts5_only_latencies = []
            for _ in range(RUNS_PER_N):
                # Full-path timing: _fts_search (searchable_ids query + FTS5 lookup)
                t0 = time.perf_counter()
                full_results = await _fts_search(COMMON_TERM, 20, None)
                t_full = time.perf_counter()
                latencies.append((t_full - t0) * 1000)

                # Correctness assertion: benchmark must measure real results, not empty queries
                assert len(full_results) > 0, (
                    f"FTS5 search returned empty results at {n_sources} sources "
                    f"(n_sources={n_sources}, total_chunks={total_chunks}) — "
                    f"benchmark measured nothing"
                )

                # FTS5-only timing (bypasses SurrealDB searchable_ids query)
                fts5 = _get_fts5_bench()
                t0 = time.perf_counter()
                fts5_only_results = fts5.search(COMMON_TERM, None, 20)
                t1 = time.perf_counter()
                fts5_only_latencies.append((t1 - t0) * 1000)
                assert len(fts5_only_results) > 0, (
                    f"FTS5-only search returned empty results at {n_sources} sources"
                )

            avg_latency = sum(latencies) / len(latencies)
            min_latency = min(latencies)
            max_latency = max(latencies)

            avg_fts5_only = sum(fts5_only_latencies) / len(fts5_only_latencies)
            min_fts5_only = min(fts5_only_latencies)
            max_fts5_only = max(fts5_only_latencies)

            results[n_sources] = {
                "avg_ms": avg_latency,
                "min_ms": min_latency,
                "max_ms": max_latency,
                "avg_fts5_only_ms": avg_fts5_only,
                "min_fts5_only_ms": min_fts5_only,
                "max_fts5_only_ms": max_fts5_only,
                "hydration_overhead_ms": avg_latency - avg_fts5_only,
                "total_chunks": total_chunks,
            }

            print(
                f"{n_sources:8d} {total_chunks:8d} {avg_latency:10.2f} "
                f"{min_latency:10.2f} {max_latency:10.2f} "
                f"{avg_fts5_only:10.2f} {avg_latency - avg_fts5_only:10.2f}"
            )

        print("-" * 70)
        print("=" * 70 + "\n")
        print(
            f"{'Sources':>8} {'Full-path avg (ms)':>18} "
            f"{'FTS5-only avg (ms)':>18} {'Overhead (ms)':>14}"
        )
        print("-" * 70)
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            print(
                f"{n_sources:8d} {r['avg_ms']:18.2f} "
                f"{r['avg_fts5_only_ms']:18.2f} {r['hydration_overhead_ms']:14.2f}"
            )

        # Cleanup
        await _cleanup_benchmark_data(db)
        fts5.reset()

        # Decision guidance: FTS5-native should be <50ms at all scales
        slow_at = None
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            if r["avg_ms"] >= 50 and slow_at is None:
                slow_at = n_sources

        if slow_at:
            print(
                f"*** FTS5 exceeds 50ms at {slow_at} sources — investigate overhead ***"
            )
        else:
            print("*** FTS5 under 50ms at all measured scales — search is fast ***")

        # Assertion: FTS5 full-path must be under 100ms at all scales
        for n_sources in SOURCE_COUNTS:
            r = results[n_sources]
            assert r["avg_ms"] < 100, (
                f"FTS5 search too slow at {n_sources} sources: "
                f"{r['avg_ms']:.1f}ms (threshold 100ms)"
            )

    finally:
        await db.close()
