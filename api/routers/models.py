import os
import traceback
from datetime import datetime, timezone
from typing import Dict, List, Optional

from esperanto import AIFactory
from fastapi import APIRouter, HTTPException, Query
from loguru import logger
from pydantic import BaseModel

from api.models import (
    DefaultModelsResponse,
    ModelCreate,
    ModelResponse,
    ProviderAvailabilityResponse,
)
from open_notebook.ai.connection_tester import test_individual_model
from open_notebook.ai.key_provider import provision_provider_keys
from open_notebook.ai.model_discovery import (
    discover_provider_models,
    get_provider_model_count,
    sync_all_providers,
    sync_provider_models,
)
from open_notebook.ai.models import DefaultModels, Model, ProcessingFlags, SessionState
from open_notebook.domain.credential import Credential
from open_notebook.exceptions import (
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
)
from open_notebook.services.deepseek_direct_service import pow_solver_available

router = APIRouter()


# =============================================================================
# Model Discovery Response Models
# =============================================================================


class DiscoveredModelResponse(BaseModel):
    """Response model for a discovered model."""

    name: str
    provider: str
    model_type: str
    description: Optional[str] = None


class ProviderSyncResponse(BaseModel):
    """Response model for provider sync operation."""

    provider: str
    discovered: int
    new: int
    existing: int


class AllProvidersSyncResponse(BaseModel):
    """Response model for syncing all providers."""

    results: Dict[str, ProviderSyncResponse]
    total_discovered: int
    total_new: int


class ProviderModelCountResponse(BaseModel):
    """Response model for provider model counts."""

    provider: str
    counts: Dict[str, int]
    total: int


class AutoAssignResult(BaseModel):
    """Response model for auto-assign operation."""

    assigned: Dict[str, str]  # slot_name -> model_id
    skipped: List[str]  # slots already assigned
    missing: List[str]  # slots with no available models


class ModelTestResponse(BaseModel):
    """Response model for individual model test."""

    success: bool
    message: str
    details: Optional[str] = None


# Provider priority for auto-assignment (higher priority first)
PROVIDER_PRIORITY = [
    "openai",
    "anthropic",
    "google",
    "mistral",
    "groq",
    "deepseek",
    "xai",
    "openrouter",
    "ollama",
    "azure",
    "openai_compatible",
    "dashscope",
    "minimax",
]

# Model preference patterns (preferred models within each provider)
MODEL_PREFERENCES = {
    "openai": ["gpt-4o", "gpt-4", "gpt-3.5-turbo"],
    "anthropic": ["claude-3-5-sonnet", "claude-3-opus", "claude-3-sonnet"],
    "google": ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-2.5-pro"],
    "mistral": ["mistral-large", "mixtral"],
    "groq": ["llama-3.3", "llama-3.1", "mixtral"],
    "dashscope": ["qwen-max", "qwen-plus", "qwen-turbo"],
    "minimax": ["MiniMax-M3", "MiniMax-M2.5", "MiniMax-M2.5-highspeed"],
}


async def _check_provider_has_credential(provider: str) -> bool:
    """Check if a provider has any credentials configured in the database."""
    try:
        credentials = await Credential.get_by_provider(provider)
        return len(credentials) > 0
    except Exception:
        pass
    return False


def _check_azure_support(mode: str) -> bool:
    """
    Check if Azure OpenAI provider is available for a specific mode.

    Args:
        mode: One of 'LLM', 'EMBEDDING', 'STT', 'TTS'

    Returns:
        bool: True if either generic or mode-specific env vars are set
    """
    # Check generic configuration (applies to all modes)
    generic = False

    # Check mode-specific configuration (takes precedence)
    specific = False

    return generic or specific


def _check_openai_compatible_support(mode: str) -> bool:
    """
    Check if OpenAI-compatible provider is available for a specific mode.

    Args:
        mode: One of 'LLM', 'EMBEDDING', 'STT', 'TTS'

    Returns:
        bool: True if either generic or mode-specific env var is set
    """
    generic = os.environ.get("OPENAI_COMPATIBLE_BASE_URL") is not None
    specific = os.environ.get(f"OPENAI_COMPATIBLE_BASE_URL_{mode}") is not None
    generic_key = os.environ.get("OPENAI_COMPATIBLE_API_KEY") is not None
    specific_key = os.environ.get(f"OPENAI_COMPATIBLE_API_KEY_{mode}") is not None
    return generic or specific or generic_key or specific_key


