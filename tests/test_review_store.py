"""Store wiring: grading persists FSRS state and appends a revlog row."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from open_notebook.review import store


@pytest.mark.asyncio
async def test_record_grade_saves_state_and_logs():
    card = SimpleNamespace(
        status="approved",
        stability=0.0,
        difficulty=5.0,
        reps=0,
        lapses=0,
        state="new",
        due=None,
        last_review=None,
        elapsed_days=0,
        scheduled_days=0,
        fsrs_json=None,
        save=AsyncMock(),
    )
    queries = []

    async def fake_query(q, vars=None):
        queries.append((q, vars or {}))
        return []

    async def fake_get(_id):
        return card

    with (
        patch("open_notebook.review.store.repo_query", new=fake_query),
        patch(
            "open_notebook.domain.flashcard.Flashcard.get",
            new=fake_get,
        ),
    ):
        result = await store.record_grade("flashcard:1", "good", duration_ms=4200)
    assert result["id"] == "flashcard:1"
    assert "due" in result
    assert result["state"] == "learning"
    card.save.assert_awaited_once()
    assert any("CREATE review_history" in q for q, _ in queries)
    assert any(v.get("duration_ms") == 4200 for _, v in queries)


@pytest.mark.asyncio
async def test_record_grade_compensates_on_card_save_failure():
    """If the flashcard save fails after review_history is written,
    the history entry is deleted so the failed grade is a no-op
    (no orphaned undo snapshot, no corrupted card).
    """
    card = SimpleNamespace(
        status="approved",
        stability=0.0,
        difficulty=5.0,
        reps=0,
        lapses=0,
        state="new",
        due=None,
        last_review=None,
        elapsed_days=0,
        scheduled_days=0,
        fsrs_json=None,
        save=AsyncMock(side_effect=RuntimeError("DB write failed")),
    )
    queries = []

    async def fake_query(q, vars=None):
        queries.append((q, vars or {}))
        if "CREATE review_history" in q:
            return [{"id": "review_history:test123"}]
        return []

    async def fake_get(_id):
        return card

    with (
        patch("open_notebook.review.store.repo_query", new=fake_query),
        patch(
            "open_notebook.domain.flashcard.Flashcard.get",
            new=fake_get,
        ),
    ):
        with pytest.raises(RuntimeError, match="DB write failed"):
            await store.record_grade("flashcard:1", "good", duration_ms=4200)

    # Compensating DELETE must have been issued for the history entry
    assert any(
        "DELETE FROM review_history WHERE id = $id" in q
        and vars.get("id") == "review_history:test123"
        for q, vars in queries
    ), "Expected compensating DELETE for review_history entry after card save failure"
