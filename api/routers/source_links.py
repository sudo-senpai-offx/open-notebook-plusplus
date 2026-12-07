"""Source Link API — cross-notebook source linking (P0-2).

Manages `source_link` edges (migration 62) so one source can appear in
multiple notebooks. The `reference` edge (source.notebook_id → notebook)
is the single-owner link; `source_link` is the many:many cross-notebook
link. Both are SurrealDB record links, not foreign keys.
"""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import Notebook, Source
from open_notebook.exceptions import InvalidInputError, NotFoundError, OpenNotebookError

router = APIRouter()


class SourceLinkCreate(BaseModel):
    source_id: str = Field(..., description="Source record ID")
    notebook_id: str = Field(..., description="Notebook record ID to link the source into")
    context_level: Optional[str] = Field(
        "full", description="Context level: 'full', 'insights', or 'off'"
    )


class SourceLinkResponse(BaseModel):
    source_id: str
    notebook_id: str
    context_level: Optional[str] = None


class SourceLinkListResponse(BaseModel):
    links: List[SourceLinkResponse]


class SourceContextLevel(BaseModel):
    source_id: str
    source_title: str
    context_level: str  # "full" | "insights" | "off"


class SourceContextLevelList(BaseModel):
    notebook_id: str
    sources: List[SourceContextLevel]