@router.get("/models", response_model=List[ModelResponse])
async def get_models(
    type: Optional[str] = Query(None, description="Filter by model type"),
):
    """Get all configured models with optional type filtering."""
    try:
        if type:
            models = await Model.get_models_by_type(type)
        else:
            models = await Model.get_all()

        result = [
            ModelResponse(
                id=model.id,
                name=model.name,
                provider=model.provider,
                type=model.type,
                credential=model.credential,
                created=str(model.created),
                updated=str(model.updated),
            )
            for model in models
        ]

        # Append deepseek-web as a virtual language model when the device can
        # actually serve it (credentials configured + PoW solver available).
        # This makes it selectable in the ModelSelector for notebook chat.
        if type is None or type == "language":
            try:
                flags = await ProcessingFlags.get_instance()
                configured = bool(
                    flags.deepseek_ds_session_id and flags.deepseek_authorization_token
                )
                if configured and pow_solver_available():
                    result.append(
                        ModelResponse(
                            id="deepseek-web",
                            name="DeepSeek-web (free)",
                            provider="deepseek-web",
                            type="language",
                            credential=None,
                            created="",
                            updated="",
                        )
                    )
            except Exception:  # noqa: BLE001
                logger.debug("deepseek-web virtual model not added")

        return result
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching models: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error fetching models: {str(e)}")


@router.post("/models", response_model=ModelResponse)
async def create_model(model_data: ModelCreate):
    """Create a new model configuration."""
    try:
        # Validate model type
        valid_types = ["language", "embedding", "text_to_speech", "speech_to_text"]
        if model_data.type not in valid_types:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid model type. Must be one of: {valid_types}",
            )

        # Check for duplicate model name under the same provider and type (case-insensitive)
        from open_notebook.database.repository import repo_query

        existing = await repo_query(
            "SELECT * FROM model WHERE string::lowercase(provider) = $provider AND string::lowercase(name) = $name AND string::lowercase(type) = $type LIMIT 1",
            {
                "provider": model_data.provider.lower(),
                "name": model_data.name.lower(),
                "type": model_data.type.lower(),
            },
        )
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"Model '{model_data.name}' already exists for provider '{model_data.provider}' with type '{model_data.type}'",
            )

        new_model = Model(
            name=model_data.name,
            provider=model_data.provider,
            type=model_data.type,
            credential=model_data.credential,
        )
        await new_model.save()

        return ModelResponse(
            id=new_model.id or "",
            name=new_model.name,
            provider=new_model.provider,
            type=new_model.type,
            credential=new_model.credential,
            created=str(new_model.created),
            updated=str(new_model.updated),
        )
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error creating model: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error creating model: {str(e)}")


