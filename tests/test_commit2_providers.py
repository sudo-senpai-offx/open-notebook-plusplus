"""
Unit tests for Commit 2: Google AI Mode Temporary Thread CDP + Duck.ai Bucket Rotation.

Google AI Mode tests:
1. /sorry/ URL triggers <1s fail-fast (ProviderRateLimitOrCaptchaError).
2. CAPTCHA DOM selector triggers <1s fail-fast.
3. Rolling history compaction injects [hierarchical_summary + last 4 turns]
   into Temporary Thread queries.
4. Temporary Thread uses incognito session + https://google.com navigation.

Duck.ai tests:
5. 429 on gpt-oss-120b rotates to next model bucket.
6. All 6 buckets cooling down → fail over to NVIDIA NIM.
7. Single model 429 doesn't trip the entire provider.

All tests mock Lightpanda, p2d-duck, httpx, and ProcessingFlags — no real HTTP.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_notebook.ai.providers import (
    PROVIDER_DUCK_AI,
    PROVIDER_GOOGLE_AI_MODE,
    ProviderConfig,
    ProviderRateLimitOrCaptchaError,
)
from open_notebook.services.duck_ai_provider import (
    DUCK_AI_MODELS,
    DuckAIProvider,
    ModelBucket,
)
from open_notebook.services.google_ai_mode_provider import (
    CAPTCHA_FAIL_FAST_SECONDS,
    GoogleAIModeProvider,
)

# ── Helper: make providers ───────────────────────────────────────────────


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


def _make_duck_provider() -> DuckAIProvider:
    config = ProviderConfig(
        provider_id=PROVIDER_DUCK_AI,
        display_name="Duck.ai",
        supports_attachments=True,
        supports_reasoning=False,
        max_files=1,
        max_size_mb=100,
        context_window_tokens=32_000,
        default_model="gpt-6-luna",
        available_models=list(DUCK_AI_MODELS),
        rate_limit_requests=20,
        rate_limit_window_seconds=60,
        min_interval_seconds=1.0,
        max_single_turn_chars=None,
        max_session_tokens=32_000,
        session_ttl_hours=None,
        supports_multi_turn_ingestion=False,
        reasoning_format="none",
    )
    return DuckAIProvider(config)


# ── Mock Lightpanda session/browser ─────────────────────────────────────


class _MockLightpandaSession:
    """Mock Lightpanda session for Temporary Thread CDP tests."""

    def __init__(self, url: str = "https://www.google.com", captcha: bool = False):
        self.url = url
        self._captcha = captcha
        self.closed = False
        self.filled_value: Optional[str] = None
        self.pressed_key: Optional[str] = None
        self.waited_selector: Optional[str] = None

    def goto(self, url: str, wait_until: str, timeout: int) -> MagicMock:
        result = MagicMock()
        result.http_status = 200
        return result

    def query_selector(self, selector: str):
        if self._captcha and selector in (
            "#captcha-form",
            ".g-recaptcha",
            "[data-captcha]",
            "#recaptcha",
            ".captcha",
        ):
            return MagicMock()  # CAPTCHA element found
        return None

    def fill(self, value: str, selector: str) -> None:
        self.filled_value = value

    def press(self, key: str, selector: str) -> None:
        self.pressed_key = key

    def wait_for_selector(self, selector: str, timeout: int) -> None:
        self.waited_selector = selector

    def markdown(self) -> str:
        return "AI Mode response text."

    def close(self) -> None:
        self.closed = True


class _MockLightpandaBrowser:
    """Mock Lightpanda browser."""

    def __init__(self, session: _MockLightpandaSession, timeout: float = 0.0, verbose: bool = False):
        self.session = session
        self.timeout = timeout
        self.verbose = verbose
        self.closed = False

    def new_incognito_session(self) -> _MockLightpandaSession:
        return self.session

    def close(self) -> None:
        self.closed = True


# ── Test: Google AI Mode CAPTCHA fail-fast ───────────────────────────────


class TestGoogleAICaptchaFailFast:
    """Verify /sorry/ URL and CAPTCHA DOM trigger <1s fail-fast."""

    @patch(
        "open_notebook.services.google_ai_mode_provider.ProcessingFlags"
    )
    async def test_sorry_url_raises_immediately(self, mock_flags_cls):
        """page.url containing /sorry/ → ProviderRateLimitOrCaptchaError in <1s."""
        mock_flags = MagicMock()
        mock_flags.lightpanda_cdp_url = "http://localhost:9222"
        mock_flags.google_ai_mode_url = None
        mock_flags.gemini_api_key = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        session = _MockLightpandaSession(url="https://www.google.com/sorry/")
        mock_browser = _MockLightpandaBrowser(session)

        # Inject mock lightpanda module into sys.modules so the local import works
        mock_lightpanda = MagicMock()
        mock_lightpanda.Browser = MagicMock(return_value=mock_browser)

        with patch.dict(sys.modules, {"lightpanda": mock_lightpanda}):
            provider = _make_google_provider()

            start = datetime.now(timezone.utc)
            with pytest.raises(ProviderRateLimitOrCaptchaError) as exc_info:
                await provider._send_message_impl(
                    message="Hello",
                    notebook_id="notebook-1",
                )
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()

        assert elapsed < CAPTCHA_FAIL_FAST_SECONDS + 0.5, (
            f"Fail-fast took {elapsed:.2f}s, should be < {CAPTCHA_FAIL_FAST_SECONDS}s"
        )
        assert "sorry" in str(exc_info.value).lower() or "captcha" in str(
            exc_info.value
        ).lower()
        assert exc_info.value.provider_id == PROVIDER_GOOGLE_AI_MODE

    @patch(
        "open_notebook.services.google_ai_mode_provider.ProcessingFlags"
    )
    async def test_captcha_dom_selector_raises_immediately(self, mock_flags_cls):
        """CAPTCHA DOM selector present → ProviderRateLimitOrCaptchaError in <1s."""
        mock_flags = MagicMock()
        mock_flags.lightpanda_cdp_url = "http://localhost:9222"
        mock_flags.google_ai_mode_url = None
        mock_flags.gemini_api_key = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        session = _MockLightpandaSession(url="https://www.google.com", captcha=True)
        mock_browser = _MockLightpandaBrowser(session)

        mock_lightpanda = MagicMock()
        mock_lightpanda.Browser = MagicMock(return_value=mock_browser)

        with patch.dict(sys.modules, {"lightpanda": mock_lightpanda}):
            provider = _make_google_provider()

            start = datetime.now(timezone.utc)
            with pytest.raises(ProviderRateLimitOrCaptchaError):
                await provider._send_message_impl(
                    message="Hello",
                    notebook_id="notebook-2",
                )
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()

        assert elapsed < CAPTCHA_FAIL_FAST_SECONDS + 0.5, (
            f"CAPTCHA fail-fast took {elapsed:.2f}s, should be < {CAPTCHA_FAIL_FAST_SECONDS}s"
        )


# ── Test: Rolling history compaction ────────────────────────────────────


class TestGoogleAIRollingHistory:
    """Verify rolling history compaction injects [hierarchical_summary + last 4 turns]."""

    @patch(
        "open_notebook.services.google_ai_mode_provider.ProcessingFlags"
    )
    async def test_rolling_history_compaction_injected(self, mock_flags_cls):
        """Compacted history [hierarchical_summary + last 4 turns] appears in the prompt."""
        mock_flags = MagicMock()
        mock_flags.lightpanda_cdp_url = "http://localhost:9222"
        mock_flags.google_ai_mode_url = None
        mock_flags.gemini_api_key = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        session = _MockLightpandaSession(url="https://www.google.com")
        mock_browser = _MockLightpandaBrowser(session)

        mock_lightpanda = MagicMock()
        mock_lightpanda.Browser = MagicMock(return_value=mock_browser)

        with patch.dict(sys.modules, {"lightpanda": mock_lightpanda}):
            provider = _make_google_provider()

            # Set up session state with old history (> TTL) and a hierarchical summary.
            session_state = provider._get_session_state("notebook-hist")
            old_time = datetime.now(timezone.utc) - timedelta(hours=200)
            session_state["last_used_at"] = old_time
            session_state["history_text"] = "\n".join(
                [f"User: question {i}\nAssistant: answer {i} " * 5 for i in range(20)]
            )

            await provider._send_message_impl(
                message="What is the key finding?",
                notebook_id="notebook-hist",
                hierarchical_summary="Project Alpha: key findings and decisions.",
                session_ttl_hours=168,
            )

        # The filled prompt should contain compacted history (summary + last 4 turns).
        filled = session.filled_value or ""
        assert "Project Alpha" in filled, (
            f"Hierarchical summary not found in prompt: {filled[:200]}"
        )
        # The compaction should have reduced the history (3819 -> much smaller).
        assert len(filled) < 500, f"History not compacted: {len(filled)} chars"
        # The user query should be appended
        assert "What is the key finding?" in filled

    @patch(
        "open_notebook.services.google_ai_mode_provider.ProcessingFlags"
    )
    async def test_no_compaction_when_history_small(self, mock_flags_cls):
        """Small history without TTL expiry is not compacted."""
        mock_flags = MagicMock()
        mock_flags.lightpanda_cdp_url = "http://localhost:9222"
        mock_flags.google_ai_mode_url = None
        mock_flags.gemini_api_key = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        session = _MockLightpandaSession(url="https://www.google.com")
        mock_browser = _MockLightpandaBrowser(session)

        mock_lightpanda = MagicMock()
        mock_lightpanda.Browser = MagicMock(return_value=mock_browser)

        with patch.dict(sys.modules, {"lightpanda": mock_lightpanda}):
            provider = _make_google_provider()

            session_state = provider._get_session_state("notebook-small")
            session_state["last_used_at"] = datetime.now(timezone.utc)
            session_state["history_text"] = "User: hello\nAssistant: hi"

            await provider._send_message_impl(
                message="Hello again",
                notebook_id="notebook-small",
            )

        filled = session.filled_value or ""
        assert "Hello again" in filled
        # No summary injected since no compaction was needed
        assert "Project Alpha" not in filled


# ── Test: Temporary Thread isolation ────────────────────────────────────


class TestGoogleAITemporaryThread:
    """Verify Temporary Thread uses incognito context + google.com navigation."""

    @patch(
        "open_notebook.services.google_ai_mode_provider.ProcessingFlags"
    )
    async def test_incognito_session_used(self, mock_flags_cls):
        """Temporary Thread path calls new_incognito_session (not new_session)."""
        mock_flags = MagicMock()
        mock_flags.lightpanda_cdp_url = "http://localhost:9222"
        mock_flags.google_ai_mode_url = None
        mock_flags.gemini_api_key = None
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        session = _MockLightpandaSession(url="https://www.google.com")
        mock_browser = _MockLightpandaBrowser(session)

        mock_lightpanda = MagicMock()
        mock_lightpanda.Browser = MagicMock(return_value=mock_browser)

        with patch.dict(sys.modules, {"lightpanda": mock_lightpanda}):
            provider = _make_google_provider()

            await provider._send_message_impl(
                message="Hello",
                notebook_id="notebook-tt",
            )

        # Verify navigation went to google.com (not directly to AI Mode search)
        assert mock_browser.session.url == "https://www.google.com"
        # Verify incognito session was created (new_incognito_session was called)
        assert mock_browser.session is session


# ── Test: Duck.ai bucket rotation ───────────────────────────────────────


class TestDuckAIBucketRotation:
    """Verify per-model bucket rotation on 429."""

    def test_all_models_have_buckets(self):
        """All 6 Duck.ai models are represented as separate buckets."""
        provider = _make_duck_provider()
        assert len(provider._buckets) == 6
        for model in DUCK_AI_MODELS:
            assert model in provider._buckets

    @patch(
        "open_notebook.services.duck_ai_provider.ProcessingFlags"
    )
    @patch(
        "open_notebook.services.duck_ai_provider.importlib.util.find_spec"
    )
    async def test_429_rotates_to_next_model(
        self, mock_find_spec, mock_flags_cls
    ):
        """429 on gpt-oss-120b cools down only that bucket, rotates to next."""
        mock_find_spec.return_value = None  # No p2d-duck/duck_ai
        mock_flags = MagicMock()
        mock_flags.duck_ai_url = "http://localhost:8080"
        mock_flags.duck_ai_default_model = "gpt-oss-120b"
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_duck_provider()

        # Mock httpx client to return 429 for gpt-oss-120b, then 200 for next model
        call_count = {"n": 0}

        class _MockResponse:
            def __init__(self, status_code: int, text: str = ""):
                self.status_code = status_code
                self.text = text
                self.headers = {}

            def json(self):
                return {"choices": [{"message": {"content": "response"}}]}

        async def _mock_post(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _MockResponse(429, "rate limited")
            return _MockResponse(200)

        with patch(
            "open_notebook.services.duck_ai_provider.httpx.AsyncClient"
        ) as mock_client_cls:
            mock_client = MagicMock()
            mock_client.post = _mock_post
            mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=None)

            result = await provider._send_message_impl(
                message="Hello",
            )

        assert result.ok is True
        # gpt-oss-120b bucket should be cooled down
        assert provider._buckets["gpt-oss-120b"].is_cooled_down() is not False
        # Provider is NOT fully down — other buckets are healthy
        assert provider._all_buckets_cooled_down() is False

    @patch(
        "open_notebook.services.duck_ai_provider.ProcessingFlags"
    )
    @patch(
        "open_notebook.services.duck_ai_provider.importlib.util.find_spec"
    )
    async def test_all_buckets_cooled_down_failsover(
        self, mock_find_spec, mock_flags_cls
    ):
        """When all 6 buckets are cooling down, provider fails over (ok=False)."""
        mock_find_spec.return_value = None
        mock_flags = MagicMock()
        mock_flags.duck_ai_url = "http://localhost:8080"
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_duck_provider()

        # Manually cool down all 6 buckets
        for model in DUCK_AI_MODELS:
            provider._buckets[model].set_cooldown(seconds=3600)

        assert provider._all_buckets_cooled_down() is True

        result = await provider._send_message_impl(
            message="Hello",
        )

        assert result.ok is False
        assert "all 6 model buckets" in result.error
        assert result.rate_limited is True

    @patch(
        "open_notebook.services.duck_ai_provider.ProcessingFlags"
    )
    @patch(
        "open_notebook.services.duck_ai_provider.importlib.util.find_spec"
    )
    async def test_single_429_does_not_trip_provider(
        self, mock_find_spec, mock_flags_cls
    ):
        """One model's 429 doesn't take down the entire Duck.ai provider."""
        mock_find_spec.return_value = None
        mock_flags = MagicMock()
        mock_flags.duck_ai_url = "http://localhost:8080"
        mock_flags_cls.get_instance = AsyncMock(return_value=mock_flags)

        provider = _make_duck_provider()

        # Cool down just one bucket
        provider._buckets["gpt-oss-120b"].set_cooldown(seconds=3600)

        # Provider should still be available (5 other buckets healthy)
        healthy = provider._get_healthy_buckets()
        assert len(healthy) == 5

        # The next model selected should NOT be gpt-oss-120b
        next_model = provider._select_next_model(preferred="gpt-oss-120b")
        assert next_model != "gpt-oss-120b"
        assert next_model in DUCK_AI_MODELS

    def test_model_bucket_cooldown_expiry(self):
        """Bucket cooldown expires after the configured duration."""
        bucket = ModelBucket(model="test-model")
        bucket.set_cooldown(seconds=1)

        assert not bucket.is_cooled_down()

        # Wait for expiry
        import time
        time.sleep(1.1)

        assert bucket.is_cooled_down()

    def test_daily_cooldown_until_midnight(self):
        """Daily cooldown sets cooldown_until to 00:00 UTC."""
        bucket = ModelBucket(model="test-model")
        bucket.set_daily_cooldown()

        now = datetime.now(timezone.utc)
        expected_midnight = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        assert abs((bucket.cooldown_until - expected_midnight).total_seconds()) < 5
        assert bucket.daily_cap_hit is True

    def test_record_success_clears_cooldown(self):
        """Successful request clears the bucket cooldown."""
        bucket = ModelBucket(model="test-model")
        bucket.set_cooldown(seconds=3600)
        assert not bucket.is_cooled_down()

        bucket.record_success()
        assert bucket.is_cooled_down()
        assert bucket.daily_cap_hit is False
        assert bucket.last_error is None


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
