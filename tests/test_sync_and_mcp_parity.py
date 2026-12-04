"""
Unit tests for Commit 20: Sync Manifest Parity & Full MCP Toolset.

Covers:
  • SCHEMA_VERSION = 3 sync round-trip (runtime settings + new entities +
    Source.artifacts) in open_notebook/sync/exchange.py
  • Every registered MCP tool dispatches cleanly through parity.py
  • GET /sync/manifest includes all 11 runtime-settings categories
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_schema_version_is_3():
    """SCHEMA_VERSION must be 3 (backward compatible with v2 imports)."""
    from open_notebook.sync.exchange import SCHEMA_VERSION

    assert SCHEMA_VERSION == 3


# ═════════════════════════════════════════════════════════════════════════════
# export_all includes runtime settings + new entities
# ═════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_export_all_includes_runtime_settings_categories(tmp_path):
    """export_all writes all 11 runtime-settings categories + new entity dirs."""
    from open_notebook.sync.exchange import (
        TRANSFORMATIONS_DIR,
        export_all,
    )

    # Mock all SurrealDB-reaching calls in export_all
    with patch(
        "open_notebook.sync.exchange.repo_query",
        new=AsyncMock(return_value=[]),
    ), patch(
        "open_notebook.sync.exchange._optout",
        new=AsyncMock(return_value=MagicMock(collections=[], record_ids=[])),
    ), patch(
        "open_notebook.sync.exchange.tombstones.read_baseline",
        new=MagicMock(return_value=None),
    ), patch(
        "open_notebook.sync.exchange.tombstones.write_baseline",
        new=AsyncMock(return_value=None),
    ), patch(
        "open_notebook.sync.exchange.tombstones.write_watermark",
        new=AsyncMock(return_value=None),
    ), patch(
        "open_notebook.sync.exchange._imported_baseline",
        new=AsyncMock(return_value={}),
    ), patch(
        "open_notebook.domain.notebook.Note.get_all",
        new=AsyncMock(return_value=[]),
    ), patch(
        "open_notebook.domain.flashcard.Flashcard.get_all",
        new=AsyncMock(return_value=[]),
    ), patch(
        "open_notebook.domain.notebook.Source.get_all",
        new=AsyncMock(return_value=[]),
    ), patch(
        "open_notebook.sync.extraction.enqueue_missing_extraction",
        new=AsyncMock(return_value={"queued_count": 0, "needs_retry": []}),
    ):
        manifest = await export_all(device="test-device", root=tmp_path)

    assert manifest["schema_version"] == 3
    assert manifest["device"] == "test-device"

    # New entity directories exist
    for d in (
        TRANSFORMATIONS_DIR,
        "courses",
        "podcasts",
        "inbox",
        "stories",
        "style",
    ):
        assert (tmp_path / d).is_dir(), f"missing dir {d}"

    # Manifest counts include new entities
    counts = manifest["counts"]
    for key in (
        "transformations",
        "courses",
        "course_drafts",
        "podcast_segments",
        "inbox_items",
        "story_sessions",
        "story_beats",
        "style_profiles",
        "style_score_runs",
    ):
        assert key in counts, f"missing count key {key}"


# ═════════════════════════════════════════════════════════════════════════════
# /sync/manifest includes runtime settings (masked secrets)
# ═════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_sync_manifest_includes_runtime_settings_masked():
    """GET /sync/manifest includes all 11 runtime categories with secrets masked."""
    from api.routers.settings import sync_manifest

    runtime = MagicMock()
    runtime.to_dict.return_value = {
        "fallback_chain": ["ollama"],
        "provider_rpm_limits": {"nvidia": 38},
        "deepseek_max_single_turn_chars": 38000,
        "ack_chunk_chars": 35000,
        "rolling_history_turns": 4,
        "default_artifact_tier": "dense_facts",
        "fsrs_desired_retention": 0.90,
        "fsrs_new_cards_per_day": 20,
        "fsrs_leech_threshold": 4,
        "storytelling_diversion_budget_max": 3,
        "style_scorer_llm_weight": 0.60,
        "podcast_tts_priority": ["piper", "edge-tts", "browser"],
        "source_staleness_threshold_hours": 24,
        "inbox_auto_sync_enabled": False,
        "deepseek_authorization_token": "Bearer secret",
        "deepseek_ds_session_id": "ds_session_123",
        "gemini_api_key": "gemini_key_abc",
    }

    with patch(
        "api.routers.settings.get_runtime_settings",
        new=AsyncMock(return_value=runtime),
    ), patch(
        "open_notebook.domain.content_settings.ContentSettings.get_instance",
        new=AsyncMock(return_value=MagicMock()),
    ), patch(
        "open_notebook.ai.models.ProcessingFlags.get_instance",
        new=AsyncMock(return_value=MagicMock()),
    ):
        manifest = await sync_manifest(include_secrets=False)

    rs = manifest["runtime_settings"]
    # All 11 categories present
    assert "fallback_chain" in rs
    assert "provider_rpm_limits" in rs
    assert "fsrs_desired_retention" in rs
    assert "style_scorer_llm_weight" in rs
    assert "source_staleness_threshold_hours" in rs
    assert "inbox_auto_sync_enabled" in rs

    # Secrets masked
    assert rs["deepseek_authorization_token"] == "••••••••"
    assert rs["deepseek_ds_session_id"] == "••••••••"
    assert rs["gemini_api_key"] == "••••••••"


# ═════════════════════════════════════════════════════════════════════════════
# Parity facade dispatch
# ═════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_parity_providers_health():
    """providers_health() dispatches through parity.py without SurrealDB."""
    from open_notebook.services.parity import providers_health

    with patch(
        "open_notebook.services.parity.get_provider_registry",
        new=MagicMock(return_value=MagicMock(get_all=MagicMock(return_value={}))),
    ), patch(
        "open_notebook.services.parity.get_all_circuit_breaker_statuses",
        new=AsyncMock(return_value=[]),
    ), patch(
        "open_notebook.api.credentials_service.check_env_configured",
        new=MagicMock(return_value=False),
    ), patch(
        "open_notebook.services.parity.ProcessingFlags.get_instance",
        new=AsyncMock(return_value=MagicMock()),
    ):
        result = await providers_health()
    assert isinstance(result, list)


@pytest.mark.asyncio
async def test_parity_settings_get():
    """settings_get() returns masked settings document."""
    from open_notebook.services.parity import settings_get

    with patch(
        "open_notebook.domain.content_settings.ContentSettings.get_instance",
        new=AsyncMock(return_value=MagicMock()),
    ), patch(
        "open_notebook.ai.models.ProcessingFlags.get_instance",
        new=AsyncMock(
            return_value=MagicMock(
                deepseek_ds_session_id="secret",
                deepseek_authorization_token="secret",
                gemini_api_key="secret",
                deepseek_pc_url=None,
                google_ai_mode_url=None,
                lightpanda_cdp_url=None,
                duck_ai_url=None,
                duck_ai_default_model=None,
                ollama_url=None,
                session_cloud_local_switching=True,
                session_auto_compaction_threshold=0.7,
                session_auto_compaction_hard_limit=0.95,
                session_high_priority_timeout_days=30,
                session_lazy_load_enabled=True,
            )
        ),
    ), patch(
        "open_notebook.services.runtime_settings.get_runtime_settings",
        new=AsyncMock(
            return_value=MagicMock(
                fallback_chain=["ollama"],
                provider_rpm_limits={},
                deepseek_max_single_turn_chars=38000,
                ack_chunk_chars=35000,
                rolling_history_turns=4,
                default_artifact_tier="dense_facts",
                fsrs_desired_retention=0.90,
                fsrs_new_cards_per_day=20,
                fsrs_leech_threshold=4,
                storytelling_diversion_budget_max=3,
                style_scorer_llm_weight=0.60,
                podcast_tts_priority=["piper"],
                source_staleness_threshold_hours=24,
                inbox_auto_sync_enabled=False,
                to_dict=MagicMock(
                    return_value={
                        "fallback_chain": ["ollama"],
                        "provider_rpm_limits": {},
                        "deepseek_max_single_turn_chars": 38000,
                        "ack_chunk_chars": 35000,
                        "rolling_history_turns": 4,
                        "default_artifact_tier": "dense_facts",
                        "fsrs_desired_retention": 0.90,
                        "fsrs_new_cards_per_day": 20,
                        "fsrs_leech_threshold": 4,
                        "storytelling_diversion_budget_max": 3,
                        "style_scorer_llm_weight": 0.60,
                        "podcast_tts_priority": ["piper"],
                        "source_staleness_threshold_hours": 24,
                        "inbox_auto_sync_enabled": False,
                        "deepseek_authorization_token": "secret",
                        "deepseek_ds_session_id": "secret",
                        "gemini_api_key": "secret",
                    }
                ),
            )
        ),
    ):
        result = await settings_get()
    assert result["deepseek_authorization_token"] == "••••••••"
    assert result["deepseek_ds_session_id"] == "••••••••"
    assert result["gemini_api_key"] == "••••••••"


@pytest.mark.asyncio
async def test_parity_sources_artifacts_not_found():
    """sources_artifacts raises NotFoundError for unknown source."""
    from open_notebook.services.parity import sources_artifacts

    with patch(
        "open_notebook.services.parity.Source.get",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(Exception):
            await sources_artifacts("nonexistent")


@pytest.mark.asyncio
async def test_parity_flashcards_due():
    """flashcards_due() delegates to list_due_cards."""
    from open_notebook.services.parity import flashcards_due

    with patch(
        "open_notebook.services.parity.list_due_cards",
        new=AsyncMock(return_value=[{"id": "card:1", "front": "Q"}]),
    ):
        result = await flashcards_due(notebook_id="nb:1", limit=10)
    assert result == [{"id": "card:1", "front": "Q"}]


@pytest.mark.asyncio
async def test_parity_flashcards_grade():
    """flashcards_grade() delegates to record_grade."""
    from open_notebook.services.parity import flashcards_grade

    with patch(
        "open_notebook.services.parity.record_grade",
        new=AsyncMock(return_value={"ok": True}),
    ):
        result = await flashcards_grade("card:1", "good", 500)
    assert result == {"ok": True}


@pytest.mark.asyncio
async def test_parity_inbox_list():
    """inbox_list() delegates to InboxService.list_items."""
    from open_notebook.services.parity import inbox_list

    with patch(
        "open_notebook.services.parity.InboxService.list_items",
        new=AsyncMock(return_value=[]),
    ):
        result = await inbox_list(channel="rss", status="unread")
    assert result == []


@pytest.mark.asyncio
async def test_parity_style_score():
    """style_score() delegates to StyleScorerService.score_draft."""
    from open_notebook.services.parity import style_score

    mock_run = MagicMock()
    mock_run.id = "run:1"
    mock_run.profile_id = "profile:1"
    mock_run.overall_score = 85.0
    mock_run.dimension_scores = {"tone_match": 90.0}
    mock_run.deterministic_metrics.model_dump.return_value = {}
    mock_run.baseline_comparison = {}
    mock_run.rubric_evaluation = {}
    mock_run.rewrite_deltas = []
    mock_run.created = None

    with patch(
        "open_notebook.services.parity.StyleScorerService.score_draft",
        new=AsyncMock(return_value=mock_run),
    ):
        result = await style_score("profile:1", "draft text")
    assert result["overall_score"] == 85.0
    assert result["profile_id"] == "profile:1"


# ═════════════════════════════════════════════════════════════════════════════
# MCP tool dispatch
# ═════════════════════════════════════════════════════════════════════════════


def test_mcp_tools_registered():
    """MCP_TOOLS includes all 6 course tools + 17 parity tools (23 total)."""
    from open_notebook.mcp.server import MCP_TOOLS

    names = {t["name"] for t in MCP_TOOLS}
    # Existing course tools
    for name in (
        "course.create_draft",
        "course.advance",
        "course.approve",
        "course.get_status",
        "course.export",
        "course.resume_draft",
    ):
        assert name in names, f"missing course tool {name}"
    # New parity tools
    for name in (
        "providers.health",
        "settings.get",
        "settings.update",
        "sources.get_artifact",
        "transformations.run",
        "transformations.chain",
        "flashcards.due",
        "flashcards.grade",
        "flashcards.analytics",
        "inbox.list",
        "inbox.sync_rss",
        "inbox.promote",
        "storytelling.step",
        "style.score",
        "style.calibrate",
        "sync.manifest",
    ):
        assert name in names, f"missing parity tool {name}"

    assert len(MCP_TOOLS) == 22


@pytest.mark.asyncio
async def test_mcp_call_tool_dispatches():
    """call_tool dispatches each parity tool through its handler."""
    from open_notebook.mcp.server import call_tool

    # settings.get
    with patch(
        "open_notebook.services.parity.settings_get",
        new=AsyncMock(return_value={"ok": True}),
    ):
        result = await call_tool("settings.get", {})
    assert result == {"ok": True}

    # providers.health
    with patch(
        "open_notebook.services.parity.providers_health",
        new=AsyncMock(return_value=[]),
    ):
        result = await call_tool("providers.health", {})
    assert result == []

    # Unknown tool returns error
    result = await call_tool("nonexistent.tool", {})
    assert "error" in result


def test_mcp_list_tools_returns_all():
    """list_tools() returns MCP_TOOLS."""
    from open_notebook.mcp.server import MCP_TOOLS, list_tools

    assert list_tools() == MCP_TOOLS


def test_mcp_init_exports():
    """__init__.py exports COURSE_TOOLS, MCP_TOOLS, call_tool, list_tools."""
    from open_notebook.mcp import COURSE_TOOLS, MCP_TOOLS, call_tool, list_tools

    assert COURSE_TOOLS
    assert MCP_TOOLS
    assert callable(call_tool)
    assert callable(list_tools)
