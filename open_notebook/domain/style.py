"""
Hybrid local stylometric + regulated style scorer domain models (Commit 16).

StyleProfile: a target persona/rubric bound to a user, anchored by reference
(exemplar) writing samples. A deterministic baseline stylometric fingerprint
is extracted from the references at calibration time.

StyleScoreRun: the result of scoring a draft against a profile. Combines
zero-cost local stylometric deltas (draft vs baseline) with a single-shot
regulated LLM rubric pass (send_via_regulated_pipeline, requires_single_shot)
for semantic/tone evaluation, plus actionable rewrite deltas.

These are plain Pydantic models (not ObjectModel) so they do not collide with
any existing registry entries. Persistence is handled by
style_scorer_service.py via the repository layer, writing to the
``style_profile`` and ``style_score_run`` SurrealDB tables.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

VALID_RUBRIC_DIMENSIONS = {
    "tone_match",
    "vocabulary_alignment",
    "sentence_rhythm",
    "passive_voice",
    "readability",
    "punctuation_cadence",
}


class StylometricFingerprint(BaseModel):
    """Deterministic, zero-cost stylometric fingerprint of a text sample.

    All metrics are computed locally without any LLM call:
    - sentence_length_mean / std: average and spread of sentence lengths (words)
    - type_token_ratio: lexical diversity (unique words / total words)
    - flesch_kincaid_grade: approximate US grade-level readability
    - passive_voice_ratio: share of passive-voice constructions
    - punctuation_distribution: share of each punctuation mark per 100 words
    - top_ngrams: most frequent character-level 4-grams (style signature)
    """

    sentence_length_mean: float = 0.0
    sentence_length_std: float = 0.0
    type_token_ratio: float = 0.0
    flesch_kincaid_grade: float = 0.0
    passive_voice_ratio: float = 0.0
    punctuation_distribution: Dict[str, float] = Field(default_factory=dict)
    top_ngrams: List[str] = Field(default_factory=list)


class StyleProfile(BaseModel):
    """A target style bound to a user, calibrated from reference exemplars."""

    id: Optional[str] = None
    user_id: str
    name: str
    description: Optional[str] = None
    reference_texts: List[str] = Field(default_factory=list)
    baseline_fingerprint: StylometricFingerprint = Field(
        default_factory=StylometricFingerprint
    )
    rubric_dimensions: List[str] = Field(
        default_factory=lambda: [
            "tone_match",
            "vocabulary_alignment",
            "sentence_rhythm",
            "passive_voice",
            "readability",
            "punctuation_cadence",
        ]
    )
    created: Optional[datetime] = None
    updated: Optional[datetime] = None

    @field_validator("rubric_dimensions")
    @classmethod
    def _valid_dimensions(cls, v: List[str]) -> List[str]:
        invalid = [d for d in v if d not in VALID_RUBRIC_DIMENSIONS]
        if invalid:
            raise ValueError(
                f"Invalid rubric dimensions: {invalid}. Must be subset of "
                f"{sorted(VALID_RUBRIC_DIMENSIONS)}"
            )
        if not v:
            raise ValueError("rubric_dimensions must not be empty")
        return v


class StyleScoreRun(BaseModel):
    """A single draft score against a profile."""

    id: Optional[str] = None
    profile_id: str
    draft_text: str
    overall_score: float = Field(..., ge=0.0, le=100.0)
    dimension_scores: Dict[str, float] = Field(default_factory=dict)
    deterministic_metrics: StylometricFingerprint = Field(
        default_factory=StylometricFingerprint
    )
    baseline_comparison: Dict[str, float] = Field(default_factory=dict)
    rubric_evaluation: Dict[str, Any] = Field(default_factory=dict)
    rewrite_deltas: List[str] = Field(default_factory=list)
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    created: Optional[datetime] = None

    @field_validator("overall_score")
    @classmethod
    def _valid_score(cls, v: float) -> float:
        if not 0.0 <= v <= 100.0:
            raise ValueError("overall_score must be between 0 and 100")
        return v


class StyleScoreOutput(BaseModel):
    """Strict structured LLM output for the single-shot rubric pass.

    The regulated pipeline is asked to emit JSON matching this schema. If
    validation fails, one targeted repair retry is issued.
    """

    dimension_scores: Dict[str, float] = Field(
        ...,
        description="Per-dimension rubric scores, 0-100, keyed by dimension name.",
    )
    overall_score: float = Field(
        ..., ge=0.0, le=100.0, description="Weighted overall score, 0-100."
    )
    rationale: str = Field(
        ..., description="Short plain-language rationale for the scores."
    )
    rewrite_suggestions: List[str] = Field(
        default_factory=list,
        description="Actionable, concrete rewrite suggestions for the draft.",
    )


class StyleCalibrateOutput(BaseModel):
    """Structured output when calibrating / refining a profile's rubric weights."""

    suggested_dimensions: List[str] = Field(
        default_factory=list,
        description="Rubric dimensions suggested for this reference set.",
    )
    rationale: str = Field(
        ..., description="Why these dimensions fit the reference style."
    )
