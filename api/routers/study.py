"""
Study suite API for ON++.

Provides study metrics, progress tracking, and learning analytics
derived from review cards, focus sessions, and transformation output.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.focus import FocusSession, FocusStatus
from open_notebook.domain.notebook import Note, Notebook, Source
from open_notebook.domain.study_block import StudyBlock, BlockStatus, BlockType
from open_notebook.exceptions import InvalidInputError, NotFoundError
from open_notebook.metrics.summary import compute_summary, build_summary
from open_notebook.review import store as review_store
from open_notebook.services.flashcard_generator import flashcard_generator

router = APIRouter(prefix="/study", tags=["study"])


# ── Request/Response models ─────────────────────────────────────────


class StudySummary(BaseModel):
    due_count: int
    reviews_today: int
    lapses_7d: int
    median_ms: Optional[int] = None
    streak_days: int
    focus_minutes_7d: int


class StudyProgress(BaseModel):
    total_cards: int
    reviewed_cards: int
    pending_cards: int
    average_retention: float
    cards_by_tag: Dict[str, int]
    recent_activity: List[Dict[str, Any]]


class StudyBlock(BaseModel):
    notebook_id: Optional[str] = None
    block_type: str = Field(
        pattern="^(study|flashcard|assessment|break)$",
        description="Type of study block",
    )
    planned_minutes: int = Field(default=25, ge=5, le=480)
    started_at: Optional[datetime] = None


class StudyBlockResponse(BaseModel):
    id: str
    notebook_id: Optional[str]
    block_type: str
    planned_minutes: int
    started_at: Optional[str]
    ended_at: Optional[str]
    status: str


class FocusSessionCreate(BaseModel):
    notebook_id: Optional[str] = None
    preset: str = Field("pomodoro", description="Session preset (pomodoro, etc.)")
    planned_seconds: int = Field(
        1500, ge=60, le=3600, description="Planned duration in seconds"
    )


class FocusSessionResponse(BaseModel):
    id: str
    notebook_id: Optional[str]
    preset: str
    planned_seconds: int
    status: str
    started_at: Optional[str]
    ended_at: Optional[str]


# ── Endpoints ───────────────────────────────────────────────────────


@router.get("/summary", response_model=StudySummary)
async def study_summary():
    """Get study summary metrics (due cards, retention, streaks, focus time)."""
    try:
        summary = await build_summary()
        return StudySummary(
            due_count=summary.get("due_count", 0),
            reviews_today=summary.get("reviews_today", 0),
            lapses_7d=summary.get("lapses_7d", 0),
            median_ms=summary.get("median_ms"),
            streak_days=summary.get("streak_days", 0),
            focus_minutes_7d=summary.get("focus_minutes_7d", 0),
        )
    except Exception as e:
        logger.warning(f"study summary failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to build study summary")


@router.get("/progress", response_model=StudyProgress)
async def study_progress():
    """Get detailed study progress across all cards and sessions."""
    try:
        # Get all flashcards
        cards: List[Dict[str, Any]] = []
        try:
            cards = await repo_query(
                "SELECT id, status, model, tags FROM flashcard"
            ) or []
        except Exception as e:
            logger.warning(f"flashcard query failed: {e}")
            cards = []

        total = len(cards)
        reviewed = sum(1 for c in cards if c.get("status") == "approved")
        pending = sum(1 for c in cards if c.get("status") != "approved")

        # Count cards by tag
        tags_count: Dict[str, int] = {}
        for c in cards:
            tags = c.get("tags") or []
            if isinstance(tags, str):
                try:
                    import json
                    tags = json.loads(tags)
                except Exception:
                    tags = [tags] if tags else []
            if not isinstance(tags, list):
                tags = []
            for tag in tags:
                tags_count[tag] = tags_count.get(tag, 0) + 1

        # Recent activity from review_history
        recent_activity: List[Dict[str, Any]] = []
        try:
            now = datetime.now(timezone.utc)
            since = (now - timedelta(days=7)).isoformat()
            recent = await repo_query(
                "SELECT card_id, rating, reviewed_at FROM review_history "
                "WHERE reviewed_at >= $since ORDER BY reviewed_at DESC LIMIT 50",
                {"since": since},
            ) or []
            recent_activity = [
                {
                    "card_id": r.get("card_id"),
                    "rating": r.get("rating"),
                    "reviewed_at": r.get("reviewed_at"),
                }
                for r in recent
            ]
        except Exception as e:
            logger.warning(f"review_history query failed: {e}")

        # Average retention
        avg_retention = 0.0
        try:
            all_grades = await repo_query(
                "SELECT rating FROM review_history ORDER BY reviewed_at DESC LIMIT 1000"
            ) or []
            if all_grades:
                total_grades = len(all_grades)
                positive = sum(
                    1
                    for g in all_grades
                    if int(g.get("rating", 0)) in (3, 4)
                )
                avg_retention = positive / total_grades if total_grades > 0 else 0.0
        except Exception as e:
            logger.warning(f"review_history grades query failed: {e}")

        return StudyProgress(
            total_cards=total,
            reviewed_cards=reviewed,
            pending_cards=pending,
            average_retention=round(avg_retention, 2),
            cards_by_tag=tags_count,
            recent_activity=recent_activity,
        )
    except Exception as e:
        logger.exception(f"study progress failed unexpectedly: {e}")
        raise HTTPException(status_code=500, detail="Failed to get study progress")


@router.post("/blocks", response_model=StudyBlockResponse)
async def create_study_block(block: StudyBlock):
    """Create a study block session via the StudyBlock domain model."""
    try:
        sb = StudyBlock(
            notebook_id=block.notebook_id,
            block_type=block.block_type,
            planned_minutes=block.planned_minutes,
            status="planned",
            started_at=block.started_at,
        )
        await sb.save()
        actual = sb.actual_minutes_computed()
        return StudyBlockResponse(
            id=str(sb.id),
            notebook_id=sb.notebook_id,
            block_type=sb.block_type,
            planned_minutes=sb.planned_minutes,
            started_at=str(sb.started_at) if sb.started_at else None,
            ended_at=str(sb.ended_at) if sb.ended_at else None,
            status=sb.status,
            actual_minutes=actual,
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.warning(f"create study block failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create study block")


@router.get("/blocks", response_model=List[StudyBlockResponse])
async def list_study_blocks(
    notebook_id: Optional[str] = Query(None, description="Filter by notebook"),
    status: Optional[str] = Query(None, description="Filter by status"),
):
    """List study blocks via the StudyBlock domain model."""
    try:
        blocks = await StudyBlock.get_all(order_by="created desc")
        filtered: List[StudyBlock] = []
        for b in blocks:
            if notebook_id and b.notebook_id != notebook_id:
                continue
            if status and b.status != status:
                continue
            filtered.append(b)

        return [
            StudyBlockResponse(
                id=str(b.id),
                notebook_id=b.notebook_id,
                block_type=b.block_type,
                planned_minutes=b.planned_minutes,
                started_at=str(b.started_at) if b.started_at else None,
                ended_at=str(b.ended_at) if b.ended_at else None,
                status=b.status,
                actual_minutes=b.actual_minutes_computed(),
            )
            for b in filtered
        ]
    except Exception as e:
        logger.warning(f"list study blocks failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list study blocks")


@router.put("/blocks/{block_id}/end")
async def end_study_block(block_id: str):
    """End an active study block via the StudyBlock domain model."""
    try:
        sb = await StudyBlock.get(block_id)
        if sb.status != "active":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot end a block in status '{sb.status}'",
            )
        await sb.complete()
        return {"message": "Study block ended", "block_id": block_id}
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Study block not found")
    except Exception as e:
        logger.warning(f"end study block failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to end study block")


@router.post("/sessions", response_model=FocusSessionResponse)
async def create_focus_session(session: FocusSessionCreate):
    """Create a focus session (execution telemetry container)."""
    try:
        fs = FocusSession(
            notebook_id=session.notebook_id,
            preset=session.preset,
            planned_seconds=session.planned_seconds,
            status="running",
            started_at=datetime.now(timezone.utc),
        )
        await fs.save()
        return FocusSessionResponse(
            id=str(fs.id),
            notebook_id=fs.notebook_id,
            preset=fs.preset,
            planned_seconds=fs.planned_seconds,
            status=fs.status,
            started_at=str(fs.started_at) if fs.started_at else None,
            ended_at=str(fs.ended_at) if fs.ended_at else None,
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.warning(f"create focus session failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create focus session")


@router.get("/sessions", response_model=List[FocusSessionResponse])
async def list_focus_sessions(
    notebook_id: Optional[str] = Query(None, description="Filter by notebook"),
    status: Optional[str] = Query(None, description="Filter by status"),
):
    """List focus sessions, optionally filtered by notebook and status."""
    try:
        sessions = await FocusSession.get_all(order_by="started_at desc")
        filtered: List[FocusSession] = []
        for s in sessions:
            if notebook_id and s.notebook_id != notebook_id:
                continue
            if status and s.status != status:
                continue
            filtered.append(s)

        return [
            FocusSessionResponse(
                id=str(s.id),
                notebook_id=s.notebook_id,
                preset=s.preset,
                planned_seconds=s.planned_seconds,
                status=s.status,
                started_at=str(s.started_at) if s.started_at else None,
                ended_at=str(s.ended_at) if s.ended_at else None,
            )
            for s in filtered
        ]
    except Exception as e:
        logger.warning(f"list focus sessions failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list focus sessions")


@router.post("/sessions/{session_id}/end")
async def end_focus_session(session_id: str, status: str = Query("completed")):
    """End a focus session."""
    try:
        fs = await FocusSession.get(session_id)
        if fs.status != "running":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot end a session in status '{fs.status}'",
            )
        fs.status = status  # type: ignore[assignment]
        fs.ended_at = datetime.now(timezone.utc)
        await fs.save()
        return {"message": "Focus session ended", "session_id": session_id, "status": status}
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Focus session not found")
    except Exception as e:
        logger.warning(f"end focus session failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to end focus session")


@router.get("/due-cards")
async def study_due_cards(limit: int = Query(default=50, le=200)):
    """Get cards due for review."""
    try:
        due = await review_store.list_due_cards(limit=limit)
        return due
    except Exception as e:
        logger.warning(f"study due cards failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to get due cards")


@router.get("/debug/progress")
async def debug_progress():
    """Debug endpoint to test individual queries."""
    from open_notebook.database.repository import repo_query

    results = {}
    
    try:
        cards = await repo_query("SELECT id, status, model, tags FROM flashcard")
        results["flashcard_count"] = len(cards) if cards else 0
        results["flashcard_sample"] = cards[:2] if cards else []
    except Exception as e:
        results["flashcard_error"] = f"{type(e).__name__}: {str(e)}"

    try:
        grades = await repo_query("SELECT rating FROM review_history ORDER BY reviewed_at DESC LIMIT 1000")
        results["review_history_count"] = len(grades) if grades else 0
    except Exception as e:
        results["review_history_error"] = f"{type(e).__name__}: {str(e)}"

    try:
        focus = await repo_query("SELECT started_at, ended_at FROM focus_session")
        results["focus_count"] = len(focus) if focus else 0
    except Exception as e:
        results["focus_error"] = f"{type(e).__name__}: {str(e)}"

    return results


class StudyAnalytics(BaseModel):
    retention_trend: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Retention % over time (30 days, daily buckets)",
    )
    cards_added_vs_reviewed: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Cards added vs. reviewed per day (30 days)",
    )
    target_retention: float = Field(
        default=0.9, description="FSRS target retention rate"
    )
    current_retention: float = Field(
        default=0.0, description="Current overall retention rate"
    )
    leeches: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Top 10 cards by lapses (highest lapse count first)",
    )
    per_notebook_due: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Due card count per notebook",
    )
    forecast_30d: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Forecast: cards due per day (next 30 days)",
    )


@router.get("/analytics", response_model=StudyAnalytics)
async def study_analytics():
    """Comprehensive study analytics: retention trends, leeches, per-notebook due counts, forecast."""
    try:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)

        # --- Retention trend (last 30 days, daily buckets) ---
        retention_trend: List[Dict[str, Any]] = []
        try:
            since = (now - timedelta(days=30)).isoformat()
            grades = await repo_query(
                "SELECT rating, reviewed_at FROM review_history WHERE reviewed_at >= $since ORDER BY reviewed_at ASC",
                {"since": since},
            ) or []
            # Group by day, compute retention (good+easy / total).
            # review_history stores rating as int (1=again, 2=hard, 3=good, 4=easy).
            from collections import defaultdict

            _POSITIVE_RATINGS = {3, 4}  # good, easy
            daily: Dict[str, Dict[str, int]] = defaultdict(lambda: {"good": 0, "total": 0})
            for g in grades:
                day = str(g.get("reviewed_at", ""))[:10]
                daily[day]["total"] += 1
                if g.get("rating") in _POSITIVE_RATINGS:
                    daily[day]["good"] += 1
            for day in sorted(daily.keys()):
                d = daily[day]
                retention = d["good"] / d["total"] if d["total"] > 0 else 0.0
                retention_trend.append(
                    {"day": day, "retention": round(retention, 3)}
                )
        except Exception as e:
            logger.warning(f"retention trend query failed: {e}")

        # --- Cards added vs. reviewed per day (30 days) ---
        added_vs_reviewed: List[Dict[str, Any]] = []
        try:
            cards = await repo_query("SELECT created, status FROM flashcard") or []
            from collections import defaultdict as dd

            daily_added: Dict[str, int] = defaultdict(int)
            daily_reviewed: Dict[str, int] = defaultdict(int)
            for c in cards:
                day = str(c.get("created", ""))[:10]
                daily_added[day] += 1
                if c.get("status") == "approved":
                    daily_reviewed[day] += 1
            all_days = sorted(set(list(daily_added.keys()) + list(daily_reviewed.keys())))
            for day in all_days[-30:]:
                added_vs_reviewed.append(
                    {
                        "day": day,
                        "added": daily_added.get(day, 0),
                        "reviewed": daily_reviewed.get(day, 0),
                    }
                )
        except Exception as e:
            logger.warning(f"added vs reviewed query failed: {e}")

        # --- Current retention ---
        current_retention = 0.0
        try:
            all_grades = await repo_query(
                "SELECT rating FROM review_history ORDER BY reviewed_at DESC LIMIT 1000"
            ) or []
            if all_grades:
                total = len(all_grades)
                positive = sum(1 for g in all_grades if g.get("rating") in _POSITIVE_RATINGS)
                current_retention = round(positive / total, 3) if total > 0 else 0.0
        except Exception as e:
            logger.warning(f"current retention query failed: {e}")

        # --- Leeches (top 10 by lapses) ---
        leeches: List[Dict[str, Any]] = []
        try:
            all_cards = await repo_query(
                "SELECT id, front, back, lapses, status FROM flashcard WHERE lapses > 0 ORDER BY lapses DESC LIMIT 10"
            ) or []
            leeches = [
                {
                    "id": c.get("id"),
                    "front": c.get("front", ""),
                    "back": c.get("back", ""),
                    "lapses": c.get("lapses", 0),
                    "status": c.get("status", ""),
                }
                for c in all_cards
            ]
        except Exception as e:
            logger.warning(f"leeches query failed: {e}")

        # --- Per-notebook due counts ---
        per_notebook_due: List[Dict[str, Any]] = []
        try:
            notebooks = await repo_query(
                "SELECT id, name FROM notebook ORDER BY name"
            ) or []
            for nb in notebooks:
                due_count = 0
                try:
                    due = await repo_query(
                        "SELECT id FROM flashcard WHERE notebook_id = $nid AND status = 'approved' AND due <= time::now()",
                        {"nid": nb.get("id")},
                    ) or []
                    due_count = len(due)
                except Exception:
                    due_count = 0
                per_notebook_due.append(
                    {
                        "notebook_id": nb.get("id"),
                        "notebook_name": nb.get("name", ""),
                        "due_count": due_count,
                    }
                )
            per_notebook_due.sort(key=lambda x: x["due_count"], reverse=True)
        except Exception as e:
            logger.warning(f"per-notebook due query failed: {e}")

        # --- Forecast 30 days ---
        forecast_30d: List[Dict[str, Any]] = []
        try:
            due_cards = await repo_query(
                "SELECT due FROM flashcard WHERE status = 'approved' AND due > time::now() ORDER BY due ASC"
            ) or []
            from collections import defaultdict as dd

            daily_due: Dict[str, int] = defaultdict(int)
            for c in due_cards:
                day = str(c.get("due", ""))[:10]
                daily_due[day] += 1
            # Generate next 30 days
            for i in range(30):
                day = (now + timedelta(days=i)).strftime("%Y-%m-%d")
                forecast_30d.append({"day": day, "due_count": daily_due.get(day, 0)})
        except Exception as e:
            logger.warning(f"forecast query failed: {e}")

        return StudyAnalytics(
            retention_trend=retention_trend,
            cards_added_vs_reviewed=added_vs_reviewed,
            target_retention=0.9,
            current_retention=current_retention,
            leeches=leeches,
            per_notebook_due=per_notebook_due,
            forecast_30d=forecast_30d,
        )
    except Exception as e:
        logger.exception(f"study analytics failed unexpectedly: {e}")
        raise HTTPException(status_code=500, detail="Failed to get study analytics")


# ── Today view: unified "what to study now" ───────────────────────────────

class DueCardSummary(BaseModel):
    card_id: str
    front: str
    back: Optional[str] = None
    notebook_id: Optional[str]
    notebook_name: Optional[str] = None
    state: Optional[str]
    overdue_days: Optional[int] = None


class TodayView(BaseModel):
    due_cards: List[DueCardSummary]
    due_count: int
    notebooks_due: List[Dict[str, Any]]
    recommendation: str


@router.get("/today", response_model=TodayView)
async def study_today(limit: int = Query(default=50, le=200)):
    """Unified "what to study today" view across all notebooks.

    Combines due flashcards, overdue study blocks, and weak topics into a
    single ordered list. The entry point for daily study sessions.
    """
    try:
        # Get due cards across all notebooks
        due_cards_raw = await review_store.list_due_cards(limit=limit)

        # Build card summaries with notebook names
        card_summaries: List[DueCardSummary] = []
        notebooks_due: Dict[str, Dict[str, Any]] = {}

        for card in due_cards_raw:
            nb_id = card.get("notebook_id")
            nb_name = card.get("notebook_title", "Unknown")

            # Track per-notebook counts
            if nb_id:
                if nb_id not in notebooks_due:
                    notebooks_due[nb_id] = {"notebook_id": nb_id, "notebook_name": nb_name, "due_count": 0}
                notebooks_due[nb_id]["due_count"] += 1

            # Compute overdue days
            due_date = card.get("due")
            overdue_days = None
            if due_date:
                try:
                    due_dt = datetime.fromisoformat(str(due_date))
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=timezone.utc)
                    overdue_days = max(0, (datetime.now(timezone.utc) - due_dt).days)
                except Exception:
                    pass

            card_summaries.append(DueCardSummary(
                card_id=str(card.get("id", "")),
                front=str(card.get("front", "")),
                back=str(card.get("back", "")) if card.get("back") else None,
                notebook_id=nb_id,
                notebook_name=nb_name,
                state=str(card.get("state", "unknown")),
                overdue_days=overdue_days,
            ))

        # Sort by overdue days (most overdue first), then by card_id
        card_summaries.sort(key=lambda c: (-(c.overdue_days or 0), c.card_id))

        # Build recommendation
        total_due = len(card_summaries)
        if total_due == 0:
            recommendation = "All caught up! No cards due for review today."
        elif total_due <= 10:
            recommendation = f"{total_due} card(s) due. Great time for a quick review session."
        elif total_due <= 30:
            recommendation = f"{total_due} cards due. Consider a focused {min(total_due, 20)}-card review session."
        else:
            recommendation = f"{total_due} cards due. Consider breaking into multiple study blocks today."

        return TodayView(
            due_cards=card_summaries,
            due_count=total_due,
            notebooks_due=list(notebooks_due.values()),
            recommendation=recommendation,
        )
    except Exception as e:
        logger.exception(f"study today failed unexpectedly: {e}")
        raise HTTPException(status_code=500, detail="Failed to get today's study view")


# ── Flashcard generation from sources ─────────────────────────────────────

class FlashcardGenerateRequest(BaseModel):
    source_id: str = Field(..., description="Source record ID to generate flashcards from")
    count: int = Field(default=10, ge=1, le=50, description="Number of flashcards to generate")
    card_type: str = Field(default="basic", pattern="^(basic|cloze)$", description="Card type: basic or cloze")


class FlashcardGenerateResponse(BaseModel):
    ok: bool
    generated: int
    skipped: int
    cards: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    # Pause-on-cloud-fail mode
    paused: bool = False
    job_id: Optional[str] = None
    retry_after: Optional[str] = None


@router.post("/generate-flashcards", response_model=FlashcardGenerateResponse)
async def generate_flashcards_from_source(request: FlashcardGenerateRequest):
    """Generate flashcards from a source's extracted text.

    Uses the regulated pipeline with dense_facts tier for small-model safety.
    Cards are saved as drafts (approval gate) before entering review.
    """
    try:
        from open_notebook.domain.flashcard import Flashcard

        # Load the source
        source = await Source.get(request.source_id)
        if not source:
            raise HTTPException(status_code=404, detail=f"Source {request.source_id} not found")

        # Lock check: blocked if notebook is locked
        src_nb_id = source.notebook_id
        if src_nb_id is not None:
            try:
                if hasattr(src_nb_id, "table_name"):
                    nb_id_str = str(src_nb_id)
                else:
                    nb_id_str = str(src_nb_id)
                from open_notebook.domain.notebook import Notebook

                nb = await Notebook.get(nb_id_str)
                if nb and nb.status == "locked":
                    raise HTTPException(
                        status_code=403,
                        detail="Notebook is locked — card generation blocked. Unlock in notebook settings.",
                    )
            except Exception:
                # If we can't resolve the notebook, skip the lock check
                pass

        # Prefer canonical Markdown (LLM-canonicalized, 100% context) over raw
        # extracted text when available; fall back to full_text otherwise.
        text = source.canonical_text or source.full_text or ""
        if not text or not text.strip():
            return FlashcardGenerateResponse(
                ok=False,
                generated=0,
                skipped=0,
                error=f"Source {request.source_id} has no extractable text",
            )

        # Generate flashcards via regulated pipeline
        result = await flashcard_generator.generate(
            text,
            notebook_id=source.notebook_id,
            source_id=request.source_id,
            language=source.language or "en",
            card_type=request.card_type,
            count=request.count,
        )

        if result.paused:
            return JSONResponse(
                status_code=202,
                content={
                    "ok": False,
                    "generated": 0,
                    "skipped": 0,
                    "error": result.error or "Cloud providers exhausted; job paused",
                    "provider_used": None,
                    "artifact_tier_used": result.artifact_tier_used,
                    "latency_ms": result.latency_ms,
                    "paused": True,
                    "job_id": result.job_id,
                    "retry_after": result.retry_after,
                },
            )

        if not result.ok:
            return FlashcardGenerateResponse(
                ok=False,
                generated=0,
                skipped=0,
                error=result.error or "Generation failed",
            )

        card_dicts = []
        for card_data in (result.cards or []):
            card_dicts.append({
                "template_id": card_data.get("template_id", card_data.get("model", "basic")),
                "front": card_data.get("front", ""),
                "back": card_data.get("back", ""),
                "cloze_text": card_data.get("cloze_text"),
                "hint": card_data.get("hint"),
                "chunk_id": card_data.get("chunk_id"),
                "tags": list(card_data.get("tags") or []),
            })

        return FlashcardGenerateResponse(
            ok=True,
            generated=len(card_dicts),
            skipped=0,
            cards=card_dicts,
            provider_used=result.provider_used,
            artifact_tier_used=result.artifact_tier_used,
            latency_ms=result.latency_ms,
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        logger.exception(f"flashcard generation failed: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate flashcards: {str(e)}")


@router.get("/jobs/{job_id}", response_model=Dict[str, Any])
async def get_job_status(job_id: str):
    """Get the status of a pending (paused) flashcard generation job.

    Used by the frontend to poll a job that was paused due to
    ``pause_on_cloud_fail`` mode.
    """
    from open_notebook.services.runtime_settings import get_pending_jobs

    jobs = await get_pending_jobs()
    job = None
    for jid, jdata in jobs.items():
        if jdata.get("job_id") == job_id or jid == job_id or jid.endswith(f":{job_id}"):
            job = jdata
            break
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    return {
        "job_id": job.get("job_id"),
        "status": job.get("status"),
        "source_id": job.get("source_id"),
        "count": job.get("count"),
        "mode": job.get("mode"),
        "paused_at": job.get("paused_at"),
        "retry_after": job.get("retry_after"),
        "provider_locked_to": job.get("provider_locked_to"),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
    }


@router.get("/jobs/pending", response_model=List[Dict[str, Any]])
async def list_pending_jobs():
    """List all paused cloud-unavailable jobs for dashboard visibility.

    Returns each paused job with retry_count and next_retry_at so the
    dashboard can show a Paused Jobs panel and dead-letter notification.
    """
    from open_notebook.services.runtime_settings import get_pending_jobs

    jobs = await get_pending_jobs()
    result = []
    for jid, jdata in jobs.items():
        if jdata.get("status") in ("paused_cloud_unavailable", "dead_letter_cloud_unavailable"):
            result.append({
                "job_id": jdata.get("job_id"),
                "status": jdata.get("status"),
                "source_id": jdata.get("source_id"),
                "count": jdata.get("count"),
                "mode": jdata.get("mode"),
                "retry_count": jdata.get("retry_count", 0),
                "retry_interval_seconds": jdata.get("retry_interval_seconds", 30),
                "next_retry_at": jdata.get("next_retry_at"),
                "paused_at": jdata.get("paused_at"),
                "updated_at": jdata.get("updated_at"),
                "error": jdata.get("error"),
            })
    return result


@router.post("/jobs/{job_id}/retry", response_model=Dict[str, Any])
async def retry_paused_job(job_id: str):
    """Retry a paused flashcard generation job.

    Re-dispatches the job through the regulated pipeline. If cloud providers
    are now available, the job completes normally. If still unavailable,
    the job remains paused (or fails if the retry cap has been hit).
    """
    from open_notebook.services.runtime_settings import (
        get_pending_jobs,
        update_pending_job,
    )
    from open_notebook.services.flashcard_generator import FlashcardGenerator

    jobs = await get_pending_jobs()
    job = None
    for jid, jdata in jobs.items():
        if jdata.get("job_id") == job_id or jid == job_id or jid.endswith(f":{job_id}"):
            job = jdata
            break
    if not job:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    if job.get("status") != "paused_cloud_unavailable":
        raise HTTPException(
            status_code=400,
            detail=f"Job {job_id} is not in paused state (status: {job.get('status')})",
        )

    source_id = job.get("source_id")
    count = job.get("count", 10)

    # Load source text
    from open_notebook.domain.notebook import Source

    source = await Source.get(source_id)
    if not source:
        raise HTTPException(status_code=404, detail=f"Source {source_id} not found")

    text = source.full_text or ""
    if not text or not text.strip():
        await update_pending_job(
            job_id=job_id,
            status="failed_cloud_unavailable",
            error="Source has no extractable text",
        )
        return {
            "job_id": job_id,
            "status": "failed_cloud_unavailable",
            "error": "Source has no extractable text",
        }

    # Dispatch via regulated pipeline (will try cloud, fall to Ollama if needed)
    generator = FlashcardGenerator()
    result = await generator.generate(
        source_text=text,
        notebook_id=str(source.notebook_id) if source.notebook_id else None,
        source_id=source_id,
        language=source.language or "en",
        card_type="basic",
        count=count,
    )

    if result.ok:
        await update_pending_job(
            job_id=job_id,
            status="completed",
            generated=result.count,
            provider_used=result.provider_used,
        )
        return {
            "job_id": job_id,
            "status": "completed",
            "generated": result.count,
            "provider_used": result.provider_used,
        }
    else:
        # Still failed → keep paused (or mark as failed if retry cap exceeded)
        await update_pending_job(
            job_id=job_id,
            status="paused_cloud_unavailable",
            error=result.error or "Generation failed again",
        )
        return {
            "job_id": job_id,
            "status": "paused_cloud_unavailable",
            "error": result.error or "Generation failed again",
        }


# ── Source → Note with citation ─────────────────────────────────────────


class NoteFromSourceRequest(BaseModel):
    source_id: str = Field(..., description="Source ID to create note from")
    notebook_id: str = Field(..., description="Notebook ID to save the note into")
    title: Optional[str] = Field(None, description="Note title (defaults to source title)")
    content: Optional[str] = Field(None, description="Note content (defaults to source summary)")
    cue_questions: Optional[str] = Field(None, description="Cornell Notes cue questions")
    summary: Optional[str] = Field(None, description="Cornell Notes summary")
    citation: Optional[str] = Field(None, description="Custom citation text")


class NoteFromSourceResponse(BaseModel):
    ok: bool
    note_id: Optional[str] = None
    title: Optional[str] = None
    error: Optional[str] = None


@router.post("/notes/from-source", response_model=NoteFromSourceResponse)
async def create_note_from_source(request: NoteFromSourceRequest):
    """Create a Cornell Note from a source with citation back to the source.

    Used for quick-note creation during flashcard review. The note is linked
    to both the source (source_id) and the notebook, preserving provenance.
    """
    try:
        source = await Source.get(request.source_id)
        if not source:
            raise HTTPException(
                status_code=404, detail=f"Source {request.source_id} not found"
            )

        note = Note(
            title=request.title or source.title or "Untitled note",
            content=request.content or source.full_text or "",
            note_type="human",
            source_id=request.source_id.split(":", 1)[-1] if ":" in request.source_id else request.source_id,
            source_citation=request.citation or (
                f"{source.title or 'Untitled source'} — source:{request.source_id}"
            ),
            cue_questions=request.cue_questions,
            summary=request.summary,
        )
        await note.save()
        await note.add_to_notebook(request.notebook_id)

        return NoteFromSourceResponse(
            ok=True,
            note_id=str(note.id),
            title=note.title,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"create note from source failed: {e}")
        raise HTTPException(
            status_code=500, detail=f"Failed to create note from source: {str(e)}"
        )


# ── Batch flashcard generation ──────────────────────────────────────────


class BatchFlashcardGenerateRequest(BaseModel):
    notebook_id: str = Field(..., description="Notebook ID to generate cards for")
    source_ids: Optional[List[str]] = Field(
        None, description="Specific source IDs (all notebook sources if omitted)"
    )
    count: int = Field(default=20, ge=1, le=50, description="Cards per source")
    card_type: str = Field(default="basic", pattern="^(basic|cloze)$")
    artifact_tier: str = Field(default="dense_facts")


class BatchFlashcardGenerateResponse(BaseModel):
    ok: bool
    total_sources: int
    total_generated: int
    total_skipped: int
    results: List[Dict[str, Any]] = Field(default_factory=list)
    errors: List[Dict[str, str]] = Field(default_factory=list)


@router.post("/generate-flashcards-batch", response_model=BatchFlashcardGenerateResponse)
async def generate_flashcards_batch(request: BatchFlashcardGenerateRequest):
    """Generate flashcards for multiple sources in a notebook.

    Iterates over all sources in the notebook (or specified source_ids)
    and generates flashcards for each. Returns per-source results.
    """
    try:
        # Lock check: blocked if notebook is locked
        from open_notebook.domain.notebook import Notebook

        nb = await Notebook.get(request.notebook_id)
        if nb and nb.status == "locked":
            raise HTTPException(
                status_code=403,
                detail="Notebook is locked — card generation blocked. Unlock in notebook settings.",
            )

        # Resolve source list
        if request.source_ids:
            source_ids = request.source_ids
        else:
            # Query sources directly by notebook_id field (reliable, not graph edges)
            src_rows = await repo_query(
                "SELECT id FROM source WHERE notebook_id = $nid",
                {"nid": ensure_record_id(request.notebook_id)},
            )
            source_ids = [str(row.get("id", "")) for row in src_rows if row.get("id")]

        if not source_ids:
            return BatchFlashcardGenerateResponse(
                ok=True,
                total_sources=0,
                total_generated=0,
                total_skipped=0,
                results=[],
                errors=[],
            )

        results = []
        errors = []
        total_generated = 0
        total_skipped = 0

        for source_id in source_ids:
            try:
                source = await Source.get(source_id)
                if not source:
                    errors.append({
                        "source_id": source_id,
                        "error": "Source not found",
                    })
                    continue

                text = source.full_text or ""
                if not text or not text.strip():
                    results.append({
                        "source_id": source_id,
                        "source_title": source.title or "Untitled",
                        "generated": 0,
                        "skipped": 0,
                        "error": "No extractable text",
                    })
                    continue

                result = await flashcard_generator.generate(
                    text,
                    notebook_id=request.notebook_id,
                    source_id=source_id,
                    language=source.language or "en",
                    card_type=request.card_type,  # type: ignore[arg-type]
                    count=request.count,
                    artifact_tier=request.artifact_tier,  # type: ignore[arg-type]
                )

                if result.ok:
                    total_generated += result.count
                    total_skipped += result.skipped_duplicates
                    results.append({
                        "source_id": source_id,
                        "source_title": source.title or "Untitled",
                        "generated": result.count,
                        "skipped": result.skipped_duplicates,
                        "provider_used": result.provider_used,
                        "artifact_tier_used": result.artifact_tier_used,
                        "latency_ms": result.latency_ms,
                    })
                else:
                    errors.append({
                        "source_id": source_id,
                        "error": result.error or "Generation failed",
                    })

            except Exception as e:
                errors.append({
                    "source_id": source_id,
                    "error": str(e),
                })

        return BatchFlashcardGenerateResponse(
            ok=len(errors) == 0,
            total_sources=len(source_ids),
            total_generated=total_generated,
            total_skipped=total_skipped,
            results=results,
            errors=errors,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"batch flashcard generation failed: {e}")
        raise HTTPException(
            status_code=500, detail=f"Batch generation failed: {str(e)}"
        )
