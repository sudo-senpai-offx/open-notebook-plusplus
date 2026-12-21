"""Regression tests for attachment upload await in chat.py.

Verifies that attach_provider.upload_attachment() is properly awaited at
both call sites (execute_chat and edit_chat_message), preventing the bug
where a coroutine object was returned instead of a file ID, silently
failing every attachment upload.

These tests verify the await pattern directly rather than through the full
execute_chat/edit_chat_message pipeline, which requires extensive SurrealDB
mocking.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from open_notebook.ai.providers import PROVIDER_DEEPSEEK_WEB, ProviderConfig
from open_notebook.services.deepseek_web_provider import DeepSeekWebProvider
from open_notebook.services.openai_compatible_provider import OpenAICompatibleProvider

# ── upload_attachment is async on all provider classes ──────────────────


def test_upload_attachment_is_async_on_deepseek_web():
    """DeepSeekWebProvider.upload_attachment must be an async def."""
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
    )
    provider = DeepSeekWebProvider(config)
    assert hasattr(provider, "upload_attachment")
    # async def functions return coroutine objects when called; inspect.iscoroutinefunction
    import inspect

    assert inspect.iscoroutinefunction(provider.upload_attachment), (
        "upload_attachment must be async def"
    )


def test_upload_attachment_is_async_on_openai_compatible():
    """OpenAICompatibleProvider.upload_attachment must be an async def."""
    config = ProviderConfig(
        provider_id="test-provider",
        display_name="Test Provider",
        supports_attachments=True,
        supports_reasoning=False,
        max_files=0,
        max_size_mb=0,
        context_window_tokens=4096,
        default_model="test-model",
        available_models=[],
        rate_limit_requests=0,
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
    )
    provider = OpenAICompatibleProvider(config)
    assert hasattr(provider, "upload_attachment")
    import inspect

    assert inspect.iscoroutinefunction(provider.upload_attachment), (
        "upload_attachment must be async def"
    )


# ── upload_attachment await pattern ─────────────────────────────────────


@pytest.mark.asyncio
async def test_upload_attachment_returns_string_when_awaited(tmp_path):
    """await upload_attachment(file_path) returns a file ID string, not a coroutine."""
    f = tmp_path / "test.txt"
    f.write_text("hello")

    config = ProviderConfig(
        provider_id="test-provider",
        display_name="Test",
        supports_attachments=True,
        supports_reasoning=False,
        max_files=1,
        max_size_mb=10,
        context_window_tokens=4096,
        default_model="test",
        available_models=[],
        rate_limit_requests=0,
        rate_limit_window_seconds=60,
        min_interval_seconds=0.0,
    )
    provider = OpenAICompatibleProvider(config)

    # Mock upload_attachment directly to test the await pattern
    provider.upload_attachment = AsyncMock(return_value="file-abc-123")

    # Calling without await returns a coroutine object
    coro = provider.upload_attachment(str(f))
    import asyncio

    assert asyncio.iscoroutine(coro), (
        "Calling upload_attachment without await must return a coroutine"
    )

    # Awaiting returns a file ID string
    file_id = await provider.upload_attachment(str(f))
    assert isinstance(file_id, str), (
        f"await upload_attachment() must return str, got {type(file_id)}"
    )
    assert file_id == "file-abc-123"


# ── chat.py call sites use await ──────────────────────────────────────


def test_chat_call_sites_use_await():
    """Both upload_attachment call sites in chat.py use 'await'."""
    import inspect

    from api.routers import chat as chat_module

    chat_source = inspect.getsource(chat_module)

    # Count occurrences of 'upload_attachment' with 'await' on the same line
    lines = chat_source.split("\n")
    upload_lines = [i for i, line in enumerate(lines) if "upload_attachment" in line]

    assert len(upload_lines) == 2, (
        f"Expected 2 upload_attachment call sites in chat.py, found {len(upload_lines)}"
    )

    for line_idx in upload_lines:
        line = lines[line_idx]
        assert "await" in line, (
            f"Line {line_idx + 1} calls upload_attachment without await: {line.strip()}"
        )
