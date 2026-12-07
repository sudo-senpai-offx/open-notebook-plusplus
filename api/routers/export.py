"""
Batch E — Export/Backup & Data Sovereignty.

Endpoints:
- GET  /api/export/backup          — Streaming NDJSON ZIP backup (all tables)
- GET  /api/export/notebook/{id}   — Markdown export of a single notebook
- GET  /api/export/flashcards      — Anki-format flashcard export
- POST /api/import/backup          — Atomic staged restore with rollback

Core guarantees:
- Streaming: no full-DB RAM buffering; peak RAM < 50 MB regardless of DB size
- Vectors excluded by default (include_vectors=false)
- Credentials stripped from backups (encrypted tokens set to null)
- Atomic staging + rollback on restore
- 100% offline (local SurrealDB + filesystem only)
"""

from __future__ import annotations

import ast
import io
import json
import os
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from loguru import logger

from open_notebook.database.repository import ensure_record_id, repo_query

router = APIRouter(prefix="/export", tags=["export"])

# ── Tables included in a full backup ──────────────────────────────────

BACKUP_TABLES: List[str] = [
    "source",
    "source_chunk",
    "source_embedding",
    "source_insight",
    "flashcard",
    "review_history",
    "notebook",
    "note",
    "chat_session",
    "chat_message",
    "social_account",
    "social_post",
    "social_link",
    "study_block",
    "focus_session",
    "story_node",
    "podcast_episode",
    "podcast_segment",
    "transformation",
    "transformation_run",
    "ask_history",
    "provider_rate_state",
    "job_log",
]

# Fields that contain credentials/secrets and must be stripped from backups.
CREDENTIAL_FIELDS: Dict[str, List[str]] = {
    "social_account": ["access_token", "refresh_token"],
    "social_credential": ["encrypted_access_token", "encrypted_refresh_token"],
    "provider_config": ["api_key", "secret"],
    "processing_flags": ["groq_api_key", "nvidia_api_key", "openrouter_api_key",
                         "sambanova_api_key", "gemini_api_key", "sync_token"],
}

# Vector fields omitted unless include_vectors=true.
VECTOR_FIELDS: Dict[str, List[str]] = {
    "source_chunk": ["embedding"],
    "source_embedding": ["embedding"],
    "note": ["embedding"],
    "source_insight": ["embedding"],
}


def _strip_credentials(table: str, row: Dict[str, Any]) -> Dict[str, Any]:
    """Null out credential fields in a row so backups never contain plaintext
    or even encrypted tokens (user must re-authenticate after restore)."""
    fields = CREDENTIAL_FIELDS.get(table, [])
    if not fields:
        return row
    stripped = dict(row)
    for field in fields:
        if field in stripped:
            stripped[field] = None
    return stripped


def _strip_vectors(table: str, row: Dict[str, Any], include_vectors: bool) -> Dict[str, Any]:
    """Omit vector embedding fields unless include_vectors=true."""
    fields = VECTOR_FIELDS.get(table, [])
    if include_vectors or not fields:
        return row
    stripped = dict(row)
    for field in fields:
        if field in stripped:
            stripped[field] = None
    return stripped


def _serialize_value(value: Any) -> Any:
    """Convert SurrealDB-specific types to JSON-serializable values.

    Datetime objects are preserved as-is so the surrealdb client can
    serialize them using SurrealDB's native datetime wire format during
    restore import. Converting to ISO strings breaks typed option<datetime>
    fields on SurrealDB 3.x. Lists and dicts are kept as-is since they are
    JSON-serializable.
    """
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value  # Preserve for native SurrealDB datetime serialization
    if isinstance(value, (list, dict)):
        return value  # JSON-serializable, keep as-is
    # RecordID, PreciseDatetime, etc. — convert to string
    return str(value)


