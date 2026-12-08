"""
Packaged ``onpp`` Typer CLI (Commit 21).

Nine parity command groups — providers, settings, sources, transform, review,
inbox, story, style, sync — each delegating directly to
``open_notebook.services.parity`` via ``asyncio.run()``.

Every command supports ``--json`` (deterministic JSON to stdout) and clean
human-readable output. On error (``ok=False`` payload or raised exception) the
CLI prints a structured error payload to stderr and exits with code 1.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, List, Optional

import typer

from open_notebook.services.backup_service import (
    BACKUP_FORMAT_VERSION,
    BackupCorruptError,
    BackupError,
    IncompatibleVersionError,
    RestoreError,
    _verify_full_fidelity,
    create_backup,
    read_manifest,
    restore_backup,
    verify_checksums,
)
from open_notebook.services.parity import (
    flashcards_analytics,
    flashcards_due,
    flashcards_grade,
    inbox_list,
    inbox_promote,
    inbox_sync_rss,
    providers_health,
    settings_get,
    settings_update,
    sources_artifacts,
    storytelling_session_action,
    style_calibrate,
    style_score,
    sync_export_manifest,
    sync_import_all,
    transformations_chain,
    transformations_run,
)

app = typer.Typer(
    name="onpp",
    help="Onboard-Plus-Plus CLI — parity command groups for providers, settings, "
    "sources, transform, review, inbox, story, style, sync.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

# ── Sub-apps: one per parity command group ──────────────────────────────────

providers_app = typer.Typer(name="providers", help="Provider health checks.")
settings_app = typer.Typer(name="settings", help="Read / update runtime settings.")
sources_app = typer.Typer(name="sources", help="Source multi-resolution artifacts.")
transform_app = typer.Typer(name="transform", help="Regulated transformations.")
review_app = typer.Typer(name="review", help="Flashcard review (FSRS).")
inbox_app = typer.Typer(name="inbox", help="Inbox items (list, RSS sync, promote).")
story_app = typer.Typer(name="story", help="Storytelling sessions and beats.")
style_app = typer.Typer(name="style", help="Style scorer calibration and scoring.")
sync_app = typer.Typer(name="sync", help="Sync manifest, export, import.")
backup_app = typer.Typer(name="backup", help="Backup and restore ON++ state.")

app.add_typer(providers_app)
app.add_typer(settings_app)
app.add_typer(sources_app)
app.add_typer(transform_app)
app.add_typer(review_app)
app.add_typer(inbox_app)
app.add_typer(story_app)
app.add_typer(style_app)
app.add_typer(sync_app)
app.add_typer(backup_app)


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _coerce_value(value: str) -> Any:
    """Coerce a CLI string into int / float / bool / list / dict / None / str.

    JSON is tried first (so ``["a","b"]``, ``{"x":1}``, ``true``, ``42``,
    ``null`` parse correctly); anything else stays a plain string. This lets
    ``fallback_chain``, ``provider_rpm_limits``, ``fsrs_desired_retention`` etc.
    update cleanly straight from the shell.
    """
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value


def _run(async_fn, json_output: bool, *args, **kwargs) -> Any:
    """Run an async parity function.

    On exception: print a structured error payload to stderr and exit 1.
    On success: print JSON (if --json) or human-readable output to stdout.
    """
    try:
        result = asyncio.run(async_fn(*args, **kwargs))
    except Exception as exc:  # noqa: BLE001 — CLI boundary: any failure is exit 1
        _err(str(exc))
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(json.dumps(result, default=str, sort_keys=True))
    else:
        _print_human(result)
    return result


def _err(message: str) -> None:
    """Print a structured error payload to stderr."""
    typer.echo(
        json.dumps({"ok": False, "error": "cli_error", "message": message}), err=True
    )


def _print_human(result: Any) -> None:
    """Best-effort human-readable rendering of a parity result."""
    if isinstance(result, dict):
        for key, value in result.items():
            typer.echo(f"{key}: {value}")
    elif isinstance(result, list):
        for index, item in enumerate(result):
            typer.echo(f"[{index}] {item}")
    else:
        typer.echo(str(result))


# ═══════════════════════════════════════════════════════════════════════════════
# providers
# ═══════════════════════════════════════════════════════════════════════════════


@providers_app.command("health", help="Non-destructive health summary for all providers.")
def providers_health_cmd(
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout.")
) -> None:
    _run(providers_health, json_output)


# ═══════════════════════════════════════════════════════════════════════════════
# settings
# ═══════════════════════════════════════════════════════════════════════════════


@settings_app.command("show", help="Read all settings with secrets masked.")
def settings_show_cmd(
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout.")
) -> None:
    _run(settings_get, json_output)


@settings_app.command("set", help="Update a single setting key with type coercion.")
def settings_set_cmd(
    key: str,
    value: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(settings_update, json_output, patch={key: _coerce_value(value)})


# ═══════════════════════════════════════════════════════════════════════════════
# sources
# ═══════════════════════════════════════════════════════════════════════════════


@sources_app.command("artifacts", help="Fetch a source's multi-resolution artifacts.")
def sources_artifacts_cmd(
    source_id: str,
    tier: Optional[str] = typer.Option(
        None, "--tier", help="raw | dense_facts | hierarchical_summary"
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(sources_artifacts, json_output, source_id=source_id, tier=tier)


# ═══════════════════════════════════════════════════════════════════════════════
# transform
# ═══════════════════════════════════════════════════════════════════════════════


@transform_app.command("run", help="Run a single regulated transformation.")
def transform_run_cmd(
    template_id: Optional[str] = typer.Option(
        None, "--template-id", help="Transformation template id (required)"
    ),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Inline prompt text (input).")
    ,  # noqa: E501
    source_id: Optional[str] = typer.Option(None, "--source-id", help="Source id."),
    input_text: Optional[str] = typer.Option(
        None, "--input", help="Input text (alias for --prompt)."
    ),
    tier: str = typer.Option("auto", "--tier", help="Artifact tier (auto | raw | dense_facts | hierarchical_summary)."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    if not template_id:
        _err("--template-id is required for transform run")
        raise typer.Exit(code=1)
    inputs = [
        {
            "text": prompt or input_text or "",
            "chunk_id": "cli",
            "source_id": source_id,
        }
    ]
    _run(
        transformations_run,
        json_output,
        template_id=template_id,
        inputs=inputs,
        artifact_tier=None if tier == "auto" else tier,
        source_id=source_id,
    )


@transform_app.command("chain", help="Run a chain of transformations (A -> B -> C).")
def transform_chain_cmd(
    steps: str = typer.Option(
        ..., "--steps", help="JSON string of steps, or path to a JSON file of steps."
    ),
    source_id: Optional[str] = typer.Option(None, "--source-id", help="Source id."),
    input_text: Optional[str] = typer.Option(
        None, "--input", help="Input text for the first step."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    try:
        step_list: List[dict] = json.loads(steps)
    except (json.JSONDecodeError, TypeError):
        path = Path(steps)
        if path.is_file():
            step_list = json.loads(path.read_text())
        else:
            _err("--steps must be a JSON string or path to a JSON file")
            raise typer.Exit(code=1)
    inputs = [
        {"text": input_text or "", "chunk_id": "cli", "source_id": source_id}
    ]
    _run(transformations_chain, json_output, steps=step_list, inputs=inputs)


# ═══════════════════════════════════════════════════════════════════════════════
# review
# ═══════════════════════════════════════════════════════════════════════════════


@review_app.command("due", help="Cards due for review (FSRS-aware, new_cards_per_day capped).")
def review_due_cmd(
    notebook_id: Optional[str] = typer.Option(None, "--notebook-id", help="Notebook id filter."),
    limit: int = typer.Option(50, "--limit", help="Max cards to return."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(flashcards_due, json_output, notebook_id=notebook_id, limit=limit)


@review_app.command("grade", help="Apply one FSRS-5 grade to a card.")
def review_grade_cmd(
    card_id: str,
    rating: str,
    duration_ms: int = typer.Option(0, "--duration-ms", help="Review duration in ms."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        flashcards_grade,
        json_output,
        card_id=card_id,
        rating=rating,
        duration_ms=duration_ms,
    )


@review_app.command("analytics", help="Study analytics: due breakdown, forecast, retention, leeches.")
def review_analytics_cmd(
    notebook_id: Optional[str] = typer.Option(None, "--notebook-id", help="Notebook id filter."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(flashcards_analytics, json_output, notebook_id=notebook_id)


# ═══════════════════════════════════════════════════════════════════════════════
# inbox
# ═══════════════════════════════════════════════════════════════════════════════


@inbox_app.command("list", help="List inbox items, optionally filtered by channel/status.")
def inbox_list_cmd(
    channel: Optional[str] = typer.Option(None, "--channel", help="Channel filter."),
    status: Optional[str] = typer.Option(None, "--status", help="Status filter."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(inbox_list, json_output, channel=channel, status=status)


@inbox_app.command("sync-rss", help="Fetch an RSS/Atom feed and upsert entries into inbox_item.")
def inbox_sync_rss_cmd(
    feed_url: str,
    feed_name: Optional[str] = typer.Option(None, "--feed-name", help="Feed display name."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(inbox_sync_rss, json_output, feed_url=feed_url, account_id=feed_name)


@inbox_app.command("promote", help="Promote an inbox item to triaged status.")
def inbox_promote_cmd(
    item_id: str,
    notebook_id: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(inbox_promote, json_output, item_id=item_id, notebook_id=notebook_id)


# ═══════════════════════════════════════════════════════════════════════════════
# story
# ═══════════════════════════════════════════════════════════════════════════════


@story_app.command("create", help="Create a new storytelling session.")
def story_create_cmd(
    notebook_id: str = typer.Option(..., "--notebook-id", help="Parent notebook id."),
    title: str = typer.Option(..., "--title", help="Session title."),
    premise: Optional[str] = typer.Option(None, "--premise", help="Session premise."),
    tone: str = typer.Option("educational", "--tone", help="Session tone."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        storytelling_session_action,
        json_output,
        action="create",
        notebook_id=notebook_id,
        title=title,
        premise=premise,
        tone=tone,
    )


@story_app.command("advance", help="Advance a session to the next anchor.")
def story_advance_cmd(
    session_id: str,
    choice_id: Optional[str] = typer.Option(None, "--choice-id", help="Choice id (unused by parity engine)."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(storytelling_session_action, json_output, action="advance", session_id=session_id)


@story_app.command("divert", help="Divert a session (spend diversion budget).")
def story_divert_cmd(
    session_id: str,
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Divert prompt text."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        storytelling_session_action,
        json_output,
        action="divert",
        session_id=session_id,
        summary=prompt,
    )


@story_app.command("jump", help="Jump a session to an anchor/beat.")
def story_jump_cmd(
    session_id: str,
    anchor_id: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        storytelling_session_action,
        json_output,
        action="jump",
        session_id=session_id,
        beat_id=anchor_id,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# style
# ═══════════════════════════════════════════════════════════════════════════════


@style_app.command("calibrate", help="Re-calibrate a style profile from exemplar texts.")
def style_calibrate_cmd(
    profile_id: str,
    exemplar: list[str] = typer.Option(..., "--exemplar", help="Exemplar text (repeatable)."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        style_calibrate,
        json_output,
        profile_id=profile_id,
        exemplar_texts=list(exemplar),
    )


@style_app.command("score", help="Score a draft against a style profile.")
def style_score_cmd(
    profile_id: str,
    text: Optional[str] = typer.Option(None, "--text", help="Draft text to score."),
    file: Optional[str] = typer.Option(None, "--file", help="Path to a text file to score."),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    if text is not None:
        draft_text = text
    elif file is not None:
        draft_text = Path(file).read_text()
    else:
        _err("--text or --file is required for style score")
        raise typer.Exit(code=1)
    _run(style_score, json_output, profile_id=profile_id, draft_text=draft_text)


# ═══════════════════════════════════════════════════════════════════════════════
# sync
# ═══════════════════════════════════════════════════════════════════════════════


@sync_app.command("manifest", help="Export the sync manifest (runtime settings + counts).")
def sync_manifest_cmd(
    include_secrets: bool = typer.Option(
        False, "--include-secrets", help="Include raw (unmasked) secret values."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(
        sync_export_manifest,
        json_output,
        include_runtime_settings=True,
        include_secrets=include_secrets,
    )


@sync_app.command("export", help="Export the sync manifest to a target directory.")
def sync_export_cmd(
    target_dir: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(sync_export_manifest, json_output, include_runtime_settings=True, root=Path(target_dir))


@sync_app.command("import", help="Import a sync manifest from a source directory.")
def sync_import_cmd(
    source_dir: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    _run(sync_import_all, json_output, root=Path(source_dir))


# ═══════════════════════════════════════════════════════════════════════════════
# backup
# ═══════════════════════════════════════════════════════════════════════════════


@backup_app.command("create", help="Create a backup archive at --to.")
def backup_create_cmd(
    to: str = typer.Option(
        str(Path.home() / ".onpp" / "backups" / "onpp-backup.tar.gz"),
        "--to",
        help="Path to the backup .tar.gz archive. Defaults to ~/.onpp/backups/onpp-backup.tar.gz",
    ),
    include_logs: bool = typer.Option(
        False, "--include-logs", help="Include the logs/ directory."
    ),
    verify: bool = typer.Option(
        False,
        "--verify",
        help="Dry-run: validate what would be included without writing.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    output = Path(to)
    if verify:
        # Dry-run: build the manifest in a temp location, verify checksums
        # and full-fidelity record counts.
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="onpp-backup-verify-"))
        try:
            create_backup(
                tmp / "verify.tar.gz",
                include_logs=include_logs,
            )
            manifest = read_manifest(tmp / "verify.tar.gz")
            verify_checksums(tmp / "verify.tar.gz", manifest)
            _verify_full_fidelity(tmp / "verify.tar.gz", manifest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if json_output:
            typer.echo(json.dumps({"ok": True, "verify": "backup-archive-valid"}))
        else:
            typer.echo("Backup archive is valid.")
        return

    try:
        result = create_backup(output, include_logs=include_logs)
    except BackupError as exc:
        _err(str(exc))
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(
            json.dumps(
                {"ok": True, "backup": str(result), "format": BACKUP_FORMAT_VERSION},
                default=str,
            )
        )
    else:
        typer.echo(f"Backup created: {result}")


@backup_app.command("list", help="Show the backup archive manifest.")
def backup_list_cmd(
    archive: str,
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    archive_path = Path(archive)
    if not archive_path.is_file():
        _err(f"archive not found: {archive}")
        raise typer.Exit(code=1)
    try:
        manifest = read_manifest(archive_path)
        verify_checksums(archive_path, manifest)
    except (BackupCorruptError, RestoreError) as exc:
        _err(str(exc))
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(json.dumps(manifest, default=str, indent=2))
    else:
        typer.echo(f"Backup manifest ({archive}):")
        typer.echo(f"  version:       {manifest.get('version')}")
        typer.echo(f"  created:       {manifest.get('created_at')}")
        typer.echo(f"  included:      {', '.join(manifest.get('included_paths', []))}")
        typer.echo(f"  excluded:      {', '.join(manifest.get('excluded_paths', []))}")
        counts = manifest.get("counts", {})
        if counts:
            typer.echo(f"  counts:")
            for table, count in sorted(counts.items()):
                typer.echo(f"    {table}: {count}")
        warnings = manifest.get("warnings", [])
        if warnings:
            typer.echo(f"  warnings:")
            for w in warnings:
                typer.echo(f"    - {w}")


@backup_app.command("restore", help="Restore state from a backup archive.")
def backup_restore_cmd(
    from_: str = typer.Option(
        ..., "--from", help="Path to the backup .tar.gz archive."
    ),
    force: bool = typer.Option(
        False, "--force", help="Confirm destructive overwrite of current state."
    ),
    verify: bool = typer.Option(
        False, "--verify", help="Check integrity without restoring."
    ),
    keep_pre_restore: bool = typer.Option(
        False,
        "--keep-pre-restore",
        help="Keep the pre-restore safety copy after a successful restore.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit deterministic JSON to stdout."),
) -> None:
    archive_path = Path(from_)
    if not archive_path.is_file():
        _err(f"archive not found: {from_}")
        raise typer.Exit(code=1)

    try:
        manifest = read_manifest(archive_path)
        verify_checksums(archive_path, manifest)
    except (BackupCorruptError, RestoreError) as exc:
        _err(str(exc))
        raise typer.Exit(code=1)

    if verify:
        # Full-fidelity verification: checksums + surql record-count match.
        try:
            manifest = read_manifest(archive_path)
            verify_checksums(archive_path, manifest)
            _verify_full_fidelity(archive_path, manifest)
        except (BackupCorruptError, RestoreError) as exc:
            _err(str(exc))
            raise typer.Exit(code=1)
        if json_output:
            typer.echo(
                json.dumps(
                    {"ok": True, "verify": "restore-archive-valid"}, default=str
                )
            )
        else:
            typer.echo("Restore archive is valid and safe to restore.")
        return

    if not force:
        _err(
            "refusing to restore without --force. "
            "Re-run with --force to confirm destructive overwrite."
        )
        raise typer.Exit(code=1)

    try:
        restore_backup(
            archive_path,
            force=True,
            verify_only=False,
            keep_pre_restore=keep_pre_restore,
        )
    except (RestoreError, IncompatibleVersionError, BackupCorruptError) as exc:
        _err(str(exc))
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(
            json.dumps({"ok": True, "restored_from": str(archive_path)}, default=str)
        )
    else:
        typer.echo(f"Restored from: {archive_path}")


if __name__ == "__main__":  # pragma: no cover
    app()
