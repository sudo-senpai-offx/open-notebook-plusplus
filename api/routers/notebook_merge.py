"""Notebook Merge API (P2-3).

Merges two notebooks into one. The primary (target) notebook is kept;
the secondary (source) notebook's sources and notes are linked into the
target via source_link/reference edges. The secondary notebook can be
archived or deleted after merging.
"""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import Optional
from typing_extensions import Literal

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import Notebook, Source
from open_notebook.exceptions import NotFoundError, OpenNotebookError

router = APIRouter()


MergeStrategy = Literal["keep_primary", "keep_secondary", "merge_all"]


class NotebookMergeRequest(BaseModel):
    primary_notebook_id: str = Field(
        ..., description="Notebook to keep (target of merge)"
    )
    secondary_notebook_id: str = Field(
        ..., description="Notebook whose contents will be merged into primary"
    )
    strategy: MergeStrategy = Field(
        "merge_all",
        description="keep_primary = only primary's items; keep_secondary = only secondary's; merge_all = combine both",
    )
    delete_secondary: bool = Field(
        False, description="Archive the secondary notebook after merge (soft delete)"
    )
    handle_duplicate_sources: str = Field(
        "link",
        description="link = add secondary sources to primary via source_link; skip = don't add duplicates",
    )


class NotebookMergeResponse(BaseModel):
    primary_notebook_id: str
    secondary_notebook_id: str
    sources_merged: int
    sources_linked: int
    notes_merged: int
    secondary_archived: bool


@router.post("/notebooks/merge", response_model=NotebookMergeResponse)
async def merge_notebooks(request: NotebookMergeRequest):
    """Merge two notebooks.

    The secondary notebook's sources and notes are linked into the primary
    notebook. Sources already in the primary are handled per
    handle_duplicate_sources. The secondary notebook can be archived.
    """
    if request.primary_notebook_id == request.secondary_notebook_id:
        raise HTTPException(
            status_code=400,
            detail="Primary and secondary notebooks must be different",
        )

    try:
        primary = await Notebook.get(request.primary_notebook_id)
        secondary = await Notebook.get(request.secondary_notebook_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    if not primary or not secondary:
        raise HTTPException(status_code=404, detail="Notebook not found")

    sources_merged = 0
    sources_linked = 0
    notes_merged = 0

    # ── Merge sources ──
    primary_sources = await primary.get_sources()
    secondary_sources = await secondary.get_sources()
    primary_source_ids = {str(s.id) for s in primary_sources if s.id}

    for source in secondary_sources:
        sid = str(source.id) if source.id else ""
        if not sid:
            continue

        if sid in primary_source_ids:
            # Source already in primary — link via source_link if requested
            if request.handle_duplicate_sources == "link":
                try:
                    await repo_query(
                        "RELATE $source_id->source_link->$notebook_id",
                        {
                            "source_id": ensure_record_id(sid),
                            "notebook_id": ensure_record_id(
                                request.primary_notebook_id
                            ),
                        },
                    )
                    sources_linked += 1
                except Exception:
                    # Link may already exist — that's fine
                    pass
            # else: skip
        else:
            # Source not in primary — add reference edge (make it part of primary)
            try:
                await source.add_to_notebook(request.primary_notebook_id)
                sources_merged += 1
            except Exception as e:
                logger.warning(
                    f"Failed to add source {sid} to primary notebook: {e}"
                )

    # ── Merge notes ──
    primary_notes = await primary.get_notes()
    secondary_notes = await secondary.get_notes()
    primary_note_ids = {str(n.id) for n in primary_notes if n.id}

    for note in secondary_notes:
        nid = str(note.id) if note.id else ""
        if not nid:
            continue

        if nid not in primary_note_ids:
            try:
                await note.add_to_notebook(request.primary_notebook_id)
                notes_merged += 1
            except Exception as e:
                logger.warning(
                    f"Failed to add note {nid} to primary notebook: {e}"
                )
        # Notes with same ID in both are skipped (deduplicated)

    # ── Archive secondary if requested ──
    secondary_archived = False
    if request.delete_secondary:
        try:
            secondary.archived = True
            await secondary.save()
            secondary_archived = True
        except Exception as e:
            logger.warning(f"Failed to archive secondary notebook: {e}")

    return NotebookMergeResponse(
        primary_notebook_id=request.primary_notebook_id,
        secondary_notebook_id=request.secondary_notebook_id,
        sources_merged=sources_merged,
        sources_linked=sources_linked,
        notes_merged=notes_merged,
        secondary_archived=secondary_archived,
    )


@router.get("/notebooks/{notebook_id}/merge-candidates")
async def list_merge_candidates(notebook_id: str):
    """List other notebooks that could be merged into this one.

    Excludes the notebook itself and archived notebooks.
    """
    try:
        await Notebook.get(notebook_id)  # verify exists
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    try:
        all_notebooks = await repo_query(
            """
            SELECT id, name, description, archived, updated
            FROM notebook
            WHERE id != $nid AND archived = false
            ORDER BY updated DESC
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
    except Exception as e:
        logger.error(f"Error listing merge candidates: {e}")
        raise HTTPException(status_code=500, detail="Error listing merge candidates")

    return {
        "candidates": [
            {
                "id": str(n.get("id") or ""),
                "name": n.get("name") or "Untitled",
                "description": n.get("description"),
                "archived": n.get("archived", False),
                "updated": str(n.get("updated") or ""),
            }
            for n in all_notebooks
        ]
    }
