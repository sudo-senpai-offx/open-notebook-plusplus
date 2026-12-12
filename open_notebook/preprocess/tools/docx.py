"""python-docx based DOCX extraction for Phase 1.

Extracts text and tables from DOCX files using python-docx, preserving
document structure (paragraphs, headings, tables).

Returns an ExtractResult dict compatible with extract_stage:
    {
        "text": str,                    # concatenated document text
        "pages_processed": int,         # always 1 (DOCX has no pages)
        "pages_total": int,             # always 1
        "timed_out_pages": List[int],   # always []
        "extraction_method": str,       # "python-docx"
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
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
except Exception:  # pragma: no cover - python-docx may not be installed
    Document = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Paragraph = None  # type: ignore[assignment]


@dataclass
class ExtractResult:
    """Result of DOCX extraction."""

    text: str = ""
    pages_processed: int = 1
    pages_total: int = 1
    timed_out_pages: List[int] = field(default_factory=list)
    extraction_method: str = "python-docx"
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


async def extract_docx(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract text and tables from a DOCX file using python-docx.

    Args:
        command_id: The command id for progress reporting.
        file_path: Path to the DOCX file.
        page_count: Ignored (DOCX has no pages).
        language: Optional language hint (not used).

    Returns:
        ExtractResult dict.
    """
    if not file_path or not os.path.isfile(file_path):
        return ExtractResult().to_dict()

    if Document is None:
        return ExtractResult(
            text="",
            warnings=[
                "python-docx not installed — cannot extract DOCX content",
            ],
        ).to_dict()

    try:
        doc = Document(file_path)
        text_parts: List[str] = []
        elements_found = 0

        for element in doc.element.body:
            tag = element.tag.split("}")[-1] if "}" in element.tag else element.tag

            if tag == "p":
                para = Paragraph(element, doc)
                if para.text.strip():
                    text_parts.append(para.text)
                    elements_found += 1
            elif tag == "tbl":
                table = Table(element, doc)
                # Convert table to Markdown
                rows = []
                for row in table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    rows.append(" | ".join(cells))
                if rows:
                    # Add header separator
                    header = rows[0]
                    separator = " | ".join(["---"] * len(rows[0].split(" | ")))
                    text_parts.append("\n" + header + "\n" + separator + "\n")
                    text_parts.extend(rows[1:])
                    elements_found += 1

        result = ExtractResult()
        result.text = "\n".join(text_parts)
        result.raw_char_count = len(result.text)

        if elements_found == 0:
            result.warnings.append("DOCX contained no extractable paragraphs or tables")

        if command_id:
            from open_notebook.utils.job_control import report_progress_record

            await report_progress_record(
                command_id,
                progress=90,
                stage="extract",
            )

        logger.info(
            f"DOCX extraction complete: {elements_found} elements, "
            f"{result.raw_char_count} chars"
        )
        return result.to_dict()

    except Exception as exc:  # noqa: BLE001
        logger.warning(f"DOCX extraction failed for {file_path}: {exc}")
        return ExtractResult(
            text="",
            warnings=[f"DOCX extraction failed: {exc}"],
        ).to_dict()
