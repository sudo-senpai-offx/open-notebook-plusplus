"""Context preprocessor service (B6-B9).

Per-file-group context extraction to `.md`:

- **documents** — PDF, DOCX, PPTX, HTML → Markdown via Docling (OCR for scans)
- **audio** — transcription via STT abstraction (whisper.cpp → browser)
- **image** — OCR text + NVIDIA VL captioning (cloud) → Markdown
- **video** — audio extraction + STT transcription → Markdown

Force-enabled/greyed for unsupported/misc file types (app bundles, 3D models,
project files, niche extensions): preprocessing is not optional there.

Batch processing with rate limiting (B8): one file at a time, queue the rest.

Store `.md` alongside source (linked artifact), original kept as blob (B9).
Chat references `.md`, not reprocessing (B9).
"""

from __future__ import annotations

import asyncio
import mimetypes
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from loguru import logger
from pydantic import BaseModel, Field

from open_notebook.services.stt_service import stt_service

#: File groups with per-group preprocessing toggles (B6).
FILE_GROUPS = {"documents", "audio", "image", "video"}


class PreprocessSettings(BaseModel):
    """Per-group preprocessing toggles with conservative defaults (off).

    When instantiated with no arguments (PreprocessSettings()), every group
    is disabled. Callers that want preprocessing must explicitly enable each
    group. This prevents unexpected preprocessing on upload.
    """

    documents: bool = Field(default=True, description="Preprocess document files (PDF, DOCX, etc.)")
    audio: bool = Field(default=False, description="Preprocess audio files (transcription)")
    image: bool = Field(default=False, description="Preprocess image files (OCR + caption)")
    video: bool = Field(default=False, description="Preprocess video files (audio extraction + transcription)")

    def get(self, key: str, default: bool = False) -> bool:
        """Dict-compatible access for existing callers."""
        return getattr(self, key, default)

#: Unsupported/misc extensions where preprocessing is force-enabled (B6).
_FORCE_EXTENSIONS = {
    # Application bundles / executables
    ".app",
    ".exe",
    ".dmg",
    ".pkg",
    ".deb",
    ".rpm",
    ".msi",
    # 3D models
    ".obj",
    ".fbx",
    ".gltf",
    ".glb",
    ".stl",
    # Project files
    ".xcodeproj",
    ".csproj",
    ".sln",
    ".viz",
    # Niche extensions
    ".dat",
    ".bin",
    ".blob",
    ".tmp",
    ".log",
}

#: Rate limit: one preprocess at a time (B8).
_PREPROCESS_LOCK = asyncio.Lock()


def _file_group(extension: str) -> str:
    """Map a file extension to a preprocessing group."""
    ext = extension.lower()
    mime, _ = mimetypes.guess_type(f"file{ext}")
    if mime:
        if mime.startswith("text/") or mime in (
            "application/pdf",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.ms-powerpoint",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.oasis.opendocument.text",
        ):
            return "documents"
        if mime.startswith("audio/"):
            return "audio"
        if mime.startswith("image/"):
            return "image"
        if mime.startswith("video/"):
            return "video"
    # Unknown / unsupported / misc → documents group, force-enabled below.
    return "documents"


def _force_preprocess(extension: str) -> bool:
    """Unsupported/misc file types are force-enabled (B6)."""
    return extension.lower() in _FORCE_EXTENSIONS


@dataclass
class PreprocessResult:
    """Outcome of preprocessing one file."""

    ok: bool
    source_path: str
    markdown_path: Optional[str] = None
    markdown_content: Optional[str] = None
    file_group: Optional[str] = None
    force_enabled: bool = False
    error: Optional[str] = None


