print(f"DEBUG_SOURCES_MODULE: api/routers/sources.py loaded", flush=True)
import asyncio
import hashlib
import os
import re
from typing import Any, List, Optional

from content_core import check_file_support
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse, Response
from loguru import logger
from pydantic import ValidationError
from surreal_commands import execute_command_sync

from api.command_service import CommandService
from api.credentials_service import validate_url
from api.models import (
    AssetModel,
    CreateSourceInsightRequest,
    InsightCreationResponse,
    SourceCreate,
    SourceInsightResponse,
    SourceListResponse,
    SourceResponse,
    SourceStatusResponse,
    SourceUpdate,
)
from commands.source_commands import SourceProcessingInput
from open_notebook.config import BLOBS_FOLDER, UPLOADS_FOLDER
from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.domain.notebook import Asset, Notebook, Source
from open_notebook.domain.transformation import Transformation
from open_notebook.exceptions import (
    ConfigurationError,
    InvalidInputError,
    NotFoundError,
    OpenNotebookError,
    UnsupportedTypeException,
)
from open_notebook.preprocess.artifacts import generate_artifacts
from open_notebook.scheduler.submit import submit_held
from open_notebook.services.preprocessor_service import (
    PreprocessSettings,
    preprocessor_service,
)
from open_notebook.storage.blobs import resolve_blob_path, store_bytes
from open_notebook.sync.exchange import load_provenance

router = APIRouter()


async def _assert_file_supported(file_path: str) -> None:
    """Pre-flight check that content-core can actually extract this file.

    Rejects unsupported uploads at ingestion time (HTTP 415) instead of letting
    them enqueue a background job that fails and then burns the full retry
    budget before surfacing a generic error (#975). Uses content-core's
    header-only routing, which is the same logic real extraction uses, so the
    verdict can't disagree with what would happen downstream.

    Image types (PNG, JPG, TIFF, ...) are allowed through even when
    content-core reports them as unsupported, because ON++ has its own
    Tesseract OCR extractor for images (Phase 1 Universal Extraction Engine).

    Unexpected errors (e.g. the file no longer exists on a retry) are swallowed
    so this never turns a transient problem into a hard rejection — real
    extraction will surface those.
    """
    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".gif"}
    import os as _os

    ext = _os.path.splitext(file_path)[1].lower()
    if ext in IMAGE_EXTENSIONS:
        return  # Image OCR handled by ON++'s own Tesseract extractor

    try:
        support = await check_file_support(file_path)
    except Exception as e:  # pragma: no cover - defensive
        logger.debug(f"Pre-flight file-support check skipped for {file_path}: {e}")
        return

    if not support.supported:
        detail = support.reason or "Unsupported file type"
        if support.identified_type:
            detail = f"{detail} (detected type: {support.identified_type})"
        raise UnsupportedTypeException(detail)


def _truncate_error(msg: Optional[str], limit: int = 200) -> Optional[str]:
    """Cap error text surfaced to clients.

    Command/processing failures can carry arbitrary internal exception text;
    return at most ``limit`` characters so a raw traceback message can't leak
    to the API response. ``None`` passes through unchanged.
    """
    if not msg:
        return msg
    return msg if len(msg) <= limit else msg[:limit] + "…"


SOURCE_SORT_FIELDS = {
    "created": "created",
    "updated": "updated",
    # `title` carries a SEARCH (BM25) index; SurrealDB's planner tries to use
    # it for ORDER BY and fails ("No iterator has been found"), so we sort by
    # a computed alias instead — which also makes the sort case-insensitive.
    "title": "title_sort",
    "insights_count": "insights_count",
    "embedded": "embedded",
    "type": "type",
}

SOURCE_TYPE_EXPRESSION = (
    "IF asset.file_path != NONE THEN 'file' "
    "ELSE IF asset.url != NONE THEN 'link' ELSE 'text' END"
)


async def _stamp_source_view(source_id: str) -> None:
    # Best-effort write-on-read: recording the view timestamp must never turn a
    # successful read into a 500. Log and move on if the stamp update fails.
    try:
        await repo_query(
            "UPDATE $source_id SET last_viewed_at = time::now();",
            {"source_id": ensure_record_id(source_id)},
        )
    except Exception as e:
        logger.warning(f"Failed to stamp last_viewed_at for source {source_id}: {e}")


_BLOB_NAME = re.compile(r"^([0-9a-f]{64})(\.[A-Za-z0-9]{1,16})?$")


def _blob_identity(file_path: Optional[str]) -> dict[str, Any]:
    """Best-effort Asset kwargs describing a stored file.

    Content-addressed files already carry their hash in the name, so
    identifying one costs a stat and no read. Legacy uploads predate the
    blob store, so they are hashed on the spot - this upgrades them for
    free the first time they are touched, which is what makes delete-
    safety work for old rows too.

    Returns ``{}`` when nothing can be derived: the path may belong to a
    row being replayed in a test, or a file may have been removed out
    from under the record. Neither should fail the request - the Asset
    still has ``file_path``, which is all the pre-blob code needs.
    """
    if not file_path:
        return {}

    name = os.path.basename(file_path)

    # Content-addressed: the name *is* the hash.
    match = _BLOB_NAME.match(name)
    if match:
        identity: dict[str, Any] = {"sha256": match.group(1), "filename": name}
    else:
        identity = {}

    try:
        stat = os.stat(file_path)
    except OSError:
        return identity

    identity["size"] = stat.st_size
    if "filename" not in identity:
        identity["filename"] = name
    if "sha256" not in identity:
        try:
            with open(file_path, "rb") as handle:
                digest = hashlib.sha256()
                while chunk := handle.read(1024 * 1024):
                    digest.update(chunk)
            identity["sha256"] = digest.hexdigest()
        except OSError:
            # Size and name are still worth recording; the hash is what
            # makes delete safe, and its absence just falls back to the
            # legacy unlink-if-exists behaviour.
            pass
    return identity


def _storage_roots() -> list[str]:
    """Realpath'd roots that may legitimately hold source files.

    Both the legacy uploads folder and the content-addressed blob store.
    Callers must treat a miss here as untrusted input - it is the LFI
    guard for every path that reaches the filesystem from a request.
    """
    return [os.path.realpath(UPLOADS_FOLDER), os.path.realpath(BLOBS_FOLDER)]


