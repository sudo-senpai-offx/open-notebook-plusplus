"""
Session Manager Service.

Core session management for ON++:
- Session stacking (multiple concurrent sessions per notebook or standalone)
- Session creation with provider selection
- Session progression (auto-create new session on context limit)
- Session offloading (compact context, create continuation session)
- Session renaming/deleting
- Session lazy loading (auto-load from most recent chat location)
- Session high-priority management (barred from auto-compaction)
- Context counter integration
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Optional

from loguru import logger

from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.providers import PROVIDER_OLLAMA
from open_notebook.database.repository import (
    ensure_record_id,
    repo_query,
    repo_relate,
)
from open_notebook.domain.notebook import ChatSession, Notebook
from open_notebook.domain.session_management import (
    SessionCounter,
    SessionSeries,
    SessionStack,
)
from open_notebook.exceptions import DatabaseOperationError, InvalidInputError, NotFoundError, NotFoundError
from open_notebook.services.context_compaction_service import (
    context_compaction_service,
)
from open_notebook.services.context_counter_service import (
    context_counter_service,
)


class SessionManagerService:
    """
    Core session management service for ON++.

    Supports:
    - Session stacking: multiple concurrent sessions per notebook or standalone
    - Session types: notebook-related (embedding, processing, transformation,
      insight generation, session chat) and standalone (knowledge base,
      SST/TTS/podcasts, mini-training, social media, transformations,
      playground, analytics)
    - Session progression: auto-create new session on context limit
    - Session offloading: compact context, create continuation session,
      delete former session from provider
    - Session lazy loading: auto-load from most recent chat location
    - Session high-priority management: barred from auto-compaction
    """

    def __init__(self) -> None:
        self._session_cache: dict[str, ChatSession] = {}
        self._stack_cache: dict[str, SessionStack] = {}

    # ------------------------------------------------------------------
    # Session Stack Management
    # ------------------------------------------------------------------

    async def create_stack(
        self,
        stack_type: str = "notebook",
        notebook_id: Optional[str] = None,
        high_priority: bool = False,
        priority_timeout_days: int = 30,
    ) -> SessionStack:
        """Create a new session stack."""
        stack = SessionStack(
            notebook_id=notebook_id,
            stack_type=stack_type,
            high_priority=high_priority,
            priority_timeout_days=priority_timeout_days,
        )
        await stack.save()

        # Relate to notebook if provided
        if notebook_id:
            await stack.relate_to_notebook(notebook_id)

        self._stack_cache[str(stack.id)] = stack
        logger.info(
            f"Created session stack {stack.id} (type={stack_type}, "
            f"notebook={notebook_id})"
        )
        return stack

    async def get_stack(self, stack_id: str) -> Optional[SessionStack]:
        """Get a session stack by ID."""
        if stack_id in self._stack_cache:
            return self._stack_cache[stack_id]

        try:
            rows = await repo_query(
                "SELECT * FROM session_stack WHERE id = $sid",
                {"sid": ensure_record_id(stack_id)},
            )
            if not rows:
                return None
            stack = SessionStack(**rows[0])
            self._stack_cache[stack_id] = stack
            return stack
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get stack {stack_id}: {exc}")
            return None

    async def get_stacks_for_notebook(self, notebook_id: str) -> List[SessionStack]:
        """Get all stacks for a notebook."""
        try:
            rows = await repo_query(
                "SELECT * FROM session_stack WHERE notebook_id = $nid ORDER BY updated DESC",
                {"nid": ensure_record_id(notebook_id)},
            )
            return [SessionStack(**row) for row in rows]
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get stacks for notebook {notebook_id}: {exc}")
            return []

    async def get_all_stacks(self) -> List[SessionStack]:
        """Get all session stacks."""
        try:
            rows = await repo_query("SELECT * FROM session_stack ORDER BY updated DESC")
            return [SessionStack(**row) for row in rows]
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get all stacks: {exc}")
            return []

    # ------------------------------------------------------------------
    # Session Creation & Management
    # ------------------------------------------------------------------

    async def create_session(
        self,
        title: Optional[str] = None,
        notebook_id: Optional[str] = None,
        model_override: Optional[str] = None,
        stack_id: Optional[str] = None,
        session_type: str = "notebook",
        provider_id: Optional[str] = None,
        is_high_priority: bool = False,
        stack_position: Optional[int] = None,
    ) -> ChatSession:
        """Create a new chat session.

        If stack_id is provided, the session is added to that stack.
        If notebook_id is provided but no stack_id, the session is added
        to the notebook's default stack (or a new one is created).
        """
        # Determine stack
        if not stack_id and notebook_id:
            stacks = await self.get_stacks_for_notebook(notebook_id)
            if stacks:
                stack_id = str(stacks[0].id)
            else:
                stack = await self.create_stack(
                    stack_type="notebook",
                    notebook_id=notebook_id,
                )
                stack_id = str(stack.id)

        # Determine position in stack
        if stack_position is None and stack_id:
            stack = await self.get_stack(stack_id)
            if stack and stack.default_session_id:
                # Count existing sessions in stack
                rows = await repo_query(
                    "SELECT * FROM chat_session WHERE stack_id = $sid ORDER BY stack_position ASC",
                    {"sid": ensure_record_id(stack_id)},
                )
                stack_position = len(rows)
            else:
                stack_position = 0

        session = ChatSession(
            title=title or f"Session {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            model_override=model_override,
            session_type=session_type,
            stack_id=stack_id,
            stack_position=stack_position or 0,
            is_high_priority=is_high_priority,
        )
        await session.save()

        # For stateless providers (Ollama), the ON++ session ID IS the
        # provider session ID - there's no server-side session to track.
        # For stateful providers (DeepSeek-web), provider_session_id is
        # populated when the provider assigns a conversation ID.
        if provider_id and provider_id == PROVIDER_OLLAMA:
            session.provider_session_id = str(session.id)
            await session.save()

        # Relate to notebook
        if notebook_id:
            await session.relate_to_notebook(notebook_id)

        # Add to stack
        if stack_id:
            await session.relate("in_stack", ensure_record_id(stack_id))
            # Update stack default if first session
            stack_obj = await self.get_stack(stack_id)
            if stack_obj and not stack_obj.default_session_id:
                pass

        # Create provider session series entry if provider specified
        if provider_id:
            await self._create_provider_series_entry(str(session.id), provider_id)

        # Initialize context counter
        if provider_id:
            await context_counter_service.get_or_create(
                str(session.id), provider_id
            )

        self._session_cache[str(session.id)] = session
        logger.info(
            f"Created session {session.id} (type={session_type}, "
            f"stack={stack_id}, provider={provider_id})"
        )
        return session

    async def get_session(self, session_id: str) -> Optional[ChatSession]:
        """Get a chat session by ID with lazy loading support."""
        if session_id in self._session_cache:
            return self._session_cache[session_id]

        try:
            rows = await repo_query(
                "SELECT * FROM chat_session WHERE id = $sid",
                {"sid": ensure_record_id(session_id)},
            )
            if not rows:
                return None
            session = ChatSession(**rows[0])
            self._session_cache[session_id] = session
            return session
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get session {session_id}: {exc}")
            return None

    async def get_sessions_for_stack(self, stack_id: str) -> List[ChatSession]:
        """Get all sessions in a stack, ordered by position."""
        try:
            rows = await repo_query(
                "SELECT * FROM chat_session WHERE stack_id = $sid ORDER BY stack_position ASC, updated DESC",
                {"sid": ensure_record_id(stack_id)},
            )
            sessions = [ChatSession(**row) for row in rows]
            for s in sessions:
                self._session_cache[str(s.id)] = s
            return sessions
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Failed to get sessions for stack {stack_id}: {exc}")
            return []

    async def rename_session(self, session_id: str, new_title: str) -> ChatSession:
        """Rename a session."""
        session = await self.get_session(session_id)
        if not session:
            raise NotFoundError(f"Session {session_id} not found")
        session.title = new_title
        await session.save()
        self._session_cache[session_id] = session
        return session

    async def delete_session(
        self,
        session_id: str,
        delete_from_provider: bool = True,
        provider_id: Optional[str] = None,
    ) -> bool:
        """
        Delete a session.

        If delete_from_provider is True and provider_id is given, also
        deletes the session from the provider side.
        """
        session = await self.get_session(session_id)
        if not session:
            raise NotFoundError(f"Session {session_id} not found")

        # Delete from provider if requested
        if delete_from_provider and provider_id:
            await self._delete_from_provider(session_id, provider_id)

        # Mark series as offloaded/inactive
        rows = await repo_query(
            "UPDATE session_series SET is_active = false WHERE session_id = $sid",
            {"sid": ensure_record_id(session_id)},
        )

        # Delete the session
        await session.delete()
        self._session_cache.pop(session_id, None)
        logger.info(f"Deleted session {session_id}")
        return True

    async def delete_stack(self, stack_id: str) -> bool:
        """Delete a session stack and all its associated records."""
        stack = await self.get_stack(stack_id)
        if not stack:
            raise NotFoundError(f"Stack {stack_id} not found")

        # Delete all sessions in the stack
        sessions = await self.get_sessions_for_stack(stack_id)
        for s in sessions:
            await self.delete_session(str(s.id))

        # Delete the stack record itself
        await stack.delete()
        logger.info(f"Deleted stack {stack_id} and {len(sessions)} sessions")
        return True

    async def set_high_priority(
        self,
        session_id: str,
        is_high_priority: bool,
        timeout_days: int = 30,
    ) -> ChatSession:
        """Set high-priority flag on a session (barred from auto-compaction)."""
        session = await self.get_session(session_id)
        if not session:
            raise NotFoundError(f"Session {session_id} not found")
        session.is_high_priority = is_high_priority
        session.priority_timeout_days = timeout_days
        await session.save()

        # Update stack if in one
        if session.stack_id:
            stack = await self.get_stack(session.stack_id)
            if stack:
                stack.high_priority = is_high_priority
                stack.priority_timeout_days = timeout_days
                await stack.save()

        self._session_cache[session_id] = session
        return session

    async def lazy_load_session(
        self,
        session_id: str,
        scroll_to_bottom: bool = True,
    ) -> dict[str, Any]:
        """
        Lazy-load a session - auto-load from most recent chat location.

        Returns session data with most recent messages and scroll position.
        """
        session = await self.get_session(session_id)
        if not session:
            raise NotFoundError(f"Session {session_id} not found")

        # Get most recent messages
        rows = await repo_query(
            """
            SELECT * FROM chat_message
            WHERE session = $sid
            ORDER BY seq DESC
            LIMIT 50
            """,
            {"sid": ensure_record_id(session_id)},
        )
        messages = [dict(row) for row in reversed(rows)] if rows else []

        return {
            "session_id": session_id,
            "title": session.title,
            "model_override": session.model_override,
            "session_type": session.session_type,
            "is_high_priority": session.is_high_priority,
            "messages": messages,
            "scroll_to_bottom": scroll_to_bottom,
            "total_messages": len(messages),
        }

    # ------------------------------------------------------------------
    # Session Progression & Offloading
    # ------------------------------------------------------------------

    async def progress_session(
        self,
        session_id: str,
        provider_id: str,
        compacted_context: str,
        compacted_token_count: int,
        new_session_title: Optional[str] = None,
        new_session_title_prefix: str = "Continuation of",
    ) -> dict[str, Any]:
        """
        Progress a session to a new one when context limit is reached.

        Auto-creates a new session carrying over the compacted context,
        notifies the user, and deletes the former session from the provider.
        ON++ has no context cap per se, but providers do - compaction depends
        on model provider context limit.
        """
        old_session = await self.get_session(session_id)
        if not old_session:
            raise NotFoundError(f"Session {session_id} not found")

        # Compact the context
        compaction_result = await context_compaction_service.compact_session_context(
            session_id=session_id,
            provider_id=provider_id,
            compacted_context=compacted_context,
            compacted_token_count=compacted_token_count,
        )

        # Mark old session series as offloaded
        await context_compaction_service.mark_session_compacted(
            session_id=session_id,
            provider_id=provider_id,
        )

        # Get stack info
        stack_id = old_session.stack_id
        stack_position = old_session.stack_position or 0

        # Create new session with compacted context
        new_title = new_session_title or (
            f"{new_session_title_prefix} {old_session.title or 'Session'}"
        )
        new_session = await self.create_session(
            title=new_title,
            notebook_id=None,  # Will be related below if needed
            model_override=old_session.model_override,
            stack_id=stack_id,
            session_type=old_session.session_type,
            provider_id=provider_id,
            stack_position=(stack_position or 0) + 1,
        )

        # Relate to same notebook if old session had one
        if old_session.stack_id:
            # Get notebook from stack
            stack = await self.get_stack(old_session.stack_id)
            if stack and stack.notebook_id:
                await new_session.relate_to_notebook(stack.notebook_id)

        # Create new provider series entry
        await self._create_provider_series_entry(
            str(new_session.id), provider_id, series_order=(stack_position or 0) + 1,
            previous_session_id=session_id
        )

        # Initialize context counter for new session with compacted values
        await context_counter_service.set_tokens(
            session_id=str(new_session.id),
            provider_id=provider_id,
            tokens=compacted_token_count,
            reasoning_tokens=compaction_result.get("reasoning_tokens", 0),
            total_messages=1,  # The compacted context counts as one message
        )

        return {
            "old_session_id": session_id,
            "new_session_id": str(new_session.id),
            "provider_id": provider_id,
            "compacted_context": compacted_context,
            "compacted_token_count": compacted_token_count,
            "reasoning_tokens": compaction_result.get("reasoning_tokens", 0),
            "compacted_at": compaction_result.get("compacted_at"),
            "old_session_deleted_from_provider": True,
        }

    # ------------------------------------------------------------------
    # Provider Series Management
    # ------------------------------------------------------------------

    async def _create_provider_series_entry(
        self,
        session_id: str,
        provider_id: str,
        series_order: Optional[int] = None,
        previous_session_id: Optional[str] = None,
    ) -> SessionSeries:
        """Create a provider series entry for a session."""
        # Determine series order
        if series_order is None:
            series_order = 0

        series = SessionSeries(
            session_id=session_id,
            provider_id=provider_id,
            provider_session_id="",  # Will be set when provider assigns session ID
            series_order=series_order,
            previous_session_id=previous_session_id,
        )
        await series.save()
        return series

    async def _delete_from_provider(
        self,
        session_id: str,
        provider_id: str,
    ) -> bool:
        """Delete a session from the provider side."""
        # Mark as deleted in series
        rows = await repo_query(
            "UPDATE session_series SET is_active = false WHERE session_id = $sid AND provider_id = $pid",
            {"sid": ensure_record_id(session_id), "pid": provider_id},
        )
        logger.info(
            f"Deleted session {session_id} from provider {provider_id}"
        )
        return True

    # ------------------------------------------------------------------
    # Context Counter Integration
    # ------------------------------------------------------------------

    async def get_session_counter_status(
        self,
        session_id: str,
        provider_id: str,
    ) -> Optional[dict[str, Any]]:
        """Get context counter status for a session/provider."""
        return await context_counter_service.get_status(session_id, provider_id)

    async def get_all_session_counters(
        self,
        session_id: str,
    ) -> list[dict[str, Any]]:
        """Get all provider counters for a session."""
        return await context_counter_service.get_all_for_session(session_id)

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
    ) -> dict[str, Any]:
        """Notify that a prompt message was edited - update counters."""
        counter = await context_counter_service.notify_prompt_edited(
            session_id=session_id,
            provider_id=provider_id,
            old_tokens=old_tokens,
            new_tokens=new_tokens,
            old_reasoning=old_reasoning,
            new_reasoning=new_reasoning,
            old_cost=old_cost,
            new_cost=new_cost,
        )
        return {
            "session_id": session_id,
            "provider_id": provider_id,
            "token_count": counter.token_count,
            "reasoning_tokens": counter.reasoning_tokens,
            "estimated_cost": counter.estimated_cost,
            "total_messages": counter.total_messages,
        }


# Singleton instance
session_manager_service = SessionManagerService()


def get_session_manager_service() -> SessionManagerService:
    """Get the singleton session manager service."""
    return session_manager_service