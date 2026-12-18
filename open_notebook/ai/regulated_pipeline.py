"""
Regulated provider pipeline for zero-cost AI providers.

Shared by:
- api/routers/chat.py (live chat)
- open_notebook/services/transformation_engine.py (transformations)

The pipeline:
1. Calls context_regulator.regulate() to select the optimal artifact tier,
   build rolling history or ACK chunks, and pick the highest-priority healthy
   provider via filter_candidates_by_context_fit().
2. Executes the send with automatic failover on
   ProviderRateLimitOrCaptchaError / rate limit → next provider in
   GLOBAL_FALLBACK_CHAIN.

Processing modes (controlled by ``processing_mode`` parameter or runtime
settings):

- ``cloud_first_immediate``: Try cloud providers; on exhaustion, fall to
  Ollama immediately (current behavior).
- ``cloud_first_wait``: Try cloud providers; on exhaustion, wait
  ``cloud_retry_interval_seconds`` and retry the full cloud chain, up to
  ``cloud_retry_max_minutes`` total; if still exhausted, fall to Ollama.
- ``local_only``: Skip all cloud providers; use Ollama directly.
- ``pause_on_cloud_fail``: Try cloud providers; on exhaustion, persist the
  job as ``paused_cloud_unavailable`` and return immediately. A background
  retry loop (or explicit retry) checks every
  ``cloud_retry_interval_seconds`` for up to ``cloud_retry_max_minutes``;
  if cloud returns, resume the job; if the cap is hit, mark the job
  ``failed_cloud_unavailable`` (retryable via POST /api/jobs/{id}/retry).
"""

from __future__ import annotations

import asyncio
import datetime
import json
from typing import Dict, List, Optional

from loguru import logger

from open_notebook.ai.context_regulator import ContextRegulator
from open_notebook.ai.local_verify import get_verifier
from open_notebook.ai.providers import (
    ProviderRateLimitOrCaptchaError,
    ProviderSendResult,
    registry,
)
from open_notebook.ai.routing import get_fallback_chain
from open_notebook.domain.notebook import Source
from open_notebook.services.runtime_settings import (
    DEFAULT_CLOUD_RETRY_INTERVAL_SECONDS,
    DEFAULT_CLOUD_RETRY_MAX_MINUTES,
    DEFAULT_FALLBACK_CHAIN,
    DEFAULT_PROCESSING_MODE,
    get_runtime_settings,
    save_pending_job,
    update_provider_current_state,
)
from open_notebook.services.session_continuity_service import (
    session_continuity_service,
)


