"""Notebook Templates API (P2-2)."""

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from typing import List, Optional

from open_notebook.domain.notebook_template import NotebookTemplate
from open_notebook.exceptions import InvalidInputError, NotFoundError, OpenNotebookError

router = APIRouter()


class NotebookTemplateResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    field: Optional[str] = None
    curated: Optional[bool] = None
    expected_completion_duration: Optional[int] = None
    default_transformations: List[str]
    is_builtin: bool


class NotebookTemplateCreate(BaseModel):
    name: str = Field(..., description="Template name")
    description: Optional[str] = None
    field: Optional[str] = None
    curated: Optional[bool] = None
    expected_completion_duration: Optional[int] = None
    default_transformations: List[str] = Field(default_factory=list)
    is_builtin: bool = False


class NotebookTemplateUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    field: Optional[str] = None
    curated: Optional[bool] = None
    expected_completion_duration: Optional[int] = None
    default_transformations: Optional[List[str]] = None
    is_builtin: Optional[bool] = None


class ApplyTemplateRequest(BaseModel):
    template_id: str = Field(..., description="Template ID to apply")
    notebook_name: Optional[str] = Field(
        None, description="Name for the new notebook (defaults to template name)"
    )


@router.get("/notebooks/templates", response_model=List[NotebookTemplateResponse])
async def list_templates():
    """List all notebook templates."""
    try:
        templates = await NotebookTemplate.list_all()
        return [
            NotebookTemplateResponse(
                id=t.record_id,
                name=t.name,
                description=t.description,
                field=t.field,
                curated=t.curated,
                expected_completion_duration=t.expected_completion_duration,
                default_transformations=t.default_transformations,
                is_builtin=t.is_builtin,
            )
            for t in templates
        ]
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error listing templates: {e}")
        raise HTTPException(status_code=500, detail="Error listing templates")


@router.post("/notebooks/templates", response_model=NotebookTemplateResponse)
async def create_template(template: NotebookTemplateCreate):
    """Create a new notebook template."""
    try:
        tmpl = NotebookTemplate(
            name=template.name,
            description=template.description,
            field=template.field,
            curated=template.curated,
            expected_completion_duration=template.expected_completion_duration,
            default_transformations=template.default_transformations,
            is_builtin=template.is_builtin,
        )
        await tmpl.save()
        return NotebookTemplateResponse(
            id=tmpl.record_id,
            name=tmpl.name,
            description=tmpl.description,
            field=tmpl.field,
            curated=tmpl.curated,
            expected_completion_duration=tmpl.expected_completion_duration,
            default_transformations=tmpl.default_transformations,
            is_builtin=tmpl.is_builtin,
        )
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating template: {e}")
        raise HTTPException(status_code=500, detail="Error creating template")


@router.get("/notebooks/templates/{template_id}", response_model=NotebookTemplateResponse)
async def get_template(template_id: str):
    """Get a specific template by ID."""
    try:
        tmpl = await NotebookTemplate.get_by_id(template_id)
        if not tmpl:
            raise HTTPException(status_code=404, detail="Template not found")
        return NotebookTemplateResponse(
            id=tmpl.record_id,
            name=tmpl.name,
            description=tmpl.description,
            field=tmpl.field,
            curated=tmpl.curated,
            expected_completion_duration=tmpl.expected_completion_duration,
            default_transformations=tmpl.default_transformations,
            is_builtin=tmpl.is_builtin,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error getting template {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Error getting template")


@router.put("/notebooks/templates/{template_id}", response_model=NotebookTemplateResponse)
async def update_template(template_id: str, update: NotebookTemplateUpdate):
    """Update an existing template."""
    try:
        tmpl = await NotebookTemplate.get_by_id(template_id)
        if not tmpl:
            raise HTTPException(status_code=404, detail="Template not found")
        if tmpl.is_builtin:
            raise HTTPException(
                status_code=400, detail="Built-in templates cannot be modified"
            )

        if update.name is not None:
            tmpl.name = update.name
        if update.description is not None:
            tmpl.description = update.description
        if update.field is not None:
            tmpl.field = update.field
        if update.curated is not None:
            tmpl.curated = update.curated
        if update.expected_completion_duration is not None:
            tmpl.expected_completion_duration = update.expected_completion_duration
        if update.default_transformations is not None:
            tmpl.default_transformations = update.default_transformations
        if update.is_builtin is not None:
            tmpl.is_builtin = update.is_builtin

        await tmpl.save()
        return NotebookTemplateResponse(
            id=tmpl.record_id,
            name=tmpl.name,
            description=tmpl.description,
            field=tmpl.field,
            curated=tmpl.curated,
            expected_completion_duration=tmpl.expected_completion_duration,
            default_transformations=tmpl.default_transformations,
            is_builtin=tmpl.is_builtin,
        )
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating template {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Error updating template")


@router.delete("/notebooks/templates/{template_id}")
async def delete_template(template_id: str):
    """Delete a template (built-in templates cannot be deleted)."""
    try:
        tmpl = await NotebookTemplate.get_by_id(template_id)
        if not tmpl:
            raise HTTPException(status_code=404, detail="Template not found")
        await tmpl.delete()
        return {"message": "Template deleted successfully"}
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting template {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Error deleting template")


@router.post("/notebooks/templates/apply", response_model=dict)
async def apply_template(request: ApplyTemplateRequest):
    """Create a new notebook from a template."""
    try:
        tmpl = await NotebookTemplate.get_by_id(request.template_id)
        if not tmpl:
            raise HTTPException(status_code=404, detail="Template not found")
        result = await tmpl.apply(request.notebook_name)
        return result
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error applying template {request.template_id}: {e}")
        raise HTTPException(status_code=500, detail="Error applying template")
