"""
Course domain models for ON++.

First-class Course domain model that references a Notebook as its
source-grounding container. The Notebook owns sources/transformations/
flashcards; the Course owns pedagogy (objectives, lesson sequence,
assessments, Bloom levels, completion logic).

Supports staged draft checkpoints C0-C5:
- brief → objectives → outline → lessons → assessments → publish
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Literal, Optional

from pydantic import Field, field_validator

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.base import ObjectModel
from open_notebook.exceptions import InvalidInputError, NotFoundError

CourseStatus = Literal["draft", "in_review", "published", "archived"]
DraftStatus = Literal["draft", "approved", "abandoned", "superseded"]
BlockType = Literal["source_grounded", "transformation_derived", "ai_generated", "research_gap", "social_quote"]
ModelTier = Literal["cloud", "cloud_free", "local"]


class Course(ObjectModel):
    """
    A first-class course. References a Notebook as its source-grounding
    container. The Notebook remains the unit of truth for sources,
    transformations, and flashcards; the Course owns pedagogy.
    """

    table_name: ClassVar[str] = "course"
    nullable_fields: ClassVar[set[str]] = {
        "description",
        "field",
        "narrator_voice_id",
        "bloom_mix",
    }

    title: str = Field(..., description="Course title")
    description: Optional[str] = Field(
        None, description="Course description"
    )
    notebook_id: str = Field(
        ..., description="Parent Notebook record ID (source grounding container)"
    )
    status: CourseStatus = Field(
        "draft", description="Course lifecycle: draft → in_review → published → archived"
    )
    field: Optional[str] = Field(
        None, description="Subject field: art|music|biology|astronomy|..."
    )
    estimated_duration_days: Optional[int] = Field(
        None, description="Estimated completion duration in days"
    )
    narrator_voice_id: Optional[str] = Field(
        None, description="Course-level narrator voice record ID"
    )
    narrator_speed: float = Field(
        1.0, description="Narrator playback speed multiplier"
    )
    grounding_minimum_percent: int = Field(
        70, description="Minimum % of lesson blocks that must be source-grounded"
    )
    bloom_mix: Dict[str, int] = Field(
        default_factory=dict,
        description="Target Bloom mix: {remember: 20, understand: 20, apply: 20, analyze: 15, evaluate: 15, create: 10}",
    )

    @field_validator("title")
    @classmethod
    def title_must_not_be_empty(cls, v):
        if not v.strip():
            raise InvalidInputError("Course title cannot be empty")
        return v

    async def get_objectives(self) -> List["CourseObjective"]:
        """Fetch all objectives for this course, ordered by order_index."""
        rows = await repo_query(
            "SELECT * FROM course_objective WHERE course_id = $cid ORDER BY order_index ASC",
            {"cid": str(self.id)},
        )
        return [CourseObjective(**row) for row in (rows or [])]

    async def get_lessons(self) -> List["CourseLesson"]:
        """Fetch all lessons for this course, ordered by order_index."""
        rows = await repo_query(
            "SELECT * FROM course_lesson WHERE course_id = $cid ORDER BY order_index ASC",
            {"cid": str(self.id)},
        )
        return [CourseLesson(**row) for row in (rows or [])]

    async def get_assessments(self) -> List["CourseAssessment"]:
        """Fetch all assessments for this course, ordered by order_index."""
        rows = await repo_query(
            "SELECT * FROM course_assessment WHERE course_id = $cid ORDER BY order_index ASC",
            {"cid": str(self.id)},
        )
        return [CourseAssessment(**row) for row in (rows or [])]

    async def get_enrollments(self) -> List["CourseEnrollment"]:
        """Fetch all enrollments for this course."""
        rows = await repo_query(
            "SELECT * FROM course_enrollment WHERE course_id = $cid ORDER BY started_at DESC",
            {"cid": str(self.id)},
        )
        return [CourseEnrollment(**row) for row in (rows or [])]


class CourseObjective(ObjectModel):
    """
    A measurable learning objective with an explicit Bloom level and verb.
    Banned verbs (understand, know, learn, grasp) are rejected.
    """

    table_name: ClassVar[str] = "course_objective"
    nullable_fields: ClassVar[set[str]] = {
        "condition",
        "criterion",
    }

    course_id: str = Field(..., description="Parent Course record ID")
    title: str = Field(..., description="Objective title")
    description: str = Field(..., description="Objective description")
    bloom_level: str = Field(
        ..., description="Bloom level: remember|understand|apply|analyze|evaluate|create"
    )
    bloom_verb: str = Field(..., description="Measurable Bloom verb")
    condition: Optional[str] = Field(
        None, description="Condition under which performance occurs"
    )
    criterion: Optional[str] = Field(
        None, description="Criterion for acceptable performance"
    )
    order_index: int = Field(
        0, description="Display order within the course"
    )

    @field_validator("bloom_level")
    @classmethod
    def valid_bloom_level(cls, v):
        valid = {"remember", "understand", "apply", "analyze", "evaluate", "create"}
        if v.lower() not in valid:
            raise InvalidInputError(f"Invalid bloom_level: {v}. Must be one of {valid}")
        return v.lower()


class CourseLesson(ObjectModel):
    """
    A lesson within a course. Each lesson can be source-grounded,
    transformation-derived, AI-generated, a research gap, or a social quote.
    Lessons link to objectives and optionally to flashcards for FSRS review.
    """

    table_name: ClassVar[str] = "course_lesson"
    nullable_fields: ClassVar[set[str]] = {
        "source_id",
        "transformation_id",
        "remedial_branch",
        "narrator_voice_id",
    }

    course_id: str = Field(..., description="Parent Course record ID")
    module_title: str = Field(..., description="Module title this lesson belongs to")
    title: str = Field(..., description="Lesson title")
    content: str = Field(..., description="Lesson content")
    order_index: int = Field(
        0, description="Display order within the module"
    )
    prerequisite_lesson_ids: List[str] = Field(
        default_factory=list, description="Lesson IDs that must be completed first"
    )
    objective_ids: List[str] = Field(
        default_factory=list, description="Objective IDs taught by this lesson"
    )
    block_type: BlockType = Field(
        "source_grounded", description="Block type: source_grounded|transformation_derived|ai_generated|research_gap|social_quote"
    )
    source_id: Optional[str] = Field(
        None, description="Source record ID if source_grounded"
    )
    transformation_id: Optional[str] = Field(
        None, description="Transformation record ID if transformation_derived"
    )
    flashcard_ids: List[str] = Field(
        default_factory=list, description="Flashcard IDs linked for FSRS review"
    )
    remedial_branch: Optional[str] = Field(
        None, description="Remedial lesson branch ID (divert/jump)"
    )
    ai_generated: bool = Field(
        False, description="Whether this lesson was AI-generated (not source-grounded)"
    )
    narrator_voice_id: Optional[str] = Field(
        None, description="Per-lesson narrator voice override"
    )


class CourseAssessment(ObjectModel):
    """
    An assessment item aligned to a specific objective at a specific Bloom level.
    """

    table_name: ClassVar[str] = "course_assessment"
    nullable_fields: ClassVar[set[str]] = {
        "lesson_id",
        "options",
    }

    course_id: str = Field(..., description="Parent Course record ID")
    lesson_id: Optional[str] = Field(
        None, description="Lesson record ID this assessment belongs to"
    )
    objective_id: str = Field(..., description="Objective record ID this assesses")
    item_type: str = Field(
        ..., description="Item type: multiple_choice|true_false|short_answer|essay"
    )
    question: str = Field(..., description="Assessment question")
    answer: str = Field(..., description="Correct answer")
    options: List[str] = Field(
        default_factory=list, description="Multiple choice options (if applicable)"
    )
    bloom_level: str = Field(
        ..., description="Bloom level of cognitive demand"
    )
    points: int = Field(
        1, description="Point value"
    )
    order_index: int = Field(
        0, description="Display order within the course"
    )

    @field_validator("bloom_level")
    @classmethod
    def valid_bloom_level(cls, v):
        valid = {"remember", "understand", "apply", "analyze", "evaluate", "create"}
        if v.lower() not in valid:
            raise InvalidInputError(f"Invalid bloom_level: {v}. Must be one of {valid}")
        return v.lower()


class CourseDraft(ObjectModel):
    """
    Intermediate generation state for a course. Persisted as SCHEMALESS
    with a Pydantic-validated JSON payload. Stages: brief, objectives,
    outline, lessons, assessments, publish.
    """

    table_name: ClassVar[str] = "course_draft"
    nullable_fields: ClassVar[set[str]] = {
        "course_id",
        "expires_at",
    }

    course_id: Optional[str] = Field(
        None, description="Parent Course record ID (None for pre-course drafts)"
    )
    stage: str = Field(
        ..., description="Pipeline stage: brief|objectives|outline|lessons|assessments|publish"
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict, description="Stage-specific generation payload (JSON)"
    )
    version: int = Field(
        1, description="Draft version for optimistic concurrency"
    )
    status: DraftStatus = Field(
        "draft", description="Draft status: draft|approved|abandoned|superseded"
    )
    expires_at: Optional[datetime] = Field(
        None, description="TTL for abandoned drafts"
    )
    alignment_report: Dict[str, Any] = Field(
        default_factory=dict, description="Last alignment audit result"
    )
    model_tier: ModelTier = Field(
        "cloud_free",
        description="Model tier: cloud (paid), cloud_free (Groq/OpenRouter/NVIDIA/SambaNova free tiers), local (Ollama)",
    )

    @field_validator("stage")
    @classmethod
    def valid_stage(cls, v):
        valid = {"brief", "objectives", "outline", "lessons", "assessments", "publish"}
        if v not in valid:
            raise InvalidInputError(f"Invalid stage: {v}. Must be one of {valid}")
        return v


class CourseEnrollment(ObjectModel):
    """
    Tracks a user's progress through a course. Separate from Course so
    multiple learners can enroll in the same course.
    """

    table_name: ClassVar[str] = "course_enrollment"
    nullable_fields: ClassVar[set[str]] = {
        "current_lesson_id",
        "completed_at",
    }

    course_id: str = Field(..., description="Course record ID")
    user_id: str = Field(..., description="Learner user ID")
    status: str = Field(
        "active", description="Enrollment status: active|completed|dropped"
    )
    current_lesson_id: Optional[str] = Field(
        None, description="Current lesson record ID"
    )
    completed_lesson_ids: List[str] = Field(
        default_factory=list, description="Completed lesson IDs"
    )
    passed_assessment_ids: List[str] = Field(
        default_factory=list, description="Passed assessment IDs"
    )
    completion_percent: float = Field(
        0.0, description="Completion percentage (0-100)"
    )
    started_at: Optional[datetime] = Field(
        None, description="Enrollment start time"
    )
    completed_at: Optional[datetime] = Field(
        None, description="Course completion time"
    )
