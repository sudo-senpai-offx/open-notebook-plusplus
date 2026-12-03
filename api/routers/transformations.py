from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, ConfigDict

from api.models import (
    DefaultPromptResponse,
    DefaultPromptUpdate,
    TransformationChainRequest,
    TransformationChainResponse,
    TransformationCreate,
    TransformationExecuteRequest,
    TransformationExecuteResponse,
    TransformationResponse,
    TransformationTestingGroundRequest,
    TransformationTestingGroundResponse,
    TransformationUpdate,
)
from open_notebook.ai.models import Model
from open_notebook.database.repository import repo_query
from open_notebook.domain.notebook import Source
from open_notebook.domain.transformation import DefaultPrompts, Transformation
from open_notebook.exceptions import InvalidInputError, OpenNotebookError
from open_notebook.services.transformation_engine import transformation_engine

router = APIRouter()


def _transformation_response(transformation: Transformation) -> TransformationResponse:
    return TransformationResponse(
        id=transformation.id or "",
        name=transformation.name,
        title=transformation.title,
        description=transformation.description,
        prompt=transformation.prompt,
        apply_default=transformation.apply_default,
        model_id=transformation.model_id,
        created=str(transformation.created),
        updated=str(transformation.updated),
    )


@router.get("/transformations/built-in")
async def list_built_in_prompts():
    """List built-in card-generation prompts (P2). Pure data, no database."""
    from open_notebook.domain.card_prompts import BUILT_IN

    return [
        {
            "key": entry["key"],
            "name": entry["name"],
            "title": entry["title"],
            "description": entry["description"],
            "format": entry["format"],
            "prompt": entry["prompt"],
        }
        for entry in BUILT_IN
    ]


@router.post("/transformations/built-in/{key}", response_model=TransformationResponse)
async def install_built_in_prompt(key: str):
    """Install a built-in prompt as a regular transformation (editable after)."""
    from open_notebook.domain.card_prompts import get_built_in

    entry = get_built_in(key)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Unknown built-in: {key}")
    try:
        existing = await Transformation.get_all(order_by="name asc")
        if any(t.name == entry["name"] for t in existing):
            raise HTTPException(
                status_code=409,
                detail=f"Transformation '{entry['name']}' already installed",
            )
        transformation = Transformation(
            name=entry["name"],
            title=entry["title"],
            description=entry["description"],
            prompt=entry["prompt"],
            apply_default=False,
        )
        await transformation.save()
        return _transformation_response(transformation)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error installing built-in prompt {key}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error installing built-in prompt: {str(e)}"
        )


@router.get("/transformations", response_model=List[TransformationResponse])
async def get_transformations():
    """Get all transformations."""
    try:
        transformations = await Transformation.get_all(order_by="name asc")

        return [
            _transformation_response(transformation)
            for transformation in transformations
        ]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching transformations: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching transformations: {str(e)}"
        )


@router.post("/transformations", response_model=TransformationResponse)
async def create_transformation(transformation_data: TransformationCreate):
    """Create a new transformation."""
    try:
        # Reject unknown model references up front (same check as execute);
        # otherwise an invalid model_id is stored and only fails at run time.
        if transformation_data.model_id:
            model = await Model.get(transformation_data.model_id)
            if not model:
                raise HTTPException(status_code=404, detail="Model not found")

        new_transformation = Transformation(
            name=transformation_data.name,
            title=transformation_data.title,
            description=transformation_data.description,
            prompt=transformation_data.prompt,
            apply_default=transformation_data.apply_default,
            model_id=transformation_data.model_id,
        )
        await new_transformation.save()

        return _transformation_response(new_transformation)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating transformation: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error creating transformation: {str(e)}"
        )


