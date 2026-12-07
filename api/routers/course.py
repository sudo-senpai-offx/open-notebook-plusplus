"""
Course API router for ON++.

Endpoints:
  POST   /api/courses                              Create a course
  GET    /api/courses                              List courses
  GET    /api/courses/{id}                         Get a course
  PUT    /api/courses/{id}                         Update a course
  DELETE /api/courses/{id}                         Archive a course
  POST   /api/courses/{id}/drafts                  Create a course draft
  POST   /api/courses/drafts/{id}/advance          Run next pipeline stage
  POST   /api/courses/drafts/{id}/approve          Approve a checkpoint
  POST   /api/courses/drafts/{id}/abandon          Soft-delete a draft
  GET    /api/courses/drafts/{id}                  Get a draft
  GET    /api/courses/{id}/alignment               Get alignment audit report
  POST   /api/courses/{id}/export                  Export course (SCORM/PDF/HTML/Markdown)
  GET    /api/courses/{id}/objectives              List objectives
  GET    /api/courses/{id}/lessons                 List lessons
  GET    /api/courses/{id}/assessments             List assessments
  POST   /api/courses/{id}/enroll                  Enroll a user
  GET    /api/courses/{id}/enrollments             List enrollments
"""

from __future__ import annotations

from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.domain.course import (
    Course,
    CourseDraft,
    CourseObjective,
    CourseLesson,
    CourseAssessment,
    CourseEnrollment,
    CourseStatus,
    DraftStatus,
)
from open_notebook.course.alignment import audit_course, AlignmentReport
from open_notebook.course.bloom import validate_mix, preset_mix
from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.export.scorm import build_scorm_package
from open_notebook.exceptions import InvalidInputError, NotFoundError
from open_notebook.graphs.course import (
    build_course_graph,
    course_graph,
    generate_assessments,
    generate_brief,
    generate_lessons,
    generate_objectives,
    generate_outline,
    PIPELINE_STAGES,
    NEXT_STAGE,
)

router = APIRouter(prefix="/courses", tags=["courses"])


# ── Request/Response models ─────────────────────────────────────────


class CourseCreate(BaseModel):
    title: str = Field(..., description="Course title")
    description: Optional[str] = Field(None, description="Course description")
    notebook_id: str = Field(..., description="Parent Notebook record ID")
    field: Optional[str] = Field(None, description="Subject field")
    estimated_duration_days: Optional[int] = Field(
        None, description="Estimated completion duration in days"
    )
    bloom_mix: Optional[dict] = Field(
        None, description="Target Bloom mix (must sum to 100)"
    )
    grounding_minimum_percent: int = Field(
        70, description="Minimum %% of lessons that must be source-grounded"
    )
    narrator_voice_id: Optional[str] = Field(None, description="Course narrator voice ID")
    narrator_speed: float = Field(1.0, description="Narrator playback speed")


class CourseResponse(BaseModel):
    id: str
    title: str
    description: Optional[str]
    notebook_id: str
    status: CourseStatus
    field: Optional[str]
    estimated_duration_days: Optional[int]
    narrator_voice_id: Optional[str]
    narrator_speed: float
    grounding_minimum_percent: int
    bloom_mix: dict
    created: Optional[str]
    updated: Optional[str]


class CourseUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    field: Optional[str] = None
    estimated_duration_days: Optional[int] = None
    narrator_voice_id: Optional[str] = None
    narrator_speed: Optional[float] = None
    grounding_minimum_percent: Optional[int] = None
    bloom_mix: Optional[dict] = None
    status: Optional[CourseStatus] = None


class DraftCreate(BaseModel):
    course_id: Optional[str] = Field(
        None, description="Parent Course record ID (None for pre-course drafts)"
    )
    topic: str = Field(..., description="Course topic")
    audience: str = Field("general", description="Target audience")
    prior_knowledge: str = Field("beginner", description="Learner prior knowledge")
    bloom_mix: Optional[dict] = Field(
        None, description="Target Bloom mix (defaults to foundational)"
    )
    estimated_duration_days: Optional[int] = None
    notebook_id: Optional[str] = Field(
        None, description="Source-grounding Notebook ID"
    )
    model_tier: str = Field("cloud", description="cloud | local")
    token_budget: int = Field(200000, description="Token budget for generation")