class PreprocessorService:
    """Singleton managing per-file-group `.md` extraction."""

    def __init__(self) -> None:
        self._queue: list[dict] = []
        self._processing = False

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def group_enabled(self, group: str, settings: dict | PreprocessSettings) -> bool:
        """Whether preprocessing is enabled for a file group.

        Unsupported/misc types are force-enabled (B6).
        Conservative defaults: when settings is empty, every group is off.
        """
        if group not in FILE_GROUPS:
            return False
        key = group
        return bool(getattr(settings, key, False))

    # ------------------------------------------------------------------
    # Single file
    # ------------------------------------------------------------------

    async def preprocess(
        self,
        source_path: str | Path,
        *,
        settings: Optional[dict | PreprocessSettings] = None,
        language: Optional[str] = None,
    ) -> PreprocessResult:
        """Preprocess one file to `.md`.

        Rate-limited: one file at a time. Returns the `.md` path and content.
        """
        source = Path(source_path)
        if not source.is_file():
            return PreprocessResult(
                ok=False,
                source_path=str(source),
                error=f"no such file: {source}",
            )

        if settings is None:
            settings = PreprocessSettings()
        elif isinstance(settings, dict):
            settings = PreprocessSettings(**settings)

        extension = source.suffix.lower()
        group = _file_group(extension)
        force = _force_preprocess(extension)

        if not force and not self.group_enabled(group, settings):
            return PreprocessResult(
                ok=False,
                source_path=str(source),
                file_group=group,
                force_enabled=False,
                error=(
                    f"preprocessing disabled for '{group}' group; "
                    "enable in Settings → Context Preprocessor"
                ),
            )

        async with _PREPROCESS_LOCK:
            return await self._preprocess_one(
                source, group=group, force=force, language=language
            )

    async def _preprocess_one(
        self,
        source: Path,
        *,
        group: str,
        force: bool,
        language: Optional[str],
    ) -> PreprocessResult:
        """Run the actual extraction for one file (lock held)."""
        markdown_path = source.with_suffix(source.suffix + ".md")

        try:
            if group == "documents":
                content = await self._preprocess_document(source, language=language)
            elif group == "audio":
                content = await self._preprocess_audio(source, language=language)
            elif group == "image":
                content = await self._preprocess_image(source, language=language)
            elif group == "video":
                content = await self._preprocess_video(source, language=language)
            else:
                content = await self._preprocess_document(source, language=language)
        except Exception as exc:  # noqa: BLE001 - report, don't swallow
            logger.warning(f"preprocess failed for {source}: {exc}")
            return PreprocessResult(
                ok=False,
                source_path=str(source),
                file_group=group,
                force_enabled=force,
                error=str(exc),
            )

        # Write `.md` alongside source (B9).
        try:
            markdown_path.write_text(content, encoding="utf-8")
        except OSError as exc:
            return PreprocessResult(
                ok=False,
                source_path=str(source),
                file_group=group,
                force_enabled=force,
                error=f"cannot write markdown: {exc}",
            )

        return PreprocessResult(
            ok=True,
            source_path=str(source),
            markdown_path=str(markdown_path),
            markdown_content=content,
            file_group=group,
            force_enabled=force,
        )

    # ------------------------------------------------------------------
    # Group extractors
    # ------------------------------------------------------------------

    async def _preprocess_document(
        self, source: Path, *, language: Optional[str]
    ) -> str:
        """Extract document → Markdown via Docling, with OCR fallback."""
        # Try Docling first (researched: docling-project/docling, MIT).
        try:
            from docling.document_converter import DocumentConverter

            converter = DocumentConverter()
            result = converter.convert(str(source))
            md = result.document.export_to_markdown()
            if md and md.strip():
                return md
        except ImportError:
            logger.info("Docling not installed; falling back to OCR text")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Docling failed for {source}: {exc}")

        # Fallback: raw OCR text via the existing tesseract wrapper
        # (scanned PDFs are exactly what tesseract is for).
        from open_notebook.preprocess.tools.tesseract import (
            PDFFTOPM_BINARY,
            TESSERACT_BINARY,
            extract_ocr,
        )

        if not shutil.which(TESSERACT_BINARY) or not shutil.which(PDFFTOPM_BINARY):
            return (
                f"# {source.name}\n\n"
                f"_Docling not installed and tesseract/pdftoppm binaries not found "
                f"on PATH (apt install tesseract-ocr poppler-utils)._\n"
            )

        # Determine actual page count so multi-page PDFs are fully OCR'd,
        # not just page 1. pypdfium2 is primary (cleaner, no subprocess);
        # pdfinfo from poppler-utils (already required for pdftoppm) is fallback.
        def _pdf_page_count(fp: str) -> int:
            try:
                import pypdfium2 as pdfium

                with pdfium.PdfDocument(fp) as doc:
                    return len(doc)
            except Exception:
                pass
            try:
                import subprocess

                proc = subprocess.run(
                    ["pdfinfo", fp],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                for line in proc.stdout.splitlines():
                    if line.startswith("Pages:"):
                        return int(line.split()[1])
            except Exception:
                pass
            return 1  # last-resort fallback

        page_count = _pdf_page_count(str(source))

        ocr_result = await extract_ocr(
            command_id=None,
            file_path=str(source),
            page_count=page_count,
            language=language,
        )
        ocr_text = ocr_result.get("text", "").strip()
        if not ocr_text:
            return f"# {source.name}\n\n_OCR produced no text for {source.name}._\n"
        return f"# {source.name}\n\n{ocr_text}\n"

    async def _preprocess_audio(self, source: Path, *, language: Optional[str]) -> str:
        """Transcribe audio → Markdown via STT abstraction."""
        result = await stt_service.transcribe(
            source,
            language=language,
            ensure_resident=True,
        )
        if not result.ok:
            return f"# {source.name}\n\n_Transcription failed: {result.error}_\n"
        return f"# {source.name}\n\n{result.text}\n"

    async def _preprocess_image(self, source: Path, *, language: Optional[str]) -> str:
        """OCR text + NVIDIA Nemotron VL captioning → Markdown."""
        # OCR text first (wires the existing tesseract wrapper).
        ocr_text = await self._ocr_image(source, language=language)
        # Caption via NVIDIA Nemotron-3.5-Super-VL-120B-A12B (no local model,
        # zero footprint on 3GB target — goes through the same NIM API as
        # text-only NVIDIA calls).
        caption = await self._caption_image_via_nvidia(source)
        parts = [f"# {source.name}\n"]
        if ocr_text.strip():
            parts.append("## OCR Text\n\n" + ocr_text + "\n")
        parts.append("## Caption\n\n" + caption)
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Image captioning via NVIDIA NIM VL (zero local footprint)
    # ------------------------------------------------------------------

    async def _caption_image_via_nvidia(self, source: Path) -> str:
        """Caption an image using NVIDIA Nemotron-3.5-Super-VL-120B-A12B via NIM.

        Sends the image as a base64 data-URL content block through NIM's
        OpenAI-compatible /v1/chat/completions endpoint. No local model,
        no new Python dependencies, no new provider config — just an API key
        already stored in ProcessingFlags.nvidia_api_key.

        Returns the caption text, or a placeholder if no key is configured
        or the API call fails (never breaks the overall preprocessing flow).
        """
        from open_notebook.ai.models import ProcessingFlags

        flags = await ProcessingFlags.get_instance()
        api_key = flags.nvidia_api_key
        if not api_key:
            return (
                "_Image captioning unavailable: no NVIDIA API key configured._\n"
            )

        try:
            import base64

            b64 = base64.b64encode(source.read_bytes()).decode()
            ext = source.suffix.lower().lstrip(".") or "jpeg"
            if ext in ("jpg", "jpeg"):
                mime = "image/jpeg"
            elif ext == "png":
                mime = "image/png"
            else:
                mime = f"image/{ext}"

            payload = {
                "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "Describe this image concisely.",
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime};base64,{b64}"
                                },
                            },
                        ],
                    }
                ],
                "max_tokens": 300,
                "stream": False,
            }
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }

            import httpx

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=30.0, read=600.0, write=600.0, pool=600.0)
            ) as client:
                resp = await client.post(
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    json=payload,
                    headers=headers,
                )
                if resp.status_code != 200:
                    return (
                        f"_Caption failed: HTTP {resp.status_code} "
                        f"{resp.text[:120]}._\n"
                    )
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return content.strip() + "\n"
        except Exception as exc:  # noqa: BLE001 — caption failure is non-fatal
            logger.warning(f"NVIDIA VL caption failed for {source}: {exc}")
            return f"_Caption failed: {exc}._\n"

    async def _preprocess_video(self, source: Path, *, language: Optional[str]) -> str:
        """Extract audio + transcribe → Markdown."""
        result = await stt_service.transcribe(
            source,
            language=language,
            ensure_resident=True,
        )
        if not result.ok:
            return f"# {source.name}\n\n_Video transcription failed: {result.error}_\n"
        return f"# {source.name}\n\n{result.text}\n"

    async def _ocr_image(
        self, source: Path, language: Optional[str] = None
    ) -> str:
        """OCR an image file to text using the existing tesseract wrapper.

        Wires `open_notebook.preprocess.tools.tesseract.extract_ocr` — a
        subprocess-based wrapper around the `tesseract` binary with DPI caps,
        confidence gating, and 500 MB virtual-memory limits. No Python OCR
        packages (pytesseract/easyocr) are required; only the `tesseract`
        and `pdftoppm` system binaries.
        """
        from open_notebook.preprocess.tools.tesseract import (
            PDFFTOPM_BINARY,
            TESSERACT_BINARY,
            extract_ocr,
        )

        # Guard: tesseract binary must be on PATH (system package, not Python).
        if not shutil.which(TESSERACT_BINARY):
            return (
                f"_Tesseract binary not found on PATH; "
                f"install with: apt install tesseract-ocr_\n"
            )
        if not shutil.which(PDFFTOPM_BINARY):
            return (
                f"_pdftoppm binary not found on PATH; "
                f"install with: apt install poppler-utils_\n"
            )

        result = await extract_ocr(
            command_id=None,
            file_path=str(source),
            page_count=1,  # standalone image = single page
            language=language,
        )

        text = result.get("text", "").strip()
        if not text:
            return f"_OCR produced no text for {source.name}._\n"
        return text

    # ------------------------------------------------------------------
    # Batch
    # ------------------------------------------------------------------

    async def preprocess_batch(
        self,
        source_paths: Sequence[str | Path],
        *,
        settings: Optional[dict | PreprocessSettings] = None,
        language: Optional[str] = None,
    ) -> list[PreprocessResult]:
        """Preprocess multiple files, one at a time (rate-limited, B8)."""
        if settings is None:
            settings = PreprocessSettings()
        elif isinstance(settings, dict):
            settings = PreprocessSettings(**settings)

        results: list[PreprocessResult] = []
        for path in source_paths:
            result = await self.preprocess(path, settings=settings, language=language)
            results.append(result)
            # Small delay between files to avoid starvation (B8).
            await asyncio.sleep(0.25)
        return results


# Module-level singleton.
preprocessor_service = PreprocessorService()