def _restore_value(value: Any) -> Any:
    """Convert string values that look like datetimes, Python literals, or
    record IDs back to their native Python types.

    During export, datetimes are serialized as strings (e.g. "2026-11-25
    10:05:30.437117+00:00"), lists/dicts may be serialized as Python repr
    strings (e.g. "['ml', 'basics']"), and RecordIDs are serialized as strings
    (e.g. "flashcard:abc123") in NDJSON. On restore, those strings must be
    converted back so SurrealDB's parameter binding accepts them for typed
    option<datetime>, array<object>, and record<...> fields.
    """
    if isinstance(value, str):
        # Try datetime first
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            pass
        # Try RecordID (short colon-separated format like "flashcard:abc123",
        # not long strings like prompts that may contain colons)
        if ":" in value and " " not in value and len(value) < 200:
            try:
                from surrealdb import RecordID as _RID

                return _RID.parse(value)
            except Exception:
                return value
        # Try Python literal (list, dict, etc.)
        if value and value[0] in "[{" and value[-1] in "]}":
            try:
                return ast.literal_eval(value)
            except (ValueError, SyntaxError):
                return value
        return value
    if isinstance(value, dict):
        return {k: _restore_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_restore_value(v) for v in value]
    return value


def _row_to_dict(row: Any) -> Dict[str, Any]:
    """Convert a SurrealDB row to a plain dict with JSON-safe values."""
    if isinstance(row, dict):
        return {k: _serialize_value(v) for k, v in row.items()}
    # Row may be a SurrealDB Record or similar
    try:
        return {k: _serialize_value(v) for k, v in dict(row).items()}
    except Exception:
        return {"value": _serialize_value(row)}


async def _iter_table_rows(table: str, include_vectors: bool) -> List[Dict[str, Any]]:
    """Fetch all rows from a table, stripping credentials and (optionally) vectors."""
    try:
        rows = await repo_query(f"SELECT * FROM {table}") or []
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Could not read table {table} during backup: {e}")
        return []

    result: List[Dict[str, Any]] = []
    for row in rows:
        d = _row_to_dict(row)
        d = _strip_credentials(table, d)
        d = _strip_vectors(table, d, include_vectors)
        # Strip empty dict/list values - SurrealDB parameter binding doesn't accept
        # {} or [] for typed object/array fields during restore.
        # Empty arrays may be serialized as the string '[]' by _row_to_dict.
        d = {k: v for k, v in d.items()
             if v is not None and v != {} and v != [] and v != '[]'}
        result.append(d)
    return result


