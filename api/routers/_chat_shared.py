"""Shared helpers for the chat and source-chat routers.

Both `api/routers/chat.py` and `api/routers/source_chat.py` operate on
`chat_session` records linked to their parent (notebook or source) via the
`refers_to` relation, and both convert LangGraph state messages into API
response models. This module holds the single definition of those pieces.

Behavior notes:
- The helpers raise exactly what the previously inlined blocks raised
  (`NotFoundError` propagates from `ObjectModel.get`, `HTTPException(404)` for
  a missing relation), so each router's existing try/except arms keep mapping
  them to the same status codes and messages as before.
"""

from typing import Any, Iterable, List, Optional, Tuple

from fastapi import HTTPException
from pydantic import BaseModel, Field

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import ChatSession, Source


# Shared response models
class ChatMessage(BaseModel):
    id: str = Field(..., description="Message ID")
    type: str = Field(..., description="Message type (human|ai)")
    content: str = Field(..., description="Message content")
    thinking: Optional[str] = Field(
        None, description="Reasoning/thinking tokens (deepseek-web only)"
    )
    provider_id: Optional[str] = Field(
        None, description="Provider that handled this message (deepseek-web, duck-ai, google-ai-mode, ollama)"
    )
    model_name: Optional[str] = Field(
        None, description="Model name used for this message"
    )
    timestamp: Optional[str] = Field(None, description="Message timestamp")


class SuccessResponse(BaseModel):
    success: bool = Field(True, description="Operation success status")
    message: str = Field(..., description="Success message")


def normalize_record_id(table: str, record_id: str) -> str:
    """Ensure a record ID carries its table prefix (`table:id`)."""
    prefix = f"{table}:"
    return record_id if record_id.startswith(prefix) else f"{prefix}{record_id}"


async def get_source_or_404(source_id: str) -> Tuple[str, Source]:
    """Normalize a source ID and fetch the source, 404 if missing."""
    full_source_id = normalize_record_id("source", source_id)
    source = await Source.get(full_source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    return full_source_id, source


async def get_session_or_404(session_id: str) -> Tuple[str, ChatSession]:
    """Normalize a session ID and fetch the chat session, 404 if missing."""
    full_session_id = normalize_record_id("chat_session", session_id)
    session = await ChatSession.get(full_session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return full_session_id, session


async def get_verified_source_session(
    source_id: str, session_id: str
) -> Tuple[str, Source, str, ChatSession]:
    """Verify the source exists, the session exists, and the session refers to
    the source. Returns the normalized IDs plus both records."""
    full_source_id, source = await get_source_or_404(source_id)
    full_session_id, session = await get_session_or_404(session_id)

    relation_query = await repo_query(
        "SELECT * FROM refers_to WHERE in = $session_id AND out = $source_id",
        {
            "session_id": ensure_record_id(full_session_id),
            "source_id": ensure_record_id(full_source_id),
        },
    )
    if not relation_query:
        raise HTTPException(status_code=404, detail="Session not found for this source")

    return full_source_id, source, full_session_id, session


def extract_chat_messages(raw_messages: Iterable[Any]) -> List[ChatMessage]:
    """Convert LangGraph/LangChain state messages into `ChatMessage` models."""
    messages: List[ChatMessage] = []
    for msg in raw_messages:
        thinking = None
        provider_id = None
        model_name = None
        extra = getattr(msg, "additional_kwargs", None) or {}
        extra2 = getattr(msg, "additional_kwargs2", None) or {}
        if isinstance(extra, dict):
            thinking = extra.get("thinking")
        if isinstance(extra2, dict):
            provider_id = extra2.get("provider")
            model_name = extra2.get("model")
        messages.append(
            ChatMessage(
                id=getattr(msg, "id", f"msg_{len(messages)}"),
                type=msg.type if hasattr(msg, "type") else "unknown",
                content=msg.content if hasattr(msg, "content") else str(msg),
                thinking=thinking,
                provider_id=provider_id,
                model_name=model_name,
                timestamp=None,  # LangChain messages don't have timestamps by default
            )
        )
    return messages


async def transcript_sync_state(session_id: str) -> Tuple[bool, bool]:
    """Whether this session's transcript is stored here and exported.

    An empty conversation has nothing to store and counts as both: it
    needs no bytes and names no hash, so there is nothing outstanding in
    either direction. Computed at read time from the blob store and the
    last export - no schema change, no stored state to go stale. Neither
    flag claims the other device has the bytes; only whether there is
    anything left to send.
    """
    import hashlib
    import json

    from loguru import logger

    from open_notebook.storage.blobs import blob_exists
    from open_notebook.sync import chatsync
    from open_notebook.sync.exchange import sync_dir

    try:
        rows = await repo_query(
            "SELECT id, seq, role, content, created FROM chat_message "
            "WHERE session = $sid ORDER BY seq ASC",
            {"sid": ensure_record_id(session_id)},
        )
    except Exception as exc:  # noqa: BLE001 - sync state never breaks listing
        logger.warning(f"could not read transcript state for {session_id}: {exc}")
        return False, False

    messages = rows or []
    if not messages:
        return True, True

    digest = hashlib.sha256(
        chatsync.serialize_transcript(session_id, messages)
    ).hexdigest()
    if not blob_exists(digest):
        return False, False

    try:
        entry_path = sync_dir() / "chat" / f"{session_id.replace(':', '-')}.json"
        entry = json.loads(entry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True, False
    return True, entry.get("transcript_sha256") == digest
