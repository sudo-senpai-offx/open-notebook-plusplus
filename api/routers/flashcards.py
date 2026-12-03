from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.database.repository import repo_query
from open_notebook.domain.flashcard import Flashcard, content_guid
from open_notebook.exceptions import (
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)
from open_notebook.review import store
from open_notebook.review.analytics import get_flashcard_analytics
from open_notebook.services.flashcard_generator import flashcard_generator

router = APIRouter()


class FlashcardEdit(BaseModel):
    front: Optional[str] = None
    back: Optional[str] = None
    cloze_text: Optional[str] = None
    tags: Optional[List[str]] = None


class FlashcardCreate(BaseModel):
    model: str = Field(pattern="^(basic|cloze)$")
    front: Optional[str] = None
    back: Optional[str] = None
    cloze_text: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    source_id: Optional[str] = None


class FlashcardImport(BaseModel):
    """Anki-compatible TSV import. Basic rows: front<TAB>back[<TAB>tags,].
    Cloze rows: one cloze text per line. Extras travel as tags."""

    format: str = Field(pattern="^(basic|cloze)$")
    text: str = Field(max_length=200_000)
    delimiter: str = Field(default="\t", max_length=1)


MAX_IMPORT_ROWS = 500


def _response(card) -> dict:
    return {
        "id": str(card.id),
        "source_id": card.source_id,
        "model": card.model,
        "front": card.front,
        "back": card.back,
        "cloze_text": card.cloze_text,
        "tags": list(card.tags or []),
        "guid": card.guid,
        "status": card.status,
    }


async def _load_or_404(card_id: str):
    try:
        return await Flashcard.get(card_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Card not found")


@router.get("/flashcards")
async def list_cards(
    status: Optional[str] = Query(default=None),
    source_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, le=500),
):
    """Inbox/bank listing with status + source filters."""
    if status is not None and status not in (
        "draft",
        "approved",
        "suspended",
        "tombstoned",
    ):
        raise HTTPException(status_code=400, detail="Bad status filter")
    try:
        clauses = []
        if status is not None:
            clauses.append("status = $status")
        if source_id is not None:
            clauses.append("source_id = $source_id")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = await repo_query(
            f"SELECT * FROM flashcard {where} ORDER BY created DESC LIMIT $limit",
            {"status": status, "source_id": source_id, "limit": limit},
        )
        return [dict(r) for r in (rows or [])]
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard list failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list cards")


@router.post("/flashcards")
async def create_card(body: FlashcardCreate):
    """Author a card manually. Always lands as a draft for the approval gate."""
    if body.model == "basic" and not (body.front or "").strip():
        raise HTTPException(status_code=400, detail="Basic cards need a front")
    if body.model == "cloze" and not (body.cloze_text or "").strip():
        raise HTTPException(status_code=400, detail="Cloze cards need cloze_text")
    try:
        card = Flashcard(
            model=body.model,  # type: ignore[arg-type]
            front=body.front,
            back=body.back,
            cloze_text=body.cloze_text,
            tags=list(body.tags or []),
            source_id=body.source_id,
            status="draft",
        )
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard create failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create card")


@router.post("/flashcards/import")
async def import_cards(body: FlashcardImport):
    """Bulk-create drafts from TSV text. Returns per-row report; drafts only."""
    try:
        lines = [ln for ln in body.text.splitlines() if ln.strip()]
        if len(lines) > MAX_IMPORT_ROWS:
            raise HTTPException(
                status_code=400,
                detail=f"Too many rows ({len(lines)} > {MAX_IMPORT_ROWS})",
            )
        created = 0
        skipped = []
        for index, line in enumerate(lines):
            try:
                if body.format == "basic":
                    parts = line.split(body.delimiter)
                    front = parts[0].strip() if len(parts) > 0 else ""
                    back = parts[1].strip() if len(parts) > 1 else ""
                    tags = (
                        [t.strip() for t in parts[2].split(",") if t.strip()]
                        if len(parts) > 2
                        else []
                    )
                    if not front:
                        raise ValueError("missing front")
                    card = Flashcard(
                        model="basic", front=front, back=back or None, tags=tags
                    )
                else:
                    text = line.strip()
                    if not text:
                        raise ValueError("empty line")
                    card = Flashcard(model="cloze", cloze_text=text)
                await card.save()
                created += 1
            except (ValueError, InvalidInputError) as e:
                skipped.append({"row": index + 1, "reason": str(e)})
        return {"created": created, "skipped": skipped}
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard import failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to import cards")


