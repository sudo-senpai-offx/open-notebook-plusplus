"""Cloud file-processing offload with local fallback for 3GB devices.

Cloud-first architecture: offload heavy PDF/table/layout extraction to cloud
services when online, saving CPU cycles and transient RAM spikes (~150MB+)
on constrained devices. Local floor: existing Docling + tesseract pipeline
is preserved intact for offline use — documents are never unextractable.

Supported cloud providers:
  - vlm-run: VLM Run Gateway (https://gateway.vlm.run/v1/openai)
    OpenAI-compatible, no signup, per-IP limits (10/min, 30/hr, 100/day, $2/day).
    Accepts base64-encoded PDFs (files <= 10MB). Returns Markdown.
  - mineru: MinerU HTTP API (no API key), PDF → Markdown with tables/formulas.
    Multipart streaming — safe for larger files.
  - hardparse: hardparse HTTP API (100 req/day per IP),
    PDF/image → clean Markdown with tables and LaTeX. Multipart streaming.

Each provider accepts a PDF file path and returns extracted Markdown text.
Results are normalized to CloudParseResult, shape-compatible with ExtractResult
so callers (extract_stage, _ocr_result_to_extract_dict) need no changes.

Usage:
    flags = await ProcessingFlags.get_instance()
    service = CloudParseService(flags)
    try:
        result = await service.extract_pdf(file_path, page_count, language)
        if result.text.strip():
            # cloud succeeded — use it, skip local pipeline
            return _cloud_result_to_extract_dict(state, cmd_id, ..., result)
    finally:
        await service.close()
    # cloud failed — fall through to local pdftotext/tesseract pipeline
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

# ── Cloud provider base URLs (no API key required for Tier 1) ────────────────
VLM_RUN_BASE_URL = "https://gateway.vlm.run/v1/openai"
VLM_RUN_MODEL = "vlm-run/factory"

# Maximum file size for base64-encoded providers (vlm-run). Above this, skip
# base64 encoding to avoid a ~1.33x RAM spike on 3GB devices, and fall
# straight through to multipart-streaming providers (mineru/hardparse).
VLM_RUN_MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

# Per-provider default models for the OpenAI-compatible chat/completions path.
PROVIDER_DEFAULT_MODEL = {
    "vlm-run": VLM_RUN_MODEL,
    "mineru": "mineru/layout",
    "hardparse": "hardparse/factory",
}

CLOUD_PARSE_PROVIDERS = ("vlm-run", "mineru", "hardparse")

# Cloud request timeout (seconds). Generous because large PDFs take time.
CLOUD_REQUEST_TIMEOUT = 120.0

# Fast connect timeout so unreachable gateways fail fast instead of hanging.
CLOUD_CONNECT_TIMEOUT = 5.0

# Minimum extracted text length to consider cloud extraction successful.
# Below this, treat as empty and fall back to local pipeline.
MIN_CLOUD_TEXT_CHARS = 50

# HTTP status codes that should trigger fallback to the next provider
# (as opposed to a hard failure that skips remaining providers).
RETRIABLE_STATUS_CODES = {404, 405, 408, 429, 500, 502, 503, 504}


@dataclass
class CloudParseResult:
    """Result of cloud file-processing extraction.

    Shape-compatible with open_notebook.preprocess.tools.pdf.ExtractResult
    plus provider/fallback metadata, so callers can swap in cloud results
    without changing downstream indexing code.
    """

    text: str = ""
    pages_processed: int = 0
    pages_total: int = 0
    timed_out_pages: List[int] = field(default_factory=list)
    checkpoint_position: int = 0
    provider: Optional[str] = None
    fallback_used: bool = False
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "pages_processed": self.pages_processed,
            "pages_total": self.pages_total,
            "timed_out_pages": self.timed_out_pages,
            "checkpoint_position": self.checkpoint_position,
            "provider": self.provider,
            "fallback_used": self.fallback_used,
            "warnings": self.warnings,
        }


class CloudParseService:
    """Cloud-first file-processing with local fallback.

    Tries cloud providers in order when enabled. Falls back to the local
    pipeline (pdftotext/tesseract) when cloud is unavailable or fails.

    No pre-flight /health probe: free-tier gateways frequently lack one and
    would return 404/405, causing a false-negative that skips extraction
    entirely. Instead, we attempt the POST directly and treat connection
    errors, retriable status codes, and empty responses as signals to advance
    to the next provider.

    The caller is responsible for closing the service (closes the httpx client).
    """

    def __init__(self, flags):
        self.flags = flags
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                CLOUD_REQUEST_TIMEOUT, connect=CLOUD_CONNECT_TIMEOUT
            )
            self._client = httpx.AsyncClient(timeout=timeout)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ── Capability / availability ────────────────────────────────────────────

    def is_cloud_enabled(self) -> bool:
        """True if cloud_parse_enabled flag is True."""
        return bool(getattr(self.flags, "cloud_parse_enabled", False))

    def configured_provider(self) -> str:
        """Return the configured cloud provider, defaulting to vlm-run."""
        provider = getattr(self.flags, "cloud_parse_provider", None)
        if provider and provider in CLOUD_PARSE_PROVIDERS:
            return provider
        return "vlm-run"

    # ── Extraction ───────────────────────────────────────────────────────────

    async def extract_pdf(
        self,
        file_path: str,
        page_count: int,
        language: Optional[str] = None,
    ) -> CloudParseResult:
        """Extract text from a PDF via cloud providers, with local fallback.

        Tries providers in priority order (configured first, then others).
        No pre-flight health probe: each POST is attempted directly, and
        connection errors, retriable status codes (404/405/429/5xx), and
        empty responses all advance to the next provider.

        Returns a CloudParseResult. On cloud success, fallback_used=False and
        provider is set. On total cloud failure, returns an empty result with
        fallback_used=True so the caller knows to use the local pipeline.
        """
        provider = self.configured_provider()

        if not self.is_cloud_enabled():
            return CloudParseResult(
                fallback_used=True,
                warnings=["cloud_parse_enabled is False — using local pipeline"],
            )

        # Try each provider in priority order (configured first, then others).
        # No pre-flight health check — we probe via the actual extraction POST.
        providers_to_try = [provider] + [
            p for p in CLOUD_PARSE_PROVIDERS if p != provider
        ]

        last_error: Optional[str] = None
        for prov in providers_to_try:
            try:
                # Skip base64-encoded providers for large files (RAM guard).
                if prov == "vlm-run" and os.path.exists(file_path):
                    file_size = os.path.getsize(file_path)
                    if file_size > VLM_RUN_MAX_FILE_SIZE:
                        last_error = (
                            f"{prov} skipped: file {file_size} bytes > "
                            f"{VLM_RUN_MAX_FILE_SIZE} bytes base64 limit"
                        )
                        logger.debug(last_error)
                        continue

                result = await self._extract_via_provider(
                    prov, file_path, page_count, language
                )
                if result.text.strip() and len(result.text) >= MIN_CLOUD_TEXT_CHARS:
                    result.provider = prov
                    result.fallback_used = False
                    logger.info(
                        f"Cloud PDF extraction via {prov}: "
                        f"{len(result.text)} chars, "
                        f"{result.pages_processed}/{result.pages_total} pages"
                    )
                    return result
                logger.debug(
                    f"Cloud provider {prov} returned too little text "
                    f"({len(result.text)} chars < {MIN_CLOUD_TEXT_CHARS})"
                )
                last_error = f"{prov} returned insufficient text"
            except httpx.HTTPStatusError as exc:
                # Retriable HTTP errors → try next provider.
                if exc.response.status_code in RETRIABLE_STATUS_CODES:
                    last_error = f"{prov}: HTTP {exc.response.status_code}"
                    logger.debug(
                        f"Cloud provider {prov} returned retriable "
                        f"HTTP {exc.response.status_code}, trying next"
                    )
                    continue
                # Non-retriable → still try next provider rather than aborting.
                last_error = f"{prov}: HTTP {exc.response.status_code}"
                logger.warning(
                    f"Cloud provider {prov} returned non-retriable "
                    f"HTTP {exc.response.status_code}: {exc}"
                )
                continue
            except Exception as exc:  # noqa: BLE001 — try next provider
                last_error = f"{prov}: {exc}"
                logger.warning(f"Cloud PDF extraction via {prov} failed: {exc}")
                continue

        # All cloud providers failed — fall back to local pipeline.
        return CloudParseResult(
            fallback_used=True,
            warnings=[
                f"Cloud parse unavailable ({last_error or 'unknown error'}) — "
                "using local pdftotext/tesseract pipeline"
            ],
        )

    async def _extract_via_provider(
        self,
        provider: str,
        file_path: str,
        page_count: int,
        language: Optional[str],
    ) -> CloudParseResult:
        """Dispatch to a specific cloud provider's extract method."""
        if provider == "vlm-run":
            return await self._extract_vlm_run(file_path, page_count, language)
        elif provider == "mineru":
            return await self._extract_mineru(file_path, page_count, language)
        elif provider == "hardparse":
            return await self._extract_hardparse(file_path, page_count, language)
        else:
            raise ValueError(f"Unknown cloud parse provider: {provider}")

    # ── Provider implementations ─────────────────────────────────────────────

    async def _extract_vlm_run(
        self,
        file_path: str,
        page_count: int,
        language: Optional[str],
    ) -> CloudParseResult:
        """Extract via VLM Run Gateway (OpenAI-compatible, no signup).

        Sends the PDF as a base64 data URL in a chat/completions request.
        VLM Run Gateway routes to an appropriate vision-language model that
        can parse PDFs, tables, and layouts.

        File size is capped at VLM_RUN_MAX_FILE_SIZE by the caller to avoid
        a ~1.33x base64 RAM spike on 3GB devices.
        """
        client = await self._get_client()

        with open(file_path, "rb") as f:
            pdf_b64 = base64.b64encode(f.read()).decode("utf-8")

        lang_hint = f" (language: {language})" if language else ""

        resp = await client.post(
            f"{VLM_RUN_BASE_URL}/chat/completions",
            json={
                "model": VLM_RUN_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Extract all text from this PDF document. "
                                    "Preserve tables, headings, and formatting. "
                                    "Return the full text as Markdown." + lang_hint
                                ),
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:application/pdf;base64,{pdf_b64}"
                                },
                            },
                        ],
                    }
                ],
                "max_tokens": 4000,
                "temperature": 0.0,
            },
        )

        if resp.status_code != 200:
            raise Exception(
                f"VLM Run API returned {resp.status_code}: {resp.text[:200]}"
            )

        data = resp.json()
        text = data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""

        return CloudParseResult(
            text=text,
            pages_processed=page_count,
            pages_total=page_count,
        )

    async def _extract_mineru(
        self,
        file_path: str,
        page_count: int,
        language: Optional[str],
    ) -> CloudParseResult:
        """Extract via MinerU HTTP API (no API key).

        MinerU converts PDFs to Markdown with tables and formulas preserved.
        Endpoint pattern: POST /api/v1/parse with multipart file upload.
        Files are streamed via httpx `files=` — no base64 RAM spike.
        """
        client = await self._get_client()

        with open(file_path, "rb") as f:
            files = {"file": (os.path.basename(file_path), f, "application/pdf")}
            data = {"language": language or "en", "return_format": "markdown"}

            resp = await client.post(
                "https://mineru.net/api/v1/parse",
                files=files,
                data=data,
            )

        if resp.status_code != 200:
            raise Exception(
                f"MinerU API returned {resp.status_code}: {resp.text[:200]}"
            )

        result_data = resp.json()
        text = result_data.get("markdown", "") or result_data.get("text", "") or ""

        return CloudParseResult(
            text=text,
            pages_processed=page_count,
            pages_total=page_count,
        )

    async def _extract_hardparse(
        self,
        file_path: str,
        page_count: int,
        language: Optional[str],
    ) -> CloudParseResult:
        """Extract via hardparse HTTP API (100 req/day per IP).

        hardparse converts PDFs and images to clean Markdown with tables
        and LaTeX. Endpoint: POST /api/v1/parse with multipart upload.
        Files are streamed via httpx `files=` — no base64 RAM spike.
        """
        client = await self._get_client()

        with open(file_path, "rb") as f:
            files = {"file": (os.path.basename(file_path), f, "application/pdf")}
            data = {"language": language or "en", "format": "markdown"}

            resp = await client.post(
                "https://hardparse.com/api/v1/parse",
                files=files,
                data=data,
            )

        if resp.status_code != 200:
            raise Exception(
                f"hardparse API returned {resp.status_code}: {resp.text[:200]}"
            )

        result_data = resp.json()
        text = result_data.get("markdown", "") or result_data.get("text", "") or ""

        return CloudParseResult(
            text=text,
            pages_processed=page_count,
            pages_total=page_count,
        )


def cloud_result_to_extract_dict(
    state: Dict[str, Any],
    cmd_id: Optional[str],
    errors: List[str],
    warnings: List[str],
    timed_out_pages: List[int],
    result: CloudParseResult,
    content_type: str,
    content_state: Dict[str, Any],
) -> Dict[str, Any]:
    """Convert a CloudParseResult to the extract_stage return dict shape.

    Mirrors _ocr_result_to_extract_dict so cloud results flow through the same
    downstream indexing path as local pdftotext/tesseract results.
    """
    from open_notebook.graphs.source import _ExtractionOutput

    extraction = _ExtractionOutput(
        content=result.text,
        title="",
        extraction_method=f"cloud:{result.provider or 'unknown'}",
        raw_char_count=len(result.text),
    )

    all_warnings = list(warnings) + list(result.warnings)

    return {
        "extraction": extraction,
        "normalized_text": result.text,
        "errors": list(errors),
        "warnings": all_warnings,
        "timed_out_pages": list(timed_out_pages),
        "stage": "extract",
    }
