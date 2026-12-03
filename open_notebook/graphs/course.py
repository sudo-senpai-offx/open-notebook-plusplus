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
from typing import Any, Dict, List, Optional, Tuple, TypedDict

from langgraph.graph import END, START, StateGraph
from loguru import logger

from open_notebook.ai.provider_registry import registry
from open_notebook.ai.routing import (
    GLOBAL_FALLBACK_CHAIN,
    TASK_ROUTING,
    filter_candidates_by_context_fit,
    is_provider_at_limit,
    record_provider_request,
)
from open_notebook.domain.course import (
    Course,
    CourseDraft,
    CourseLesson,
    CourseObjective,
    CourseAssessment,
)
from open_notebook.course.alignment import audit_course, AlignmentReport
from open_notebook.exceptions import InvalidInputError, NotFoundError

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
) -> str:
    """Make an LLM call using the routing-layer provider for the given task.

    Returns the response text, or raises on failure.

    Computes payload_chars from the prompt and passes requires_single_shot=True
    (course transformations are single-shot structured outputs). If the
    selected provider requires chunked ingestion (multi-turn ACK protocol),
    raises RuntimeError — Option B's prompter must fulfill that before this
    path is safe to use.
    """
    model_tier = state.get("model_tier", "cloud_free")
    payload_chars = len(prompt)
    provider, model_name, chunked = await _get_provider_for_model_tier(
        model_tier, task, payload_chars=payload_chars,
        requires_single_shot=True,
    )

    if provider is None or model_name is None:
        raise RuntimeError(
            f"No available provider for tier={model_tier}, task={task}"
        )

    if chunked:
        raise RuntimeError(
            f"Provider {provider.provider_id} requires chunked ingestion for "
            f"a {payload_chars}-char single-shot task. Option B's prompter "
            f"must fulfill chunked ingestion before this path is safe."
        )

    # Proactive rate limit check
    if is_provider_at_limit(provider.provider_id, model_name):
        raise RuntimeError(
            f"Rate limit reached for {provider.provider_id}/{model_name}"
        )

    result = await provider.send_message(
        message=prompt,
        model=model_name,
        timeout=120.0,
    )

    if not result.ok:
        if result.rate_limited:
            raise RuntimeError(
                f"Provider {provider.provider_id} rate limited: {result.error}"
            )
        raise RuntimeError(
            f"Provider {provider.provider_id} error: {result.error}"
        )

    record_provider_request(provider.provider_id, model_name)
    return result.response or ""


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
        result = await _llm_call(state, "brief", prompt)
        brief_payload = {
            "course_title": topic,
            "course_description": "",
            "audience": audience,
            "prior_knowledge": prior_knowledge,
            "bloom_mix": bloom_mix or {
                "remember": 25,
                "understand": 25,
                "apply": 20,
                "analyze": 15,
                "evaluate": 10,
                "create": 5,
            },
            "estimated_duration_days": payload.get("estimated_duration_days"),
            "key_concepts": [],
            "grounding_preference": "source_first",
            "tokens_estimated": 0,
        }
        try:
            parsed = _json.loads(str(result))
            if isinstance(parsed, dict):
                brief_payload.update(parsed)
        except Exception:
            pass

        state["payload"] = brief_payload
        state["stage"] = "brief"
        state["status"] = "draft"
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
        result = await _llm_call(state, "objectives", prompt)
        try:
            objectives = _json.loads(str(result))
            if not isinstance(objectives, list):
                objectives = [objectives]
        except Exception:
            objectives = [{
                "title": f"Understand {course_title}",
                "description": f"Demonstrate understanding of {course_title}",
                "bloom_level": "understand",
                "bloom_verb": "explain",
                "condition": None,
                "criterion": None,
                "order_index": 0,
            }]

        state["payload"]["objectives"] = objectives
        state["stage"] = "objectives"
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
        result = await _llm_call(state, "outline", prompt)
        try:
            outline = _json.loads(str(result))
            if not isinstance(outline, dict):
                outline = {
                    "modules": [],
                    "estimated_total_lessons": 0,
                    "prerequisite_map": {},
                }
        except Exception:
            outline = {
                "modules": [],
                "estimated_total_lessons": 0,
                "prerequisite_map": {},
            }

        state["payload"]["outline"] = outline
        state["stage"] = "outline"
        await _save_draft(state)
    except Exception as e:
        logger.error(f"Outline generation failed: {e}")
        raise

    return state


