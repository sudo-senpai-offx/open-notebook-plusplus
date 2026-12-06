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
"""

from __future__ import annotations

from typing import Dict, List, Optional

from loguru import logger

from open_notebook.ai.context_regulator import ContextRegulator
from open_notebook.ai.providers import (
    ProviderRateLimitOrCaptchaError,
    ProviderSendResult,
    registry,
)
from open_notebook.ai.routing import get_fallback_chain
from open_notebook.domain.notebook import Source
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
) -> ProviderSendResult:
    """Send a message through the regulated provider pipeline.

    1. Builds provider chain: requested provider first, then GLOBAL_FALLBACK_CHAIN.
    2. For each provider: calls context_regulator.regulate() to select the
       optimal artifact tier, build rolling history or ACK chunks, and pick
       the highest-priority healthy provider via filter_candidates_by_context_fit().
    3. Executes the send with automatic failover on
       ProviderRateLimitOrCaptchaError / rate limit → next provider.

    If session_id is provided and is_chat_context is True, the full
    conversation history from the ON++ session continuity service is baked
    into the prompt (source of truth across providers). This enables
    seamless mid-conversation provider switching — the new provider receives
    the complete context regardless of which provider generated earlier turns.

    Args:
        message: The user's current query (or full prompt if is_chat_context=False).
        session_id: ON++ session ID for context continuity.
        notebook_id: Notebook ID for scoping.
        source_artifacts: Multi-resolution artifacts for context regulation.
        system_prompt: System instructions.
        history_text: Conversation history (used if session_id is None).
        model_override: Requested provider/model (e.g. "duck-ai:gpt-6-luna").
        timeout: Request timeout in seconds.
        pc_fallback: Enable PC browser-use fallback for DeepSeek-web PoW.
        artifact_tier: Override artifact tier ("raw", "dense_facts", etc.).
        chain_ids: Transformation chain IDs for input_hash cache separation.
        is_chat_context: If True, treat message as a chat turn and bake
            session history into the prompt. If False, use message as-is
            (for transformations, etc.).

    Returns the first successful ProviderSendResult, or a failure result if
    all providers are exhausted.
    """
    # Use the global registry directly
    provider_registry = registry

    # ── Session continuity: bake full conversation history into prompt ──
    # Save the RAW user message before context baking, so we record the
    # user's actual words (not the baked context prompt) in the session history.
    raw_user_message = message

    if is_chat_context and session_id:
        session_ctx = session_continuity_service.build_context_prompt(
            session_id=session_id,
            target_provider=model_override.split(":")[0] if model_override and ":" in model_override else "google-ai-mode",
            user_query=message,
            system_prompt=system_prompt,
        )
        # Override message with the full context prompt
        message = session_ctx
        # Clear history_text since it's now baked into message
        history_text = ""

        # Record the user turn in session continuity (source of truth)
        # Use the RAW message, not the baked context prompt, to avoid
        # recursive duplication of baked context into session history.
        await session_continuity_service.add_turn(
            session_id=session_id,
            role="user",
            content=raw_user_message,
            provider=model_override.split(":")[0] if model_override and ":" in model_override else None,
        )

    # Build provider chain: requested provider first, then fallback chain
    requested_provider_id, requested_model = _resolve_provider_and_model(
        model_override
    )

    provider_chain: List[str] = []
    if requested_provider_id:
        provider_chain.append(requested_provider_id)
    for p in get_fallback_chain():
        if p not in provider_chain:
            provider_chain.append(p)

    last_error: Optional[str] = None
    last_result: Optional[ProviderSendResult] = None

    for provider_id in provider_chain:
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
            continue

    # All providers exhausted
    return ProviderSendResult(
        ok=False,
        error=last_error or "All providers failed",
        rate_limited=last_result is not None and last_result.rate_limited,
        used_provider=last_result.used_provider if last_result else None,
    )