@router.post("/flashcards/{card_id}/approve")
async def approve_card(card_id: str):
    """Draft -> approved, stamping a stable GUID (needed for .apkg dedupe)."""
    card = await _load_or_404(card_id)
    if card.status != "draft":
        raise HTTPException(status_code=409, detail="Only drafts can be approved")
    try:
        card.guid = content_guid(card.model, card.front, card.back, card.cloze_text)
        card.status = "approved"
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard approve failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to approve card")


@router.put("/flashcards/{card_id}")
async def edit_card(card_id: str, body: FlashcardEdit):
    """Edit fields while still a draft. Approved cards are immutable."""
    card = await _load_or_404(card_id)
    if card.status != "draft":
        raise HTTPException(status_code=409, detail="Only drafts can be edited")
    try:
        for field in ("front", "back", "cloze_text", "tags"):
            value = getattr(body, field)
            if value is not None:
                setattr(card, field, value)
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard edit failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to edit card")


@router.post("/flashcards/{card_id}/reject")
async def reject_card(card_id: str):
    """Hard-delete drafts (nothing ever left the app). Approved cards must
    go through tombstone so exports stay consistent."""
    card = await _load_or_404(card_id)
    if card.status != "draft":
        raise HTTPException(
            status_code=409,
            detail="Approved cards cannot be rejected; use the tombstone endpoint",
        )
    try:
        await card.delete()
        return {"id": card_id, "deleted": True}
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard reject failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to reject card")


@router.get("/flashcards/export")
async def export_apkg(deck: str = Query(default="OpenNotebook")):
    """Export approved cards as .apkg (tombstones excluded). The file lands
    in the data exports dir for re-download/sharing."""
    import os
    import re
    import time

    from fastapi.responses import FileResponse

    from open_notebook.export.apkg import build_package_bytes

    safe_deck = re.sub(r"[^A-Za-z0-9_-]+", "_", deck).strip("_") or "OpenNotebook"
    try:
        rows = await repo_query(
            "SELECT model, front, back, cloze_text, tags, guid, created "
            "FROM flashcard WHERE status = 'approved' ORDER BY created ASC LIMIT 5000"
        )
        cards = [dict(r) for r in (rows or [])]
        data = build_package_bytes(cards, deck_name=safe_deck)
        base = os.getenv("OPEN_NOTEBOOK_DATA_DIR", "./notebook_data")
        out_dir = os.path.join(base, "exports")
        os.makedirs(out_dir, exist_ok=True)
        filename = f"{safe_deck}-{int(time.time())}.apkg"
        path = os.path.join(out_dir, filename)
        with open(path, "wb") as f:
            f.write(data)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=filename,
        )
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard export failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to export deck")


@router.post("/flashcards/{card_id}/tombstone")
async def tombstone_card(card_id: str):
    """Exclude an approved card from reviews/exports. Anki-side copies must
    be deleted manually (stated in the UI copy, not enforced here)."""
    card = await _load_or_404(card_id)
    if card.status != "approved":
        raise HTTPException(status_code=409, detail="Only approved cards tombstone")
    try:
        card.status = "tombstoned"
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard tombstone failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to tombstone card")


@router.post("/flashcards/{card_id}/suspend")
async def suspend_card(card_id: str, reason: Optional[str] = None):
    """Suspend an approved card (stops it from appearing in review queues)."""
    card = await _load_or_404(card_id)
    if card.status != "approved":
        raise HTTPException(
            status_code=409, detail="Only approved cards can be suspended"
        )
    try:
        card.status = "suspended"
        card.suspended_reason = reason
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard suspend failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to suspend card")


