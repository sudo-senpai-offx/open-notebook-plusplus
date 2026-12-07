"""
Session management domain models.

SessionStack — groups multiple ON++ chat sessions together, either under a
notebook or standalone (knowledge base, podcast, mini-training, etc.).
SessionCounter — tracks context metrics per session per provider.
SessionSeries — tracks provider session series for context offloading/progression.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, List, Optional

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.exceptions import DatabaseOperationError, InvalidInputError


class SessionStack(ObjectModel):
    """
    A stack of ON++ chat sessions grouped together.

    A stack can be:
    - notebook-related: sessions within a specific notebook (embedding,
      processing, transformation, insight generation, session chat)
    - standalone: knowledge base, SST/TTS/podcasts, mini-training,
      social media content feeding, transformations, playground,
      analytics/analysis/progress

    Each notebook has a single default session spawned on creation;
    additional sessions can be spawned of the same or different types,
    with concurrency and performance tweaks, and their intrinsic session
    behavior.
    """

    table_name: ClassVar[str] = "session_stack"

    notebook_id: Optional[str] = None  # None for standalone stacks
    stack_type: str = "notebook"  # notebook, knowledge_base, podcast,
                                  # mini_training, transformation, playground,
                                  # analytics, social_media
    default_session_id: Optional[str] = None  # The active/default session
    high_priority: bool = False  # Barred from auto-compaction
    priority_timeout_days: int = 30  # Days before auto-compaction applies


class SessionCounter(ObjectModel):
    """
    Tracks context metrics per session per provider.

    Updated in realtime as messages are added/edited. Provides full
    provider-specific metrics including reasoning tokens, cost estimates,
    and per-provider breakdowns.
    """

    table_name: ClassVar[str] = "session_counter"

    session_id: str
    provider_id: str  # deepseek-web, google-ai-mode, duck-ai, ollama
    token_count: int = 0
    reasoning_tokens: int = 0
    estimated_cost: float = 0.0
    total_messages: int = 0
    provider_specific_metrics: dict = {}  # Provider-specific breakdown
    last_updated: Optional[datetime] = None

    @classmethod
    async def get_or_create(
        cls, session_id: str, provider_id: str
    ) -> "SessionCounter":
        """Get existing counter or create a new one."""
        rows = await repo_query(
            "SELECT * FROM session_counter WHERE session_id = $sid AND provider_id = $pid",
            {"sid": ensure_record_id(session_id), "pid": provider_id},
        )
        if rows:
            return cls(**rows[0])
        counter = cls(session_id=session_id, provider_id=provider_id,
                       last_updated=datetime.now(timezone.utc))
        await counter.save()
        return counter


class SessionSeries(ObjectModel):
    """
    Tracks provider session series for context offloading/progression.

    When a session reaches a provider's context limit, a new session is
    created carrying over the compacted context. The former session is
    then deleted from the provider side. Each link in the series records
    the provider session ID and order.
    """

    table_name: ClassVar[str] = "session_series"

    session_id: str
    provider_id: str  # deepseek-web, google-ai-mode, duck-ai, ollama
    provider_session_id: str  # The session ID on the provider side
    series_order: int = 0  # Order in the series (0 = first session)
    is_active: bool = True
    offloaded_at: Optional[datetime] = None  # When context was offloaded
    previous_session_id: Optional[str] = None  # Previous session in series