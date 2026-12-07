"""
Topic drift detection — Batch A.

Detects when a user's query has shifted topic compared to previous queries
in the same session. Uses embedding cosine similarity to measure semantic
drift between the current query and the most recent previous query.

When drift is detected, the Ask pipeline can:
- Rebuild context from scratch (don't carry over old search results)
- Signal the UI to show a "new topic detected" indicator
- Reset conversation memory boundaries
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, List, Optional

from loguru import logger

from open_notebook.ai.models import model_manager
from open_notebook.utils.embedding import generate_embedding
from open_notebook.utils.embedding_prefix import EmbeddingRole

# ── Constants ──────────────────────────────────────────────────────────────

# Cosine similarity threshold below which a query is considered "drifted"
# from the previous query. 0.70 means the new query must share at least
# ~70% semantic similarity with the previous one to be considered same-topic.
DRIFT_THRESHOLD = 0.70

# Maximum number of previous queries to keep in the drift window
DRIFT_WINDOW_SIZE = 5


@dataclass
class DriftResult:
    """Result of a topic drift check."""

    drifted: bool
    """Whether topic drift was detected."""

    similarity: float
    """Cosine similarity with the most recent previous query (0.0-1.0)."""

    previous_query: Optional[str]
    """The previous query text, if any."""

    threshold: float
    """The threshold used for the drift decision."""


# ── In-memory drift state (per session) ────────────────────────────────────

# In production this would be keyed by session_id and stored in SurrealDB.
# For now we keep a simple module-level dict keyed by session identifier.
_drift_state: dict[str, dict[str, Any]] = {}
_drift_lock = __import__("threading").RLock()


def _session_key(session_id: Optional[str]) -> str:
    return session_id or "__global__"


def _embedding_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two embedding vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0

    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))

    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0

    return dot / (norm_a * norm_b)


async def _embed_text(text: str) -> List[float]:
    """Generate an embedding for text using the query role."""
    emb = await generate_embedding(text, role=EmbeddingRole.QUERY)
    # generate_embedding returns a list of floats
    return list(emb)


def _get_session_state(session_id: Optional[str]) -> dict[str, Any]:
    """Get or create drift state for a session."""
    key = _session_key(session_id)
    with _drift_lock:
        if key not in _drift_state:
            _drift_state[key] = {
                "queries": [],  # list of {"query": str, "embedding": List[float]}
            }
        return _drift_state[key]


async def check_topic_drift(
    current_query: str,
    session_id: Optional[str] = None,
    threshold: float = DRIFT_THRESHOLD,
) -> DriftResult:
    """
    Check whether the current query represents a topic drift from previous
    queries in the same session.

    Args:
        current_query: The new user query.
        session_id: Optional session identifier for scoped drift tracking.
        threshold: Cosine similarity threshold (0.0-1.0). Below this = drift.

    Returns:
        DriftResult with drifted flag, similarity score, and previous query.
    """
    if not current_query or not current_query.strip():
        return DriftResult(
            drifted=False,
            similarity=1.0,
            previous_query=None,
            threshold=threshold,
        )

    state = _get_session_state(session_id)
    queries = state["queries"]

    if not queries:
        # First query in session — no drift possible
        embedding = await _embed_text(current_query)
        queries.append(
            {"query": current_query.strip(), "embedding": embedding}
        )
        # Trim to window size
        if len(queries) > DRIFT_WINDOW_SIZE:
            queries.pop(0)
        return DriftResult(
            drifted=False,
            similarity=1.0,
            previous_query=None,
            threshold=threshold,
        )

    # Embed current query and compare with most recent previous
    current_embedding = await _embed_text(current_query)
    previous = queries[-1]
    previous_embedding = previous["embedding"]

    similarity = _embedding_similarity(current_embedding, previous_embedding)
    drifted = similarity < threshold

    # Record current query regardless of drift
    queries.append(
        {"query": current_query.strip(), "embedding": current_embedding}
    )
    if len(queries) > DRIFT_WINDOW_SIZE:
        queries.pop(0)

    logger.debug(
        f"Topic drift check: similarity={similarity:.3f} "
        f"threshold={threshold} drifted={drifted} "
        f"prev='{previous['query'][:50]}...' "
        f"curr='{current_query[:50]}...'"
    )

    return DriftResult(
        drifted=drifted,
        similarity=similarity,
        previous_query=previous["query"],
        threshold=threshold,
    )


def reset_drift_state(session_id: Optional[str] = None) -> None:
    """Reset drift tracking for a session (e.g., on new conversation)."""
    key = _session_key(session_id)
    with _drift_lock:
        _drift_state.pop(key, None)


def get_drift_history(session_id: Optional[str] = None) -> List[dict[str, Any]]:
    """Return the drift history for a session (for debugging/observability)."""
    key = _session_key(session_id)
    with _drift_lock:
        state = _drift_state.get(key, {"queries": []})
        return [
            {"query": q["query"]} for q in state["queries"]
        ]