class DraftResponse(BaseModel):
    id: str
    course_id: Optional[str]
    stage: str
    status: DraftStatus
    version: int
    payload: dict
    alignment_report: dict
    created: Optional[str]
    updated: Optional[str]


class DraftAdvance(BaseModel):
    model_tier: Optional[str] = Field(None, description="Override model tier")
    token_budget: Optional[int] = Field(None, description="Override token budget")


class DraftGenerateRequest(BaseModel):
    stage: Optional[str] = Field(
        None, description="Stage to generate: brief|objectives|outline|lessons|assessments"
    )
    artifact_tier: Optional[str] = Field(
        None, description="Artifact tier override: raw|dense_facts|hierarchical_summary"
    )
    regenerate: bool = Field(
        False, description="Regenerate even if content already exists"
    )


class DraftApprove(BaseModel):
    checkpoint: str = Field(..., description="Checkpoint to approve: brief|objectives|outline|lessons|assessments|publish")
    approved: bool = Field(True, description="Whether the checkpoint is approved")
    feedback: Optional[str] = Field(None, description="Human feedback")


class ExportRequest(BaseModel):
    format: str = Field("scorm12", description="scorm12|scorm2004|pdf|docx|html|markdown")


class EnrollRequest(BaseModel):
    user_id: str = Field(..., description="Learner user ID")


# ── Courses ─────────────────────────────────────────────────────────


@router.post("", response_model=CourseResponse)
async def create_course(course_data: CourseCreate):
    """Create a new course referencing a Notebook as source grounding."""
    try:
        # Validate notebook exists
        from open_notebook.domain.notebook import Notebook
        await Notebook.get(course_data.notebook_id)

        # Validate bloom mix if provided
        bloom_mix = course_data.bloom_mix or {}
        if bloom_mix:
            errors = validate_mix(bloom_mix)
            if errors:
                raise HTTPException(
                    status_code=400, detail=f"Invalid bloom_mix: {', '.join(errors)}"
                )

        course = Course(
            title=course_data.title,
            description=course_data.description,
            notebook_id=course_data.notebook_id,
            status="draft",
            field=course_data.field,
            estimated_duration_days=course_data.estimated_duration_days,
            narrator_voice_id=course_data.narrator_voice_id,
            narrator_speed=course_data.narrator_speed,
            grounding_minimum_percent=course_data.grounding_minimum_percent,
            bloom_mix=bloom_mix,
        )
        await course.save()
        return _course_response(course)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Notebook not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Create course failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create course")


@router.get("", response_model=List[CourseResponse])
async def list_courses(
    status: Optional[CourseStatus] = Query(None, description="Filter by status"),
    notebook_id: Optional[str] = Query(None, description="Filter by notebook"),
):
    """List courses, optionally filtered by status or notebook."""
    try:
        courses = await Course.get_all(order_by="updated desc")
        result = []
        for c in courses:
            if status and c.status != status:
                continue
            if notebook_id and c.notebook_id != notebook_id:
                continue
            result.append(_course_response(c))
        return result
    except Exception as e:
        logger.error(f"List courses failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to list courses")


@router.get("/{course_id}", response_model=CourseResponse)
async def get_course(course_id: str):
    """Get a specific course."""
    try:
        course = await Course.get(course_id)
        return _course_response(course)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


@router.put("/{course_id}", response_model=CourseResponse)
async def update_course(course_id: str, course_data: CourseUpdate):
    """Update a course."""
    try:
        course = await Course.get(course_id)
        if course_data.title is not None:
            course.title = course_data.title
        if course_data.description is not None:
            course.description = course_data.description
        if course_data.field is not None:
            course.field = course_data.field
        if course_data.estimated_duration_days is not None:
            course.estimated_duration_days = course_data.estimated_duration_days
        if course_data.narrator_voice_id is not None:
            course.narrator_voice_id = course_data.narrator_voice_id
        if course_data.narrator_speed is not None:
            course.narrator_speed = course_data.narrator_speed
        if course_data.grounding_minimum_percent is not None:
            course.grounding_minimum_percent = course_data.grounding_minimum_percent
        if course_data.bloom_mix is not None:
            errors = validate_mix(course_data.bloom_mix)
            if errors:
                raise HTTPException(
                    status_code=400, detail=f"Invalid bloom_mix: {', '.join(errors)}"
                )
            course.bloom_mix = course_data.bloom_mix
        if course_data.status is not None:
            course.status = course_data.status
        await course.save()
        return _course_response(course)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Update course failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to update course")


