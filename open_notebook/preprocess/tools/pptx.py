"""python-pptx based PPTX extraction for Phase 1.

Extracts text from PPTX slides using python-pptx, preserving slide structure.
Images within slides are noted in warnings but not OCR'd here (image OCR is
handled by the standalone image extractor).

Returns an ExtractResult dict compatible with extract_stage:
    {
        "text": str,                    # concatenated slide text
        "pages_processed": int,         # number of slides with text
        "pages_total": int,             # total slides
        "timed_out_pages": List[int],   # always []
        "extraction_method": str,       # "python-pptx"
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
    from pptx import Presentation
except Exception:  # pragma: no cover - python-pptx may not be installed
    Presentation = None  # type: ignore[assignment]


@dataclass
class ExtractResult:
    """Result of PPTX extraction."""

    text: str = ""
    pages_processed: int = 0
    pages_total: int = 0
    timed_out_pages: List[int] = field(default_factory=list)
    extraction_method: str = "python-pptx"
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


async def extract_pptx(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract text from a PPTX file using python-pptx.

    Args:
        command_id: The command id for progress reporting.
        file_path: Path to the PPTX file.
        page_count: Ignored (computed from the presentation).
        language: Optional language hint (not used).

    Returns:
        ExtractResult dict.
    """
    if not file_path or not os.path.isfile(file_path):
        return ExtractResult().to_dict()

    if Presentation is None:
        return ExtractResult(
            text="",
            warnings=[
                "python-pptx not installed — cannot extract PPTX content",
            ],
        ).to_dict()

    try:
        prs = Presentation(file_path)
        text_parts: List[str] = []
        slides_with_text = 0
        total_slides = len(prs.slides)
        images_noted = 0

        for i, slide in enumerate(prs.slides, start=1):
            slide_text_parts: List[str] = [f"Slide {i}:"]
            has_text = False

            for shape in slide.shapes:
                if shape.has_text_frame:
                    text = shape.text_frame.text.strip()
                    if text:
                        slide_text_parts.append(text)
                        has_text = True
                if shape.shape_type == 13:  # PICTURE
                    images_noted += 1

            if has_text:
                text_parts.append("\n".join(slide_text_parts))
                slides_with_text += 1
            elif images_noted > 0:
                # Slide has images but no text — note it
                text_parts.append(f"Slide {i}: [image content, no extractable text]")

        result = ExtractResult()
        result.text = "\n\n".join(text_parts)
        result.pages_processed = slides_with_text
        result.pages_total = total_slides
        result.raw_char_count = len(result.text)

        if images_noted > 0:
            result.warnings.append(
                f"{images_noted} image(s) found in PPTX — use image OCR for image content"
            )

        if slides_with_text == 0:
            result.warnings.append("PPTX contained no extractable text on any slide")

        if command_id:
            from open_notebook.utils.job_control import report_progress_record

            await report_progress_record(
                command_id,
                progress=90,
                stage="extract",
            )

        logger.info(
            f"PPTX extraction complete: {slides_with_text}/{total_slides} slides, "
            f"{result.raw_char_count} chars"
        )
        return result.to_dict()

    except Exception as exc:  # noqa: BLE001
        logger.warning(f"PPTX extraction failed for {file_path}: {exc}")
        return ExtractResult(
            text="",
            warnings=[f"PPTX extraction failed: {exc}"],
        ).to_dict()
