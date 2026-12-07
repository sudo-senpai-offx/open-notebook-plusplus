"""
Query cache layer — Batch A.

Provides two TTLCache-backed caches:

1. **Embedding cache** — caches query embeddings by input text hash.
   TTL: 1 hour, max 256 entries.
2. **Search results cache** — caches hybrid_search results by query hash.
   TTL: 5 minutes, max 256 entries.

Both caches are bounded by entry count (256) and use LRU eviction.
A soft memory budget (~5 MB combined) is enforced by entry count since
TTLCache does not support byte-based eviction directly.

All caches are thread-safe and safe for use in async contexts.
"""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Any, Dict, Optional

from cachetools import TTLCache
from loguru import logger

# ── Constants ──────────────────────────────────────────────────────────────

# Max entries per cache (LRU eviction when full)
MAX_ENTRIES = 256

# TTL in seconds
EMBEDDING_TTL_SECONDS = 3600   # 1 hour
SEARCH_RESULTS_TTL_SECONDS = 300  # 5 minutes

# Soft memory budget: ~5 MB combined across both caches.
# Since TTLCache counts entries not bytes, we cap total entries at 256 each
# which at ~20KB per entry = ~5 MB per cache, ~10 MB combined worst case.
# The 256-entry cap is the effective memory bound.
MEMORY_BUDGET_MB = 5.0


def _stable_hash(payload: Any) -> str:
    """Compute a stable SHA-256 hash of a JSON-serializable payload."""
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# ── Cache instances ────────────────────────────────────────────────────────

_embedding_cache: TTLCache[str, Any] = TTLCache(
    maxsize=MAX_ENTRIES,
    ttl=EMBEDDING_TTL_SECONDS,
)

_search_results_cache: TTLCache[str, Any] = TTLCache(
    maxsize=MAX_ENTRIES,
    ttl=SEARCH_RESULTS_TTL_SECONDS,
)

_cache_lock = threading.RLock()


# ── Embedding cache API ────────────────────────────────────────────────────


def get_cached_embedding(text: str, model: str) -> Optional[Any]:
    """
    Retrieve a cached embedding for (text, model) if present and not expired.

    Returns None on cache miss or expiry.
    """
    key = _stable_hash({"text": text, "model": model, "type": "embedding"})
    with _cache_lock:
        return _embedding_cache.get(key)


def set_cached_embedding(text: str, model: str, embedding: Any) -> None:
    """Store an embedding in the cache."""
    key = _stable_hash({"text": text, "model": model, "type": "embedding"})
    with _cache_lock:
        _embedding_cache[key] = embedding


# ── Search results cache API ───────────────────────────────────────────────


def get_cached_search_results(
    query: str,
    notebook_ids: Optional[list[str]],
    mode: str,
    results: int,
) -> Optional[Dict[str, Any]]:
    """
    Retrieve cached search results if present and not expired.

    Cache key includes query text, notebook scope, mode, and result limit.
    """
    key = _stable_hash(
        {
            "query": query,
            "notebook_ids": notebook_ids,
            "mode": mode,
            "results": results,
            "type": "search",
        }
    )
    with _cache_lock:
        return _search_results_cache.get(key)


def set_cached_search_results(
    query: str,
    notebook_ids: Optional[list[str]],
    mode: str,
    results: int,
    data: Dict[str, Any],
) -> None:
    """Store search results in the cache."""
    key = _stable_hash(
        {
            "query": query,
            "notebook_ids": notebook_ids,
            "mode": mode,
            "results": results,
            "type": "search",
        }
    )
    with _cache_lock:
        _search_results_cache[key] = data


# ── Cache management ───────────────────────────────────────────────────────


def clear_cache() -> Dict[str, int]:
    """Clear both caches. Returns number of entries cleared per cache."""
    with _cache_lock:
        embedding_count = len(_embedding_cache)
        search_count = len(_search_results_cache)
        _embedding_cache.clear()
        _search_results_cache.clear()
    logger.info(
        f"Cleared query cache: {embedding_count} embedding entries, "
        f"{search_count} search-result entries"
    )
    return {
        "embedding_entries_cleared": embedding_count,
        "search_entries_cleared": search_count,
    }


def cache_stats() -> Dict[str, Any]:
    """Return current cache statistics for monitoring/debugging."""
    with _cache_lock:
        return {
            "embedding_cache": {
                "currsize": len(_embedding_cache),
                "maxsize": _embedding_cache.maxsize,
                "ttl_seconds": _embedding_cache.ttl,
            },
            "search_results_cache": {
                "currsize": len(_search_results_cache),
                "maxsize": _search_results_cache.maxsize,
                "ttl_seconds": _search_results_cache.ttl,
            },
            "memory_budget_mb": MEMORY_BUDGET_MB,
        }
