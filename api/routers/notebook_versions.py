"""Notebook Version History API (P2-1)."""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import List, Optional

from open_notebook.domain.notebook_version import NotebookVersion
from open_notebook.exceptions import InvalidInputError, NotFoundError, OpenNotebookError

router = APIRouter()


class NotebookVersionResponse(BaseModel):
    id: str
    notebook_id: str
    version: int
    name: str
    description: Optional[str] = None
    archived: Optional[bool] = None
    field: Optional[str] = None
    expected_completion_duration: Optional[int] = None
    curated: Optional[bool] = None
    source_count: int
    note_count: int
    created_at: str
    created_by: Optional[str] = None
    change_summary: Optional[str] = None
    parent_version: Optional[int] = None


class CreateVersionSnapshotRequest(BaseModel):
    notebook_id: str = Field(..., description="Notebook ID to snapshot")
    change_summary: Optional[str] = Field(
        None, description="Description of what changed"
    )
    created_by: Optional[str] = Field(
        None, description="Who/what created this snapshot"
    )


class RestoreVersionRequest(BaseModel):
    notebook_id: str = Field(..., description="Notebook ID to restore")
    version: int = Field(..., description="Version number to restore to")


@router.get("/notebooks/{notebook_id}/versions", response_model=List[NotebookVersionResponse])
async def list_notebook_versions(notebook_id: str):
    """List all version snapshots for a notebook, newest first."""
    try:
        versions = await NotebookVersion.list_for_notebook(notebook_id)
        return [
            NotebookVersionResponse(
                id=v.record_id,
                notebook_id=v.notebook_id,
                version=v.version,
                name=v.name,
                description=v.description,
                archived=v.archived,
                field=v.field,
                expected_completion_duration=v.expected_completion_duration,
                curated=v.curated,
                source_count=v.source_count,
                note_count=v.note_count,
                created_at=v.created_at.isoformat() if v.created_at else "",
                created_by=v.created_by,
                change_summary=v.change_summary,
                parent_version=v.parent_version,
            )
            for v in versions
        ]
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error listing notebook versions: {e}")
        raise HTTPException(status_code=500, detail="Error listing notebook versions")


@router.get("/notebooks/{notebook_id}/versions/{version}", response_model=NotebookVersionResponse)
async def get_notebook_version(notebook_id: str, version: int):
    """Get a specific version snapshot."""
    try:
        v = await NotebookVersion.get_by_number(notebook_id, version)
        if not v:
            raise HTTPException(status_code=404, detail="Version not found")
        return NotebookVersionResponse(
            id=v.record_id,
            notebook_id=v.notebook_id,
            version=v.version,
            name=v.name,
            description=v.description,
            archived=v.archived,
            field=v.field,
            expected_completion_duration=v.expected_completion_duration,
            curated=v.curated,
            source_count=v.source_count,
            note_count=v.note_count,
            created_at=v.created_at.isoformat() if v.created_at else "",
            created_by=v.created_by,
            change_summary=v.change_summary,
            parent_version=v.parent_version,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error getting notebook version: {e}")
        raise HTTPException(status_code=500, detail="Error getting notebook version")


@router.post("/notebooks/versions/snapshot", response_model=NotebookVersionResponse)
async def create_version_snapshot(request: CreateVersionSnapshotRequest):
    """Create a new version snapshot for a notebook."""
    try:
        from open_notebook.domain.notebook import Notebook

        nb = await Notebook.get(request.notebook_id)
        if not nb:
            raise HTTPException(status_code=404, detail="Notebook not found")

        sources = await nb.get_sources()
        notes = await nb.get_notes()

        snapshot = await NotebookVersion.create_snapshot(
            notebook_id=request.notebook_id,
            name=nb.name,
            description=nb.description,
            archived=nb.archived,
            field=nb.field,
            expected_completion_duration=nb.expected_completion_duration,
            curated=nb.curated,
            source_count=len(sources),
            note_count=len(notes),
            change_summary=request.change_summary,
            created_by=request.created_by,
        )

        return NotebookVersionResponse(
            id=snapshot.record_id,
            notebook_id=snapshot.notebook_id,
            version=snapshot.version,
            name=snapshot.name,
            description=snapshot.description,
            archived=snapshot.archived,
            field=snapshot.field,
            expected_completion_duration=snapshot.expected_completion_duration,
            curated=snapshot.curated,
            source_count=snapshot.source_count,
            note_count=snapshot.note_count,
            created_at=snapshot.created_at.isoformat() if snapshot.created_at else "",
            created_by=snapshot.created_by,
            change_summary=snapshot.change_summary,
            parent_version=snapshot.parent_version,
        )
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating version snapshot: {e}")
        raise HTTPException(status_code=500, detail="Error creating version snapshot")


@router.post("/notebooks/versions/restore", response_model=dict)
async def restore_notebook_version(request: RestoreVersionRequest):
    """Restore a notebook to a previous version."""
    try:
        v = await NotebookVersion.get_by_number(request.notebook_id, request.version)
        if not v:
            raise HTTPException(status_code=404, detail="Version not found")
        result = await v.restore_to_notebook()
        return result
    except HTTPException:
        raise
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error restoring notebook version: {e}")
        raise HTTPException(status_code=500, detail="Error restoring notebook version")
