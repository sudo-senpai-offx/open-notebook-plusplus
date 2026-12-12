import hashlib
from datetime import datetime, timezone
from typing import Any, ClassVar, Dict, List, Literal, Optional

from pydantic import Field
from surrealdb.data.types.record_id import RecordID

from open_notebook.domain.base import ObjectModel

CardModel = Literal["basic", "cloze"]
# Editorial lifecycle — controls visibility, curation queue, soft-deletion.
# Orthogonal to FSRS-5 memory state (state field below).
CardStatus = Literal["draft", "approved", "suspended", "tombstoned"]
# FSRS-5 memory state — governed exclusively by the scheduler.
FSRSState = Literal["new", "learning", "review", "relearning"]


def content_guid(
    model: str,
    front: Optional[str] = None,
    back: Optional[str] = None,
    cloze_text: Optional[str] = None,
) -> str:
    """GUID from card content: identical cards share an identity (dedupe by
    construction, no counter query, no race)."""
    digest = hashlib.sha256(
        "\0".join([model, front or "", back or "", cloze_text or ""]).encode("utf-8")
    )
    return digest.hexdigest()[:16]


class Flashcard(ObjectModel):
    """One reviewable unit.

    Two orthogonal axes:
      * status (editorial lifecycle): draft | approved | suspended | tombstoned
      * state (FSRS-5 memory state): new | learning | review | relearning
    """

    table_name: ClassVar[str] = "flashcard"
    source_id: Optional[str] = None
    notebook_id: Optional[str] = None
    model: CardModel = "basic"
    front: Optional[str] = None
    back: Optional[str] = None
    cloze_text: Optional[str] = None
    tags: List[str] = []
    guid: Optional[str] = None
    # Editorial lifecycle: draft | approved | suspended | tombstoned.
    # Controls visibility, curation queue, and soft-deletion.
    status: CardStatus = "draft"
    # Transient filter: suppress this card until buried_until without touching
    # status or state. Used to hide sibling cards until local midnight.
    buried_until: Optional[datetime] = None
    # FSRS-5 memory state: new | learning | review | relearning.
    # Governed exclusively by the scheduler; never set by editorial actions.
    state: FSRSState = "new"
    stability: float = 0.0
    difficulty: float = 5.0
    reps: int = 0
    lapses: int = 0
    due: Optional[datetime] = None
    last_review: Optional[datetime] = None
    elapsed_days: Optional[int] = None
    scheduled_days: Optional[int] = None
    # Provenance
    generation_source: str = "manual"
    generation_prompt_hash: Optional[str] = None
    relevance_score: float = 0.0
    # Course alignment (Batch B)
    content_hash: Optional[str] = Field(
        None, description="SHA256 content hash for dedup and change detection"
    )
    course_id: Optional[str] = Field(
        None, description="Course this card belongs to (for Bloom alignment)"
    )
    objective_id: Optional[str] = Field(
        None, description="Course objective this card maps to"
    )
    template_id: Optional[str] = Field(
        None, description="Card template used to generate this card"
    )
    needs_review: bool = Field(
        False, description="Flag for manual review needed (e.g., low-quality AI gen)"
    )
    # Lifecycle
    suspended_reason: Optional[str] = None
    deleted_at: Optional[datetime] = None
    deleted_reason: Optional[str] = Field(
        None, description="Reason for soft deletion (vault entry)"
    )
    user_difficulty: Optional[str] = None
    # Deprecated: fsrs_json kept for one-release backcompat. New code reads
    # the individual typed columns above. Will be dropped after backfill.
    fsrs_json: Optional[Dict[str, Any]] = None

    # ── FSRS-5 conversion helpers ──────────────────────────────────────

    def to_fsrs_card_dict(self) -> Dict[str, Any]:
        """Serialize this card's FSRS fields to a py-fsrs Card dict.

        Maps individual typed columns onto the fields py-fsrs expects:
        stability, difficulty, reps, lapses, state, due, last_review,
        elapsed_days, scheduled_days.
        """
        from fsrs.card import CardDict

        return {
            "stability": self.stability,
            "difficulty": self.difficulty,
            "reps": self.reps,
            "lapses": self.lapses,
            "state": self.state,
            "due": self.due.isoformat() if self.due else None,
            "last_review": self.last_review.isoformat() if self.last_review else None,
            "elapsed_days": self.elapsed_days or 0,
            "scheduled_days": self.scheduled_days or 0,
        }  # type: ignore[return-value]

    @classmethod
    def from_fsrs_card_dict(
        cls, card_dict: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Extract individual FSRS columns from a py-fsrs Card dict.

        Inverse of to_fsrs_card_dict(). Returns a dict keyed by the
        Flashcard model field names.
        """
        due_raw = card_dict.get("due")
        last_review_raw = card_dict.get("last_review")

        return {
            "stability": float(card_dict.get("stability", 0.0)),
            "difficulty": float(card_dict.get("difficulty", 5.0)),
            "reps": int(card_dict.get("reps", 0)),
            "lapses": int(card_dict.get("lapses", 0)),
            "state": str(card_dict.get("state", "new")),
            "due": due_raw,
            "last_review": last_review_raw,
            "elapsed_days": int(card_dict.get("elapsed_days", 0) or 0),
            "scheduled_days": int(card_dict.get("scheduled_days", 0) or 0),
        }

    def is_due(self, now: Optional[datetime] = None) -> bool:
        """Whether this card is due for review at `now` (default: now)."""
        if now is None:
            now = datetime.now(timezone.utc)
        if self.due is None:
            return True
        due = self.due if isinstance(self.due, datetime) else datetime.fromisoformat(str(self.due))
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        return due <= now

    def is_buried(self, now: Optional[datetime] = None) -> bool:
        """Whether this card is currently buried (suppressed until buried_until)."""
        if self.buried_until is None:
            return False
        if now is None:
            now = datetime.now(timezone.utc)
        buried = self.buried_until if isinstance(self.buried_until, datetime) else datetime.fromisoformat(str(self.buried_until))
        if buried.tzinfo is None:
            buried = buried.replace(tzinfo=timezone.utc)
        return buried > now

    # ── Save override ──
    # SurrealDB SCHEMAFULL fields notebook_id / source_id are typed as
    # record<notebook> / record<source>, so string IDs must be coerced to
    # RecordID objects before CREATE/UPDATE (same pattern as transformation
    # engine's template_id fix).
    def _prepare_save_data(self) -> Dict[str, Any]:
        data = super()._prepare_save_data()
        # notebook_id is record<notebook> in SurrealDB → coerce string to RecordID
        if self.notebook_id and ":" in self.notebook_id:
            tid = self.notebook_id
            data["notebook_id"] = RecordID(
                table_name="notebook", identifier=tid.split(":", 1)[1]
            )
        # source_id is none | string → keep as-is
        return data
