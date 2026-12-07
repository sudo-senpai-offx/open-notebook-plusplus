"""
Unit tests for Commit 6: Study Analytics Engine & Regulated Card Generation.

Covers:
  - Analytics: due_breakdown, forecast_30d, true_retention_7d/30d, leeches,
    collector's fallacy ratio.
  - Regulated generator: dense_facts default, send_via_regulated_pipeline,
    chunk_id anchoring, notebook-scoped dedup, telemetry.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.review.analytics import get_flashcard_analytics
from open_notebook.services.flashcard_generator import (
    FlashcardGenerator,
    flashcard_generator,
    GeneratedCard,
)


# ═════════════════════════════════════════════════════════════════════════════
# Helpers
# ═════════════════════════════════════════════════════════════════════════════

def _dt(days_ago: int = 0, hours: int = 0) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days_ago, hours=hours)


def _make_card_row(
    card_id: str,
    state: str = "review",
    due_days: int = 0,
    lapses: int = 0,
    front: str = "What is X?",
    notebook_id: str = "nb-1",
) -> Dict[str, Any]:
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    due = today_start + timedelta(days=due_days)
    return {
        "id": card_id,
        "front": front,
        "back": "Answer X",
        "cloze_text": None,
        "state": state,
        "due": due,
        "lapses": lapses,
        "status": "approved",
        "notebook_id": notebook_id,
        "created": datetime.now(timezone.utc) - timedelta(days=30),
    }


def _make_history_row(
    card_id: str,
    rating: int,
    state_before: str,
    reviewed_days_ago: int = 0,
    duration_ms: int = 5000,
) -> Dict[str, Any]:
    return {
        "card_id": card_id,
        "rating": rating,
        "state_before": state_before,
        "review_duration_ms": duration_ms,
        "reviewed_at": _dt(days_ago=reviewed_days_ago),
    }


# ═════════════════════════════════════════════════════════════════════════════
# Analytics tests
# ═════════════════════════════════════════════════════════════════════════════

class TestFlashcardAnalytics:
    async def _mock_repo_query(self, rows_list: List[List[Dict[str, Any]]]):
        """Create an AsyncMock for repo_query that returns rows_list sequentially."""
        call_index = {"i": 0}

        async def fake_query(query: str, params: Dict[str, Any] = None):
            idx = call_index["i"]
            call_index["i"] += 1
            if idx < len(rows_list):
                return rows_list[idx]
            return []

        return AsyncMock(side_effect=fake_query)

    @pytest.mark.asyncio
    async def test_due_breakdown_and_forecast(self):
        """due_breakdown classifies cards correctly; forecast_30d has 30 buckets."""
        now = datetime.now(timezone.utc)

        cards = [
            _make_card_row("c1", state="review", due_days=0),       # due today
            _make_card_row("c2", state="review", due_days=-1),      # overdue
            _make_card_row("c3", state="new", due_days=5),          # new
            _make_card_row("c4", state="learning", due_days=2),     # learning
            _make_card_row("c5", state="review", due_days=15),      # review, due in 15d
            _make_card_row("c6", state="relearning", due_days=3),   # relearning
        ]

        history = [
            _make_history_row("c1", rating=3, state_before="review", reviewed_days_ago=1),
            _make_history_row("c2", rating=1, state_before="review", reviewed_days_ago=2),
            _make_history_row("c3", rating=3, state_before="new", reviewed_days_ago=1),
        ]

        mock_query = await self._mock_repo_query([cards, history, [], []])

        with patch(
            "open_notebook.review.analytics.repo_query", new=mock_query
        ):
            result = await get_flashcard_analytics(notebook_id="nb-1")

        db = result["due_breakdown"]
        assert db["due_today"] == 1, f"due_today: {db}"
        assert db["overdue"] == 1, f"overdue: {db}"
        assert db["new"] == 1, f"new: {db}"
        assert db["learning"] == 1, f"learning: {db}"
        assert db["review"] == 3, f"review: {db}"  # c1, c2, c5 all state="review"
        assert db["relearning"] == 1, f"relearning: {db}"

        forecast = result["forecast_30d"]
        assert len(forecast) == 30, f"forecast length: {len(forecast)}"
        # c2 is overdue (due -1d), c1 due today (day 0), c5 due in 15d
        assert forecast[0] >= 1  # day 0 has c1
        assert forecast[15] >= 1  # day 15 has c5

    @pytest.mark.asyncio
    async def test_true_retention_excludes_non_review_states(self):
        """true_retention only counts state_before == 'review' cards."""
        cards = [_make_card_row("c1", state="review")]

        history = [
            # review-state reviews
            _make_history_row("c1", rating=3, state_before="review", reviewed_days_ago=1),
            _make_history_row("c1", rating=1, state_before="review", reviewed_days_ago=2),
            _make_history_row("c1", rating=4, state_before="review", reviewed_days_ago=3),
            # non-review-state reviews (should be excluded)
            _make_history_row("c1", rating=3, state_before="learning", reviewed_days_ago=1),
            _make_history_row("c1", rating=4, state_before="new", reviewed_days_ago=1),
        ]

        mock_query = await self._mock_repo_query([cards, history, [], []])

        with patch(
            "open_notebook.review.analytics.repo_query", new=mock_query
        ):
            result = await get_flashcard_analytics(notebook_id="nb-1")

        # 3 review-state reviews, 2 successful (rating>=2)
        assert result["true_retention_30d"] == 2 / 3, f"retention: {result['true_retention_30d']}"
        # 7d: all 3 review-state reviews are within 7d
        assert result["true_retention_7d"] == 2 / 3, f"retention 7d: {result['true_retention_7d']}"

    @pytest.mark.asyncio
    async def test_true_retention_none_when_no_review_state(self):
        """true_retention returns None when no review-state reviews exist."""
        cards = [_make_card_row("c1", state="review")]

        history = [
            _make_history_row("c1", rating=3, state_before="learning", reviewed_days_ago=1),
        ]

        mock_query = await self._mock_repo_query([cards, history, [], []])

        with patch(
            "open_notebook.review.analytics.repo_query", new=mock_query
        ):
            result = await get_flashcard_analytics(notebook_id="nb-1")

        assert result["true_retention_30d"] is None
        assert result["true_retention_7d"] is None

    @pytest.mark.asyncio
    async def test_leeches_detector(self):
        """Leeches: top cards by lapses DESC, lapses >= threshold, max 10."""
        cards = [
            _make_card_row("c1", lapses=5, front="Leech 1"),
            _make_card_row("c2", lapses=3, front="Not a leech"),
            _make_card_row("c3", lapses=8, front="Leech 2"),
            _make_card_row("c4", lapses=4, front="Leech 3"),
            _make_card_row("c5", lapses=1, front="Not a leech"),
        ]

        mock_query = await self._mock_repo_query([cards, [], [], []])

        with patch(
            "open_notebook.review.analytics.repo_query", new=mock_query
        ):
            result = await get_flashcard_analytics(
                notebook_id="nb-1", leech_threshold=4
            )

        leeches = result["leeches"]
        assert len(leeches) == 3  # c1(5), c3(8), c4(4)
        assert leeches[0]["lapses"] == 8  # sorted DESC
        assert leeches[1]["lapses"] == 5
        assert leeches[2]["lapses"] == 4

    @pytest.mark.asyncio
    async def test_collectors_fallacy_ratio(self):
        """collectors_fallacy_ratio = cards_created_7d / cards_reviewed_7d."""
        cards = [_make_card_row("c1", state="review")]

        # 2 review-state reviews in last 7d
        history = [
            _make_history_row("c1", rating=3, state_before="review", reviewed_days_ago=1),
            _make_history_row("c1", rating=4, state_before="review", reviewed_days_ago=2),
        ]

        mock_query = await self._mock_repo_query([cards, history, [{"total": 10}], []])

        with patch(
            "open_notebook.review.analytics.repo_query", new=mock_query
        ):
            result = await get_flashcard_analytics(notebook_id="nb-1")

        assert result["cards_created_7d"] == 10
        assert result["cards_reviewed_7d"] == 2
        assert result["collectors_fallacy_ratio"] == 5.0


# ═════════════════════════════════════════════════════════════════════════════
# Regulated generator tests
# ═════════════════════════════════════════════════════════════════════════════

class TestRegulatedFlashcardGenerator:
    @pytest.fixture
    def generator(self):
        return FlashcardGenerator()

    @pytest.mark.asyncio
    async def test_dense_facts_default_uses_regulated_pipeline(self, generator):
        """150K-char source uses dense_facts.md by default via regulated pipeline."""
        # Mock source with artifacts (dense_facts is small enough)
        mock_source = MagicMock()
        mock_source.artifacts = {
            "raw": "Large document content. " * 50000,  # ~1M chars
            "dense_facts": "Key fact 1. Key fact 2. Key fact 3.",  # ~40 chars
            "hierarchical_summary": "Summary.",
        }
        mock_source.full_text = "Large document content. " * 50000

        mock_send_result = MagicMock()
        mock_send_result.ok = True
        mock_send_result.response = json.dumps([
            {"template_id": "basic", "front": "What is question one?", "back": "Answer one", "chunk_id": "c_0001", "hint": "h1", "tags": []},
            {"template_id": "basic", "front": "What is question two?", "back": "Answer two", "chunk_id": "c_0002", "hint": "h2", "tags": []},
        ])
        mock_send_result.used_provider = "google-ai-mode"
        mock_send_result.latency_ms = 1200
        mock_send_result.input_chars = 500
        mock_send_result.output_chars = 200

        with patch(
            "open_notebook.domain.notebook.Source.get",
            new=AsyncMock(return_value=mock_source),
        ), patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ), patch(
            "open_notebook.services.flashcard_generator.flashcard_generator._load_existing_hashes",
            new=AsyncMock(return_value=set()),
        ), patch(
            "open_notebook.database.repository.repo_query",
            new=AsyncMock(return_value=[]),
        ), patch(
            "open_notebook.services.flashcard_generator.Flashcard.save",
            new=AsyncMock(return_value=None),
        ):
            result = await generator.generate(
                source_text="x" * 150000,
                notebook_id="nb-1",
                source_id="src-1",
                artifact_tier="dense_facts",
                count=2,
            )

        assert result.ok is True
        assert result.count == 2
        assert result.provider_used == "google-ai-mode"
        assert result.artifact_tier_used == "dense_facts"
        assert result.latency_ms >= 0
        assert result.skipped_duplicates == 0
        assert len(result.cards) == 2
        assert result.cards[0]["front"] == "What is question one?"
        assert result.cards[0]["chunk_id"] == "c_0001"
        assert result.cards[0]["generation_source"] == "ai_regulated"
        assert result.cards[0]["template_id"] == "basic"

    @pytest.mark.asyncio
    async def test_notebook_scoped_dedup_skips_duplicates(self, generator):
        """Identical normalized cards within the same notebook are skipped."""
        mock_source = MagicMock()
        mock_source.artifacts = {
            "raw": "Source text.",
            "dense_facts": "Source text.",
            "hierarchical_summary": "Summary.",
        }
        mock_source.full_text = "Source text."

        # First card will be saved, second is a duplicate (same normalized content)
        mock_send_result = MagicMock()
        mock_send_result.ok = True
        mock_send_result.response = json.dumps([
            {"template_id": "basic", "front": "What is X exactly?", "back": "The answer is X", "chunk_id": None, "hint": "h1", "tags": []},
            {"template_id": "basic", "front": "  what is x exactly?  ", "back": "The answer is X", "chunk_id": None, "hint": "h2", "tags": []},
        ])
        mock_send_result.used_provider = "deepseek-web"
        mock_send_result.latency_ms = 800
        mock_send_result.input_chars = 300
        mock_send_result.output_chars = 150

        # Existing hashes: first card's hash already in notebook
        existing_hashes = {"abc123"}  # hash of "what is x? answer x"

        with patch(
            "open_notebook.domain.notebook.Source.get",
            new=AsyncMock(return_value=mock_source),
        ), patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ), patch(
            "open_notebook.services.flashcard_generator.flashcard_generator._load_existing_hashes",
            new=AsyncMock(return_value=existing_hashes),
        ), patch(
            "open_notebook.database.repository.repo_query",
            new=AsyncMock(return_value=[]),
        ), patch(
            "open_notebook.services.flashcard_generator.Flashcard.save",
            new=AsyncMock(return_value=None),
        ):
            result = await generator.generate(
                source_text="Source text.",
                notebook_id="nb-1",
                source_id="src-1",
                artifact_tier="dense_facts",
                count=2,
            )

        assert result.ok is True
        # Both cards pass Pydantic validation, but second is duplicate → skipped
        assert result.count == 1
        assert result.skipped_duplicates == 1
        assert result.provider_used == "deepseek-web"

    @pytest.mark.asyncio
    async def test_chunk_id_extraction_from_content(self, generator):
        """[c_xxxx] chunk anchors in card content are preserved as chunk_id."""
        mock_source = MagicMock()
        mock_source.artifacts = {
            "raw": "<!-- chunk:c_0001 -->\nFact 1.\n\n<!-- chunk:c_0002 -->\nFact 2.",
            "dense_facts": "[c_0001] Fact 1.\n[c_0002] Fact 2.",
            "hierarchical_summary": "Summary.",
        }
        mock_source.full_text = "Fact 1.\nFact 2."

        mock_send_result = MagicMock()
        mock_send_result.ok = True
        # Card content contains [c_0001] reference
        mock_send_result.response = json.dumps([
            {
                "template_id": "basic",
                "front": "What is fact 1? [c_0001]",
                "back": "Fact one details here",
                "hint": "from chunk 1",
                "tags": [],
            }
        ])
        mock_send_result.used_provider = "google-ai-mode"
        mock_send_result.latency_ms = 500
        mock_send_result.input_chars = 200
        mock_send_result.output_chars = 100

        with patch(
            "open_notebook.domain.notebook.Source.get",
            new=AsyncMock(return_value=mock_source),
        ), patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ), patch(
            "open_notebook.services.flashcard_generator.flashcard_generator._load_existing_hashes",
            new=AsyncMock(return_value=set()),
        ), patch(
            "open_notebook.database.repository.repo_query",
            new=AsyncMock(return_value=[]),
        ), patch(
            "open_notebook.services.flashcard_generator.Flashcard.save",
            new=AsyncMock(return_value=None),
        ):
            result = await generator.generate(
                source_text="Fact 1.\nFact 2.",
                notebook_id="nb-1",
                source_id="src-1",
                artifact_tier="dense_facts",
                count=1,
            )

        assert result.ok is True
        assert result.count == 1
        assert result.cards[0]["chunk_id"] == "c_0001"

    @pytest.mark.asyncio
    async def test_invalid_cards_are_filtered(self, generator):
        """Cards failing Pydantic validation are filtered out."""
        mock_source = MagicMock()
        mock_source.artifacts = {
            "raw": "Source.",
            "dense_facts": "Source.",
            "hierarchical_summary": "Summary.",
        }
        mock_source.full_text = "Source."

        mock_send_result = MagicMock()
        mock_send_result.ok = True
        # One valid, one invalid (missing required template_id)
        mock_send_result.response = json.dumps([
            {"template_id": "basic", "front": "What is the question?", "back": "The answer is here", "chunk_id": None, "hint": "h", "tags": []},
            {"front": "missing template_id", "back": "B"},  # invalid
        ])
        mock_send_result.used_provider = "deepseek-web"
        mock_send_result.latency_ms = 300
        mock_send_result.input_chars = 100
        mock_send_result.output_chars = 80

        with patch(
            "open_notebook.domain.notebook.Source.get",
            new=AsyncMock(return_value=mock_source),
        ), patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ), patch(
            "open_notebook.services.flashcard_generator.flashcard_generator._load_existing_hashes",
            new=AsyncMock(return_value=set()),
        ), patch(
            "open_notebook.database.repository.repo_query",
            new=AsyncMock(return_value=[]),
        ), patch(
            "open_notebook.services.flashcard_generator.Flashcard.save",
            new=AsyncMock(return_value=None),
        ):
            result = await generator.generate(
                source_text="Source.",
                notebook_id="nb-1",
                source_id="src-1",
                artifact_tier="dense_facts",
                count=2,
            )

        assert result.ok is True
        # Both cards saved: valid card + filtered card quarantined with needs_review=True
        assert result.count == 2
        needs_review_cards = [c for c in result.cards if c.get("needs_review")]
        assert len(needs_review_cards) == 1  # short-content card quarantined

    @pytest.mark.asyncio
    async def test_raw_text_fallback_when_no_source_id(self, generator):
        """Without source_id, falls back to raw source_text with regulated pipeline."""
        mock_send_result = MagicMock()
        mock_send_result.ok = True
        mock_send_result.response = json.dumps([
            {"template_id": "cloze", "front": "The capital of France", "back": "Paris is the capital city", "cloze_text": "The {{c1::capital}} of France is Paris.", "chunk_id": None, "hint": "geo", "tags": []},
        ])
        mock_send_result.used_provider = "duck-ai"
        mock_send_result.latency_ms = 600
        mock_send_result.input_chars = 150
        mock_send_result.output_chars = 60

        with patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ), patch(
            "open_notebook.services.flashcard_generator.flashcard_generator._load_existing_hashes",
            new=AsyncMock(return_value=set()),
        ), patch(
            "open_notebook.database.repository.repo_query",
            new=AsyncMock(return_value=[]),
        ), patch(
            "open_notebook.services.flashcard_generator.Flashcard.save",
            new=AsyncMock(return_value=None),
        ):
            result = await generator.generate(
                source_text="The capital of France is Paris.",
                notebook_id="nb-1",
                artifact_tier="raw",
                count=1,
            )

        assert result.ok is True
        assert result.count == 1
        assert result.provider_used == "duck-ai"
        assert result.artifact_tier_used == "raw"
        assert result.cards[0]["template_id"] == "cloze"
        assert result.cards[0]["cloze_text"] == "The {{c1::capital}} of France is Paris."

    @pytest.mark.asyncio
    async def test_provider_failure_returns_error(self, generator):
        """When regulated pipeline fails, returns error result."""
        mock_send_result = MagicMock()
        mock_send_result.ok = False
        mock_send_result.error = "All providers failed"
        mock_send_result.used_provider = None

        with patch(
            "open_notebook.services.flashcard_generator.send_via_regulated_pipeline",
            new=AsyncMock(return_value=mock_send_result),
        ):
            result = await generator.generate(
                source_text="Some text.",
                notebook_id="nb-1",
                artifact_tier="dense_facts",
                count=1,
            )

        assert result.ok is False
        assert result.error == "All providers failed"
        assert result.count == 0


# Test the GeneratedCard Pydantic schema directly
class TestGeneratedCardSchema:
    def test_basic_card_validation(self):
        card = GeneratedCard(
            template_id="basic",
            front="What is Python?",
            back="A programming language",
            chunk_id="c_0001",
            tags=["programming"],
        )
        assert card.template_id == "basic"
        assert card.front == "What is Python?"
        assert card.chunk_id == "c_0001"

    def test_cloze_card_validation(self):
        card = GeneratedCard(
            template_id="cloze",
            cloze_text="The {{c1::Eiffel Tower}} is in Paris.",
            hint="French landmark",
        )
        assert card.template_id == "cloze"
        assert card.cloze_text == "The {{c1::Eiffel Tower}} is in Paris."
        assert card.front is None
        assert card.back is None

    def test_invalid_template_id_rejected(self):
        with pytest.raises(Exception):
            GeneratedCard(
                template_id="invalid",  # type: ignore[arg-type]
                front="Q?",
                back="A",
            )