async def generate_lessons(state: CourseState) -> CourseState:
    """C3 — Generate lesson content from the outline.

    Supports batch generation: multiple lessons are generated concurrently
    (bounded by semaphore) with per-lesson checkpointing so a failure mid-way
    doesn't lose already-completed lessons.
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
        (l.get("module_title"), l.get("title")) for l in existing_lessons
    }

    # Semaphore to bound concurrent LLM calls (prevents overwhelming providers)
    semaphore = asyncio.Semaphore(3)

    async def _generate_one(lesson_entry: dict) -> dict:
        module_title = lesson_entry["module_title"]
        lesson_info = lesson_entry["lesson_info"]
        lesson_title = lesson_info.get("title", "Untitled Lesson")
        objective_ids = lesson_info.get("objective_ids", [])

        # Skip if already completed (checkpoint resume)
        if (module_title, lesson_title) in completed_titles:
            for existing in existing_lessons:
                if existing.get("module_title") == module_title and existing.get("title") == lesson_title:
                    return existing

        async with semaphore:
            prompt = f"""Write lesson content for "{lesson_title}" in module "{module_title}".
Objectives: {objective_ids}

Include: hook, explanation, worked example, practice exercise, check-for-understanding.
Return JSON with: title, content, block_type, source_id, transformation_id, ai_generated."""

            try:
                result = await _llm_call(state, "lessons", prompt)
                try:
                    lesson_data = _json.loads(str(result))
                    if not isinstance(lesson_data, dict):
                        lesson_data = {}
                except Exception:
                    lesson_data = {}

                return {
                    "module_title": module_title,
                    "title": lesson_data.get("title", lesson_title),
                    "content": lesson_data.get("content", ""),
                    "order_index": lesson_info.get("order_index", 0),
                    "objective_ids": objective_ids,
                    "block_type": lesson_data.get(
                        "block_type", "source_grounded"
                    ),
                    "source_id": lesson_data.get("source_id"),
                    "transformation_id": lesson_data.get("transformation_id"),
                    "ai_generated": lesson_data.get("ai_generated", False),
                }
            except Exception as e:
                logger.error(f"Lesson generation failed for {lesson_title}: {e}")
                return {
                    "module_title": module_title,
                    "title": lesson_title,
                    "content": "",
                    "order_index": lesson_info.get("order_index", 0),
                    "objective_ids": objective_ids,
                    "block_type": "ai_generated",
                    "ai_generated": True,
                }

    # Generate all lessons concurrently
    lesson_coros = [_generate_one(entry) for entry in all_lessons]
    lessons = await asyncio.gather(*lesson_coros)

    # Sort by order_index to maintain module/lesson ordering
    lessons.sort(key=lambda l: l.get("order_index", 0))

    state["payload"]["lessons"] = lessons
    state["stage"] = "lessons"
    await _save_draft(state)
    return state


async def generate_assessments(state: CourseState) -> CourseState:
    """C4 — Generate assessment items aligned to objectives.

    Supports batch generation: multiple assessments are generated concurrently
    (bounded by semaphore) with per-assessment checkpointing.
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

    semaphore = asyncio.Semaphore(3)

    async def _generate_one(obj: dict) -> dict:
        oid = str(obj.get("id", ""))
        obloom = str(obj.get("bloom_level", "understand"))

        # Skip if already completed (checkpoint resume)
        if oid in completed_objectives:
            for existing in existing_assessments:
                if existing.get("objective_id") == oid:
                    return existing

        async with semaphore:
            prompt = f"""Generate an assessment item for objective: {obj.get('title')}
Bloom level: {obloom}
Description: {obj.get('description')}

Return JSON with: item_type, question, answer, options (for multiple_choice), bloom_level, points, order_index."""

            try:
                result = await _llm_call(state, "assessments", prompt)
                try:
                    item = _json.loads(str(result))
                    if not isinstance(item, dict):
                        item = {}
                except Exception:
                    item = {}

                return {
                    "objective_id": oid,
                    "lesson_id": None,
                    "item_type": item.get("item_type", "multiple_choice"),
                    "question": item.get("question", ""),
                    "answer": item.get("answer", ""),
                    "options": item.get("options", []),
                    "bloom_level": item.get("bloom_level", obloom),
                    "points": item.get("points", 1),
                    "order_index": item.get("order_index", 0),
                }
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

    # Generate all assessments concurrently
    assessment_coros = [_generate_one(obj) for obj in objectives]
    assessments = await asyncio.gather(*assessment_coros)

    # Sort by order_index
    assessments.sort(key=lambda a: a.get("order_index", 0))

    state["payload"]["assessments"] = assessments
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
        draft.alignment_report = (
            state["alignment_report"].to_dict()
            if hasattr(state["alignment_report"], "to_dict")
            else state["alignment_report"]
        )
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