def _is_within_storage_roots(candidate: str) -> bool:
    """True when *candidate* resolves inside one of the storage roots.

    Compared with ``os.path.commonpath`` rather than a ``startswith``
    prefix test: ``startswith('/data/uploads-evil')`` is true for a
    sibling directory that is not inside the root at all. ``commonpath``
    raises on mixed absolute/relative input, which is a rejection here.
    """
    try:
        resolved = os.path.realpath(candidate)
    except (OSError, ValueError):
        return False
    for root in _storage_roots():
        try:
            if os.path.commonpath([resolved, root]) == root:
                return True
        except ValueError:
            # Different drives or a relative/absolute mix: not contained.
            continue
    return False


def _write_uploaded_file(filename: str, content: bytes) -> str:
    """Sync filesystem work for save_uploaded_file() - run via asyncio.to_thread
    so a large upload doesn't block the event loop for other requests.

    Stored by content hash, so re-uploading a file already on disk writes
    nothing. Replaces the previous unique-filename counter, which could
    not detect a duplicate and produced a second copy on disk.
    """
    try:
        ref = store_bytes(content, filename)
    except Exception as e:
        logger.error(f"Failed to save uploaded file: {e}")
        raise

    if ref.deduped:
        logger.info(f"Uploaded file already stored: {ref.path}")
    else:
        logger.info(f"Saved uploaded file to: {ref.path}")
    return ref.path


async def save_uploaded_file(upload_file: UploadFile) -> str:
    """Save uploaded file to the blob store and return file path."""
    if not upload_file.filename:
        raise ValueError("No filename provided")

    content = await upload_file.read()
    return await asyncio.to_thread(_write_uploaded_file, upload_file.filename, content)


def parse_source_form_data(
    type: str = Form(...),
    notebook_id: Optional[str] = Form(None),
    notebooks: Optional[str] = Form(None),  # JSON string of notebook IDs
    url: Optional[str] = Form(None),
    content: Optional[str] = Form(None),
    title: Optional[str] = Form(None),
    # The language of the content. Set it for media: the speech model guesses
    # otherwise, and on a short Tamil or Malay clip it guesses wrong and
    # produces mixed-script noise rather than a transcript.
    language: Optional[str] = Form(None),
    transformations: Optional[str] = Form(None),  # JSON string of transformation IDs
    embed: str = Form("false"),  # Accept as string, convert to bool
    delete_source: str = Form("false"),  # Accept as string, convert to bool
    async_processing: str = Form("false"),  # Accept as string, convert to bool
    file: Optional[UploadFile] = File(None),
    extract_frames: str = Form("false"),
) -> tuple[SourceCreate, Optional[UploadFile]]:
    """Parse form data into SourceCreate model and return upload file separately."""
    import json

    # Convert string booleans to actual booleans
    def str_to_bool(value: str) -> bool:
        return value.lower() in ("true", "1", "yes", "on")

    embed_bool = str_to_bool(embed)
    delete_source_bool = str_to_bool(delete_source)
    async_processing_bool = str_to_bool(async_processing)
    extract_frames_bool = str_to_bool(extract_frames)

    # Parse JSON strings
    notebooks_list = None
    if notebooks:
        try:
            notebooks_list = json.loads(notebooks)
        except json.JSONDecodeError:
            logger.error(f"Invalid JSON in notebooks field: {notebooks}")
            raise HTTPException(
                status_code=422, detail="Invalid JSON in notebooks field"
            )

    transformations_list = []
    if transformations:
        try:
            transformations_list = json.loads(transformations)
        except json.JSONDecodeError:
            logger.error(f"Invalid JSON in transformations field: {transformations}")
            raise HTTPException(
                status_code=422, detail="Invalid JSON in transformations field"
            )

    # Create SourceCreate instance
    try:
        source_data = SourceCreate(
            type=type,
            notebook_id=notebook_id,
            notebooks=notebooks_list,
            url=url,
            content=content,
            title=title,
            language=language,
            file_path=None,  # Will be set later if file is uploaded
            transformations=transformations_list,
            embed=embed_bool,
            delete_source=delete_source_bool,
            async_processing=async_processing_bool,
            extract_frames=extract_frames_bool,
        )
    except ValidationError as e:
        errors = "; ".join(err.get("msg", "invalid value") for err in e.errors())
        logger.error(f"Invalid source form data: {errors}")
        raise HTTPException(status_code=422, detail=f"Invalid source data: {errors}")
    except Exception as e:
        logger.error(f"Failed to create SourceCreate instance: {e}")
        raise

    return source_data, file


def _asset_from_row(asset: Optional[dict]) -> Optional[AssetModel]:
    """Build the asset for a raw query row.

    Mirrors what _source_to_response does for a Source instance. The list
    endpoint goes straight from the database row to the response, so
    anything omitted here simply does not reach the UI.
    """
    if not asset:
        return None
    sha = asset.get("sha256")
    return AssetModel(
        file_path=resolve_blob_path(sha, asset.get("filename"))
        or asset.get("file_path"),
        url=asset.get("url"),
        sha256=sha,
        filename=asset.get("filename"),
        size=asset.get("size"),
    )


def _available_from_row(asset: Optional[dict]) -> Optional[bool]:
    """Same three-way answer as _is_source_file_available, from a raw row.

    True when the bytes are here, False when a hash says they should be
    but are not, None when there is no file to wait for.
    """
    if not asset:
        return None
    sha = asset.get("sha256")
    if not sha:
        return None
    local = resolve_blob_path(sha, asset.get("filename"))
    if not local:
        return False
    return os.path.exists(local)