@router.post("/transformations/execute", response_model=TransformationExecuteResponse)
async def execute_transformation(execute_request: TransformationExecuteRequest):
    """Execute a transformation on input text via TransformationEngine.

    Uses Jinja2 sandboxing, <source_document> XML isolation, input_hash
    caching, and the regulated provider pipeline (requires_single_shot=True).
    Non-sandbox runs persist output to the source table and transformation_run table.
    """
    try:
        # Validate transformation exists
        transformation = await Transformation.get(execute_request.transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        model_id = execute_request.model_id or transformation.model_id

        # Validate explicit or transformation-specific model exists
        if model_id:
            model = await Model.get(model_id)
            if not model:
                raise HTTPException(status_code=404, detail="Model not found")

        # Build input chunks from the input text
        input_chunks = [
            {
                "chunk_id": f"chunk:input:0",
                "source_id": execute_request.source_id,
                "source_title": "Input text",
                "page_number": None,
                "char_start": 0,
                "char_end": len(execute_request.input_text),
                "text": execute_request.input_text,
            }
        ]

        # Execute via TransformationEngine (is_sandbox=False = persist output)
        result = await transformation_engine.execute(
            template=transformation,
            inputs=input_chunks,
            model_tier="cloud_free",
            model=model_id,
            temperature=0.7,
            is_sandbox=False,
            system_prompt=None,
            artifact_tier=execute_request.artifact_tier,
            source_id=execute_request.source_id,
        )

        return TransformationExecuteResponse(
            output=result["output"],
            transformation_id=execute_request.transformation_id,
            model_id=result.get("model_id", model_id),
            model_tier=result.get("model_tier", "cloud_free"),
            is_sandbox=result.get("is_sandbox", False),
            cached=result.get("cached", False),
            map_reduce_used=result.get("map_reduce_used", False),
            citations=result.get("citations", []),
            provider_used=result.get("provider_used"),
            artifact_tier_used=result.get("artifact_tier_used"),
            latency_ms=result.get("latency_ms"),
            input_chars=result.get("input_chars"),
            output_chars=result.get("output_chars"),
            reasoning=result.get("reasoning_content"),
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error executing transformation: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error executing transformation: {str(e)}"
        )


@router.post("/transformations/testing-ground", response_model=TransformationTestingGroundResponse)
async def transformation_testing_ground(request: TransformationTestingGroundRequest):
    """Testing ground for transformations.

    Allows inline prompt editing and dry-run execution without persisting results.
    Runs through TransformationEngine with is_sandbox=True (ephemeral output).
    Returns output, token count, and estimated cost for evaluation before applying.
    """
    try:
        # Validate transformation exists
        transformation = await Transformation.get(request.transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        # Resolve input text
        input_text = request.input_text
        if request.source_id and not input_text:
            source = await Source.get(request.source_id)
            if not source:
                raise HTTPException(status_code=404, detail="Source not found")
            input_text = source.full_text or ""

        if not input_text:
            raise HTTPException(
                status_code=400, detail="No input text provided (or source has no text)"
            )

        # Resolve model
        model_id = request.model_id or transformation.model_id
        if model_id:
            model = await Model.get(model_id)
            if not model:
                raise HTTPException(status_code=404, detail="Model not found")

        # Resolve prompt: override takes precedence
        prompt_used = request.prompt_override or transformation.prompt

        # Build input chunks
        input_chunks = [
            {
                "chunk_id": f"chunk:input:0",
                "source_id": request.source_id or None,
                "source_title": "Input text",
                "page_number": None,
                "char_start": 0,
                "char_end": len(input_text),
                "text": input_text,
            }
        ]

        # Execute via TransformationEngine (is_sandbox=True = ephemeral, no persistence)
        result = await transformation_engine.execute(
            template=transformation,
            inputs=input_chunks,
            model_tier="cloud_free",
            model=model_id,
            temperature=0.7,
            is_sandbox=True,
            system_prompt=prompt_used,
            artifact_tier=request.artifact_tier,
            source_id=request.source_id,
        )

        output = result["output"]

        # Token/cost estimates
        input_chars = len(input_text)
        output_chars = len(output)
        token_count = output_chars // 4  # Rough estimate: 4 chars per token
        estimated_cost = token_count * 0.0001  # Rough estimate per token

        return TransformationTestingGroundResponse(
            output=output,
            transformation_id=request.transformation_id,
            model_id=model_id,
            prompt_used=prompt_used,
            token_count=token_count,
            estimated_cost=estimated_cost,
            input_chars=input_chars,
            output_chars=output_chars,
            is_sandbox=result.get("is_sandbox", True),
            cached=result.get("cached", False),
            provider_used=result.get("provider_used"),
            artifact_tier_used=result.get("artifact_tier_used"),
            latency_ms=result.get("latency_ms"),
            reasoning=result.get("reasoning_content"),
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error in transformation testing ground: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Testing ground error: {str(e)}"
        )


@router.post(
    "/transformations/execute-chain",
    response_model=TransformationChainResponse,
)
async def execute_transformation_chain(request: TransformationChainRequest):
    """Execute an ordered chain of transformations (A → B → C).

    Each step's output is passed as {{input}} to the next step.
    {{source_dense_facts}} and {{source_summary}} are exposed in the
    Jinja2 template context for cross-checking against source artifacts.
    Each step is re-evaluated through context_regulator.py.
    """
    try:
        chain_dicts = [
            {
                "transformation_id": step.transformation_id,
                "artifact_tier": step.artifact_tier,
                "model_id": step.model_id,
                "prompt_override": step.prompt_override,
            }
            for step in request.chain
        ]

        result = await transformation_engine.execute_chain(
            chain=chain_dicts,
            source_id=request.source_id,
            model_tier=request.model_tier,
        )

        return TransformationChainResponse(
            final_output=result["final_output"],
            step_outputs=result["step_outputs"],
            total_latency_ms=result["total_latency_ms"],
            source_id=result["source_id"],
            steps_completed=result["steps_completed"],
            total_steps=result["total_steps"],
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error in transformation chain execution: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Chain execution error: {str(e)}"
        )


@router.get("/transformations/default-prompt", response_model=DefaultPromptResponse)
async def get_default_prompt():
    """Get the default transformation prompt."""
    try:
        default_prompts: DefaultPrompts = await DefaultPrompts.get_instance()  # type: ignore[assignment]

        return DefaultPromptResponse(
            transformation_instructions=default_prompts.transformation_instructions
            or ""
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching default prompt: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching default prompt: {str(e)}"
        )


@router.put("/transformations/default-prompt", response_model=DefaultPromptResponse)
async def update_default_prompt(prompt_update: DefaultPromptUpdate):
    """Update the default transformation prompt."""
    try:
        default_prompts: DefaultPrompts = await DefaultPrompts.get_instance()  # type: ignore[assignment]

        default_prompts.transformation_instructions = (
            prompt_update.transformation_instructions
        )
        await default_prompts.update()

        return DefaultPromptResponse(
            transformation_instructions=default_prompts.transformation_instructions
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating default prompt: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating default prompt: {str(e)}"
        )


@router.get(
    "/transformations/{transformation_id}", response_model=TransformationResponse
)
async def get_transformation(transformation_id: str):
    """Get a specific transformation by ID."""
    try:
        transformation = await Transformation.get(transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        return _transformation_response(transformation)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching transformation {transformation_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching transformation: {str(e)}"
        )


@router.put(
    "/transformations/{transformation_id}", response_model=TransformationResponse
)
async def update_transformation(
    transformation_id: str, transformation_update: TransformationUpdate
):
    """Update a transformation."""
    try:
        transformation = await Transformation.get(transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        # Update only provided fields
        if transformation_update.name is not None:
            transformation.name = transformation_update.name
        if transformation_update.title is not None:
            transformation.title = transformation_update.title
        # An explicit "" (or null) clears the description; only an absent
        # field leaves it untouched.
        if "description" in transformation_update.model_fields_set:
            transformation.description = transformation_update.description or ""
        if transformation_update.prompt is not None:
            transformation.prompt = transformation_update.prompt
        if transformation_update.apply_default is not None:
            transformation.apply_default = transformation_update.apply_default
        if "model_id" in transformation_update.model_fields_set:
            # Validate a newly supplied model reference (allow clearing to None).
            if transformation_update.model_id:
                model = await Model.get(transformation_update.model_id)
                if not model:
                    raise HTTPException(status_code=404, detail="Model not found")
            transformation.model_id = transformation_update.model_id

        await transformation.save()

        return _transformation_response(transformation)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating transformation {transformation_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating transformation: {str(e)}"
        )


@router.delete("/transformations/{transformation_id}")
async def delete_transformation(transformation_id: str):
    """Delete a transformation."""
    try:
        transformation = await Transformation.get(transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        await transformation.delete()

        return {"message": "Transformation deleted successfully"}
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting transformation {transformation_id}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error deleting transformation: {str(e)}"
        )


# ── Transformation runs & cache ─────────────────────────────────────


class TransformationRunResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    template_id: Optional[str]
    input_hash: str
    model_tier: str
    model: Optional[str]
    status: str
    input_chunk_ids: List[str]
    output_source_id: Optional[str]
    error_message: Optional[str]
    created_at: Optional[str]
    completed_at: Optional[str]
    is_sandbox: bool


@router.get("/transformations/runs", response_model=List[TransformationRunResponse])
async def list_transformation_runs(
    limit: int = Query(50, ge=1, le=200, description="Max runs to return"),
):
    """List recent transformation runs."""
    try:
        rows = await repo_query(
            "SELECT * FROM transformation_run ORDER BY created DESC LIMIT $limit",
            {"limit": limit},
        )
        return [
            TransformationRunResponse(
                id=str(r.get("id", "")),
                template_id=str(r.get("template_id", ""))
                if r.get("template_id")
                else None,
                input_hash=r.get("input_hash", ""),
                model_tier=r.get("model_tier", ""),
                model=r.get("model"),
                status=r.get("status", ""),
                input_chunk_ids=r.get("input_chunk_ids", []) or [],
                output_source_id=str(r.get("output_source_id", ""))
                if r.get("output_source_id")
                else None,
                error_message=r.get("error_message"),
                created_at=str(r.get("created", "")) if r.get("created") else None,
                completed_at=str(r.get("completed_at", ""))
                if r.get("completed_at")
                else None,
                is_sandbox=r.get("is_sandbox", False),
                provider_used=r.get("provider_used"),
                artifact_tier_used=r.get("artifact_tier_used"),
                reasoning_content=r.get("reasoning_content"),
                latency_ms=r.get("latency_ms"),
                input_chars=r.get("input_chars"),
                output_chars=r.get("output_chars"),
                step_outputs=r.get("step_outputs", []) or [],
            )
            for r in (rows or [])
        ]
    except Exception as e:
        logger.warning(f"list transformation runs failed: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to list transformation runs"
        )


@router.post("/transformations/cache/clear")
async def clear_transformation_cache():
    """Clear the input_hash cache for the TransformationEngine."""
    try:
        from open_notebook.services.transformation_engine import (
            transformation_engine,
        )

        cleared = await transformation_engine.clear_cache()
        return {"cleared": cleared, "message": "Transformation cache cleared"}
    except Exception as e:
        logger.warning(f"clear transformation cache failed: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to clear transformation cache"
        )
