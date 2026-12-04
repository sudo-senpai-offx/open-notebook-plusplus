"""
Unified parity dispatch / service facade (Commit 20).

Thin async wrappers that delegate directly to the domain/service layer built
in Commits 1-19, so the REST API, MCP server, and CLI never duplicate
business logic. Every function here is a single-responsibility pass-through
with input normalization and structured error returns.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from open_notebook.ai.models import ProcessingFlags
from open_notebook.ai.provider_registry import get_provider_registry
from open_notebook.ai.providers import PROVIDERS
from open_notebook.ai.routing import rate_limit_state
from open_notebook.domain.content_settings import ContentSettings
from open_notebook.domain.notebook import Source
from open_notebook.domain.storytelling import StoryBeat, StorySession
from open_notebook.exceptions import NotFoundError
from open_notebook.review.analytics import get_flashcard_analytics
from open_notebook.review.store import list_due_cards, record_grade
from open_notebook.services.inbox_service import InboxService
from open_notebook.services.runtime_settings import (
    SECRET_MASK,
    get_runtime_settings,
    is_secret_field,
)
from open_notebook.services.storytelling_engine import StorytellingEngine
from open_notebook.services.style_scorer_service import StyleScorerService
from open_notebook.services.transformation_engine import TransformationEngine
from open_notebook.utils.circuit_breaker import get_all_circuit_breaker_statuses

FLAG_FIELD_MAP = {
    "groq": "groq_api_key",
    "nvidia": "nvidia_api_key",
    "openrouter": "openrouter_api_key",
    "sambanova": "sambanova_api_key",
}


def _mask_secret(value: Optional[str]) -> Optional[str]:
    """Return the mask sentinel if a secret is set, None if unset."""
    if value:
        return SECRET_MASK
    return None


# ══════════════════════════════════════════════════════════════════════════════
# Providers & health
# ══════════════════════════════════════════════════════════════════════════════


async def providers_health() -> List[Dict[str, Any]]:
    """Non-destructive health summary for all registered providers.

    Mirrors GET /providers/health: circuit-breaker state, quota headroom,
    credential presence. Does NOT fire live inference requests.
    """
    registry = get_provider_registry()
    cb_statuses = await get_all_circuit_breaker_statuses()
    cb_map = {cb["name"]: cb for cb in cb_statuses}

    flags = await ProcessingFlags.get_instance()
    results: List[Dict[str, Any]] = []

    for provider_id, spec in PROVIDERS.items():
        from open_notebook.api.credentials_service import check_env_configured

        env_configured = check_env_configured(provider_id)
        if not env_configured and provider_id in FLAG_FIELD_MAP:
            env_configured = bool(getattr(flags, FLAG_FIELD_MAP[provider_id], None))

        cb = cb_map.get(provider_id, {})

        rpm_limit = spec.rate_limit_requests
        model_for_rpm = spec.default_model or spec.provider_id
        counts = rate_limit_state._counts.get(provider_id, {}).get(model_for_rpm, {})
        current_count = counts.get("count", 0)
        rpm_remaining = max(0, rpm_limit - current_count)

        results.append(
            {
                "provider_id": provider_id,
                "registered": True,
                "available": provider_id in registry.get_all(),
                "credentials_configured": env_configured,
                "circuit_breaker": cb.get("state", "closed") if cb else "closed",
                "circuit_breaker_failure_count": cb.get("failure_count", 0)
                if cb
                else 0,
                "last_failure_time": cb.get("last_failure_time") if cb else None,
                "rpm_limit": rpm_limit,
                "rpm_remaining": rpm_remaining,
                "max_single_turn_chars": spec.max_single_turn_chars,
                "max_session_tokens": spec.max_session_tokens,
                "supports_multi_turn_ingestion": spec.supports_multi_turn_ingestion,
                "reasoning_format": spec.reasoning_format,
            }
        )

    return results


# ══════════════════════════════════════════════════════════════════════════════
# Settings (masked read / preserve-or-clear write)
# ══════════════════════════════════════════════════════════════════════════════


async def settings_get() -> Dict[str, Any]:
    """Read all settings with secrets masked (mirrors GET /settings)."""
    settings = await ContentSettings.get_instance()
    flags = await ProcessingFlags.get_instance()
    runtime = await get_runtime_settings()

    ds_session_id = flags.deepseek_ds_session_id
    ds_auth_token = flags.deepseek_authorization_token
    gemini_key = flags.gemini_api_key

    return {
        # Content settings
        "default_content_processing_engine_doc": settings.default_content_processing_engine_doc,
        "default_content_processing_engine_url": settings.default_content_processing_engine_url,
        "default_embedding_option": settings.default_embedding_option,
        "auto_delete_files": settings.auto_delete_files,
        "docling_ocr": settings.docling_ocr,
        "docling_formulas": settings.docling_formulas,
        "docling_vision": settings.docling_vision,
        "youtube_preferred_languages": settings.youtube_preferred_languages,
        "allow_local_processing": flags.allow_local_processing,
        # Provider / session URLs
        "deepseek_ds_session_id": _mask_secret(ds_session_id),
        "deepseek_authorization_token": _mask_secret(ds_auth_token),
        "deepseek_pc_url": flags.deepseek_pc_url,
        "google_ai_mode_url": flags.google_ai_mode_url,
        "lightpanda_cdp_url": flags.lightpanda_cdp_url,
        "gemini_api_key": _mask_secret(gemini_key),
        "duck_ai_url": flags.duck_ai_url,
        "duck_ai_default_model": flags.duck_ai_default_model,
        "ollama_base_url": flags.ollama_url,
        # Session-level cloud/local switching
        "session_cloud_local_switching": flags.session_cloud_local_switching,
        "session_auto_compaction_threshold": flags.session_auto_compaction_threshold,
        "session_auto_compaction_hard_limit": flags.session_auto_compaction_hard_limit,
        "session_high_priority_timeout_days": flags.session_high_priority_timeout_days,
        "session_lazy_load_enabled": flags.session_lazy_load_enabled,
        # 1. Providers & Routing
        "fallback_chain": runtime.fallback_chain,
        "provider_rpm_limits": runtime.provider_rpm_limits,
        # 2. Context & Preprocessing
        "deepseek_max_single_turn_chars": runtime.deepseek_max_single_turn_chars,
        "ack_chunk_chars": runtime.ack_chunk_chars,
        "rolling_history_turns": runtime.rolling_history_turns,
        "default_artifact_tier": runtime.default_artifact_tier,
        # 3. Learning & Generation Pipelines
        "fsrs_desired_retention": runtime.fsrs_desired_retention,
        "fsrs_new_cards_per_day": runtime.fsrs_new_cards_per_day,
        "fsrs_leech_threshold": runtime.fsrs_leech_threshold,
        "storytelling_diversion_budget_max": runtime.storytelling_diversion_budget_max,
        "style_scorer_llm_weight": runtime.style_scorer_llm_weight,
        "podcast_tts_priority": runtime.podcast_tts_priority,
        # 4. Ingestion, Sync & System
        "source_staleness_threshold_hours": runtime.source_staleness_threshold_hours,
        "inbox_auto_sync_enabled": runtime.inbox_auto_sync_enabled,
        # Secret configuration flags
        "deepseek_authorization_token_configured": bool(ds_auth_token),
        "deepseek_ds_session_id_configured": bool(ds_session_id),
        "gemini_api_key_configured": bool(gemini_key),
    }


async def settings_update(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Update settings with secret preserve-on-mask / clear-on-empty semantics.

    Mirrors PUT /settings: a secret field equal to the mask sentinel is
    omitted (backend preserves the existing secret); ``""`` clears it.
    Returns the re-read (masked) settings document.
    """
    from api.models import SettingsUpdate
    from api.routers.settings import update_settings as _router_update

    update_data = {k: v for k, v in patch.items() if v is not None}

    for field_name, value in list(update_data.items()):
        if is_secret_field(field_name):
            if isinstance(value, str) and value == SECRET_MASK:
                # Preserve existing secret: drop from payload.
                del update_data[field_name]
            elif isinstance(value, str) and value == "":
                # Explicit clear: keep as "".
                pass
            # anything else -> store the new value (kept as-is)

    result = await _router_update(SettingsUpdate(**update_data))
    return result.model_dump() if hasattr(result, "model_dump") else dict(result)


