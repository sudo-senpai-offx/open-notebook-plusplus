"""
Cloud/Local Fallback Service for ON++.

Orchestrates the provider fallback chain:
1. Cloud providers first (deepseek-web -> duck-ai -> google-ai-mode)
2. Ollama as local fallback when ALL cloud providers fail
3. Proactive 429 handling - skip rate-limited providers immediately
4. No-internet fast path - skip all cloud providers, go straight to Ollama
5. User-configurable: allow_local_processing gate for local fallback
6. Aggressive model management: ensure-loaded before use, unload after

Design principles:
- Cloud-first: users get the best cloud models when online
- Local fallback: seamless transition to Ollama when cloud is unavailable
- On-demand: models loaded only when needed, unloaded after use
- Transparent: UI knows which provider handled each request
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from loguru import logger

from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.providers import (
    PROVIDER_AI_HORDE,
    PROVIDER_CLOUDFLARE_WORKERS,
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_DUCK_AI,
    PROVIDER_GEMINI,
    PROVIDER_GOOGLE_AI_MODE,
    PROVIDER_GROQ,
    PROVIDER_NVIDIA,
    PROVIDER_OLLAMA,
    PROVIDER_OPENROUTER,
    PROVIDER_POLLINATIONS,
    ProviderSendResult,
    get_provider_config,
)
from open_notebook.ai.provider_registry import get_provider_registry
from open_notebook.services.ollama_provider import ollama_provider

# Cloud provider priority order (highest first)
# Tier 1: Accountless/apiless (zero-auth) — work out of the box with internet
# Tier 2: Account-dependent but apiless (session cookies) — work when signed in
# Tier 3: API-dependent (requires API key) — user's 6 shortlisted providers
# Tier 4: Local fallback (Ollama) — extreme edge case only, for 3GB devices
CLOUD_PROVIDER_ORDER: list[str] = [
    # Tier 1: Accountless/apiless (zero-config)
    PROVIDER_AI_HORDE,
    PROVIDER_POLLINATIONS,
    # Tier 2: Account-dependent but apiless (session cookies)
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_DUCK_AI,
    PROVIDER_GOOGLE_AI_MODE,
    # Tier 3: API-dependent (requires API key) — 5 shortlisted providers
    PROVIDER_OPENROUTER,
    PROVIDER_GROQ,
    PROVIDER_CLOUDFLARE_WORKERS,
    PROVIDER_NVIDIA,
    PROVIDER_GEMINI,
]


@dataclass
class FallbackAttempt:
    """Record of a single provider attempt during fallback."""

    provider_id: str
    success: bool
    error: Optional[str] = None
    rate_limited: bool = False
    manual_login_required: bool = False
    latency_ms: float = 0.0


@dataclass
class FallbackResult:
    """Result of the complete cloud/local fallback chain."""

    send_result: Optional[ProviderSendResult] = None
    used_provider: Optional[str] = None
    used_model: Optional[str] = None
    attempts: list[FallbackAttempt] = field(default_factory=list)
    cloud_exhausted: bool = False
    local_fallback_used: bool = False
    error: Optional[str] = None


class CloudLocalFallbackService:
    """
    Orchestrates cloud-first, local-fallback provider selection.

    Responsibilities:
    - Order providers: cloud first, Ollama last (fallback only)
    - Check provider availability before attempting
    - Proactive 429: skip rate-limited providers immediately
    - No-internet fast path: skip cloud, go straight to Ollama
    - Aggressive model management for Ollama (ensure-loaded, unload after)
    - Aggregate errors from all failed providers
    """

    def __init__(self) -> None:
        self._ollama_ensure_lock = asyncio.Lock()

    async def _try_provider(
        self,
        provider_id: str,
        model_name: Optional[str],
        message: str,
        *,
        session_id: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[list[str]] = None,
        timeout: float = 120.0,
        pc_fallback: bool = False,
        internet_available: bool = True,
    ) -> tuple[Optional[ProviderSendResult], Optional[str], bool]:
        """
        Try sending via a single provider with retries.

        Returns (result, error, skip_fallback):
        - result: ProviderSendResult if successful, None otherwise
        - error: error message if failed, None otherwise
        - skip_fallback: True if this provider's failure means we should
          skip to the next provider immediately (rate-limited, login required)
        """
        provider = get_provider_registry().get(provider_id)
        if provider is None:
            return None, f"Provider '{provider_id}' is not registered.", False

        if not await provider.is_available():
            return (
                None,
                f"Provider '{provider_id}' is not available "
                f"(credentials not configured).",
                False,
            )

        provider_backoff = 5.0
        for attempt in range(1, 11):
            if not internet_available:
                return None, "No internet connectivity", False

            try:
                send_result = await provider.send_message(
                    message=message,
                    session_id=session_id,
                    thinking_enabled=thinking_enabled,
                    ref_file_ids=ref_file_ids,
                    timeout=timeout,
                    model=model_name,
                )

                if send_result.ok:
                    return send_result, None, False

                error_msg = send_result.error or "provider returned error"

                if send_result.rate_limited:
                    # Proactive 429 - skip to next provider immediately
                    return None, error_msg, True

                if send_result.manual_login_required:
                    # User needs to re-auth - skip to next provider
                    return None, error_msg, True

                # Transient error - retry with backoff
                logger.warning(
                    f"Provider '{provider_id}' send failed "
                    f"(attempt {attempt}/10): {error_msg}"
                )
                await asyncio.sleep(min(provider_backoff, 60.0))
                provider_backoff = min(provider_backoff * 2, 60.0)

            except Exception as exc:  # noqa: BLE001
                error_msg = str(exc)
                logger.warning(
                    f"Provider '{provider_id}' send failed "
                    f"(attempt {attempt}/10): {error_msg}"
                )
                await asyncio.sleep(min(provider_backoff, 60.0))
                provider_backoff = min(provider_backoff * 2, 60.0)

        return None, "Provider failed after retries", False

    async def send_with_fallback(
        self,
        *,
        session_id: str,
        message: str,
        model_override: Optional[str] = None,
        thinking_enabled: bool = False,
        ref_file_ids: Optional[list[str]] = None,
        timeout: float = 120.0,
        pc_fallback: bool = False,
        internet_available: bool = True,
        feature: str = "chat",
    ) -> FallbackResult:
        """
        Send a message with cloud-first, local-fallback routing.

        Returns a FallbackResult with the successful result (if any) and
        full attempt history for diagnostics.

        Args:
            feature: Feature name for fine-grained local fallback control.
                     Checks local_fallback_by_feature[feature] if set,
                     otherwise falls back to allow_local_processing.
        """
        result = FallbackResult()

        # --- Resolve requested provider and model ---
        from open_notebook.ai.regulated_pipeline import _resolve_provider_and_model

        requested_provider_id, requested_model = _resolve_provider_and_model(
            model_override
        )

        # --- Get processing flags for local processing gate ---
        flags = await ProcessingFlags.get_instance()
        allow_local = flags.allow_local_processing

        # Fine-grained per-feature local fallback override.
        # If the feature is explicitly configured, use that; otherwise use
        # the global allow_local_processing flag.
        feature_allow_local = flags.local_fallback_by_feature.get(feature, allow_local)

        # --- Build cloud provider chain (requested first, then others) ---
        cloud_providers: list[str] = []
        if requested_provider_id and requested_provider_id != PROVIDER_OLLAMA:
            cloud_providers.append(requested_provider_id)
        for p in CLOUD_PROVIDER_ORDER:
            if p not in cloud_providers:
                cloud_providers.append(p)

        # --- Determine model for each provider ---
        def _model_for_provider(provider_id: str) -> Optional[str]:
            if requested_model and (
                not requested_provider_id
                or provider_id == requested_provider_id
            ):
                return requested_model
            cfg = get_provider_config(provider_id)
            return cfg.default_model if cfg else None

        # --- Phase 1: Try all cloud providers first ---
        cloud_success = False
        for attempt_provider_id in cloud_providers:
            attempt_model = _model_for_provider(attempt_provider_id)
            start_time = time.monotonic()

            send_result, error, skip_fallback = await self._try_provider(
                provider_id=attempt_provider_id,
                model_name=attempt_model,
                message=message,
                session_id=session_id,
                thinking_enabled=thinking_enabled,
                ref_file_ids=ref_file_ids,
                timeout=timeout,
                pc_fallback=pc_fallback,
                internet_available=internet_available,
            )

            latency_ms = (time.monotonic() - start_time) * 1000

            if send_result and send_result.ok:
                # Success!
                result.send_result = send_result
                result.used_provider = attempt_provider_id
                result.used_model = attempt_model
                result.attempts.append(
                    FallbackAttempt(
                        provider_id=attempt_provider_id,
                        success=True,
                        latency_ms=latency_ms,
                    )
                )
                cloud_success = True
                break

            # Record the failure
            result.attempts.append(
                FallbackAttempt(
                    provider_id=attempt_provider_id,
                    success=False,
                    error=error or "provider failed",
                    rate_limited=skip_fallback and "rate limited" in (error or ""),
                    manual_login_required=skip_fallback
                    and "login" in (error or ""),
                    latency_ms=latency_ms,
                )
            )

            if skip_fallback and internet_available:
                # Rate-limited or login required - try next cloud provider
                continue

        result.cloud_exhausted = not cloud_success

        # --- Phase 2: Local fallback (Ollama) ---
        if not cloud_success:
            if feature_allow_local:
                logger.info(
                    "All cloud providers exhausted. Falling back to Ollama (local)."
                )
                result.local_fallback_used = True

                # Ensure Ollama model is loaded (pulls if missing)
                ollama_model = requested_model or "llama3.2:1b-instruct-q2_k"
                try:
                    async with self._ollama_ensure_lock:
                        load_result = await ollama_provider.ensure_model_loaded(
                            ollama_model, auto_pull=True
                        )

                    if load_result["status"] in ("loaded", "already_pulled"):
                        send_result = await ollama_provider.send_message(
                            message=message,
                            session_id=session_id,
                            thinking_enabled=thinking_enabled,
                            ref_file_ids=ref_file_ids,
                            timeout=timeout,
                            model=ollama_model,
                        )

                        if send_result.ok:
                            result.send_result = send_result
                            result.used_provider = PROVIDER_OLLAMA
                            result.used_model = ollama_model
                            result.attempts.append(
                                FallbackAttempt(
                                    provider_id=PROVIDER_OLLAMA,
                                    success=True,
                                    latency_ms=0.0,
                                )
                            )
                        else:
                            result.error = (
                                send_result.error or "Ollama returned error"
                            )
                            result.attempts.append(
                                FallbackAttempt(
                                    provider_id=PROVIDER_OLLAMA,
                                    success=False,
                                    error=result.error,
                                )
                            )
                    else:
                        result.error = (
                            f"Ollama model not available: "
                            f"{load_result.get('error', 'unknown')}"
                        )
                        result.attempts.append(
                            FallbackAttempt(
                                provider_id=PROVIDER_OLLAMA,
                                success=False,
                                error=result.error,
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    result.error = str(exc)
                    result.attempts.append(
                        FallbackAttempt(
                            provider_id=PROVIDER_OLLAMA,
                            success=False,
                            error=str(exc),
                        )
                    )
            else:
                result.error = (
                    "Local processing is disabled. "
                    "Enable 'Allow local processing' in Settings to use "
                    "Ollama when cloud providers are unavailable."
                )

        # --- Final error if all failed ---
        if not result.send_result or not result.send_result.ok:
            error_parts: list[str] = []
            if result.attempts:
                error_parts.append("Provider attempts:")
                for att in result.attempts:
                    status = "OK" if att.success else "FAIL"
                    err = f" ({att.error})" if att.error else ""
                    rate = " [rate-limited]" if att.rate_limited else ""
                    login = " [login required]" if att.manual_login_required else ""
                    error_parts.append(
                        f"  {att.provider_id}: {status}{err}{rate}{login}"
                    )
            if result.error:
                error_parts.append(f"Final: {result.error}")

            result.error = "\n".join(error_parts) or "All providers unavailable"

        return result


# Module-level singleton
cloud_local_fallback = CloudLocalFallbackService()
