"""
Provider registry initialization.

Reads provider configuration from ProcessingFlags (SurrealDB) and registers
provider instances with the global ProviderRegistry.

Called at application startup and whenever provider configuration changes.
"""

from __future__ import annotations

from loguru import logger

from open_notebook.ai.providers import (
    PROVIDER_AI_HORDE,
    PROVIDER_BLOCKRUN,
    PROVIDER_CLOUDFLARE_WORKERS,
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_DUCK_AI,
    PROVIDER_GEMINI,
    PROVIDER_GOOGLE_AI_MODE,
    PROVIDER_GROQ,
    PROVIDER_KILO,
    PROVIDER_MEGANOVA,
    PROVIDER_METADATA,
    PROVIDER_NVIDIA,
    PROVIDER_OLLAMA,
    PROVIDER_OPENROUTER,
    PROVIDER_OVHCLOUD,
    PROVIDER_POLLINATIONS,
    registry,
)
from open_notebook.ai.routing import register_rate_limit
from open_notebook.services.deepseek_web_provider import DeepSeekWebProvider
from open_notebook.services.duck_ai_provider import DuckAIProvider
from open_notebook.services.google_ai_mode_provider import GoogleAIModeProvider
from open_notebook.services.ollama_provider import ollama_provider
from open_notebook.services.openai_compatible_provider import OpenAICompatibleProvider