# ══════════════════════════════════════════════════════════════════════════════
# Source artifacts
# ══════════════════════════════════════════════════════════════════════════════


async def sources_artifacts(
    source_id: str, tier: Optional[str] = None
) -> Dict[str, Any]:
    """Fetch a source's multi-resolution artifacts.

    Returns the full ``artifacts`` dict, or a single tier when ``tier`` is
    one of ``raw``, ``dense_facts``, ``hierarchical_summary``.
    """
    src = await Source.get(source_id)
    if not src:
        raise NotFoundError(f"Source {source_id} not found")
    artifacts = src.artifacts or {}
    if tier:
        return {tier: artifacts.get(tier)}
    return artifacts


# ══════════════════════════════════════════════════════════════════════════════
# Transformations
# ══════════════════════════════════════════════════════════════════════════════


async def transformations_run(
    *,
    template_id: str,
    inputs: List[Dict[str, Any]],
    model_tier: str = "local",
    model: Optional[str] = None,
    temperature: float = 0.7,
    is_sandbox: bool = True,
    artifact_tier: Optional[str] = None,
    source_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a single regulated transformation via TransformationEngine."""
    from open_notebook.domain.transformation import Transformation

    template = await Transformation.get(template_id)
    if not template:
        raise NotFoundError(f"Transformation {template_id} not found")

    engine = TransformationEngine()
    return await engine.execute(
        template=template,
        inputs=inputs,
        model_tier=model_tier,
        model=model,
        temperature=temperature,
        is_sandbox=is_sandbox,
        artifact_tier=artifact_tier,
        source_id=source_id,
    )


async def transformations_chain(
    *,
    steps: List[Dict[str, Any]],
    inputs: List[Dict[str, Any]],
    model_tier: str = "local",
) -> List[Dict[str, Any]]:
    """Run a chain of transformations (A -> B -> C).

    Each step is {template_id, artifact_tier, ...}. Output of one step is
    fed as input to the next via ``chain_ids`` for cache separation.
    """
    engine = TransformationEngine()
    results: List[Dict[str, Any]] = []
    chain_ids: List[str] = []
    current_inputs = inputs

    for step in steps:
        template_id = step["template_id"]
        from open_notebook.domain.transformation import Transformation

        template = await Transformation.get(template_id)
        if not template:
            raise NotFoundError(f"Transformation {template_id} not found")

        result = await engine.execute(
            template=template,
            inputs=current_inputs,
            model_tier=step.get("model_tier", model_tier),
            artifact_tier=step.get("artifact_tier"),
            chain_ids=chain_ids or None,
            source_id=step.get("source_id"),
        )
        results.append(result)
        chain_ids.append(str(template.id))
        # Feed the output text as the next step's input.
        current_inputs = [
            {
                "text": result.get("output", ""),
                "chunk_id": "chain-step",
                "source_id": step.get("source_id"),
            }
        ]

    return results


# ══════════════════════════════════════════════════════════════════════════════
# Flashcards / review
# ══════════════════════════════════════════════════════════════════════════════


async def flashcards_due(
    notebook_id: Optional[str] = None, limit: int = 50
) -> List[Dict[str, Any]]:
    """Cards due for review (FSRS-aware, new_cards_per_day capped)."""
    return await list_due_cards(limit=limit, notebook_id=notebook_id)


async def flashcards_grade(
    card_id: str, rating: str, duration_ms: int = 0
) -> Dict[str, Any]:
    """Apply one FSRS-5 grade and persist the before/after snapshot."""
    return await record_grade(
        card_id=card_id, rating=rating, duration_ms=duration_ms
    )


async def flashcards_analytics(
    notebook_id: Optional[str] = None, leech_threshold: Optional[int] = None
) -> Dict[str, Any]:
    """Study analytics: due breakdown, forecast, retention, leeches."""
    return await get_flashcard_analytics(
        notebook_id=notebook_id, leech_threshold=leech_threshold
    )


# ══════════════════════════════════════════════════════════════════════════════
# Inbox
# ══════════════════════════════════════════════════════════════════════════════


async def inbox_list(
    channel: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """List inbox items, optionally filtered by channel and status."""
    items = await InboxService.list_items(
        channel=channel, status=status, limit=limit, offset=offset
    )
    return [
        {
            "id": str(item.id),
            "channel": item.channel,
            "external_id": item.external_id,
            "title": item.title,
            "sender_or_feed": item.sender_or_feed,
            "content": item.content,
            "url": item.url,
            "status": item.status,
            "promoted_source_id": item.promoted_source_id,
            "received_at": item.received_at.isoformat()
            if item.received_at
            else None,
            "fetched_at": item.fetched_at.isoformat()
            if item.fetched_at
            else None,
        }
        for item in items
    ]


async def inbox_sync_rss(feed_url: str, account_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Fetch an RSS/Atom feed and upsert entries into inbox_item."""
    items = await InboxService.sync_rss_feed(feed_url=feed_url, account_id=account_id)
    return [
        {
            "id": str(item.id),
            "title": item.title,
            "external_id": item.external_id,
            "status": item.status,
        }
        for item in items
    ]


async def inbox_promote(item_id: str, notebook_id: str) -> Dict[str, Any]:
    """Promote an inbox item to triaged status."""
    item = await InboxService.update_status(item_id, "triaged")
    return {
        "id": str(item.id),
        "status": item.status,
        "promoted_source_id": item.promoted_source_id,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Storytelling
# ══════════════════════════════════════════════════════════════════════════════


async def storytelling_session_action(
    *,
    action: str,
    session_id: Optional[str] = None,
    notebook_id: Optional[str] = None,
    title: Optional[str] = None,
    premise: Optional[str] = None,
    tone: str = "dramatic",
    beat_id: Optional[str] = None,
    beat_type: str = "spine",
    summary: Optional[str] = None,
    content: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute a storytelling session/beat action.

    Actions: create, advance, divert, jump, get_session, list_sessions,
    get_beat_tree, create_beat.
    """
    if action == "create":
        if not notebook_id or not title or not premise:
            raise ValueError("notebook_id, title, premise required for create")
        session = StorySession(
            notebook_id=notebook_id,
            title=title,
            premise=premise,
            tone=tone,
        )
        data = session.model_dump(exclude={"id", "created", "updated"})
        from open_notebook.database.repository import repo_create

        result = await repo_create("story_session", data)
        session.id = str(result.get("id")) if result.get("id") else None
        return {
            "session_id": session.id,
            "stage": "spine",
            "status": session.status,
        }

    if action == "get_session":
        if not session_id:
            raise ValueError("session_id required for get_session")
        session = await StorytellingEngine.get_session(session_id)
        return {
            "session_id": str(session.id),
            "notebook_id": session.notebook_id,
            "title": session.title,
            "tone": session.tone,
            "current_anchor_index": session.current_anchor_index,
            "diversion_budget_max": session.diversion_budget_max,
            "remaining_diversion_budget": session.remaining_diversion_budget,
            "status": session.status,
        }

    if action == "list_sessions":
        sessions = await StorytellingEngine.list_sessions(
            notebook_id=notebook_id
        )
        return {
            "sessions": [
                {
                    "session_id": str(s.id),
                    "title": s.title,
                    "tone": s.tone,
                    "status": s.status,
                    "current_anchor_index": s.current_anchor_index,
                }
                for s in sessions
            ]
        }

    if action == "get_beat_tree":
        if not session_id:
            raise ValueError("session_id required for get_beat_tree")
        beats = await StorytellingEngine.get_beat_tree(session_id)
        return {
            "beats": [
                {
                    "beat_id": str(b.id),
                    "beat_type": b.beat_type,
                    "summary": b.summary,
                    "created": str(b.created) if b.created else None,
                }
                for b in beats
            ]
        }

    if action == "create_beat":
        if not session_id or not beat_type or not summary:
            raise ValueError(
                "session_id, beat_type, summary required for create_beat"
            )
        beat = StoryBeat(
            session_id=session_id,
            beat_type=beat_type,
            summary=summary,
            content=content or "",
        )
        beat = await StorytellingEngine._create_beat(beat)
        return {"beat_id": str(beat.id), "beat_type": beat.beat_type}

    if action in ("advance", "divert", "jump"):
        if not session_id:
            raise ValueError("session_id required for advance/divert/jump")
        session = await StorytellingEngine.get_session(session_id)
        if action == "advance":
            session.current_anchor_index = min(
                session.current_anchor_index + 1,
                len(session.canon_anchors) - 1,
            )
        elif action == "divert":
            if session.remaining_diversion_budget > 0:
                session.remaining_diversion_budget -= 1
        elif action == "jump":
            pass  # jump target handled by caller via beat creation
        session.updated = datetime.now(timezone.utc)
        from open_notebook.database.repository import repo_update

        await repo_update(
            "story_session",
            session.id,
            session.model_dump(exclude={"id", "created"}),
        )
        return {
            "session_id": str(session.id),
            "action": action,
            "current_anchor_index": session.current_anchor_index,
            "remaining_diversion_budget": session.remaining_diversion_budget,
        }

    raise ValueError(f"unknown storytelling action: {action}")


# ══════════════════════════════════════════════════════════════════════════════
# Style scorer
# ══════════════════════════════════════════════════════════════════════════════


async def style_score(
    profile_id: str, draft_text: str
) -> Dict[str, Any]:
    """Score a draft against a style profile (hybrid stylometric + LLM)."""
    run = await StyleScorerService.score_draft(
        profile_id=profile_id, draft_text=draft_text
    )
    return {
        "run_id": str(run.id),
        "profile_id": run.profile_id,
        "overall_score": run.overall_score,
        "dimension_scores": run.dimension_scores,
        "deterministic_metrics": run.deterministic_metrics.model_dump(),
        "baseline_comparison": run.baseline_comparison,
        "rubric_evaluation": run.rubric_evaluation,
        "rewrite_deltas": run.rewrite_deltas,
        "created": str(run.created) if run.created else None,
    }


async def style_calibrate(
    profile_id: str, exemplar_texts: List[str]
) -> Dict[str, Any]:
    """Re-calibrate a profile: replace reference texts and recompute fingerprint."""
    profile = await StyleScorerService.calibrate_profile(
        profile_id=profile_id, exemplar_texts=exemplar_texts
    )
    return {
        "profile_id": str(profile.id),
        "name": profile.name,
        "baseline_fingerprint": profile.baseline_fingerprint.model_dump(),
        "rubric_dimensions": profile.rubric_dimensions,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Sync manifest
# ══════════════════════════════════════════════════════════════════════════════


async def sync_export_manifest(
    include_runtime_settings: bool = True,
    include_secrets: bool = False,
    root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Export the full sync manifest to `root` (default: sync dir).

    Delegates to ``open_notebook.sync.exchange.export_all``. Returns the
    manifest dict including schema_version, device, counts, and
    (optionally) runtime_settings; secrets are masked unless
    ``include_secrets=True`` is explicitly requested.
    """
    from open_notebook.sync.exchange import export_all, sync_dir

    root = root or Path(sync_dir())
    manifest = await export_all(device="onpp-cli", root=root)
    if include_runtime_settings:
        from api.routers.settings import sync_manifest as _manifest_endpoint

        settings_manifest = await _manifest_endpoint(include_secrets=include_secrets)
        manifest["runtime_settings"] = settings_manifest.get("runtime_settings", {})
    return manifest


async def sync_import_all(
    root: Optional[Path] = None, dry_run: bool = False
) -> Dict[str, Any]:
    """Import everything under `root` (default: sync dir) by stable id.

    Delegates to ``open_notebook.sync.exchange.import_all``. Last-write-wins
    on ``updated``; stale entries are counted as ``skipped_stale``.
    """
    from open_notebook.sync.exchange import import_all, sync_dir

    root = root or Path(sync_dir())
    return await import_all(root=root, dry_run=dry_run)
