"""
Study Analytics Engine — Commit 6.

Pure Python aggregation over indexed SurrealDB queries. Avoids SurrealDB
date-grouping quirks by fetching raw rows and computing all aggregates in
Python.

Queries:
  1. Active cards:  SELECT id, front, state, due, lapses, status, notebook_id,
                    created FROM flashcard WHERE status = 'approved'
  2. Review history (last 30d): SELECT * FROM review_history
                    WHERE reviewed_at >= $start_date ORDER BY reviewed_at ASC
  3. Created cards (last 7d): count from flashcard WHERE created >= $7d_ago
  4. Reviewed cards (last 7d): count from review_history WHERE reviewed_at >= $7d_ago
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from open_notebook.database.repository import repo_query


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value: Any) -> Optional[datetime]:
    """Parse a datetime from SurrealDB (datetime or ISO string)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _normalize_card_text(front: Optional[str], cloze_text: Optional[str]) -> str:
    """Normalize card content for content-hash dedup: lowercase, collapse
    whitespace, join front + cloze_text."""
    parts: List[str] = []
    if front:
        parts.append(front)
    if cloze_text:
        parts.append(cloze_text)
    combined = " ".join(parts)
    combined = re.sub(r"\s+", " ", combined).strip().lower()
    return combined


def _content_hash(front: Optional[str], cloze_text: Optional[str]) -> str:
    """SHA256 of normalized card content for dedup."""
    normalized = _normalize_card_text(front, cloze_text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


# ═════════════════════════════════════════════════════════════════════════════
# Study Analytics
# ═════════════════════════════════════════════════════════════════════════════

async def get_flashcard_analytics(
    notebook_id: Optional[str] = None,
    leech_threshold: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute study analytics for flashcards.

    Returns:
        due_breakdown: counts for due_today, overdue, new, learning, review,
            relearning (filtered by notebook_id if provided).
        forecast_30d: list of 30 daily bucket counts of due::date for active
            cards starting today.
        true_retention_7d / true_retention_30d: rating>=2 / total reviews on
            review-state cards (None if denominator is 0).
        avg_review_duration_ms_7d / _30d: average review duration per card.
        leeches: top 10 active cards sorted by lapses DESC (lapses >= threshold).
        collectors_fallacy_ratio: cards_created_7d / cards_reviewed_7d.
    """
    # Commit 18: live fsrs_leech_threshold override from runtime settings.
    if leech_threshold is None:
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            leech_threshold = get_runtime_settings_sync().fsrs_leech_threshold
        except Exception:  # noqa: BLE001
            leech_threshold = 4

    now = _utc_now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    # ── Query 1: Active cards (single indexed query) ──
    cards_query = """
        SELECT id, front, back, cloze_text, state, due, lapses, status,
               notebook_id, created
        FROM flashcard
        WHERE status = 'approved'
    """
    params: Dict[str, Any] = {}
    if notebook_id:
        cards_query += " AND notebook_id = $notebook_id"
        params["notebook_id"] = notebook_id

    card_rows = await repo_query(cards_query, params) or []
    cards: List[Dict[str, Any]] = [dict(r) for r in card_rows]

    # ── Due breakdown ──
    due_today = 0
    overdue = 0
    new_count = 0
    learning_count = 0
    review_count = 0
    relearning_count = 0

    for card in cards:
        state = card.get("state") or "new"
        due = _parse_dt(card.get("due"))
        if due is None:
            # No due date → treat as new / due immediately
            new_count += 1
            continue
        if due <= today_start:
            # Due today or overdue
            if due < today_start:
                overdue += 1
            else:
                due_today += 1
        if state == "new":
            new_count += 1
        elif state == "learning":
            learning_count += 1
        elif state == "review":
            review_count += 1
        elif state == "relearning":
            relearning_count += 1

    due_breakdown = {
        "due_today": due_today,
        "overdue": overdue,
        "new": new_count,
        "learning": learning_count,
        "review": review_count,
        "relearning": relearning_count,
    }

    # ── 30-Day Forecast: daily bucket counts of due::date ──
    forecast_30d: List[int] = []
    for i in range(30):
        day_start = today_start + timedelta(days=i)
        day_end = day_start + timedelta(days=1)
        count = 0
        for card in cards:
            due = _parse_dt(card.get("due"))
            if due is None:
                continue
            if day_start <= due < day_end:
                count += 1
        forecast_30d.append(count)

    # ── Query 2: Review history last 30d ──
    start_30d = now - timedelta(days=30)
    start_7d = now - timedelta(days=7)

    history_query = """
        SELECT card_id, rating, state_before, review_duration_ms, reviewed_at
        FROM review_history
        WHERE reviewed_at >= $start_date
        ORDER BY reviewed_at ASC
    """
    history_params: Dict[str, Any] = {"start_date": start_30d}
    if notebook_id:
        # Scope to cards in this notebook: join via card_id
        # We'll filter in Python after fetching card IDs for this notebook
        notebook_card_ids = {c["id"] for c in cards}
        history_params["notebook_card_ids"] = list(notebook_card_ids)
        history_query += """
            AND card_id IN $notebook_card_ids
        """

    history_rows = await repo_query(history_query, history_params) or []
    history: List[Dict[str, Any]] = [dict(r) for r in history_rows]

    # ── True Retention (7d / 30d) ──
    def _compute_retention(cutoff: datetime) -> Optional[float]:
        review_reviews = 0
        successful_reviews = 0
        total_duration = 0
        duration_count = 0
        for row in history:
            reviewed_at = _parse_dt(row.get("reviewed_at"))
            if reviewed_at is None or reviewed_at < cutoff:
                continue
            state_before = row.get("state_before")
            if state_before != "review":
                continue
            review_reviews += 1
            rating = row.get("rating")
            if rating is not None and rating >= 2:
                successful_reviews += 1
            duration = row.get("review_duration_ms")
            if duration is not None:
                total_duration += duration
                duration_count += 1
        if review_reviews == 0:
            return None
        return successful_reviews / review_reviews

    def _compute_avg_duration(cutoff: datetime) -> Optional[float]:
        total = 0
        count = 0
        for row in history:
            reviewed_at = _parse_dt(row.get("reviewed_at"))
            if reviewed_at is None or reviewed_at < cutoff:
                continue
            state_before = row.get("state_before")
            if state_before != "review":
                continue
            duration = row.get("review_duration_ms")
            if duration is not None:
                total += duration
                count += 1
        if count == 0:
            return None
        return total / count

    true_retention_7d = _compute_retention(start_7d)
    true_retention_30d = _compute_retention(start_30d)
    avg_duration_7d = _compute_avg_duration(start_7d)
    avg_duration_30d = _compute_avg_duration(start_30d)

    # ── Leeches: top 10 active cards by lapses DESC (lapses >= threshold) ──
    leeches = []
    for card in cards:
        lapses = card.get("lapses") or 0
        if lapses >= leech_threshold:
            leeches.append({
                "id": str(card.get("id")),
                "front": card.get("front") or "",
                "cloze_text": card.get("cloze_text"),
                "lapses": lapses,
                "state": card.get("state"),
                "notebook_id": card.get("notebook_id"),
            })
    leeches.sort(key=lambda c: c["lapses"], reverse=True)
    leeches = leeches[:10]

    # ── Query 3 & 4: Collector's fallacy ratio ──
    # cards_created_7d
    created_7d_query = """
        SELECT count() as total FROM flashcard
        WHERE created >= $start_date
    """
    created_params: Dict[str, Any] = {"start_date": start_7d}
    if notebook_id:
        created_7d_query += " AND notebook_id = $notebook_id"
        created_params["notebook_id"] = notebook_id

    created_rows = await repo_query(created_7d_query, created_params) or []
    cards_created_7d = created_rows[0].get("total", 0) if created_rows else 0

    # cards_reviewed_7d: count of review_history rows in last 7d on review-state cards
    reviewed_7d = 0
    for row in history:
        reviewed_at = _parse_dt(row.get("reviewed_at"))
        if reviewed_at is None or reviewed_at < start_7d:
            continue
        if row.get("state_before") == "review":
            reviewed_7d += 1

    collectors_fallacy_ratio: Optional[float]
    if cards_reviewed := reviewed_7d:
        collectors_fallacy_ratio = cards_created_7d / cards_reviewed
    else:
        collectors_fallacy_ratio = None

    return {
        "due_breakdown": due_breakdown,
        "forecast_30d": forecast_30d,
        "true_retention_7d": true_retention_7d,
        "true_retention_30d": true_retention_30d,
        "avg_review_duration_ms_7d": avg_duration_7d,
        "avg_review_duration_ms_30d": avg_duration_30d,
        "leeches": leeches,
        "collectors_fallacy_ratio": collectors_fallacy_ratio,
        "cards_created_7d": cards_created_7d,
        "cards_reviewed_7d": reviewed_7d,
        "notebook_id": notebook_id,
        "generated_at": now.isoformat(),
    }