@router.delete("/{course_id}")
async def delete_course(course_id: str):
    """Archive a course (soft delete via status change)."""
    try:
        course = await Course.get(course_id)
        course.status = "archived"
        await course.save()
        return {"message": "Course archived"}
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


# ── Course components ───────────────────────────────────────────────


@router.get("/{course_id}/objectives", response_model=List[dict])
async def list_objectives(course_id: str):
    """List objectives for a course."""
    try:
        course = await Course.get(course_id)
        objectives = await course.get_objectives()
        return [
            {
                "id": str(o.id),
                "course_id": o.course_id,
                "title": o.title,
                "description": o.description,
                "bloom_level": o.bloom_level,
                "bloom_verb": o.bloom_verb,
                "condition": o.condition,
                "criterion": o.criterion,
                "order_index": o.order_index,
                "created": str(o.created) if o.created else None,
                "updated": str(o.updated) if o.updated else None,
            }
            for o in objectives
        ]
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


@router.get("/{course_id}/lessons", response_model=List[dict])
async def list_lessons(course_id: str):
    """List lessons for a course."""
    try:
        course = await Course.get(course_id)
        lessons = await course.get_lessons()
        return [
            {
                "id": str(l.id),
                "course_id": l.course_id,
                "module_title": l.module_title,
                "title": l.title,
                "content": l.content,
                "order_index": l.order_index,
                "prerequisite_lesson_ids": l.prerequisite_lesson_ids,
                "objective_ids": l.objective_ids,
                "block_type": l.block_type,
                "source_id": l.source_id,
                "transformation_id": l.transformation_id,
                "flashcard_ids": l.flashcard_ids,
                "remedial_branch": l.remedial_branch,
                "ai_generated": l.ai_generated,
                "narrator_voice_id": l.narrator_voice_id,
                "created": str(l.created) if l.created else None,
                "updated": str(l.updated) if l.updated else None,
            }
            for l in lessons
        ]
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


@router.get("/{course_id}/assessments", response_model=List[dict])
async def list_assessments(course_id: str):
    """List assessments for a course."""
    try:
        course = await Course.get(course_id)
        assessments = await course.get_assessments()
        return [
            {
                "id": str(a.id),
                "course_id": a.course_id,
                "lesson_id": a.lesson_id,
                "objective_id": a.objective_id,
                "item_type": a.item_type,
                "question": a.question,
                "answer": a.answer,
                "options": a.options,
                "bloom_level": a.bloom_level,
                "points": a.points,
                "order_index": a.order_index,
                "created": str(a.created) if a.created else None,
                "updated": str(a.updated) if a.updated else None,
            }
            for a in assessments
        ]
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


# ── Drafts ──────────────────────────────────────────────────────────


@router.post("/{course_id}/drafts", response_model=DraftResponse)
async def create_draft(course_id: str, draft_data: DraftCreate):
    """Create a course draft (starts the pipeline at C0 — Brief)."""
    try:
        # Validate bloom mix
        bloom_mix = draft_data.bloom_mix or preset_mix("foundational")
        if bloom_mix:
            errors = validate_mix(bloom_mix)
            if errors:
                raise HTTPException(
                    status_code=400, detail=f"Invalid bloom_mix: {', '.join(errors)}"
                )

        payload = {
            "course_title": draft_data.topic,
            "course_description": "",
            "audience": draft_data.audience,
            "prior_knowledge": draft_data.prior_knowledge,
            "bloom_mix": bloom_mix,
            "estimated_duration_days": draft_data.estimated_duration_days,
            "notebook_id": draft_data.notebook_id,
            "grounding_preference": "source_first",
            "key_concepts": [],
            "grounding_minimum_percent": 70,
            "model_tier": draft_data.model_tier or "cloud_free",
        }

        draft = CourseDraft(
            course_id=course_id,
            stage="brief",
            payload=payload,
            version=1,
            status="draft",
            model_tier=draft_data.model_tier or "cloud_free",
        )
        await draft.save()

        updated_draft = await CourseDraft.get(str(draft.id))
        return _draft_response(updated_draft)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Create draft failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to create draft")


