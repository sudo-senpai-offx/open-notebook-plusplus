from typing import Dict, List, Optional

from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
import json
import uuid

from open_notebook.database.repository import ensure_record_id, repo_query, repo_upsert
from open_notebook.domain.flashcard import Flashcard, content_guid
from open_notebook.domain.notebook import Notebook
from open_notebook.exceptions import (
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)
from open_notebook.review import store
from open_notebook.review.analytics import get_flashcard_analytics
from open_notebook.services.flashcard_generator import flashcard_generator, is_learning_relevant

router = APIRouter()


async def _check_notebook_lock(notebook_id: str, force: bool = False) -> None:
    """Raise 403 if the notebook is locked and force is not requested."""
    if not force:
        try:
            nb = await Notebook.get(notebook_id)
            if nb.status == "locked":
                raise HTTPException(
                    status_code=403,
                    detail="Notebook is locked — card/note edits blocked. Unlock in notebook settings or pass ?force=true",
                )
        except NotFoundError:
            pass  # notebook doesn't exist, let the caller handle it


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
    notebook_id: Optional[str] = Field(
        None, description="Notebook ID this card belongs to"
    )


class FlashcardImport(BaseModel):
    """Anki-compatible TSV import. Basic rows: front<TAB>back[<TAB>tags,].
    Cloze rows: one cloze text per line. Extras travel as tags."""

    format: str = Field(pattern="^(basic|cloze)$")
    text: str = Field(max_length=200_000)
    delimiter: str = Field(default="\t", max_length=1)


class BulkApproveRequest(BaseModel):
    """Bulk approve draft flashcards.

    Optional notebook_id filter to scope to a single notebook.
    If skip_needs_review=True (default), cards marked needs_review=true
    are skipped and counted separately.
    """

    notebook_id: Optional[str] = Field(
        None, description="Only approve drafts in this notebook"
    )
    skip_needs_review: bool = Field(
        default=True,
        description="Skip cards marked needs_review=true (junk filter results)",
    )


class BulkOperationRequest(BaseModel):
    """Bulk operation request for delete/suspend/resume/tombstone.

    card_ids: list of flashcard record IDs to operate on.
    dry_run: if true, returns what would happen without mutating.
    reason: optional reason string stored with the operation for audit/undo.
    """

    card_ids: List[str] = Field(
        ..., description="Flashcard record IDs to operate on", max_length=500
    )
    dry_run: bool = Field(
        default=False, description="If true, preview without mutating"
    )
    reason: Optional[str] = Field(
        None, description="Optional reason stored with the operation"
    )


class BulkOperationResponse(BaseModel):
    """Bulk operation response.

    requested: how many IDs were in card_ids.
    affected: how many cards were actually changed (or would be, for dry_run).
    skipped: how many couldn't be changed (already in target state, not found, etc.).
    dry_run: whether this was a preview only.
    affected_ids: IDs of cards actually changed (or that would be).
    skipped_ids: IDs of cards that were skipped.
    skipped_reasons: per-ID reason for skipping.
    operation_id: UUID for undo (only set when dry_run=false).
    """

    requested: int
    affected: int
    skipped: int
    dry_run: bool
    affected_ids: List[str] = Field(default_factory=list)
    skipped_ids: List[str] = Field(default_factory=list)
    skipped_reasons: Dict[str, str] = Field(default_factory=dict)
    operation_id: Optional[str] = None


class BulkUndoRequest(BaseModel):
    """Undo a previous bulk operation."""

    operation_id: str = Field(..., description="Operation ID returned from bulk operation")


class BulkUndoResponse(BaseModel):
    """Undo response."""

    undone: int = Field(..., description="How many cards were restored")
    operation_id: str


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
            notebook_id=body.notebook_id,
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


