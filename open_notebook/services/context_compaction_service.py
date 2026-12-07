"""
Context Compaction Service.

Hybrid compaction approach:
- Auto-warning at threshold (default 70% of context window)
- Configurable auto-trigger hard limit (default 95%) - triggers auto-compaction
- Manual compaction with 100% retaining actual info discussed

ON++ sessions have unlimited context storage, but providers have individual
context limits. When a provider's limit is reached, context is compacted
and fed to a new session. The former session is then deleted from the
provider side.

High-priority sessions are barred from auto-compaction during their
timeout window (default 30 days).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from loguru import logger

from open_notebook.ai.models import ProcessingFlags
from open_notebook.exceptions import DatabaseOperationError, InvalidInputError


class ContextCompactionService:
    """
    Hybrid context compaction service.

    Strategies:
    1. Auto-warning: Notify user when context usage crosses threshold
    2. Auto-compaction: Trigger at hard limit (default 95%)
    3. Manual compaction: User-initiated, retains 100% of actual info

    High-priority sessions are barred from auto-compaction during their
    configurable timeout window (default 30 days).
    """

    def __init__(self) -> None:
        self._cache: dict[str, dict[str, Any]] = {}

    async def get_flags(self) -> ProcessingFlags:
        """Get ProcessingFlags instance."""
        from open_notebook.ai.models import ProcessingFlags as PF

        return await PF.get_instance()

    async def should_auto_compact(
        self, session_id: str, provider_id: str, current_usage_ratio: float
    ) -> dict[str, Any]:
        """
        Determine if auto-compaction should trigger for a session/provider.

        Returns dict with:
        - should_compact: bool
        - reason: str
        - threshold: float
        - is_high_priority: bool
        - timeout_remaining_days: Optional[int]
        """
        flags = await self.get_flags()

        # Check if session is high-priority (barred from auto-compaction)
        # Look up the session to find its stack, then check stack priority
        is_high_priority = False
        timeout_remaining_days: Optional[int] = None
        try:
            from open_notebook.database.repository import ensure_record_id, repo_query
            rows = await repo_query(
                "SELECT stack_id FROM chat_session WHERE id = $sid",
                {"sid": ensure_record_id(session_id)},
            )
            if rows:
                stack_id = rows[0].get("stack_id")
                if stack_id:
                    stack_rows = await repo_query(
                        "SELECT high_priority, priority_timeout_days, updated FROM session_stack WHERE id = $sid",
                        {"sid": ensure_record_id(stack_id)},
                    )
                    if stack_rows:
                        stack_row = stack_rows[0]
                        if stack_row.get("high_priority"):
                            is_high_priority = True
                            timeout_remaining_days = stack_row.get(
                                "priority_timeout_days", 30
                            )
        except Exception:  # noqa: BLE001
            pass

        if is_high_priority and timeout_remaining_days is not None and timeout_remaining_days > 0:
            return {
                "should_compact": False,
                "reason": "high_priority_session",
                "threshold": flags.session_auto_compaction_hard_limit,
                "is_high_priority": True,
                "timeout_remaining_days": timeout_remaining_days,
            }

        # Check hard limit
        if current_usage_ratio >= flags.session_auto_compaction_hard_limit:
            return {
                "should_compact": True,
                "reason": "hard_limit_reached",
                "threshold": flags.session_auto_compaction_hard_limit,
                "is_high_priority": is_high_priority,
                "timeout_remaining_days": timeout_remaining_days,
            }

        # Check warning threshold
        if current_usage_ratio >= flags.session_auto_compaction_threshold:
            return {
                "should_compact": False,
                "reason": "warning_threshold",
                "threshold": flags.session_auto_compaction_threshold,
                "is_high_priority": is_high_priority,
                "timeout_remaining_days": timeout_remaining_days,
            }

        return {
            "should_compact": False,
            "reason": "within_limits",
            "threshold": flags.session_auto_compaction_threshold,
            "is_high_priority": is_high_priority,
            "timeout_remaining_days": timeout_remaining_days,
        }

    async def compact_session_context(
        self,
        session_id: str,
        provider_id: str,
        compacted_context: str,
        compacted_token_count: int,
        reasoning_tokens: int = 0,
    ) -> dict[str, Any]:
        """
        Compact session context and prepare for new session creation.

        Retains 100% of actual info discussed - compaction is for feeding
        providers without losing prior session progress.

        Returns dict with compaction metadata for creating the continuation
        session.
        """
        from open_notebook.domain.session_management import SessionCounter

        # Update counter with compacted values
        counter = await SessionCounter.get_or_create(session_id, provider_id)
        counter.token_count = compacted_token_count
        counter.reasoning_tokens = reasoning_tokens
        await counter.save()

        # Mark the ChatSession as compacted (these fields live on ChatSession)
        from open_notebook.domain.notebook import ChatSession
        session = await ChatSession.get(session_id)
        if session:
            session.context_compacted = True
            session.context_compacted_at = datetime.now(timezone.utc)
            await session.save()

        return {
            "session_id": session_id,
            "provider_id": provider_id,
            "compacted_context": compacted_context,
            "compacted_token_count": compacted_token_count,
            "reasoning_tokens": reasoning_tokens,
            "compacted_at": session.context_compacted_at.isoformat()
            if session and session.context_compacted_at
            else None,
        }

    async def mark_session_compacted(
        self,
        session_id: str,
        provider_id: str,
    ) -> None:
        """Mark a session as having been compacted (offloaded to new session)."""
        try:
            rows = await repo_query(
                "UPDATE session_series SET offloaded_at = time::now(), is_active = false WHERE session_id = $sid AND provider_id = $pid",
                {"sid": ensure_record_id(session_id), "pid": provider_id},
            )
            logger.info(
                f"Marked session {session_id} as compacted for provider {provider_id}"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Failed to mark session compacted: {exc}")


# Singleton instance
context_compaction_service = ContextCompactionService()


def get_context_compaction_service() -> ContextCompactionService:
    """Get the singleton context compaction service."""
    return context_compaction_service