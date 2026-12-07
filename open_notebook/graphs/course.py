"""
Course generation LangGraph pipeline for ON++.

Stages the course pipeline with five explicit approval checkpoints:
  C0 — Brief       → topic, audience, prior knowledge, Bloom mix, token budget
  C1 — Objectives  → measurable objectives, Bloom levels, terminal outcome
  C2 — Outline     → module/lesson sequence, prerequisites, dependency graph
  C3 — Lessons     → hook, explanation, worked example, practice, check-for-understanding
  C4 — Assessments → formative/summative items aligned to objectives
  C5 — Publish     → alignment audit result, export targets

Every intermediate state is persisted as a CourseDraft row (never in memory only).
A LangGraph StateGraph orchestrates stages; the checkpointer writes to course_draft.

Model routing uses TASK_ROUTING from open_notebook.ai.routing: keyed by
(model_tier, task) → [(provider, model), ...]. Falls back to
GLOBAL_FALLBACK_CHAIN if no task-specific route exists.
"""

from __future__ import annotations

import asyncio
import json as _json
import time as _time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, TypedDict

from langgraph.graph import END, START, StateGraph
from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from open_notebook.ai.provider_registry import registry
from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.ai.routing import (
    GLOBAL_FALLBACK_CHAIN,
    TASK_ROUTING,
    filter_candidates_by_context_fit,
    is_provider_at_limit,
)
from open_notebook.course.alignment import AlignmentReport, audit_course
from open_notebook.course.bloom import is_banned_verb, valid_bloom_level
from open_notebook.domain.course import (
    Course,
    CourseAssessment,
    CourseDraft,
    CourseLesson,
    CourseObjective,
)
from open_notebook.exceptions import InvalidInputError

# Pipeline stages in order
PIPELINE_STAGES = [
    "brief",
    "objectives",
    "outline",
    "lessons",
    "assessments",
    "publish",
]

# Next stage after each checkpoint
NEXT_STAGE = {
    "brief": "objectives",
    "objectives": "outline",
    "outline": "lessons",
    "lessons": "assessments",
    "assessments": "publish",
    "publish": None,
}

# Previous stage (for resume)
PREV_STAGE = {
    "objectives": "brief",
    "outline": "objectives",
    "lessons": "outline",
    "assessments": "lessons",
    "publish": "assessments",
}


class CourseState(TypedDict):
    """LangGraph state for course generation pipeline."""
    course_id: Optional[str]
    draft_id: Optional[str]
    stage: str
    payload: Dict[str, Any]
    version: int
    status: str
    alignment_report: Optional[AlignmentReport]
    model_tier: str  # "cloud" | "cloud_free" | "local"
    token_budget: int
    tokens_used: int


# ══════════════════════════════════════════════════════════════════════════════
# Pydantic output schemas for structured per-stage generation
# ══════════════════════════════════════════════════════════════════════════════


class BriefOutput(BaseModel):
    """Structured output for C0 — course brief generation."""

    course_title: str = Field(..., description="Course title")
    course_description: str = Field("", description="Course description")
    audience: str = Field("general", description="Target audience")
    prior_knowledge: str = Field("beginner", description="Learner prior knowledge")
    bloom_mix: Dict[str, int] = Field(
        default_factory=dict, description="Target Bloom mix"
    )
    estimated_duration_days: Optional[int] = Field(
        None, description="Estimated completion duration in days"
    )
    key_concepts: List[str] = Field(
        default_factory=list, description="Key concepts"
    )
    grounding_preference: str = Field(
        "source_first", description="Grounding preference"
    )


class ObjectiveItem(BaseModel):
    """A single measurable learning objective."""

    title: str = Field(..., description="Objective title")
    description: str = Field(..., description="Objective description")
    bloom_level: str = Field(..., description="Bloom level")
    bloom_verb: str = Field(..., description="Measurable Bloom verb")
    condition: Optional[str] = Field(None, description="Condition")
    criterion: Optional[str] = Field(None, description="Criterion")
    order_index: int = Field(0, description="Display order")


class ObjectivesOutput(BaseModel):
    """Structured output for C1 — measurable objectives."""

    objectives: List[ObjectiveItem] = Field(
        default_factory=list, description="List of objectives"
    )


