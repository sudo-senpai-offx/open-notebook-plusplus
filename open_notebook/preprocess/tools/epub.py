"""ebooklib based EPUB extraction for Phase 1.

Extracts text from EPUB files using ebooklib, preserving chapter structure.

Returns an ExtractResult dict compatible with extract_stage:
    {
        "text": str,                    # concatenated chapter text
        "pages_processed": int,         # number of chapters extracted
        "pages_total": int,             # total chapters
        "timed_out_pages": List[int],   # always []
        "extraction_method": str,       # "ebooklib"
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
    from ebooklib import ITEM_DOCUMENT, epub
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover - ebooklib/bs4 may not be installed
    epub = None  # type: ignore[assignment]
    ITEM_DOCUMENT = None  # type: ignore[assignment]
    BeautifulSoup = None  # type: ignore[assignment]


@dataclass
class ExtractResult:
    """Result of EPUB extraction."""

    text: str = ""
    pages_processed: int = 0
    pages_total: int = 0
    timed_out_pages: List[int] = field(default_factory=list)
    extraction_method: str = "ebooklib"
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


async def extract_epub(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract text from an EPUB file using ebooklib.

    Args:
        command_id: The command id for progress reporting.
        file_path: Path to the EPUB file.
        page_count: Ignored (computed from the EPUB).
        language: Optional language hint (not used).

    Returns:
        ExtractResult dict.
    """
    if not file_path or not os.path.isfile(file_path):
        return ExtractResult().to_dict()

    if epub is None or BeautifulSoup is None:
        return ExtractResult(
            text="",
            warnings=[
                "ebooklib/beautifulsoup4 not installed — cannot extract EPUB content",
            ],
        ).to_dict()

    try:
        book = epub.read_epub(file_path)
        text_parts: List[str] = []
        chapters_found = 0

        for item in book.get_items_of_type(ITEM_DOCUMENT):
            content = item.get_content()
            soup = BeautifulSoup(content, "html.parser")
            # Get text, preserving some structure
            text = soup.get_text(separator="\n", strip=True)
            if text.strip():
                # Use the item's title or filename as chapter heading
                title = item.get_name()
                text_parts.append(f"### {title}\n{text}")
                chapters_found += 1

        result = ExtractResult()
        result.text = "\n\n".join(text_parts)
        result.pages_processed = chapters_found
        result.pages_total = chapters_found
        result.raw_char_count = len(result.text)

        if chapters_found == 0:
            result.warnings.append("EPUB contained no extractable document content")

        if command_id:
            from open_notebook.utils.job_control import report_progress_record

            await report_progress_record(
                command_id,
                progress=90,
                stage="extract",
            )

        logger.info(
            f"EPUB extraction complete: {chapters_found} chapters, "
            f"{result.raw_char_count} chars"
        )
        return result.to_dict()

    except Exception as exc:  # noqa: BLE001
        logger.warning(f"EPUB extraction failed for {file_path}: {exc}")
        return ExtractResult(
            text="",
            warnings=[f"EPUB extraction failed: {exc}"],
        ).to_dict()