@router.post("/flashcards/{card_id}/unsuspend")
async def unsuspend_card(card_id: str):
    """Unsuspend a suspended card, returning it to approved status."""
    card = await _load_or_404(card_id)
    if card.status != "suspended":
        raise HTTPException(
            status_code=409, detail="Only suspended cards can be unsuspended"
        )
    try:
        card.status = "approved"
        card.suspended_reason = None
        await card.save()
        return _response(card)
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard unsuspend failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to unsuspend card")


@router.delete("/flashcards/{card_id}")
async def delete_card(card_id: str):
    """Permanently delete a flashcard (tombstoned cards only, or any draft).

    Approved cards must be tombstoned first; this hard-deletes the record.
    """
    card = await _load_or_404(card_id)
    if card.status == "approved":
        raise HTTPException(
            status_code=409,
            detail="Approved cards must be tombstoned before deletion",
        )
    try:
        await card.delete()
        return {"id": card_id, "deleted": True}
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard delete failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete card")


class FlashcardReviewResponse(BaseModel):
    cards: List[dict] = Field(default_factory=list)
    count: int = 0
    notebook_id: Optional[str] = None


@router.get("/flashcards/review", response_model=FlashcardReviewResponse)
async def review_due_cards(
    notebook_id: Optional[str] = Query(
        None, description="Filter cards by notebook ID"
    ),
    limit: int = Query(50, ge=1, le=200, description="Max cards to return"),
    new_cards_per_day: Optional[int] = Query(
        None, ge=0, description="Max new cards to show today (cap)"
    ),
):
    """Get due flashcards for review (FSRS-5 scheduler).

    Returns cards where status='approved', due <= now, not buried, not
    suspended. Uses individual FSRS columns so SurrealDB can serve the
    query from the idx_flashcard_notebook_status_due index (migration 59).
    Applies new_cards_per_day cap to limit new-card exposure.
    """
    try:
        due = await store.list_due_cards(
            limit=limit, notebook_id=notebook_id, new_cards_per_day=new_cards_per_day
        )
        cards = [
            {
                "id": r["id"],
                "source_id": r.get("source_id"),
                "model": r["model"],
                "front": r["front"],
                "back": r["back"],
                "cloze_text": r.get("cloze_text"),
                "tags": r.get("tags") or [],
                "guid": r.get("guid"),
                "status": "approved",
            }
            for r in due
        ]
        return FlashcardReviewResponse(
            cards=cards,
            count=len(cards),
            notebook_id=notebook_id,
        )
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard review query failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to load due cards")


class FlashcardSearchResponse(BaseModel):
    results: List[dict] = Field(default_factory=list)
    total: int = 0
    query: str
    search_mode: str = "bm25"