class LessonInfo(BaseModel):
    """A lesson entry within an outline module."""

    title: str = Field(..., description="Lesson title")
    order_index: int = Field(0, description="Display order")
    objective_ids: List[str] = Field(
        default_factory=list, description="Linked objective IDs"
    )


class ModuleOutline(BaseModel):
    """A module within the course outline."""

    module_title: str = Field(..., description="Module title")
    lessons: List[LessonInfo] = Field(
        default_factory=list, description="Lessons in this module"
    )


class OutlineOutput(BaseModel):
    """Structured output for C2 — module/lesson outline."""

    modules: List[ModuleOutline] = Field(
        default_factory=list, description="List of modules"
    )
    estimated_total_lessons: int = Field(0, description="Total lesson count")
    prerequisite_map: Dict[str, List[str]] = Field(
        default_factory=dict, description="Lesson prerequisite map"
    )


class LessonOutput(BaseModel):
    """Structured output for C3 — single lesson content."""

    title: str = Field(..., description="Lesson title")
    content: str = Field(..., description="Lesson content")
    block_type: str = Field("source_grounded", description="Block type")
    source_id: Optional[str] = Field(None, description="Source record ID")
    transformation_id: Optional[str] = Field(None, description="Transformation ID")
    ai_generated: bool = Field(False, description="Whether AI-generated")


class AssessmentOutput(BaseModel):
    """Structured output for C4 — single assessment item."""

    item_type: str = Field("multiple_choice", description="Item type")
    question: str = Field(..., description="Assessment question")
    answer: str = Field(..., description="Correct answer")
    options: List[str] = Field(default_factory=list, description="MC options")
    bloom_level: str = Field(..., description="Bloom level of cognitive demand")
    points: int = Field(1, description="Point value")
    order_index: int = Field(0, description="Display order")


# ══════════════════════════════════════════════════════════════════════════════
# Helpers: markdown-fence stripping, artifact tier selection, telemetry
# ══════════════════════════════════════════════════════════════════════════════


def _strip_markdown_fences(text: str) -> str:
    """Strip ```json / ``` markdown fences from a model response."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        start = 1
        while start < len(lines) and not lines[start].strip().startswith("["):
            start += 1
        end = start
        while end < len(lines) and not lines[end].strip().startswith("```"):
            end += 1
        if end < len(lines):
            return "\n".join(lines[start:end]).strip()
    # Fallback: extract between first '[' and last ']' for arrays, or {..} for objects
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last != -1 and last > first:
        return text[first : last + 1]
    return text


@dataclass
class LLMCallResult:
    """Outcome of a regulated single-shot LLM call with telemetry."""

    parsed: Any  # Pydantic model instance or dict
    raw: str
    provider_used: Optional[str] = None
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None
    reasoning_content: Optional[str] = None


def _default_artifact_tier(stage: str) -> str:
    """Map a pipeline stage to its default artifact tier per design decision #1."""
    if stage in ("brief", "objectives", "outline"):
        return "hierarchical_summary"
    if stage in ("lessons", "assessments"):
        return "dense_facts"
    return "raw"


# Map stage -> Pydantic output schema class
STAGE_OUTPUT_SCHEMA: Dict[str, type[BaseModel]] = {
    "brief": BriefOutput,
    "objectives": ObjectivesOutput,
    "outline": OutlineOutput,
    "lessons": LessonOutput,
    "assessments": AssessmentOutput,
}


def _store_telemetry(state: CourseState, stage: str, result: LLMCallResult) -> None:
    """Store per-call telemetry under draft.payload['_telemetry'][stage]."""
    telemetry = state["payload"].setdefault("_telemetry", {})
    telemetry[stage] = {
        "provider_used": result.provider_used,
        "artifact_tier_used": result.artifact_tier_used,
        "latency_ms": result.latency_ms,
        "input_chars": result.input_chars,
        "output_chars": result.output_chars,
        "reasoning_content": result.reasoning_content,
    }


# ── Model resolution via TASK_ROUTING ───────────────────────────────────────