@router.delete("/models/{model_id}")
async def delete_model(model_id: str):
    """Delete a model configuration."""
    try:
        model = await Model.get(model_id)

        await model.delete()

        return {"message": "Model deleted successfully"}
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Model not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting model {model_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error deleting model: {str(e)}")


@router.post("/models/{model_id}/test", response_model=ModelTestResponse)
async def test_model(model_id: str):
    """Test if a specific model is correctly configured and functional."""
    try:
        model = await Model.get(model_id)
        if not model:
            raise HTTPException(status_code=404, detail="Model not found")
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception:
        raise HTTPException(status_code=404, detail="Model not found")

    try:
        success, message = await test_individual_model(model)
        return ModelTestResponse(success=success, message=message)
    except Exception as e:
        logger.error(f"Error testing model {model_id}: {traceback.format_exc()}")
        return ModelTestResponse(
            success=False,
            message=str(e)[:200],
        )


@router.get("/models/defaults", response_model=DefaultModelsResponse)
async def get_default_models():
    """Get default model assignments."""
    try:
        defaults = await DefaultModels.get_instance()

        return DefaultModelsResponse(
            default_chat_model=defaults.default_chat_model,  # type: ignore[attr-defined]
            default_transformation_model=defaults.default_transformation_model,  # type: ignore[attr-defined]
            large_context_model=defaults.large_context_model,  # type: ignore[attr-defined]
            default_text_to_speech_model=defaults.default_text_to_speech_model,  # type: ignore[attr-defined]
            default_speech_to_text_model=defaults.default_speech_to_text_model,  # type: ignore[attr-defined]
            default_embedding_model=defaults.default_embedding_model,  # type: ignore[attr-defined]
            default_tools_model=defaults.default_tools_model,  # type: ignore[attr-defined]
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching default models: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching default models: {str(e)}"
        )


# Defaults the app cannot function without — they can be reassigned but
# never cleared (the optional ones fall back to the chat default or are
# simply skipped when unset).
REQUIRED_DEFAULTS = {"default_chat_model", "default_embedding_model"}


@router.put("/models/defaults", response_model=DefaultModelsResponse)
async def update_default_models(defaults_data: DefaultModelsResponse):
    """Update default model assignments.

    Partial-update semantics keyed on field PRESENCE, not value: a field
    absent from the payload is left untouched, while an explicit null clears
    the default (except required ones). `is not None` checks would silently
    ignore a null sent to clear a default — the old value survived while the
    client saw success (same anti-pattern fixed for credentials in #1046).
    """
    try:
        defaults = await DefaultModels.get_instance()

        sent = defaults_data.model_fields_set
        for field in DefaultModelsResponse.model_fields:
            if field not in sent:
                continue
            value = getattr(defaults_data, field)
            if value is None and field in REQUIRED_DEFAULTS:
                raise InvalidInputError(
                    f"{field} is required and cannot be cleared, only reassigned"
                )
            setattr(defaults, field, value)

        await defaults.update()

        # No cache refresh needed - next access will fetch fresh data from DB

        return DefaultModelsResponse(
            default_chat_model=defaults.default_chat_model,  # type: ignore[attr-defined]
            default_transformation_model=defaults.default_transformation_model,  # type: ignore[attr-defined]
            large_context_model=defaults.large_context_model,  # type: ignore[attr-defined]
            default_text_to_speech_model=defaults.default_text_to_speech_model,  # type: ignore[attr-defined]
            default_speech_to_text_model=defaults.default_speech_to_text_model,  # type: ignore[attr-defined]
            default_embedding_model=defaults.default_embedding_model,  # type: ignore[attr-defined]
            default_tools_model=defaults.default_tools_model,  # type: ignore[attr-defined]
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating default models: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating default models: {str(e)}"
        )


@router.get("/processing-flags", response_model=dict)
async def get_processing_flags():
    """Return the current processing flag configuration.

    API keys are NOT returned in the response to prevent leakage.
    Keys can only be set via PUT, never read back via GET.
    """
    flags = await ProcessingFlags.get_instance()
    return {
        "allow_local_processing": flags.allow_local_processing,
        "deepseek_pc_url": flags.deepseek_pc_url,
        "google_ai_mode_url": flags.google_ai_mode_url,
        "lightpanda_cdp_url": flags.lightpanda_cdp_url,
        # API keys are intentionally omitted from GET response
        # to prevent credential leakage
        "groq_api_key_configured": bool(flags.groq_api_key),
        "nvidia_api_key_configured": bool(flags.nvidia_api_key),
        "openrouter_api_key_configured": bool(flags.openrouter_api_key),
        "gemini_api_key_configured": bool(flags.gemini_api_key),
        "duck_ai_url": flags.duck_ai_url,
        "duck_ai_default_model": flags.duck_ai_default_model,
        "ollama_url": flags.ollama_url,
        "ollama_default_model": flags.ollama_default_model,
        "cloud_parse_enabled": flags.cloud_parse_enabled,
        "cloud_parse_provider": flags.cloud_parse_provider,
        "session_cloud_local_switching": flags.session_cloud_local_switching,
        "session_auto_compaction_threshold": flags.session_auto_compaction_threshold,
        "session_auto_compaction_hard_limit": flags.session_auto_compaction_hard_limit,
        "session_high_priority_timeout_days": flags.session_high_priority_timeout_days,
        "session_lazy_load_enabled": flags.session_lazy_load_enabled,
        "sync_dir": flags.sync_dir,
        # sync_token is sensitive - return only configured status
        "sync_token_configured": bool(flags.sync_token),
        "sync_paired_devices": flags.sync_paired_devices,
        "sync_auto_sync": flags.sync_auto_sync,
        "sync_userspace_only": flags.sync_userspace_only,
        "sync_notebooks": flags.sync_notebooks,
        "sync_sessions": flags.sync_sessions,
        "sync_analytics_enabled": flags.sync_analytics_enabled,
        "sync_conflict_resolution": flags.sync_conflict_resolution,
        "sync_last_sync_at": flags.sync_last_sync_at,
    }


@router.put("/processing-flags", response_model=dict)
async def update_processing_flags(flags_data: dict):
    """Update processing flag configuration.

    Supports all ProcessingFlags fields: allow_local_processing,
    deepseek_pc_url, google_ai_mode_url, lightpanda_cdp_url, gemini_api_key,
    duck_ai_url, duck_ai_default_model, ollama_url, ollama_default_model,
    session_* settings, and sync_* settings.
    """
    try:
        flags = await ProcessingFlags.get_instance()

        scalar_fields = [
            "allow_local_processing",
            "cloud_parse_enabled",
            "cloud_parse_provider",
            "deepseek_pc_url",
            "google_ai_mode_url",
            "lightpanda_cdp_url",
            "gemini_api_key",
            "groq_api_key",
            "nvidia_api_key",
            "openrouter_api_key",
            "duck_ai_url",
            "duck_ai_default_model",
            "ollama_url",
            "ollama_default_model",
            "session_cloud_local_switching",
            "session_auto_compaction_threshold",
            "session_auto_compaction_hard_limit",
            "session_high_priority_timeout_days",
            "session_lazy_load_enabled",
            "sync_dir",
            "sync_token",
            "sync_auto_sync",
            "sync_userspace_only",
            "sync_notebooks",
            "sync_sessions",
            "sync_analytics_enabled",
            "sync_conflict_resolution",
        ]
        list_fields = ["sync_paired_devices"]

        for field in scalar_fields:
            if field in flags_data:
                value = flags_data[field]
                if value is None:
                    setattr(flags, field, None)
                elif field in (
                    "session_auto_compaction_threshold",
                    "session_auto_compaction_hard_limit",
                ):
                    setattr(flags, field, float(value))
                elif field == "session_high_priority_timeout_days":
                    setattr(flags, field, int(value))
                elif field in (
                    "allow_local_processing",
                    "cloud_parse_enabled",
                    "session_cloud_local_switching",
                    "session_lazy_load_enabled",
                    "sync_auto_sync",
                    "sync_userspace_only",
                    "sync_notebooks",
                    "sync_sessions",
                    "sync_analytics_enabled",
                ):
                    setattr(flags, field, bool(value))
                else:
                    setattr(flags, field, str(value))

        for field in list_fields:
            if field in flags_data:
                value = flags_data[field]
                setattr(flags, field, list(value) if value else [])

        await flags.update()

        return {
            "allow_local_processing": flags.allow_local_processing,
            "deepseek_pc_url": flags.deepseek_pc_url,
            "google_ai_mode_url": flags.google_ai_mode_url,
            "lightpanda_cdp_url": flags.lightpanda_cdp_url,
            # API keys are intentionally returned as configured-status booleans
            # to prevent credential leakage in PUT responses.
            "gemini_api_key_configured": bool(flags.gemini_api_key),
            "groq_api_key_configured": bool(flags.groq_api_key),
            "nvidia_api_key_configured": bool(flags.nvidia_api_key),
            "openrouter_api_key_configured": bool(flags.openrouter_api_key),
            "duck_ai_url": flags.duck_ai_url,
            "duck_ai_default_model": flags.duck_ai_default_model,
            "ollama_url": flags.ollama_url,
            "ollama_default_model": flags.ollama_default_model,
            "session_cloud_local_switching": flags.session_cloud_local_switching,
            "session_auto_compaction_threshold": flags.session_auto_compaction_threshold,
            "session_auto_compaction_hard_limit": flags.session_auto_compaction_hard_limit,
            "session_high_priority_timeout_days": flags.session_high_priority_timeout_days,
            "session_lazy_load_enabled": flags.session_lazy_load_enabled,
            "sync_dir": flags.sync_dir,
            # sync_token is sensitive - return only configured status
            "sync_token_configured": bool(flags.sync_token),
            "sync_paired_devices": flags.sync_paired_devices,
            "sync_auto_sync": flags.sync_auto_sync,
            "sync_userspace_only": flags.sync_userspace_only,
            "sync_notebooks": flags.sync_notebooks,
            "sync_sessions": flags.sync_sessions,
            "sync_analytics_enabled": flags.sync_analytics_enabled,
            "sync_conflict_resolution": flags.sync_conflict_resolution,
            "sync_last_sync_at": flags.sync_last_sync_at,
        }
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error updating processing flags: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error updating processing flags: {str(e)}"
        )


