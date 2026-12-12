"""PyMuPDF-based native PDF text extraction for Phase 1.

Uses PyMuPDF (fitz) as the primary text-layer extractor for native PDFs.
Falls back to pdfplumber for table extraction when PyMuPDF's table detection
is insufficient.

Returns an ExtractResult dict compatible with extract_stage:
    {
        "text": str,                    # concatenated page text
        "pages_processed": int,         # pages successfully extracted
        "pages_total": int,             # total pages attempted
        "timed_out_pages": List[int],   # page numbers that timed out (always [])
        "extraction_method": str,       # "pymupdf" or "pdfplumber"
        "raw_char_count": int,          # total characters extracted
        "warnings": List[str],          # human-readable warnings
    }
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover - PyMuPDF may not be installed
    fitz = None  # type: ignore[assignment]

try:
    import pdfplumber
except Exception:  # pragma: no cover - pdfplumber may not be installed
    pdfplumber = None  # type: ignore[assignment]

try:
    import pytesseract
    from PIL import Image
    import io
except Exception:  # pragma: no cover - pytesseract/PIL may not be installed
    pytesseract = None  # type: ignore[assignment]
    Image = None  # type: ignore[assignment]
    io = None  # type: ignore[assignment]


@dataclass
class ExtractResult:
    """Result of native PDF text extraction."""

    text: str = ""
    pages_processed: int = 0
    pages_total: int = 0
    timed_out_pages: List[int] = field(default_factory=list)
    extraction_method: str = "pymupdf"
    raw_char_count: int = 0
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "pages_processed": self.pages_processed,
            "pages_total": self.pages_total,
            "timed_out_pages": self.timed_out_pages,
            "extraction_method": self.extraction_method,
            "raw_char_count": self.raw_char_count,
            "warnings": self.warnings,
        }


async def extract_pdf_native(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract text from a native PDF using PyMuPDF.

    PyMuPDF is the primary extractor (fast, high accuracy, best reading order).
    If PyMuPDF is unavailable, falls back to pdfplumber (good tables, poor
    reading order — used only as fallback).

    Args:
        command_id: The command id for progress reporting.
        file_path: Path to the PDF file.
        page_count: Total number of pages in the PDF.
        language: Optional language hint (not used by PyMuPDF, kept for API
            compatibility with other extractors).

    Returns:
        ExtractResult dict.
    """
    if not file_path or not os.path.isfile(file_path):
        return ExtractResult().to_dict()

    result = ExtractResult(pages_total=page_count)

    # Try PyMuPDF first (primary)
    if fitz is not None:
        try:
            text_parts: List[str] = []
            doc = fitz.open(file_path)
            for page_num in range(page_count):
                page = doc[page_num]
                text_parts.append(page.get_text())
            doc.close()

            result.text = "\n".join(text_parts)
            result.pages_processed = page_count
            result.extraction_method = "pymupdf"
            result.raw_char_count = len(result.text)

            # If no text extracted from PyMuPDF, try OCR (scanned PDF)
            if not result.text.strip() and pytesseract is not None:
                doc_ocr = fitz.open(file_path)
                ocr_text_parts = []
                for page_num in range(page_count):
                    page_ocr = doc_ocr[page_num]
                    pix = page_ocr.get_pixmap()
                    img = Image.open(io.BytesIO(pix.tobytes("png")))
                    text = pytesseract.image_to_string(img)
                    ocr_text_parts.append(text)
                doc_ocr.close()

                result.text = "\n".join(ocr_text_parts)
                result.extraction_method = "tesseract"
                result.raw_char_count = len(result.text)

                if result.raw_char_count > 0:
                    result.warnings.append("Scanned PDF - text extracted via OCR")
                else:
                    result.warnings.append("Scanned PDF - no text found via OCR")

            if command_id:
                from open_notebook.utils.job_control import report_progress_record

                await report_progress_record(
                    command_id,
                    progress=90,
                    stage="extract",
                )

            logger.info(
                f"PyMuPDF extraction complete: {page_count} pages, "
                f"{result.raw_char_count} chars"
            )
            return result.to_dict()
        except Exception as exc:  # noqa: BLE001 - fall back to pdfplumber
            logger.warning(
                f"PyMuPDF extraction failed for {file_path}: {exc}, "
                f"falling back to pdfplumber"
            )
            result.warnings.append(
                f"PyMuPDF failed ({exc}), using pdfplumber fallback"
            )

    # Fallback to pdfplumber
    if pdfplumber is not None:
        try:
            text_parts: List[str] = []
            with pdfplumber.open(file_path) as pdf:
                for page in pdf.pages:
                    text_parts.append(page.extract_text() or "")

            result.text = "\n".join(text_parts)
            result.pages_processed = page_count
            result.extraction_method = "pdfplumber"
            result.raw_char_count = len(result.text)

            if command_id:
                from open_notebook.utils.job_control import report_progress_record

                await report_progress_record(
                    command_id,
                    progress=90,
                    stage="extract",
                )

            logger.info(
                f"pdfplumber extraction complete: {page_count} pages, "
                f"{result.raw_char_count} chars"
            )
            return result.to_dict()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                f"pdfplumber extraction also failed for {file_path}: {exc}"
            )
            result.warnings.append(
                f"pdfplumber also failed ({exc})"
            )

    # Both extractors failed
    result.warnings.append(
        "No PDF text extractor available (PyMuPDF/pdfplumber not installed)"
    )
    return result.to_dict()
