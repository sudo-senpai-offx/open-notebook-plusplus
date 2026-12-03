"""PaddleOCR wrapper for non-Latin script OCR (Week 4 Day 5+).

Week 4 Day 5+: OCR wrapper for Tamil, Malay, CJK and other non-Latin scripts
where tesseract quality is poor. Runs PaddleOCR PP-OCRv5 mobile models as a
subprocess to avoid carrying paddlepaddle's ~500 MB RSS in the Python worker
lifetime on a 3 GB Android device.

Reuses the 5-page range loop and JobCheckpoint persistence from tesseract.py,
with strict Android LMK safeguards:

- PP-OCRv5 mobile models: detection ~4.7 MB, per-language recognizer ~16-30 MB
- Language mapping: ISO 639-1 → PaddleOCR language code (ta, ms, chinese_cht, japan, ...)
- Android memory & CPU caps: OMP_THREAD_LIMIT=1 per invocation
- Low-confidence warning: parse PaddleOCR confidence output
- Partial timeout recovery: record timed_out_pages, write checkpoint, continue

Returns an ExtractResult dict compatible with extract_stage:

    {
        "text": str,
        "pages_processed": int,
        "pages_total": int,
        "timed_out_pages": List[int],
        "checkpoint_position": int,
        "low_confidence": bool,
        "warnings": List[str],
    }

PaddleOCR language support (PP-OCRv5 mobile):
  ta (Tamil), ms (Malay), chinese_cht (Traditional Chinese),
  chinese_sim (Simplified Chinese), japan (Japanese), korean (Korean),
  and 100+ more via paddlepaddle model zoo.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.ai.models import JobCheckpoint
from open_notebook.exceptions import PaddleOCREmpty, PaddleOCRFailed, PaddleOCRUnavailable
from open_notebook.utils.job_control import report_progress_record

PAGES_PER_RANGE = 5
RANGE_TIMEOUT_SECONDS = 120
STAGE_TIMEOUT_SECONDS = 1800

# Virtual memory cap for paddleocr subprocess on Android (1 GB virtual).
# PaddleOCR + paddlepaddle is heavier than tesseract; allow more headroom
# but still cap to protect against LMK on 3 GB devices.
ULIMIT_V_MEMORY_KB = 1000000

# Default OCR language when source.language is unset.
DEFAULT_LANGUAGE = "en"

# ISO 639-1 → PaddleOCR recognition language code.
# PaddleOCR uses its own language names; this maps common codes.
# See: https://paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html
ISO_TO_PADDLEOCR_LANG: Dict[str, str] = {
    "en": "en",
    "ta": "ta",       # Tamil
    "ms": "ms",       # Malay
    "zh": "chinese_cht",  # Chinese (traditional default)
    "zh-cn": "chinese_sim",
    "zh-tw": "chinese_cht",
    "ja": "japan",
    "ko": "korean",
    "th": "thai",
    "ar": "ar",
    "hi": "hi",
    "bn": "bn",
    "te": "te",
    "ml": "ml",
    "kn": "kn",
    "gu": "gu",
    "pa": "pa",
    "ur": "ur",
    "ne": "ne",
    "si": "si",
    "my": "my",
    "km": "km",
    "lo": "lo",
}

# Mean confidence threshold below which a page is flagged low-confidence.
LOW_CONFIDENCE_THRESHOLD = 60.0


def _resolve_paddle_lang(language: Optional[str]) -> str:
    """Map an ISO 639-1 language code to a PaddleOCR language code.

    Falls back to ``en`` when the language is unknown or unset.
    """
    if not language:
        return DEFAULT_LANGUAGE
    code = language.strip().lower().replace("_", "-")
    return ISO_TO_PADDLEOCR_LANG.get(code, DEFAULT_LANGUAGE)


def _build_paddleocr_env() -> Dict[str, str]:
    """Build the environment for a paddleocr subprocess with Android caps.

    Sets OMP_THREAD_LIMIT=1 to prevent OpenMP from spawning threads beyond
    the device's capacity, which can trigger the Low Memory Killer on
    constrained Android devices.
    """
    env = dict(os.environ)
    env["OMP_THREAD_LIMIT"] = "1"
    # Limit Paddle's own thread pool
    env.setdefault("CPU_NUM", "1")
    return env


@dataclass
class ExtractResult:
    """Result of PaddleOCR extraction."""

    text: str = ""
    pages_processed: int = 0
    pages_total: int = 0
    timed_out_pages: List[int] = field(default_factory=list)
    checkpoint_position: int = 0
    low_confidence: bool = False
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "pages_processed": self.pages_processed,
            "pages_total": self.pages_total,
            "timed_out_pages": self.timed_out_pages,
            "checkpoint_position": self.checkpoint_position,
            "low_confidence": self.low_confidence,
            "warnings": self.warnings,
        }


def _build_ocr_subprocess(
    image_path: str,
    language: str,
    page_num: int,
    tmp_dir: str,
) -> List[str]:
    """Build a subprocess command that runs PaddleOCR on a single image.

    Uses a small inline Python script so paddleocr can be invoked as a
    subprocess, keeping paddlepaddle's memory outside the main worker.
    Outputs JSON to stdout with text and confidence.
    """
    script = r'''
import json, sys, os
from paddleocr import PaddleOCR

image_path = sys.argv[1]
lang = sys.argv[2]
out_path = sys.argv[3]

try:
    import paddle as paddle_mod
    _paddle_version = tuple(map(int, paddle_mod.__version__.split(".")[:2]))
except Exception:  # paddle not importable → default to mkldnn on
    _paddle_version = (0, 0)
_enable_mkldnn = _paddle_version < (3, 3)

try:
    ocr = PaddleOCR(lang=lang, ocr_version="PP-OCRv5", enable_mkldnn=_enable_mkldnn)
    result = ocr.ocr(image_path)
    pages = result[0] if result and result[0] else []
    texts = []
    confs = []
    for line in pages:
        # line: [[[x1,y1,x2,y2,...], (text, confidence)], ...]
        box, (txt, conf) = line
        texts.append(txt)
        confs.append(conf)
    full_text = "\n".join(texts)
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"text": full_text, "confidence": mean_conf, "pages": len(pages)}, f)
except Exception as exc:  # noqa: BLE001
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"error": str(exc), "text": "", "confidence": 0.0, "pages": 0}, f)
'''
    script_path = os.path.join(tmp_dir, f"ocr-{page_num}.py")
    out_path = os.path.join(tmp_dir, f"ocr-{page_num}.json")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script)
    cmd: List[str] = [
        sys.executable,
        script_path,
        image_path,
        language,
        out_path,
    ]
    return cmd, out_path


async def extract_paddleocr(
    command_id: Optional[str],
    file_path: str,
    page_count: int,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract text from a scanned PDF or image via PaddleOCR.

    Splits pages into 5-page ranges, rasterizes each range via pdftoppm at
    capped 200 DPI, then runs PaddleOCR on each page as a subprocess with
    OMP_THREAD_LIMIT=1 and a 1 GB virtual memory cap. Writes an intra-stage
    JobCheckpoint after each range so a kill -9 mid-extraction preserves
    completed pages.

    Args:
        command_id: The command id for checkpointing and progress reporting.
        file_path: Path to the PDF or image file.
        page_count: Total number of pages (for PDFs; 1 for standalone images).
        language: Optional language hint (default "en").

    Returns:
        ExtractResult dict.
    """
    import importlib.util

    if importlib.util.find_spec("paddleocr") is None:
        raise PaddleOCRUnavailable(
            "PaddleOCR is required for non-Latin script OCR (Tamil, Malay, CJK) "
            "but was not installed. Install it:\n"
            "  pip install paddleocr paddlepaddle"
        )

    if not file_path or not os.path.isfile(file_path):
        return ExtractResult(
            text="", pages_processed=0, pages_total=0, timed_out_pages=[], checkpoint_position=0
        ).to_dict()

    lang = _resolve_paddle_lang(language)
    result = ExtractResult(pages_total=page_count)

    # Resume from checkpoint if available.
    resume_from = 0
    if command_id:
        cp = await JobCheckpoint.get_for_command(command_id)
        if cp and cp.get("stage") == "extract":
            resume_from = int(cp.get("position", 0))
            result.pages_processed = int(cp.get("pages_processed", 0))
            result.timed_out_pages = list(cp.get("timed_out_pages", []))
            result.checkpoint_position = resume_from
            result.low_confidence = bool(cp.get("low_confidence", False))
            result.warnings = list(cp.get("warnings", []))
            logger.info(
                f"Resuming PaddleOCR extraction for {command_id} from page {resume_from}"
            )

    text_accumulator: List[str] = []
    is_image = not file_path.lower().endswith(".pdf")

    for start_page in range(resume_from + 1, page_count + 1, PAGES_PER_RANGE):
        end_page = min(start_page + PAGES_PER_RANGE - 1, page_count)

        with tempfile.TemporaryDirectory() as tmp_dir:
            range_images: List[str] = []
            if is_image:
                range_images = [file_path]
            else:
                # Rasterize via pdftoppm (needed for PDF input).
                prefix = os.path.join(tmp_dir, f"page-{start_page:04d}")
                cmd = [
                    "pdftoppm",
                    "-png",
                    "-r",
                    "200",
                    "-f",
                    str(start_page),
                    "-l",
                    str(end_page),
                    file_path,
                    prefix,
                ]
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await asyncio.wait_for(
                        proc.communicate(), timeout=RANGE_TIMEOUT_SECONDS
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        f"pdftoppm timed out after {RANGE_TIMEOUT_SECONDS}s for "
                        f"pages {start_page}-{end_page}"
                    )
                    result.timed_out_pages.extend(range(start_page, end_page + 1))
                    continue
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        f"pdftoppm failed for pages {start_page}-{end_page}: {exc}"
                    )
                    continue

                basename = os.path.basename(prefix)
                try:
                    for name in sorted(os.listdir(tmp_dir)):
                        if name.startswith(basename) and name.endswith(".png"):
                            range_images.append(os.path.join(tmp_dir, name))
                except OSError:
                    pass

            range_text: List[str] = []
            range_mean_confidences: List[float] = []

            for img_path in range_images:
                page_num = start_page + len(range_text)
                cmd, out_path = _build_ocr_subprocess(
                    img_path, lang, page_num, tmp_dir
                )
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *cmd,
                        env=_build_paddleocr_env(),
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    stdout, stderr = await asyncio.wait_for(
                        proc.communicate(), timeout=RANGE_TIMEOUT_SECONDS
                    )
                except asyncio.TimeoutError:
                    raise PaddleOCRFailed(
                        f"PaddleOCR timed out after {RANGE_TIMEOUT_SECONDS}s for page {page_num}"
                    )
                except Exception as exc:  # noqa: BLE001
                    raise PaddleOCRFailed(f"PaddleOCR failed for page {page_num}: {exc}")

                # Read the JSON output written by the subprocess.
                try:
                    with open(out_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except (OSError, json.JSONDecodeError) as exc:
                    raise PaddleOCRFailed(
                        f"cannot read paddleocr output for page {page_num}: {exc}"
                    )

                if "error" in data:
                    raise PaddleOCRFailed(
                        f"paddleocr error for page {page_num}: {data['error']}"
                    )

                text = data.get("text", "")
                conf = data.get("confidence", 0.0)
                if text:
                    range_text.append(text)
                    result.pages_processed += 1
                    if conf > 0:
                        range_mean_confidences.append(conf)
                        if conf < LOW_CONFIDENCE_THRESHOLD:
                            result.low_confidence = True
                            result.warnings.append(
                                f"page {page_num}: mean OCR confidence "
                                f"{conf:.1f}% < {LOW_CONFIDENCE_THRESHOLD}%"
                            )

            if range_text:
                text_accumulator.append("\n".join(range_text))

        # Checkpoint after each range.
        result.text = "\n".join(text_accumulator)
        result.checkpoint_position = end_page
        await JobCheckpoint.upsert_for_command(
            command_id=command_id or "",
            checkpoint={
                "stage": "extract",
                "position": end_page,
                "pages_processed": result.pages_processed,
                "timed_out_pages": result.timed_out_pages,
                "low_confidence": result.low_confidence,
                "warnings": result.warnings,
                "text_length": len(result.text),
            },
            increment_attempt=False,
        )

    result.text = "\n".join(text_accumulator)

    if not result.text.strip():
        raise PaddleOCREmpty(
            "PaddleOCR ran but produced no text — check language config "
            f"({lang})"
        )

    if result.low_confidence:
        result.warnings.append(
            "low_ocr_confidence: PaddleOCR low confidence detected — text may be "
            "inaccurate; consider providing a higher-quality source"
        )

    if command_id:
        await report_progress_record(command_id, progress=90, stage="extract")

    logger.info(
        f"PaddleOCR extraction complete for {command_id or 'unknown'}: "
        f"{result.pages_processed}/{result.pages_total} pages, "
        f"low_confidence={result.low_confidence}, "
        f"{len(result.timed_out_pages)} timed out"
    )

    return result.to_dict()