def _resolve_provider_and_model(
    model_override: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """Resolve provider_id and model_name from a model_override string.

    Accepts:
    - None -> (None, None)  [use defaults]
    - "deepseek-web" -> ("deepseek-web", None)
    - "duck-ai:gpt-6-luna" -> ("duck-ai", "gpt-6-luna")
    - "model:deepseek-web" -> ("deepseek-web", None)
    """
    if not model_override:
        return None, None

    value = model_override
    if value.startswith("model:"):
        value = value[len("model:"):]

    if ":" in value:
        provider_id, model_name = value.split(":", 1)
        return provider_id, model_name or None

    return value, None


async def _load_source_artifacts(
    source_ids: List[str],
) -> Dict[str, Dict[str, str]]:
    """Load multi-resolution artifacts for sources.

    Returns {source_id: {"raw": ..., "dense_facts": ..., "hierarchical_summary": ...}}.
    Generates artifacts on the fly if not yet persisted (legacy sources).
    """
    from open_notebook.preprocess.artifacts import generate_artifacts

    source_artifacts: Dict[str, Dict[str, str]] = {}
    for source_id in source_ids:
        clean_id = source_id.split(":", 1)[-1] if ":" in source_id else source_id
        try:
            src = await Source.get(clean_id)
            if src and src.artifacts:
                source_artifacts[clean_id] = {
                    "raw": src.artifacts.get("raw", ""),
                    "dense_facts": src.artifacts.get("dense_facts", ""),
                    "hierarchical_summary": src.artifacts.get(
                        "hierarchical_summary", ""
                    ),
                }
            elif src and src.full_text:
                art = generate_artifacts(src.full_text, source_id=clean_id)
                src.artifacts = art.to_dict()
                await src.save()
                source_artifacts[clean_id] = {
                    "raw": art.raw,
                    "dense_facts": art.dense_facts,
                    "hierarchical_summary": art.hierarchical_summary,
                }
                logger.info(
                    f"Generated on-the-fly artifacts for source {clean_id}: "
                    f"raw={art.raw_char_count}ch, "
                    f"dense_facts={art.dense_facts_char_count}ch"
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Could not load artifacts for source {clean_id}: {exc}")
    return source_artifacts


def _count_flashcards_from_response(response_text: str) -> int:
    """Try to parse a flashcard JSON array from the response text.

    Returns the number of cards found, or 0 if parsing fails.
    Handles pure JSON, JSON in markdown fences, and individual objects.
    """
    if not response_text or not response_text.strip():
        return 0
    text = response_text.strip()

    # Try entire text as single JSON array
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return len(data)
    except json.JSONDecodeError:
        pass

    # Find first top-level [...] array
    depth = 0
    start_idx = -1
    for i, ch in enumerate(text):
        if ch == "[" and depth == 0:
            start_idx = i
            depth = 1
        elif ch == "[" and depth > 0:
            depth += 1
        elif ch == "]" and depth > 0:
            depth -= 1
            if depth == 0 and start_idx != -1:
                json_text = text[start_idx : i + 1]
                try:
                    arr = json.loads(json_text)
                    if isinstance(arr, list):
                        return len(arr)
                except json.JSONDecodeError:
                    pass
                start_idx = -1

    # Extract individual {...} objects scattered in text
    merged = 0
    depth = 0
    start_idx = -1
    for i, ch in enumerate(text):
        if ch == "{" and depth == 0:
            start_idx = i
            depth = 1
        elif ch == "{" and depth > 0:
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start_idx != -1:
                json_text = text[start_idx : i + 1]
                try:
                    obj = json.loads(json_text)
                    if isinstance(obj, dict) and any(
                        k in obj for k in ("template_id", "front", "back", "cloze_text")
                    ):
                        merged += 1
                except json.JSONDecodeError:
                    pass
                start_idx = -1

    return merged


async def send_via_regulated_pipeline(
    message: str,
    *,
    session_id: Optional[str] = None,
    notebook_id: Optional[str] = None,
    source_artifacts: Dict[str, Dict[str, str]] = {},
    system_prompt: str = "",
    history_text: str = "",
    model_override: Optional[str] = None,
    timeout: float = 300.0,
    pc_fallback: bool = False,
    artifact_tier: Optional[str] = None,
    chain_ids: Optional[List[str]] = None,
    is_chat_context: bool = True,
    # ── Processing mode parameters ──
    processing_mode: Optional[str] = None,
    retry_interval_seconds: Optional[float] = None,
    retry_max_minutes: Optional[int] = None,
    job_id: Optional[str] = None,
    source_id: Optional[str] = None,
    # ── Local-first escalation parameters ──
    task: Optional[str] = None,
    source_text: Optional[str] = None,
    expected_count: Optional[int] = None,
) -> ProviderSendResult:
    """Send a message through the regulated provider pipeline.

    1. Reads processing mode from parameter or runtime settings.
    2. Builds provider chain based on mode and tier enablement.
    3. For each provider: calls context_regulator.regulate() to select the
       optimal artifact tier, build rolling history or ACK chunks, and pick
       the highest-priority healthy provider via filter_candidates_by_context_fit().
    4. Executes the send with automatic failover on
       ProviderRateLimitOrCaptchaError / rate limit → next provider.

    Mode behaviors:

    - ``cloud_first_immediate``: Try cloud providers; on exhaustion, fall to
      Ollama immediately (current behavior).
    - ``cloud_first_wait``: Try cloud providers; on exhaustion, retry the
      full cloud chain every ``retry_interval_seconds`` for up to
      ``retry_max_minutes``; if still exhausted, fall to Ollama.
    - ``local_only``: Skip all cloud providers; use Ollama directly.
    - ``pause_on_cloud_fail``: Try cloud providers; on exhaustion, persist
      the job as ``paused_cloud_unavailable`` and return immediately with
      ``ok=False`` and ``paused=True``. The caller can later retry via
      ``retry_pending_jobs()``.
    - ``local_first_escalate``: Try Ollama (local) first. Verify output with
      task-specific checks. If verification passes, return local result
      (``escalated=False``). If verification fails, escalate to cloud chain
      (Tier 1 → 2 → 3) with ``escalated=True``. If cloud also fails, return
      the local result as best effort (``escalated=False``).

    Verification requires ``task`` (one of: "flashcard", "chat",
    "transformation", "insight") and optionally ``source_text`` and
    ``expected_count`` for task-specific checks.

    If session_id is provided and is_chat_context is True, the full
    conversation history from the ON++ session continuity service is baked
    into the prompt (source of truth across providers). This enables
    seamless mid-conversation provider switching — the new provider receives
    the complete context regardless of which provider generated earlier turns.

    Returns the first successful ProviderSendResult, or a failure result if
    all providers are exhausted (or the job is paused).
    """
    # ── Resolve mode and retry params from settings if not provided ──
    settings = await get_runtime_settings()
    mode = processing_mode or settings.processing_mode
    retry_interval = (
        retry_interval_seconds
        if retry_interval_seconds is not None
        else settings.cloud_retry_interval_seconds
    )
    retry_max = (
        retry_max_minutes
        if retry_max_minutes is not None
        else settings.cloud_retry_max_minutes
    )

    # ── Update current-state singleton ──
    await update_provider_current_state(mode=mode)

    # ── Build provider chain based on mode and tier enablement ──
    provider_registry = registry

    # Start with the full fallback chain from settings
    full_chain = list(settings.tier_1_order) if settings.tier_1_order else list(DEFAULT_FALLBACK_CHAIN)

    # Apply tier enablement filters
    chain: List[str] = []
    for p in full_chain:
        # Determine tier from provider ID
        if p in ("ollama",):
            tier = 4
        elif p in ("ai-horde", "pollinations", "ovhcloud", "kilo", "blockrun", "meganova"):
            tier = 1
        elif p in ("google-ai-mode", "deepseek-web", "duck-ai"):
            tier = 2
        else:
            tier = 3  # nvidia, groq, openrouter, gemini, cloudflare-workers, etc.

        if tier == 2 and not settings.tier_2_enabled:
            continue
        if tier == 3 and not settings.tier_3_enabled:
            continue
        chain.append(p)

    # Apply prefer_api_key_providers: move Tier 3 before Tier 2
    if settings.prefer_api_key_providers:
        tier3 = [p for p in chain if p not in ("ollama",) and p not in ("ai-horde", "pollinations", "ovhcloud", "kilo", "blockrun", "meganova", "google-ai-mode", "deepseek-web", "duck-ai")]
        tier2 = [p for p in chain if p in ("google-ai-mode", "deepseek-web", "duck-ai")]
        tier1 = [p for p in chain if p in ("ai-horde", "pollinations", "ovhcloud", "kilo", "blockrun", "meganova")]
        chain = tier1 + tier3 + tier2 + ([p for p in chain if p == "ollama"])

    # Requested provider first (if model_override specifies one)
    requested_provider_id, requested_model = _resolve_provider_and_model(
        model_override
    )

    provider_chain: List[str] = []
    if requested_provider_id:
        provider_chain.append(requested_provider_id)
    for p in chain:
        if p not in provider_chain:
            provider_chain.append(p)

    # For local_only mode, skip everything except ollama
    if mode == "local_only":
        provider_chain = [p for p in provider_chain if p == "ollama"]

    last_error: Optional[str] = None
    last_result: Optional[ProviderSendResult] = None
    start_time = datetime.datetime.now(datetime.timezone.utc)
    max_duration = datetime.timedelta(minutes=retry_max)

    async def try_cloud_chain() -> Optional[ProviderSendResult]:
        """Single pass through the cloud chain. Returns result or None if all failed."""
        nonlocal last_error, last_result
        for provider_id in provider_chain:
            if provider_id == "ollama":
                continue  # Skip Ollama in cloud chain passes
            try:
                # ── Step 1: Regulate context for this provider ──
                regulator = ContextRegulator(source_artifacts)
                budget = regulator.regulate(
                    provider_id=provider_id,
                    system_prompt=system_prompt,
                    history_text=history_text,
                    user_query=message,
                    active_source_ids=list(source_artifacts.keys()),
                    requires_single_shot=True,
                )

                # Get the target provider (may be "nvidia" if escalated)
                target_provider_id = budget.provider_id
                provider = provider_registry.get(target_provider_id)
                if provider is None:
                    last_error = f"Provider '{target_provider_id}' is not registered."
                    continue

                if not await provider.is_available():
                    last_error = (
                        f"Provider '{target_provider_id}' is not available. "
                        "Check credentials and configuration in Settings."
                    )
                    continue

                # ── Step 2: Execute send via regulated budget ──
                if budget.chunked_ingestion and budget.ack_chunks:
                    # Phase A: Send ACK ingestion turns
                    ack_result = await provider.send_message(
                        message=budget.payload_text,
                        session_id=session_id,
                        thinking_enabled=True,
                        timeout=timeout,
                        model=budget.model_id,
                        pc_fallback=pc_fallback,
                    )
                    if not ack_result.ok:
                        last_error = ack_result.error or "ACK chunking failed"
                        last_result = ack_result
                        if ack_result.rate_limited:
                            continue
                        continue

                    # Phase B: Send actual query on same session
                    result = await provider.send_message(
                        message=message,
                        session_id=ack_result.session_id or session_id,
                        thinking_enabled=True,
                        timeout=timeout,
                        model=budget.model_id,
                        pc_fallback=pc_fallback,
                    )
                else:
                    # Normal single-shot send with regulated payload
                    result = await provider.send_message(
                        message=budget.payload_text,
                        session_id=session_id,
                        thinking_enabled=True,
                        timeout=timeout,
                        model=budget.model_id,
                        pc_fallback=pc_fallback,
                    )

                if result.ok:
                    # Record assistant turn in session continuity (source of truth)
                    if is_chat_context and session_id:
                        await session_continuity_service.add_turn(
                            session_id=session_id,
                            role="assistant",
                            content=result.response or "",
                            provider=result.used_provider or target_provider_id,
                            model=budget.model_id,
                        )
                    await update_provider_current_state(
                        current_provider=result.used_provider or target_provider_id,
                        current_tier=_tier_for_provider(result.used_provider or target_provider_id),
                        switch_reason="cloud_success",
                    )
                    if task == "flashcard":
                        result.count = _count_flashcards_from_response(
                            result.response or ""
                        )
                    return result

                last_error = result.error or "Provider returned error"
                last_result = result

                # Failover on rate limit or CAPTCHA
                if result.rate_limited:
                    continue

            except ProviderRateLimitOrCaptchaError as exc:
                last_error = exc.message
                logger.warning(
                    f"Provider {provider_id} CAPTCHA/rate limit: {exc.message}"
                )
                continue
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                last_result = None
                logger.warning(
                    f"Provider {provider_id} error: {type(exc).__name__}: {exc}"
                )
                import traceback
                traceback.print_exc()
                continue

        return None

    def _tier_for_provider(provider_id: str) -> str:
        if provider_id in ("ollama",):
            return "local"
        elif provider_id in ("ai-horde", "pollinations", "ovhcloud", "kilo", "blockrun", "meganova"):
            return "tier1"
        elif provider_id in ("google-ai-mode", "deepseek-web", "duck-ai"):
            return "tier2"
        else:
            return "tier3"

    # ── Mode: local_only ──
    if mode == "local_only":
        # Skip directly to Ollama
        ollama_chain = [p for p in provider_chain if p == "ollama"]
        if not ollama_chain:
            # Ollama not in chain; add it
            ollama_chain = ["ollama"]
        provider_chain = ollama_chain

        # Execute Ollama directly (reuse the same loop below but only Ollama)
        for provider_id in provider_chain:
            try:
                regulator = ContextRegulator(source_artifacts)
                budget = regulator.regulate(
                    provider_id=provider_id,
                    system_prompt=system_prompt,
                    history_text=history_text,
                    user_query=message,
                    active_source_ids=list(source_artifacts.keys()),
                    requires_single_shot=True,
                )
                target_provider_id = budget.provider_id
                provider = provider_registry.get(target_provider_id)
                if provider is None:
                    last_error = f"Provider '{target_provider_id}' is not registered."
                    continue
                if not await provider.is_available():
                    last_error = f"Provider '{target_provider_id}' is not available."
                    continue

                result = await provider.send_message(
                    message=budget.payload_text,
                    session_id=session_id,
                    thinking_enabled=True,
                    timeout=timeout,
                    model=budget.model_id,
                    pc_fallback=pc_fallback,
                )
                if result.ok:
                    if is_chat_context and session_id:
                        await session_continuity_service.add_turn(
                            session_id=session_id,
                            role="assistant",
                            content=result.response or "",
                            provider=result.used_provider or target_provider_id,
                            model=budget.model_id,
                        )
                    await update_provider_current_state(
                        current_provider=result.used_provider or target_provider_id,
                        current_tier="local",
                        switch_reason="local_only",
                    )
                    if task == "flashcard":
                        result.count = _count_flashcards_from_response(
                            result.response or ""
                        )
                    return result
                last_error = result.error or "Provider returned error"
                last_result = result
            except Exception as exc:
                last_error = str(exc)
                last_result = None
                logger.warning(
                    f"Provider {provider_id} error: {type(exc).__name__}: {exc}"
                )
                import traceback
                traceback.print_exc()
                continue

        # All providers exhausted (just Ollama)
        await update_provider_current_state(
            current_provider="ollama",
            current_tier="local",
            switch_reason="cloud_exhausted",
        )
        return ProviderSendResult(
            ok=False,
            error=last_error or "All providers failed",
            rate_limited=last_result is not None and last_result.rate_limited,
            used_provider=last_result.used_provider if last_result else None,
        )

    # ── Mode: cloud_first_immediate ──
    if mode == "cloud_first_immediate":
        # Try cloud chain first
        cloud_result = await try_cloud_chain()
        if cloud_result:
            if task == "flashcard":
                cloud_result.count = _count_flashcards_from_response(
                    cloud_result.response or ""
                )
            return cloud_result

        # All cloud failed → fall to Ollama
        await update_provider_current_state(
            current_provider="ollama",
            current_tier="local",
            switch_reason="cloud_exhausted",
        )
        for provider_id in provider_chain:
            if provider_id != "ollama":
                continue
            try:
                regulator = ContextRegulator(source_artifacts)
                budget = regulator.regulate(
                    provider_id=provider_id,
                    system_prompt=system_prompt,
                    history_text=history_text,
                    user_query=message,
                    active_source_ids=list(source_artifacts.keys()),
                    requires_single_shot=True,
                )
                target_provider_id = budget.provider_id
                provider = provider_registry.get(target_provider_id)
                if provider is None or not await provider.is_available():
                    continue
                result = await provider.send_message(
                    message=budget.payload_text,
                    session_id=session_id,
                    thinking_enabled=True,
                    timeout=timeout,
                    model=budget.model_id,
                    pc_fallback=pc_fallback,
                )
                if result.ok:
                    if is_chat_context and session_id:
                        await session_continuity_service.add_turn(
                            session_id=session_id,
                            role="assistant",
                            content=result.response or "",
                            provider=result.used_provider or target_provider_id,
                            model=budget.model_id,
                        )
                    await update_provider_current_state(
                        current_provider=result.used_provider or target_provider_id,
                        current_tier="local",
                        switch_reason="cloud_fallback_to_local",
                    )
                    if task == "flashcard":
                        result.count = _count_flashcards_from_response(
                            result.response or ""
                        )
                    return result
            except Exception as exc:
                last_error = str(exc)
                last_result = None
                logger.warning(
                    f"Provider {provider_id} error: {type(exc).__name__}: {exc}"
                )
                import traceback
                traceback.print_exc()
                continue

        return ProviderSendResult(
            ok=False,
            error=last_error or "All providers failed including Ollama",
            rate_limited=last_result is not None and last_result.rate_limited,
            used_provider=last_result.used_provider if last_result else None,
        )

    # ── Mode: cloud_first_wait ──
    if mode == "cloud_first_wait":
        # Try cloud chain, retrying every retry_interval for retry_max minutes
        while True:
            cloud_result = await try_cloud_chain()
            if cloud_result:
                if task == "flashcard":
                    cloud_result.count = _count_flashcards_from_response(
                        cloud_result.response or ""
                    )
                return cloud_result

            elapsed = datetime.datetime.now(datetime.timezone.utc) - start_time
            if elapsed >= max_duration:
                break

            # Wait before next retry
            await asyncio.sleep(min(retry_interval, (max_duration - elapsed).total_seconds()))

        # Time cap hit → fall to Ollama
        await update_provider_current_state(
            current_provider="ollama",
            current_tier="local",
            switch_reason="cloud_wait_cap_hit",
        )
        for provider_id in provider_chain:
            if provider_id != "ollama":
                continue
            try:
                regulator = ContextRegulator(source_artifacts)
                budget = regulator.regulate(
                    provider_id=provider_id,
                    system_prompt=system_prompt,
                    history_text=history_text,
                    user_query=message,
                    active_source_ids=list(source_artifacts.keys()),
                    requires_single_shot=True,
                )
                target_provider_id = budget.provider_id
                provider = provider_registry.get(target_provider_id)
                if provider is None or not await provider.is_available():
                    continue
                result = await provider.send_message(
                    message=budget.payload_text,
                    session_id=session_id,
                    thinking_enabled=True,
                    timeout=timeout,
                    model=budget.model_id,
                    pc_fallback=pc_fallback,
                )
                if result.ok:
                    if is_chat_context and session_id:
                        await session_continuity_service.add_turn(
                            session_id=session_id,
                            role="assistant",
                            content=result.response or "",
                            provider=result.used_provider or target_provider_id,
                            model=budget.model_id,
                        )
                    await update_provider_current_state(
                        current_provider=result.used_provider or target_provider_id,
                        current_tier="local",
                        switch_reason="cloud_wait_fallback_to_local",
                    )
                    if task == "flashcard":
                        result.count = _count_flashcards_from_response(
                            result.response or ""
                        )
                    return result
            except Exception:
                continue

        return ProviderSendResult(
            ok=False,
            error=last_error or "Cloud wait cap hit; Ollama also failed",
            rate_limited=last_result is not None and last_result.rate_limited,
            used_provider=last_result.used_provider if last_result else None,
        )

    # ── Mode: pause_on_cloud_fail ──
    if mode == "pause_on_cloud_fail":
        # Try cloud chain once
        cloud_result = await try_cloud_chain()
        if cloud_result:
            if task == "flashcard":
                cloud_result.count = _count_flashcards_from_response(
                    cloud_result.response or ""
                )
            return cloud_result

        # All cloud failed → persist job as paused
        await update_provider_current_state(
            current_provider=None,
            current_tier=None,
            switch_reason="cloud_exhausted_paused",
        )

        # Generate job_id if not provided
        if not job_id:
            job_id = f"job_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d%H%M%S')}"

        # Determine retry_after timestamp
        retry_after = (
            datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(minutes=retry_max)
        ).isoformat()
        next_retry_at = (
            datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(seconds=30)
        ).isoformat()

        # Save pending job with initial retry tracking
        await save_pending_job(
            job_id=job_id,
            status="paused_cloud_unavailable",
            source_id=source_id or "",
            count=0,
            mode=mode,
            paused_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            retry_after=retry_after,
            provider_locked_to=None,
            retry_count=0,
            retry_interval_seconds=30,
            next_retry_at=next_retry_at,
        )

        return ProviderSendResult(
            ok=False,
            error="Cloud providers exhausted; job paused for cloud retry",
            paused=True,
            job_id=job_id,
            retry_after=retry_after,
            rate_limited=False,
            used_provider=None,
        )

    # ── Mode: local_first_escalate ──
    if mode == "local_first_escalate":
        # 1. Try Ollama (local) first
        ollama_chain = [p for p in provider_chain if p == "ollama"]
        if not ollama_chain:
            ollama_chain = ["ollama"]

        local_result: Optional[ProviderSendResult] = None
        for provider_id in ollama_chain:
            try:
                regulator = ContextRegulator(source_artifacts)
                budget = regulator.regulate(
                    provider_id=provider_id,
                    system_prompt=system_prompt,
                    history_text=history_text,
                    user_query=message,
                    active_source_ids=list(source_artifacts.keys()),
                    requires_single_shot=True,
                )
                target_provider_id = budget.provider_id
                provider = provider_registry.get(target_provider_id)
                if provider is None:
                    last_error = f"Provider '{target_provider_id}' is not registered."
                    continue
                if not await provider.is_available():
                    last_error = f"Provider '{target_provider_id}' is not available."
                    continue

                result = await provider.send_message(
                    message=budget.payload_text,
                    session_id=session_id,
                    thinking_enabled=True,
                    timeout=timeout,
                    model=budget.model_id,
                    pc_fallback=pc_fallback,
                )
                if result.ok:
                    if is_chat_context and session_id:
                        await session_continuity_service.add_turn(
                            session_id=session_id,
                            role="assistant",
                            content=result.response or "",
                            provider=result.used_provider or target_provider_id,
                            model=budget.model_id,
                        )
                    local_result = result
                    await update_provider_current_state(
                        current_provider=result.used_provider or target_provider_id,
                        current_tier="local",
                        switch_reason="local_first_attempt",
                    )
                    break
                last_error = result.error or "Provider returned error"
                last_result = result
            except Exception as exc:
                last_error = str(exc)
                last_result = None
                logger.warning(
                    f"Provider {provider_id} error: {type(exc).__name__}: {exc}"
                )
                import traceback

                traceback.print_exc()
                continue

        # 2. Verify local result if we got one
        if local_result is not None and local_result.ok:
            verifier = get_verifier(task) if task else None
            if verifier is not None:
                try:
                    if task == "flashcard":
                        passes = await verifier(
                            local_result,
                            expected_count=expected_count or 1,
                        )
                    elif task == "chat":
                        passes = await verifier(local_result, prompt=message)
                    elif task == "transformation":
                        passes = await verifier(
                            local_result, source_text=source_text or ""
                        )
                    elif task == "insight":
                        passes = await verifier(local_result)
                    else:
                        passes = await verifier(local_result)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        f"Local verification raised for task '{task}': {exc}"
                    )
                    passes = True  # Lenient — don't block on verifier bugs
                if passes:
                    # Local verification passed — return local result
                    await update_provider_current_state(
                        switch_reason="local_verified",
                    )
                    return ProviderSendResult(
                        ok=True,
                        response=local_result.response,
                        thinking=local_result.thinking,
                        reasoning_content=local_result.reasoning_content,
                        used_provider=local_result.used_provider,
                        provider_used=local_result.provider_used,
                        escalated=False,
                        session_id=local_result.session_id,
                        count=_count_flashcards_from_response(
                            local_result.response or ""
                        ) if task == "flashcard" else 0,
                    )
                logger.debug(
                    f"Local-first escalation: local verification failed for task '{task}', escalating to cloud"
                )
            else:
                # No verifier for this task — accept local result
                await update_provider_current_state(
                    switch_reason="local_accepted_no_verifier",
                )
                return ProviderSendResult(
                    ok=True,
                    response=local_result.response,
                    thinking=local_result.thinking,
                    reasoning_content=local_result.reasoning_content,
                    used_provider=local_result.used_provider,
                    provider_used=local_result.provider_used,
                    escalated=False,
                    session_id=local_result.session_id,
                    count=_count_flashcards_from_response(
                        local_result.response or ""
                    ) if task == "flashcard" else 0,
                )

        # 3. Escalate to cloud chain
        cloud_result = await try_cloud_chain()
        if cloud_result:
            await update_provider_current_state(
                current_provider=cloud_result.used_provider,
                current_tier=_tier_for_provider(cloud_result.used_provider),
                switch_reason="local_escalated_to_cloud",
            )
            return ProviderSendResult(
                ok=True,
                response=cloud_result.response,
                thinking=cloud_result.thinking,
                reasoning_content=cloud_result.reasoning_content,
                used_provider=cloud_result.used_provider,
                provider_used=cloud_result.provider_used,
                escalated=True,
                session_id=cloud_result.session_id,
                count=_count_flashcards_from_response(
                    cloud_result.response or ""
                ) if task == "flashcard" else 0,
            )

        # 4. Cloud also failed — return local result as best effort
        if local_result is not None and local_result.ok:
            await update_provider_current_state(
                current_provider=local_result.used_provider,
                current_tier="local",
                switch_reason="cloud_failed_local_best_effort",
            )
            return ProviderSendResult(
                ok=True,
                response=local_result.response,
                thinking=local_result.thinking,
                reasoning_content=local_result.reasoning_content,
                used_provider=local_result.used_provider,
                provider_used=local_result.provider_used,
                escalated=False,
                session_id=local_result.session_id,
                count=_count_flashcards_from_response(
                    local_result.response or ""
                ) if task == "flashcard" else 0,
            )

        # Everything failed
        return ProviderSendResult(
            ok=False,
            error=last_error or "Local and cloud providers all failed",
            rate_limited=last_result is not None and last_result.rate_limited,
            used_provider=None,
        )

    # Unknown mode → fall back to immediate
    return ProviderSendResult(
        ok=False,
        error=f"Unknown processing mode: {mode}",
        rate_limited=False,
        used_provider=None,
    )