@router.get("/drafts/{draft_id}", response_model=DraftResponse)
async def get_draft(draft_id: str):
    """Get a specific draft."""
    try:
        draft = await CourseDraft.get(draft_id)
        return _draft_response(draft)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Draft not found")


@router.post("/drafts/{draft_id}/advance")
async def advance_draft(draft_id: str, advance: DraftAdvance = DraftAdvance()):
    """Advance a draft to the next pipeline stage.

    Advances the stage without invoking an LLM. LLM generation for each
    stage is handled separately (background job or explicit generate call).
    """
    try:
        draft = await CourseDraft.get(draft_id)
        current_stage = draft.stage

        if current_stage not in NEXT_STAGE:
            raise HTTPException(
                status_code=400, detail=f"Invalid stage: {current_stage}"
            )

        next_stage = NEXT_STAGE[current_stage]
        if next_stage is None:
            raise HTTPException(
                status_code=400, detail="Draft is already at final stage"
            )

        draft.stage = next_stage
        draft.version = draft.version + 1
        if advance.model_tier:
            draft.payload["model_tier"] = advance.model_tier
        if advance.token_budget:
            draft.payload["token_budget"] = advance.token_budget
        await draft.save()

        updated_draft = await CourseDraft.get(str(draft.id))
        return {
            "draft": _draft_response(updated_draft),
            "next_stage": NEXT_STAGE.get(next_stage),
            "stage": updated_draft.stage,
        }
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Draft not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Advance draft failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to advance draft")


@router.post("/drafts/{draft_id}/generate")
async def generate_draft(
    draft_id: str,
    generate: DraftGenerateRequest = DraftGenerateRequest(),
):
    """Generate LLM content for a draft's pipeline stage.

    Runs the appropriate LangGraph node synchronously via the regulated
    pipeline (send_via_regulated_pipeline, requires_single_shot=True).
    Returns the updated draft with generated content and per-stage telemetry.
    """
    try:
        draft = await CourseDraft.get(draft_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Draft not found")

    stage = generate.stage or draft.stage
    if stage not in PIPELINE_STAGES:
        raise HTTPException(
            status_code=400, detail=f"Invalid stage: {stage}"
        )

    # Build CourseState from the draft payload
    state: dict = {
        "course_id": draft.course_id,
        "draft_id": str(draft.id),
        "stage": stage,
        "payload": dict(draft.payload),
        "version": draft.version,
        "status": draft.status,
        "alignment_report": draft.alignment_report,
        "model_tier": draft.model_tier,
        "token_budget": draft.payload.get("token_budget", 200000),
    }

    # Route to the appropriate generation node
    node_map = {
        "brief": generate_brief,
        "objectives": generate_objectives,
        "outline": generate_outline,
        "lessons": generate_lessons,
        "assessments": generate_assessments,
    }
    node_fn = node_map[stage]

    # Pass artifact_tier override through state payload if provided
    if generate.artifact_tier:
        state["payload"]["_artifact_tier_override"] = generate.artifact_tier

    try:
        state = await node_fn(state)  # type: ignore[arg-type]
    except Exception as e:
        logger.error(f"Generate draft stage={stage} failed: {e}")
        raise HTTPException(
            status_code=500, detail=f"Generation failed: {str(e)}"
        )

    updated_draft = await CourseDraft.get(str(draft.id))
    return {
        "draft": _draft_response(updated_draft),
        "stage": updated_draft.stage,
        "generated": True,
    }


@router.post("/drafts/{draft_id}/approve")
async def approve_draft(draft_id: str, approval: DraftApprove):
    """Approve or reject a checkpoint for a draft."""
    try:
        draft = await CourseDraft.get(draft_id)

        if approval.checkpoint not in PIPELINE_STAGES:
            raise HTTPException(
                status_code=400, detail=f"Invalid checkpoint: {approval.checkpoint}"
            )

        if draft.stage != approval.checkpoint:
            raise HTTPException(
                status_code=409,
                detail=f"Draft is at stage '{draft.stage}', not '{approval.checkpoint}'",
            )

        if approval.approved:
            # Advance to next stage
            next_stage = NEXT_STAGE.get(approval.checkpoint)
            draft.status = "approved"
            draft.stage = next_stage or "publish"
            await draft.save()

            # If publishing, run alignment audit
            if next_stage is None:
                state = {
                    "course_id": draft.course_id,
                    "draft_id": str(draft.id),
                    "stage": "publish",
                    "payload": draft.payload,
                    "version": draft.version,
                    "status": draft.status,
                    "alignment_report": draft.alignment_report,
                    "model_tier": "cloud",
                    "token_budget": 200000,
                }
                from open_notebook.graphs.course import run_alignment_audit, publish_course
                state = await run_alignment_audit(state)

                if state["alignment_report"] and not state["alignment_report"].get(
                    "passed", True
                ):
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "message": "Alignment audit failed — cannot publish",
                            "defects": state["alignment_report"].to_dict()["defects"],
                        },
                    )

                # Publish the course
                state = await publish_course(state)
                updated_draft = await CourseDraft.get(str(draft.id))
                return {
                    "message": "Course published",
                    "draft": _draft_response(updated_draft),
                    "alignment_report": state["alignment_report"],
                }
        else:
            draft.status = "abandoned"
            await draft.save()

        updated_draft = await CourseDraft.get(str(draft.id))
        return {
            "message": f"Checkpoint {approval.checkpoint} {'approved' if approval.approved else 'rejected'}",
            "draft": _draft_response(updated_draft),
        }
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Draft not found")
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Approve draft failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to approve draft")


