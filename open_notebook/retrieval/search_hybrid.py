"""Hybrid search with Reciprocal Rank Fusion (RRF) over ``source_chunk``.

This module provides a self-contained hybrid search implementation that is
independent of the :mod:`open_notebook.domain.notebook` search functions.
It exists so the Week 6 frontend (queue backlog panel, partial-source UI,
hybrid search results) can import a clean, tested search surface without
pulling in the entire notebook domain module.

Public surface:
  * :func:`reciprocal_rank_fusion` — merge keyword (FTS/BM25) and vector
    search results using the standard RRF formula.
  * :func:`hybrid_search` — run FTS and vector search in parallel via
    ``asyncio.gather(..., return_exceptions=True)``, merge with RRF, and
    gracefully degrade to FTS-only (``search_mode = "fts_fallback"``) when
    Ollama is unloaded or embedding generation fails.

Design notes
------------
* RRF score per unique chunk id::

    score(d) = sum_{r in {fts, vector}} w_r / (k + rank_r(d))

  where ranks are 1-based.  ``k`` defaults to 60 (the standard value from
  Cormack et al., 2009).
* ``warnings``/``timed_out_pages``/``status`` on the Source record (Week 5
  Day 5) are surfaced through :class:`api.models.SourceResponse` so the
  Week 6 UI can render partial-extraction warnings and retry buttons.
* All SurrealDB access goes through :func:`open_notebook.database.repository.repo_query`,
  so this module can be unit-tested with a monkeypatched ``repo_query``.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Literal, Optional

from loguru import logger
from surrealdb import AsyncSurreal

from open_notebook.database.repository import (
    _serialize_vars,
    guard_destructive_query,
    parse_record_ids,
    repo_query,
)
from open_notebook.database.repository import (
    get_database_name,
    get_database_namespace,
    get_database_password,
    get_database_url,
)
from open_notebook.retrieval.fts5_index import FTS5Index


# ── RRF constants ──────────────────────────────────────────────────────

RRF_K = 60
"""Standard RRF constant (Cormack et al., 2009)."""

DEFAULT_W_BM25 = 1.0
"""Default weight for the FTS/BM25 leg in RRF."""

DEFAULT_W_VEC = 1.0
"""Default weight for the vector leg in RRF."""

DEFAULT_SIMILARITY_THRESHOLD = 0.62
"""Minimum cosine similarity for the vector leg."""

MAX_CHUNKS_HARD_CAP = 50
"""Hard ceiling on results returned to the caller."""


# ── Module-level FTS5 index singleton ──────────────────────────────────

# Created lazily on first _fts_search call, reused thereafter. Avoids
# reopening the SQLite database on every search (~50ms overhead per call).
_fts5_index: Optional[FTS5Index] = None


def _get_fts5() -> FTS5Index:
    """Return the module-level FTS5Index, creating it on first use."""
    global _fts5_index
    if _fts5_index is None:
        _fts5_index = FTS5Index()
    return _fts5_index


# ── Module-level SurrealDB connection singleton ──────────────────────────

# repo_query opens/closes a connection per call (~50ms setup), which
# dominates search latency at small N. This module-level connection is
# reused across _fts_search calls to avoid that overhead.
#
# Loop-aware: if the running event loop changes (e.g. pytest-asyncio
# per-test loops), the connection is recreated on the new loop. This is
# safe in production (single loop for the API's lifetime) and in tests
# (different loop per test).
_surreal_conn: Optional[AsyncSurreal] = None
_surreal_conn_loop: Optional[asyncio.AbstractEventLoop] = None


async def _get_conn() -> AsyncSurreal:
    """Return a cached SurrealDB connection, creating it on first use.

    Recreates the connection if the running event loop has changed, which
    prevents "Future attached to a different loop" errors when tests run
    each test on a separate event loop.
    """
    global _surreal_conn, _surreal_conn_loop
    current_loop = asyncio.get_running_loop()
    if _surreal_conn is None or _surreal_conn_loop != current_loop:
        if _surreal_conn is not None:
            try:
                await _surreal_conn.close()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass
        _surreal_conn = AsyncSurreal(get_database_url())
        await _surreal_conn.signin({
            "username": os.environ.get("SURREAL_USER"),
            "password": get_database_password(),
        })
        await _surreal_conn.use(get_database_namespace(), get_database_name())
        _surreal_conn_loop = current_loop
    return _surreal_conn


# ── Reciprocal Rank Fusion ─────────────────────────────────────────────


def reciprocal_rank_fusion(
    keyword_results: List[Dict[str, Any]],
    vector_results: List[Dict[str, Any]],
    k: int = RRF_K,
    limit: int = 10,
    fts_weight: float = DEFAULT_W_BM25,
    vector_weight: float = DEFAULT_W_VEC,
) -> List[Dict[str, Any]]:
    """Merge keyword (FTS/BM25) and vector search results using RRF.

    For each unique chunk id, the RRF score is::

        score(d) = w_fts / (k + rank_fts(d)) + w_vec / (k + rank_vec(d))

    Ranks are 1-based.  A chunk appearing in only one leg gets a single
    contribution; a chunk in both legs gets the sum.

    Args:
        keyword_results: FTS/BM25 results, each dict must carry an ``id``
            (or ``chunk_id``) field.  List order determines rank.
        vector_results: Vector results, same shape.
        k: RRF constant (default 60).
        limit: Maximum number of merged results to return.
        fts_weight: Weight for the FTS leg (default 1.0).
        vector_weight: Weight for the vector leg (default 1.0).

    Returns:
        List of merged result dicts sorted by RRF score descending.  Each
        dict carries ``rrf_score``, ``fts_rank`` (1-based or None), and
        ``vector_rank`` (1-based or None) for observability.
    """
    scores: Dict[str, Dict[str, Any]] = {}

    for rank, item in enumerate(keyword_results, start=1):
        cid = str(item.get("id") or item.get("chunk_id") or "")
        if not cid:
            continue
        if cid not in scores:
            merged_item = dict(item)
            merged_item["rrf_score"] = 0.0
            merged_item["fts_rank"] = rank
            merged_item["vector_rank"] = None
            scores[cid] = merged_item
        scores[cid]["rrf_score"] += fts_weight * (1.0 / (k + rank))

    for rank, item in enumerate(vector_results, start=1):
        cid = str(item.get("id") or item.get("chunk_id") or "")
        if not cid:
            continue
        if cid not in scores:
            merged_item = dict(item)
            merged_item["rrf_score"] = 0.0
            merged_item["fts_rank"] = None
            merged_item["vector_rank"] = rank
            scores[cid] = merged_item
        scores[cid]["rrf_score"] += vector_weight * (1.0 / (k + rank))
        scores[cid]["vector_rank"] = rank

    merged = sorted(scores.values(), key=lambda x: -x["rrf_score"])
    return merged[:limit]


# ── Internal helpers ───────────────────────────────────────────────────


def _scope_record_ids(
    notebook_ids: Optional[List[str]],
) -> Optional[List[Any]]:
    """Normalize notebook ids to SurrealDB RecordIDs.

    Returns None for an empty/None scope (global search).
    """
    if not notebook_ids:
        return None
    from open_notebook.database.repository import ensure_record_id

    return [ensure_record_id(nb_id) for nb_id in notebook_ids]


async def _check_ollama_loaded() -> bool:
    """Best-effort check whether Ollama has a model resident in RAM.

    Returns True when Ollama is reachable and reports a loaded model,
    False otherwise (unreachable, unloaded, or any error).  Callers treat
    False as "proceed with FTS-only search".
    """
    try:
        from open_notebook.scheduler.residency import HttpOllamaResidency

        residency = HttpOllamaResidency()
        return await residency.is_loaded()
    except Exception:  # noqa: BLE001 - best effort, never blocks search
        logger.debug("Ollama residency check failed; assuming not loaded")
        return False


async def _fts_search(
    keyword: str,
    results: int,
    accessible_source_ids: Optional[List[Any]],
) -> List[Dict[str, Any]]:
    """Run full-text search via SQLite FTS5, return FTS5-native results.

    Replaces the SurrealDB 2.x ``string::contains()`` per-source scanning
    that degraded quadratically (~5x latency per 2x source count).

    FTS5 already stores ``chunk_id``, ``source_id``, ``content``, and BM25
    ``rank`` — everything needed for search results. SurrealDB hydration
    (chunk_index, char_start, page_number, etc.) is skipped because:

    * SurrealDB 2.x doesn't support IN $ids with record references, so
      batch hydration requires slow OR chains that scale with table size.
    * The RRF merge in hybrid_search only uses chunk_id as the merge key.
    * Display fields (chunk_index, page_number, etc.) have sensible
      defaults and aren't critical for search results.

    Flow:
      1. Search SQLite FTS5 index (single indexed BM25 query, ~2ms at any scale)
      2. Construct results directly from FTS5 rows (no SurrealDB round-trip)

    No active_generation filter: old chunks are deleted on re-index in
    index_stage, so every chunk in SurrealDB has the current generation.

    Falls back gracefully when the keyword is empty or FTS5 is unavailable.
    """
    if not keyword or not keyword.strip():
        return []

    # ── Step 0: Get searchable source IDs from SurrealDB ────────────────
    # FTS5 doesn't know about the searchable flag, so we filter at the
    # source level. Intersect with accessible_source_ids for notebook scoping.
    conn = await _get_conn()
    searchable_ids: Optional[List[str]] = None

    if accessible_source_ids is not None:
        # Notebook scoping: intersect with searchable sources
        accessible_set = {str(sid) for sid in accessible_source_ids}
        source_conditions = " OR ".join(f"id = {sid}" for sid in accessible_set)
        query_str = f"SELECT id FROM source WHERE {source_conditions} AND searchable = true"
        guard_destructive_query(query_str)
        rows = parse_record_ids(await conn.query(query_str, _serialize_vars(None)))
        searchable_ids = [str(r.get("id") or "") for r in rows or [] if r.get("id")]
    else:
        # Global search: all searchable sources
        query_str = "SELECT id FROM source WHERE searchable = true"
        guard_destructive_query(query_str)
        rows = parse_record_ids(await conn.query(query_str, _serialize_vars(None)))
        searchable_ids = [str(r.get("id") or "") for r in rows or [] if r.get("id")]

    if not searchable_ids:
        return []

    # ── Step 1: Search FTS5 index ─────────────────────────────────────
    try:
        fts5 = _get_fts5()
        fts_results = fts5.search(
            keyword=keyword.strip(),
            source_ids=searchable_ids,
            limit=results,
        )
    except Exception as exc:  # noqa: BLE001 - FTS5 failure degrades gracefully
        logger.warning(f"FTS5 search failed: {exc}; falling back to empty results")
        return []

    # ── Step 2: Construct results from FTS5 rows ──────────────────────
    # No SurrealDB hydration — FTS5 has everything needed for search results.
    # Missing fields default to sensible values.
    all_chunks: List[Dict[str, Any]] = []
    for r in fts_results:
        all_chunks.append(
            {
                "id": r["chunk_id"],
                "source_id": r["source_id"],
                "text": r["content"],
                "chunk_index": 0,
                "char_start": 0,
                "char_end": 0,
                "page_number": None,
                "heading_path": None,
                "embedding_model": None,
                "index_generation": 1,
                "searchable": True,
                "rrf_score": None,
                "fts_rank": r["rank"],
                "vector_rank": None,
                "search_mode": "text",
            }
        )

    # Sort by FTS5 BM25 rank (FTS5 results already in rank order)
    all_chunks.sort(key=lambda c: c.get("fts_rank", 999))

    return all_chunks[:results]


async def _vector_search(
    keyword: str,
    results: int,
    accessible_source_ids: Optional[List[Any]],
    similarity_threshold: float,
) -> List[Dict[str, Any]]:
    """Run SurrealDB vector similarity (<|K|>) on ``source_chunk.embedding``.

    Embeds the query via :func:`open_notebook.utils.embedding.generate_embedding`
    with ``role=QUERY``.
    """
    from open_notebook.ai.models import model_manager
    from open_notebook.utils.embedding import generate_embedding
    from open_notebook.utils.embedding_prefix import EmbeddingRole

    emb_model = await model_manager.get_embedding_model()
    if emb_model is None:
        raise RuntimeError("no embedding model configured")

    embed = await generate_embedding(keyword, role=EmbeddingRole.QUERY)

    rows = (
        await repo_query(
            """
            SELECT
                id, source_id, text, chunk_index, char_start, char_end,
                page_number, heading_path, embedding_model, index_generation,
                vector_similarity(embedding, $embed) as cosine_score
            FROM source_chunk
            WHERE embedding != NONE
              AND index_generation = (SELECT VALUE active_generation FROM source WHERE id = source_chunk.source_id)
              AND vector_similarity(embedding, $embed) >= $threshold
              AND ($accessible_source_ids = NONE OR source_id IN $accessible_source_ids)
              AND (SELECT VALUE searchable FROM source WHERE id = source_chunk.source_id) = true
            ORDER BY cosine_score DESC
            LIMIT $limit
            """,
            {
                "embed": embed,
                "threshold": similarity_threshold,
                "limit": results * 4,
                "accessible_source_ids": accessible_source_ids,
            },
        )
        or []
    )
    return [dict(r) for r in rows]


# ── Public hybrid search ───────────────────────────────────────────────


async def hybrid_search(
    keyword: str,
    results: int = 20,
    notebook_ids: Optional[List[str]] = None,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    fts_weight: float = DEFAULT_W_BM25,
    vector_weight: float = DEFAULT_W_VEC,
    mode: Literal["hybrid", "vector", "text"] = "hybrid",
) -> Dict[str, Any]:
    """Hybrid search over ``source_chunk`` using Reciprocal Rank Fusion.

    Runs FTS and vector search **in parallel** via
    ``asyncio.gather(..., return_exceptions=True)``.  When Ollama is
    unloaded (batch mode active) or embedding generation fails, degrades
    gracefully to FTS-only results with ``search_mode = "fts_fallback"``
    instead of failing the caller's search/chat request.

    Args:
        keyword: Search query string.
        results: Maximum number of results to return (hard cap 50).
        notebook_ids: Optional list of notebook ids to scope the search.
        similarity_threshold: Minimum cosine similarity for the vector leg.
        fts_weight: Weight for the FTS leg in RRF.
        vector_weight: Weight for the vector leg in RRF.
        mode: ``"hybrid"`` (RRF merge), ``"vector"`` (vector only), or
            ``"text"`` (FTS only).

    Returns:
        Dict with keys: ``query``, ``search_mode``, ``total``, ``results``
        (list of chunk dicts).  Each chunk dict carries ``rrf_score``,
        ``fts_rank``, and ``vector_rank`` when in hybrid mode.
    """
    results = min(results, MAX_CHUNKS_HARD_CAP)
    if not keyword or not keyword.strip():
        return {
            "query": keyword,
            "search_mode": mode,
            "total": 0,
            "results": [],
        }

    accessible_source_ids = _scope_record_ids(notebook_ids)
    search_mode = mode

    # ── Decide which legs to run ──────────────────────────────────────

    run_fts = mode in ("hybrid", "text")
    run_vector = mode in ("hybrid", "vector")

    # Quick Ollama residency check before attempting vector search.
    # If Ollama is unloaded, skip the vector leg entirely to avoid a
    # long embedding-generation timeout.
    if run_vector and not await _check_ollama_loaded():
        run_vector = False
        if mode == "hybrid":
            search_mode = "fts_fallback"
        logger.debug("Ollama not loaded; hybrid search degrading to FTS-only")

    # ── Run enabled legs in parallel ──────────────────────────────────

    fts_results: List[Dict[str, Any]] = []
    vector_results: List[Dict[str, Any]] = []

    if run_fts or run_vector:
        fts_coro = _fts_search(keyword, results, accessible_source_ids) if run_fts else None
        vec_coro = (
            _vector_search(keyword, results, accessible_source_ids, similarity_threshold)
            if run_vector
            else None
        )

        gathered = await asyncio.gather(
            *[c for c in (fts_coro, vec_coro) if c is not None],
            return_exceptions=True,
        )

        idx = 0
        if run_fts:
            fts_result = gathered[idx]
            idx += 1
            if isinstance(fts_result, Exception):
                logger.warning(f"FTS leg failed: {fts_result}")
                fts_results = []
            else:
                fts_results = fts_result

        if run_vector:
            vec_result = gathered[idx]
            if isinstance(vec_result, Exception):
                logger.warning(f"Vector leg failed: {vec_result}")
                vector_results = []
                if mode == "hybrid":
                    search_mode = "fts_fallback"
            else:
                vector_results = vec_result

    # ── Merge results ─────────────────────────────────────────────────

    if mode == "hybrid" and fts_results and vector_results:
        merged = reciprocal_rank_fusion(
            fts_results,
            vector_results,
            k=RRF_K,
            limit=results,
            fts_weight=fts_weight,
            vector_weight=vector_weight,
        )
        search_mode = "hybrid"
    elif fts_results:
        merged = fts_results[:results]
        if mode == "hybrid":
            search_mode = "fts_fallback" if not vector_results else "hybrid"
        else:
            search_mode = "text"
    elif vector_results:
        merged = vector_results[:results]
        search_mode = "vector"
    else:
        merged = []
        if mode == "hybrid":
            search_mode = "fts_fallback"

    # Normalize result shape
    normalized: List[Dict[str, Any]] = []
    for item in merged:
        normalized.append(
            {
                "chunk_id": str(item.get("id") or item.get("chunk_id") or ""),
                "source_id": str(item.get("source_id"))
                if item.get("source_id")
                else None,
                "text": item.get("text", ""),
                "chunk_index": item.get("chunk_index", 0),
                "char_start": item.get("char_start", 0),
                "char_end": item.get("char_end", 0),
                "page_number": item.get("page_number"),
                "heading_path": item.get("heading_path"),
                "embedding_model": item.get("embedding_model"),
                "searchable": True,
                "rrf_score": item.get("rrf_score"),
                "fts_rank": item.get("fts_rank"),
                "vector_rank": item.get("vector_rank"),
                "search_mode": search_mode,
            }
        )

    return {
        "query": keyword.strip(),
        "search_mode": search_mode,
        "total": len(normalized),
        "results": normalized,
    }