@router.get("/session/status", response_model=dict)
async def get_session_status():
    """Return current session state and rate limit status."""
    try:
        session = await SessionState.get_instance()
        flags = await ProcessingFlags.get_instance()

        return {
            "session_id": session.session_id,
            "local_processing_enabled": session.local_processing_enabled,
            "cloud_processing_enabled": session.cloud_processing_enabled,
            "browser_session_active": session.browser_session_active,
            "last_refresh_at": session.last_refresh_at,
            "allow_local_processing": flags.allow_local_processing,
            "rate_limits": session.rate_limits or {},
        }
    except Exception as e:
        logger.error(f"Error fetching session status: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching session status: {str(e)}"
        )


@router.post("/session/refresh", response_model=dict)
async def refresh_session():
    """Refresh the browser/Playwright session and rate limit counters."""
    try:
        session = await SessionState.get_instance()

        now = datetime.now(timezone.utc).isoformat()

        session.session_id = (
            session.session_id or f"onb-{int(datetime.now(timezone.utc).timestamp())}"
        )
        session.last_refresh_at = now
        session.updated_at = now

        await session.update()

        return {
            "session_id": session.session_id,
            "last_refresh_at": session.last_refresh_at,
            "refreshed": True,
        }
    except Exception as e:
        logger.error(f"Error refreshing session: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error refreshing session: {str(e)}"
        )