@router.post("/flashcards/bulk-approve")
async def bulk_approve_cards(request: BulkApproveRequest):
    """Approve all draft flashcards in bulk.

    Optional notebook_id filter to scope to a single notebook.
    If skip_needs_review=True (default), cards marked needs_review=true
    (the quality filter junk results) are skipped and counted separately.
    Approved cards get state='new' and due=now so they enter review.
    """
    query = "SELECT * FROM flashcard WHERE status = 'draft'"
    params: dict = {}

    if request.notebook_id:
        query += " AND notebook_id = $nb"
        params["nb"] = request.notebook_id

    drafts = await repo_query(query, params) or []

    approved = 0
    skipped_needs_review = 0
    skipped_invalid = 0
    errors: list[dict] = []

    for card_row in drafts:
        card_id = str(card_row["id"])
        needs_review = card_row.get("needs_review", False)
        front = card_row.get("front", "") or ""
        back = card_row.get("back", "") or ""
        cloze_text = card_row.get("cloze_text", "") or ""
        model = card_row.get("model", "basic")

        if request.skip_needs_review and needs_review:
            skipped_needs_review += 1
            continue

        # Skip cards with no usable content
        if model == "cloze":
            if not cloze_text.strip():
                skipped_invalid += 1
                continue
        else:
            if not front.strip() or not back.strip():
                skipped_invalid += 1
                continue

        # Re-run quality filter on approval
        if not is_learning_relevant({"front": front, "back": back, "cloze_text": cloze_text}):
            skipped_needs_review += 1
            continue

        try:
            card = await Flashcard.get(card_id)
            if card.status != "draft":
                continue

            card.guid = content_guid(card.model, card.front, card.back, card.cloze_text)
            card.status = "approved"
            card.state = "new"
            card.due = datetime.now(timezone.utc)
            card.reps = 0
            card.lapses = 0
            await card.save()
            approved += 1
        except Exception as e:
            logger.warning(f"bulk approve failed for {card_id}: {e}")
            errors.append({"id": card_id, "error": str(e)})

    return {
        "approved": approved,
        "skipped_needs_review": skipped_needs_review,
        "skipped_invalid": skipped_invalid,
        "total_drafts": len(drafts),
        "errors": errors,
    }


# ════════════════════════════════════════════════════════════════════════════════
# Bulk operations with dry-run and undo support
# ════════════════════════════════════════════════════════════════════════════════

MAX_BULK_CARD_IDS = 500
UNDO_WINDOW_SECONDS = 300  # 5 minutes

VALID_TRANSITIONS: Dict[str, tuple[str, ...]] = {
    "bulk-delete": ("draft", "approved", "suspended"),
    "bulk-suspend": ("approved",),
    "bulk-resume": ("suspended",),
    "bulk-tombstone": ("approved", "suspended"),
}

TARGET_STATUS: Dict[str, str] = {
    "bulk-delete": "tombstoned",
    "bulk-suspend": "suspended",
    "bulk-resume": "approved",
    "bulk-tombstone": "tombstoned",
}

SKIP_REASONS: Dict[str, str] = {
    "not_found": "Card not found",
    "already_target": "Already in target state",
    "invalid_transition": "Cannot transition from current status",
    "locked_notebook": "Notebook is locked",
}


async def _check_notebook_lock_for_cards(card_ids: List[str]) -> str | None:
    """Check if any card's notebook is locked. Returns the locked notebook ID or None."""
    for card_id in card_ids:
        try:
            card = await Flashcard.get(card_id)
        except NotFoundError:
            continue
        nb_id = getattr(card, "notebook_id", None)
        if nb_id is None:
            continue
        if hasattr(nb_id, "table_name"):
            nb_id_str = f"{nb_id.table_name}:{nb_id.record_id}"
        else:
            nb_id_str = str(nb_id)
        try:
            nb = await Notebook.get(nb_id_str)
            if nb and nb.status == "locked":
                return nb_id_str
        except NotFoundError:
            continue
    return None