def _resolve_provider_model(
    model_tier: str,
    task: str,
    payload_chars: int = 0,
    requires_single_shot: bool = True,
) -> Tuple[Optional[str], Optional[str], bool]:
    """Resolve (provider, model, chunked_ingestion_required) for a tier+task
    using TASK_ROUTING with context-fit filtering.

    Falls back to GLOBAL_FALLBACK_CHAIN with each provider's default model
    if no task-specific route exists. Skips providers that are at rate limit
    or whose single-turn character cap is smaller than the payload (when
    requires_single_shot=True).

    Returns (provider_id, model_name, chunked_ingestion_required).
    chunked_ingestion_required=True means Option B's prompter must feed the
    payload via chunked ACK turns (only set when requires_single_shot=False
    and the provider supports multi-turn ingestion).
    """
    route_key = (model_tier, task)  # type: ignore[arg-type]
    task_routes = TASK_ROUTING.get(route_key, [])

    # ── Try task-specific routes first, with context-fit filtering ────────
    filtered = filter_candidates_by_context_fit(
        task_routes, payload_chars, requires_single_shot
    )
    for provider, model, _chunked in filtered:
        if not is_provider_at_limit(provider, model):
            return provider, model, _chunked

    # ── Fall back to global chain with each provider's default model ──────
    from open_notebook.ai.providers import PROVIDER_METADATA

    fallback_candidates = [
        (pid, config.default_model or "")
        for pid in GLOBAL_FALLBACK_CHAIN
        if (config := PROVIDER_METADATA.get(pid)) and config.default_model
    ]
    filtered_fallback = filter_candidates_by_context_fit(
        fallback_candidates, payload_chars, requires_single_shot
    )
    for provider_id, model, _chunked in filtered_fallback:
        if not is_provider_at_limit(provider_id, model):
            return provider_id, model, _chunked

    return None, None, False


async def _get_provider_for_model_tier(
    model_tier: str,
    task: str,
    payload_chars: int = 0,
    requires_single_shot: bool = True,
) -> tuple[Any, Optional[str], bool]:
    """Get (provider_instance, model_name, chunked_ingestion_required) for a
    tier+task via routing.

    Returns (None, None, False) if no provider is available.
    """
    provider_id, model_name, chunked = _resolve_provider_model(
        model_tier, task, payload_chars=payload_chars,
        requires_single_shot=requires_single_shot,
    )
    if not provider_id or not model_name:
        return None, None, False

    provider = registry.get(provider_id)
    if provider is None:
        logger.warning(
            f"Provider {provider_id} not registered in registry"
        )
        return None, None, False

    if not await provider.is_available():
        logger.warning(
            f"Provider {provider_id} not available (no credentials configured)"
        )
        return None, None, False

    return provider, model_name, chunked


async def _llm_call(
    state: CourseState,
    task: str,
    prompt: str,
    *,
    response_schema: Optional[type[BaseModel]] = None,
    artifact_tier: Optional[str] = None,
    source_artifacts: Optional[Dict[str, Dict[str, str]]] = None,
) -> LLMCallResult:
    """Make a single-shot LLM call via the regulated provider pipeline.

    Strips markdown fences, validates against ``response_schema`` (if given)
    with one targeted repair retry on Pydantic validation failure, and returns
    parsed output plus per-call telemetry.

    Raises RuntimeError when no provider is available or the call ultimately
    fails.
    """
    model_tier = state.get("model_tier", "cloud_free")
    notebook_id = state.get("notebook_id") or state.get("payload", {}).get(
        "notebook_id"
    )
    # Explicit parameter > state override > stage default
    effective_tier = (
        artifact_tier
        or state.get("payload", {}).get("_artifact_tier_override")
        or _default_artifact_tier(task)
    )
    payload_chars = len(prompt)
    source_artifacts = source_artifacts or {}

    start_ms = _time.monotonic()
    try:
        result = await send_via_regulated_pipeline(
            message=prompt,
            notebook_id=notebook_id,
            source_artifacts=source_artifacts,
            system_prompt="You are a precise course-generation assistant.",
            artifact_tier=effective_tier,
            chain_ids=None,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"Regulated pipeline call failed for tier={model_tier}, task={task}: {exc}"
        ) from exc

    latency_ms = int((_time.monotonic() - start_ms) * 1000)
    response_text = result.response or ""
    output_chars = len(response_text)

    if not result.ok:
        raise RuntimeError(
            f"Provider {result.used_provider or 'unknown'} error: "
            f"{result.error or 'All providers failed'}"
        )

    # Strip markdown fences before parsing.
    cleaned = _strip_markdown_fences(response_text)

    parsed: Any = None
    if response_schema is not None:
        parsed = await _validate_with_retry(
            cleaned, response_schema, state, task, original_prompt=prompt
        )
    else:
        try:
            parsed = _json.loads(cleaned) if cleaned.strip() else {}
        except Exception:
            parsed = {}

    return LLMCallResult(
        parsed=parsed,
        raw=response_text,
        provider_used=result.used_provider,
        artifact_tier_used=effective_tier,
        latency_ms=latency_ms,
        input_chars=payload_chars,
        output_chars=output_chars,
        reasoning_content=getattr(result, "reasoning_content", None),
    )


