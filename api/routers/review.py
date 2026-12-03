from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.exceptions import OpenNotebookError
from open_notebook.review import store

router = APIRouter()


class GradeRequest(BaseModel):
    rating: str = Field(pattern="^(again|hard|good|easy)$")
    duration_ms: int = Field(default=0, ge=0)


@router.get("/review/due")
async def due_cards(
    limit: int = Query(default=50, le=200),
    notebook_id: str | None = Query(
        default=None, description="Filter due cards by notebook ID"
    ),
):
    """Cards due now (approved, scheduled past).

    Uses individual FSRS columns so SurrealDB can serve the query from the
    idx_flashcard_notebook_status_due index (migration 59).
    """
    try:
        return await store.list_due_cards(limit=limit, notebook_id=notebook_id)
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"review due failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list due cards")


@router.post("/review/grade/{card_id}")
async def grade_card_endpoint(card_id: str, body: GradeRequest):
    """Record one grade and advance FSRS-5 state (eager due computation)."""
    try:
        return await store.record_grade(
            card_id, body.rating, duration_ms=body.duration_ms
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"review grade failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to record grade")


@router.post("/review/undo/{card_id}")
async def undo_grade_endpoint(card_id: str):
    """Undo the most recent grade for a card.

    Restores the before-snapshot from the latest review_history row.
    """
    try:
        return await store.undo_grade(card_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"review undo failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to undo grade")


@router.get("/review/history/{card_id}")
async def review_history_endpoint(
    card_id: str, limit: int = Query(default=50, le=200)
):
    """Return review history for a card, newest first."""
    try:
        return await store.get_review_history(card_id, limit=limit)
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"review history failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to get review history")


@router.get("/review/retention")
async def retention_target():
    """The locked scheduling target (0.90, per-deck dial later)."""
    from open_notebook.review.scheduler import DESIRED_RETENTION

    return {"desired_retention": DESIRED_RETENTION}