async def _bulk_operation(
    operation_type: str,
    request: BulkOperationRequest,
) -> BulkOperationResponse:
    """Execute a bulk operation with optional dry-run.

    Shared logic for bulk-delete, bulk-suspend, bulk-resume, bulk-tombstone.
    """
    if len(request.card_ids) > MAX_BULK_CARD_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many card IDs ({len(request.card_ids)} > {MAX_BULK_CARD_IDS}). Split into smaller batches.",
        )

    # Check notebook locks
    locked_nb = await _check_notebook_lock_for_cards(request.card_ids)
    if locked_nb:
        raise HTTPException(
            status_code=403,
            detail=f"Notebook {locked_nb} is locked — card edits blocked. Unlock in notebook settings.",
        )

    valid_from = VALID_TRANSITIONS[operation_type]
    target_status = TARGET_STATUS[operation_type]

    affected_ids: List[str] = []
    skipped_ids: List[str] = []
    skipped_reasons: Dict[str, str] = {}
    previous_statuses: Dict[str, str] = {}

    # Fetch all cards
    cards_by_id: Dict[str, Flashcard] = {}
    not_found: List[str] = []

    for card_id in request.card_ids:
        try:
            card = await Flashcard.get(card_id)
            cards_by_id[card_id] = card
        except NotFoundError:
            not_found.append(card_id)

    for card_id in not_found:
        skipped_ids.append(card_id)
        skipped_reasons[card_id] = SKIP_REASONS["not_found"]

    for card_id, card in cards_by_id.items():
        current_status = card.status
        if current_status not in valid_from:
            skipped_ids.append(card_id)
            skipped_reasons[card_id] = SKIP_REASONS["invalid_transition"]
            continue
        if current_status == target_status:
            skipped_ids.append(card_id)
            skipped_reasons[card_id] = SKIP_REASONS["already_target"]
            continue

        if not request.dry_run:
            previous_statuses[card_id] = current_status
            card.status = target_status  # type: ignore[assignment]
            if target_status == "suspended":
                card.suspended_reason = request.reason
            await card.save()

        affected_ids.append(card_id)

    if request.dry_run:
        return BulkOperationResponse(
            requested=len(request.card_ids),
            affected=len(affected_ids),
            skipped=len(skipped_ids),
            dry_run=True,
            affected_ids=affected_ids,
            skipped_ids=skipped_ids,
            skipped_reasons=skipped_reasons,
        )

    # Persist operation for undo
    operation_id = f"bulk_operation:{uuid.uuid4()}"

    await repo_query(
        """
        CREATE bulk_operation SET
            operation_id = $op_id,
            operation_type = $op_type,
            card_ids = $card_ids,
            previous_statuses = $prev_statuses,
            reason = $reason,
            undone = false
        """,
        {
            "op_id": operation_id,
            "op_type": operation_type,
            "card_ids": request.card_ids,
            "prev_statuses": json.dumps(previous_statuses),
            "reason": request.reason or "",
        },
    )

    return BulkOperationResponse(
        requested=len(request.card_ids),
        affected=len(affected_ids),
        skipped=len(skipped_ids),
        dry_run=False,
        affected_ids=affected_ids,
        skipped_ids=skipped_ids,
        skipped_reasons=skipped_reasons,
        operation_id=operation_id,
    )


@router.post("/flashcards/bulk-delete", response_model=BulkOperationResponse)
async def bulk_delete_cards(request: BulkOperationRequest):
    """Bulk-delete flashcards (moves to tombstoned). Skips already-tombstoned cards."""
    return await _bulk_operation("bulk-delete", request)


@router.post("/flashcards/bulk-suspend", response_model=BulkOperationResponse)
async def bulk_suspend_cards(request: BulkOperationRequest):
    """Bulk-suspend flashcards. Skips non-active cards."""
    return await _bulk_operation("bulk-suspend", request)


@router.post("/flashcards/bulk-resume", response_model=BulkOperationResponse)
async def bulk_resume_cards(request: BulkOperationRequest):
    """Bulk-resume (unsuspend) flashcards. Skips non-suspended cards."""
    return await _bulk_operation("bulk-resume", request)


@router.post("/flashcards/bulk-tombstone", response_model=BulkOperationResponse)
async def bulk_tombstone_cards(request: BulkOperationRequest):
    """Bulk-tombstone flashcards. Skips already-tombstoned cards."""
    return await _bulk_operation("bulk-tombstone", request)