async def _validate_with_retry(
    cleaned: str,
    schema: type[BaseModel],
    state: CourseState,
    task: str,
    original_prompt: str,
) -> Any:
    """Validate ``cleaned`` against ``schema`` with one repair retry."""
    last_error: Optional[str] = None

    for attempt in range(2):
        try:
            return schema.model_validate_json(cleaned)
        except ValidationError as exc:
            last_error = str(exc)
            if attempt == 0:
                # One targeted repair retry: feed the validation error back.
                repair_prompt = (
                    f"{original_prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION:\n{cleaned}\n\n"
                    f"VALIDATION ERRORS:\n{last_error}\n\n"
                    f"Re-issue a corrected response matching the required JSON schema only."
                )
                try:
                    repair_result = await send_via_regulated_pipeline(
                        message=repair_prompt,
                        notebook_id=state.get("notebook_id"),
                        source_artifacts={},
                        system_prompt="You are a precise course-generation assistant.",
                        artifact_tier=_default_artifact_tier(task),
                        chain_ids=None,
                    )
                except Exception:  # noqa: BLE001
                    break
                if repair_result.ok and repair_result.response:
                    cleaned = _strip_markdown_fences(repair_result.response)
                    continue
                break
        except Exception:  # noqa: BLE001
            break

    raise ValueError(
        f"Failed to validate {task} output against {schema.__name__}: {last_error}"
    )


# ── Node functions ─────────────────────────────────────────────────────────


async def _load_draft(state: CourseState) -> CourseState:
    """Load the current draft from the database."""
    draft_id = state.get("draft_id")
    if not draft_id:
        raise InvalidInputError("No draft_id in state")
    draft = await CourseDraft.get(draft_id)
    state["stage"] = draft.stage
    state["payload"] = draft.payload
    state["version"] = draft.version
    state["status"] = draft.status
    state["alignment_report"] = draft.alignment_report
    state["model_tier"] = draft.model_tier
    return state


async def _save_draft(state: CourseState) -> CourseDraft:
    """Persist the current state as a CourseDraft."""
    draft = CourseDraft(
        id=state.get("draft_id"),
        course_id=state.get("course_id"),
        stage=state["stage"],
        payload=state["payload"],
        version=state.get("version", 1) + 1,
        status=state.get("status", "draft"),
        alignment_report=state.get("alignment_report") or {},
        model_tier=state.get("model_tier", "cloud_free"),
    )
    await draft.save()
    state["draft_id"] = str(draft.id)
    state["version"] = draft.version
    return draft


async def generate_brief(state: CourseState) -> CourseState:
    """C0 — Generate course brief from user input."""
    payload = state["payload"]
    topic = payload.get("topic", "")
    audience = payload.get("audience", "general")
    prior_knowledge = payload.get("prior_knowledge", "beginner")
    bloom_mix = payload.get("bloom_mix", {})
    token_budget = state.get("token_budget", 200000)

    prompt = f"""Generate a course brief for:
Topic: {topic}
Audience: {audience}
Prior knowledge: {prior_knowledge}
Target Bloom mix: {bloom_mix}
Token budget: {token_budget}

Return a JSON object with: course_title, course_description, audience, prior_knowledge,
bloom_mix, estimated_duration_days, grounding_preference, key_concepts (list of strings)."""

    try:
        result = await _llm_call(
            state,
            "brief",
            prompt,
            response_schema=BriefOutput,
        )

        brief = result.parsed
        brief_payload = {
            "course_title": brief.course_title or topic,
            "course_description": brief.course_description,
            "audience": brief.audience,
            "prior_knowledge": brief.prior_knowledge,
            "bloom_mix": brief.bloom_mix
            or {
                "remember": 25,
                "understand": 25,
                "apply": 20,
                "analyze": 15,
                "evaluate": 10,
                "create": 5,
            },
            "estimated_duration_days": brief.estimated_duration_days
            or payload.get("estimated_duration_days"),
            "key_concepts": brief.key_concepts,
            "grounding_preference": brief.grounding_preference,
            "tokens_estimated": 0,
        }
        state["payload"] = brief_payload
        state["stage"] = "brief"
        state["status"] = "draft"
        _store_telemetry(state, "brief", result)
        await _save_draft(state)
        logger.info(f"Brief generated for draft {state.get('draft_id')}")
    except Exception as e:
        logger.error(f"Brief generation failed: {e}")
        raise

    return state


