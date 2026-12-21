"""
Providers Router

Exposes the provider registry (open_notebook/ai/provider_registry.py) so
clients can enumerate supported providers and their metadata instead of
keeping their own copies.

Endpoints:
- GET /providers - List all supported providers with metadata
- GET /providers/status - Dynamic availability status for all registered providers
  (calls provider.is_available() — may fire lightweight reachability checks)
- GET /providers/health - Non-destructive health summary: circuit-breaker state,
  quota headroom, credential presence. Does NOT fire live inference requests.
- POST /providers/circuit-breakers/{provider_id}/reset - Reset a circuit breaker
"""

from typing import Any, Dict, List

from fastapi import APIRouter

from api.credentials_service import check_env_configured
from api.models import ProviderInfoResponse
from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.provider_registry import get_provider_registry
from open_notebook.ai.providers import (
    PROVIDER_AI_HORDE,
    PROVIDER_BLOCKRUN,
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_KILO,
    PROVIDER_MEGANOVA,
    PROVIDER_OVHCLOUD,
    PROVIDER_POLLINATIONS,
    PROVIDERS,
)
from open_notebook.ai.routing import (
    rate_limit_state,
)
from open_notebook.services.runtime_settings import get_provider_current_state
from open_notebook.utils.circuit_breaker import (
    get_all_circuit_breaker_statuses,
    reset_circuit_breaker,
)

router = APIRouter(prefix="/providers", tags=["providers"])

FLAG_FIELD_MAP = {
    "groq": "groq_api_key",
    "nvidia": "nvidia_api_key",
    "openrouter": "openrouter_api_key",
    "gemini": "gemini_api_key",
    "cloudflare-workers": "cloudflare_api_key",
}


@router.get("", response_model=List[ProviderInfoResponse])
async def list_providers():
    """List all supported AI providers with their registry metadata."""
    flags = await ProcessingFlags.get_instance()
    results = []
    for spec in PROVIDERS.values():
        env_configured = check_env_configured(spec.provider_id)
        # New providers store keys in ProcessingFlags, not env vars
        if not env_configured and spec.provider_id in FLAG_FIELD_MAP:
            env_configured = bool(
                getattr(flags, FLAG_FIELD_MAP[spec.provider_id], None)
            )
        results.append(
            ProviderInfoResponse(
                name=spec.provider_id,
                display_name=spec.display_name,
                modalities=list(spec.modalities),
                docs_url=None,
                env_configured=env_configured,
                required_env=list(spec.required_env),
            )
        )
    return results


@router.get("/status", response_model=List[Dict[str, Any]])
async def provider_status():
    """Return dynamic availability status for all registered providers.

    Calls each provider's is_available() to determine if it can currently
    handle requests. Includes detailed per-provider diagnostics.
    """
    registry = get_provider_registry()
    results: List[Dict[str, Any]] = []

    for provider_id in [
        PROVIDER_DEEPSEEK_WEB,
        PROVIDER_OVHCLOUD,
        PROVIDER_KILO,
        PROVIDER_BLOCKRUN,
        PROVIDER_AI_HORDE,
        PROVIDER_POLLINATIONS,
        PROVIDER_MEGANOVA,
        "google-ai-mode",
        "duck-ai",
        "ollama",
        "groq",
        "nvidia",
        "openrouter",
        "gemini",
        "cloudflare-workers",
    ]:
        provider = registry.get(provider_id)
        if provider is None:
            results.append(
                {
                    "provider_id": provider_id,
                    "available": False,
                    "error": "Provider not registered",
                }
            )
            continue

        try:
            available = await provider.is_available()
        except Exception as exc:  # noqa: BLE001
            available = False
            error = str(exc)
        else:
            error = None

        result: Dict[str, Any] = {
            "provider_id": provider_id,
            "available": available,
        }

        # Add provider-specific diagnostics
        if provider_id == PROVIDER_DEEPSEEK_WEB:
            from open_notebook.ai.models import ProcessingFlags

            flags = await ProcessingFlags.get_instance()
            from open_notebook.services.deepseek_direct_service import (
                pow_solver_available,
            )

            result["diagnostics"] = {
                "has_session_id": bool(flags.deepseek_ds_session_id),
                "has_authorization_token": bool(flags.deepseek_authorization_token),
                "pow_solver_available": pow_solver_available(),
            }
        elif provider_id == "google-ai-mode":
            from open_notebook.ai.models import ProcessingFlags

            flags = await ProcessingFlags.get_instance()
            result["diagnostics"] = {
                "has_lightpanda_cdp_url": bool(flags.lightpanda_cdp_url),
                "has_wrapper_url": bool(flags.google_ai_mode_url),
                "has_api_key": bool(flags.gemini_api_key),
            }
        elif provider_id == "duck-ai":
            import importlib.util

            p2d_available = (
                importlib.util.find_spec("p2d_duck") is not None
                or importlib.util.find_spec("duck_ai") is not None
            )
            result["diagnostics"] = {
                "p2d_duck_installed": p2d_available,
            }
            from open_notebook.ai.models import ProcessingFlags

            flags = await ProcessingFlags.get_instance()
            result["diagnostics"]["has_duck_ai_url"] = bool(flags.duck_ai_url)

        if error:
            result["error"] = error

        # Add circuit breaker status
        cb_statuses = await get_all_circuit_breaker_statuses()
        for cb in cb_statuses:
            if cb["name"] == provider_id:
                result["circuit_breaker"] = cb
                break

        results.append(result)

    return results


