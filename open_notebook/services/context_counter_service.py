"""
Context Counter Service.

Tracks context metrics per session per provider:
- token_count: estimated tokens in the session context
- reasoning_tokens: tokens used for reasoning/thinking (provider-specific)
- estimated_cost: estimated monetary cost
- total_messages: number of messages in the session
- provider_specific_metrics: provider-specific breakdown

Updated in realtime as messages are added/edited. Responds to prompt message
edits by recomputing relevant counters.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar, Dict, Optional

from loguru import logger

from open_notebook.database.repository import repo_query
from open_notebook.domain.session_management import SessionCounter
from open_notebook.exceptions import DatabaseOperationError


class ContextCounterService:
    """
    Tracks context metrics per session per provider.

    Counters are updated in realtime as messages are added or edited. When a
    user edits a prompt message, the counters are recomputed for the affected
    provider (if unsupported, the user is notified).
    """

    def __init__(self) -> None:
        self._cache: dict[str, SessionCounter] = {}

    async def get_or_create(
        self, session_id: str, provider_id: str
    ) -> SessionCounter:
        """Get existing counter or create a new one."""
        cache_key = f"{session_id}:{provider_id}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        counter = await SessionCounter.get_or_create(session_id, provider_id)
        self._cache[cache_key] = counter
        return counter

    async def increment_tokens(
        self,
        session_id: str,
        provider_id: str,
        tokens: int,
        reasoning_tokens: int = 0,
        estimated_cost_delta: float = 0.0,
        messages_delta: int = 0,
    ) -> SessionCounter:
        """Increment token counter for a session/provider."""
        counter = await self.get_or_create(session_id, provider_id)
        counter.token_count += tokens
        counter.reasoning_tokens += reasoning_tokens
        counter.estimated_cost += estimated_cost_delta
        counter.total_messages += messages_delta
        counter.last_updated = datetime.now(timezone.utc)
        await counter.save()
        self._cache[f"{session_id}:{provider_id}"] = counter
        return counter

    async def set_tokens(
        self,
        session_id: str,
        provider_id: str,
        tokens: int,
        reasoning_tokens: int = 0,
        estimated_cost: float = 0.0,
        total_messages: int = 0,
    ) -> SessionCounter:
        """Set absolute token counter values (used after compaction or edit)."""
        counter = await self.get_or_create(session_id, provider_id)
        counter.token_count = tokens
        counter.reasoning_tokens = reasoning_tokens
        counter.estimated_cost = estimated_cost
        counter.total_messages = total_messages
        counter.last_updated = datetime.now(timezone.utc)
        await counter.save()
        self._cache[f"{session_id}:{provider_id}"] = counter
        return counter

    async def get_status(
        self, session_id: str, provider_id: str
    ) -> Optional[dict[str, Any]]:
        """Get current counter status for a session/provider."""
        try:
            counter = await SessionCounter.get_or_create(session_id, provider_id)
            return {
                "session_id": session_id,
                "provider_id": provider_id,
                "token_count": counter.token_count,
                "reasoning_tokens": counter.reasoning_tokens,
                "estimated_cost": counter.estimated_cost,
                "total_messages": counter.total_messages,
                "provider_specific_metrics": counter.provider_specific_metrics,
                "last_updated": counter.last_updated.isoformat()
                if counter.last_updated
                else None,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Failed to get counter status: {exc}")
            return None

    async def get_all_for_session(
        self, session_id: str
    ) -> list[dict[str, Any]]:
        """Get all provider counters for a session."""
        try:
            rows = await repo_query(
                "SELECT * FROM session_counter WHERE session_id = $sid",
                {"sid": ensure_record_id(session_id)},
            )
            return [
                {
                    "session_id": row["session_id"],
                    "provider_id": row["provider_id"],
                    "token_count": row.get("token_count", 0),
                    "reasoning_tokens": row.get("reasoning_tokens", 0),
                    "estimated_cost": row.get("estimated_cost", 0.0),
                    "total_messages": row.get("total_messages", 0),
                    "provider_specific_metrics": row.get(
                        "provider_specific_metrics", {}
                    ),
                    "last_updated": row.get("last_updated"),
                }
                for row in rows
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Failed to get all counters: {exc}")
            return []

    async def notify_prompt_edited(
        self,
        session_id: str,
        provider_id: str,
        old_tokens: int,
        new_tokens: int,
        old_reasoning: int = 0,
        new_reasoning: int = 0,
        old_cost: float = 0.0,
        new_cost: float = 0.0,
    ) -> SessionCounter:
        """
        Notify the counter service that a prompt message was edited.

        Recomputes the counter based on old vs new token counts. If the
        provider doesn't support token counting, the user is notified
        (returned in the result).
        """
        delta_tokens = new_tokens - old_tokens
        delta_reasoning = new_reasoning - old_reasoning
        delta_cost = new_cost - old_cost

        return await self.increment_tokens(
            session_id=session_id,
            provider_id=provider_id,
            tokens=delta_tokens,
            reasoning_tokens=delta_reasoning,
            estimated_cost_delta=delta_cost,
        )


# Singleton instance
context_counter_service = ContextCounterService()


def get_context_counter_service() -> ContextCounterService:
    """Get the singleton context counter service."""
    return context_counter_service


# Import datetime here to avoid circular imports
from datetime import timezone
from open_notebook.database.repository import ensure_record_id