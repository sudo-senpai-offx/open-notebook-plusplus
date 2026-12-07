"""
StudyBlock domain model — planning container for study sessions.

A StudyBlock is a time-boxed plan ("I will study Biology for 45 minutes at
9am"). It is distinct from FocusSession, which records actual execution
telemetry. One StudyBlock can have many FocusSessions.

Status lifecycle: planned -> active -> completed | cancelled.
actual_minutes is derived from ended_at - started_at - paused_seconds when
the block is completed/cancelled; otherwise None.
"""

from datetime import datetime, timezone
from typing import ClassVar, Literal, Optional

from pydantic import Field, field_validator

from open_notebook.domain.base import ObjectModel
from open_notebook.exceptions import InvalidInputError

BlockType = Literal["study", "flashcard", "assessment", "break"]
BlockStatus = Literal["planned", "active", "completed", "cancelled"]


class StudyBlock(ObjectModel):
    """A planned study time box.

    Editorial/planning container — not the execution record. Execution
    telemetry lives in FocusSession. A StudyBlock references zero or more
    FocusSessions via the focus_session.study_block_id back-reference.
    """

    table_name: ClassVar[str] = "study_block"
    notebook_id: Optional[str] = None
    block_type: BlockType = "study"
    planned_minutes: int = Field(default=25, ge=5, le=480)
    status: BlockStatus = "planned"
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    paused_seconds: int = 0
    actual_minutes: Optional[int] = Field(
        None, description="Derived: ended_at - started_at - paused_seconds"
    )

    @field_validator("block_type")
    @classmethod
    def _validate_block_type(cls, v: str) -> str:
        allowed = {"study", "flashcard", "assessment", "break"}
        if v not in allowed:
            raise InvalidInputError(
                f"Invalid block_type '{v}'. Must be one of: {', '.join(sorted(allowed))}"
            )
        return v

    @field_validator("status")
    @classmethod
    def _validate_status_transition(cls, v: str) -> str:
        allowed = {"planned", "active", "completed", "cancelled"}
        if v not in allowed:
            raise InvalidInputError(
                f"Invalid status '{v}'. Must be one of: {', '.join(sorted(allowed))}"
            )
        return v

    def actual_minutes_computed(self) -> Optional[int]:
        """Return actual minutes elapsed, derived from timestamps.

        Returns None if the block is still planned/active (not yet ended).
        """
        if not self.started_at or not self.ended_at:
            return None
        start = (
            self.started_at
            if isinstance(self.started_at, datetime)
            else datetime.fromisoformat(str(self.started_at))
        )
        end = (
            self.ended_at
            if isinstance(self.ended_at, datetime)
            else datetime.fromisoformat(str(self.ended_at))
        )
        delta_seconds = int((end - start).total_seconds()) - self.paused_seconds
        return max(0, delta_seconds // 60)

    async def activate(self) -> "StudyBlock":
        """Transition planned -> active. Idempotent if already active."""
        if self.status not in ("planned",):
            raise InvalidInputError(
                f"Cannot activate a block in status '{self.status}'"
            )
        self.status = "active"
        self.started_at = datetime.now(timezone.utc)
        await self.save()
        return self

    async def complete(self) -> "StudyBlock":
        """Transition active -> completed, computing actual_minutes."""
        if self.status != "active":
            raise InvalidInputError(
                f"Cannot complete a block in status '{self.status}'"
            )
        self.status = "completed"
        self.ended_at = datetime.now(timezone.utc)
        self.actual_minutes = self.actual_minutes_computed()
        await self.save()
        return self

    async def cancel(self) -> "StudyBlock":
        """Transition planned|active -> cancelled."""
        if self.status in ("completed", "cancelled"):
            raise InvalidInputError(
                f"Cannot cancel a block in status '{self.status}'"
            )
        self.status = "cancelled"
        self.ended_at = datetime.now(timezone.utc)
        self.actual_minutes = self.actual_minutes_computed()
        await self.save()
        return self