@router.get("/sources", response_model=List[SourceListResponse])
async def get_sources(
    notebook_id: Optional[str] = Query(None, description="Filter by notebook ID"),
    limit: int = Query(
        50, ge=1, le=100, description="Number of sources to return (1-100)"
    ),
    offset: int = Query(0, ge=0, description="Number of sources to skip"),
    sort_by: str = Query(
        "updated",
        description="Field to sort by (type, title, created, updated, insights_count, or embedded)",
    ),
    sort_order: str = Query("desc", description="Sort order (asc or desc)"),
):
    """Get sources with pagination and sorting support."""
    try:
        # Validate sort parameters
        if sort_by not in SOURCE_SORT_FIELDS:
            raise HTTPException(
                status_code=400,
                detail=(
                    "sort_by must be one of: type, title, created, updated, "
                    "insights_count, embedded"
                ),
            )
        if sort_order.lower() not in ["asc", "desc"]:
            raise HTTPException(
                status_code=400, detail="sort_order must be 'asc' or 'desc'"
            )

        # Build ORDER BY clause
        order_clause = (
            f"ORDER BY {SOURCE_SORT_FIELDS[sort_by]} {sort_order.upper()}, id ASC"
        )

        # Build the query - same projection with or without the notebook
        # filter; only the WHERE clause and bound params differ.
        # Uses source.notebook_id field (reliable string field) instead of
        # reference graph edges (which have unreliable in/out string storage).
        # Note: notebook_id string field matches RecordID params, not string params.
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        where_clause = ""
        if notebook_id:
            # Verify notebook exists first
            notebook = await Notebook.get(notebook_id)
            if not notebook:
                raise HTTPException(status_code=404, detail="Notebook not found")
            where_clause = "WHERE notebook_id = $notebook_id"
            params["notebook_id"] = ensure_record_id(notebook_id)
        else:
            from_clause = "source"

        # Query sources - include command field with FETCH
        query = f"""
            SELECT id, asset, created, title, updated, topics, command,
            string::lowercase(title OR '') AS title_sort,
            ({SOURCE_TYPE_EXPRESSION}) AS type,
            (SELECT VALUE count() FROM source_insight WHERE source = $parent.id GROUP ALL)[0].count OR 0 AS insights_count,
            (SELECT VALUE id FROM source_embedding WHERE source = $parent.id LIMIT 1) != [] AS embedded
            FROM source
            {where_clause}
            {order_clause}
            LIMIT $limit START $offset
            FETCH command
        """
        result = await repo_query(query, params)

        # Convert result to response model
        # Command data is already fetched via FETCH command clause
        # Read once per request rather than per row. Sixteen small files
        # is nothing, but a phone reading them from an sdcard thousands
        # of times per page load is not.
        provenance = load_provenance()
        response_list = []
        for row in result:
            command = row.get("command")
            command_id = None
            status = None
            processing_info = None

            # Extract status from fetched command object (already resolved by FETCH)
            if command and isinstance(command, dict):
                command_id = str(command.get("id")) if command.get("id") else None
                status = command.get("status")
                # Extract execution metadata from nested result structure
                result_data = command.get("result")
                execution_metadata = (
                    result_data.get("execution_metadata", {})
                    if isinstance(result_data, dict)
                    else {}
                )
                processing_info = {
                    "started_at": execution_metadata.get("started_at"),
                    "completed_at": execution_metadata.get("completed_at"),
                    "error": _truncate_error(command.get("error_message")),
                    "progress": command.get("progress"),
                    "stage": command.get("stage"),
                }
            elif command:
                # Command exists but FETCH failed to resolve it (broken reference)
                command_id = str(command)
                status = "unknown"

            response_list.append(
                SourceListResponse(
                    id=row["id"],
                    title=row.get("title"),
                    topics=row.get("topics") or [],
                    asset=_asset_from_row(row.get("asset")),
                    embedded=row.get("embedded", False),
                    embedded_chunks=0,  # Not needed in list view
                    insights_count=row.get("insights_count", 0),
                    # This endpoint serialises straight from the query row
                    # rather than through _source_to_response, so it needs
                    # the availability check too - without it every source
                    # came back with file_available unset, including the
                    # synced ones whose bytes were sitting in the store.
                    file_available=_available_from_row(row.get("asset")),
                    # Provenance from the sync manifest: which device
                    # last wrote this entry, and whether this device
                    # holds the bytes. Optional, so a device with no sync
                    # directory simply returns nothing here.
                    **provenance.get(str(row["id"]), {}),
                    created=str(row["created"]),
                    updated=str(row["updated"]),
                    # Status fields from fetched command
                    command_id=command_id,
                    status=status,
                    processing_info=processing_info,
                )
            )

        return response_list
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching sources: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching sources")


@router.get("/sources/inbox/miniflux", response_model=List[SourceListResponse])
async def get_miniflux_inbox(
    limit: int = Query(20, ge=1, le=100, description="Number of items to return"),
):
    """Today's sources ingested from Miniflux.

    Miniflux sync marks its items with the `miniflux-inbox` topic, so this
    endpoint only looks at sources tagged that way and created on the current
    calendar day. Untagged sources (e.g. pre-tagging syncs or manual links)
    are intentionally excluded.
    """
    try:
        query = """
            SELECT id, asset, created, title, updated, topics,
            (SELECT VALUE count() FROM source_embedding WHERE source = $parent.id LIMIT 1)[0].count OR 0 AS insights_count,
            (SELECT VALUE id FROM source_embedding WHERE source = $parent.id LIMIT 1) != [] AS embedded
            FROM source
            WHERE topics CONTAINS 'miniflux-inbox'
            AND time::day(created) == time::day(time::now())
            ORDER BY created DESC
            LIMIT $limit
        """
        result = await repo_query(query, {"limit": limit})

        response_list = []
        for row in result:
            response_list.append(
                SourceListResponse(
                    id=row["id"],
                    title=row.get("title"),
                    topics=row.get("topics") or [],
                    asset=AssetModel(
                        file_path=row["asset"].get("file_path")
                        if row.get("asset")
                        else None,
                        url=row["asset"].get("url") if row.get("asset") else None,
                    )
                    if row.get("asset")
                    else None,
                    embedded=row.get("embedded", False),
                    embedded_chunks=0,  # Not needed in list view
                    insights_count=row.get("insights_count", 0),
                    created=str(row["created"]),
                    updated=str(row["updated"]),
                )
            )

        return response_list
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching Miniflux inbox: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching Miniflux inbox")