@router.post("/drafts/{draft_id}/abandon")
async def abandon_draft(draft_id: str):
    """Soft-delete (abandon) a draft."""
    try:
        draft = await CourseDraft.get(draft_id)
        draft.status = "abandoned"
        await draft.save()
        return {"message": "Draft abandoned"}
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Draft not found")


@router.get("/{course_id}/alignment")
async def get_alignment(course_id: str):
    """Get the alignment audit report for a course's latest draft."""
    try:
        course = await Course.get(course_id)
        # Get the latest draft for this course
        drafts = await CourseDraft.get_all(order_by="created desc")
        course_drafts = [d for d in drafts if d.course_id == course_id]
        if not course_drafts:
            raise HTTPException(
                status_code=404, detail="No drafts found for this course"
            )
        latest = course_drafts[0]
        return {
            "course_id": course_id,
            "draft_id": str(latest.id),
            "stage": latest.stage,
            "alignment_report": latest.alignment_report,
        }
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


@router.post("/{course_id}/export")
async def export_course(course_id: str, export_req: ExportRequest):
    """Export a course to SCORM/PDF/HTML/Markdown."""
    try:
        course = await Course.get(course_id)
        if course.status != "published":
            raise HTTPException(
                status_code=409,
                detail=f"Course is '{course.status}', must be 'published' to export",
            )

        lessons = await course.get_lessons()
        assessments = await course.get_assessments()

        fmt = export_req.format.lower()
        if fmt == "scorm12":
            zip_bytes = build_scorm_package(course, lessons, assessments, version="1.2")
            from fastapi.responses import Response
            return Response(
                content=zip_bytes,
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{course.title}_scorm12.zip"'},
            )
        elif fmt == "scorm2004":
            zip_bytes = build_scorm_package(course, lessons, assessments, version="2004")
            from fastapi.responses import Response
            return Response(
                content=zip_bytes,
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{course.title}_scorm2004.zip"'},
            )
        elif fmt == "markdown":
            md = _course_to_markdown(course, lessons, assessments)
            from fastapi.responses import Response
            return Response(
                content=md,
                media_type="text/markdown",
                headers={"Content-Disposition": f'attachment; filename="{course.title}.md"'},
            )
        elif fmt == "html":
            html = _course_to_html(course, lessons, assessments)
            from fastapi.responses import Response
            return Response(
                content=html,
                media_type="text/html",
                headers={"Content-Disposition": f'attachment; filename="{course.title}.html"'},
            )
        else:
            raise HTTPException(
                status_code=400, detail=f"Unsupported export format: {fmt}"
            )
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Export course failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to export course")


# ── Enrollments ─────────────────────────────────────────────────────


@router.post("/{course_id}/enroll")
async def enroll(course_id: str, enroll_req: EnrollRequest):
    """Enroll a user in a course."""
    try:
        course = await Course.get(course_id)
        enrollment = CourseEnrollment(
            course_id=course_id,
            user_id=enroll_req.user_id,
            status="active",
        )
        await enrollment.save()
        return {
            "id": str(enrollment.id),
            "course_id": enrollment.course_id,
            "user_id": enrollment.user_id,
            "status": enrollment.status,
        }
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


