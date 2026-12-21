"""
Duck.ai provider implementation.

Supports two integration methods:
1. p2d-duck (PyPI sync client) — auto-retry on challenge failures, no API key
2. OpenAI-compatible wrapper server (DUCK_AI_URL) — e.g. pavnxet/duckai-api or amirkabiri/duckai

No Playwright/CDP — lightweight wrappers only.

6 zero-auth models treated as independent rate buckets on a single anonymous
session: claude-haiku-4-5, mistral-small-4, gpt-6-luna, gpt-5-4-mini,
gpt-oss-120b, gemma-4-31b.

Per-model bucket rotation:
- On HTTP 429 from a specific model, cool down ONLY that model bucket
  (15-minute backoff, or until 00:00 UTC if a daily cap is indicated).
- Rotate to the next healthy Duck.ai model before escalating to NVIDIA NIM
  (38 RPM free tier).
- Only fail over to NVIDIA NIM when all 6 Duck.ai buckets are cooling down.

Session series continuation: Duck.ai is anonymous (no retention on browser
close), so ON++ uses session series — new continuation sessions when context
is full.
"""

from __future__ import annotations

import asyncio
import importlib.util
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.providers import (
    DEFAULT_DUCK_AI_MODEL,
    DEFAULT_DUCK_AI_MODELS,
    PROVIDER_DUCK_AI,
    BaseProvider,
    ProviderConfig,
    ProviderSendResult,
)

# ── Constants ──────────────────────────────────────────────────────────────

# Default cooldown when a model bucket hits HTTP 429 (15 minutes).
MODEL_COOLDOWN_SECONDS = 15 * 60

# Midnight UTC cooldown: if a daily cap is indicated, cool down until 00:00 UTC.
DAILY_COOLDOWN_HOURS = 24

# All 6 Duck.ai zero-auth models as separate rate buckets.
DUCK_AI_MODELS: List[str] = list(DEFAULT_DUCK_AI_MODELS)


@dataclass
class ModelBucket:
    """Per-model rate bucket state for Duck.ai rotation."""

    model: str
    cooldown_until: Optional[datetime] = None
    daily_cap_hit: bool = False
    request_count: int = 0
    last_error: Optional[str] = None

    def is_cooled_down(self) -> bool:
        """True if the bucket is not in cooldown (or cooldown has expired)."""
        if self.cooldown_until is None:
            return True
        return datetime.now(timezone.utc) >= self.cooldown_until

    def set_cooldown(self, seconds: int = MODEL_COOLDOWN_SECONDS) -> None:
        """Mark this bucket cooling down for `seconds`."""
        self.cooldown_until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        self.last_error = "rate_limited"

    def set_daily_cooldown(self) -> None:
        """Mark this bucket cooling down until 00:00 UTC (daily cap)."""
        now = datetime.now(timezone.utc)
        tomorrow = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        self.cooldown_until = tomorrow
        self.daily_cap_hit = True
        self.last_error = "daily_cap"

    def record_success(self) -> None:
        """Record a successful request on this bucket."""
        self.request_count += 1
        # Clear cooldown on success — the bucket is healthy again.
        self.cooldown_until = None
        self.daily_cap_hit = False
        self.last_error = None


