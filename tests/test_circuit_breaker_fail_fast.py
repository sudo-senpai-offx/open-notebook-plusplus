"""
Regression tests for cloud→local fallback circuit breaker fail-fast.

Ensures that when a provider's circuit breaker is open, _try_provider
returns skip_fallback=True immediately — no retry loop, no exponential
backoff, no ~7-minute delay per provider.

Current behavior (verified):
  1. CircuitBreakerOpenError → _send_message_impl returns rate_limited=True
  2. send_message: should_retry("circuit breaker open", ...) → (False, None)
     because "circuit breaker open" matches no transient/permanent marker
     + retry_unknown=False → no retry
  3. send_message returns immediately (attempt 1, no sleep)
  4. _try_provider: rate_limited=True → skip_fallback=True → next provider
     instantly

Total delay per provider on breaker open: ~0ms (not 7 minutes, not 72 min).

These tests avoid SurrealDB entirely by mocking at the provider registry
level. No database connection is required.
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
from open_notebook.services.cloud_local_fallback import CloudLocalFallbackService
from open_notebook.services.openai_compatible_provider import OpenAICompatibleProvider
from open_notebook.utils.circuit_breaker import CircuitBreakerOpenError
from open_notebook.utils.retry_classification import classify_error, should_retry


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
async def test_try_provider_fails_fast_on_open_circuit():
    """_try_provider returns skip_fallback=True immediately when breaker
    is open — no retry loop, elapsed < 1s.

    Regression guard: without this, send_message's retry loop would sleep
    between attempts (~7 min per provider, ~72 min for 10 providers)
    before Ollama fallback."""
    service = CloudLocalFallbackService()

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
    provider.is_available = AsyncMock(return_value=True)

    with patch(
        "open_notebook.services.cloud_local_fallback.get_provider_registry"
    ) as mock_registry:
        mock_registry.return_value.get.return_value = provider

        start = time.monotonic()
        result, error, skip_fallback = await service._try_provider(
            provider_id="test-provider",
            model_name="test-model",
            message="hi",
        )
        elapsed = time.monotonic() - start

    assert result is None
    assert error is not None
    assert "circuit breaker" in error.lower(), f"got: {error}"
    assert skip_fallback is True, f"got skip_fallback={skip_fallback}"
    assert call_count == 1, f"expected exactly 1 send_message call, got {call_count}"
    assert elapsed < 1.0, f"took {elapsed:.2f}s — should fail fast, not retry"


@pytest.mark.asyncio
async def test_try_provider_does_not_skip_when_breaker_closed():
    """When the breaker is closed (send_message returns rate_limited=False),
    _try_provider proceeds normally — confirming fail-fast only triggers
    when the breaker is open."""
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

    # send_message returns ok=True (breaker closed, normal success)
    async def send_normal_success(*args, **kwargs):
        return ProviderSendResult(
            ok=True,
            response="hi",
            used_provider="test-provider-closed",
        )

    provider.send_message = send_normal_success
    provider.is_available = AsyncMock(return_value=True)
    service = CloudLocalFallbackService()

    with patch(
        "open_notebook.services.cloud_local_fallback.get_provider_registry"
    ) as mock_registry:
        mock_registry.return_value.get.return_value = provider

        result, error, skip_fallback = await service._try_provider(
            provider_id="test-provider-closed",
            model_name="test-model",
            message="hi",
        )

    assert skip_fallback is False, (
        f"skip_fallback should be False when breaker is closed, got {skip_fallback}"
    )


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
