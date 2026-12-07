from typing import Optional

from fastapi import APIRouter, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from api.models import NoteResponse, SaveAsNoteRequest, SourceInsightResponse
from open_notebook.domain.notebook import Note, SourceInsight, ChatSession
from open_notebook.exceptions import (
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)

router = APIRouter()


@router.get("/insights/{insight_id}", response_model=SourceInsightResponse)
async def get_insight(insight_id: str):
    """Get a specific insight by ID."""
    try:
        insight = await SourceInsight.get(insight_id)
        if not insight:
            raise HTTPException(status_code=404, detail="Insight not found")

        # Get source ID from the insight relationship
        source = await insight.get_source()

        return SourceInsightResponse(
            id=insight.id or "",
            source_id=source.id or "",
            insight_type=insight.insight_type,
            content=insight.content,
            created=insight.created.isoformat() if insight.created else None,
            updated=insight.updated.isoformat() if insight.updated else None,
            provider_used=insight.provider_used,
            latency_ms=insight.latency_ms,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching insight {insight_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching insight")


@router.delete("/insights/{insight_id}")
async def delete_insight(insight_id: str):
    """Delete a specific insight."""
    try:
        insight = await SourceInsight.get(insight_id)
        if not insight:
            raise HTTPException(status_code=404, detail="Insight not found")

        await insight.delete()

        return {"message": "Insight deleted successfully"}
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting insight {insight_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error deleting insight")


@router.post("/insights/{insight_id}/save-as-note", response_model=NoteResponse)
async def save_insight_as_note(insight_id: str, request: SaveAsNoteRequest):
    """Convert an insight to a note."""
    try:
        insight = await SourceInsight.get(insight_id)
        if not insight:
            raise HTTPException(status_code=404, detail="Insight not found")

        # Use the existing save_as_note method from the domain model
        note = await insight.save_as_note(request.notebook_id)

        return NoteResponse(
            id=note.id or "",
            title=note.title,
            content=note.content,
            note_type=note.note_type,
            created=str(note.created),
            updated=str(note.updated),
        )
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error saving insight {insight_id} as note: {str(e)}")
        raise HTTPException(status_code=500, detail="Error saving insight as note")


class SaveChatMessageAsNoteRequest(BaseModel):
    message_id: str = Field(..., description="Chat message ID to save as a note")
    notebook_id: str = Field(..., description="Notebook ID to save the note into")
    title: Optional[str] = Field(
        None, description="Optional note title (auto-generated if omitted)"
    )


@router.post("/chat/messages/{message_id}/save-as-note", response_model=NoteResponse)
async def save_chat_message_as_note(
    message_id: str, request: SaveChatMessageAsNoteRequest
):
    """Save a chat message as a note in a notebook (P0-3).

    Creates a Note of type "ai" linked to the target notebook, preserving
    the message content as the note body. If no title is provided, one is
    auto-generated from the first words of the message.
    """
    if request.message_id != message_id:
        raise HTTPException(
            status_code=400, detail="message_id in path and body must match"
        )

    try:
        await Notebook.get(request.notebook_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    # Fetch the chat message from the SQLite checkpoint (LangGraph)
    # Chat messages are stored in the LangGraph checkpointer DB
    import sqlite3
    from open_notebook.config import LANGGRAPH_CHECKPOINT_FILE

    message_content = None
    try:
        conn = sqlite3.connect(LANGGRAPH_CHECKPOINT_FILE)
        conn.row_factory = sqlite3.Row
        # Check both chat and source_chat checkpointers (same file)
        cursor = conn.execute(
            """
            SELECT value FROM checkpoint
            WHERE key = 'channel_values::messages'
            LIMIT 1
            """
        )
        row = cursor.fetchone()
        if row:
            import json as _json

            data = _json.loads(row[0])
            # data is a list of messages; find the one with matching id
            if isinstance(data, list):
                for msg in data:
                    if isinstance(msg, dict) and msg.get("id") == message_id:
                        message_content = msg.get("content")
                        break
                    # Also check nested structure
                    if isinstance(msg, dict) and msg.get("kwargs", {}).get("id") == message_id:
                        message_content = msg.get("kwargs", {}).get("content")
                        break
        conn.close()
    except Exception as e:
        logger.warning(f"Could not read chat message {message_id} from checkpoint: {e}")

    if not message_content:
        raise HTTPException(
            status_code=404, detail=f"Chat message {message_id} not found"
        )

    # Auto-generate title if not provided
    note_title = request.title or (
        message_content[:60] + ("…" if len(message_content) > 60 else "")
    )

    try:
        note = Note(
            title=note_title,
            content=message_content,
            note_type="ai",
        )
        await note.save()
        await note.add_to_notebook(request.notebook_id)

        return NoteResponse(
            id=note.id or "",
            title=note.title,
            content=note.content,
            note_type=note.note_type,
            created=str(note.created),
            updated=str(note.updated),
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(
            f"Error saving chat message {message_id} as note: {str(e)}"
        )
        raise HTTPException(
            status_code=500, detail="Error saving chat message as note"
        )