async def generate_objectives(state: CourseState) -> CourseState:
    """C1 — Generate measurable objectives from the brief."""
    payload = state["payload"]
    bloom_mix = payload.get("bloom_mix", {})
    course_title = payload.get("course_title", "Untitled Course")

    prompt = f"""Generate measurable learning objectives for the course "{course_title}".
Target Bloom mix: {bloom_mix}

Return a JSON array of objectives, each with: title, description, bloom_level, bloom_verb,
condition, criterion, order_index.
Use only measurable verbs (list, name, identify, explain, describe, apply, solve, analyze,
evaluate, create, etc.). Do NOT use banned verbs: understand, know, learn, grasp."""

    try:
        result = await _llm_call(
            state,
            "objectives",
            prompt,
            response_schema=ObjectivesOutput,
        )

        objectives_obj = result.parsed
        objectives = []
        for obj in objectives_obj.objectives:
            bloom_level = str(obj.bloom_level or "understand").lower()
            bloom_verb = str(obj.bloom_verb or "explain").lower()
            # Enforce bloom.py verb validation so alignment passes deterministically.
            if not valid_bloom_level(bloom_level):
                bloom_level = "understand"
            if is_banned_verb(bloom_verb):
                bloom_verb = "explain"
                bloom_level = "understand"
            objectives.append({
                "title": obj.title,
                "description": obj.description,
                "bloom_level": bloom_level,
                "bloom_verb": bloom_verb,
                "condition": obj.condition,
                "criterion": obj.criterion,
                "order_index": obj.order_index,
            })

        state["payload"]["objectives"] = objectives
        state["stage"] = "objectives"
        _store_telemetry(state, "objectives", result)
        await _save_draft(state)
    except Exception as e:
        logger.error(f"Objectives generation failed: {e}")
        raise

    return state


async def generate_outline(state: CourseState) -> CourseState:
    """C2 — Generate module/lesson outline from objectives."""
    payload = state["payload"]
    objectives = payload.get("objectives", [])
    course_title = payload.get("course_title", "Untitled Course")

    prompt = f"""Generate a course outline for "{course_title}" based on these objectives:
{objectives}

Return a JSON object with: modules (array of {{module_title, lessons: array of {{title, order_index, objective_ids}}}}),
estimated_total_lessons, prerequisite_map."""

    try:
        result = await _llm_call(
            state,
            "outline",
            prompt,
            response_schema=OutlineOutput,
        )

        outline_obj = result.parsed
        outline = {
            "modules": [
                {
                    "module_title": m.module_title,
                    "lessons": [
                        {
                            "title": lesson.title,
                            "order_index": lesson.order_index,
                            "objective_ids": lesson.objective_ids,
                        }
                        for lesson in m.lessons
                    ],
                }
                for m in outline_obj.modules
            ],
            "estimated_total_lessons": outline_obj.estimated_total_lessons,
            "prerequisite_map": outline_obj.prerequisite_map,
        }

        state["payload"]["outline"] = outline
        state["stage"] = "outline"
        _store_telemetry(state, "outline", result)
        await _save_draft(state)
    except Exception as e:
        logger.error(f"Outline generation failed: {e}")
        raise

    return state