async def initialize_providers() -> None:
    """Read ProcessingFlags and register all configured providers."""
    # Import ProcessingFlags lazily to avoid circular import with
    # open_notebook.ai.connection_tester -> provider_registry -> models
    from open_notebook.ai.models import ProcessingFlags

    flags = await ProcessingFlags.get_instance()

    # ── Tier 1: Accountless / API-less (OpenAI-compatible) ──

    # --- OVHcloud AI Endpoints ---
    ovh_config = PROVIDER_METADATA[PROVIDER_OVHCLOUD]
    registry.register(OpenAICompatibleProvider(ovh_config))
    register_rate_limit(
        PROVIDER_OVHCLOUD,
        ovh_config.default_model or "gpt-oss-120b",
        ovh_config.rate_limit_requests,
        ovh_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: ovhcloud")

    # --- Kilo AI Gateway ---
    kilo_config = PROVIDER_METADATA[PROVIDER_KILO]
    registry.register(OpenAICompatibleProvider(kilo_config))
    register_rate_limit(
        PROVIDER_KILO,
        kilo_config.default_model or "kilo-auto/free",
        kilo_config.rate_limit_requests,
        kilo_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: kilo")

    # --- BlockRun ---
    blockrun_config = PROVIDER_METADATA[PROVIDER_BLOCKRUN]
    registry.register(OpenAICompatibleProvider(blockrun_config))
    register_rate_limit(
        PROVIDER_BLOCKRUN,
        blockrun_config.default_model or "blockrun-free",
        blockrun_config.rate_limit_requests,
        blockrun_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: blockrun")

    # --- AI Horde ---
    horde_config = PROVIDER_METADATA[PROVIDER_AI_HORDE]
    registry.register(OpenAICompatibleProvider(horde_config))
    register_rate_limit(
        PROVIDER_AI_HORDE,
        horde_config.default_model or "horde-free",
        horde_config.rate_limit_requests,
        horde_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: ai-horde")

    # --- Pollinations ---
    poll_config = PROVIDER_METADATA[PROVIDER_POLLINATIONS]
    registry.register(OpenAICompatibleProvider(poll_config))
    register_rate_limit(
        PROVIDER_POLLINATIONS,
        poll_config.default_model or "pollinations-free",
        poll_config.rate_limit_requests,
        poll_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: pollinations")

    # --- MegaNova ---
    meganova_config = PROVIDER_METADATA[PROVIDER_MEGANOVA]
    registry.register(OpenAICompatibleProvider(meganova_config))
    register_rate_limit(
        PROVIDER_MEGANOVA,
        meganova_config.default_model or "manta-mini-1.0",
        meganova_config.rate_limit_requests,
        meganova_config.rate_limit_window_seconds,
    )
    logger.info("Registered provider: meganova")

    # ── Tier 2: Account-dependent, API-less (session-cookie based) ──

    # --- DeepSeek-web ---
    deepseek_config = PROVIDER_METADATA[PROVIDER_DEEPSEEK_WEB]
    registry.register(DeepSeekWebProvider(deepseek_config))
    register_rate_limit(
        PROVIDER_DEEPSEEK_WEB,
        deepseek_config.default_model or "deepseek-chat",
        deepseek_config.rate_limit_requests,
        1000,
    )
    logger.info("Registered provider: deepseek-web")

    # --- Google AI Mode ---
    google_config = PROVIDER_METADATA[PROVIDER_GOOGLE_AI_MODE]
    registry.register(GoogleAIModeProvider(google_config))
    register_rate_limit(
        PROVIDER_GOOGLE_AI_MODE,
        google_config.default_model or "gemini-4-hydrogen",
        google_config.rate_limit_requests,
        1000,
    )
    logger.info("Registered provider: google-ai-mode")

    # --- Duck.ai ---
    duck_config = PROVIDER_METADATA[PROVIDER_DUCK_AI]
    # Override default model from flags if configured
    if flags.duck_ai_default_model:
        from dataclasses import replace

        duck_config = replace(duck_config, default_model=flags.duck_ai_default_model)
    registry.register(DuckAIProvider(duck_config))
    register_rate_limit(
        PROVIDER_DUCK_AI,
        duck_config.default_model or "gpt-6-luna",
        duck_config.rate_limit_requests,
        1000,
    )
    logger.info("Registered provider: duck-ai")

    # ── Tier 3: API-dependent (narrowed to 5) ──

    # --- Groq (OpenAI-compatible) ---
    groq_config = PROVIDER_METADATA[PROVIDER_GROQ]
    registry.register(OpenAICompatibleProvider(groq_config))
    register_rate_limit(
        PROVIDER_GROQ,
        groq_config.default_model or "openai/gpt-oss-120b",
        groq_config.rate_limit_requests,
        1000,
    )
    logger.info("Registered provider: groq")

    # --- NVIDIA NIM (OpenAI-compatible) ---
    nvidia_config = PROVIDER_METADATA[PROVIDER_NVIDIA]
    registry.register(OpenAICompatibleProvider(nvidia_config))
    register_rate_limit(
        PROVIDER_NVIDIA,
        nvidia_config.default_model or "nvidia/nemotron-3.5-super-vl-120b-a12b",
        nvidia_config.rate_limit_requests,
        999999,  # NVIDIA NIM has no per-day limit (unlimited)
    )
    logger.info("Registered provider: nvidia")

    # --- OpenRouter (OpenAI-compatible) ---
    openrouter_config = PROVIDER_METADATA[PROVIDER_OPENROUTER]
    registry.register(OpenAICompatibleProvider(openrouter_config))
    register_rate_limit(
        PROVIDER_OPENROUTER,
        openrouter_config.default_model or "openai/gpt-oss-20b",
        openrouter_config.rate_limit_requests,
        50,
    )
    logger.info("Registered provider: openrouter")

    # --- Gemini (OpenAI-compatible) ---
    gemini_config = PROVIDER_METADATA[PROVIDER_GEMINI]
    registry.register(OpenAICompatibleProvider(gemini_config))
    register_rate_limit(
        PROVIDER_GEMINI,
        gemini_config.default_model or "gemini-4-hydrogen",
        gemini_config.rate_limit_requests,
        1000,
    )
    logger.info("Registered provider: gemini")

    # --- Cloudflare Workers AI (OpenAI-compatible) ---
    cf_config = PROVIDER_METADATA[PROVIDER_CLOUDFLARE_WORKERS]
    registry.register(OpenAICompatibleProvider(cf_config))
    register_rate_limit(
        PROVIDER_CLOUDFLARE_WORKERS,
        cf_config.default_model or "@cf/meta/llama-3.1-8b-instruct",
        cf_config.rate_limit_requests,
        10000,  # Cloudflare: ~10,000 Neurons/day free tier
    )
    logger.info("Registered provider: cloudflare-workers")

    # ── Tier 4: Local (Ollama) ──
    registry.register(ollama_provider)
    register_rate_limit(
        PROVIDER_OLLAMA,
        ollama_provider.config.default_model or "llama3.2:1b",
        0,
        0,
    )
    logger.info("Registered provider: ollama (local)")


def get_provider_registry():
    """Return the global provider registry."""
    return registry
