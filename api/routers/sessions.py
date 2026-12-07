"""
Session Management Router.

Endpoints for session stacking, creation, progression, offloading,
renaming, deleting, and context counter management.

All endpoints require authentication via the existing auth middleware.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.domain.notebook import ChatSession
from open_notebook.domain.session_management import (
    SessionCounter,
    SessionSeries,
    SessionStack,
)
from open_notebook.exceptions import NotFoundError
from open_notebook.services.context_compaction_service import (
    context_compaction_service,
)
from open_notebook.services.context_counter_service import (
    context_counter_service,
)
from open_notebook.services.session_manager_service import (
    session_manager_service,
)
from open_notebook.database.repository import repo_query, ensure_record_id

router = APIRouter(prefix="", tags=["sessions"])


def _iso(val: Any) -> Optional[str]:
    """Serialize a datetime or string to ISO format, handling both types."""
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return val.isoformat()


# ---------------------------------------------------------------------------
# Request/Response Models
# ---------------------------------------------------------------------------


class CreateStackRequest(BaseModel):
    stack_type: str = Field(
        "notebook",
        description="notebook, knowledge_base, podcast, mini_training, "
        "transformation, playground, analytics, social_media",
    )
    notebook_id: Optional[str] = None
    high_priority: bool = False
    priority_timeout_days: int = 30


class CreateSessionRequest(BaseModel):
    title: Optional[str] = None
    notebook_id: Optional[str] = None
    model_override: Optional[str] = None
    stack_id: Optional[str] = None
    session_type: str = "notebook"
    provider_id: Optional[str] = None
    is_high_priority: bool = False
    stack_position: Optional[int] = None


class UpdateSessionRequest(BaseModel):
    title: Optional[str] = None
    model_override: Optional[str] = None
    is_high_priority: Optional[bool] = None
    priority_timeout_days: Optional[int] = None


class ProgressSessionRequest(BaseModel):
    provider_id: str = Field(..., description="Provider ID for the session series")
    compacted_context: str
    compacted_token_count: int
    new_session_title: Optional[str] = None
    new_session_title_prefix: str = "Continuation of"


class CounterUpdateRequest(BaseModel):
    tokens: int
    reasoning_tokens: int = 0
    estimated_cost: float = 0.0
    messages_delta: int = 0


class PromptEditNotifyRequest(BaseModel):
    old_tokens: int
    new_tokens: int
    old_reasoning: int = 0
    new_reasoning: int = 0
    old_cost: float = 0.0
    new_cost: float = 0.0


class CompactionCheckRequest(BaseModel):
    session_id: str
    provider_id: str
    current_usage_ratio: float


# ---------------------------------------------------------------------------
# Stack Endpoints
# ---------------------------------------------------------------------------


@router.post("/stacks", response_model=dict)
async def create_stack(request: CreateStackRequest) -> dict:
    """Create a new session stack."""
    stack = await session_manager_service.create_stack(
        stack_type=request.stack_type,
        notebook_id=request.notebook_id,
        high_priority=request.high_priority,
        priority_timeout_days=request.priority_timeout_days,
    )
    return {
        "stack_id": str(stack.id),
        "stack_type": stack.stack_type,
        "notebook_id": stack.notebook_id,
        "high_priority": stack.high_priority,
        "priority_timeout_days": stack.priority_timeout_days,
        "created": _iso(stack.created),
    }


@router.get("/stacks", response_model=List[dict])
async def list_stacks() -> List[dict]:
    """List all session stacks."""
    stacks = await session_manager_service.get_all_stacks()
    return [
        {
            "stack_id": str(s.id),
            "stack_type": s.stack_type,
            "notebook_id": s.notebook_id,
            "default_session_id": s.default_session_id,
            "high_priority": s.high_priority,
            "priority_timeout_days": s.priority_timeout_days,
            "created": _iso(s.created),
            "updated": _iso(s.updated),
        }
        for s in stacks
    ]


@router.get("/stacks/{stack_id}", response_model=dict)
async def get_stack(stack_id: str) -> dict:
    """Get a session stack by ID."""
    stack = await session_manager_service.get_stack(stack_id)
    if not stack:
        raise HTTPException(status_code=404, detail=f"Stack {stack_id} not found")
    return {
        "stack_id": str(stack.id),
        "stack_type": stack.stack_type,
        "notebook_id": stack.notebook_id,
        "default_session_id": stack.default_session_id,
        "high_priority": stack.high_priority,
        "priority_timeout_days": stack.priority_timeout_days,
        "created": _iso(stack.created),
        "updated": _iso(stack.updated),
    }


@router.get("/stacks/{stack_id}/sessions", response_model=List[dict])
async def list_stack_sessions(stack_id: str) -> List[dict]:
    """List all sessions in a stack."""
    sessions = await session_manager_service.get_sessions_for_stack(stack_id)
    return [
        {
            "session_id": str(s.id),
            "title": s.title,
            "model_override": s.model_override,
            "session_type": s.session_type,
            "stack_position": s.stack_position,
            "is_high_priority": s.is_high_priority,
            "provider_session_id": s.provider_session_id,
            "created": _iso(s.created),
            "updated": _iso(s.updated),
        }
        for s in sessions
    ]


@router.delete("/stacks/{stack_id}", response_model=dict)
async def delete_stack(stack_id: str) -> dict:
    """Delete a session stack and all its sessions."""
    stack = await session_manager_service.get_stack(stack_id)
    if not stack:
        raise HTTPException(status_code=404, detail=f"Stack {stack_id} not found")
    # Delete all sessions in the stack first
    sessions = await session_manager_service.get_sessions_for_stack(stack_id)
    for s in sessions:
        await session_manager_service.delete_session(str(s.id))
    # Delete the stack itself
    await session_manager_service.delete_stack(stack_id)
    return {"status": "deleted", "stack_id": stack_id}


# ---------------------------------------------------------------------------
# Session Endpoints
# ---------------------------------------------------------------------------


@router.post("/", response_model=dict)
async def create_session(request: CreateSessionRequest) -> dict:
    """Create a new chat session."""
    session = await session_manager_service.create_session(
        title=request.title,
        notebook_id=request.notebook_id,
        model_override=request.model_override,
        stack_id=request.stack_id,
        session_type=request.session_type,
        provider_id=request.provider_id,
        is_high_priority=request.is_high_priority,
        stack_position=request.stack_position,
    )
    return {
        "session_id": str(session.id),
        "title": session.title,
        "model_override": session.model_override,
        "session_type": request.session_type,
        "stack_id": request.stack_id,
        "stack_position": request.stack_position,
        "is_high_priority": request.is_high_priority,
        "provider_session_id": session.provider_session_id,
        "created": _iso(session.created),
    }


@router.get("/", response_model=List[dict])
async def list_sessions(
    stack_id: Optional[str] = Query(None, description="Filter by stack ID"),
    notebook_id: Optional[str] = Query(None, description="Filter by notebook ID"),
) -> List[dict]:
    """List sessions, optionally filtered by stack or notebook."""
    if stack_id:
        sessions = await session_manager_service.get_sessions_for_stack(stack_id)
    elif notebook_id:
        stacks = await session_manager_service.get_stacks_for_notebook(notebook_id)
        sessions = []
        for stack in stacks:
            sessions.extend(await session_manager_service.get_sessions_for_stack(str(stack.id)))
    else:
        stacks = await session_manager_service.get_all_stacks()
        sessions = []
        for stack in stacks:
            sessions.extend(await session_manager_service.get_sessions_for_stack(str(stack.id)))

    return [
        {
            "session_id": str(s.id),
            "title": s.title,
            "model_override": s.model_override,
            "session_type": s.session_type,
            "stack_id": s.stack_id,
            "stack_position": s.stack_position,
            "is_high_priority": s.is_high_priority,
            "provider_session_id": s.provider_session_id,
            "created": _iso(s.created),
            "updated": _iso(s.updated),
        }
        for s in sessions
    ]


@router.get("/{session_id}", response_model=dict)
async def get_session(session_id: str) -> dict:
    """Get a chat session by ID."""
    session = await session_manager_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return {
        "session_id": str(session.id),
        "title": session.title,
        "model_override": session.model_override,
        "session_type": session.session_type,
        "stack_id": session.stack_id,
        "stack_position": session.stack_position,
        "is_high_priority": session.is_high_priority,
        "priority_timeout_days": session.priority_timeout_days,
        "provider_session_id": session.provider_session_id,
        "context_tokens": session.context_tokens,
        "context_compacted": session.context_compacted,
        "context_compacted_at": (
            _iso(session.context_compacted)
            if session.context_compacted
            else None
        ),
        "created": _iso(session.created),
        "updated": _iso(session.updated),
    }


@router.put("/{session_id}", response_model=dict)
async def update_session(
    session_id: str, request: UpdateSessionRequest
) -> dict:
    """Update a session (rename, change model, set high priority, etc.)."""
    session = await session_manager_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

    if request.title is not None:
        session.title = request.title
    if request.model_override is not None:
        session.model_override = request.model_override
    if request.is_high_priority is not None:
        session = await session_manager_service.set_high_priority(
            session_id,
            request.is_high_priority,
            request.priority_timeout_days or 30,
        )
    else:
        await session.save()

    return {
        "session_id": str(session.id),
        "title": session.title,
        "model_override": session.model_override,
        "is_high_priority": session.is_high_priority,
        "priority_timeout_days": session.priority_timeout_days,
    }


@router.delete("/{session_id}", response_model=dict)
async def delete_session(
    session_id: str,
    delete_from_provider: bool = Query(
        True, description="Also delete from provider side"
    ),
    provider_id: Optional[str] = Query(
        None, description="Provider ID for deletion"
    ),
) -> dict:
    """Delete a session."""
    await session_manager_service.delete_session(
        session_id=session_id,
        delete_from_provider=delete_from_provider,
        provider_id=provider_id,
    )
    return {"session_id": session_id, "deleted": True}


@router.put("/{session_id}/high-priority", response_model=dict)
async def set_session_high_priority(
    session_id: str,
    is_high_priority: bool = Query(..., description="Set high priority flag"),
    timeout_days: int = Query(30, description="Days before auto-compaction applies"),
) -> dict:
    """Set high-priority flag on a session (barred from auto-compaction)."""
    session = await session_manager_service.set_high_priority(
        session_id, is_high_priority, timeout_days
    )
    return {
        "session_id": str(session.id),
        "is_high_priority": session.is_high_priority,
        "priority_timeout_days": session.priority_timeout_days,
    }


@router.get("/{session_id}/lazy-load", response_model=dict)
async def lazy_load_session(
    session_id: str,
    scroll_to_bottom: bool = Query(True, description="Scroll to bottom on load"),
) -> dict:
    """Lazy-load a session - auto-load from most recent chat location."""
    return await session_manager_service.lazy_load_session(
        session_id=session_id,
        scroll_to_bottom=scroll_to_bottom,
    )


# ---------------------------------------------------------------------------
# Session Progression & Offloading
# ---------------------------------------------------------------------------


@router.post("/{session_id}/progress", response_model=dict)
async def progress_session(
    session_id: str, request: ProgressSessionRequest
) -> dict:
    """
    Progress a session to a new one when context limit is reached.

    Auto-creates a new session carrying over the compacted context,
    notifies the user, and deletes the former session from the provider.
    """
    return await session_manager_service.progress_session(
        session_id=session_id,
        provider_id=request.provider_id,
        compacted_context=request.compacted_context,
        compacted_token_count=request.compacted_token_count,
        new_session_title=request.new_session_title,
        new_session_title_prefix=request.new_session_title_prefix,
    )


# ---------------------------------------------------------------------------
# Context Counter Endpoints
# ---------------------------------------------------------------------------


@router.get("/{session_id}/counters", response_model=List[dict])
async def get_session_counters(session_id: str) -> List[dict]:
    """Get all provider counters for a session."""
    return await context_counter_service.get_all_for_session(session_id)


@router.get("/{session_id}/counters/{provider_id}", response_model=dict)
async def get_session_counter(
    session_id: str, provider_id: str
) -> dict:
    """Get counter status for a specific session/provider."""
    status = await context_counter_service.get_status(session_id, provider_id)
    if not status:
        raise HTTPException(
            status_code=404,
            detail=f"Counter not found for session {session_id}, provider {provider_id}",
        )
    return status


@router.post(
    "/{session_id}/counters/{provider_id}/increment", response_model=dict
)
async def increment_counter(
    session_id: str,
    provider_id: str,
    request: CounterUpdateRequest,
) -> dict:
    """Increment token counter for a session/provider."""
    counter = await context_counter_service.increment_tokens(
        session_id=session_id,
        provider_id=provider_id,
        tokens=request.tokens,
        reasoning_tokens=request.reasoning_tokens,
        estimated_cost_delta=request.estimated_cost,
        messages_delta=request.messages_delta,
    )
    return {
        "session_id": session_id,
        "provider_id": provider_id,
        "token_count": counter.token_count,
        "reasoning_tokens": counter.reasoning_tokens,
        "estimated_cost": counter.estimated_cost,
        "total_messages": counter.total_messages,
    }


@router.post(
    "/{session_id}/counters/{provider_id}/notify-edit", response_model=dict
)
async def notify_prompt_edited(
    session_id: str,
    provider_id: str,
    request: PromptEditNotifyRequest,
) -> dict:
    """Notify that a prompt message was edited - update counters accordingly."""
    result = await session_manager_service.notify_prompt_edited(
        session_id=session_id,
        provider_id=provider_id,
        old_tokens=request.old_tokens,
        new_tokens=request.new_tokens,
        old_reasoning=request.old_reasoning,
        new_reasoning=request.new_reasoning,
        old_cost=request.old_cost,
        new_cost=request.new_cost,
    )
    return result


# ---------------------------------------------------------------------------
# Compaction Endpoints
# ---------------------------------------------------------------------------


@router.post("/{session_id}/compaction/check", response_model=dict)
async def check_compaction(
    session_id: str, request: CompactionCheckRequest
) -> dict:
    """Check if a session should auto-compact based on current usage."""
    return await context_compaction_service.should_auto_compact(
        session_id=session_id,
        provider_id=request.provider_id,
        current_usage_ratio=request.current_usage_ratio,
    )


@router.post("/{session_id}/compaction/manual", response_model=dict)
async def manual_compaction(
    session_id: str,
    provider_id: str = Query(..., description="Provider ID"),
    compacted_context: str = Query(..., description="Compacted context text"),
    compacted_token_count: int = Query(..., description="Token count after compaction"),
    reasoning_tokens: int = Query(0, description="Reasoning tokens after compaction"),
) -> dict:
    """Manually compact a session context (retains 100% of actual info)."""
    return await context_compaction_service.compact_session_context(
        session_id=session_id,
        provider_id=provider_id,
        compacted_context=compacted_context,
        compacted_token_count=compacted_token_count,
        reasoning_tokens=reasoning_tokens,
    )


@router.post("/{session_id}/compaction/mark-compacted", response_model=dict)
async def mark_compacted(
    session_id: str,
    provider_id: str = Query(..., description="Provider ID"),
) -> dict:
    """Mark a session as compacted (offloaded to new session)."""
    await context_compaction_service.mark_session_compacted(
        session_id=session_id,
        provider_id=provider_id,
    )
    return {"session_id": session_id, "provider_id": provider_id, "compacted": True}


# ---------------------------------------------------------------------------
# Session Series Endpoints
# ---------------------------------------------------------------------------


@router.get("/{session_id}/series", response_model=List[dict])
async def get_session_series(session_id: str) -> List[dict]:
    """Get provider session series for a session."""
    rows = await repo_query(
        "SELECT * FROM session_series WHERE session_id = $sid ORDER BY series_order ASC",
        {"sid": ensure_record_id(session_id)},
    )
    return [
        {
            "series_id": str(row["id"]),
            "session_id": row["session_id"],
            "provider_id": row["provider_id"],
            "provider_session_id": row["provider_session_id"],
            "series_order": row["series_order"],
            "is_active": row["is_active"],
            "offloaded_at": row.get("offloaded_at"),
            "previous_session_id": row.get("previous_session_id"),
        }
        for row in rows
    ]


@router.get("/{session_id}/summary", response_model=dict)
async def get_session_summary(session_id: str) -> dict:
    """Get a complete session summary including counters, stack, and series."""
    session = await session_manager_service.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")

    counters = await context_counter_service.get_all_for_session(session_id)
    series = await repo_query(
        "SELECT * FROM session_series WHERE session_id = $sid ORDER BY series_order ASC",
        {"sid": ensure_record_id(session_id)},
    )

    return {
        "session_id": str(session.id),
        "title": session.title,
        "model_override": session.model_override,
        "session_type": session.session_type,
        "stack_id": session.stack_id,
        "stack_position": session.stack_position,
        "is_high_priority": session.is_high_priority,
        "priority_timeout_days": session.priority_timeout_days,
        "provider_session_id": session.provider_session_id,
        "context_tokens": session.context_tokens,
        "context_compacted": session.context_compacted,
        "context_compacted_at": (
            _iso(session.context_compacted)
            if session.context_compacted
            else None
        ),
        "counters": counters,
        "series": [
            {
                "provider_id": s["provider_id"],
                "provider_session_id": s["provider_session_id"],
                "series_order": s["series_order"],
                "is_active": s["is_active"],
                "offloaded_at": s.get("offloaded_at"),
                "previous_session_id": s.get("previous_session_id"),
            }
            for s in series
        ],
        "created": _iso(session.created),
        "updated": _iso(session.updated),
    }