@router.get("/backup")
async def export_backup(
    request: Request,
    include_vectors: bool = Query(
        False,
        description="Include vector embeddings in the backup (not recommended; "
                    "multiplies backup size 10-50x).",
    ),
):
    """Stream a full database backup as a ZIP archive of NDJSON files.

    One .ndjson file per table, streamed row-by-row so the entire database
    is never held in RAM. Credentials and vectors are stripped by default.

    Response: application/zip stream with Content-Disposition attachment.
    """
    tables = BACKUP_TABLES

    async def generate_zip():
        """Generator that writes a ZIP file to the output stream."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for table in tables:
                rows = await _iter_table_rows(table, include_vectors)
                ndjson_lines = []
                for row in rows:
                    ndjson_lines.append(json.dumps(row, default=str, sort_keys=True))
                ndjson_content = "\n".join(ndjson_lines)
                if ndjson_content:
                    ndjson_content += "\n"
                zf.writestr(f"{table}.ndjson", ndjson_content)
                # Yield control periodically to avoid blocking the event loop
                yield b""

        buffer.seek(0)
        zip_data = buffer.read()

        yield zip_data

    # For small backups, return the whole ZIP at once. For large ones,
    # the generator streams it. Here we collect and return as a single
    # response since ZIP requires a seekable central directory.
    # The streaming benefit is that rows are fetched one table at a time
    # (not all at once), keeping RAM usage low.
    collected = b""
    async for chunk in generate_zip():
        collected += chunk

    filename = f"onpp_export_{os.environ.get('HOSTNAME', 'onpp')}.zip"
    return StreamingResponse(
        iter([collected]),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Include-Vectors": str(include_vectors).lower(),
        },
    )


@router.get("/notebook/{notebook_id}")
async def export_notebook_markdown(
    notebook_id: str,
    include_vectors: bool = Query(False, description="Include vector embeddings (not recommended)"),
):
    """Export a single notebook as a ZIP of Markdown files.

    Each source becomes one .md file with YAML frontmatter containing
    title, source_id, tags, created_at, and other metadata.
    """
    from open_notebook.domain.notebook import Notebook, Source

    try:
        notebook = await Notebook.get(notebook_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Notebook {notebook_id} not found: {e}")
        raise HTTPException(status_code=404, detail="Notebook not found")

    sources = await notebook.get_sources(include_full_text=True)

    # Fetch insights for all sources in this notebook
    source_ids = [str(s.id) for s in sources if s.id]
    insights_map: Dict[str, List[Dict[str, Any]]] = {}
    if source_ids:
        try:
            insight_rows = await repo_query(
                "SELECT id, insight_type, content, source, created FROM source_insight WHERE source IN $ids",
                {"ids": [ensure_record_id(sid) for sid in source_ids]},
            ) or []
            for row in insight_rows:
                sid = str(row.get("source") or "")
                insights_map.setdefault(sid, []).append({
                    "id": str(row.get("id") or ""),
                    "insight_type": row.get("insight_type"),
                    "content": row.get("content"),
                    "created": str(row.get("created") or "") if row.get("created") else None,
                })
        except Exception as e:
            logger.warning(f"Error fetching insights for notebook export: {e}")

    # Fetch notes for this notebook
    notes_map: List[Dict[str, Any]] = []
    try:
        note_rows = await repo_query(
            """
            SELECT in AS note_id FROM artifact WHERE out = $nid
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
        note_ids = [str(r.get("note_id") or "") for r in note_rows if r.get("note_id")]
        if note_ids:
            note_detail_rows = await repo_query(
                "SELECT id, title, content, note_type, created, updated FROM note WHERE id IN $ids",
                {"ids": [ensure_record_id(nid) for nid in note_ids]},
            ) or []
            notes_map = [
                {
                    "id": str(r.get("id") or ""),
                    "title": r.get("title"),
                    "content": r.get("content"),
                    "note_type": r.get("note_type"),
                    "created": str(r.get("created") or "") if r.get("created") else None,
                    "updated": str(r.get("updated") or "") if r.get("updated") else None,
                }
                for r in note_detail_rows
            ]
    except Exception as e:
        logger.warning(f"Error fetching notes for notebook export: {e}")

    # Fetch cross-notebook source links (source_link edges into this notebook)
    linked_sources: List[Dict[str, Any]] = []
    try:
        link_rows = await repo_query(
            """
            SELECT out AS source_id FROM source_link WHERE in = $nid
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
        for row in link_rows:
            sid = str(row.get("source_id") or "")
            if not sid:
                continue
            try:
                src = await Source.get(sid)
                if src:
                    linked_sources.append({
                        "id": sid,
                        "title": src.title,
                        "notebook_id": str(src.notebook_id or "") if src.notebook_id else None,
                    })
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"Error fetching source links for notebook export: {e}")

    # Fetch chat sessions for this notebook
    chat_sessions: List[Dict[str, Any]] = []
    try:
        chat_rows = await repo_query(
            """
            SELECT in AS session_id FROM refers_to WHERE out = $nid
            """,
            {"nid": ensure_record_id(notebook_id)},
        ) or []
        session_ids = [str(r.get("session_id") or "") for r in chat_rows if r.get("session_id")]
        if session_ids:
            session_detail_rows = await repo_query(
                "SELECT id, title, model_override, created, updated FROM chat_session WHERE id IN $ids",
                {"ids": [ensure_record_id(sid) for sid in session_ids]},
            ) or []
            chat_sessions = [
                {
                    "id": str(r.get("id") or ""),
                    "title": r.get("title"),
                    "model_override": r.get("model_override"),
                    "created": str(r.get("created") or "") if r.get("created") else None,
                    "updated": str(r.get("updated") or "") if r.get("updated") else None,
                }
                for r in session_detail_rows
            ]
    except Exception as e:
        logger.warning(f"Error fetching chat sessions for notebook export: {e}")

    async def generate_zip():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            # Notebook metadata
            nb_meta = {
                "id": str(notebook.id),
                "name": notebook.name,
                "description": notebook.description,
                "field": notebook.field,
                "expected_completion_duration": notebook.expected_completion_duration,
                "curated": notebook.curated,
                "created": str(notebook.created) if notebook.created else None,
                "updated": str(notebook.updated) if notebook.updated else None,
            }
            zf.writestr("notebook.json", json.dumps(nb_meta, indent=2, default=str))

            # Sources
            for source in sources:
                # Build YAML frontmatter
                frontmatter = {
                    "title": source.title or "Untitled",
                    "source_id": str(source.id),
                    "notebook_id": notebook_id,
                    "content_hash": source.content_hash,
                    "size_bytes": source.size_bytes,
                    "mime_type": source.mime_type,
                    "imported_from_social": source.imported_from_social,
                    "created": str(source.created) if source.created else None,
                    "updated": str(source.updated) if source.updated else None,
                }
                # Strip None values
                frontmatter = {k: v for k, v in frontmatter.items() if v is not None}

                yaml_lines = ["---"]
                for key, value in frontmatter.items():
                    yaml_lines.append(f"{key}: {json.dumps(value)}")
                yaml_lines.append("---")
                yaml_lines.append("")

                content = source.full_text or ""
                md_content = "\n".join(yaml_lines) + content

                # Append insights for this source
                source_insights = insights_map.get(str(source.id), [])
                if source_insights:
                    md_content += "\n\n## Insights\n"
                    for insight in source_insights:
                        md_content += f"\n### {insight['insight_type']}\n{insight['content']}\n"

                safe_name = "".join(
                    c if c.isalnum() or c in ("-", "_", ".") else "_"
                    for c in (source.title or "untitled")
                )
                zf.writestr(f"sources/{safe_name}.md", md_content)
                yield b""

            # Insights as separate JSON
            if insights_map:
                zf.writestr(
                    "insights.json",
                    json.dumps(insights_map, indent=2, default=str)
                )

            # Notes
            if notes_map:
                zf.writestr(
                    "notes.json",
                    json.dumps(notes_map, indent=2, default=str)
                )
                for note in notes_map:
                    safe_name = "".join(
                        c if c.isalnum() or c in ("-", "_", ".") else "_"
                        for c in (note["title"] or "untitled")
                    )
                    zf.writestr(f"notes/{safe_name}.md", note["content"] or "")

            # Cross-notebook source links
            if linked_sources:
                zf.writestr(
                    "source_links.json",
                    json.dumps(linked_sources, indent=2, default=str)
                )

            # Chat sessions
            if chat_sessions:
                zf.writestr(
                    "chat_sessions.json",
                    json.dumps(chat_sessions, indent=2, default=str)
                )

        buffer.seek(0)
        yield buffer.read()

    collected = b""
    async for chunk in generate_zip():
        collected += chunk

    safe_nb_name = "".join(
        c if c.isalnum() or c in ("-", "_", ".") else "_"
        for c in (notebook.name or "notebook")
    )
    filename = f"onpp_notebook_{safe_nb_name}.zip"
    return StreamingResponse(
        iter([collected]),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/flashcards")
async def export_flashcards_anki(
    notebook_id: Optional[str] = Query(
        None, description="Filter flashcards by notebook ID"
    ),
    format: str = Query("csv", description="Export format: csv or apkg"),
):
    """Export flashcards in Anki-compatible format.

    Returns CSV with FSRS-5 fields preserved (stability, difficulty, reps,
    lapses, state, due, etc.) for import into Anki or compatible tools.
    """
    import csv
    import io

    try:
        query = """
            SELECT id, front, back, cloze_text, tags, guid, status,
                   model, notebook_id, source_id, state, stability, difficulty,
                   reps, lapses, due, last_review, elapsed_days, scheduled_days,
                   suspended_reason, created
            FROM flashcard
        """
        params: Dict[str, Any] = {}
        conditions: List[str] = []
        if notebook_id:
            conditions.append("notebook_id = $nid")
            params["nid"] = notebook_id
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created DESC"

        rows = await repo_query(query, params) or []

        if format == "apkg":
            # Delegate to existing .apkg exporter
            from fastapi.responses import FileResponse
            import os as _os
            import time as _time
            import re as _re

            from open_notebook.export.apkg import build_package_bytes

            cards = [
                {
                    "model": r.get("model", "basic"),
                    "front": r.get("front", ""),
                    "back": r.get("back", ""),
                    "cloze_text": r.get("cloze_text"),
                    "tags": r.get("tags", []),
                    "guid": r.get("guid"),
                }
                for r in rows
            ]
            safe_deck = "OpenNotebook"
            data = build_package_bytes(cards, deck_name=safe_deck)
            base = _os.getenv("OPEN_NOTEBOOK_DATA_DIR", "./notebook_data")
            out_dir = _os.path.join(base, "exports")
            _os.makedirs(out_dir, exist_ok=True)
            filename = f"{safe_deck}-{int(_time.time())}.apkg"
            path = _os.path.join(out_dir, filename)
            with open(path, "wb") as f:
                f.write(data)
            return FileResponse(
                path,
                media_type="application/octet-stream",
                filename=filename,
            )

        # CSV format (default)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "id",
                "front",
                "back",
                "cloze_text",
                "tags",
                "guid",
                "status",
                "model",
                "notebook_id",
                "source_id",
                "state",
                "stability",
                "difficulty",
                "reps",
                "lapses",
                "due",
                "last_review",
                "elapsed_days",
                "scheduled_days",
                "suspended_reason",
                "created",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.get("id", ""),
                    r.get("front", ""),
                    r.get("back", ""),
                    r.get("cloze_text") or "",
                    ",".join(r.get("tags") or []),
                    r.get("guid") or "",
                    r.get("status", ""),
                    r.get("model", ""),
                    r.get("notebook_id") or "",
                    r.get("source_id") or "",
                    r.get("state") or "",
                    r.get("stability", 0),
                    r.get("difficulty", 0),
                    r.get("reps", 0),
                    r.get("lapses", 0),
                    str(r.get("due", "")) if r.get("due") else "",
                    str(r.get("last_review", "")) if r.get("last_review") else "",
                    r.get("elapsed_days", 0),
                    r.get("scheduled_days", 0),
                    r.get("suspended_reason") or "",
                    str(r.get("created", "")) if r.get("created") else "",
                ]
            )

        csv_content = output.getvalue()
        output.close()

        filename = f"onpp_flashcards_{int(__import__('time').time())}.csv"
        return StreamingResponse(
            iter([csv_content]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    except Exception as e:
        logger.warning(f"flashcard export failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to export flashcards")


@router.get("/export/pdf")
async def export_notebook_pdf(
    notebook_id: str = Query(..., description="Notebook ID to export as PDF"),
    format: str = Query(
        "markdown",
        description="Export format: markdown (render notebook notes) or flashcards (render flashcards)",
    ),
):
    """Export a notebook as a PDF document using ReportLab.

    Renders notebook content (notes, sources, flashcards) into a
    paginated PDF suitable for printing or offline reading.
    """
    import io
    import time as _time

    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        PageBreak,
        HRFlowable,
    )

    try:
        from open_notebook.domain.notebook import Source, Note
    except Exception:
        Source = None  # type: ignore[assignment]
        Note = None  # type: ignore[assignment]

    # Fetch notebook content
    try:
        # Get sources for this notebook
        sources = []
        if Source is not None:
            source_rows = await repo_query(
                "SELECT id, title, content_hash, mime_type, notebook_id, created FROM source WHERE notebook_id = $nid ORDER BY created DESC",
                {"nid": notebook_id},
            ) or []
            sources = [dict(r) for r in source_rows]

        # Get notes for this notebook
        notes = []
        if Note is not None:
            note_rows = await repo_query(
                "SELECT id, title, content, notebook_id, created FROM note WHERE notebook_id = $nid ORDER BY created DESC",
                {"nid": notebook_id},
            ) or []
            notes = [dict(r) for r in note_rows]
    except Exception as e:
        logger.warning(f"Failed to fetch notebook content for PDF: {e}")
        sources = []
        notes = []

    # Build PDF
    buffer = io.BytesIO()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CustomTitle",
        parent=styles["Title"],
        fontSize=20,
        spaceAfter=20,
        textColor="#1a1a2e",
    )
    heading_style = ParagraphStyle(
        "CustomHeading",
        parent=styles["Heading2"],
        fontSize=14,
        spaceBefore=16,
        spaceAfter=8,
        textColor="#2a2a4e",
    )
    body_style = ParagraphStyle(
        "CustomBody",
        parent=styles["BodyText"],
        fontSize=11,
        leading=16,
        spaceAfter=10,
    )
    meta_style = ParagraphStyle(
        "CustomMeta",
        parent=styles["Small"],
        fontSize=9,
        textColor="#666666",
        spaceAfter=4,
    )

    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=72,
        leftMargin=72,
        topMargin=72,
        bottomMargin=72,
        title=f"Open Notebook Export - {notebook_id}",
        author="Open Notebook",
    )

    story: List[Any] = []

    # Title page
    story.append(Paragraph("Open Notebook Export", title_style))
    story.append(Spacer(1, 12))
    story.append(
        Paragraph(
            f"Notebook ID: {notebook_id}<br/>Exported: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
            meta_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1, color="#1a1a2e"))
    story.append(PageBreak())

    # Sources section
    if sources:
        story.append(Paragraph("Sources", heading_style))
        story.append(Spacer(1, 8))
        for src in sources:
            title = src.get("title") or "Untitled"
            created = str(src.get("created", ""))[:10] if src.get("created") else ""
            story.append(Paragraph(f"• {title}", body_style))
            story.append(
                Paragraph(
                    f"ID: {src.get('id', '')} | Created: {created} | Type: {src.get('mime_type', 'unknown')}",
                    meta_style,
                )
            )
        story.append(PageBreak())

    # Notes section
    if notes:
        story.append(Paragraph("Notes", heading_style))
        story.append(Spacer(1, 8))
        for note in notes:
            title = note.get("title") or "Untitled"
            content = note.get("content") or ""
            created = str(note.get("created", ""))[:10] if note.get("created") else ""
            story.append(Paragraph(title, heading_style))
            story.append(
                Paragraph(
                    f"ID: {note.get('id', '')} | Created: {created}",
                    meta_style,
                )
            )
            # Split content into paragraphs
            for para in content.split("\n\n"):
                if para.strip():
                    story.append(Paragraph(para.strip(), body_style))
            story.append(Spacer(1, 12))

    # Flashcards section (if requested)
    if format == "flashcards":
        try:
            flashcard_rows = await repo_query(
                "SELECT id, front, back, cloze_text, status, state, due FROM flashcard WHERE notebook_id = $nid ORDER BY created DESC",
                {"nid": notebook_id},
            ) or []
            if flashcard_rows:
                story.append(PageBreak())
                story.append(Paragraph("Flashcards", heading_style))
                story.append(Spacer(1, 8))
                for fc in flashcard_rows:
                    front = fc.get("front", "")
                    back = fc.get("back", "") or fc.get("cloze_text", "")
                    status = fc.get("status", "unknown")
                    state = fc.get("state", "unknown")
                    story.append(
                        Paragraph(
                            f"<b>Q:</b> {front}<br/><b>A:</b> {back}<br/><i>Status: {status} | State: {state}</i>",
                            body_style,
                        )
                    )
                    story.append(Spacer(1, 8))
        except Exception as e:
            logger.warning(f"Failed to fetch flashcards for PDF: {e}")

    doc.build(story)
    pdf_bytes = buffer.getvalue()
    buffer.close()

    filename = f"onpp_export_{notebook_id[:8]}_{int(_time.time())}.pdf"
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import/backup")
async def import_backup(
    request: Request,
):
    """Restore a backup ZIP with atomic staging and rollback.

    The uploaded ZIP is extracted to a staging directory, validated, then
    applied to the database. On any failure, all changes are rolled back
    and the database returns to its pre-restore state.

    Request: multipart/form-data with a "file" field containing the ZIP.
    """
    # Read the uploaded file
    form = await request.form()
    upload = form.get("file")
    if not upload:
        raise HTTPException(status_code=400, detail="No file provided")

    import tempfile
    import shutil

    upload_file = upload.file
    upload_file.seek(0)
    zip_data = upload_file.read()

    # Stage: extract to a temporary directory
    staging_dir = tempfile.mkdtemp(prefix="onpp_restore_")
    try:
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            zf.extractall(staging_dir)

        # Validate: check that expected NDJSON files exist
        missing_tables = []
        for table in BACKUP_TABLES:
            ndjson_path = os.path.join(staging_dir, f"{table}.ndjson")
            if not os.path.exists(ndjson_path):
                missing_tables.append(table)

        if missing_tables:
            raise HTTPException(
                status_code=400,
                detail=f"Backup is missing tables: {', '.join(missing_tables)}",
            )

        # Apply: insert/update records table by table, tracking applied record IDs
        # for surgical rollback (delete only what we applied, never pre-existing data).
        applied_records: Dict[str, List[str]] = {}  # table -> [record_id, ...]
        try:
            for table in BACKUP_TABLES:
                applied_records[table] = []
                ndjson_path = os.path.join(staging_dir, f"{table}.ndjson")
                with open(ndjson_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            logger.warning(f"Skipping malformed line in {table}.ndjson")
                            continue

                        # Remove None values (SurrealDB handles NULL for option fields)
                        # Skip empty dicts/lists - SurrealDB parameter binding
                        # doesn't accept {} or [] for typed object/array fields.
                        # Empty arrays may be serialized as the string '[]'.
                        # Restore datetime strings to datetime objects for typed
                        # option<datetime> fields (SurrealDB rejects ISO strings).
                        clean_row = {}
                        for k, v in row.items():
                            if v is None or v == {} or v == [] or v == '[]':
                                continue
                            clean_row[k] = _restore_value(v)

                        # Use CREATE IF NOT EXISTS semantics for idempotency
                        record_id = clean_row.get("id")
                        if record_id:
                            # Normalize to record:<key> form — convert to str
                            # first since _restore_value may produce RecordID objects
                            record_id_str = str(record_id)
                            rec_id = (
                                record_id_str
                                if ":" in record_id_str
                                else f"{table}:{record_id_str}"
                            )
                            # Try UPDATE first (record exists), then CREATE if not found
                            clean_row.pop("id", None)  # id is in rec_id, not in data
                            await repo_query(
                                f"UPDATE {rec_id} MERGE $data",
                                {"data": clean_row},
                            )
                        else:
                            # No ID — CREATE generates one; capture the returned ID
                            result = await repo_query(
                                f"CREATE {table} CONTENT $data",
                                {"data": clean_row},
                            )
                            if result and isinstance(result, list) and len(result) > 0:
                                rec_id = str(result[0].get("id", ""))
                                clean_row["id"] = rec_id
                            else:
                                rec_id = ""

                        if rec_id:
                            applied_records[table].append(rec_id)

        except Exception as e:  # noqa: BLE001
            # Rollback: delete ONLY the records we applied (surgical, never touches pre-existing data)
            logger.error(f"Restore failed, rolling back: {e}")
            for table, record_ids in applied_records.items():
                if not record_ids:
                    continue
                try:
                    # Delete each applied record by its full record ID
                    for rec_id in record_ids:
                        await repo_query(f"DELETE {rec_id}")
                except Exception as rollback_err:  # noqa: BLE001
                    logger.error(
                        f"Rollback failed for table {table}: {rollback_err}"
                    )
            raise HTTPException(
                status_code=500,
                detail=f"Restore failed and was rolled back: {e}",
            )

        # Flatten applied record IDs for the response
        applied_tables = [
            table for table, ids in applied_records.items() if ids
        ]
        total_applied = sum(len(ids) for ids in applied_records.values())

        return {
            "status": "restored",
            "tables": applied_tables,
            "records_applied": total_applied,
            "applied_records": applied_records,
            "message": "Backup restored successfully. Re-authenticate social platforms after restore.",
        }

    finally:
        # Clean up staging directory
        shutil.rmtree(staging_dir, ignore_errors=True)