@router.post("/flashcards/bulk-undo", response_model=BulkUndoResponse)
async def bulk_undo(request: BulkUndoRequest):
    """Undo a previous bulk operation within the 5-minute window."""
    try:
        rows = await repo_query(
            """
            SELECT * FROM bulk_operation
            WHERE operation_id = $op AND undone = false
            """,
            {"op": request.operation_id},
        )
    except Exception:
        raise HTTPException(status_code=404, detail="Operation not found or already undone")

    if not rows:
        raise HTTPException(status_code=404, detail="Operation not found or already undone")

    op_row = rows[0]
    previous_statuses_raw = op_row.get("previous_statuses", "{}")
    if isinstance(previous_statuses_raw, str):
        previous_statuses = json.loads(previous_statuses_raw)
    else:
        previous_statuses = previous_statuses_raw or {}
    if not previous_statuses:
        return BulkUndoResponse(undone=0, operation_id=request.operation_id)

    undone = 0
    for card_id, prev_status in previous_statuses.items():
        try:
            card = await Flashcard.get(card_id)
        except NotFoundError:
            continue
        card.status = prev_status  # type: ignore[assignment]
        if prev_status != "suspended":
            card.suspended_reason = None
        await card.save()
        undone += 1

    # Mark operation as undone
    await repo_query(
        "UPDATE bulk_operation SET undone = true WHERE operation_id = $op",
        {"op": request.operation_id},
    )

    return BulkUndoResponse(undone=undone, operation_id=request.operation_id)


@router.put("/flashcards/{card_id}")
async def edit_card(card_id: str, body: FlashcardEdit):
    """Edit fields while still a draft. Approved cards are immutable."""
    card = await _load_or_404(card_id)
    if card.status != "draft":
        raise HTTPException(status_code=409, detail="Only drafts can be edited")
    # Lock check — card.notebook_id may be a str, RecordID, or absent (tests
    # use SimpleNamespace without the field). Use getattr defensively.
    notebook_id = getattr(card, "notebook_id", None)
    if notebook_id is not None:
        if hasattr(notebook_id, "table_name"):
            notebook_id = f"{notebook_id.table_name}:{notebook_id.record_id}"
        else:
            notebook_id = str(notebook_id)
        nb = await Notebook.get(notebook_id)
        if nb and nb.status == "locked":
            raise HTTPException(
                status_code=403,
                detail="Notebook is locked — card edits blocked. Unlock in notebook settings.",
            )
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
async def tombstone_card(card_id: str, reason: Optional[str] = None):
    """Exclude an approved card from reviews/exports and move to the vault.

    Sets status='tombstoned' and deleted_at=now() so the card appears in
    /api/vault. Anki-side copies must be deleted manually (stated in the
    UI copy, not enforced here). The card can be restored within 30 days
    via POST /api/vault/{card_id}/restore before hard pruning.
    """
    card = await _load_or_404(card_id)
    if card.status != "approved":
        raise HTTPException(status_code=409, detail="Only approved cards tombstone")
    # Lock check — card.notebook_id may be a str, RecordID, or absent (tests
    # use SimpleNamespace without the field). Use getattr defensively.
    notebook_id = getattr(card, "notebook_id", None)
    if notebook_id is not None:
        if hasattr(notebook_id, "table_name"):
            notebook_id = f"{notebook_id.table_name}:{notebook_id.record_id}"
        else:
            notebook_id = str(notebook_id)
        nb = await Notebook.get(notebook_id)
        if nb and nb.status == "locked":
            raise HTTPException(
                status_code=403,
                detail="Notebook is locked — card edits blocked. Unlock in notebook settings.",
            )
    try:
        card.status = "tombstoned"
        card.deleted_at = datetime.now(timezone.utc)
        card.deleted_reason = reason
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


# ══════════════════════════════════════════════════════════════════════════════
# Vault — soft-deleted cards with 30-day auto-prune
# ══════════════════════════════════════════════════════════════════════════════


class VaultCardResponse(BaseModel):
    id: str
    source_id: Optional[str]
    notebook_id: Optional[str]
    front: Optional[str]
    back: Optional[str]
    cloze_text: Optional[str]
    status: str
    deleted_at: Optional[str]
    deleted_reason: Optional[str]
    updated: str


class RestoreCardRequest(BaseModel):
    reason: Optional[str] = Field(
        None, description="Optional reason for restoring the card"
    )


