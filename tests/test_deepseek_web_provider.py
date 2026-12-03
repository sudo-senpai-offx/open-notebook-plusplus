"""
Unit tests for Commit 1: Single-Account DeepSeek Web Hardening.

Verifies:
1. Single-account credentials load cleanly with zero pool overhead.
2. Threads idle >160h auto-respawn (lock guard).
3. >38K-char payloads execute the sequential ACK chunking loop.
4. Daily quota responses trigger an immediate 00:00 UTC cooldown.

All tests mock deepseek_direct_service and ProcessingFlags — no real HTTP.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.ai.providers import (
    PROVIDER_DEEPSEEK_WEB,
    ProviderConfig,
)
from open_notebook.services.deepseek_web_provider import DeepSeekWebProvider

# ── Fixtures ───────────────────────────────────────────────────────────────


def _make_provider() -> DeepSeekWebProvider:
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


def _make_send_result(
    ok: bool = True,
    response: str = "ok",
    chat_session_id: str = "sess-123",
    rate_limited: bool = False,
    manual_login_required: bool = False,
    error: str | None = None,
) -> dict:
    return {
        "response": response,
        "chat_session_id": chat_session_id,
        "error": error,
        "manual_login_required": manual_login_required,
        "rate_limited": rate_limited,
        "pow_required": True,
        "pow_solved": True,
    }


# ── Test: credentials / availability ─────────────────────────────────────


class TestSingleAccountCredentials:
    """Single-account model: no cookie pool, just ds_session_id + token."""

    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.pow_solver_available"
    )
    async def test_credentials_configured_load_cleanly(
        self, mock_pow_solver, mock_flags_cls
    ):
        """Credentials from ProcessingFlags configure the direct service."""
        mock_pow_solver.return_value = False
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc123"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_provider()
        assert await provider.is_available() is False  # PoW solver not installed

        # After configuration, credentials are marked configured
        provider._configure_from_flags(mock_flags)
        assert provider._credentials_configured is True

    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_no_credentials_returns_false(self, mock_flags_cls):
        """Without credentials, provider is unavailable."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = None
        mock_flags.deepseek_authorization_token = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_provider()
        assert await provider.is_available() is False


# ── Test: 7-day lock guard ───────────────────────────────────────────────


class TestLockGuard:
    """Proactive 7-day lock guard: respawn session when idle >160h."""

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_idle_over_160h_respawns_session(
        self, mock_flags_cls, mock_direct
    ):
        """Session idle >160h → chat_session_id reset to None (fresh spawn)."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-1")
        # Set last_used_at to 200 hours ago (>160h threshold)
        session_state["last_used_at"] = datetime.now(timezone.utc) - timedelta(
            hours=200
        )
        session_state["chat_session_id"] = "old-sess-1"

        assert provider._is_locked(session_state) is True

        # Send a message — should respawn (chat_session_id=None passed to direct)
        await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-1",
        )

        call_args = mock_direct.send_message.call_args
        assert call_args is not None
        # chat_session_id should be None (respawn) since session was locked
        assert call_args.kwargs["chat_session_id"] is None

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_recently_used_session_not_locked(
        self, mock_flags_cls, mock_direct
    ):
        """Session used recently → lock guard does not respawn."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-2")
        session_state["last_used_at"] = datetime.now(timezone.utc) - timedelta(
            hours=1
        )
        session_state["chat_session_id"] = "fresh-sess"

        assert provider._is_locked(session_state) is False

        await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-2",
        )

        call_args = mock_direct.send_message.call_args
        assert call_args.kwargs["chat_session_id"] == "fresh-sess"

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_successful_send_updates_last_used_at(
        self, mock_flags_cls, mock_direct
    ):
        """After a successful send, last_used_at is updated to now."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-3")
        old_time = datetime.now(timezone.utc) - timedelta(hours=10)
        session_state["last_used_at"] = old_time

        await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-3",
        )

        assert session_state["last_used_at"] > old_time


# ── Test: ACK chunking loop ──────────────────────────────────────────────


class TestACKChunking:
    """Sequential ACK chunking loop for >38K-char payloads."""

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_ack_chunks_sent_sequentially(
        self, mock_flags_cls, mock_direct
    ):
        """ACK chunks are sent one at a time in order."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        ack_chunks = ["chunk A content", "chunk B content", "chunk C content"]

        result = await provider._send_message_impl(
            message="User query",
            notebook_id="notebook-ack",
            chunked_ingestion_required=True,
            ack_chunks=ack_chunks,
        )

        assert result.ok is True
        assert mock_direct.send_message.call_count == len(ack_chunks)

        # Each call should include [PART N/M] and "Reply ONLY 'ACK'."
        call_args_list = mock_direct.send_message.call_args_list
        for i, call in enumerate(call_args_list, start=1):
            msg = call.kwargs["message"]
            assert f"[PART {i}/{len(ack_chunks)}]" in msg
            assert "Reply ONLY 'ACK'." in msg

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_ack_chunk_rate_limited_triggers_cooldown(
        self, mock_flags_cls, mock_direct
    ):
        """Rate limit on an ACK turn sets cooldown until 00:00 UTC."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        # First ACK succeeds, second is rate limited
        mock_direct.send_message = MagicMock(
            side_effect=[
                _make_send_result(),
                _make_send_result(rate_limited=True),
                _make_send_result(),
            ]
        )

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-cooldown")
        ack_chunks = ["chunk A", "chunk B", "chunk C"]

        result = await provider._send_message_impl(
            message="User query",
            notebook_id="notebook-cooldown",
            chunked_ingestion_required=True,
            ack_chunks=ack_chunks,
        )

        assert result.ok is False
        assert result.rate_limited is True
        assert "00:00 UTC" in result.error
        # Cooldown should be set
        assert session_state["cooldown_until"] is not None

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_no_ack_chunks_sends_normal_message(
        self, mock_flags_cls, mock_direct
    ):
        """Without chunked_ingestion_required, sends the message directly."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        result = await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-normal",
        )

        assert result.ok is True
        mock_direct.send_message.assert_called_once()