def _source_to_response(
    source: Source, embedded_chunks: int = 0, **extras: Any
) -> SourceResponse:
    """Build a SourceResponse from a Source, deriving the shared fields.

    Endpoint-specific fields (command_id, status, processing_info, notebooks,
    file_available, ...) are passed as keyword arguments and override the
    derived values.
    """
    fields: dict[str, Any] = {
        "id": source.id or "",
        "title": source.title,
        "topics": source.topics or [],
        "asset": AssetModel(
            file_path=source.local_file,
            url=source.asset.url,
            sha256=source.asset.sha256,
            filename=source.asset.filename,
            size=source.asset.size,
        )
        if source.asset
        else None,
        "full_text": source.full_text,
        "embedded": embedded_chunks > 0,
        "embedded_chunks": embedded_chunks,
        # Extraction observability (Week 5 Day 5 / Week 6 Day 1)
        "warnings": source.warnings or [],
        "timed_out_pages": source.timed_out_pages or [],
        "page_type": source.page_type,
        "extraction_quality": source.extraction_quality,
        "classification_confidence": source.classification_confidence,
        # Phase 1 extraction observability
        "extraction_method": source.extraction_method,
        "raw_char_count": source.raw_char_count,
        "extraction_warnings": source.extraction_warnings or [],
        "status": source.status,
        "artifacts": source.artifacts,
        "created": str(source.created),
        "updated": str(source.updated),
    }
    fields.update(extras)
    return SourceResponse(**fields)


def _cleanup_uploaded_file(
    file_path: Optional[str], upload_file: Optional[UploadFile]
) -> None:
    """Best-effort removal of a file this request uploaded, after a failure.

    Only removes files we created ourselves (an upload_file was provided) -
    never a caller-supplied file_path."""
    if file_path and upload_file:
        try:
            os.unlink(file_path)
        except Exception:
            pass


async def _build_content_state(
    source_data: SourceCreate, file_path: Optional[str]
) -> dict[str, Any]:
    """Validate the type-specific input and build the content_state passed to
    the processing command. The SSRF and LFI guards live here."""
    content_state: dict[str, Any] = {}

    if source_data.type == "link":
        if not source_data.url:
            raise HTTPException(status_code=400, detail="URL is required for link type")
        # Block SSRF to internal/metadata addresses before the server ever
        # fetches this URL (same guard used for provider-credential URLs).
        try:
            await validate_url(source_data.url, "source")
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        content_state["url"] = source_data.url
    elif source_data.type == "upload":
        # Use uploaded file path or provided file_path (backward compatibility)
        final_file_path = file_path or source_data.file_path
        if not final_file_path:
            raise HTTPException(
                status_code=400,
                detail="File upload or file_path is required for upload type",
            )
        # Validate file_path is within a storage root to prevent LFI.
        # Both roots are accepted: data/blobs holds new content-addressed
        # ingestions, data/uploads still holds files added before the
        # switch, and neither may move until they are re-ingested.
        if not _is_within_storage_roots(final_file_path):
            raise HTTPException(
                status_code=400,
                detail="Invalid file path: must be within a storage directory",
            )
        # Reject unsupported files before enqueueing a doomed background job.
        await _assert_file_supported(final_file_path)
        content_state["file_path"] = final_file_path
        content_state["delete_source"] = source_data.delete_source
    elif source_data.type == "text":
        if source_data.content is None:
            raise HTTPException(
                status_code=400, detail="Content is required for text type"
            )
        content_state["content"] = source_data.content
    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid source type. Must be link, upload, or text",
        )

    # Language is needed by the STT extractor for short-audio validation
    # and language hinting. Pass it through content_state for all types.
    if source_data.language:
        content_state["language"] = source_data.language

    if source_data.extract_frames:
        content_state["extract_frames"] = True

    return content_state


async def _create_source_async_path(
    source_data: SourceCreate,
    content_state: dict[str, Any],
    transformation_ids: List[str],
    file_path: Optional[str],
) -> SourceResponse:
    """ASYNC PATH: Create source record first, then queue command."""
    logger.info("Using async processing path")

    # Create source record with asset - let SurrealDB generate the ID
    # Persist asset before save so it's available for retry if processing fails
    if source_data.type == "link":
        source_asset = Asset(url=source_data.url)
    elif source_data.type == "upload":
        identity = _blob_identity(file_path or source_data.file_path)
        # The blob is named by hash, so without this the user's own
        # filename would be lost on download.
        identity["filename"] = content_state.get("filename") or identity.get("filename")
        source_asset = Asset(
            file_path=file_path or source_data.file_path,
            **{k: v for k, v in identity.items() if v is not None},
        )
    else:
        source_asset = None

    source = Source(
        title=source_data.title or "Processing...",
        topics=source_data.topics or [],
        asset=source_asset,
        notebook_id=source_data.notebook_id
        or (source_data.notebooks or [None])[0],
        # For text-type sources, content IS the full text. Set it immediately
        # so full_text is available without waiting for the graph pipeline.
        # The ingestion script (scripts/ingest_study_docs.py) does the same.
        full_text=source_data.content if source_data.type == "text" else None,
        # The declared language. It decides which speech model the phone
        # loads, and stops the model guessing - see speech/client.py.
        language=source_data.language,
    )
    await source.save()

    # Add source to notebooks immediately so it appears in the UI
    # The source_graph will skip adding duplicates
    for notebook_id in source_data.notebooks or []:
        await source.add_to_notebook(notebook_id)

    try:
        # Import command modules to ensure they're registered
        import commands.source_commands  # noqa: F401

        # Submit command for background processing
        command_input = SourceProcessingInput(
            source_id=str(source.id),
            content_state=content_state,
            notebook_ids=source_data.notebooks,
            transformations=transformation_ids,
            embed=source_data.embed,
        )

        command_id = await CommandService.submit_command_job(
            "open_notebook",  # app name
            "process_source",  # command name
            command_input.model_dump(),
        )

        logger.info(f"Submitted async processing command: {command_id}")

        # Update source with command reference immediately
        # command_id already includes 'command:' prefix
        source.command = ensure_record_id(command_id)
        await source.save()

        # Return source with command info
        return _source_to_response(
            source,
            asset=None,  # Will be populated after processing
            full_text=None,  # Will be populated after processing
            embedded=False,  # Will be updated after processing
            embedded_chunks=0,
            command_id=command_id,
            status="new",
            processing_info={"async": True, "queued": True},
        )

    except (HTTPException, OpenNotebookError):
        # Clean up source record before the error propagates (typed domain
        # errors are mapped by the global handlers in api/main.py)
        try:
            await source.delete()
        except Exception:
            pass
        raise
    except Exception as e:
        logger.error(f"Failed to submit async processing command: {e}")
        # Clean up source record on command submission failure
        try:
            await source.delete()
        except Exception:
            pass
        # The uploaded file (if any) is cleaned up by create_source's handlers
        raise HTTPException(status_code=500, detail="Failed to queue processing")