async def generate_lessons(state: CourseState) -> CourseState:
    """C3 — Generate lesson content from the outline.

    Generates each lesson sequentially (one regulated pipeline call per lesson)
    so every call stays small enough for free providers. Saves after each lesson
    for per-lesson checkpointing. Defaults to the dense_facts artifact tier.
    """
    payload = state["payload"]
    outline = payload.get("outline", {})
    modules = outline.get("modules", [])

    # Collect all lessons to generate
    all_lessons = []
    for module in modules:
        module_title = module.get("module_title", "Module")
        for lesson_info in module.get("lessons", []):
            all_lessons.append({
                "module_title": module_title,
                "lesson_info": lesson_info,
            })

    if not all_lessons:
        state["payload"]["lessons"] = []
        state["stage"] = "lessons"
        await _save_draft(state)
        return state

    # Checkpoint: resume from partially completed lessons
    existing_lessons = payload.get("lessons", [])
    completed_titles = {
        (lesson.get("module_title"), lesson.get("title")) for lesson in existing_lessons
    }

    lessons = list(existing_lessons)
    lesson_telemetry: List[Dict[str, Any]] = []

    for lesson_entry in all_lessons:
        module_title = lesson_entry["module_title"]
        lesson_info = lesson_entry["lesson_info"]
        lesson_title = lesson_info.get("title", "Untitled Lesson")
        objective_ids = lesson_info.get("objective_ids", [])

        # Skip if already completed (checkpoint resume)
        if (module_title, lesson_title) in completed_titles:
            continue

        prompt = f"""Write lesson content for "{lesson_title}" in module "{module_title}".
Objectives: {objective_ids}

Include: hook, explanation, worked example, practice exercise, check-for-understanding.
Return JSON with: title, content, block_type, source_id, transformation_id, ai_generated."""

        try:
            result = await _llm_call(
                state,
                "lessons",
                prompt,
                response_schema=LessonOutput,
                artifact_tier="dense_facts",
            )

            lesson = result.parsed
            lesson_dict = {
                "module_title": module_title,
                "title": lesson.title or lesson_title,
                "content": lesson.content,
                "order_index": lesson_info.get("order_index", 0),
                "objective_ids": objective_ids,
                "block_type": lesson.block_type or "source_grounded",
                "source_id": lesson.source_id,
                "transformation_id": lesson.transformation_id,
                "ai_generated": lesson.ai_generated,
            }
            lessons.append(lesson_dict)
            lesson_telemetry.append({
                "lesson_title": lesson_title,
                "module_title": module_title,
                "provider_used": result.provider_used,
                "artifact_tier_used": result.artifact_tier_used,
                "latency_ms": result.latency_ms,
                "input_chars": result.input_chars,
                "output_chars": result.output_chars,
            })

            # Per-lesson checkpoint save
            state["payload"]["lessons"] = lessons
            state["stage"] = "lessons"
            await _save_draft(state)

        except Exception as e:
            logger.error(f"Lesson generation failed for {lesson_title}: {e}")
            # Record a placeholder so ordering is preserved
            lessons.append({
                "module_title": module_title,
                "title": lesson_title,
                "content": "",
                "order_index": lesson_info.get("order_index", 0),
                "objective_ids": objective_ids,
                "block_type": "ai_generated",
                "ai_generated": True,
            })
            state["payload"]["lessons"] = lessons
            state["stage"] = "lessons"
            await _save_draft(state)

    # Sort by order_index to maintain module/lesson ordering
    lessons.sort(key=lambda lesson: lesson.get("order_index", 0))

    state["payload"]["lessons"] = lessons
    state["payload"].setdefault("_telemetry", {})["lessons"] = lesson_telemetry
    state["stage"] = "lessons"
    await _save_draft(state)
    return state


