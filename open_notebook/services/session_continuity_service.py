"""
Session Continuity Service — source of truth for conversation history across
the three chat providers (DeepSeek-web, Duck.ai, Google AI Mode).

ON++ maintains its own session state as the authoritative conversation history.
When switching providers mid-conversation, the full context is baked into the
new provider's prompt. Providers that don't retain sessions on browser restart
(Duck.ai, Google AI Mode Temporary Threads) always receive full context.
DeepSeek-web retains history on its own webUI but has limited context length,
so ON++ manages a session series with continuation chains.

Design goals:
- Zero data loss when switching providers mid-conversation
- Context feeding respects each provider's prompt/attachment length limits
- Session deletion cascades to provider sessions (DeepSeek web session,
  browser AI sessions are revoked)
- Editable messages supported across all providers
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.database.repository import (
    repo_create,
    repo_delete,
    repo_query,
    repo_update,
)

# ── Context length limits per provider (chars) ──────────────────────────────
# These are conservative estimates; the regulated pipeline enforces them.

PROVIDER_CONTEXT_LIMITS: Dict[str, int] = {
    "deepseek-web": 38_000,   # ~40K single-turn cap, leave 2K buffer
    "duck-ai": 32_000,        # unpublished; estimated 32K
    "google-ai-mode": 30_000,  # free tier sliding window, leave buffer
    "ovhcloud": 100_000,      # 262K context but conservative per-turn
    "kilo": 100_000,
    "blockrun": 100_000,
    "ai-horde": 131_072,
    "pollinations": 131_072,
    "meganova": 131_072,
    "groq": 131_072,
    "nvidia": 1_000_000,
    "openrouter": 131_072,
    "gemini": 1_000_000,
    "cloudflare-workers": 131_072,
    "ollama": 8_192,
}

# ── DeepSeek-web file limits ──────────────────────────────────────────────
DEEPSEEK_MAX_FILES_PER_CHAT = 50
DEEPSEEK_MAX_FILE_SIZE_MB = 100
DEEPSEEK_PROMPT_TOKEN_CAP = 24_000  # message prompt box excluding attachments
DEEPSEEK_EXTRACTION_CAP_MIN = 10_000   # throttled
DEEPSEEK_EXTRACTION_CAP_MAX = 1_000_000  # unthrottled


@dataclass
class ConversationTurn:
    """One turn in the ON++ conversation history."""
    turn_id: str
    role: str  # "user" | "assistant" | "system"
    content: str
    timestamp: str
    provider: Optional[str] = None  # which provider generated this turn
    model: Optional[str] = None
    editable: bool = True
    attachments: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class ONSession:
    """ON++ session — source of truth for conversation history."""
    session_id: str
    notebook_id: Optional[str]
    turns: List[ConversationTurn] = field(default_factory=list)
    created_at: str = ""
    last_used_at: str = ""
    active_provider: Optional[str] = None  # current provider for this session
    # DeepSeek-web session series tracking
    deepseek_session_id: Optional[str] = None
    deepseek_parent_session_id: Optional[str] = None
    # Browser AI session tracking (Google AI Mode, Duck.ai)
    browser_ai_session_token: Optional[str] = None  # Google AI Mode session_token
    # SurrealDB record ID (internal, used for updates)
    _surrealdb_record_id: Optional[str] = field(
        default=None, repr=False, compare=False
    )


class SessionContinuityService:
    """
    Manages conversation history as the source of truth across providers.

    Responsibilities:
    1. Store and retrieve conversation turns (source of truth)
    2. Build context-aware prompts for any provider (respecting length limits)
    3. Handle provider switching mid-conversation (bake full context into new prompt)
    4. Manage DeepSeek-web session series (continuation chains)
    5. Track browser AI session tokens (Google AI Mode, Duck.ai)
    6. Cascade session deletion to provider sessions
    """

    def __init__(self):
        self._sessions: Dict[str, ONSession] = {}

    # ── Persistence helpers ──────────────────────────────────────────────

    async def _save_session_to_db(self, session: ONSession) -> None:
        """Persist an ONSession to SurrealDB for crash resilience."""
        try:
            turns_json = [
                {
                    "turn_id": t.turn_id,
                    "role": t.role,
                    "content": t.content,
                    "timestamp": t.timestamp,
                    "provider": t.provider,
                    "model": t.model,
                    "editable": t.editable,
                    "attachments": t.attachments,
                }
                for t in session.turns
            ]
            result = await repo_create(
                "session_continuity",
                {
                    "session_id": session.session_id,
                    "notebook_id": session.notebook_id,
                    "turns": turns_json,
                    "active_provider": session.active_provider,
                    "deepseek_session_id": session.deepseek_session_id,
                    "deepseek_parent_session_id": session.deepseek_parent_session_id,
                    "browser_ai_session_token": session.browser_ai_session_token,
                    "created_at": session.created_at,
                    "last_used_at": session.last_used_at,
                },
            )
            # Capture SurrealDB record ID for future updates.
            # repo_create returns a list of created records; each record's
            # "id" field is the SurrealDB record ID (e.g. "session_continuity:<id>").
            if isinstance(result, list) and result:
                first = result[0]
                if isinstance(first, dict):
                    session._surrealdb_record_id = first.get("id")
                else:
                    session._surrealdb_record_id = str(first)
        except Exception as exc:  # noqa: BLE001 - never fail a turn over persistence
            logger.warning(
                f"Could not persist session {session.session_id} to SurrealDB: {exc}"
            )

    async def _update_session_in_db(self, session: ONSession) -> None:
        """Update an existing ONSession record in SurrealDB."""
        try:
            turns_json = [
                {
                    "turn_id": t.turn_id,
                    "role": t.role,
                    "content": t.content,
                    "timestamp": t.timestamp,
                    "provider": t.provider,
                    "model": t.model,
                    "editable": t.editable,
                    "attachments": t.attachments,
                }
                for t in session.turns
            ]
            # Use stored SurrealDB record ID, falling back to lookup by session_id
            record_id = session._surrealdb_record_id
            if not record_id:
                rows = await repo_query(
                    "SELECT id FROM session_continuity WHERE session_id = $sid",
                    {"sid": session.session_id},
                )
                if rows:
                    record_id = str(rows[0]["id"])
                else:
                    logger.warning(
                        f"No SurrealDB record found for session {session.session_id}; "
                        f"cannot update"
                    )
                    return
            await repo_update(
                "session_continuity",
                record_id,
                {
                    "turns": turns_json,
                    "active_provider": session.active_provider,
                    "deepseek_session_id": session.deepseek_session_id,
                    "deepseek_parent_session_id": session.deepseek_parent_session_id,
                    "browser_ai_session_token": session.browser_ai_session_token,
                    "last_used_at": session.last_used_at,
                },
            )
        except Exception as exc:  # noqa: BLE001 - never fail a turn over persistence
            logger.warning(
                f"Could not update session {session.session_id} in SurrealDB: {exc}"
            )

    async def _load_session_from_db(self, session_id: str) -> Optional[ONSession]:
        """Load an ONSession from SurrealDB (fallback when memory cache misses)."""
        try:
            rows = await repo_query(
                "SELECT * FROM session_continuity WHERE session_id = $sid",
                {"sid": session_id},
            )
            if not rows:
                return None
            row = rows[0]
            turns = []
            for t in (row.get("turns") or []):
                turns.append(
                    ConversationTurn(
                        turn_id=t.get("turn_id", ""),
                        role=t.get("role", ""),
                        content=t.get("content", ""),
                        timestamp=t.get("timestamp", ""),
                        provider=t.get("provider"),
                        model=t.get("model"),
                        editable=t.get("editable", True),
                        attachments=t.get("attachments", []),
                    )
                )
            session = ONSession(
                session_id=row.get("session_id", session_id),
                notebook_id=row.get("notebook_id"),
                turns=turns,
                created_at=row.get("created_at", ""),
                last_used_at=row.get("last_used_at", ""),
                active_provider=row.get("active_provider"),
                deepseek_session_id=row.get("deepseek_session_id"),
                deepseek_parent_session_id=row.get("deepseek_parent_session_id"),
                browser_ai_session_token=row.get("browser_ai_session_token"),
                _surrealdb_record_id=row.get("id"),
            )
            self._sessions[session_id] = session
            logger.debug(
                f"Loaded session {session_id} from SurrealDB ({len(turns)} turns)"
            )
            return session
        except Exception as exc:  # noqa: BLE001 - degrade gracefully
            logger.warning(
                f"Could not load session {session_id} from SurrealDB: {exc}"
            )
            return None

    async def _delete_session_from_db(self, session_id: str) -> None:
        """Delete an ONSession record from SurrealDB by session_id field."""
        rows = await repo_query(
            "SELECT id FROM session_continuity WHERE session_id = $sid",
            {"sid": session_id},
        )
        for row in rows:
            await repo_delete(str(row["id"]))

    # ── Session CRUD ──────────────────────────────────────────────────────

    async def get_session(self, session_id: str) -> Optional[ONSession]:
        session = self._sessions.get(session_id)
        if session is not None:
            return session
        # Fall back to SurrealDB for crash resilience
        return await self._load_session_from_db(session_id)

    async def create_session(
        self,
        session_id: str,
        notebook_id: Optional[str] = None,
        initial_provider: Optional[str] = None,
    ) -> ONSession:
        now = datetime.now(timezone.utc).isoformat()
        session = ONSession(
            session_id=session_id,
            notebook_id=notebook_id,
            created_at=now,
            last_used_at=now,
            active_provider=initial_provider,
        )
        self._sessions[session_id] = session
        logger.info(f"Created ON++ session {session_id} (provider={initial_provider})")
        # Persist to SurrealDB for crash resilience
        await self._save_session_to_db(session)
        return session

    async def delete_session(self, session_id: str) -> bool:
        """Delete an ON++ session and cascade to provider sessions."""
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        logger.info(
            f"Deleted ON++ session {session_id} — "
            f"deepseek_session_id={session.deepseek_session_id}, "
            f"browser_ai_session_token={session.browser_ai_session_token}"
        )
        # Delete from SurrealDB for crash resilience
        try:
            await self._delete_session_from_db(session_id)
        except Exception as exc:  # noqa: BLE001 - never fail a delete over persistence
            logger.warning(
                f"Could not delete session {session_id} from SurrealDB: {exc}"
            )
        # Provider session revocation is handled by the caller (chat API)
        # This service just clears the ON++ side
        return True

    # ── Turn management ─────────────────────────────────────────────────

    async def add_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        attachments: Optional[List[Dict[str, Any]]] = None,
    ) -> ConversationTurn:
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")

        turn_id = f"{session_id}:{len(session.turns)}"
        turn = ConversationTurn(
            turn_id=turn_id,
            role=role,
            content=content,
            timestamp=datetime.now(timezone.utc).isoformat(),
            provider=provider,
            model=model,
            attachments=attachments or [],
        )
        session.turns.append(turn)
        session.last_used_at = turn.timestamp
        session.active_provider = provider
        logger.debug(
            f"Added turn {turn_id} to session {session_id} "
            f"(role={role}, provider={provider})"
        )
        # Persist to SurrealDB for crash resilience
        await self._update_session_in_db(session)
        return turn

    async def edit_turn(
        self,
        session_id: str,
        turn_id: str,
        new_content: str,
    ) -> bool:
        """Edit a turn's content (all providers support editable messages)."""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        for turn in session.turns:
            if turn.turn_id == turn_id:
                if not turn.editable:
                    return False
                turn.content = new_content
                turn.timestamp = datetime.now(timezone.utc).isoformat()
                session.last_used_at = turn.timestamp
                logger.info(f"Edited turn {turn_id} in session {session_id}")
                # Persist to SurrealDB for crash resilience
                await self._update_session_in_db(session)
                return True
        return False

    # ── Context building for providers ──────────────────────────────────

    def build_context_prompt(
        self,
        session_id: str,
        target_provider: str,
        user_query: str,
        system_prompt: str = "",
        max_chars: Optional[int] = None,
        include_history: bool = True,
    ) -> str:
        """
        Build a context-aware prompt for a specific provider.

        For Duck.ai and Google AI Mode (which don't retain sessions on
        browser restart), the full conversation history is baked in.
        For DeepSeek-web (which retains history on its webUI), only the
        delta since the last DeepSeek turn is needed, but we still feed
        full context to be safe within the 38K char limit.

        Returns the full prompt text ready to send to the provider.
        """
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")

        limit = max_chars or PROVIDER_CONTEXT_LIMITS.get(
            target_provider, PROVIDER_CONTEXT_LIMITS["google-ai-mode"]
        )

        parts: List[str] = []
        if system_prompt:
            parts.append(f"System: {system_prompt}")

        if include_history and session.turns:
            # Build conversation history, respecting the provider's char limit
            history_parts = []
            current_chars = len(system_prompt) + len(user_query) + 200  # buffer

            # Iterate in reverse (newest first) to fit as much as possible
            for turn in reversed(session.turns):
                turn_text = f"\n{turn.role}: {turn.content}"
                turn_chars = len(turn_text)
                if current_chars + turn_chars > limit:
                    break
                history_parts.insert(0, turn_text)
                current_chars += turn_chars

            if history_parts:
                parts.append(f"Conversation History:\n{''.join(history_parts)}")

        parts.append(f"\nUser Query: {user_query}")

        prompt = "\n".join(parts)
        logger.debug(
            f"Built context prompt for session {session_id}, "
            f"provider={target_provider}, chars={len(prompt)}, "
            f"limit={limit}, turns={len(session.turns)}"
        )
        return prompt

    def get_conversation_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Get a summary of the session for UI display."""
        session = self._sessions.get(session_id)
        if session is None:
            return None

        user_turns = [t for t in session.turns if t.role == "user"]
        assistant_turns = [t for t in session.turns if t.role == "assistant"]

        return {
            "session_id": session.session_id,
            "notebook_id": session.notebook_id,
            "total_turns": len(session.turns),
            "user_turns": len(user_turns),
            "assistant_turns": len(assistant_turns),
            "active_provider": session.active_provider,
            "deepseek_session_id": session.deepseek_session_id,
            "browser_ai_session_token": session.browser_ai_session_token,
            "created_at": session.created_at,
            "last_used_at": session.last_used_at,
            "first_user_message": user_turns[0].content[:100] if user_turns else None,
            "last_assistant_message": assistant_turns[-1].content[:100] if assistant_turns else None,
        }

    # ── DeepSeek-web session series management ──────────────────────────

    async def set_deepseek_session(
        self,
        session_id: str,
        deepseek_session_id: str,
        parent_session_id: Optional[str] = None,
    ) -> None:
        """Link an ON++ session to a DeepSeek-web chat session."""
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")
        session.deepseek_session_id = deepseek_session_id
        session.deepseek_parent_session_id = parent_session_id
        session.active_provider = "deepseek-web"
        session.last_used_at = datetime.now(timezone.utc).isoformat()
        logger.info(
            f"Linked ON++ session {session_id} to DeepSeek session {deepseek_session_id}"
        )
        # Persist to SurrealDB for crash resilience
        await self._update_session_in_db(session)

    async def set_browser_ai_session_token(
        self,
        session_id: str,
        token: str,
    ) -> None:
        """Store the Google AI Mode session_token for context continuation."""
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")
        session.browser_ai_session_token = token
        session.active_provider = "google-ai-mode"
        session.last_used_at = datetime.now(timezone.utc).isoformat()
        # Persist to SurrealDB for crash resilience
        await self._update_session_in_db(session)

    # ── Provider switching support ──────────────────────────────────────

    async def switch_provider(
        self,
        session_id: str,
        new_provider: str,
    ) -> str:
        """
        Switch the active provider for a session mid-conversation.

        Returns the context-aware prompt that should be sent to the new
        provider, with the full conversation history baked in.
        """
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")

        old_provider = session.active_provider
        session.active_provider = new_provider
        session.last_used_at = datetime.now(timezone.utc).isoformat()

        logger.info(
            f"Session {session_id}: switched provider {old_provider} → {new_provider}"
        )
        # Persist to SurrealDB for crash resilience
        await self._update_session_in_db(session)

        # Build the context prompt for the new provider with full history
        return self.build_context_prompt(
            session_id=session_id,
            target_provider=new_provider,
            user_query="",  # no new query yet, just context
            include_history=True,
        )

    # ── Unavailability handling ─────────────────────────────────────────

    def get_available_providers(
        self,
        session_id: str,
        available_provider_ids: List[str],
    ) -> List[str]:
        """
        Given a list of currently available provider IDs, return the subset
        that are compatible with this session. If none are available, return
        empty list (caller should fall back to local processing).
        """
        session = self._sessions.get(session_id)
        if session is None:
            return available_provider_ids

        # All providers are compatible; the session's conversation history
        # is provider-agnostic. Return all available ones.
        return available_provider_ids


# Module-level singleton
session_continuity_service = SessionContinuityService()