async def _create_source_sync_path(
    source_data: SourceCreate,
    content_state: dict[str, Any],
    transformation_ids: List[str],
) -> SourceResponse:
    print(f"DEBUG_CS_PATH_FUNC: _create_source_sync_path called", flush=True)
    """SYNC PATH: Execute synchronously using execute_command_sync.
    """
    print(f"DEBUG_CS_PATH: _create_source_sync_path called for type={source_data.type}", flush=True)
    logger.info("Using sync processing path")
    """Resilient: if LLM processing (transformations/embedding) fails due to
    no model being configured, the source is still saved with extracted
    content and returned to the caller. Processing can be retried later
    via the embed/rebuild endpoints.
    """
    logger.info("Using sync processing path")

    try:
        # Import command modules to ensure they're registered
        import commands.source_commands  # noqa: F401

        # Create source record - let SurrealDB generate the ID
        source = Source(
            title=source_data.title or "Processing...",
            topics=source_data.topics or [],
            # For text-type sources, content IS the full text. Set it immediately
            # so full_text is available without waiting for the graph pipeline.
            full_text=source_data.content if source_data.type == "text" else None,
        )
        await source.save()

        # Add source to notebooks immediately so it appears in the UI
        # The source_graph will skip adding duplicates
        for notebook_id in source_data.notebooks or []:
            await source.add_to_notebook(notebook_id)

        # Execute command synchronously
        command_input = SourceProcessingInput(
            source_id=str(source.id),
            content_state=content_state,
            notebook_ids=source_data.notebooks,
            transformations=transformation_ids,
            embed=source_data.embed,
        )

        # Run in thread pool to avoid blocking the event loop
        # execute_command_sync uses asyncio.run() internally which can't
        # be called from an already-running event loop (FastAPI)
        # 60s timeout: extraction is fast; LLM provisioning should fail
        # fast when no model is configured rather than hanging for 5 minutes.
        logger.info(f"create_source_sync_path: calling execute_command_sync for source_id={source.id}")
        print(f"DEBUG_CS: calling execute_command_sync for source_id={source.id}", flush=True)
        result = await asyncio.to_thread(
            execute_command_sync,
            "open_notebook",  # app name
            "process_source",  # command name
            command_input.model_dump(),
            timeout=60,  # 1 minute timeout — fail fast, don't hang
        )

        if not result.is_success():
            # Processing failed (e.g., no model configured for transformations).
            # Don't delete the source — it has extracted content and can be
            # re-processed later via embed/rebuild endpoints.
            err_msg = _truncate_error(result.error_message or "")
            if "No model configured" in err_msg or "ConfigurationError" in err_msg:
                logger.warning(
                    f"Source {source.id} saved without LLM processing: {err_msg}"
                )
            else:
                logger.error(f"Sync processing failed for {source.id}: {err_msg}")
        else:
            logger.info(f"Source {source.id} processed successfully")

        # Get the saved source (may or may not have transformations/embeddings)
        processed_source = await Source.get(source.id)
        if not processed_source:
            raise HTTPException(status_code=500, detail="Processed source not found")

        # Generate multi-resolution artifacts from full_text (Option B).
        # Zero-LLM-cost: raw.md, dense_facts.md, hierarchical_summary.md
        # are persisted alongside the source for chat context regulation.
        # Merge with any existing av_extract data from extract_stage
        # (Phase 2 audio/video extractors) rather than overwriting it.
        if processed_source.full_text and processed_source.full_text.strip():
            try:
                art = generate_artifacts(
                    processed_source.full_text, source_id=str(processed_source.id)
                )
                artifacts = art.to_dict()
                # Preserve av_extract from extract_stage (audio/video extractors).
                # SurrealDB may store av_extract either wrapped as {"av_extract": {...}}
                # or unwrapped as {...} depending on how the option<string> column
                # serializes the dict. Handle both cases.
                existing = processed_source.artifacts or {}
                if isinstance(existing, dict):
                    if existing.get("av_extract"):
                        artifacts["av_extract"] = existing["av_extract"]
                    elif existing.get("coverage_score") is not None or existing.get("webvtt"):
                        artifacts["av_extract"] = existing
                import json as _json
                from open_notebook.database.repository import repo_query
                sid = str(processed_source.id) if processed_source.id else "UNKNOWN"
                await repo_query(
                    "DEFINE FIELD IF NOT EXISTS artifacts ON source TYPE option<string>"
                )
                await repo_query(
                    f"UPDATE {sid} SET artifacts = $artifacts",
                    {"sid": sid, "artifacts": _json.dumps(artifacts)},
                )
                # Keep the in-memory object in sync with what we just wrote
                processed_source.artifacts = artifacts
                logger.info(
                    f"Generated artifacts for source {processed_source.id}: "
                    f"raw={art.raw_char_count}ch, "
                    f"dense_facts={art.dense_facts_char_count}ch, "
                    f"summary={art.summary_char_count}ch"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"Artifact generation failed for source {processed_source.id}: {exc}"
                )

        embedded_chunks = await processed_source.get_embedded_chunks()
        return _source_to_response(processed_source, embedded_chunks=embedded_chunks)

    except HTTPException:
        raise
    except ConfigurationError as e:
        # No model configured for the requested type — source is saved,
        # just without LLM processing. Return it so user can configure
        # a model and re-process later.
        logger.warning(f"Source {source.id if source.id else 'unknown'} saved without model: {e}")
        processed_source = await Source.get(source.id)
        if processed_source:
            # Generate artifacts from full_text if available (extraction
            # may have populated it even without LLM processing).
            if processed_source.full_text and processed_source.full_text.strip():
                try:
                    art = generate_artifacts(
                        processed_source.full_text,
                        source_id=str(processed_source.id),
                    )
                    artifacts = art.to_dict()
                    # Preserve av_extract from extract_stage (audio/video extractors).
                    # SurrealDB may store av_extract either wrapped as {"av_extract": {...}}
                    # or unwrapped as {...} depending on how the option<string> column
                    # serializes the dict. Handle both cases.
                    existing = processed_source.artifacts or {}
                    if isinstance(existing, dict):
                        if existing.get("av_extract"):
                            artifacts["av_extract"] = existing["av_extract"]
                        elif existing.get("coverage_score") is not None or existing.get("webvtt"):
                            artifacts["av_extract"] = existing
                    import json as _json
                    from open_notebook.database.repository import repo_query
                    sid = str(processed_source.id) if processed_source.id else "UNKNOWN"
                    await repo_query(
                        "DEFINE FIELD IF NOT EXISTS artifacts ON source TYPE option<string>"
                    )
                    await repo_query(
                        f"UPDATE {sid} SET artifacts = $artifacts",
                        {"sid": sid, "artifacts": _json.dumps(artifacts)},
                    )
                    processed_source.artifacts = artifacts
                    logger.info(
                        f"Generated artifacts for source {processed_source.id}: "
                        f"raw={art.raw_char_count}ch, "
                        f"dense_facts={art.dense_facts_char_count}ch, "
                        f"summary={art.summary_char_count}ch"
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        f"Artifact generation failed for source {processed_source.id}: {exc}"
                    )
            embedded_chunks = await processed_source.get_embedded_chunks()
            return _source_to_response(processed_source, embedded_chunks=embedded_chunks)
        raise HTTPException(
            status_code=500,
            detail=f"No model configured for source processing: {str(e)}",
        )
    except Exception as e:
        logger.error(f"Sync processing failed: {e}")
        # Still try to return the source if it was saved
        try:
            processed_source = await Source.get(source.id)
            if processed_source:
                embedded_chunks = await processed_source.get_embedded_chunks()
                return _source_to_response(processed_source, embedded_chunks=embedded_chunks)
        except Exception:
            pass
        raise


