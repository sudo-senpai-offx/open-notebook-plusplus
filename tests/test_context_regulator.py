"""
Unit tests for Option B: Token-Rate & Context Budget Regulator.

Verifies:
1. 150K-char chat payload sliced into <=35K-char ACK chunks for DeepSeek Web
   (requires_single_shot=False, supports_multi_turn_ingestion=True)
2. Rolling history compaction for Google AI Mode Temporary Threads
   (session_ttl_hours expiry)
3. Single-shot 150K-char payload escalated to NVIDIA NIM
   (requires_single_shot=True, exceeds all single-turn caps except NVIDIA)
4. Small payload fits raw.md tier without escalation
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from open_notebook.ai.context_regulator import ACK_CHUNK_CHARS, ContextRegulator

# ── Test fixtures ──────────────────────────────────────────────────────────

_LARGE_SOURCE_TEXT = (
    "# Large Source Document\n\n"
    + "This is a paragraph of technical content about machine learning infrastructure. "
    * 3000
)  # ~150K chars


def _make_source_artifacts(source_id: str, text: str) -> dict:
    return {
        source_id: {
            "raw": text,
            "dense_facts": text[: len(text) // 3],  # ~33% compression
            "hierarchical_summary": text[: len(text) // 10],  # ~10%
        }
    }


# ── Tests ──────────────────────────────────────────────────────────────────

class TestACKChunking:
    """DeepSeek Web multi-turn ingestion: 150K-char payload sliced into <=35K chunks."""

    def test_deepseek_web_ack_chunks(self):
        """150K-char chat payload on DeepSeek Web (multi-turn) → ACK chunks <=35K chars each."""
        artifacts = _make_source_artifacts("src-1", _LARGE_SOURCE_TEXT)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="deepseek-web",
            system_prompt="You are a helpful assistant.",
            history_text="Previous conversation turns.",
            user_query="What are the key findings from this source?",
            active_source_ids=["src-1"],
            requires_single_shot=False,
        )

        assert budget.chunked_ingestion is True
        assert budget.provider_id == "deepseek-web"
        assert budget.ack_chunks, "Should produce ACK chunks"
        assert budget.reason, "Should have a reason string"

        # Every ACK chunk must be <= ACK_CHUNK_CHARS
        for i, chunk in enumerate(budget.ack_chunks):
            assert len(chunk) <= ACK_CHUNK_CHARS, (
                f"ACK chunk {i} is {len(chunk)} chars, exceeds {ACK_CHUNK_CHARS}"
            )

        # First chunk should start with [PART 1/M]
        assert "[PART 1/" in budget.ack_chunks[0], (
            f"First chunk should be marked PART 1, got: {budget.ack_chunks[0][:100]}"
        )

        # Last chunk should end with END OF SOURCE
        assert "END OF SOURCE" in budget.ack_chunks[-1], (
            f"Last chunk should mark END OF SOURCE, got: {budget.ack_chunks[-1][-100:]}"
        )

    def test_deepseek_web_chunk_count(self):
        """Number of ACK chunks should match ceil(payload / 35K)."""
        artifacts = _make_source_artifacts("src-1", _LARGE_SOURCE_TEXT)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="deepseek-web",
            system_prompt="Sys prompt.",
            history_text="History.",
            user_query="Query?",
            active_source_ids=["src-1"],
            requires_single_shot=False,
        )

        expected_chunks = max(1, -(-len(_LARGE_SOURCE_TEXT) // ACK_CHUNK_CHARS))
        assert len(budget.ack_chunks) == expected_chunks, (
            f"Expected {expected_chunks} chunks, got {len(budget.ack_chunks)}"
        )

    def test_deepseek_web_small_payload_no_chunking(self):
        """Small payload (<38K) on DeepSeek Web → raw tier, no chunking."""
        small_text = "Short document content. " * 100  # ~3K chars
        artifacts = _make_source_artifacts("src-1", small_text)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="deepseek-web",
            system_prompt="Sys.",
            history_text="",
            user_query="Q?",
            active_source_ids=["src-1"],
            requires_single_shot=False,
        )

        assert budget.chunked_ingestion is False
        assert budget.ack_chunks == []
        assert budget.payload_chars < 38_000


class TestNVIDIAEscalation:
    """Single-shot 150K-char payload → NVIDIA NIM (1M context)."""

    def test_single_shot_oversized_escalates_to_nvidia(self):
        """150K-char single-shot payload exceeds all caps except NVIDIA NIM."""
        artifacts = _make_source_artifacts("src-1", _LARGE_SOURCE_TEXT)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="deepseek-web",
            system_prompt="Extract structured JSON from this source.",
            history_text="",
            user_query="Extract all entities.",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        assert budget.escalated_to_nvidia is True
        assert budget.provider_id == "nvidia"
        assert budget.payload_chars > 38_000  # Exceeds DeepSeek Web cap
        assert budget.reason, "Should explain escalation"

    def test_nvidia_model_selected(self):
        """NVIDIA NIM should select a high-context model."""
        artifacts = _make_source_artifacts("src-1", _LARGE_SOURCE_TEXT)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="deepseek-web",
            system_prompt="Sys.",
            history_text="",
            user_query="Q?",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        assert budget.model_id in (
            "meta/llama-3.1-70b-instruct",
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "deepseek-ai/deepseek-v4-pro",
            "google/gemma-4-31b-it",
        )


class TestRollingHistoryCompaction:
    """Google AI Mode Temporary Threads: rolling history compaction."""

    def test_ttl_expiry_compacts_history(self):
        """When session_ttl_hours expires, history is compacted."""
        artifacts = _make_source_artifacts("src-1", _LARGE_SOURCE_TEXT[:5000])
        regulator = ContextRegulator(artifacts)

        # Last used 200 hours ago (> 168h = 7 day TTL)
        old_time = datetime.now(timezone.utc) - timedelta(hours=200)

        # History with proper turn delimiters
        history = "\n".join(
            [f"User: question {i}\nAssistant: answer {i} " * 50 for i in range(20)]
        )

        compacted, was_compacted = regulator.compact_rolling_history(
            history_text=history,
            session_ttl_hours=168,
            last_used_at=old_time,
            hierarchical_summary="Project summary: key findings and decisions.",
        )

        assert was_compacted is True
        assert "Project summary" in compacted
        # Should be significantly smaller than original (4 turns vs 20)
        assert len(compacted) < len(history) * 0.6

    def test_no_ttl_no_compaction(self):
        """Without TTL expiry and small history, no compaction."""
        artifacts = _make_source_artifacts("src-1", "Small text.")
        regulator = ContextRegulator(artifacts)

        compacted, was_compacted = regulator.compact_rolling_history(
            history_text="Short history.",
            session_ttl_hours=168,
            last_used_at=datetime.now(timezone.utc),
            hierarchical_summary=None,
        )

        assert was_compacted is False
        assert compacted == "Short history."

    def test_size_overflow_compacts(self):
        """History exceeding 30K chars gets compacted."""
        artifacts = _make_source_artifacts("src-1", "Summary text.")
        regulator = ContextRegulator(artifacts)

        # History with proper turn delimiters, exceeding 30K chars
        turns = [f"User: question {i}\nAssistant: answer {i} " * 100 for i in range(30)]
        large_history = "\n".join(turns)

        compacted, was_compacted = regulator.compact_rolling_history(
            history_text=large_history,
            session_ttl_hours=None,
            last_used_at=None,
            hierarchical_summary="Key decisions summary.",
        )

        assert was_compacted is True
        assert len(compacted) < len(large_history) * 0.6
        assert "Key decisions summary" in compacted


class TestTierSelection:
    """Artifact tier selection based on provider caps."""

    def test_google_ai_mode_raw_tier(self):
        """Google AI Mode (no char cap, token-bounded) gets raw tier."""
        artifacts = _make_source_artifacts("src-1", "Medium content. " * 100)
        regulator = ContextRegulator(artifacts)

        budget = regulator.regulate(
            provider_id="google-ai-mode",
            system_prompt="Sys.",
            history_text="",
            user_query="Q?",
            active_source_ids=["src-1"],
            requires_single_shot=False,
        )

        assert budget.chunked_ingestion is False
        assert budget.escalated_to_nvidia is False
        # Google AI Mode has max_single_turn_chars=None (token-bounded)
        from open_notebook.ai.providers import PROVIDER_METADATA
        spec = PROVIDER_METADATA["google-ai-mode"]
        assert spec.max_single_turn_chars is None

    def test_all_providers_have_envelope(self):
        """Every provider in PROVIDER_METADATA has envelope fields set."""
        from open_notebook.ai.providers import PROVIDER_METADATA
        for pid, spec in PROVIDER_METADATA.items():
            assert spec.max_session_tokens is not None, f"{pid} missing max_session_tokens"
            assert spec.reasoning_format is not None, f"{pid} missing reasoning_format"
            assert isinstance(spec.supports_multi_turn_ingestion, bool), f"{pid} missing multi-turn flag"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