@router.get("/session/rate-limits", response_model=dict)
async def get_rate_limits():
    """Return current rate limit status per provider."""
    try:
        session = await SessionState.get_instance()
        return {"rate_limits": session.rate_limits or {}}
    except Exception as e:
        logger.error(f"Error fetching rate limits: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error fetching rate limits: {str(e)}"
        )


@router.get("/ollama/models", response_model=dict)
async def list_ollama_models():
    """List available Ollama models from the local server."""
    try:
        from open_notebook.services.ollama_provider import ollama_provider

        models = await ollama_provider.list_models()
        return {"models": models}
    except Exception as e:
        logger.error(f"Error listing Ollama models: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error listing Ollama models: {str(e)}"
        )


@router.get("/models/providers", response_model=ProviderAvailabilityResponse)
async def get_provider_availability():
    """Get provider availability based on database config and environment variables."""
    try:
        # Check which providers have credentials in the database or env vars
        # For each provider, check DB credentials first, then env vars as fallback

        # Simple env var mapping for backward compatibility
        # Only local/self-hosted providers remain — all cloud API key
        # providers have been unwired (DeepSeek-web uses session cookies,
        # not API keys).
        env_var_map = {
            "ollama": "OLLAMA_API_BASE",
            "omlx": "OMLX_API_BASE",
        }

        provider_status = {}

        # Check simple providers: credential in DB or env var
        for provider, env_var in env_var_map.items():
            has_cred = await _check_provider_has_credential(provider)
            has_env = os.environ.get(env_var) is not None
            provider_status[provider] = has_cred or has_env

        available_providers = [k for k, v in provider_status.items() if v]
        unavailable_providers = [k for k, v in provider_status.items() if not v]

        # Get supported model types from Esperanto
        esperanto_available = AIFactory.get_available_providers()

        # Build supported types mapping only for available providers
        supported_types: dict[str, list[str]] = {}
        for provider in available_providers:
            supported_types[provider] = []

            # Standard provider detection
            for model_type, providers in esperanto_available.items():
                if provider in providers:
                    supported_types[provider].append(model_type)

        return ProviderAvailabilityResponse(
            available=available_providers,
            unavailable=unavailable_providers,
            supported_types=supported_types,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error checking provider availability: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error checking provider availability: {str(e)}"
        )


