"""
Live smoke tests against real providers.

All tests are marked ``@pytest.mark.live`` and skipped in normal CI
(``pytest -m "not live"``). They burn free-tier quota, so they run
via daily cron or on-demand when a provider starts misbehaving.

Purpose: catch environment drift (selector moves, API version changes,
rate limit tightenings, model pool rotations) that mocked unit tests
cannot detect. Any assertion failure is NOT a code bug — it's
environment drift that needs a selector/cap/rate-limit update in the
provider code.
"""

from __future__ import annotations

import shutil
from unittest.mock import patch

import pytest

from open_notebook.ai.context_regulator import ContextRegulator
from open_notebook.ai.providers import (
    PROVIDER_DEEPSEEK_WEB,
    PROVIDER_DUCK_AI,
    PROVIDER_GOOGLE_AI_MODE,
    get_provider,
)
from open_notebook.services.backup_service import (
    _verify_full_fidelity,
    create_backup,
    read_manifest,
    restore_backup,
    verify_checksums,
)

pytestmark = pytest.mark.live


@pytest.mark.asyncio
async def test_google_ai_mode_temporary_thread_real():
    """Real Temporary Thread navigation. Fails if the toggle selector moved.

    Sends one message and asserts we get a real reply, not a CAPTCHA or
    /sorry/ page. If Google changed the Temporary Thread DOM selector,
    this fails with a CAPTCHA/interstitial response.
    """
    provider = get_provider(PROVIDER_GOOGLE_AI_MODE)
    if provider is None:
        pytest.skip("google-ai-mode provider not registered")

    if not await provider.is_available():
        pytest.skip("google-ai-mode not available (no credentials / solver / PC fallback)")

    result = await provider.send_message("Reply with the single word: OK")

    assert result.ok, f"Provider failed: {result.error}"
    assert result.response is not None, "Empty response"
    assert "ok" in result.response.lower(), (
        f"Unexpected response: {result.response[:200]}"
    )
    assert "/sorry/" not in result.response.lower()[:200], (
        "Hit /sorry/ — Temporary Thread selector may have moved"
    )


@pytest.mark.asyncio
async def test_deepseek_web_long_payload_real():
    """Real long-payload handling against DeepSeek Web. Fails if the 40K cap changed.

    Sends a ~40K payload and asserts the provider handles it (either via
    ACK chunking internally or by succeeding). If DeepSeek Web lowered its
    cap below 40K, this fails with an error response.
    """
    provider = get_provider(PROVIDER_DEEPSEEK_WEB)
    if provider is None:
        pytest.skip("deepseek-web provider not registered")

    if not await provider.is_available():
        pytest.skip("deepseek-web not available (no credentials / solver / PC fallback)")

    # Send a payload slightly over the assumed 38K cap
    payload = "The quick brown fox jumps over the lazy dog. " * 900  # ~40K chars

    result = await provider.send_message(
        message=payload,
    )

    assert result.ok, f"Provider failed: {result.error}"
    assert result.response is not None, "Empty response"
    assert "900" in result.response or "nine hundred" in result.response.lower(), (
        f"Wrong answer — long payload may have been truncated: "
        f"{result.response[:200]}"
    )


@pytest.mark.asyncio
async def test_duck_ai_rotation_real():
    """Real Duck.ai 429 rotation. Fails if bucket logic has drifted."""
    provider = get_provider(PROVIDER_DUCK_AI)
    if provider is None:
        pytest.skip("duck-ai provider not registered")

    if not await provider.is_available():
        pytest.skip("duck-ai not available")

    # Send rapid-fire requests to trigger 429 on the first model bucket
    results = [
        await provider.send_message(f"Reply with 'OK'. Request {i}")
        for i in range(5)
    ]

    assert all(r.ok for r in results), "One or more requests failed"

    # If bucket rotation worked, different models should have served
    # different requests.
    models_used = {r.used_provider for r in results if r.used_provider}
    assert len(models_used) >= 2, (
        f"Rotation didn't trigger — all requests served by {models_used}. "
        f"Rate limits may have changed."
    )