@router.get("/{course_id}/enrollments", response_model=List[dict])
async def list_enrollments(course_id: str):
    """List enrollments for a course."""
    try:
        course = await Course.get(course_id)
        enrollments = await course.get_enrollments()
        return [
            {
                "id": str(e.id),
                "course_id": e.course_id,
                "user_id": e.user_id,
                "status": e.status,
                "current_lesson_id": e.current_lesson_id,
                "completed_lesson_ids": e.completed_lesson_ids,
                "passed_assessment_ids": e.passed_assessment_ids,
                "completion_percent": e.completion_percent,
                "started_at": str(e.started_at) if e.started_at else None,
                "completed_at": str(e.completed_at) if e.completed_at else None,
                "updated": str(e.updated) if e.updated else None,
            }
            for e in enrollments
        ]
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Course not found")


# ── Helpers ─────────────────────────────────────────────────────────


def _course_response(course: Course) -> CourseResponse:
    return CourseResponse(
        id=str(course.id),
        title=course.title,
        description=course.description,
        notebook_id=course.notebook_id,
        status=course.status,
        field=course.field,
        estimated_duration_days=course.estimated_duration_days,
        narrator_voice_id=course.narrator_voice_id,
        narrator_speed=course.narrator_speed,
        grounding_minimum_percent=course.grounding_minimum_percent,
        bloom_mix=course.bloom_mix,
        created=str(course.created) if course.created else None,
        updated=str(course.updated) if course.updated else None,
    )


def _draft_response(draft: CourseDraft) -> DraftResponse:
    return DraftResponse(
        id=str(draft.id),
        course_id=draft.course_id,
        stage=draft.stage,
        status=draft.status,
        version=draft.version,
        payload=draft.payload,
        alignment_report=draft.alignment_report,
        created=str(draft.created) if draft.created else None,
        updated=str(draft.updated) if draft.updated else None,
    )


def _course_to_markdown(
    course: Course, lessons: List[CourseLesson], assessments: List[CourseAssessment]
) -> str:
    lines = [f"# {course.title}", ""]
    if course.description:
        lines.append(course.description)
        lines.append("")
    lines.append(f"**Field:** {course.field or 'General'}")
    lines.append(f"**Status:** {course.status}")
    lines.append(f"**Grounding minimum:** {course.grounding_minimum_percent}%")
    lines.append("")
    lines.append("## Bloom Mix")
    for level, pct in course.bloom_mix.items():
        lines.append(f"- {level}: {pct}%")
    lines.append("")
    lines.append("## Lessons")
    for idx, lesson in enumerate(lessons, 1):
        lines.append(f"### {idx}. {lesson.title}")
        lines.append(f"*Module:* {lesson.module_title}")
        lines.append(f"*Type:* {lesson.block_type}")
        if lesson.ai_generated:
            lines.append("*AI-generated:* Yes")
        lines.append("")
        lines.append(lesson.content)
        lines.append("")
    lines.append("## Assessments")
    for idx, assessment in enumerate(assessments, 1):
        lines.append(f"### {idx}. {assessment.question}")
        lines.append(f"*Answer:* {assessment.answer}")
        lines.append(f"*Bloom level:* {assessment.bloom_level}")
        lines.append("")
    return "\n".join(lines)


def _course_to_html(
    course: Course, lessons: List[CourseLesson], assessments: List[CourseAssessment]
) -> str:
    lesson_html = "\n".join(
        f'<section><h2>{l.title}</h2><div>{l.content}</div></section>'
        for l in lessons
    )
    assess_html = "\n".join(
        f'<div><p><strong>Q:</strong> {a.question}</p><p><strong>A:</strong> {a.answer}</p></div>'
        for a in assessments
    )
    return f"""\
<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>{course.title}</title>
<style>body{{font-family:sans-serif;line-height:1.6;margin:2em;}}h1{{color:#2563eb;}}h2{{color:#1e40af;}}</style></head>
<body>
<h1>{course.title}</h1>
<p>{course.description or ""}</p>
<h2>Lessons</h2>{lesson_html}
<h2>Assessments</h2>{assess_html}
</body></html>"""