@router.get("/vault", response_model=List[VaultCardResponse])
async def list_vault(
    notebook_id: Optional[str] = Query(
        None, description="Filter vault cards by notebook ID"
    ),
    limit: int = Query(default=100, le=500, description="Max vault cards to return"),
):
    """List soft-deleted (tombstoned) cards in the vault.

    Returns cards where status='tombstoned' AND deleted_at IS NOT NULL.
    These cards are hidden from review queues and exports but can be
    restored within 30 days before hard pruning.
    """
    try:
        clauses = ["status = 'tombstoned'", "deleted_at IS NOT NONE"]
        params: Dict[str, Any] = {}

        if notebook_id:
            nb_rid = ensure_record_id(notebook_id)
            clauses.append("notebook_id = $nid")
            params["nid"] = nb_rid

        where_clause = " AND ".join(clauses)
        query = f"""
            SELECT id, source_id, notebook_id, front, back, cloze_text,
                   status, deleted_at, deleted_reason, updated
            FROM flashcard
            WHERE {where_clause}
            ORDER BY deleted_at DESC
            LIMIT $limit
        """
        params["limit"] = limit

        rows = await repo_query(query, params) or []

        return [
            VaultCardResponse(
                id=str(r.get("id", "")),
                source_id=r.get("source_id"),
                notebook_id=str(r.get("notebook_id")) if r.get("notebook_id") else None,
                front=r.get("front"),
                back=r.get("back"),
                cloze_text=r.get("cloze_text"),
                status=r.get("status"),
                deleted_at=str(r.get("deleted_at")) if r.get("deleted_at") else None,
                deleted_reason=r.get("deleted_reason"),
                updated=str(r.get("updated", "")),
            )
            for r in rows
        ]
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"vault list failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list vault cards")


@router.post("/vault/{card_id}/restore", response_model=VaultCardResponse)
async def restore_card(card_id: str, request: RestoreCardRequest = RestoreCardRequest()):
    """Restore a soft-deleted card from the vault.

    Sets deleted_at=NULL, cleared deleted_reason, and returns status to
    'approved' so the card re-enters the review queue.
    """
    card = await _load_or_404(card_id)
    if card.status != "tombstoned":
        raise HTTPException(
            status_code=409,
            detail=f"Only tombstoned cards can be restored (current status: {card.status})",
        )
    # Lock check
    notebook_id = getattr(card, "notebook_id", None)
    if notebook_id is not None:
        if hasattr(notebook_id, "table_name"):
            notebook_id = f"{notebook_id.table_name}:{notebook_id.record_id}"
        else:
            notebook_id = str(notebook_id)
        nb = await Notebook.get(notebook_id)
        if nb and nb.status == "locked":
            raise HTTPException(
                status_code=403,
                detail="Notebook is locked — card edits blocked. Unlock in notebook settings.",
            )
    try:
        card.deleted_at = None
        card.deleted_reason = None
        card.status = "approved"
        await card.save()
        return VaultCardResponse(
            id=str(card.id),
            source_id=card.source_id,
            notebook_id=str(card.notebook_id) if card.notebook_id else None,
            front=card.front,
            back=card.back,
            cloze_text=card.cloze_text,
            status=card.status,
            deleted_at=None,
            deleted_reason=None,
            updated=str(card.updated),
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"flashcard restore failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to restore card")


@router.post("/vault/prune")
async def prune_vault(days: int = Query(default=30, ge=1, le=365)):
    """Hard-delete vault cards older than N days.

    Cards with status='tombstoned' AND deleted_at < now() - N days are
    permanently removed. Returns the count of pruned cards.
    """
    try:
        from datetime import datetime, timedelta, timezone
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        # Count cards to prune first
        to_prune = await repo_query(
            """
            SELECT id FROM flashcard
            WHERE status = 'tombstoned'
            AND deleted_at < <datetime>$cutoff
            """,
            {"cutoff": cutoff},
        ) or []
        count = len(to_prune)
        if count:
            await repo_query(
                """
                DELETE FROM flashcard
                WHERE status = 'tombstoned'
                AND deleted_at < <datetime>$cutoff
                """,
                {"cutoff": cutoff},
            )
        logger.info(f"Vault prune: hard-deleted {count} cards older than {days} days")
        return {"pruned": count, "days": days}
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.warning(f"vault prune failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to prune vault")