# ── Test: daily quota cooldown ───────────────────────────────────────────


class TestDailyQuotaCooldown:
    """Daily quota: 429 → cooldown until 00:00 UTC → clean failover."""

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_rate_limited_sets_cooldown_until_midnight(
        self, mock_flags_cls, mock_direct
    ):
        """HTTP 429 / rate_limited → cooldown_until set to 00:00 UTC."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(
            return_value=_make_send_result(rate_limited=True)
        )

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-quota")

        result = await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-quota",
        )

        assert result.ok is False
        assert result.rate_limited is True
        assert session_state["cooldown_until"] is not None

        # Cooldown should be until 00:00 UTC tomorrow
        now = datetime.now(timezone.utc)
        expected_midnight = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        assert abs((session_state["cooldown_until"] - expected_midnight).total_seconds()) < 5

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_in_cooldown_fails_over_immediately(
        self, mock_flags_cls, mock_direct
    ):
        """While in cooldown, send_message returns immediately without calling DeepSeek."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-in-cooldown")
        # Set cooldown to 1 hour from now
        session_state["cooldown_until"] = datetime.now(timezone.utc) + timedelta(
            hours=1
        )

        result = await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-in-cooldown",
        )

        assert result.ok is False
        assert result.rate_limited is True
        assert "cooldown" in result.error.lower()
        # deepseek_direct_service should NOT have been called
        mock_direct.send_message.assert_not_called()

    @patch(
        "open_notebook.services.deepseek_web_provider.deepseek_direct_service"
    )
    @patch(
        "open_notebook.services.deepseek_web_provider.ProcessingFlags"
    )
    async def test_cooldown_expired_allows_send(
        self, mock_flags_cls, mock_direct
    ):
        """Cooldown in the past → send proceeds normally."""
        mock_flags = MagicMock()
        mock_flags.deepseek_ds_session_id = "ds-abc"
        mock_flags.deepseek_authorization_token = "Bearer xyz"
        mock_flags.deepseek_pc_url = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        mock_direct.send_message = MagicMock(return_value=_make_send_result())

        provider = _make_provider()
        session_state = provider._get_session_state("notebook-expired-cooldown")
        # Set cooldown to 1 hour ago
        session_state["cooldown_until"] = datetime.now(timezone.utc) - timedelta(
            hours=1
        )

        result = await provider._send_message_impl(
            message="Hello",
            notebook_id="notebook-expired-cooldown",
        )

        assert result.ok is True
        mock_direct.send_message.assert_called_once()


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