@router.get("/flashcards/search", response_model=FlashcardSearchResponse)
async def search_flashcards(
    q: str = Query(..., min_length=2, description="Search query (min 2 chars)"),
    notebook_id: Optional[str] = Query(
        None, description="Filter by notebook ID"
    ),
    status: Optional[str] = Query(
        None, description="Filter by card status"
    ),
    limit: int = Query(20, ge=1, le=50, description="Max results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
):
    """BM25-only flashcard search (no vector leg).

    Searches across flashcard.front and flashcard.back using SurrealDB
    full-text search. No embeddings are stored on flashcards, so this is
    deterministic and LLM-free.
    """
    if not q or not q.strip():
        raise HTTPException(status_code=422, detail="Query cannot be empty")

    # Build WHERE clause with parameterized bindings
    conditions = []
    params: dict = {"q": q.strip(), "limit": limit, "start": offset}

    conditions.append("(front @@ $q OR back @@ $q)")

    if notebook_id:
        conditions.append("notebook_id = $notebook_id")
        params["notebook_id"] = notebook_id

    if status:
        if status not in ("draft", "approved", "suspended", "tombstoned"):
            raise HTTPException(status_code=400, detail="Bad status filter")
        conditions.append("status = $status")
        params["status"] = status

    where = " AND ".join(conditions)

    try:
        rows = await repo_query(
            f"""
            SELECT id, front, back, cloze_text, tags, guid, status,
                   notebook_id, source_id, state, due
            FROM flashcard
            WHERE {where}
            ORDER BY created DESC
            LIMIT $limit START $start
            """,
            params,
        )
        results = [
            {
                "id": str(r.get("id")),
                "front": r.get("front"),
                "back": r.get("back"),
                "cloze_text": r.get("cloze_text"),
                "tags": r.get("tags") or [],
                "guid": r.get("guid"),
                "status": r.get("status"),
                "notebook_id": r.get("notebook_id"),
                "source_id": r.get("source_id"),
                "state": r.get("state"),
                "due": str(r.get("due")) if r.get("due") else None,
            }
            for r in (rows or [])
        ]

        # Get total count for pagination
        count_rows = await repo_query(
            f"""
            SELECT count() as total FROM flashcard WHERE {where} GROUP ALL
            """,
            {k: v for k, v in params.items() if k not in ("limit", "start")},
        )
        total = count_rows[0]["total"] if count_rows else 0

        return FlashcardSearchResponse(
            results=results,
            total=total,
            query=q.strip(),
            search_mode="bm25",
        )
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard search failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to search flashcards")


@router.get("/flashcards/analytics")
async def flashcards_analytics(
    notebook_id: Optional[str] = Query(
        None, description="Filter analytics by notebook ID"
    ),
    leech_threshold: int = Query(
        4, ge=1, le=20, description="Minimum lapses to classify a card as a leech"
    ),
):
    """Study analytics for flashcards.

    Returns due breakdown, 30-day forecast, true retention trend (7d/30d),
    average review duration, leech detector, and collector's fallacy ratio.
    """
    try:
        return await get_flashcard_analytics(
            notebook_id=notebook_id, leech_threshold=leech_threshold
        )
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard analytics failed: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to compute flashcard analytics"
        )


class FlashcardGenerateRequest(BaseModel):
    notebook_id: str = Field(..., description="Notebook ID for generation")
    source_id: Optional[str] = Field(
        None, description="Optional source ID to link cards to"
    )
    source_text: str = Field(..., description="Source text to generate cards from")
    language: str = Field(default="en", description="BCP-47 language tag")
    card_type: str = Field(
        default="basic", pattern="^(basic|cloze)$", description="basic or cloze"
    )
    count: int = Field(
        default=10, ge=1, le=50, description="Number of cards to generate"
    )
    artifact_tier: str = Field(
        default="dense_facts",
        pattern="^(auto|dense_facts|raw|hierarchical_summary)$",
        description="Artifact tier: auto | dense_facts | raw | hierarchical_summary",
    )


class FlashcardGenerateResponse(BaseModel):
    ok: bool
    cards: List[dict] = Field(default_factory=list)
    count: int = 0
    error: Optional[str] = None
    # Regulated pipeline telemetry
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None
    # Dedup info
    skipped_duplicates: int = 0


@router.post("/flashcards/generate", response_model=FlashcardGenerateResponse)
async def generate_cards(request: FlashcardGenerateRequest):
    """Generate flashcards from source text via the regulated pipeline.

    Defaults to dense_facts.md artifact tier so generation runs cleanly on
    free providers (Google AI Mode / DeepSeek Web). Cards land as drafts
    for the approval gate. Duplicate cards (by normalized content hash
    within the same notebook_id) are skipped.
    """
    try:
        result = await flashcard_generator.generate(
            source_text=request.source_text,
            notebook_id=request.notebook_id,
            source_id=request.source_id,
            language=request.language,
            card_type=request.card_type,  # type: ignore[arg-type]
            count=request.count,
            artifact_tier=request.artifact_tier,  # type: ignore[arg-type]
        )
        return FlashcardGenerateResponse(
            ok=result.ok,
            cards=result.cards,
            count=result.count,
            error=result.error,
            provider_used=result.provider_used,
            artifact_tier_used=result.artifact_tier_used,
            latency_ms=result.latency_ms,
            input_chars=result.input_chars,
            output_chars=result.output_chars,
            skipped_duplicates=result.skipped_duplicates,
        )
    except OpenNotebookError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        logger.error(f"flashcard generate error: {e}")
        return FlashcardGenerateResponse(
            ok=False,
            cards=[],
            count=0,
            error=f"Flashcard generation failed: {e}",
        )
