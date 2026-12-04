"""
Regulated storytelling domain models (Commit 14).

StorySession / StoryBeat implement a controlled "spine + divert/jump +
reconvergence" narrative engine. A session is anchored to a notebook and
progresses through ordered canon_anchors (spine milestones). The player may
divert into side-branches (consuming a limited diversion budget) or jump
between unlocked spine anchors; when the budget is exhausted the engine
forces a reconvergence beat back onto the target canon anchor and resets
the budget.

These are plain Pydantic models (not ObjectModel) so they do not collide
with the existing ObjectModel registry entry ``story.Session`` (table
``story_session``, owned by ``open_notebook/domain/story.py``). Persistence
is handled by ``storytelling_engine.py`` via the repository layer, which
writes to the same ``story_session`` table (sessions are distinguished by
``notebook_id`` vs ``story_id``) and to the ``story_beat`` table.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

VALID_TONES = {"educational", "dramatic", "investigative", "sci-fi"}
VALID_STATUSES = {"active", "completed", "archived"}
VALID_BEAT_TYPES = {"spine", "divert", "reconverge", "jump"}
DEFAULT_DIVERSION_BUDGET = 3


class StorySession(BaseModel):
    """A regulated storytelling session bound to a notebook."""

    id: Optional[str] = None
    notebook_id: str
    title: str
    premise: str
    tone: str = "dramatic"
    canon_anchors: List[Dict[str, Any]] = Field(default_factory=list)
    current_anchor_index: int = 0
    active_beat_id: Optional[str] = None
    diversion_budget_max: int = DEFAULT_DIVERSION_BUDGET
    remaining_diversion_budget: int = DEFAULT_DIVERSION_BUDGET
    reconvergence_target_anchor_id: Optional[str] = None
    status: str = "active"
    created: Optional[datetime] = None
    updated: Optional[datetime] = None

    @field_validator("tone")
    @classmethod
    def _valid_tone(cls, v: str) -> str:
        if v not in VALID_TONES:
            raise ValueError(f"tone must be one of {sorted(VALID_TONES)}")
        return v

    @field_validator("status")
    @classmethod
    def _valid_status(cls, v: str) -> str:
        if v not in VALID_STATUSES:
            raise ValueError(f"status must be one of {sorted(VALID_STATUSES)}")
        return v

    @property
    def is_exhausted(self) -> bool:
        """True when the diversion budget has been spent and reconvergence
        is due on the next advance."""
        return self.remaining_diversion_budget <= 0

    def anchor_at(self, index: int) -> Optional[Dict[str, Any]]:
        if 0 <= index < len(self.canon_anchors):
            return self.canon_anchors[index]
        return None

    def current_anchor(self) -> Optional[Dict[str, Any]]:
        return self.anchor_at(self.current_anchor_index)


class StoryBeat(BaseModel):
    """A single narrative beat within a session."""

    id: Optional[str] = None
    session_id: str
    parent_beat_id: Optional[str] = None
    beat_type: str = "spine"  # "spine" | "divert" | "reconverge" | "jump"
    anchor_id: str
    branch_depth: int = 0  # 0 on spine, 1..3 on detour
    title: str
    narrative_text: str
    choices: List[Dict[str, Any]] = Field(default_factory=list)
    source_chunk_ids: List[str] = Field(default_factory=list)
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    created: Optional[datetime] = None

    @field_validator("beat_type")
    @classmethod
    def _valid_beat_type(cls, v: str) -> str:
        if v not in VALID_BEAT_TYPES:
            raise ValueError(f"beat_type must be one of {sorted(VALID_BEAT_TYPES)}")
        return v

    @field_validator("branch_depth")
    @classmethod
    def _valid_branch_depth(cls, v: int) -> int:
        if v < 0:
            raise ValueError("branch_depth must be >= 0")
        return v


class SpinePlanOutput(BaseModel):
    """Structured LLM output for spine initialization (canon anchors)."""

    anchors: List[Dict[str, Any]] = Field(
        ...,
        description="Ordered spine milestones: [{anchor_id, index, title, summary, required_facts}]",
    )
    premise_summary: str = Field(
        ..., description="One-sentence summary of the session premise."
    )


class BeatOutput(BaseModel):
    """Structured LLM output for a single generated beat."""

    title: str = Field(..., description="Beat title.")
    narrative_text: str = Field(..., description="Beat narrative prose.")
    choices: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="[{choice_id, label, intent: 'advance' | 'divert'}]",
    )
    summary: str = Field(..., description="One-sentence beat summary for rolling context.")
    required_facts: List[str] = Field(
        default_factory=list,
        description="Dense-facts citations [c_xxxx] used in this beat.",
    )
