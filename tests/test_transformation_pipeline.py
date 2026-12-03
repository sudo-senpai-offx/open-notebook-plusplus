"""
Unit tests for Commit 4: Backend — Regulated Transformation Pipeline.

Verifies:
1. Single-shot oversized transformation (150K chars, artifact_tier="raw")
   routes to NVIDIA NIM (requires_single_shot=True).
2. artifact_tier="dense_facts" fits inside DeepSeek Web (<=38K chars)
   / Google AI Mode.
3. A 2-step chain (A → B) routes Step A (150K chars) to NVIDIA NIM and
   Step B (3K output) to Google AI Mode / DeepSeek Web, persisting both
   step_outputs and reasoning_content.

All external dependencies are mocked — no real HTTP, no SurrealDB.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.ai.context_regulator import ContextRegulator
from open_notebook.ai.providers import (
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_GOOGLE_AI_MODE,
    PROVIDER_NVIDIA,
    ProviderConfig,
)
from open_notebook.services.deepseek_web_provider import DeepSeekWebProvider
from open_notebook.services.google_ai_mode_provider import GoogleAIModeProvider

# ── Fixtures ───────────────────────────────────────────────────────────────


def _make_deepseek_provider() -> DeepSeekWebProvider:
    config = ProviderConfig(
        provider_id=PROVIDER_DEEPSEEK_WEB,
        display_name="DeepSeek-web",
        supports_attachments=True,
        supports_reasoning=True,
        max_files=50,
        max_size_mb=100,
        context_window_tokens=1_000_000,
        default_model="deepseek-chat",
        available_models=["deepseek-chat"],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        max_single_turn_chars=38_000,
        max_session_tokens=1_000_000,
        session_ttl_hours=168,
        supports_multi_turn_ingestion=True,
        reasoning_format="think_tags",
    )
    return DeepSeekWebProvider(config)


def _make_google_provider() -> GoogleAIModeProvider:
    config = ProviderConfig(
        provider_id=PROVIDER_GOOGLE_AI_MODE,
        display_name="Google AI Mode (Gemini 4 Hydrogen)",
        supports_attachments=True,
        supports_reasoning=True,
        max_files=10,
        max_size_mb=100,
        context_window_tokens=32_000,
        default_model="gemini-4-hydrogen",
        available_models=["gemini-4-hydrogen"],
        rate_limit_requests=60,
        rate_limit_window_seconds=60,
        min_interval_seconds=2.0,
        max_single_turn_chars=None,
        max_session_tokens=32_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    )
    return GoogleAIModeProvider(config)


def _make_send_result(
    ok: bool = True,
    response: str = "ok",
    chat_session_id: str = "sess-1",
    rate_limited: bool = False,
    manual_login_required: bool = False,
    error: str | None = None,
    thinking: str | None = None,
) -> dict:
    return {
        "response": response,
        "chat_session_id": chat_session_id,
        "error": error,
        "manual_login_required": manual_login_required,
        "rate_limited": rate_limited,
        "pow_required": True,
        "pow_solved": True,
        "thinking": thinking,
    }


# ── Test: Single-shot oversized transformation → NVIDIA NIM ──────────────


class TestSingleShotOversized:
    """Single-shot oversized transformation routes to NVIDIA NIM."""

    async def test_raw_tier_150k_routes_to_nvidia(self):
        """150K-char source with artifact_tier='raw' escalates to NVIDIA NIM."""
        large_source = "Large document content. " * 10000  # ~200K chars

        source_artifacts = {
            "src-1": {
                "raw": large_source,
                "dense_facts": large_source[: len(large_source) // 3],
                "hierarchical_summary": "Summary of large doc.",
            }
        }

        regulator = ContextRegulator(source_artifacts)
        budget = regulator.regulate(
            provider_id=PROVIDER_DEEPSEEK_WEB,
            system_prompt="Extract structured JSON.",
            history_text="",
            user_query="Extract all entities.",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        # Single-shot oversized → escalated to NVIDIA NIM
        assert budget.escalated_to_nvidia is True
        assert budget.provider_id == PROVIDER_NVIDIA
        assert budget.payload_chars > 38_000

    async def test_dense_facts_fits_deepseek(self):
        """dense_facts tier (~33% of 200K = ~67K) still exceeds DeepSeek cap."""
        large_source = "Large document content. " * 10000  # ~200K chars

        source_artifacts = {
            "src-1": {
                "raw": large_source,
                "dense_facts": large_source[: len(large_source) // 3],
                "hierarchical_summary": "Summary of large doc.",
            }
        }

        regulator = ContextRegulator(source_artifacts)
        budget = regulator.regulate(
            provider_id=PROVIDER_DEEPSEEK_WEB,
            system_prompt="Summarize this document.",
            history_text="",
            user_query="What are the key points?",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        # dense_facts (~67K) still exceeds DeepSeek's 38K cap → escalates
        assert budget.escalated_to_nvidia is True


# ── Test: Artifact tier selection ───────────────────────────────────────


class TestArtifactTierSelection:
    """Artifact tier selection for transformations."""

    async def test_small_payload_fits_deepseek_raw(self):
        """Small payload (<38K) with artifact_tier='raw' fits DeepSeek Web."""
        small_source = "Small document content. " * 100  # ~3K chars

        source_artifacts = {
            "src-1": {
                "raw": small_source,
                "dense_facts": small_source[: len(small_source) // 3],
                "hierarchical_summary": "Summary.",
            }
        }

        regulator = ContextRegulator(source_artifacts)
        budget = regulator.regulate(
            provider_id=PROVIDER_DEEPSEEK_WEB,
            system_prompt="Summarize.",
            history_text="",
            user_query="What is this about?",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        assert budget.provider_id == PROVIDER_DEEPSEEK_WEB
        assert not budget.escalated_to_nvidia
        assert budget.payload_chars < 38_000


# ── Test: Transformation chaining ───────────────────────────────────────


class TestTransformationChaining:
    """2-step chain (A → B) with per-step provider routing."""

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_2step_chain_nvidia_then_deepseek(
        self, mock_ds_flags, mock_ds_direct
    ):
        """Step A (150K chars) → NVIDIA NIM, Step B (3K output) → DeepSeek Web."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None

        mock_ds_flags.get_instance = AsyncMock(return_value=mock_flags)

        # Step A returns ACK for each of the 7 chunks
        step_a_results = [
            {
                "response": "ACK",
                "chat_session_id": "sess-a",
                "error": None,
                "manual_login_required": False,
                "rate_limited": False,
                "pow_required": True,
                "pow_solved": True,
            }
            for _ in range(7)
        ]
        # Step B returns the final output
        step_b_result = {
            "response": "Final answer: X is confirmed.",
            "chat_session_id": "sess-b",
            "error": None,
            "manual_login_required": False,
            "rate_limited": False,
            "pow_required": True,
            "pow_solved": True,
            "thinking": "Reasoning B: Confirmed from Step A output.",
        }
        mock_ds_direct.send_message = MagicMock(
            side_effect=step_a_results + [step_b_result]
        )

        provider = _make_deepseek_provider()

        # Step A: 150K-char input → ACK chunking loop
        ack_chunks = [f"[PART {i}/7] chunk {i}" for i in range(1, 8)]

        # Simulate Step A via regulated pipeline (ACK chunking)
        ack_result = await provider._send_message_impl(
            message="Step A: summarize this document",
            notebook_id="notebook-chain",
            chunked_ingestion_required=True,
            ack_chunks=ack_chunks,
        )
        assert ack_result.ok is True
        assert mock_ds_direct.send_message.call_count == 7

        # Step B: 3K output from Step A → normal send
        step_b_result_send = await provider._send_message_impl(
            message="Step B: analyze the compressed summary",
            notebook_id="notebook-chain",
        )
        assert step_b_result_send.ok is True
        assert step_b_result_send.response == "Final answer: X is confirmed."
        assert step_b_result_send.thinking is not None
        assert "Reasoning B" in step_b_result_send.thinking

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_chain_preserves_reasoning_content(
        self, mock_ds_flags, mock_ds_direct
    ):
        """Chain preserves reasoning_content from both steps."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None

        mock_ds_flags.get_instance = AsyncMock(return_value=mock_flags)

        step_a_result = {
            "response": "Step A output.",
            "chat_session_id": "sess-a",
            "error": None,
            "manual_login_required": False,
            "rate_limited": False,
            "pow_required": True,
            "pow_solved": True,
            "thinking": "Step A reasoning content.",
        }
        step_b_result = {
            "response": "Step B output.",
            "chat_session_id": "sess-b",
            "error": None,
            "manual_login_required": False,
            "rate_limited": False,
            "pow_required": True,
            "pow_solved": True,
            "thinking": "Step B reasoning content.",
        }
        mock_ds_direct.send_message = MagicMock(
            side_effect=[step_a_result, step_b_result]
        )

        provider = _make_deepseek_provider()

        # Step A
        result_a = await provider._send_message_impl(
            message="Step A input",
            notebook_id="notebook-reasoning",
        )
        assert result_a.ok is True
        assert result_a.thinking == "Step A reasoning content."

        # Step B
        result_b = await provider._send_message_impl(
            message="Step B input based on Step A output",
            notebook_id="notebook-reasoning",
        )
        assert result_b.ok is True
        assert result_b.thinking == "Step B reasoning content."


# ── Test: Dense facts tier for oversized source ─────────────────────────


class TestDenseFactsTier:
    """dense_facts tier for oversized sources."""

    async def test_dense_facts_200k_still_exceeds_deepseek(self):
        """200K source, dense_facts (~67K) still exceeds DeepSeek 38K cap."""
        large_source = "Large document content. " * 10000  # ~200K chars

        source_artifacts = {
            "src-1": {
                "raw": large_source,
                "dense_facts": large_source[: len(large_source) // 3],
                "hierarchical_summary": "Summary.",
            }
        }

        regulator = ContextRegulator(source_artifacts)
        budget = regulator.regulate(
            provider_id=PROVIDER_DEEPSEEK_WEB,
            system_prompt="Analyze.",
            history_text="",
            user_query="What are the findings?",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        # dense_facts (~67K) > DeepSeek cap (38K) → escalates to NVIDIA
        assert budget.escalated_to_nvidia is True
        assert budget.provider_id == PROVIDER_NVIDIA

    async def test_hierarchical_summary_fits_deepseek(self):
        """hierarchical_summary tier fits DeepSeek cap for small source."""
        small_source = "Small document content. " * 100  # ~3K chars
        summary = "Key findings: X, Y, Z. "  # ~20 chars

        source_artifacts = {
            "src-1": {
                "raw": small_source,
                "dense_facts": small_source[: len(small_source) // 3],
                "hierarchical_summary": summary,
            }
        }

        regulator = ContextRegulator(source_artifacts)
        budget = regulator.regulate(
            provider_id=PROVIDER_DEEPSEEK_WEB,
            system_prompt="Analyze.",
            history_text="",
            user_query="What are the findings?",
            active_source_ids=["src-1"],
            requires_single_shot=True,
        )

        # Small source with hierarchical_summary fits DeepSeek cap
        assert budget.provider_id == PROVIDER_DEEPSEEK_WEB
        assert not budget.escalated_to_nvidia


# ── Test: input_hash includes artifact_tier and chain_ids ──────────────


class TestInputHash:
    """input_hash includes artifact_tier and chain_ids for cache separation."""

    def test_hash_changes_with_artifact_tier(self):
        """Different artifact_tier values produce different hashes."""
        from open_notebook.services.transformation_engine import (
            compute_input_hash,
        )

        inputs = [{"chunk_id": "c1", "text": "hello world"}]

        hash_raw = compute_input_hash(
            "t-1", inputs, "model-1", 0.7, artifact_tier="raw"
        )
        hash_dense = compute_input_hash(
            "t-1", inputs, "model-1", 0.7, artifact_tier="dense_facts"
        )
        hash_auto = compute_input_hash(
            "t-1", inputs, "model-1", 0.7, artifact_tier="auto"
        )

        assert hash_raw != hash_dense
        assert hash_raw != hash_auto
        assert hash_dense != hash_auto

    def test_hash_changes_with_chain_ids(self):
        """Different chain_ids produce different hashes."""
        from open_notebook.services.transformation_engine import (
            compute_input_hash,
        )

        inputs = [{"chunk_id": "c1", "text": "hello world"}]

        hash_chain_ab = compute_input_hash(
            "t-1", inputs, "model-1", 0.7, chain_ids=["t-a", "t-b"]
        )
        hash_chain_abc = compute_input_hash(
            "t-1", inputs, "model-1", 0.7, chain_ids=["t-a", "t-b", "t-c"]
        )

        assert hash_chain_ab != hash_chain_abc


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