# =============================================================================
# Model Discovery Endpoints
# =============================================================================


@router.get("/models/discover/{provider}", response_model=List[DiscoveredModelResponse])
async def discover_models(provider: str):
    """
    Discover available models from a provider without registering them.

    This endpoint queries the provider's API to list available models
    but does not save them to the database. Use the sync endpoint
    to both discover and register models.
    """
    try:
        # Provision DB-stored credentials into env vars before discovery
        await provision_provider_keys(provider)
        discovered = await discover_provider_models(provider)
        return [
            DiscoveredModelResponse(
                name=m.name,
                provider=m.provider,
                model_type=m.model_type,
                description=m.description,
            )
            for m in discovered
        ]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error discovering models for {provider}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Error discovering models. Check server logs for details.",
        )


@router.post("/models/sync/{provider}", response_model=ProviderSyncResponse)
async def sync_models(provider: str):
    """
    Sync models for a specific provider.

    Discovers available models from the provider's API and registers
    any new models in the database. Existing models are skipped.

    Returns counts of discovered, new, and existing models.
    """
    try:
        # Provision DB-stored credentials into env vars before discovery
        await provision_provider_keys(provider)
        discovered, new, existing = await sync_provider_models(
            provider, auto_register=True
        )
        return ProviderSyncResponse(
            provider=provider,
            discovered=discovered,
            new=new,
            existing=existing,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error syncing models for {provider}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Error syncing models. Check server logs for details.",
        )


@router.post("/models/sync", response_model=AllProvidersSyncResponse)
async def sync_all_models():
    """
    Sync models for all configured providers.

    Discovers and registers models from all providers that have
    valid API keys configured. This is useful for initial setup
    or periodic refresh of available models.
    """
    try:
        results = await sync_all_providers()

        response_results = {}
        total_discovered = 0
        total_new = 0

        for provider, (discovered, new, existing) in results.items():
            response_results[provider] = ProviderSyncResponse(
                provider=provider,
                discovered=discovered,
                new=new,
                existing=existing,
            )
            total_discovered += discovered
            total_new += new

        return AllProvidersSyncResponse(
            results=response_results,
            total_discovered=total_discovered,
            total_new=total_new,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error syncing all models: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error syncing all models: {str(e)}"
        )


@router.get("/models/count/{provider}", response_model=ProviderModelCountResponse)
async def get_model_count(provider: str):
    """
    Get count of registered models for a provider, grouped by type.

    Returns counts for each model type (language, embedding,
    speech_to_text, text_to_speech) as well as total count.
    """
    try:
        counts = await get_provider_model_count(provider)
        total = sum(counts.values())
        return ProviderModelCountResponse(
            provider=provider,
            counts=counts,
            total=total,
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error getting model count for {provider}: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error getting model count: {str(e)}"
        )


@router.get("/models/by-provider/{provider}", response_model=List[ModelResponse])
async def get_models_by_provider(provider: str):
    """
    Get all registered models for a specific provider.

    Returns models from the database that belong to the specified provider.
    """
    try:
        from open_notebook.database.repository import repo_query

        models = await repo_query(
            "SELECT * FROM model WHERE provider = $provider ORDER BY type, name",
            {"provider": provider},
        )

        return [
            ModelResponse(
                id=model.get("id", ""),
                name=model.get("name", ""),
                provider=model.get("provider", ""),
                type=model.get("type", ""),
                credential=model.get("credential"),
                created=str(model.get("created", "")),
                updated=str(model.get("updated", "")),
            )
            for model in models
        ]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching models for {provider}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error fetching models: {str(e)}")