@router.get("/sources/{source_id}/notebook-links", response_model=SourceLinkListResponse)
async def list_source_notebook_links(source_id: str):
    """List all notebooks a source is linked to via source_link edges.

    Returns the cross-notebook links for a source. The owning notebook
    (via source.notebook_id / reference edge) is NOT included here —
    only additional notebooks the source has been linked into.
    """
    try:
        await Source.get(source_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Source not found")
    except OpenNotebookError:
        raise

    try:
        rows = await repo_query(
            """
            SELECT in AS notebook_id, out AS source_id, context_level
            FROM source_link
            WHERE out = $source_id
            """,
            {"source_id": ensure_record_id(source_id)},
        ) or []
    except Exception as e:
        logger.error(f"Error listing source notebook links for {source_id}: {e}")
        raise HTTPException(status_code=500, detail="Error listing source notebook links")

    return SourceLinkListResponse(
        links=[
            SourceLinkResponse(
                source_id=str(r.get("source_id") or source_id),
                notebook_id=str(r.get("notebook_id") or ""),
                context_level=r.get("context_level") or "full",
            )
            for r in rows
        ]
    )


@router.get("/notebooks/{notebook_id}/source-links", response_model=SourceLinkListResponse)
async def list_notebook_source_links(notebook_id: str):
    """List all sources linked into a notebook via source_link edges.

    These are cross-notebook links — sources owned by other notebooks
    that have been linked into this one. Does NOT include sources owned
    by this notebook (those use the reference edge / source.notebook_id).
    """
    try:
        await Notebook.get(notebook_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    try:
        rows = await repo_query(
            """
            SELECT out AS source_id, in AS notebook_id, context_level
            FROM source_link
            WHERE in = $notebook_id
            """,
            {"notebook_id": ensure_record_id(notebook_id)},
        ) or []
    except Exception as e:
        logger.error(f"Error listing notebook source links for {notebook_id}: {e}")
        raise HTTPException(status_code=500, detail="Error listing notebook source links")

    return SourceLinkListResponse(
        links=[
            SourceLinkResponse(
                source_id=str(r.get("source_id") or ""),
                notebook_id=str(r.get("notebook_id") or notebook_id),
                context_level=r.get("context_level") or "full",
            )
            for r in rows
        ]
    )


@router.post("/sources/{source_id}/notebook-links", response_model=SourceLinkResponse)
async def add_source_to_notebook_link(source_id: str, request: SourceLinkCreate):
    """Link a source into an additional notebook via a source_link edge.

    Idempotent: creating a link that already exists is a no-op.
    The source's owning notebook (reference edge) is unchanged.
    """
    if request.source_id != source_id:
        raise HTTPException(
            status_code=400, detail="source_id in path and body must match"
        )

    try:
        await Source.get(source_id)  # raises NotFoundError if missing
        await Notebook.get(request.notebook_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Source or notebook not found")
    except OpenNotebookError:
        raise

    # Check idempotency — link already exists?
    try:
        existing = await repo_query(
            """
            SELECT * FROM source_link
            WHERE out = $source_id AND in = $notebook_id
            """,
            {
                "source_id": ensure_record_id(source_id),
                "notebook_id": ensure_record_id(request.notebook_id),
            },
        )
        if existing:
            return SourceLinkResponse(
                source_id=source_id,
                notebook_id=request.notebook_id,
            )
    except Exception as e:
        logger.warning(
            f"Error checking existing source_link for {source_id}->{request.notebook_id}: {e}"
        )

    try:
        await repo_query(
            """
            RELATE $source_id->source_link->$notebook_id
            SET context_level = $context_level
            """,
            {
                "source_id": ensure_record_id(source_id),
                "notebook_id": ensure_record_id(request.notebook_id),
                "context_level": request.context_level or "full",
            },
        )
    except Exception as e:
        logger.error(
            f"Error creating source_link {source_id}->{request.notebook_id}: {e}"
        )
        raise HTTPException(
            status_code=500, detail="Error linking source to notebook"
        )

    return SourceLinkResponse(
        source_id=source_id,
        notebook_id=request.notebook_id,
        context_level=request.context_level or "full",
    )


@router.delete("/sources/{source_id}/notebook-links/{notebook_id}")
async def remove_source_from_notebook_link(
    source_id: str,
    notebook_id: str,
):
    """Remove a source_link edge — unlinks a source from a notebook.

    Does NOT delete the source. Only removes the cross-notebook link.
    If the source is owned by this notebook (reference edge), this does
    nothing — use the regular remove-source endpoint for that.
    """
    try:
        await repo_query(
            "DELETE FROM source_link WHERE out = $source_id AND in = $notebook_id",
            {
                "source_id": ensure_record_id(source_id),
                "notebook_id": ensure_record_id(notebook_id),
            },
        )
    except Exception as e:
        logger.error(
            f"Error deleting source_link {source_id}->{notebook_id}: {e}"
        )
        raise HTTPException(
            status_code=500, detail="Error removing source from notebook link"
        )

    return {"message": "Source unlinked from notebook successfully"}


@router.get("/notebooks/{notebook_id}/linked-sources")
async def list_linked_sources_in_notebook(notebook_id: str):
    """List sources linked into this notebook via source_link (cross-notebook).

    Includes source metadata so the frontend can display them in the
    notebook's Sources column with a "linked from" badge.
    """
    try:
        await Notebook.get(notebook_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    try:
        rows = await repo_query(
            """
            SELECT out AS source_id
            FROM source_link
            WHERE in = $notebook_id
            """,
            {"notebook_id": ensure_record_id(notebook_id)},
        ) or []
    except Exception as e:
        logger.error(f"Error listing linked sources for notebook {notebook_id}: {e}")
        raise HTTPException(
            status_code=500, detail="Error listing linked sources"
        )

    source_ids = [str(r.get("source_id") or "") for r in rows if r.get("source_id")]
    if not source_ids:
        return {"sources": []}

    try:
        sources = await repo_query(
            "SELECT id, title, notebook_id, updated FROM source WHERE id IN $ids",
            {"ids": [ensure_record_id(sid) for sid in source_ids]},
        ) or []
    except Exception as e:
        logger.error(f"Error fetching linked source details: {e}")
        raise HTTPException(status_code=500, detail="Error fetching linked source details")

    return {
        "sources": [
            {
                "id": str(s.get("id") or ""),
                "title": s.get("title") or "Untitled source",
                "notebook_id": str(s.get("notebook_id") or ""),
                "updated": str(s.get("updated") or ""),
            }
            for s in sources
        ]
    }


@router.get("/notebooks/{notebook_id}/context-levels", response_model=SourceContextLevelList)
async def list_notebook_context_levels(notebook_id: str):
    """List context levels for all sources linked to a notebook.

    Returns the context_level (full / insights / off) for each source,
    including both owned sources (reference edge, default "full") and
    cross-notebook linked sources (source_link edge with stored level).
    """
    try:
        await Notebook.get(notebook_id)  # raises NotFoundError if missing
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except OpenNotebookError:
        raise

    result: List[SourceContextLevel] = []

    # Owned sources via reference edge — default context_level "full"
    try:
        ref_rows = await repo_query(
            """
            SELECT in AS source_id
            FROM reference
            WHERE out = $nid
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
        for row in ref_rows:
            sid = str(row.get("source_id") or "")
            if not sid:
                continue
            try:
                src = await Source.get(sid)
                if src:
                    result.append(
                        SourceContextLevel(
                            source_id=sid,
                            source_title=src.title or "Untitled source",
                            context_level="full",
                        )
                    )
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"Error fetching reference context levels: {e}")

    # Cross-notebook linked sources via source_link edge
    try:
        link_rows = await repo_query(
            """
            SELECT out AS source_id, context_level
            FROM source_link
            WHERE in = $nid
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
        seen_ids = {r.source_id for r in result}
        for row in link_rows:
            sid = str(row.get("source_id") or "")
            if not sid or sid in seen_ids:
                continue
            try:
                src = await Source.get(sid)
                if src:
                    result.append(
                        SourceContextLevel(
                            source_id=sid,
                            source_title=src.title or "Untitled source",
                            context_level=row.get("context_level") or "full",
                        )
                    )
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"Error fetching source_link context levels: {e}")

    return SourceContextLevelList(notebook_id=notebook_id, sources=result)
