from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from api.models import (
    NotebookCreate,
    NotebookDeletePreview,
    NotebookDeleteResponse,
    NotebookResponse,
    NotebookUpdate,
    RecentlyViewedResponse,
)
from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import Notebook, Source
from open_notebook.exceptions import (
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)

router = APIRouter()


def _normalize_rid(value: str) -> str:
    """Normalize a SurrealDB RecordID string by stripping backtick quoting.

    SurrealDB stringifies RecordIDs containing special characters (e.g. angle
    brackets) with backtick quotes: `notebook:`<id>``.  When the same RecordID
    is read back as a plain field value it may come back without backticks.
    Stripping them ensures consistent comparison across sources and notebooks.
    """
    return value.strip("`")


def _last_viewed_sort_key(item: RecentlyViewedResponse) -> str:
    return item.last_viewed_at


async def _stamp_notebook_view(notebook_id: str) -> None:
    # Best-effort write-on-read: recording the view timestamp must never turn a
    # successful read into a 500. Log and move on if the stamp update fails.
    try:
        await repo_query(
            "UPDATE $notebook_id SET last_viewed_at = time::now();",
            {"notebook_id": ensure_record_id(notebook_id)},
        )
    except Exception as e:
        logger.warning(
            f"Failed to stamp last_viewed_at for notebook {notebook_id}: {e}"
        )


def _recently_viewed_notebook(row: dict) -> RecentlyViewedResponse:
    return RecentlyViewedResponse(
        type="notebook",
        id=str(row.get("id", "")),
        title=row.get("title") or row.get("name") or "Untitled notebook",
        last_viewed_at=str(row.get("last_viewed_at", "")),
    )


def _recently_viewed_source(row: dict) -> RecentlyViewedResponse:
    return RecentlyViewedResponse(
        type="source",
        id=str(row.get("id", "")),
        title=row.get("title") or "Untitled source",
        last_viewed_at=str(row.get("last_viewed_at", "")),
    )