def _get_preferred_model(
    models: List[Dict], provider_priority: List[str], model_preferences: Dict
) -> Optional[Dict]:
    """
    Select the best model from a list based on provider priority and model preferences.

    Args:
        models: List of model dictionaries with 'provider', 'name', 'id' keys
        provider_priority: List of providers in preference order
        model_preferences: Dict mapping provider to list of preferred model name patterns

    Returns:
        The best model dict, or None if no models available
    """
    if not models:
        return None

    # Group models by provider
    by_provider: Dict[str, List[Dict]] = {}
    for model in models:
        provider = model.get("provider", "")
        if provider not in by_provider:
            by_provider[provider] = []
        by_provider[provider].append(model)

    # Find first provider with models (in priority order)
    for provider in provider_priority:
        if provider in by_provider:
            provider_models = by_provider[provider]

            # Check for preferred models within this provider
            if provider in model_preferences:
                for preference in model_preferences[provider]:
                    for model in provider_models:
                        if preference.lower() in model.get("name", "").lower():
                            return model

            # Fall back to first model from this provider
            return provider_models[0]

    # Fall back to first model from any provider
    return models[0] if models else None


@router.post("/models/auto-assign", response_model=AutoAssignResult)
async def auto_assign_defaults():
    """
    Auto-assign default models based on available models.

    This endpoint intelligently assigns the first available model of each
    required type to the corresponding default slot. It uses provider
    priority (preferring premium providers like OpenAI, Anthropic) and
    model preferences within each provider.

    Returns:
        - assigned: Dict of slot names to assigned model IDs
        - skipped: List of slots that already have models assigned
        - missing: List of slots with no available models
    """
    try:
        from open_notebook.database.repository import repo_query

        # Get current defaults
        defaults = await DefaultModels.get_instance()

        # Get all models grouped by type
        all_models = await repo_query(
            "SELECT * FROM model ORDER BY provider, name",
            {},
        )

        # Group models by type
        models_by_type: Dict[str, List[Dict]] = {
            "language": [],
            "embedding": [],
            "text_to_speech": [],
            "speech_to_text": [],
        }

        for model in all_models:
            model_type = model.get("type", "")
            if model_type in models_by_type:
                models_by_type[model_type].append(model)

        # Define slot configuration: (slot_name, model_type, current_value)
        #
        # Only REQUIRED slots are auto-assigned. Optional slots
        # (transformation, tools, large_context, TTS, STT) are intentionally
        # left untouched: they fall back to the chat model when empty, so an
        # empty optional slot may be a deliberate user choice (see #1097/#1098).
        # Re-populating them here would silently undo that intent.
        required_slot_configs = [
            ("default_chat_model", "language", defaults.default_chat_model),  # type: ignore[attr-defined]
            ("default_embedding_model", "embedding", defaults.default_embedding_model),  # type: ignore[attr-defined]
        ]

        assigned: Dict[str, str] = {}
        skipped: List[str] = []
        missing: List[str] = []

        for slot_name, model_type, current_value in required_slot_configs:
            if current_value:
                # Slot already has a value
                skipped.append(slot_name)
                continue

            available_models = models_by_type.get(model_type, [])
            if not available_models:
                # No models of this type available
                missing.append(slot_name)
                continue

            # Select best model for this slot
            best_model = _get_preferred_model(
                available_models, PROVIDER_PRIORITY, MODEL_PREFERENCES
            )

            if best_model:
                model_id = best_model.get("id", "")
                assigned[slot_name] = model_id
                # Update the defaults object
                setattr(defaults, slot_name, model_id)

        # Save updated defaults if any assignments were made
        if assigned:
            await defaults.update()

        return AutoAssignResult(
            assigned=assigned,
            skipped=skipped,
            missing=missing,
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error auto-assigning defaults: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Error auto-assigning defaults: {str(e)}"
        )