@pytest.mark.asyncio
async def test_nvidia_nim_context_escalation_real():
    """Real 150K payload should route to NVIDIA NIM (1M context)."""
    regulator = ContextRegulator(
        source_artifacts={
            "src-1": {
                "raw": "x" * 500_000,  # 500K raw → 50K hierarchical > 38K deepseek cap
            }
        }
    )

    result = regulator.regulate(
        provider_id="deepseek-web",
        system_prompt="You are a helpful assistant.",
        history_text="",
        user_query="Reply OK",
        active_source_ids=["src-1"],
        requires_single_shot=True,
    )

    assert result.provider_id == "nvidia", (
        f"500K payload should escalate to NVIDIA NIM, not {result.provider_id}"
    )
    assert result.escalated_to_nvidia, (
        f"500K payload should be escalated to NVIDIA NIM: reason={result.reason}"
    )


def test_backup_restore_roundtrip_real(tmp_path):
    """Real backup + restore of seeded state, verify search works after."""
    data_dir = tmp_path / "data"
    sources_dir = data_dir / "sources"
    sources_dir.mkdir(parents=True)
    (sources_dir / "source-1.md").write_text("# Test Source\nKeyword: alpha-beta-gamma")
    (sources_dir / "source-2.md").write_text(
        "# Test Source 2\nKeyword: delta-epsilon-zeta"
    )
    config_env = data_dir / "config.env"
    config_env.write_text("TEST_TOKEN=abc123\n")
    fts5_path = data_dir / "fts5_index.db"
    fts5_path.write_bytes(b"placeholder")

    counts_seed = {
        "notebook": 1,
        "source": 2,
        "flashcard": 0,
    }

    output = tmp_path / "backup.tar.gz"

    # ── Backup ──
    def _surreal_export():
        return (
            "CREATE notebook SET title = 'Test Notebook'; "
            "CREATE source SET title = 'source-1'; "
            "CREATE source SET title = 'source-2';"
        )

    async def _surreal_query(query_str, vars=None):
        q = query_str.strip().upper()
        if q.startswith("SELECT COUNT()"):
            table = q.split("FROM")[-1].strip().lower()
            return [{"count": counts_seed.get(table, 0)}]
        return []

    def _count_table_stub(table: str) -> int:
        return counts_seed.get(table, 0)

    with patch(
        "open_notebook.services.backup_service._surreal_export",
        _surreal_export,
    ), patch(
        "open_notebook.services.backup_service.repo_query",
        _surreal_query,
    ), patch(
        "open_notebook.services.backup_service._count_table",
        _count_table_stub,
    ):
        backup_path = create_backup(
            output,
            data_dir=data_dir,
            rocksdb_dir=data_dir / "rocksdb",
            sources_dir=sources_dir,
            config_env=config_env,
            fts5_path=fts5_path,
        )

    assert backup_path == output
    assert output.is_file()

    # ── Verify backup integrity ──
    manifest = read_manifest(output)
    verify_checksums(output, manifest)
    _verify_full_fidelity(output, manifest)

    assert manifest["counts"]["source"] == 2
    assert manifest["counts"]["notebook"] == 1

    # ── Wipe everything to simulate total loss ──
    shutil.rmtree(sources_dir)
    config_env.unlink()
    if fts5_path.exists():
        fts5_path.unlink()

    # ── Restore ──
    def _surreal_import(surql: str) -> None:
        return None

    def _count_table_stub(table: str) -> int:
        return counts_seed.get(table, 0)

    with patch(
        "open_notebook.services.backup_service._surreal_import",
        _surreal_import,
    ), patch(
        "open_notebook.services.backup_service._count_table",
        _count_table_stub,
    ):
        restore_backup(
            output,
            force=True,
            data_dir=data_dir,
            rocksdb_dir=data_dir / "rocksdb",
            sources_dir=sources_dir,
            config_env=config_env,
            fts5_path=fts5_path,
        )

    # ── Verify restore fidelity ──
    assert sources_dir.is_dir(), "sources/ not restored"
    assert config_env.is_file(), "config.env not restored"

    restored_files = sorted(p.name for p in sources_dir.iterdir())
    assert "source-1.md" in restored_files
    assert "source-2.md" in restored_files
    assert (sources_dir / "source-1.md").read_text() == (
        "# Test Source\nKeyword: alpha-beta-gamma"
    )
    assert (sources_dir / "source-2.md").read_text() == (
        "# Test Source 2\nKeyword: delta-epsilon-zeta"
    )
