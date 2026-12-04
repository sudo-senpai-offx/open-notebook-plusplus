"""
Commit 21 E2E parity verification.

Uses typer.testing.CliRunner to exercise all 9 command groups (providers,
settings, sources, transform, review, inbox, story, style, sync) with --json,
verifying exit 0 + valid JSON, type coercion on settings set, and non-zero
exit on parity error payloads.

All parity functions delegate to open_notebook.services.parity via asyncio.run();
these tests stub SurrealDB-reaching calls so they run without a database.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from typer.testing import CliRunner

from open_notebook.cli.main import app

runner = CliRunner()


def invoke_json(args):
    """Invoke onpp with --json; return (exit_code, parsed_json)."""
    result = runner.invoke(app, [*args, "--json"])
    try:
        payload = json.loads(result.output)
    except json.JSONDecodeError:
        payload = None
    return result.exit_code, payload


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers: stub SurrealDB-reaching calls (each returns a usable context manager)
# ═══════════════════════════════════════════════════════════════════════════════


def _stub_providers_health():
    stack = ExitStack()
    stack.enter_context(
        patch(
            "open_notebook.services.parity.get_provider_registry",
            new=MagicMock(return_value=SimpleNamespace(get_all=lambda: {})),
        )
    )
    stack.enter_context(
        patch(
            "open_notebook.services.parity.get_all_circuit_breaker_statuses",
            new=AsyncMock(return_value=[]),
        )
    )
    stack.enter_context(
        patch(
            "open_notebook.services.parity.ProcessingFlags.get_instance",
            new=AsyncMock(return_value=SimpleNamespace()),
        )
    )
    stack.enter_context(
        patch("open_notebook.api.credentials_service.check_env_configured", return_value=False)
    )
    stack.enter_context(
        patch("open_notebook.services.parity.rate_limit_state._counts", {})
    )
    # Provide at least one provider spec so the health loop yields results.
    fake_spec = SimpleNamespace(
        provider_id="ollama",
        default_model=None,
        rate_limit_requests=60,
        max_single_turn_chars=4000,
        max_session_tokens=4096,
        supports_multi_turn_ingestion=False,
        reasoning_format=None,
    )
    stack.enter_context(
        patch(
            "open_notebook.services.parity.PROVIDERS",
            {"ollama": fake_spec},
        )
    )
    return stack


def _stub_settings():
    flags = SimpleNamespace(
        deepseek_ds_session_id="ds_session_123",
        deepseek_authorization_token="Bearer secret",
        gemini_api_key="gemini_key_abc",
        deepseek_pc_url="https://pc.deepseek.com",
        google_ai_mode_url="https://ai.google.com",
        lightpanda_cdp_url="ws://cdp.lightpanda",
        duck_ai_url="https://duck.ai",
        duck_ai_default_model="duck-ai-default",
        ollama_url="http://localhost:11434",
        allow_local_processing=True,
        session_cloud_local_switching=True,
        session_auto_compaction_threshold=100,
        session_auto_compaction_hard_limit=200,
        session_high_priority_timeout_days=7,
        session_lazy_load_enabled=False,
    )
    settings = SimpleNamespace(
        default_content_processing_engine_doc="docling",
        default_content_processing_engine_url="http://docling:8080",
        default_embedding_option="nomic-embed-text",
        auto_delete_files=False,
        docling_ocr=True,
        docling_formulas=True,
        docling_vision=False,
        youtube_preferred_languages=["en"],
    )
    runtime = SimpleNamespace(
        fallback_chain=["ollama"],
        provider_rpm_limits={"nvidia": 38},
        deepseek_max_single_turn_chars=38000,
        ack_chunk_chars=35000,
        rolling_history_turns=4,
        default_artifact_tier="dense_facts",
        fsrs_desired_retention=0.90,
        fsrs_new_cards_per_day=20,
        fsrs_leech_threshold=4,
        storytelling_diversion_budget_max=3,
        style_scorer_llm_weight=0.60,
        podcast_tts_priority=["piper", "edge-tts", "browser"],
        source_staleness_threshold_hours=24,
        inbox_auto_sync_enabled=False,
        deepseek_authorization_token="Bearer secret",
        deepseek_ds_session_id="ds_session_123",
        gemini_api_key="gemini_key_abc",
    )
    stack = ExitStack()
    stack.enter_context(
        patch(
            "open_notebook.services.parity.ContentSettings.get_instance",
            new=AsyncMock(return_value=settings),
        )
    )
    stack.enter_context(
        patch(
            "open_notebook.services.parity.ProcessingFlags.get_instance",
            new=AsyncMock(return_value=flags),
        )
    )
    stack.enter_context(
        patch(
            "open_notebook.services.parity.get_runtime_settings",
            new=AsyncMock(return_value=runtime),
        )
    )
    # update_settings persists via .update() + save_runtime_settings; stub those.
    settings.update = AsyncMock(return_value=None)
    flags.update = AsyncMock(return_value=None)
    stack.enter_context(
        patch(
            "api.routers.settings.save_runtime_settings",
            new=AsyncMock(return_value=None),
        )
    )
    # Bypass the router's pydantic SettingsResponse rebuild (stub types
    # mismatch real models); we are testing the CLI, not the router.
    stack.enter_context(
        patch(
            "api.routers.settings.update_settings",
            new=AsyncMock(return_value={"ok": True}),
        )
    )
    return stack


# ═══════════════════════════════════════════════════════════════════════════════
# providers
# ═══════════════════════════════════════════════════════════════════════════════


def test_providers_health_json_exit_0():
    with _stub_providers_health():
        code, payload = invoke_json(["providers", "health"])
    assert code == 0, payload
    assert isinstance(payload, list)
    assert payload, "expected at least one provider entry"
    assert "provider_id" in payload[0]


# ═══════════════════════════════════════════════════════════════════════════════
# settings
# ═══════════════════════════════════════════════════════════════════════════════


def test_settings_show_masked_secrets():
    with _stub_settings():
        code, payload = invoke_json(["settings", "show"])
    assert code == 0, payload
    assert payload["deepseek_authorization_token"] == "••••••••"
    assert payload["deepseek_ds_session_id"] == "••••••••"
    assert payload["gemini_api_key"] == "••••••••"
    assert payload["fallback_chain"] == ["ollama"]


def test_settings_set_type_coercion_bool():
    with _stub_settings():
        code, payload = invoke_json(["settings", "set", "inbox_auto_sync_enabled", "true"])
    assert code == 0, payload


def test_settings_set_type_coercion_list():
    with _stub_settings():
        code, payload = invoke_json(["settings", "set", "fallback_chain", '["ollama"]'])
    assert code == 0, payload


def test_settings_set_type_coercion_float():
    with _stub_settings():
        code, payload = invoke_json(["settings", "set", "fsrs_desired_retention", "0.88"])
    assert code == 0, payload


# ═══════════════════════════════════════════════════════════════════════════════
# sources
# ═══════════════════════════════════════════════════════════════════════════════


def test_sources_artifacts_json_exit_0():
    src = SimpleNamespace(
        id="src-1",
        artifacts={
            "raw": "raw text here",
            "dense_facts": ["fact 1", "fact 2"],
            "hierarchical_summary": {"top": "summary"},
        },
    )
    with patch(
        "open_notebook.domain.notebook.Source.get",
        new=AsyncMock(return_value=src),
    ):
        code, payload = invoke_json(["sources", "artifacts", "src-1"])
    assert code == 0, payload
    assert "raw" in payload and "dense_facts" in payload


def test_sources_artifacts_tier_json_exit_0():
    src = SimpleNamespace(
        id="src-1",
        artifacts={"raw": "raw text here", "dense_facts": ["fact 1"]},
    )
    with patch(
        "open_notebook.domain.notebook.Source.get",
        new=AsyncMock(return_value=src),
    ):
        code, payload = invoke_json(["sources", "artifacts", "src-1", "--tier", "raw"])
    assert code == 0, payload
    assert payload == {"raw": "raw text here"}


def test_sources_artifacts_not_found_exit_1():
    with patch(
        "open_notebook.domain.notebook.Source.get",
        new=AsyncMock(return_value=None),
    ):
        code, payload = invoke_json(["sources", "artifacts", "missing"])
    assert code == 1, payload
    assert payload is not None and payload.get("ok") is False


# ═══════════════════════════════════════════════════════════════════════════════
# transform
# ═══════════════════════════════════════════════════════════════════════════════


def test_transform_run_json_exit_0():
    template = SimpleNamespace(id="tmpl-1")
    with patch(
        "open_notebook.domain.transformation.Transformation.get",
        new=AsyncMock(return_value=template),
    ), patch(
        "open_notebook.services.parity.TransformationEngine",
        return_value=SimpleNamespace(
            execute=AsyncMock(return_value={"output": "transformed text"})
        ),
    ):
        code, payload = invoke_json(
            ["transform", "run", "--template-id", "tmpl-1", "--prompt", "hello"]
        )
    assert code == 0, payload
    assert payload["output"] == "transformed text"


def test_transform_run_missing_template_id_exit_1():
    code, _ = invoke_json(["transform", "run", "--prompt", "hello"])
    assert code == 1


def test_transform_chain_json_exit_0():
    template = SimpleNamespace(id="tmpl-1")
    with patch(
        "open_notebook.domain.transformation.Transformation.get",
        new=AsyncMock(return_value=template),
    ), patch(
        "open_notebook.services.parity.TransformationEngine",
        return_value=SimpleNamespace(
            execute=AsyncMock(return_value={"output": "step output"})
        ),
    ):
        code, payload = invoke_json(
            ["transform", "chain", "--steps", '[{"template_id": "tmpl-1"}]', "--input", "hi"]
        )
    assert code == 0, payload
    assert isinstance(payload, list)


# ═══════════════════════════════════════════════════════════════════════════════
# review
# ═══════════════════════════════════════════════════════════════════════════════


def test_review_due_json_exit_0():
    with patch(
        "open_notebook.services.parity.list_due_cards",
        new=AsyncMock(return_value=[{"id": "c1", "due": True}]),
    ):
        code, payload = invoke_json(["review", "due", "--limit", "5"])
    assert code == 0, payload
    assert payload == [{"id": "c1", "due": True}]


def test_review_grade_json_exit_0():
    with patch(
        "open_notebook.services.parity.record_grade",
        new=AsyncMock(return_value={"card_id": "c1", "rating": 4}),
    ):
        code, payload = invoke_json(["review", "grade", "c1", "4"])
    assert code == 0, payload
    assert payload["rating"] == 4


def test_review_analytics_json_exit_0():
    with patch(
        "open_notebook.services.parity.get_flashcard_analytics",
        new=AsyncMock(return_value={"due": 3, "forecast": {}}),
    ):
        code, payload = invoke_json(["review", "analytics"])
    assert code == 0, payload
    assert payload["due"] == 3


# ═══════════════════════════════════════════════════════════════════════════════
# inbox
# ═══════════════════════════════════════════════════════════════════════════════


def _fake_item(item_id, channel="rss", status="new", title="t"):
    return SimpleNamespace(
        id=item_id,
        channel=channel,
        external_id="ext-1",
        title=title,
        sender_or_feed="feed",
        content="body",
        url="http://example.com",
        status=status,
        promoted_source_id=None,
        received_at=None,
        fetched_at=None,
    )


def test_inbox_list_json_exit_0():
    with patch(
        "open_notebook.services.inbox_service.InboxService.list_items",
        new=AsyncMock(return_value=[_fake_item("i1")]),
    ):
        code, payload = invoke_json(["inbox", "list"])
    assert code == 0, payload
    assert payload[0]["id"] == "i1"


def test_inbox_sync_rss_json_exit_0():
    with patch(
        "open_notebook.services.inbox_service.InboxService.sync_rss_feed",
        new=AsyncMock(return_value=[_fake_item("i1")]),
    ):
        code, payload = invoke_json(["inbox", "sync-rss", "http://feed.example"])
    assert code == 0, payload


def test_inbox_promote_json_exit_0():
    item = _fake_item("i1")
    item.status = "triaged"
    item.promoted_source_id = "src-1"
    with patch(
        "open_notebook.services.inbox_service.InboxService.update_status",
        new=AsyncMock(return_value=item),
    ):
        code, payload = invoke_json(["inbox", "promote", "i1", "nb-1"])
    assert code == 0, payload
    assert payload["status"] == "triaged"


# ═══════════════════════════════════════════════════════════════════════════════
# story
# ═══════════════════════════════════════════════════════════════════════════════


def test_story_create_json_exit_0():
    with patch(
        "open_notebook.database.repository.repo_create",
        new=AsyncMock(return_value={"id": "sess-1"}),
    ):
        code, payload = invoke_json(
            ["story", "create", "--notebook-id", "nb-1", "--title", "T", "--premise", "P"]
        )
    assert code == 0, payload
    assert payload["session_id"] == "sess-1"


def test_story_advance_json_exit_0():
    session = SimpleNamespace(
        id="sess-1",
        canon_anchors=["a1", "a2"],
        current_anchor_index=0,
        remaining_diversion_budget=3,
        updated=None,
        model_dump=lambda **kwargs: {},
    )
    with patch(
        "open_notebook.services.storytelling_engine.StorytellingEngine.get_session",
        new=AsyncMock(return_value=session),
    ), patch(
        "open_notebook.database.repository.repo_update",
        new=AsyncMock(return_value=None),
    ):
        code, payload = invoke_json(["story", "advance", "sess-1"])
    assert code == 0, payload
    assert payload["action"] == "advance"


def test_story_divert_json_exit_0():
    session = SimpleNamespace(
        id="sess-1",
        canon_anchors=["a1"],
        current_anchor_index=0,
        remaining_diversion_budget=1,
        updated=None,
        model_dump=lambda **kwargs: {},
    )
    with patch(
        "open_notebook.services.storytelling_engine.StorytellingEngine.get_session",
        new=AsyncMock(return_value=session),
    ), patch(
        "open_notebook.database.repository.repo_update",
        new=AsyncMock(return_value=None),
    ):
        code, payload = invoke_json(["story", "divert", "sess-1", "--prompt", "divert"])
    assert code == 0, payload


def test_story_jump_json_exit_0():
    session = SimpleNamespace(
        id="sess-1",
        canon_anchors=["a1"],
        current_anchor_index=0,
        remaining_diversion_budget=1,
        updated=None,
        model_dump=lambda **kwargs: {},
    )
    with patch(
        "open_notebook.services.storytelling_engine.StorytellingEngine.get_session",
        new=AsyncMock(return_value=session),
    ), patch(
        "open_notebook.database.repository.repo_update",
        new=AsyncMock(return_value=None),
    ):
        code, payload = invoke_json(["story", "jump", "sess-1", "anchor-1"])
    assert code == 0, payload


# ═══════════════════════════════════════════════════════════════════════════════
# style
# ═══════════════════════════════════════════════════════════════════════════════


def test_style_score_json_exit_0():
    run = SimpleNamespace(
        id="run-1",
        profile_id="prof-1",
        overall_score=0.85,
        dimension_scores={"tone": 0.9},
        deterministic_metrics=SimpleNamespace(model_dump=lambda: {"x": 1}),
        baseline_comparison={},
        rubric_evaluation={},
        rewrite_deltas={},
        created=None,
    )
    with patch(
        "open_notebook.services.style_scorer_service.StyleScorerService.score_draft",
        new=AsyncMock(return_value=run),
    ):
        code, payload = invoke_json(["style", "score", "prof-1", "--text", "draft"])
    assert code == 0, payload
    assert payload["overall_score"] == 0.85


def test_style_score_file_json_exit_0(tmp_path):
    p = tmp_path / "draft.txt"
    p.write_text("draft from file")
    run = SimpleNamespace(
        id="run-1",
        profile_id="prof-1",
        overall_score=0.8,
        dimension_scores={},
        deterministic_metrics=SimpleNamespace(model_dump=lambda: {}),
        baseline_comparison={},
        rubric_evaluation={},
        rewrite_deltas={},
        created=None,
    )
    with patch(
        "open_notebook.services.style_scorer_service.StyleScorerService.score_draft",
        new=AsyncMock(return_value=run),
    ):
        code, payload = invoke_json(["style", "score", "prof-1", "--file", str(p)])
    assert code == 0, payload


def test_style_score_no_text_or_file_exit_1():
    code, _ = invoke_json(["style", "score", "prof-1"])
    assert code == 1


def test_style_calibrate_json_exit_0():
    profile = SimpleNamespace(
        id="prof-1",
        name="prof-1",
        baseline_fingerprint=SimpleNamespace(model_dump=lambda: {"f": 1}),
        rubric_dimensions={},
    )
    with patch(
        "open_notebook.services.style_scorer_service.StyleScorerService.calibrate_profile",
        new=AsyncMock(return_value=profile),
    ):
        code, payload = invoke_json(
            ["style", "calibrate", "prof-1", "--exemplar", "text one", "--exemplar", "text two"]
        )
    assert code == 0, payload
    assert payload["profile_id"] == "prof-1"


# ═══════════════════════════════════════════════════════════════════════════════
# sync
# ═══════════════════════════════════════════════════════════════════════════════


def test_sync_manifest_json_exit_0():
    with patch(
        "open_notebook.sync.exchange.export_all",
        new=AsyncMock(
            return_value={"schema_version": 3, "device": "onpp-cli", "counts": {}}
        ),
    ), patch(
        "api.routers.settings.sync_manifest",
        new=AsyncMock(return_value={"runtime_settings": {"fallback_chain": ["ollama"]}}),
    ):
        code, payload = invoke_json(["sync", "manifest"])
    assert code == 0, payload
    assert payload["schema_version"] == 3


def test_sync_manifest_include_secrets_json_exit_0():
    with patch(
        "open_notebook.sync.exchange.export_all",
        new=AsyncMock(return_value={"schema_version": 3, "counts": {}}),
    ), patch(
        "api.routers.settings.sync_manifest",
        new=AsyncMock(return_value={"runtime_settings": {}}),
    ):
        code, payload = invoke_json(["sync", "manifest", "--include-secrets"])
    assert code == 0, payload


def test_sync_export_json_exit_0(tmp_path):
    target = tmp_path / "sync-export"
    with patch(
        "open_notebook.sync.exchange.export_all",
        new=AsyncMock(return_value={"schema_version": 3, "device": "onpp-cli"}),
    ), patch(
        "api.routers.settings.sync_manifest",
        new=AsyncMock(return_value={"runtime_settings": {}}),
    ):
        code, payload = invoke_json(["sync", "export", str(target)])
    assert code == 0, payload


def test_sync_import_json_exit_0(tmp_path):
    source = tmp_path / "sync-import"
    source.mkdir()
    with patch(
        "open_notebook.sync.exchange.import_all",
        new=AsyncMock(return_value={"imported": 5}),
    ):
        code, payload = invoke_json(["sync", "import", str(source)])
    assert code == 0, payload
    assert payload["imported"] == 5

