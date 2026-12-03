"""
Unit tests for Option A: Provider context-fit router.

Verifies that:
1. A 150K-char requires_single_shot=True payload skips DeepSeek Web
   (38K single-turn cap) and lands on NVIDIA NIM (1M context).
2. A 150K-char requires_single_shot=False chat payload keeps DeepSeek Web
   with chunked_ingestion_required=True (supports multi-turn ingestion).
3. A small payload (<38K) keeps DeepSeek Web in the chain.
4. NVIDIA NIM RPM is 38 (not 20).
"""

from open_notebook.ai.providers import PROVIDER_METADATA
from open_notebook.ai.routing import filter_candidates_by_context_fit


class TestProviderEnvelope:
    """ProviderConfig envelope fields are set correctly."""

    def test_deepseek_web_envelope(self):
        spec = PROVIDER_METADATA["deepseek-web"]
        assert spec.max_single_turn_chars == 38_000
        assert spec.max_session_tokens == 1_000_000
        assert spec.session_ttl_hours == 168  # 7 days
        assert spec.supports_multi_turn_ingestion is True
        assert spec.reasoning_format == "think_tags"

    def test_google_ai_mode_envelope(self):
        spec = PROVIDER_METADATA["google-ai-mode"]
        assert spec.max_single_turn_chars is None  # token-bounded
        assert spec.max_session_tokens == 32_000
        assert spec.supports_multi_turn_ingestion is False
        assert spec.reasoning_format == "none"

    def test_duck_ai_envelope(self):
        spec = PROVIDER_METADATA["duck-ai"]
        assert spec.max_single_turn_chars is None
        assert spec.supports_multi_turn_ingestion is False

    def test_nvidia_nim_envelope(self):
        spec = PROVIDER_METADATA["nvidia"]
        assert spec.rate_limit_requests == 38  # was 20, now 38
        assert spec.max_single_turn_chars is None
        assert spec.max_session_tokens == 1_000_000
        assert spec.supports_multi_turn_ingestion is False
        assert spec.reasoning_format == "reasoning_content"
        # High-context models registered
        assert "deepseek-ai/deepseek-v4-pro" in spec.available_models
        assert "nvidia/nemotron-3.5-super-vl-120b-a12b" in spec.available_models

    def test_ollama_envelope(self):
        spec = PROVIDER_METADATA["ollama"]
        assert spec.max_single_turn_chars is None
        assert spec.max_session_tokens == 8192
        assert spec.supports_multi_turn_ingestion is False


class TestContextFitRouter:
    """filter_candidates_by_context_fit applies the right rules."""

    def test_single_shot_oversized_skips_deepseek(self):
        """150K-char single-shot payload skips DeepSeek Web (38K cap)."""
        candidates = [
            ("google-ai-mode", "gemini-4-hydrogen"),
            ("deepseek-web", "deepseek-chat"),
            ("duck-ai", "gpt-6-luna"),
            ("nvidia", "meta/llama-3.1-70b-instruct"),
        ]
        result = filter_candidates_by_context_fit(
            candidates, payload_chars=150_000, requires_single_shot=True
        )
        providers = {p for p, _, _ in result}
        # DeepSeek Web must be skipped (150K > 38K)
        assert "deepseek-web" not in providers
        # NVIDIA NIM must be present (1M context, no char cap)
        assert "nvidia" in providers
        # All results should have chunked_ingestion_required=False
        assert all(c is False for _, _, c in result)

    def test_single_shot_small_payload_keeps_deepseek(self):
        """Small payload (<38K) keeps DeepSeek Web in single-shot mode."""
        candidates = [
            ("deepseek-web", "deepseek-chat"),
            ("nvidia", "meta/llama-3.1-70b-instruct"),
        ]
        result = filter_candidates_by_context_fit(
            candidates, payload_chars=10_000, requires_single_shot=True
        )
        providers = {p for p, _, _ in result}
        assert "deepseek-web" in providers
        assert all(c is False for _, _, c in result)

    def test_multi_turn_chat_keeps_deepseek_chunked(self):
        """150K-char multi-turn chat keeps DeepSeek Web with chunked=True."""
        candidates = [
            ("deepseek-web", "deepseek-chat"),
            ("duck-ai", "gpt-6-luna"),
            ("nvidia", "meta/llama-3.1-70b-instruct"),
        ]
        result = filter_candidates_by_context_fit(
            candidates, payload_chars=150_000, requires_single_shot=False
        )
        # DeepSeek Web supports multi-turn ingestion → kept, chunked=True
        deepseek_entries = [(p, m, c) for p, m, c in result if p == "deepseek-web"]
        assert len(deepseek_entries) == 1
        assert deepseek_entries[0][2] is True  # chunked_ingestion_required
        # Duck.ai does NOT support multi-turn → still kept (no char cap) but
        # chunked=False since it doesn't support ingestion
        duck_entries = [(p, m, c) for p, m, c in result if p == "duck-ai"]
        assert len(duck_entries) == 1
        assert duck_entries[0][2] is False


class TestProviderSendResult:
    """ProviderSendResult has reasoning_content field."""

    def test_reasoning_content_defaults_to_none(self):
        from open_notebook.ai.providers import ProviderSendResult
        result = ProviderSendResult(ok=True, response="hello")
        assert result.reasoning_content is None
        assert result.thinking is None

    def test_reasoning_content_can_be_set(self):
        from open_notebook.ai.providers import ProviderSendResult
        result = ProviderSendResult(
            ok=True,
            response="final answer",
            reasoning_content="<thinking>reasoning steps</thinking>",
        )
        assert result.reasoning_content == "<thinking>reasoning steps</thinking>"
        assert result.response == "final answer"