@router.get("/health", response_model=List[Dict[str, Any]])
async def provider_health():
    """Return non-destructive health summary for all registered providers.

    Does NOT fire live inference requests — avoids burning NVIDIA NIM's
    40 RPM free-tier quota or DeepSeek Web's daily turn allowance.

    For each provider reports:
    - registered: whether the provider class is imported and registered
    - credentials_configured: whether API keys/cookies are present
    - circuit_breaker: cached breaker state (closed/open/half-open)
    - last_failure_time: timestamp of last recorded failure, if any
    - rpm_limit, rpm_remaining: rate-limit budget and headroom
    - max_single_turn_chars, max_session_tokens: context envelope
    - supports_multi_turn_ingestion: whether chunked ACK turns are supported
    """
    registry = get_provider_registry()
    cb_statuses = await get_all_circuit_breaker_statuses()
    cb_map = {cb["name"]: cb for cb in cb_statuses}

    flags = await ProcessingFlags.get_instance()
    results: List[Dict[str, Any]] = []

    for provider_id, spec in PROVIDERS.items():
        # Credential presence (lightweight, no network call)
        env_configured = check_env_configured(provider_id)
        if not env_configured and provider_id in FLAG_FIELD_MAP:
            env_configured = bool(getattr(flags, FLAG_FIELD_MAP[provider_id], None))

        # Circuit breaker state (cached, no network call)
        cb = cb_map.get(provider_id, {})

        # RPM headroom (in-memory counter, no network call)
        rpm_limit = spec.rate_limit_requests
        # Use default model for RPM tracking if available
        model_for_rpm = spec.default_model or spec.provider_id
        # rate_limit_state tracks counts per provider/model; approximate
        # remaining by checking current count against limit
        counts = rate_limit_state._counts.get(provider_id, {}).get(model_for_rpm, {})
        current_count = counts.get("count", 0)
        rpm_remaining = max(0, rpm_limit - current_count)

        result: Dict[str, Any] = {
            "provider_id": provider_id,
            "registered": True,
            "available": provider_id in registry.get_all(),
            "credentials_configured": env_configured,
            "circuit_breaker": cb.get("state", "closed") if cb else "closed",
            "circuit_breaker_failure_count": cb.get("failure_count", 0) if cb else 0,
            "last_failure_time": cb.get("last_failure_time") if cb else None,
            "rpm_limit": rpm_limit,
            "rpm_remaining": rpm_remaining,
            "max_single_turn_chars": spec.max_single_turn_chars,
            "max_session_tokens": spec.max_session_tokens,
            "supports_multi_turn_ingestion": spec.supports_multi_turn_ingestion,
            "reasoning_format": spec.reasoning_format,
        }

        results.append(result)

    return results


@router.get("/circuit-breakers", response_model=List[Dict[str, Any]])
async def circuit_breaker_status():
    """Return circuit breaker status for all providers."""
    return await get_all_circuit_breaker_statuses()


@router.post("/circuit-breakers/{provider_id}/reset", response_model=Dict[str, Any])
async def reset_provider_circuit_breaker(provider_id: str):
    """Manually reset a provider's circuit breaker to closed state."""
    success = await reset_circuit_breaker(provider_id)
    if not success:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=404, detail=f"No circuit breaker for provider: {provider_id}"
        )
    return {
        "provider_id": provider_id,
        "reset": True,
        "message": f"Circuit breaker for {provider_id} reset to CLOSED",
    }


@router.get("/current-state", response_model=Dict[str, Any])
async def provider_current_state():
    """Return the provider current-state singleton.

    Used by the dashboard to show a live indicator of which provider tier
    is currently active, whether the system is in fallback mode, and how
    many fallbacks have occurred in the last 24 hours.
    """
    return await get_provider_current_state()
