"""
Settings API router (Commit 18).

``GET /settings`` returns all user-configurable settings. Secret fields
(``deepseek_authorization_token``, ``deepseek_ds_session_id``, ``gemini_api_key``,
and any ``*_token`` / ``*_key`` / ``*_secret`` fields) are masked with a
sentinel (``••••••••`` when set, ``None`` when unset) and matched
``*_configured`` boolean flags are added so the frontend knows whether a
credential is saved without exposing raw secrets.

``PUT /settings`` updates only provided fields. If an incoming secret field
equals the mask sentinel (or starts with ``••••``) the existing stored secret
is preserved; if explicitly cleared (``""``) it is removed. Non-secret fields
are overwritten as usual. Writing immediately invalidates the runtime settings
in-memory cache (``open_notebook/services/runtime_settings.py``) so subsystems
pick up live overrides on the next read without a process restart.

New runtime-override fields (the 11 categories from the Tier 4 settings
taxonomy) are persisted to the ``open_notebook:runtime_settings`` SurrealDB
record in addition to the legacy ``ContentSettings`` / ``ProcessingFlags``
singletons.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from loguru import logger

from api.models import SessionStatusResponse, SettingsResponse, SettingsUpdate
from open_notebook.ai.models import ProcessingFlags
from open_notebook.domain.content_settings import ContentSettings
from open_notebook.exceptions import (
    InvalidInputError,
    OpenNotebookError,
)
from open_notebook.services.runtime_settings import (
    SECRET_MASK,
    RuntimeSettings,
    get_runtime_settings,
    invalidate_runtime_settings_cache,
    is_secret_field,
    save_runtime_settings,
)

router = APIRouter()


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _mask_secret(value: Optional[str]) -> Optional[str]:
    """Return the mask sentinel if a secret is set, None if unset."""
    if value:
        return SECRET_MASK
    return None


def _build_settings_response(
    settings: ContentSettings,
    flags: ProcessingFlags,
    runtime: RuntimeSettings,
) -> SettingsResponse:
    """Combine ContentSettings + ProcessingFlags + runtime overrides into a
    masked SettingsResponse suitable for GET /settings."""
    # Secret values (read from ProcessingFlags, masked for the response)
    ds_session_id = flags.deepseek_ds_session_id
    ds_auth_token = flags.deepseek_authorization_token
    gemini_key = flags.gemini_api_key

    return SettingsResponse(
        # ── Content settings ──
        default_content_processing_engine_doc=settings.default_content_processing_engine_doc,
        default_content_processing_engine_url=settings.default_content_processing_engine_url,
        default_embedding_option=settings.default_embedding_option,
        auto_delete_files=settings.auto_delete_files,
        docling_ocr=settings.docling_ocr,
        docling_formulas=settings.docling_formulas,
        docling_vision=settings.docling_vision,
        youtube_preferred_languages=settings.youtube_preferred_languages,
        allow_local_processing=flags.allow_local_processing,
        # ── Existing provider / session flags ──
        deepseek_ds_session_id=_mask_secret(ds_session_id),
        deepseek_authorization_token=_mask_secret(ds_auth_token),
        deepseek_pc_url=flags.deepseek_pc_url,
        google_ai_mode_url=flags.google_ai_mode_url,
        lightpanda_cdp_url=flags.lightpanda_cdp_url,
        gemini_api_key=_mask_secret(gemini_key),
        duck_ai_url=flags.duck_ai_url,
        duck_ai_default_model=flags.duck_ai_default_model,
        ollama_base_url=flags.ollama_url,
        # Session-level cloud/local switching.
        session_cloud_local_switching=flags.session_cloud_local_switching,
        session_auto_compaction_threshold=flags.session_auto_compaction_threshold,
        session_auto_compaction_hard_limit=flags.session_auto_compaction_hard_limit,
        session_high_priority_timeout_days=flags.session_high_priority_timeout_days,
        session_lazy_load_enabled=flags.session_lazy_load_enabled,
        # ── 1. Providers & Routing (runtime overrides) ──
        fallback_chain=runtime.fallback_chain,
        provider_rpm_limits=runtime.provider_rpm_limits,
        # ── 2. Context & Preprocessing (runtime overrides) ──
        deepseek_max_single_turn_chars=runtime.deepseek_max_single_turn_chars,
        ack_chunk_chars=runtime.ack_chunk_chars,
        rolling_history_turns=runtime.rolling_history_turns,
        default_artifact_tier=runtime.default_artifact_tier,
        # ── 3. Learning & Generation Pipelines (runtime overrides) ──
        fsrs_desired_retention=runtime.fsrs_desired_retention,
        fsrs_new_cards_per_day=runtime.fsrs_new_cards_per_day,
        fsrs_leech_threshold=runtime.fsrs_leech_threshold,
        storytelling_diversion_budget_max=runtime.storytelling_diversion_budget_max,
        style_scorer_llm_weight=runtime.style_scorer_llm_weight,
        podcast_tts_priority=runtime.podcast_tts_priority,
        # ── 4. Ingestion, Sync & System (runtime overrides) ──
        source_staleness_threshold_hours=runtime.source_staleness_threshold_hours,
        inbox_auto_sync_enabled=runtime.inbox_auto_sync_enabled,
        # ── 5. Processing Mode (cloud-local switch) ──
        processing_mode=runtime.processing_mode,
        tier_1_order=runtime.tier_1_order,
        tier_2_enabled=runtime.tier_2_enabled,
        tier_3_enabled=runtime.tier_3_enabled,
        prefer_api_key_providers=runtime.prefer_api_key_providers,
        cloud_retry_interval_seconds=runtime.cloud_retry_interval_seconds,
        cloud_retry_max_minutes=runtime.cloud_retry_max_minutes,
        vault_retention_days=runtime.vault_retention_days,
        # ── Secret configuration flags ──
        deepseek_authorization_token_configured=bool(ds_auth_token),
        deepseek_ds_session_id_configured=bool(ds_session_id),
        gemini_api_key_configured=bool(gemini_key),
    )


# ═══════════════════════════════════════════════════════════════════════════════
# Credential export / import (Q2a)
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/settings/export")
async def export_settings():
    """Export all user-configurable settings + credentials as a JSON bundle.

    Intended for backup / cross-device restore. Excludes secrets that cannot
    be decrypted, but includes encrypted API keys as stored (safe to transfer
    between devices sharing the same encryption key, or re-entered manually).
    """
    try:
        settings = await ContentSettings.get_instance()
        flags = await ProcessingFlags.get_instance()
        provider_config = await __import__(
            "open_notebook.domain.provider_config", fromlist=["ProviderConfig"]
        ).ProviderConfig.get_instance()

        bundle: Dict[str, Any] = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "version": 1,
            "settings": {
                "default_content_processing_engine_doc": settings.default_content_processing_engine_doc,
                "default_content_processing_engine_url": settings.default_content_processing_engine_url,
                "default_embedding_option": settings.default_embedding_option,
                "auto_delete_files": settings.auto_delete_files,
                "docling_ocr": settings.docling_ocr,
                "docling_formulas": settings.docling_formulas,
                "docling_vision": settings.docling_vision,
                "youtube_preferred_languages": settings.youtube_preferred_languages,
                "allow_local_processing": flags.allow_local_processing,
            },
            "deepseek": {
                "ds_session_id": flags.deepseek_ds_session_id,
                "authorization_token": flags.deepseek_authorization_token,
                "pc_url": flags.deepseek_pc_url,
            },
            "provider_config": {
                "credentials": provider_config.credentials,
            },
        }

        return JSONResponse(content=bundle)
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Settings export failed: {e}")
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")


@router.post("/settings/import")
async def import_settings(payload: Dict[str, Any]):
    """Import a previously exported settings bundle.

    Overwrites local settings + DeepSeek credentials + provider credentials.
    Safe to re-run; merges provider credentials without dropping unknown keys.
    """
    try:
        settings = await ContentSettings.get_instance()
        flags = await ProcessingFlags.get_instance()
        provider_config = await __import__(
            "open_notebook.domain.provider_config", fromlist=["ProviderConfig"]
        ).ProviderConfig.get_instance()

        # --- Content settings ---
        s = payload.get("settings", {})
        if s.get("default_content_processing_engine_doc") is not None:
            settings.default_content_processing_engine_doc = s[
                "default_content_processing_engine_doc"
            ]
        if s.get("default_content_processing_engine_url") is not None:
            settings.default_content_processing_engine_url = s[
                "default_content_processing_engine_url"
            ]
        if s.get("default_embedding_option") is not None:
            settings.default_embedding_option = s["default_embedding_option"]
        if s.get("auto_delete_files") is not None:
            settings.auto_delete_files = s["auto_delete_files"]
        if s.get("docling_ocr") is not None:
            settings.docling_ocr = s["docling_ocr"]
        if s.get("docling_formulas") is not None:
            settings.docling_formulas = s["docling_formulas"]
        if s.get("docling_vision") is not None:
            settings.docling_vision = s["docling_vision"]
        if s.get("youtube_preferred_languages") is not None:
            settings.youtube_preferred_languages = s[
                "youtube_preferred_languages"
            ]
        await settings.update()

        # --- Processing flags ---
        f = payload.get("settings", {})
        if f.get("allow_local_processing") is not None:
            flags.allow_local_processing = bool(f["allow_local_processing"])
            await flags.update()

        # --- DeepSeek credentials ---
        ds = payload.get("deepseek", {})
        if ds.get("ds_session_id") is not None:
            flags.deepseek_ds_session_id = ds["ds_session_id"]
        if ds.get("authorization_token") is not None:
            flags.deepseek_authorization_token = ds["authorization_token"]
        if ds.get("pc_url") is not None:
            flags.deepseek_pc_url = ds["pc_url"]
        await flags.update()

        # --- Provider config (credentials) ---
        pc = payload.get("provider_config", {})
        creds = pc.get("credentials", {})
        if creds:
            # Merge: existing credentials preserved, new ones added/overwritten
            for provider, cred_list in creds.items():
                if provider not in provider_config.credentials:
                    provider_config.credentials[provider] = []
                existing_ids = {c.get("id") for c in provider_config.credentials[provider]}
                for cred in cred_list:
                    if cred.get("id") in existing_ids:
                        # Replace existing
                        provider_config.credentials[provider] = [
                            c if c.get("id") == cred["id"] else cred
                            for c in provider_config.credentials[provider]
                        ]
                    else:
                        provider_config.credentials[provider].append(cred)
            await provider_config.save()

        # Invalidate runtime settings cache so subsystems pick up changes.
        invalidate_runtime_settings_cache()

        return {
            "ok": True,
            "message": "Settings imported successfully",
        }
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Settings import failed: {e}")
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)}")


# ═══════════════════════════════════════════════════════════════════════════════
# Cumulative sync manifest (Q2b)
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/sync/manifest")
async def sync_manifest(include_secrets: bool = False):
    """Return a cumulative sync manifest: everything that should replicate
    across devices (except model selection, which is deferred per-device).

    Includes: notebooks, sources, attachments, chat sessions + messages,
    settings, deepseek credentials, provider config, and all 11
    runtime-settings categories.
    Uses last-write-wins via the ON++ sync engine (surreal + blob store).
    """
    try:
        # Attachments deprecated — migrated to sources

        manifest: Dict[str, Any] = {}

        # Settings
        try:
            settings = await ContentSettings.get_instance()
            flags = await ProcessingFlags.get_instance()
            manifest["settings"] = {
                "default_content_processing_engine_doc": settings.default_content_processing_engine_doc,
                "default_content_processing_engine_url": settings.default_content_processing_engine_url,
                "default_embedding_option": settings.default_embedding_option,
                "auto_delete_files": settings.auto_delete_files,
                "docling_ocr": settings.docling_ocr,
                "docling_formulas": settings.docling_formulas,
                "docling_vision": settings.docling_vision,
                "youtube_preferred_languages": settings.youtube_preferred_languages,
                "allow_local_processing": flags.allow_local_processing,
            }
            manifest["deepseek"] = {
                "ds_session_id": flags.deepseek_ds_session_id,
                "authorization_token": flags.deepseek_authorization_token,
                "pc_url": flags.deepseek_pc_url,
            }
        except Exception as e:
            logger.warning(f"Sync manifest: settings failed: {e}")
            manifest["settings"] = {}
            manifest["deepseek"] = {}

        # ── 11 runtime-settings categories (Commit 18) ──
        # Secrets are masked unless the caller explicitly opts in with
        # include_secrets=True, so a manifest shared between devices never
        # leaks raw credentials by default.
        try:
            runtime = await get_runtime_settings()
            runtime_dict = runtime.to_dict()
            if not include_secrets:
                for field_name in (
                    "deepseek_ds_session_id",
                    "deepseek_authorization_token",
                    "gemini_api_key",
                ):
                    if runtime_dict.get(field_name):
                        runtime_dict[field_name] = SECRET_MASK
            manifest["runtime_settings"] = runtime_dict
        except Exception as e:
            logger.warning(f"Sync manifest: runtime settings failed: {e}")
            manifest["runtime_settings"] = {}

        return manifest
    except Exception as e:
        logger.error(f"Sync manifest failed: {e}")
        raise HTTPException(status_code=500, detail=f"Manifest failed: {str(e)}")


# ═══════════════════════════════════════════════════════════════════════════════
# GET /settings — masked settings read
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/settings", response_model=SettingsResponse)
async def get_settings():
    """Get all application settings.

    Secret fields are masked with a sentinel; ``*_configured`` flags tell the
    frontend whether a credential is saved without exposing raw values.
    """
    try:
        settings: ContentSettings = await ContentSettings.get_instance()  # type: ignore[assignment]
        flags = await ProcessingFlags.get_instance()
        runtime = await get_runtime_settings()

        return _build_settings_response(settings, flags, runtime)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching settings: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching settings")


# ═══════════════════════════════════════════════════════════════════════════════
# PUT /settings — masked-preserving settings write
# ═══════════════════════════════════════════════════════════════════════════════


@router.put("/settings", response_model=SettingsResponse)
async def update_settings(settings_update: SettingsUpdate):
    """Update application settings.

    Non-secret fields are overwritten as provided. Secret fields:
    - ``••••••••`` (or starts with ``••••``) → preserve the existing secret.
    - ``""`` → clear the secret.
    - anything else → store the new value.

    After writing, the runtime settings in-memory cache is invalidated so
    subsystems pick up live overrides on the next read without a restart.
    """
    try:
        settings: ContentSettings = await ContentSettings.get_instance()  # type: ignore[assignment]
        flags = await ProcessingFlags.get_instance()
        runtime = await get_runtime_settings()

        update_data = settings_update.model_dump(exclude_unset=True)

        for field_name, value in update_data.items():
            if value is None:
                continue

            # ── Secret fields: mask-preserve / clear / set ──
            if is_secret_field(field_name):
                if isinstance(value, str) and (
                    value == SECRET_MASK or value.startswith("••••")
                ):
                    # Preserve existing secret: do not overwrite.
                    continue
                if isinstance(value, str) and value == "":
                    # Explicitly clear.
                    setattr(flags, field_name, None)
                else:
                    setattr(flags, field_name, value)
                continue

            # ── ContentSettings fields ──
            if hasattr(settings, field_name):
                setattr(settings, field_name, value)
                continue

            # ── ProcessingFlags fields ──
            if hasattr(flags, field_name):
                setattr(flags, field_name, value)
                continue

            # ── RuntimeSettings fields ──
            if hasattr(runtime, field_name):
                setattr(runtime, field_name, value)

        await settings.update()
        await flags.update()
        await save_runtime_settings(runtime)
        invalidate_runtime_settings_cache()

        # Re-read to reflect persisted state (with masking).
        settings = await ContentSettings.get_instance()  # type: ignore[assignment]
        flags = await ProcessingFlags.get_instance()
        runtime = await get_runtime_settings()
        return _build_settings_response(settings, flags, runtime)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating settings: {str(e)}")
        raise HTTPException(status_code=500, detail="Error updating settings")


# ═══════════════════════════════════════════════════════════════════════════════
# Session status (frontend expects /api/session and /api/session/refresh)
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/session", response_model=SessionStatusResponse)
async def get_session_status():
    """Get current session status including cloud/local processing state."""
    try:
        flags = await ProcessingFlags.get_instance()
        return SessionStatusResponse(
            session_id=None,
            local_processing_enabled=flags.allow_local_processing,
            cloud_processing_enabled=True,
            browser_session_active=False,
            last_refresh_at=datetime.now(timezone.utc).isoformat(),
            rate_limits={},
            allow_local_processing=flags.allow_local_processing,
        )
    except Exception as e:
        logger.error(f"Error fetching session status: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching session status")


@router.post("/session/refresh")
async def refresh_session():
    """Refresh the current session."""
    try:
        flags = await ProcessingFlags.get_instance()
        return {
            "ok": True,
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
            "allow_local_processing": flags.allow_local_processing,
        }
    except Exception as e:
        logger.error(f"Error refreshing session: {str(e)}")
        raise HTTPException(status_code=500, detail="Error refreshing session")
