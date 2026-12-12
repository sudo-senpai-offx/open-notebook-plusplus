"""Review store — Batch B implementation.

Queries target the locked schema:

- `flashcard` individual FSRS columns: stability, difficulty, reps, lapses,
  state, due, last_review, elapsed_days, scheduled_days
- `review_history` table (migration 63): full before/after snapshot per review
  for analytics and undo

The deprecated `fsrs_json` blob and `revlog` table are no longer written.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fsrs import Card, Rating, Scheduler, State
from loguru import logger
from surrealdb import RecordID

from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.flashcard import Flashcard
from open_notebook.domain.notebook import Notebook
from open_notebook.exceptions import NotFoundError

DESIRED_RETENTION = 0.90
FSRS_NEW_CARDS_PER_DAY = 20

_RATING_MAP = {"again": 1, "hard": 2, "good": 3, "easy": 4}

# Map flashcard.string state → fsrs State enum (fsrs 6.x has Learning/Review/Relearning;
# "new" cards start in Learning with step=0).
_STATE_TO_FSRS = {
    "new": State.Learning,
    "learning": State.Learning,
    "review": State.Review,
    "relearning": State.Relearning,
}
_FSRS_TO_STATE = {v: k for k, v in _STATE_TO_FSRS.items()}


def _scheduler(desired_retention: Optional[float] = None) -> Scheduler:
    # Priority: explicit param > notebook override > runtime settings > constant.
    if desired_retention is None:
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            desired_retention = get_runtime_settings_sync().fsrs_desired_retention
        except Exception:  # noqa: BLE001
            desired_retention = DESIRED_RETENTION
    return Scheduler(desired_retention=desired_retention)


async def _get_notebook_fsrs_params(
    notebook_id: Optional[str],
) -> tuple[float, int]:
    """Resolve (desired_retention, new_cards_per_day) for a notebook.

    Resolution order:
      1. Notebook-level override (fsrs_desired_retention / fsrs_new_cards_per_day)
      2. Runtime settings (fsrs_desired_retention / fsrs_new_cards_per_day)
      3. Module constants (DESIRED_RETENTION / FSRS_NEW_CARDS_PER_DAY)

    Returns (retention, new_cards_per_day) with defaults if notebook_id is None
    or the notebook has no overrides.
    """
    if not notebook_id:
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            settings = get_runtime_settings_sync()
            return (
                settings.fsrs_desired_retention or DESIRED_RETENTION,
                settings.fsrs_new_cards_per_day or FSRS_NEW_CARDS_PER_DAY,
            )
        except Exception:  # noqa: BLE001
            return DESIRED_RETENTION, FSRS_NEW_CARDS_PER_DAY

    try:
        notebook = await Notebook.get(notebook_id)
        if notebook is None:
            raise NotFoundError(f"Notebook {notebook_id} not found")
        logger.debug(
            f"Notebook {notebook_id}: fsrs_retention={notebook.fsrs_desired_retention}, "
            f"fsrs_ncpd={notebook.fsrs_new_cards_per_day}"
        )
    except Exception:
        logger.warning(
            f"Could not load notebook {notebook_id} for FSRS params, falling back to global"
        )
        # Fall back to global if we can't load the notebook.
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            settings = get_runtime_settings_sync()
            return (
                settings.fsrs_desired_retention or DESIRED_RETENTION,
                settings.fsrs_new_cards_per_day or FSRS_NEW_CARDS_PER_DAY,
            )
        except Exception:  # noqa: BLE001
            return DESIRED_RETENTION, FSRS_NEW_CARDS_PER_DAY

    retention = (
        notebook.fsrs_desired_retention
        if notebook.fsrs_desired_retention is not None
        else None
    )
    new_cards = (
        notebook.fsrs_new_cards_per_day
        if notebook.fsrs_new_cards_per_day is not None
        else None
    )

    if retention is not None and new_cards is not None:
        return retention, new_cards

    if retention is None or new_cards is None:
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            settings = get_runtime_settings_sync()
            if retention is None:
                retention = settings.fsrs_desired_retention or DESIRED_RETENTION
            if new_cards is None:
                new_cards = settings.fsrs_new_cards_per_day or FSRS_NEW_CARDS_PER_DAY
        except Exception:  # noqa: BLE001
            if retention is None:
                retention = DESIRED_RETENTION
            if new_cards is None:
                new_cards = FSRS_NEW_CARDS_PER_DAY

    return retention, new_cards


def _card_to_fsrs(card: Flashcard) -> Card:
    """Build a py-fsrs Card from a Flashcard's individual FSRS columns.

    fsrs 6.x Card doesn't accept reps/lapses/elapsed_days/scheduled_days in
    its constructor — those are tracked separately on the Flashcard model.

    A new card (stability=0.0 or None) must have stability=None so fsrs
    handles the first-review case without ZeroDivisionError.
    """
    fsrs_card = Card()
    # fsrs 6.x requires stability=None (not 0.0) for unreviewed cards
    fsrs_card.stability = card.stability if card.stability and card.stability > 0 else None
    fsrs_card.difficulty = card.difficulty if card.difficulty and card.difficulty > 0 else 5.0
    fsrs_card.due = card.due
    fsrs_card.last_review = card.last_review
    fsrs_card.state = _STATE_TO_FSRS.get(card.state, State.Learning)
    return fsrs_card


def _fsrs_to_columns(fsrs_card: Card, flashcard: Flashcard) -> Dict[str, Any]:
    """Extract individual FSRS columns from a graded py-fsrs Card.

    reps/lapses/elapsed_days/scheduled_days are managed on the Flashcard
    model (fsrs 6.x doesn't track them on Card).
    """
    new_state = _FSRS_TO_STATE.get(fsrs_card.state, "learning")
    now = datetime.now(timezone.utc)

    # Compute elapsed_days since last review
    elapsed_days = 0
    if flashcard.last_review:
        lr = flashcard.last_review
        if isinstance(lr, str):
            lr = datetime.fromisoformat(lr)
        if lr.tzinfo is None:
            lr = lr.replace(tzinfo=timezone.utc)
        elapsed_days = max(0, (now - lr).days)

    # Compute scheduled_days until next due
    scheduled_days = 0
    if fsrs_card.due:
        due = fsrs_card.due
        if isinstance(due, str):
            due = datetime.fromisoformat(due)
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        scheduled_days = max(0, (due - now).days)

    # Manage reps and lapses manually
    new_reps = flashcard.reps + 1
    new_lapses = flashcard.lapses
    if flashcard.state == "review" and new_state == "relearning":
        # Lapsing: was in Review, now back to Relearning
        new_lapses += 1

    return {
        "stability": fsrs_card.stability,
        "difficulty": fsrs_card.difficulty,
        "reps": new_reps,
        "lapses": new_lapses,
        "state": new_state,
        "due": fsrs_card.due,
        "last_review": fsrs_card.last_review,
        "elapsed_days": elapsed_days or 0,
        "scheduled_days": scheduled_days or 0,
    }


async def list_due_cards(
    limit: int = 50,
    notebook_id: Optional[str] = None,
    new_cards_per_day: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Approved, non-suspended, non-buried cards due for review.

    Uses individual typed columns so SurrealDB can use the
    idx_flashcard_notebook_status_due index (migration 59) instead of
    deserializing JSON blobs.

    Applies the new_cards_per_day cap: cards in state='new' are limited
    to the cap; excess new cards stay 'new' and are not shown. Cards in
    learning/review/relearning states are not subject to the cap.

    Commit 18: when ``new_cards_per_day`` is not provided, reads
    ``fsrs_new_cards_per_day`` from runtime settings (default 20).
    """
    # Resolve new_cards_per_day: notebook override > runtime settings > constant
    if new_cards_per_day is None:
        _, new_cards_per_day = await _get_notebook_fsrs_params(notebook_id)
    query = """
        SELECT id, model, front, back, cloze_text, tags, guid,
               notebook_id, source_id, state, due, buried_until, suspended_reason
        FROM flashcard
        WHERE status = 'approved'
          AND (due = NONE OR due <= time::now())
          AND (buried_until = NONE OR buried_until <= time::now())
    """
    params: Dict[str, Any] = {"limit": limit}
    if notebook_id:
        query += " AND notebook_id = $notebook_id"
        params["notebook_id"] = ensure_record_id(notebook_id)
    query += " ORDER BY due ASC LIMIT $limit"

    rows = await repo_query(query, params) or []
    now = datetime.now(timezone.utc)

    due: List[Dict[str, Any]] = []
    for r in rows:
        # Double-check in Python (defense in depth against clock drift)
        due_raw = r.get("due")
        if due_raw:
            due_dt = (
                due_raw
                if isinstance(due_raw, datetime)
                else datetime.fromisoformat(str(due_raw))
            )
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
            if due_dt > now:
                continue
        buried_raw = r.get("buried_until")
        if buried_raw:
            buried_dt = (
                buried_raw
                if isinstance(buried_raw, datetime)
                else datetime.fromisoformat(str(buried_raw))
            )
            if buried_dt.tzinfo is None:
                buried_dt = buried_dt.replace(tzinfo=timezone.utc)
            if buried_dt > now:
                continue
        due.append(
            {
                "id": str(r.get("id")),
                "model": r.get("model"),
                "front": r.get("front"),
                "back": r.get("back"),
                "cloze_text": r.get("cloze_text"),
                "tags": r.get("tags") or [],
                "guid": r.get("guid"),
                "notebook_id": r.get("notebook_id"),
                "source_id": r.get("source_id"),
                "state": r.get("state"),
                "due": str(r.get("due")) if r.get("due") else None,
            }
        )

    # Apply new_cards_per_day cap: limit 'new' state cards, not learning/review/relearning
    if new_cards_per_day is not None and new_cards_per_day >= 0:
        non_new = [d for d in due if d["state"] != "new"]
        new_cards = [d for d in due if d["state"] == "new"]
        capped_new = new_cards[:new_cards_per_day]
        due = non_new + capped_new
        # Re-sort by due date after capping
        due.sort(key=lambda d: d.get("due") or "")

    return due


async def record_grade(
    card_id: str,
    rating: str,
    duration_ms: int = 0,
    session_id: Optional[str] = None,
    device_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply one FSRS-5 grade and persist the before/after snapshot.

    Steps:
      1. Load the card; reject if not 'approved' (editorial gate).
      2. Capture before-snapshot from individual columns.
      3. Convert to py-fsrs Card, grade, get new Card + log.
      4. Write new FSRS columns back to the card (eager due computation).
      5. Create a review_history row with before/after fields.
      6. Return the updated card fields + next due.

    All DB writes happen in sequence; if any step fails, earlier writes are
    not rolled back (SurrealDB 3.x lacks multi-statement transactions in the
    Python client). The review_history before/after snapshot enables undo.
    """
    from open_notebook.domain.flashcard import Flashcard

    card = await Flashcard.get(card_id)
    if card.status != "approved":
        raise ValueError("only approved cards can be graded")
    if rating not in _RATING_MAP:
        raise ValueError(
            f"unknown rating: {rating!r} (again|hard|good|easy)"
        )

    # ── Before-snapshot (for undo) ──
    before = {
        "stability": card.stability,
        "difficulty": card.difficulty,
        "reps": card.reps,
        "lapses": card.lapses,
        "state": card.state,
        "due_dt": card.due,
        "last_review_dt": card.last_review,
        "elapsed_days": card.elapsed_days or 0,
        "scheduled_days": card.scheduled_days or 0,
        "due": card.due.isoformat() if card.due else None,
        "last_review": card.last_review.isoformat() if card.last_review else None,
    }

    # ── Resolve per-notebook FSRS retention for this grade ──
    # card.notebook_id may be a str, RecordID, or absent (tests use
    # SimpleNamespace without the field). Use getattr defensively.
    nb_raw = getattr(card, "notebook_id", None)
    if nb_raw is None:
        notebook_id = None
    elif hasattr(nb_raw, "table_name"):
        notebook_id = f"{nb_raw.table_name}:{nb_raw.record_id}"
    else:
        notebook_id = str(nb_raw)
    retention, _ = await _get_notebook_fsrs_params(notebook_id)
    logger.debug(
        f"Grade card {card_id}: notebook_id={notebook_id}, retention={retention}"
    )

    # ── Grade via py-fsrs ──
    fsrs_card = _card_to_fsrs(card)
    new_card, log = _scheduler(desired_retention=retention).review_card(
        fsrs_card, Rating(_RATING_MAP[rating])
    )
    after = _fsrs_to_columns(new_card, card)

    # ── Build datetime expressions for SurrealQL ──
    # The SurrealDB Python driver serializes Python datetimes as ISO strings
    # (CBOR tag 0), but SurrealDB expects native datetime (CBOR tag 12).
    # Using <datetime>'ISO_STRING' type cast in SurrealQL avoids the driver's
    # serialization entirely.
    def _dt_expr(dt: Optional[datetime]) -> str:
        if dt is None:
            return "none"
        iso = dt.isoformat() if hasattr(dt, "isoformat") else str(dt)
        return f"<datetime>'{iso}'"

    now = datetime.now(timezone.utc)
    history_id = await repo_query(
        f"""
        CREATE review_history SET
            card_id = $card_id,
            reviewed_at = time::now(),
            rating = $rating,
            elapsed_days = $elapsed_days,
            scheduled_days = $scheduled_days,
            stability_before = $stability_before,
            stability_after = $stability_after,
            difficulty_before = $difficulty_before,
            difficulty_after = $difficulty_after,
            state_before = $state_before,
            state_after = $state_after,
            due_before = {_dt_expr(before["due_dt"])},
            due_after = {_dt_expr(after["due"])},
            reps_before = $reps_before,
            reps_after = $reps_after,
            lapses_before = $lapses_before,
            lapses_after = $lapses_after,
            last_review_before = {_dt_expr(before["last_review_dt"])},
            last_review_after = {_dt_expr(now)},
            elapsed_days_before = $elapsed_days_before,
            elapsed_days_after = $elapsed_days_after,
            scheduled_days_before = $scheduled_days_before,
            scheduled_days_after = $scheduled_days_after,
            review_duration_ms = $duration_ms,
            session_id = $session_id,
            device_id = $device_id
        """,
        {
            "card_id": RecordID.parse(card_id),
            "rating": _RATING_MAP[rating],
            "elapsed_days": before["elapsed_days"],
            "scheduled_days": before["scheduled_days"],
            "stability_before": before["stability"],
            "stability_after": after["stability"],
            "difficulty_before": before["difficulty"],
            "difficulty_after": after["difficulty"],
            "state_before": before["state"],
            "state_after": after["state"],
            "reps_before": before["reps"],
            "reps_after": after["reps"],
            "lapses_before": before["lapses"],
            "lapses_after": after["lapses"],
            "elapsed_days_before": before["elapsed_days"],
            "elapsed_days_after": after["elapsed_days"],
            "scheduled_days_before": before["scheduled_days"],
            "scheduled_days_after": after["scheduled_days"],
            "duration_ms": duration_ms,
            "session_id": session_id,
            "device_id": device_id,
        },
    )

    # ── Persist new FSRS columns to flashcard (eager due computation) ──
    try:
        card.stability = after["stability"]
        card.difficulty = after["difficulty"]
        card.reps = after["reps"]
        card.lapses = after["lapses"]
        card.state = after["state"]  # type: ignore[assignment]
        card.due = after["due"]
        card.last_review = now
        card.elapsed_days = after["elapsed_days"]
        card.scheduled_days = after["scheduled_days"]
        await card.save()
    except Exception:
        # Compensate: delete the history entry we just wrote.
        # Only attempt if we actually got a record ID back from CREATE.
        if isinstance(history_id, list) and history_id:
            await repo_query(
                "DELETE FROM review_history WHERE id = $id",
                {"id": history_id[0]["id"]},
            )
        raise

    return {
        "id": card_id,
        "due": str(after["due"]) if after["due"] else None,
        "state": after["state"],
        "stability": after["stability"],
        "difficulty": after["difficulty"],
        "reps": after["reps"],
        "lapses": after["lapses"],
    }


async def undo_grade(card_id: str) -> Dict[str, Any]:
    """Undo the most recent grade by restoring the before-snapshot.

    Finds the latest review_history row for the card, copies its
    *_before fields back onto the flashcard, and returns the restored state.
    Raises ValueError if no review history exists for the card.
    """
    rows = await repo_query(
        """
        SELECT * FROM review_history
        WHERE card_id = $card_id
        ORDER BY reviewed_at DESC
        LIMIT 1
        """,
        {"card_id": RecordID.parse(card_id)},
    )
    if not rows:
        raise ValueError(f"No review history found for card {card_id}")

    row = rows[0]
    card = await Flashcard.get(card_id)

    card.stability = row["stability_before"]
    card.difficulty = row["difficulty_before"]
    card.reps = row.get("reps_before", 0)
    card.lapses = row.get("lapses_before", 0)
    card.state = row["state_before"]  # type: ignore[assignment]
    due_raw = row.get("due_before")
    card.due = (
        datetime.fromisoformat(due_raw) if isinstance(due_raw, str) else due_raw
    )
    last_review_raw = row.get("last_review_before")
    card.last_review = (
        datetime.fromisoformat(last_review_raw)
        if last_review_raw
        else None
    )
    card.elapsed_days = row.get("elapsed_days_before")
    card.scheduled_days = row.get("scheduled_days_before")
    await card.save()

    return {
        "id": card_id,
        "due": str(card.due) if card.due else None,
        "state": card.state,
        "restored_from": str(row.get("id")),
    }


async def get_review_history(
    card_id: str, limit: int = 50
) -> List[Dict[str, Any]]:
    """Return review history rows for a card, newest first."""
    rows = await repo_query(
        """
        SELECT * FROM review_history
        WHERE card_id = $card_id
        ORDER BY reviewed_at DESC
        LIMIT $limit
        """,
        {"card_id": RecordID.parse(card_id), "limit": limit},
    )
    return [dict(r) for r in (rows or [])]