@router.get("/notebooks", response_model=List[NotebookResponse])
async def get_notebooks(
    archived: Optional[bool] = Query(None, description="Filter by archived status"),
    field: Optional[str] = Query(None, description="Filter by field of study"),
    order_by: str = Query("updated desc", description="Order by field and direction"),
):
    """Get all notebooks with optional filtering and ordering."""
    try:
        # Normalize through the central validator (SurrealQL injection guard),
        # then apply this endpoint's stricter allowlist: a single clause on one
        # of the sortable notebook fields.
        allowed_fields = {"name", "created", "updated"}
        allowed_message = (
            f"Allowed fields: {', '.join(sorted(allowed_fields))}. "
            "Allowed directions: asc, desc"
        )
        invalid = InvalidInputError(
            f"Invalid order_by: '{order_by}'. {allowed_message}"
        )
        try:
            validated_order_by = Notebook._validate_order_by(order_by)
        except InvalidInputError:
            raise invalid from None
        if (
            "," in validated_order_by
            or validated_order_by.split()[0] not in allowed_fields
        ):
            raise invalid

        # Build the query - fetch notebooks first, then compute counts separately
        # using source.notebook_id field (reliable, avoids graph edge in/out issues)
        query = f"""
            SELECT *
            FROM notebook
            ORDER BY {validated_order_by}
        """

        result = await repo_query(query)

        if not result:
            return []

        # Collect notebook IDs as RecordIDs for count queries (string params
        # don't match notebook_id string field; RecordID params do)
        notebook_rids = [ensure_record_id(str(nb.get("id", ""))) for nb in result]

        # Get source counts per notebook
        source_counts = {}
        if notebook_rids:
            src_rows = await repo_query(
                "SELECT notebook_id, count() as c FROM source WHERE notebook_id IN $ids GROUP BY notebook_id",
                {"ids": notebook_rids},
            )
            for row in src_rows:
                source_counts[_normalize_rid(str(row.get("notebook_id", "")))] = row.get("c", 0)

        # Get note counts per notebook
        note_counts = {}
        if notebook_rids:
            note_rows = await repo_query(
                "SELECT notebook_id, count() as c FROM note WHERE notebook_id IN $ids GROUP BY notebook_id",
                {"ids": notebook_rids},
            )
            for row in note_rows:
                note_counts[_normalize_rid(str(row.get("notebook_id", "")))] = row.get("c", 0)

        # Get flashcard counts per notebook
        flashcard_counts = {}
        due_counts = {}
        if notebook_rids:
            fc_rows = await repo_query(
                "SELECT notebook_id, count() as c FROM flashcard WHERE notebook_id IN $ids GROUP BY notebook_id",
                {"ids": notebook_rids},
            )
            for row in fc_rows:
                nid = _normalize_rid(str(row.get("notebook_id", "")))
                flashcard_counts[nid] = row.get("c", 0)

            due_rows = await repo_query(
                "SELECT notebook_id, count() as c FROM flashcard WHERE notebook_id IN $ids AND due <= time::now() GROUP BY notebook_id",
                {"ids": notebook_rids},
            )
            for row in due_rows:
                due_counts[_normalize_rid(str(row.get("notebook_id", "")))] = row.get("c", 0)

        # Filter by archived status if specified
        if archived is not None:
            result = [nb for nb in result if nb.get("archived") == archived]

        # Filter by field if specified
        if field is not None:
            result = [nb for nb in result if nb.get("field") == field]

        return [
            NotebookResponse(
                id=str(nb.get("id", "")),
                name=nb.get("name", ""),
                description=nb.get("description", ""),
                archived=nb.get("archived", False),
                created=str(nb.get("created", "")),
                updated=str(nb.get("updated", "")),
                source_count=source_counts.get(_normalize_rid(str(nb.get("id", ""))), 0),
                note_count=note_counts.get(_normalize_rid(str(nb.get("id", ""))), 0),
                flashcard_count=flashcard_counts.get(_normalize_rid(str(nb.get("id", ""))), 0),
                due_count=due_counts.get(_normalize_rid(str(nb.get("id", ""))), 0),
                field=nb.get("field"),
                expected_completion_duration=nb.get("expected_completion_duration"),
                curated=nb.get("curated"),
                status=nb.get("status"),
                fsrs_desired_retention=nb.get("fsrs_desired_retention"),
                fsrs_new_cards_per_day=nb.get("fsrs_new_cards_per_day"),
                cards_per_source_min=nb.get("cards_per_source_min"),
                cards_per_source_max=nb.get("cards_per_source_max"),
            )
            for nb in result
        ]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching notebooks: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching notebooks: {str(e)}"
        )


@router.post("/notebooks", response_model=NotebookResponse)
async def create_notebook(notebook: NotebookCreate):
    """Create a new notebook."""
    try:
        new_notebook = Notebook(
            name=notebook.name,
            description=notebook.description,
            field=notebook.field,
            expected_completion_duration=notebook.expected_completion_duration,
            curated=notebook.curated,
            fsrs_desired_retention=notebook.fsrs_desired_retention,
            fsrs_new_cards_per_day=notebook.fsrs_new_cards_per_day,
            cards_per_source_min=notebook.cards_per_source_min,
            cards_per_source_max=notebook.cards_per_source_max,
        )
        await new_notebook.save()

        return NotebookResponse(
            id=new_notebook.id or "",
            name=new_notebook.name,
            description=new_notebook.description,
            archived=new_notebook.archived or False,
            created=str(new_notebook.created),
            updated=str(new_notebook.updated),
            source_count=0,  # New notebook has no sources
            note_count=0,  # New notebook has no notes
            flashcard_count=0,  # New notebook has no flashcards
            due_count=0,  # New notebook has no due cards
            field=new_notebook.field,
            expected_completion_duration=new_notebook.expected_completion_duration,
            curated=new_notebook.curated,
            status=new_notebook.status,
            fsrs_desired_retention=new_notebook.fsrs_desired_retention,
            fsrs_new_cards_per_day=new_notebook.fsrs_new_cards_per_day,
            cards_per_source_min=new_notebook.cards_per_source_min,
            cards_per_source_max=new_notebook.cards_per_source_max,
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating notebook: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error creating notebook: {str(e)}"
        )


