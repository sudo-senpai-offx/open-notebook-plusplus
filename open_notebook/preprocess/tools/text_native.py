"""Native text extraction for Phase 1.

Reads plain text files (.md, .py, .txt, .text, .log, .html, etc.) directly
from disk without any transformation. Used as the primary extractor for
text/md/code source types where no parsing or OCR is needed.

Returns an ExtractResult dict compatible with extract_stage:
    {
        "text": str,                    # file contents
        "pages_processed": int,         # always 1
        "pages_total": int,             # always 1
        "timed_out_pages": List[int],   # always []
        "extraction_method": str,       # "native"
        "raw_char_count": int,          # total characters extracted
        "warnings": List[str],          # always []
    }
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from loguru import logger


@dataclass
class ExtractResult:
    """Result of native text extraction."""

    text: str = ""
    pages_processed: int = 1
    pages_total: int = 1
    timed_out_pages: List[int] = field(default_factory=list)
    extraction_method: str = "native"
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


async def extract_text_native(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Read a text file natively from disk.

    Args:
        command_id: The command id for progress reporting.
        file_path: Path to the text file.
        page_count: Ignored (text files have no pages).
        language: Optional language hint (not used).

    Returns:
        ExtractResult dict.
    """
    if not file_path or not os.path.isfile(file_path):
        return ExtractResult(
            text="",
            warnings=["File not found: " + str(file_path)],
        ).to_dict()

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()

        result = ExtractResult()
        result.text = text
        result.raw_char_count = len(text)

        if command_id:
            from open_notebook.utils.job_control import report_progress_record

            await report_progress_record(
                command_id,
                progress=90,
                stage="extract",
            )

        logger.info(
            f"Native text extraction complete: {result.raw_char_count} chars"
        )
        return result.to_dict()

    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Native text extraction failed for {file_path}: {exc}")
        return ExtractResult(
            text="",
            warnings=[f"Native text extraction failed: {exc}"],
        ).to_dict()