@router.post("/sources", response_model=SourceResponse)
async def create_source(
    form_data: tuple[SourceCreate, Optional[UploadFile]] = Depends(
        parse_source_form_data
    ),
):
    """Create a new source with support for both JSON and multipart form data."""
    source_data, upload_file = form_data

    # Initialize file_path before try block so exception handlers can reference it
    file_path = None

    try:
        # Verify all specified notebooks exist (backward compatibility support)
        for notebook_id in source_data.notebooks or []:
            notebook = await Notebook.get(notebook_id)
            if not notebook:
                raise HTTPException(
                    status_code=404, detail=f"Notebook {notebook_id} not found"
                )

        # Handle file upload if provided
        if upload_file and source_data.type == "upload":
            try:
                file_path = await save_uploaded_file(upload_file)
            except Exception as e:
                logger.error(f"File upload failed: {e}")
                raise HTTPException(status_code=400, detail="File upload failed")

            # Preprocess the uploaded file to `.md` for context use (B6-B9).
            # The `.md` is stored alongside the source and referenced in chat.
            try:
                preprocess_result = await preprocessor_service.preprocess(
                    file_path,
                    settings=PreprocessSettings(),
                    language=source_data.language,
                )
                if preprocess_result.ok and preprocess_result.markdown_path:
                    content_state_preprocess = {
                        "markdown_path": preprocess_result.markdown_path,
                        "markdown_content": preprocess_result.markdown_content,
                        "preprocess_file_group": preprocess_result.file_group,
                        "preprocess_force_enabled": preprocess_result.force_enabled,
                    }
                else:
                    logger.warning(
                        f"Preprocessing failed for {file_path}: {preprocess_result.error}"
                    )
                    content_state_preprocess = {}
            except Exception as e:
                logger.warning(f"Preprocessing exception for {file_path}: {e}")
                content_state_preprocess = {}

        # Prepare content_state for processing (type validation + SSRF/LFI guards)
        content_state = await _build_content_state(source_data, file_path)
        if upload_file and upload_file.filename:
            # Survives the hash-named blob: the user downloaded their
            # PDF as "report (1).pdf", not as a sha256.
            content_state["filename"] = os.path.basename(upload_file.filename)

        # Merge preprocess results into content_state so the source
        # processing command can use the `.md` for extraction/chat.
        if upload_file and source_data.type == "upload":
            content_state.update(content_state_preprocess)
        # The extraction graph needs the hash too, so its delete_source
        # cleanup can tell whether this blob is shared with another
        # source before it unlinks anything.
        sha256 = _blob_identity(file_path).get("sha256")
        if sha256:
            content_state["sha256"] = sha256

        # Validate transformations exist
        transformation_ids = source_data.transformations or []
        for trans_id in transformation_ids:
            transformation = await Transformation.get(trans_id)
            if not transformation:
                raise HTTPException(
                    status_code=404, detail=f"Transformation {trans_id} not found"
                )

        # Branch based on processing mode
        if source_data.async_processing:
            return await _create_source_async_path(
                source_data, content_state, transformation_ids, file_path
            )
        return await _create_source_sync_path(
            source_data, content_state, transformation_ids
        )

    except HTTPException:
        # Clean up uploaded file on HTTP exceptions if we created it
        _cleanup_uploaded_file(file_path, upload_file)
        raise
    except InvalidInputError as e:
        # Clean up uploaded file on validation errors if we created it
        _cleanup_uploaded_file(file_path, upload_file)
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        # Clean up uploaded file before the global handlers map the error
        _cleanup_uploaded_file(file_path, upload_file)
        raise
    except Exception as e:
        logger.error(f"Error creating source: {str(e)}")
        # Clean up uploaded file on unexpected errors if we created it
        _cleanup_uploaded_file(file_path, upload_file)
        raise HTTPException(status_code=500, detail="Error creating source")


@router.post("/sources/json", response_model=SourceResponse)
async def create_source_json(source_data: SourceCreate):
    """Create a new source using JSON payload (legacy endpoint for backward compatibility)."""
    # Convert to form data format and call main endpoint
    form_data = (source_data, None)
    return await create_source(form_data)


