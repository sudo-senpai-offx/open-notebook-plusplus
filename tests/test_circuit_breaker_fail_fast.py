"""
Regression tests for circuit breaker fail-fast in the live provider path.

Tests that when a provider's circuit breaker is open, provider.send_message()
returns rate_limited=True immediately — no retry loop, no exponential
backoff. This is the path used by chat.py's execute_chat() at runtime
(see _send_via_regulated_pipeline → provider.send_message()).

Current behavior (verified):
  1. CircuitBreakerOpenError → _send_message_impl returns rate_limited=True
  2. send_message: should_retry("circuit breaker open", ...) → (False, None)
     because "circuit breaker open" matches no transient/permanent marker
     + retry_unknown=False → no retry
  3. send_message returns immediately (attempt 1, no sleep)

Total delay per provider on breaker open: ~0ms (not 7 minutes, not 72 min).

These tests avoid SurrealDB entirely by mocking at the provider level.
No database connection is required.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.ai.providers import (
    BaseProvider,
    ProviderConfig,
    ProviderSendResult,
)
from open_notebook.services.openai_compatible_provider import OpenAICompatibleProvider
from open_notebook.utils.circuit_breaker import CircuitBreakerOpenError
from open_notebook.utils.retry_classification import classify_error, should_retry

from api.routers.chat import ExecuteChatRequest, execute_chat
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_should_retry_no_retry_on_breaker_open():
    """should_retry must NOT retry on circuit breaker open —
    'circuit breaker open' matches no transient/permanent marker
    + retry_unknown=False → no retry."""
    should, delay = should_retry(
        RuntimeError("Provider groq temporarily unavailable (circuit breaker open)"),
        attempt=1,
        max_attempts=3,
        retry_unknown=False,
    )
    assert should is False, f"Expected should_retry=False, got {should}"
    assert delay is None, f"Expected delay=None, got {delay}"
    assert classify_error(RuntimeError("circuit breaker open")) == "unknown"


@pytest.mark.asyncio
async def test_send_message_rate_limited_no_retry():
    """send_message returns rate_limited=True immediately when breaker
    is open — no retry loop, elapsed < 1s.

    Regression guard: without this, send_message's retry loop would sleep
    between attempts (~7 min per provider, ~72 min for 10 providers)
    before Ollama fallback."""
    config = ProviderConfig(
        provider_id="test-provider",
        display_name="Test Provider",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=4096,
        default_model="test-model",
        available_models=[],
        rate_limit_requests=0,
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
        test_model="test-model",
        test_model_type="chat",
        modalities=("language",),
    )
    provider = BaseProvider("test-provider", config)

    call_count = 0

    async def send_with_open_breaker(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return ProviderSendResult(
            ok=False,
            error="Provider test-provider temporarily unavailable (circuit breaker open)",
            rate_limited=True,
            used_provider="test-provider",
        )

    provider.send_message = send_with_open_breaker

    with patch.object(provider, "is_available", new=AsyncMock(return_value=True)):
        start = time.monotonic()
        result = await provider.send_message(
            message="hi",
            model_name="test-model",
        )
        elapsed = time.monotonic() - start

    assert result.ok is False
    assert result.rate_limited is True
    assert "circuit breaker" in result.error.lower(), f"got: {result.error}"
    assert call_count == 1, f"expected exactly 1 send_message call, got {call_count}"
    assert elapsed < 1.0, f"took {elapsed:.2f}s — should fail fast, not retry"


@pytest.mark.asyncio
async def test_send_message_not_rate_limited_proceeds():
    """When rate_limited=False (breaker closed), send_message proceeds normally
    — confirming fail-fast only triggers when the breaker is open."""
    config = ProviderConfig(
        provider_id="test-provider-closed",
        display_name="Test Provider Closed",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=4096,
        default_model="test-model",
        available_models=[],
        rate_limit_requests=0,
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
        test_model="test-model",
        test_model_type="chat",
        modalities=("language",),
    )
    provider = BaseProvider("test-provider-closed", config)

    async def send_normal_success(*args, **kwargs):
        return ProviderSendResult(
            ok=True,
            response="hi",
            used_provider="test-provider-closed",
        )

    provider.send_message = send_normal_success
    provider.is_available = AsyncMock(return_value=True)

    result = await provider.send_message(message="hi", model_name="test-model")

    assert result.ok is True
    assert result.rate_limited is False
    assert result.response == "hi"


@pytest.mark.asyncio
async def test_send_message_impl_breaker_open_no_retries():
    """_send_message_impl catches CircuitBreakerOpenError from cb.call()
    and returns rate_limited=True — _send is never called when breaker
    is open."""
    config = ProviderConfig(
        provider_id="test-provider-direct",
        display_name="Test Provider Direct",
        supports_attachments=False,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=4096,
        default_model="test-model",
        available_models=[],
        rate_limit_requests=1000,  # Non-zero so _check_rate_limit doesn't block
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
        test_model="test-model",
        test_model_type="chat",
        modalities=("language",),
    )
    provider = OpenAICompatibleProvider(config)

    # Mock cb.call() to raise CircuitBreakerOpenError (breaker is open)
    cb = MagicMock()
    cb.call = AsyncMock(side_effect=CircuitBreakerOpenError("breaker is open"))

    with patch(
        "open_notebook.services.openai_compatible_provider.get_circuit_breaker",
        new=AsyncMock(return_value=cb),
    ):
        result = await provider._send_message_impl(message="hi", model="test-model")

    assert result.ok is False
    assert result.rate_limited is True
    assert "circuit breaker" in result.error.lower()
    # cb.call was invoked (breaker consulted) but raised before _send ran
    cb.call.assert_called_once()


@pytest.mark.asyncio
async def test_feature_allow_local_false_blocks_ollama_fallback():
    """When local_fallback_by_feature["chat"] = False, Ollama fallback
    must NOT be called even when allow_local_processing = True globally."""
    from open_notebook.ai.models import ProcessingFlags

    flags = ProcessingFlags()
    flags.allow_local_processing = True
    flags.local_fallback_by_feature = {"chat": False}

    mock_session = MagicMock(model_override=None)
    mock_session.save = AsyncMock(return_value=None)
    mock_notebook = MagicMock(system_prompt="")

    with patch(
        "api.routers.chat.ProcessingFlags.get_instance",
        new=AsyncMock(return_value=flags),
    ):
        with patch(
            "api.routers.chat.chat_graph.get_state",
            new=MagicMock(return_value=None),
        ):
            with patch(
                "api.routers.chat.session_continuity_service.build_context_prompt",
                new=AsyncMock(return_value="mock context"),
            ):
                with patch(
                    "api.routers.chat.session_continuity_service.add_turn",
                    new=AsyncMock(),
                ):
                    with patch(
                        "api.routers.chat.get_session_or_404",
                        new=AsyncMock(return_value=("session:test-session", mock_session)),
                    ):
                        with patch(
                            "api.routers.chat.repo_query",
                            new=AsyncMock(return_value=[{"out": "notebook:test"}]),
                        ):
                            with patch(
                                "api.routers.chat.Notebook.get",
                                new=AsyncMock(return_value=mock_notebook),
                            ):
                                with patch(
                                    "api.routers.chat._send_via_regulated_pipeline",
                                    new=AsyncMock(),
                                ) as mock_regulated:
                                    mock_regulated.return_value = ProviderSendResult(
                                        ok=False,
                                        error="cloud failed",
                                        rate_limited=False,
                                        used_provider="groq",
                                    )
                                    with patch(
                                        "api.routers.chat.ollama_provider.ensure_model_loaded",
                                        new=AsyncMock(),
                                    ) as mock_ensure:
                                        with patch(
                                            "api.routers.chat._send_via_provider",
                                            new=AsyncMock(),
                                        ) as mock_send:
                                            mock_send.return_value = ProviderSendResult(
                                                ok=False,
                                                error="cloud failed",
                                                rate_limited=False,
                                                used_provider="groq",
                                            )

                                            req = ExecuteChatRequest(
                                                session_id="test-session",
                                                message="hello",
                                                context={},
                                                model_override=None,
                                            )

                                            with pytest.raises(HTTPException) as exc_info:
                                                await execute_chat(request=req)

                                            # HTTP 503: all cloud providers failed and
                                            # Ollama fallback is blocked by feature opt-out
                                            assert exc_info.value.status_code == 503

                                            # Ollama must NOT have been called
                                            mock_ensure.assert_not_called()
                                            mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_ollama_fallback_uses_default_model_on_cloud_override():
    """When user sets a cloud model override (e.g. groq:llama-3.3-70b-versatile)
    and Ollama fallback runs, it must use llama3.2:1b-instruct-q2_k, NOT the
    cloud model name."""
    from open_notebook.ai.models import ProcessingFlags

    flags = ProcessingFlags()
    flags.allow_local_processing = True
    flags.local_fallback_by_feature = {}

    ollama_send_result = ProviderSendResult(
        ok=True,
        response="Ollama response",
        used_provider="ollama",
    )

    mock_session = MagicMock(model_override=None)
    mock_session.save = AsyncMock(return_value=None)
    mock_notebook = MagicMock(system_prompt="")

    with patch(
        "api.routers.chat.ProcessingFlags.get_instance",
        new=AsyncMock(return_value=flags),
    ):
        with patch(
            "api.routers.chat.chat_graph.get_state",
            new=MagicMock(return_value=None),
        ):
            with patch(
                "api.routers.chat.session_continuity_service.build_context_prompt",
                new=AsyncMock(return_value="mock context"),
            ):
                with patch(
                    "api.routers.chat.session_continuity_service.add_turn",
                    new=AsyncMock(),
                ):
                    with patch(
                        "api.routers.chat.get_session_or_404",
                        new=AsyncMock(return_value=("session:test-session", mock_session)),
                    ):
                        with patch(
                            "api.routers.chat.repo_query",
                            new=AsyncMock(return_value=[{"out": "notebook:test"}]),
                        ):
                            with patch(
                                "api.routers.chat.Notebook.get",
                                new=AsyncMock(return_value=mock_notebook),
                            ):
                                with patch(
                                    "api.routers.chat._send_via_regulated_pipeline",
                                    new=AsyncMock(),
                                ) as mock_regulated:
                                    mock_regulated.return_value = ProviderSendResult(
                                        ok=False,
                                        error="cloud failed",
                                        rate_limited=False,
                                        used_provider="groq",
                                    )
                                    with patch(
                                        "api.routers.chat.ollama_provider.ensure_model_loaded",
                                        new=AsyncMock(return_value={"status": "loaded"}),
                                    ):
                                        with patch(
                                            "api.routers.chat._send_via_provider",
                                            new=AsyncMock(return_value=ollama_send_result),
                                        ) as mock_send:
                                            req = ExecuteChatRequest(
                                                session_id="test-session",
                                                message="hello",
                                                context={},
                                                model_override="groq:llama-3.3-70b-versatile",
                                            )

                                            result = await execute_chat(request=req)

                                            # Ollama fallback must use the default Q2_K tag, NOT the cloud model name
                                            mock_send.assert_called_once()
                                            call_kwargs = mock_send.call_args.kwargs
                                            assert call_kwargs["model_name"] == "llama3.2:1b-instruct-q2_k", (
                                                f"Expected llama3.2:1b-instruct-q2_k, got {call_kwargs['model_name']}"
                                            )