class DuckAIProvider(BaseProvider):
    """Duck.ai provider: per-model bucket rotation on a single anonymous session."""

    def __init__(self, config: ProviderConfig):
        super().__init__(PROVIDER_DUCK_AI, config)
        # Per-model rate buckets: {model_name: ModelBucket}
        self._buckets: Dict[str, ModelBucket] = {
            model: ModelBucket(model=model) for model in DUCK_AI_MODELS
        }
        # Current rotation index for round-robin across healthy buckets.
        self._rotation_index: int = 0

    # ------------------------------------------------------------------
    # Per-model bucket management
    # ------------------------------------------------------------------

    def _get_bucket(self, model: str) -> ModelBucket:
        """Get or create a rate bucket for a model."""
        if model not in self._buckets:
            self._buckets[model] = ModelBucket(model=model)
        return self._buckets[model]

    def _get_healthy_buckets(self) -> List[ModelBucket]:
        """Return all buckets that are not currently in cooldown."""
        return [b for b in self._buckets.values() if b.is_cooled_down()]

    def _all_buckets_cooled_down(self) -> bool:
        """True if every Duck.ai model bucket is in cooldown."""
        return all(not b.is_cooled_down() for b in self._buckets.values())

    def _select_next_model(self, preferred: Optional[str] = None) -> Optional[str]:
        """Select the next healthy Duck.ai model for rotation.

        Prefers `preferred` if healthy, otherwise round-robins through
        healthy buckets. Returns None if all buckets are cooled down.
        """
        healthy = self._get_healthy_buckets()
        if not healthy:
            return None

        # Try the preferred model first if it's healthy.
        if preferred:
            pref_bucket = self._get_bucket(preferred)
            if pref_bucket.is_cooled_down():
                return preferred

        # Round-robin starting from the current rotation index.
        healthy_models = [b.model for b in healthy]
        n = len(healthy_models)
        for offset in range(n):
            idx = (self._rotation_index + offset) % n
            model = healthy_models[idx]
            self._rotation_index = (idx + 1) % n
            return model

        return None

    def _mark_bucket_cooled_down(self, model: str, daily_cap: bool = False) -> None:
        """Mark a specific model bucket as cooling down."""
        bucket = self._get_bucket(model)
        if daily_cap:
            bucket.set_daily_cooldown()
            logger.warning(
                f"Duck.ai model {model} daily cap hit — cooling down until 00:00 UTC"
            )
        else:
            bucket.set_cooldown()
            logger.warning(
                f"Duck.ai model {model} rate limited — cooling down for "
                f"{MODEL_COOLDOWN_SECONDS}s"
            )

    def _record_bucket_success(self, model: str) -> None:
        """Record a successful request on a model bucket."""
        bucket = self._get_bucket(model)
        bucket.record_success()

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------

    async def is_available(self) -> bool:
        """Duck.ai is available if any model bucket is healthy and
        p2d-duck/duck_ai is installed or DUCK_AI_URL is configured."""
        if (
            importlib.util.find_spec("p2d_duck") is not None
            or importlib.util.find_spec("duck_ai") is not None
        ):
            return bool(self._get_healthy_buckets())
        flags = await ProcessingFlags.get_instance()
        return bool(flags.duck_ai_url) and bool(self._get_healthy_buckets())

    # ------------------------------------------------------------------
    # Send message
    # ------------------------------------------------------------------

    async def _send_message_impl(
        self,
        message: str,
        *,
        session_id: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[List[str]] = None,
        timeout: float = 120.0,
        model: Optional[str] = None,
        notebook_id: Optional[str] = None,
        pc_fallback: bool = False,
        hierarchical_summary: Optional[str] = None,
        session_ttl_hours: Optional[int] = None,
    ) -> ProviderSendResult:
        """Send a message to Duck.ai with per-model bucket rotation.

        On HTTP 429 from a model, cools down only that bucket and rotates
        to the next healthy Duck.ai model. Only escalates to NVIDIA NIM
        (signaled by the caller via the routing layer) when all 6 buckets
        are cooling down.
        """
        # Determine the model to use.
        preferred_model = model or await self._get_default_model()

        # Proactive rate limit check (provider-level).
        rate_limit_error = await self._check_rate_limit()
        if rate_limit_error:
            return ProviderSendResult(
                ok=False,
                error=rate_limit_error,
                rate_limited=True,
                used_provider=self.provider_id,
            )

        # Select a healthy model bucket.
        selected_model = self._select_next_model(preferred=preferred_model)
        if selected_model is None:
            # All 6 Duck.ai buckets are cooling down — fail over to NVIDIA NIM.
            return ProviderSendResult(
                ok=False,
                error=(
                    "Duck.ai all 6 model buckets are cooling down "
                    "(rate limited / daily cap). Failing over to NVIDIA NIM."
                ),
                rate_limited=True,
                used_provider=self.provider_id,
            )

        model_name = selected_model

        # Try p2d-duck/duck_ai first (sync client, run in thread).
        if (
            importlib.util.find_spec("p2d_duck") is not None
            or importlib.util.find_spec("duck_ai") is not None
        ):
            try:
                response_text = await asyncio.to_thread(
                    self._p2d_duck_send, message, model_name
                )
                self._record_bucket_success(model_name)
                return ProviderSendResult(
                    ok=True,
                    response=response_text,
                    session_id=session_id,
                    used_provider=self.provider_id,
                    ref_file_ids=ref_file_ids or [],
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"p2d-duck failed for model {model_name}: {exc}")
                # Check if the error indicates a rate limit / 429.
                exc_str = str(exc).lower()
                if "429" in exc_str or "rate limit" in exc_str:
                    self._mark_bucket_cooled_down(model_name, daily_cap=False)
                    # Retry with the next model (recursive call with different model).
                    return await self._send_message_impl(
                        message=message,
                        session_id=session_id,
                        thinking_enabled=thinking_enabled,
                        ref_file_ids=ref_file_ids,
                        timeout=timeout,
                        model=None,  # Force rotation to next healthy bucket
                        hierarchical_summary=hierarchical_summary,
                        session_ttl_hours=session_ttl_hours,
                    )
                # Non-rate-limit error — try the wrapper fallback below.

        # Fall back to OpenAI-compatible wrapper server.
        flags = await ProcessingFlags.get_instance()
        duck_ai_url = flags.duck_ai_url
        if duck_ai_url:
            try:
                payload: Dict[str, Any] = {
                    "model": model_name,
                    "messages": [{"role": "user", "content": message}],
                }
                base = duck_ai_url.rstrip("/")
                endpoint = (
                    f"{base}/chat/completions"
                    if base.endswith("/v1")
                    else f"{base}/v1/chat/completions"
                )
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(endpoint, json=payload)

                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        message_data = choices[0].get("message", {})
                        self._record_bucket_success(model_name)
                        return ProviderSendResult(
                            ok=True,
                            response=message_data.get("content", ""),
                            session_id=session_id,
                            used_provider=self.provider_id,
                            ref_file_ids=ref_file_ids or [],
                        )
                    return ProviderSendResult(
                        ok=False,
                        error=f"Duck.ai server returned no choices for model {model_name}",
                        used_provider=self.provider_id,
                    )

                if resp.status_code == 429:
                    # Check for daily cap indicator in response headers/body.
                    daily_cap = self._is_daily_cap(resp)
                    self._mark_bucket_cooled_down(model_name, daily_cap=daily_cap)
                    # Rotate to the next healthy Duck.ai model.
                    return await self._send_message_impl(
                        message=message,
                        session_id=session_id,
                        thinking_enabled=thinking_enabled,
                        ref_file_ids=ref_file_ids,
                        timeout=timeout,
                        model=None,  # Force rotation
                        hierarchical_summary=hierarchical_summary,
                        session_ttl_hours=session_ttl_hours,
                    )

                return ProviderSendResult(
                    ok=False,
                    error=f"Duck.ai server returned HTTP {resp.status_code} for model {model_name}",
                    used_provider=self.provider_id,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    f"Duck.ai server request failed for model {model_name}: {exc}"
                )
                return ProviderSendResult(
                    ok=False,
                    error=f"Duck.ai request failed for model {model_name}: {exc}",
                    used_provider=self.provider_id,
                )

        return ProviderSendResult(
            ok=False,
            error=(
                "Duck.ai unavailable: p2d-duck not installed and no "
                "DUCK_AI_URL server configured. Install p2d-duck or set "
                "DUCK_AI_URL in Settings."
            ),
            used_provider=self.provider_id,
        )

    @staticmethod
    def _is_daily_cap(resp: httpx.Response) -> bool:
        """Heuristic: check if a 429 response indicates a daily cap (vs per-minute)."""
        # Check Retry-After header — long delays suggest daily cap.
        retry_after = resp.headers.get("retry-after", "")
        if retry_after:
            try:
                seconds = int(retry_after)
                if seconds > 3600:  # >1 hour suggests daily cap
                    return True
            except ValueError:
                pass
        # Check response body for daily-quota keywords.
        body = resp.text[:500].lower()
        for kw in ["daily", "quota", "limit reached", "exceeded"]:
            if kw in body:
                return True
        return False

    @staticmethod
    def _p2d_duck_send(prompt: str, model: Optional[str]) -> str:
        """Send via p2d-duck/duck_ai sync client (runs in a thread)."""
        try:
            import p2d_duck  # type: ignore

            client = p2d_duck.Client()
            if model:
                response = client.chat(prompt, model=model)
            else:
                response = client.chat(prompt)
        except ImportError:
            import duck_ai as duck_ai_module  # type: ignore

            client = duck_ai_module.DuckChat()
            if model:
                response = client.ask(prompt, model=model)
            else:
                response = client.ask(prompt)
        return response.text if hasattr(response, "text") else str(response)

    async def _get_default_model(self) -> str:
        """Get the default Duck.ai model from ProcessingFlags."""
        from open_notebook.ai.models import ProcessingFlags  # noqa: PLC0415

        flags = await ProcessingFlags.get_instance()
        return flags.duck_ai_default_model or DEFAULT_DUCK_AI_MODEL

    # ------------------------------------------------------------------
    # Bucket diagnostics
    # ------------------------------------------------------------------

    def get_bucket_states(self) -> Dict[str, Dict[str, Any]]:
        """Return the current state of all model buckets (for diagnostics)."""
        now = datetime.now(timezone.utc)
        return {
            model: {
                "cooled_down": bucket.is_cooled_down(),
                "cooldown_until": bucket.cooldown_until.isoformat()
                if bucket.cooldown_until
                else None,
                "daily_cap_hit": bucket.daily_cap_hit,
                "request_count": bucket.request_count,
                "last_error": bucket.last_error,
                "seconds_remaining": max(
                    0, int((bucket.cooldown_until - now).total_seconds())
                )
                if bucket.cooldown_until
                else 0,
            }
            for model, bucket in self._buckets.items()
        }

    async def upload_attachment(self, file_path: str) -> Optional[str]:
        """Duck.ai supports images and PDFs only via vision-capable models.
        Direct upload not yet implemented via wrapper — use ON++ preprocessor.
        """
        logger.warning(
            "Duck.ai attachment upload not yet implemented via wrapper. "
            "Use ON++ preprocessor for context feeding."
        )
        return None

    async def delete_session(self, session_id: str) -> bool:
        """Delete a Duck.ai session (best effort — anonymous, no server-side delete)."""
        logger.info(f"Duck.ai session deletion is automatic (anonymous): {session_id}")
        return True

    def get_credentials(self) -> Dict[str, Any]:
        """Return provider-specific credentials for diagnostics."""
        return {
            "provider": self.provider_id,
            "p2d_duck_available": importlib.util.find_spec("p2d_duck") is not None
            or importlib.util.find_spec("duck_ai") is not None,
            "has_duck_ai_url": False,
            "bucket_states": self.get_bucket_states(),
        }