@router.get("/recently-viewed", response_model=List[RecentlyViewedResponse])
async def get_recently_viewed(
    limit: int = Query(12, ge=1, le=50, description="Number of items to return"),
):
    """Get recently viewed notebooks and sources, newest first."""
    try:
        notebooks = await repo_query(
            """
            SELECT id, name AS title, last_viewed_at
            FROM notebook
            WHERE last_viewed_at != NONE AND last_viewed_at != NULL
            ORDER BY last_viewed_at DESC
            LIMIT $limit
            """,
            {"limit": limit},
        )
        sources = await repo_query(
            """
            SELECT id, title, last_viewed_at
            FROM source
            WHERE last_viewed_at != NONE AND last_viewed_at != NULL
            ORDER BY last_viewed_at DESC
            LIMIT $limit
            """,
            {"limit": limit},
        )

        items = [
            *[_recently_viewed_notebook(nb) for nb in notebooks],
            *[_recently_viewed_source(src) for src in sources],
        ]
        items.sort(key=_last_viewed_sort_key, reverse=True)
        return items[:limit]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        # Log full context server-side; return a generic message so internal
        # details are not leaked to clients.
        logger.exception(f"Error fetching recently viewed items: {e}")
        raise HTTPException(
            status_code=500, detail="Error fetching recently viewed items"
        )


@router.get(
    "/notebooks/{notebook_id}/delete-preview", response_model=NotebookDeletePreview
)
async def get_notebook_delete_preview(notebook_id: str):
    """Get a preview of what will be deleted when this notebook is deleted."""
    try:
        notebook = await Notebook.get(notebook_id)

        preview = await notebook.get_delete_preview()

        return NotebookDeletePreview(
            notebook_id=str(notebook.id),
            notebook_name=notebook.name,
            note_count=preview["note_count"],
            exclusive_source_count=preview["exclusive_source_count"],
            shared_source_count=preview["shared_source_count"],
        )
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error getting delete preview for notebook {notebook_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching notebook deletion preview: {str(e)}",
        )