async def generate_assessments(state: CourseState) -> CourseState:
    """C4 — Generate assessment items aligned to objectives.

    Generates each assessment against the corresponding lesson content (dense_facts
    tier) so every question strictly tests taught material. Uses Pydantic validation
    with bloom.py enforcement so alignment passes deterministically before publish.
    """
    payload = state["payload"]
    objectives = payload.get("objectives", [])
    lessons = payload.get("lessons", [])

    if not objectives:
        state["payload"]["assessments"] = []
        state["stage"] = "assessments"
        await _save_draft(state)
        return state

    # Checkpoint: resume from partially completed assessments
    existing_assessments = payload.get("assessments", [])
    completed_objectives = {
        a.get("objective_id") for a in existing_assessments if a.get("objective_id")
    }

    assessments = list(existing_assessments)
    assessment_telemetry: List[Dict[str, Any]] = []

    # Build a lesson-content index for grounding each assessment.
    lesson_text_by_id: Dict[str, str] = {}
    for lesson in lessons:
        lid = str(lesson.get("id", ""))
        if lid:
            lesson_text_by_id[lid] = lesson.get("content", "")

    async def _generate_one(obj: dict) -> dict:
        oid = str(obj.get("id", ""))
        obloom = str(obj.get("bloom_level", "understand")).lower()

        # Skip if already completed (checkpoint resume)
        if oid in completed_objectives:
            for existing in existing_assessments:
                if existing.get("objective_id") == oid:
                    return existing

        # Ground against taught lesson content (C4: test taught material only).
        related_lesson_text = ""
        for lesson in lessons:
            if oid in (lesson.get("objective_ids") or []):
                related_lesson_text = lesson.get("content", "")
                break

        prompt = f"""Generate an assessment item for objective: {obj.get('title')}
Bloom level: {obloom}
Description: {obj.get('description')}
Taught lesson content: {related_lesson_text[:2000]}

Return JSON with: item_type, question, answer, options (for multiple_choice), bloom_level, points, order_index."""

        try:
            result = await _llm_call(
                state,
                "assessments",
                prompt,
                response_schema=AssessmentOutput,
                artifact_tier="dense_facts",
            )

            item = result.parsed
            assessment = {
                "objective_id": oid,
                "lesson_id": None,
                "item_type": item.item_type or "multiple_choice",
                "question": item.question,
                "answer": item.answer,
                "options": item.options or [],
                "bloom_level": str(item.bloom_level or obloom).lower(),
                "points": item.points or 1,
                "order_index": item.order_index or 0,
            }
            # Enforce bloom.py validation.
            if not valid_bloom_level(assessment["bloom_level"]):
                assessment["bloom_level"] = obloom
            assessment_telemetry.append({
                "objective_id": oid,
                "objective_title": obj.get("title", ""),
                "provider_used": result.provider_used,
                "artifact_tier_used": result.artifact_tier_used,
                "latency_ms": result.latency_ms,
                "input_chars": result.input_chars,
                "output_chars": result.output_chars,
            })
            return assessment
        except Exception as e:
            logger.error(f"Assessment generation failed for {oid}: {e}")
            return {
                "objective_id": oid,
                "lesson_id": None,
                "item_type": "multiple_choice",
                "question": "",
                "answer": "",
                "options": [],
                "bloom_level": obloom,
                "points": 1,
                "order_index": 0,
            }

    # Generate all assessments concurrently (small, per-objective calls)
    assessment_coros = [_generate_one(obj) for obj in objectives if str(obj.get("id", "")) not in completed_objectives]
    new_assessments = await asyncio.gather(*assessment_coros)
    assessments.extend(new_assessments)

    # Sort by order_index
    assessments.sort(key=lambda a: a.get("order_index", 0))

    state["payload"]["assessments"] = assessments
    state["payload"].setdefault("_telemetry", {})["assessments"] = assessment_telemetry
    state["stage"] = "assessments"
    await _save_draft(state)
    return state


async def run_alignment_audit(state: CourseState) -> CourseState:
    """C5 — Run deterministic alignment audit before publish."""
    payload = state["payload"]
    objectives = payload.get("objectives", [])
    lessons = payload.get("lessons", [])
    assessments = payload.get("assessments", [])
    bloom_mix = payload.get("bloom_mix", {})
    grounding_min = payload.get("grounding_minimum_percent", 70)

    report = audit_course(
        course_id=state.get("course_id") or "",
        objectives=objectives,
        lessons=lessons,
        assessments=assessments,
        bloom_mix=bloom_mix,
        grounding_minimum_percent=grounding_min,
    )

    state["alignment_report"] = report.to_dict()
    state["payload"]["alignment_report"] = report.to_dict()
    state["stage"] = "publish"
    await _save_draft(state)

    if not report.passed:
        logger.warning(
            f"Alignment audit failed for draft {state.get('draft_id')}: "
            f"{report.error_count} errors, {report.warning_count} warnings"
        )

    return state