async def _resolve_source_file(source_id: str) -> tuple[str, str]:
    source = await Source.get(source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")

    # Derived from the content hash when there is no stored path, so a
    # synced source downloads once its bytes have arrived.
    file_path = source.local_file
    if not file_path:
        raise HTTPException(status_code=404, detail="Source has no file to download")

    resolved_path = os.path.realpath(file_path)

    if not _is_within_storage_roots(file_path):
        logger.warning(
            f"Blocked download outside storage directories for source {source_id}: {resolved_path}"
        )
        raise HTTPException(status_code=403, detail="Access to file denied")

    if not os.path.exists(resolved_path):
        raise HTTPException(status_code=404, detail="File not found on server")

    # Prefer the stored original name: blobs are named by hash, so
    # basename() would hand the user "a3f9….pdf" as a download name.
    filename = (source.asset.filename if source.asset else None) or os.path.basename(
        resolved_path
    )
    return resolved_path, filename


def _is_source_file_available(source: Source) -> Optional[bool]:
    """Whether this device can open the source's file right now.

    Goes through ``Source.local_file`` rather than reading
    ``asset.file_path``. A source that arrived by sync has a content hash
    and no path - copying the sending device's path would name a file
    that does not exist here - so the path is derived from the hash. A
    check that only looked at the stored path reported "no file" for
    every imported source even with the bytes sitting in the blob store.
    """
    if not source or not source.asset:
        return None

    local = source.local_file
    if not local:
        # A hash that resolves to nothing means the bytes have not
        # arrived yet - "unavailable", not "not a file". The two mean
        # different things to the UI: one is a transfer still pending,
        # the other means there is nothing to wait for.
        return False if source.asset.sha256 else None

    if not _is_within_storage_roots(local):
        return False

    return os.path.exists(local)


@router.get("/sources/{source_id}", response_model=SourceResponse)
async def get_source(source_id: str):
    """Get a specific source by ID."""
    try:
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        await _stamp_source_view(source.id or source_id)

        # Get status information if command exists
        # Prefer the source's own status field (set by index_stage to "ready"
        # or "extracting_failed") over the command's status, which stays
        # "completed" even after the source is fully indexed.
        status = source.status
        processing_info = None
        if source.command:
            try:
                if status is None:
                    status = await source.get_status()
                processing_info = await source.get_processing_progress()
            except Exception as e:
                logger.warning(f"Failed to get status for source {source_id}: {e}")
                status = status or "unknown"

        embedded_chunks = await source.get_embedded_chunks()

        # Get associated notebooks
        notebooks_query = await repo_query(
            "SELECT VALUE out FROM reference WHERE in = $source_id",
            {"source_id": ensure_record_id(source.id or source_id)},
        )
        notebook_ids = (
            [str(nb_id) for nb_id in notebooks_query] if notebooks_query else []
        )

        return _source_to_response(
            source,
            embedded_chunks=embedded_chunks,
            file_available=_is_source_file_available(source),
            # Status fields
            command_id=str(source.command) if source.command else None,
            status=status,
            processing_info=processing_info,
            # Notebook associations
            notebooks=notebook_ids,
        )
    except HTTPException:
        raise
    except NotFoundError:
        raise HTTPException(status_code=404, detail="Source not found")
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching source")


@router.head("/sources/{source_id}/download")
async def check_source_file(source_id: str):
    """Check if a source has a downloadable file."""
    try:
        await _resolve_source_file(source_id)
        return Response(status_code=200)
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error checking file for source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to verify file")


@router.get("/sources/{source_id}/download")
async def download_source_file(source_id: str):
    """Download the original file associated with an uploaded source."""
    try:
        resolved_path, filename = await _resolve_source_file(source_id)
        return FileResponse(
            path=resolved_path,
            filename=filename,
            media_type="application/octet-stream",
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error downloading file for source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to download source file")


@router.get("/sources/{source_id}/webvtt")
async def get_source_webvtt(source_id: str):
    """Serve WebVTT captions for an AV-extracted source.

    Reads ``source.artifacts["av_extract"]["webvtt"]`` and returns it with
    ``Content-Type: text/vtt`` so it can be used with HTML
    ``<video><track>`` elements.
    """
    try:
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        artifacts = source.artifacts or {}
        av_extract = artifacts.get("av_extract") or {}
        webvtt = av_extract.get("webvtt")

        if not webvtt:
            raise HTTPException(
                status_code=404, detail="No WebVTT captions available for this source"
            )

        return Response(
            content=webvtt,
            media_type="text/vtt",
            headers={"Content-Disposition": f'inline; filename="{source_id}.vtt"'},
        )
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error serving WebVTT for source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to serve WebVTT captions")


@router.get("/sources/{source_id}/status", response_model=SourceStatusResponse)
async def get_source_status(source_id: str):
    """Get processing status for a source."""
    try:
        # First, verify source exists
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        # Check if this is a legacy source (no command)
        if not source.command:
            return SourceStatusResponse(
                status=None,
                message="Legacy source (completed before async processing)",
                processing_info=None,
                command_id=None,
            )

        # Get command status and processing info
        try:
            status = await source.get_status()
            processing_info = await source.get_processing_progress()

            # Generate descriptive message based on status
            if status == "completed":
                message = "Source processing completed successfully"
            elif status == "failed":
                message = "Source processing failed"
            elif status == "running":
                message = "Source processing in progress"
            elif status == "queued":
                message = "Source processing queued"
            elif status == "unknown":
                message = "Source processing status unknown"
            else:
                message = f"Source processing status: {status}"

            return SourceStatusResponse(
                status=status,
                message=message,
                processing_info=processing_info,
                command_id=str(source.command) if source.command else None,
            )

        except Exception as e:
            logger.warning(f"Failed to get status for source {source_id}: {e}")
            return SourceStatusResponse(
                status="unknown",
                message="Failed to retrieve processing status",
                processing_info=None,
                command_id=str(source.command) if source.command else None,
            )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching status for source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching source status")


@router.put("/sources/{source_id}", response_model=SourceResponse)
async def update_source(source_id: str, source_update: SourceUpdate):
    """Update a source."""
    try:
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        # Update only provided fields
        if source_update.title is not None:
            source.title = source_update.title
        if source_update.topics is not None:
            source.topics = source_update.topics
        if source_update.language is not None:
            source.language = source_update.language

        await source.save()

        embedded_chunks = await source.get_embedded_chunks()
        return _source_to_response(source, embedded_chunks=embedded_chunks)
    except HTTPException:
        raise
    except InvalidInputError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error updating source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error updating source")


@router.post("/sources/{source_id}/retry", response_model=SourceResponse)
async def retry_source_processing(source_id: str):
    """Retry processing for a failed or stuck source."""
    try:
        # First, verify source exists
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        # Check if source already has a running command
        if source.command:
            try:
                status = await source.get_status()
                if status in ["running", "queued"]:
                    raise HTTPException(
                        status_code=400,
                        detail="Source is already processing. Cannot retry while processing is active.",
                    )
            except Exception as e:
                logger.warning(
                    f"Failed to check current status for source {source_id}: {e}"
                )
                # Continue with retry if we can't check status

        # Get notebooks that this source belongs to. `reference` is a graph edge
        # (RELATE source->reference->notebook), so it only has `in`/`out` columns —
        # there is no `source`/`notebook` column. Mirror the working query at the
        # source-list path above. See issue #861.
        references = await repo_query(
            "SELECT VALUE out FROM reference WHERE in = $source_id",
            {"source_id": ensure_record_id(source.id or source_id)},
        )
        notebook_ids = [str(nb_id) for nb_id in references] if references else []

        if not notebook_ids:
            raise HTTPException(
                status_code=400, detail="Source is not associated with any notebooks"
            )

        # Prepare content_state based on source asset
        content_state = {}
        if source.asset:
            # local_file, not asset.file_path: a synced source carries a
            # hash and no stored path, and re-processing it needs the real
            # local one. Without this the retry route 400s on every source
            # that came from another device.
            local = source.local_file
            if local:
                # Don't re-queue a retry for a file content-core can't extract.
                await _assert_file_supported(local)
                content_state = {
                    "file_path": local,
                    "sha256": source.asset.sha256,
                    "filename": source.asset.filename,
                    "delete_source": False,  # Don't delete on retry
                }
            elif source.asset.url:
                content_state = {"url": source.asset.url}
            else:
                raise HTTPException(
                    status_code=400, detail="Source asset has no file_path or url"
                )
        else:
            # Check if it's a text source by trying to get full_text
            if source.full_text:
                content_state = {"content": source.full_text}
            else:
                raise HTTPException(
                    status_code=400, detail="Cannot determine source content for retry"
                )

        try:
            # Import command modules to ensure they're registered
            import commands.source_commands  # noqa: F401

            # Submit new command for background processing
            command_input = SourceProcessingInput(
                source_id=str(source.id),
                content_state=content_state,
                notebook_ids=notebook_ids,
                transformations=[],  # Use default transformations on retry
                embed=True,  # Always embed on retry
            )

            command_id = await CommandService.submit_command_job(
                "open_notebook",  # app name
                "process_source",  # command name
                command_input.model_dump(),
            )

            logger.info(
                f"Submitted retry processing command: {command_id} for source {source_id}"
            )

            # Update source with new command ID
            # command_id already includes 'command:' prefix
            source.command = ensure_record_id(command_id)
            await source.save()

            # Get current embedded chunks count
            embedded_chunks = await source.get_embedded_chunks()

            # Return updated source response
            return _source_to_response(
                source,
                embedded_chunks=embedded_chunks,
                command_id=command_id,
                status="queued",
                processing_info={"retry": True, "queued": True},
            )

        except Exception as e:
            logger.error(
                f"Failed to submit retry processing command for source {source_id}: {e}"
            )
            raise HTTPException(
                status_code=500, detail="Failed to queue retry processing"
            )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error retrying source processing for {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error retrying source processing")


@router.delete("/sources/{source_id}")
async def delete_source(source_id: str):
    """Delete a source."""
    try:
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        await source.delete()

        return {"message": "Source deleted successfully"}
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error deleting source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error deleting source")


@router.get("/sources/{source_id}/insights", response_model=List[SourceInsightResponse])
async def get_source_insights(source_id: str):
    """Get all insights for a specific source."""
    try:
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        insights = await source.get_insights()
        return [
            SourceInsightResponse(
                id=insight.id or "",
                source_id=source_id,
                insight_type=insight.insight_type,
                content=insight.content,
                created=insight.created.isoformat() if insight.created else None,
                updated=insight.updated.isoformat() if insight.updated else None,
            )
            for insight in insights
        ]
    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error fetching insights for source {source_id}: {str(e)}")
        raise HTTPException(status_code=500, detail="Error fetching insights")


@router.post(
    "/sources/{source_id}/insights",
    response_model=InsightCreationResponse,
    status_code=202,
)
async def create_source_insight(source_id: str, request: CreateSourceInsightRequest):
    """
    Start insight generation for a source by running a transformation.

    This endpoint returns immediately with a 202 Accepted status.
    The transformation runs asynchronously in the background via the job queue.
    Poll GET /sources/{source_id}/insights to see when the insight is ready.
    """
    try:
        # Validate source exists
        source = await Source.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")

        # Don't queue a transformation the model can only answer by inventing
        # content (e.g. a link that failed to fetch).
        if not source.full_text or not source.full_text.strip():
            raise InvalidInputError("Source has no text content")

        # Validate transformation exists
        transformation = await Transformation.get(request.transformation_id)
        if not transformation:
            raise HTTPException(status_code=404, detail="Transformation not found")

        # Submit transformation as background job (fire-and-forget)
        command_id = submit_held(
            "open_notebook",
            "run_transformation",
            {
                "source_id": source_id,
                "transformation_id": request.transformation_id,
            },
        )
        logger.info(
            f"Submitted run_transformation command {command_id} for source {source_id}"
        )

        # Return immediately with command_id for status tracking
        return InsightCreationResponse(
            status="pending",
            message="Insight generation started",
            source_id=source_id,
            transformation_id=request.transformation_id,
            command_id=str(command_id),
        )

    except HTTPException:
        raise
    except OpenNotebookError:
        raise
    except Exception as e:
        logger.error(f"Error starting insight generation for source {source_id}: {e}")
        raise HTTPException(status_code=500, detail="Error starting insight generation")