@router.get("/notebooks/{notebook_id}", response_model=NotebookResponse)
async def get_notebook(notebook_id: str):
    """Get a specific notebook by ID."""
    try:
        notebook_id_str = str(notebook_id)

        # Fetch the notebook
        result = await repo_query(
            "SELECT * FROM $notebook_id",
            {"notebook_id": ensure_record_id(notebook_id)},
        )

        if not result:
            raise HTTPException(status_code=404, detail="Notebook not found")

        await _stamp_notebook_view(notebook_id)

        nb = result[0]

        # Compute counts using source.notebook_id field (reliable).
        # Use RecordID param — string params don't match notebook_id field.
        nb_rid = ensure_record_id(notebook_id)

        source_count_result = await repo_query(
            "SELECT count() as c FROM source WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        source_count = source_count_result[0]["c"] if source_count_result else 0

        note_count_result = await repo_query(
            "SELECT count() as c FROM note WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        note_count = note_count_result[0]["c"] if note_count_result else 0

        flashcard_count_result = await repo_query(
            "SELECT count() as c FROM flashcard WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        flashcard_count = flashcard_count_result[0]["c"] if flashcard_count_result else 0

        due_count_result = await repo_query(
            "SELECT count() as c FROM flashcard WHERE notebook_id = $nid AND due <= time::now() GROUP ALL",
            {"nid": nb_rid},
        )
        due_count = due_count_result[0]["c"] if due_count_result else 0

        return NotebookResponse(
            id=str(nb.get("id", "")),
            name=nb.get("name", ""),
            description=nb.get("description", ""),
            archived=nb.get("archived", False),
            created=str(nb.get("created", "")),
            updated=str(nb.get("updated", "")),
            source_count=source_count,
            note_count=note_count,
            flashcard_count=flashcard_count,
            due_count=due_count,
            field=nb.get("field"),
            expected_completion_duration=nb.get("expected_completion_duration"),
            curated=nb.get("curated"),
            status=nb.get("status"),
            fsrs_desired_retention=nb.get("fsrs_desired_retention"),
            fsrs_new_cards_per_day=nb.get("fsrs_new_cards_per_day"),
            cards_per_source_min=nb.get("cards_per_source_min"),
            cards_per_source_max=nb.get("cards_per_source_max"),
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching notebook {notebook_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching notebook: {str(e)}"
        )


@router.put("/notebooks/{notebook_id}", response_model=NotebookResponse)
async def update_notebook(notebook_id: str, notebook_update: NotebookUpdate):
    """Update a notebook."""
    try:
        notebook = await Notebook.get(notebook_id)

        # Update only provided fields
        if notebook_update.name is not None:
            notebook.name = notebook_update.name
        # An explicit "" (or null) clears the description; only an absent
        # field leaves it untouched.
        if "description" in notebook_update.model_fields_set:
            notebook.description = notebook_update.description or ""
        if notebook_update.archived is not None:
            notebook.archived = notebook_update.archived
        if "field" in notebook_update.model_fields_set:
            notebook.field = notebook_update.field
        if "expected_completion_duration" in notebook_update.model_fields_set:
            notebook.expected_completion_duration = (
                notebook_update.expected_completion_duration
            )
        if "curated" in notebook_update.model_fields_set:
            notebook.curated = notebook_update.curated
        if "status" in notebook_update.model_fields_set:
            notebook.status = notebook_update.status
        if "fsrs_desired_retention" in notebook_update.model_fields_set:
            notebook.fsrs_desired_retention = (
                notebook_update.fsrs_desired_retention
            )
        if "fsrs_new_cards_per_day" in notebook_update.model_fields_set:
            notebook.fsrs_new_cards_per_day = (
                notebook_update.fsrs_new_cards_per_day
            )
        if "cards_per_source_min" in notebook_update.model_fields_set:
            notebook.cards_per_source_min = notebook_update.cards_per_source_min
        if "cards_per_source_max" in notebook_update.model_fields_set:
            notebook.cards_per_source_max = notebook_update.cards_per_source_max

        await notebook.save()

        # Compute counts using source.notebook_id field (reliable)
        nb_rid = ensure_record_id(notebook_id)

        source_count_result = await repo_query(
            "SELECT count() as c FROM source WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        source_count = source_count_result[0]["c"] if source_count_result else 0

        note_count_result = await repo_query(
            "SELECT count() as c FROM note WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        note_count = note_count_result[0]["c"] if note_count_result else 0

        flashcard_count_result = await repo_query(
            "SELECT count() as c FROM flashcard WHERE notebook_id = $nid GROUP ALL",
            {"nid": nb_rid},
        )
        flashcard_count = flashcard_count_result[0]["c"] if flashcard_count_result else 0

        due_count_result = await repo_query(
            "SELECT count() as c FROM flashcard WHERE notebook_id = $nid AND due <= time::now() GROUP ALL",
            {"nid": nb_rid},
        )
        due_count = due_count_result[0]["c"] if due_count_result else 0

        return NotebookResponse(
            id=str(notebook.id),
            name=notebook.name,
            description=notebook.description,
            archived=notebook.archived or False,
            created=str(notebook.created),
            updated=str(notebook.updated),
            source_count=source_count,
            note_count=note_count,
            flashcard_count=flashcard_count,
            due_count=due_count,
            field=notebook.field,
            expected_completion_duration=notebook.expected_completion_duration,
            curated=notebook.curated,
            status=notebook.status,
            fsrs_desired_retention=notebook.fsrs_desired_retention,
            fsrs_new_cards_per_day=notebook.fsrs_new_cards_per_day,
            cards_per_source_min=notebook.cards_per_source_min,
            cards_per_source_max=notebook.cards_per_source_max,
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating notebook {notebook_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating notebook {notebook_id}: {str(e)}"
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
        logger.error(f"Error updating notebook {notebook_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating notebook: {str(e)}"
        )


@router.post("/notebooks/{notebook_id}/sources/{source_id}")
async def add_source_to_notebook(notebook_id: str, source_id: str):
    """Add an existing source to a notebook (create the reference)."""
    try:
        # Verify the notebook and source exist (raises NotFoundError -> 404)
        await Notebook.get(notebook_id)
        await Source.get(source_id)

        # Check if reference already exists (idempotency).
        #
        # `in` is the source and `out` is the notebook, matching the
        # RELATE below and the direction every other reader assumes
        # (`export_all` selects `out` where `in` is the source, and
        # fn::vector_search scopes with `SELECT VALUE in FROM reference
        # WHERE out IN $notebook_ids`).
        #
        # This check had the two swapped, so it never matched an existing
        # edge and every call created another one.
        existing_ref = await repo_query(
            "SELECT * FROM reference WHERE in = $source_id AND out = $notebook_id",
            {
                "notebook_id": ensure_record_id(notebook_id),
                "source_id": ensure_record_id(source_id),
            },
        )

        # If reference doesn't exist, create it
        if not existing_ref:
            await repo_query(
                "RELATE $source_id->reference->$notebook_id",
                {
                    "notebook_id": ensure_record_id(notebook_id),
                    "source_id": ensure_record_id(source_id),
                },
            )

        return {"message": "Source linked to notebook successfully"}
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook or source not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(
            f"Error linking source {source_id} to notebook {notebook_id}: {str(e)}"
        )
        raise HTTPException(
            status_code=500, detail=f"Error linking source to notebook: {str(e)}"
        )


@router.delete("/notebooks/{notebook_id}/sources/{source_id}")
async def remove_source_from_notebook(notebook_id: str, source_id: str):
    """Remove a source from a notebook (delete the reference)."""
    try:
        # Verify the notebook exists (raises NotFoundError -> 404)
        await Notebook.get(notebook_id)

        # Delete the reference record linking source to notebook
        await repo_query(
            "DELETE FROM reference WHERE out = $notebook_id AND in = $source_id",
            {
                "notebook_id": ensure_record_id(notebook_id),
                "source_id": ensure_record_id(source_id),
            },
        )

        return {"message": "Source removed from notebook successfully"}
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(
            f"Error removing source {source_id} from notebook {notebook_id}: {str(e)}"
        )
        raise HTTPException(
            status_code=500, detail=f"Error removing source from notebook: {str(e)}"
        )


@router.delete("/notebooks/{notebook_id}", response_model=NotebookDeleteResponse)
async def delete_notebook(
    notebook_id: str,
    delete_exclusive_sources: bool = Query(
        False,
        description="Whether to delete sources that belong only to this notebook",
    ),
):
    """
    Delete a notebook with cascade deletion.

    Always deletes all notes associated with the notebook.
    If delete_exclusive_sources is True, also deletes sources that belong only
    to this notebook (not linked to any other notebooks).
    """
    try:
        notebook = await Notebook.get(notebook_id)

        result = await notebook.delete(
            delete_exclusive_sources=delete_exclusive_sources
        )

        return NotebookDeleteResponse(
            message="Notebook deleted successfully",
            deleted_notes=result["deleted_notes"],
            deleted_sources=result["deleted_sources"],
            unlinked_sources=result["unlinked_sources"],
            deleted_chat_sessions=result["deleted_chat_sessions"],
        )
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting notebook {notebook_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error deleting notebook: {str(e)}"
        )