async def publish_course(state: CourseState) -> CourseState:
    """Promote an approved draft to a published Course."""
    payload = state["payload"]
    course_id = state.get("course_id")

    if not course_id:
        # Create a new course from the draft
        course = Course(
            title=payload.get("course_title", "Untitled Course"),
            description=payload.get("course_description", ""),
            notebook_id=payload.get("notebook_id", ""),
            status="published",
            field=payload.get("field"),
            estimated_duration_days=payload.get("estimated_duration_days"),
            bloom_mix=payload.get("bloom_mix", {}),
            grounding_minimum_percent=payload.get("grounding_minimum_percent", 70),
        )
        await course.save()
        course_id = str(course.id)
        state["course_id"] = course_id

        # Create objectives
        for obj in payload.get("objectives", []):
            objective = CourseObjective(
                course_id=course_id,
                title=obj.get("title", ""),
                description=obj.get("description", ""),
                bloom_level=obj.get("bloom_level", "understand"),
                bloom_verb=obj.get("bloom_verb", "explain"),
                condition=obj.get("condition"),
                criterion=obj.get("criterion"),
                order_index=obj.get("order_index", 0),
            )
            await objective.save()

        # Create lessons
        for lesson in payload.get("lessons", []):
            course_lesson = CourseLesson(
                course_id=course_id,
                module_title=lesson.get("module_title", ""),
                title=lesson.get("title", ""),
                content=lesson.get("content", ""),
                order_index=lesson.get("order_index", 0),
                objective_ids=lesson.get("objective_ids", []),
                block_type=lesson.get("block_type", "source_grounded"),
                source_id=lesson.get("source_id"),
                transformation_id=lesson.get("transformation_id"),
                flashcard_ids=lesson.get("flashcard_ids", []),
                remedial_branch=lesson.get("remedial_branch"),
                ai_generated=lesson.get("ai_generated", False),
                narrator_voice_id=lesson.get("narrator_voice_id"),
            )
            await course_lesson.save()

        # Create assessments
        for assessment in payload.get("assessments", []):
            course_assessment = CourseAssessment(
                course_id=course_id,
                lesson_id=assessment.get("lesson_id"),
                objective_id=assessment.get("objective_id", ""),
                item_type=assessment.get("item_type", "multiple_choice"),
                question=assessment.get("question", ""),
                answer=assessment.get("answer", ""),
                options=assessment.get("options", []),
                bloom_level=assessment.get("bloom_level", "understand"),
                points=assessment.get("points", 1),
                order_index=assessment.get("order_index", 0),
            )
            await course_assessment.save()

        # Mark draft as superseded (course now exists as published)
        draft = await CourseDraft.get(state["draft_id"])
        draft.status = "superseded"
        # alignment_report is already a dict (set by run_alignment_audit via
        # report.to_dict()); store it directly without defensive to_dict().
        draft.alignment_report = state.get("alignment_report") or {}
        await draft.save()

    else:
        # Update existing course
        course = await Course.get(course_id)
        course.status = "published"
        await course.save()

    state["status"] = "superseded"
    logger.info(f"Course {course_id} published from draft {state.get('draft_id')}")
    return state


# ── Graph construction ─────────────────────────────────────────────────────


def build_course_graph() -> StateGraph:
    """Build the LangGraph StateGraph for course generation."""
    graph = StateGraph(CourseState)

    graph.add_node("load_draft", _load_draft)
    graph.add_node("generate_brief", generate_brief)
    graph.add_node("generate_objectives", generate_objectives)
    graph.add_node("generate_outline", generate_outline)
    graph.add_node("generate_lessons", generate_lessons)
    graph.add_node("generate_assessments", generate_assessments)
    graph.add_node("run_alignment_audit", run_alignment_audit)
    graph.add_node("publish_course", publish_course)

    graph.add_edge(START, "load_draft")

    # Conditional routing based on stage
    def route_by_stage(state: CourseState) -> str:
        stage = state.get("stage", "brief")
        if stage == "brief":
            return "generate_brief"
        elif stage == "objectives":
            return "generate_objectives"
        elif stage == "outline":
            return "generate_outline"
        elif stage == "lessons":
            return "generate_lessons"
        elif stage == "assessments":
            return "generate_assessments"
        elif stage == "publish":
            return "run_alignment_audit"
        else:
            return END

    graph.add_conditional_edges("load_draft", route_by_stage)
    graph.add_edge("generate_brief", END)
    graph.add_edge("generate_objectives", END)
    graph.add_edge("generate_outline", END)
    graph.add_edge("generate_lessons", END)
    graph.add_edge("generate_assessments", END)
    graph.add_edge("run_alignment_audit", END)
    graph.add_edge("publish_course", END)

    return graph


# Module-level graph instance (checkpointer configured at runtime)
course_graph = build_course_graph()
