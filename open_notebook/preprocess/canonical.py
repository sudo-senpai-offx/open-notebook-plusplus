"""
Canonical Markdown Pipeline — Stage 4.5 of the 7-stage source pipeline.

Sits between ``normalize_stage`` (cleaned extracted text) and ``chunk_stage``
(embedding-ready chunks).  Takes the raw normalized text from any source type
(web page, PDF, document, image OCR, audio transcript, spreadsheet, scanned
image, etc.) and rewrites it as a single, clean, well-structured Markdown
document that preserves 100% of the information (context reassemblance).

The output ``canonical.md`` becomes the canonical source of truth for every
downstream consumer — flashcard generation, transformations, source chat,
insight generation, session context — so each task runs against clean,
richly-formatted Markdown instead of messy raw extraction output.

Design principles:
  * Zero information loss — the LLM is instructed to reorganize and format,
    never to summarize or compress.
  * Universal — handles text, PDF, HTML, DOCX, spreadsheets, CSVs, images,
    audio, video, and scanned documents uniformly.
  * Rich — Markdown tables, code blocks, callouts, headers, and linebreaks
    make content cleaner and more effective for display and retrieval.
  * Cheap amortized — runs once per source; all downstream tasks read from
    canonical.md instead of re-processing raw text.
  * Graceful degradation — if the LLM is unavailable, falls back to raw
    normalized text so ingestion never blocks.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime as _datetime, timezone
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.ai.provision import provision_langchain_model
from open_notebook.exceptions import ConfigurationError
from open_notebook.utils.long_document import split_for_context

# ── Constants ──────────────────────────────────────────────────────────────

CANONICAL_DEFAULT_TYPE = "transform"   # routed like a transformation task
CANONICAL_MAX_CHUNK_TOKENS = 12_000    # LLM context budget per canonical pass
CANONICAL_OVERLAP_TOKENS = 1_000       # overlap between canonical passes


# ── Prompt ─────────────────────────────────────────────────────────────────

CANONICAL_SYSTEM_PROMPT = """\
You are a content canonicalization engine. Your job is to take RAW EXTRACTED TEXT
from any source type — web page, PDF, document, image OCR, audio transcript,
spreadsheet, scanned document, CSV, etc. — and rewrite it as a single, clean,
well-structured Markdown document.

════════════════════════════════════════════════════════════════════════════════
CRITICAL REQUIREMENTS — READ FIRST
════════════════════════════════════════════════════════════════════════════════

1. ZERO INFORMATION LOSS (100% CONTEXT REASSEMBLANCE)
   Every fact, number, date, name, quote, equation, code snippet, and idea from
   the source MUST be preserved. Do NOT summarize, compress, omit, or paraphrase
   away content. Reorganize and reformat only — never delete substance.

2. CLEAN MARKDOWN
   Use proper Markdown: H1-H6 headers, bullet lists, numbered lists, tables,
   code blocks (```language), callouts (>), bold/italic emphasis, and explicit
   linebreaks. Make it readable and scannable.

3. STRUCTURE LOGICALLY
   Organize with a clear heading hierarchy. Group related content. Use tables
   for structured data (comparisons, specifications, timelines, data rows).
   Use code blocks for code, commands, or configuration.

4. MULTI-MODAL CONTENT
   If the source references images, audio, video, or scanned figures, describe
   them INLINE using Markdown image syntax (![alt](url)), audio/video markers,
   and timestamps. Do not drop media references — describe what they contain.

5. NO HALLUCINATION
   Do not invent facts, dates, names, or numbers. If something is unclear or
   garbled in the raw text, mark it as [UNCLEAR: original text follows] rather
   than guessing.

6. CHUNK-READY OUTPUT
   Structure content so it can be cleanly split into semantic chunks later.
   Keep related paragraphs together under clear headings.

7. PRESERVE SOURCE ATTRIBUTION
   Keep any source URLs, citations, page numbers, author names, and publication
   dates mentioned in the raw text.

════════════════════════════════════════════════════════════════════════════════
INPUT FORMAT
════════════════════════════════════════════════════════════════════════════════

The raw text below has been extracted from a source. It may contain:
- Messy HTML-to-text artifacts
- OCR errors and misread characters
- Transcript disfluencies (um, uh, false starts)
- Spreadsheet cell dumps
- Image alt-text placeholders
- Scanned page separators

Your output must be a single Markdown document. Begin with an H1 title (infer
from the content or use "Untitled Source"), then organize the body.

════════════════════════════════════════════════════════════════════════════════
RAW SOURCE TEXT (canonicalize this):
════════════════════════════════════════════════════════════════════════════════

{raw_text}

════════════════════════════════════════════════════════════════════════════════
END OF RAW TEXT — produce canonical Markdown below
════════════════════════════════════════════════════════════════════════════════
"""


# ── Data model ─────────────────────────────────────────────────────────────


@dataclass
class CanonicalResult:
    """Result of canonicalizing raw text into Markdown."""

    canonical_text: str
    source_hash: str
    raw_char_count: int
    canonical_char_count: int
    expansion_ratio: float  # canonical / raw (can be >1 due to enrichment)
    chunk_count: int
    model_used: Optional[str]
    llm_available: bool
    generated_at: str
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "canonical_text": self.canonical_text,
            "source_hash": self.source_hash,
            "raw_char_count": self.raw_char_count,
            "canonical_char_count": self.canonical_char_count,
            "expansion_ratio": self.expansion_ratio,
            "chunk_count": self.chunk_count,
            "model_used": self.model_used,
            "llm_available": self.llm_available,
            "generated_at": self.generated_at,
            "warnings": self.warnings,
        }


# ── Hashing ────────────────────────────────────────────────────────────────

def _content_hash(text: str) -> str:
    """SHA256 content hash for dedup and cache-aware re-canonicalization."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ── Core canonicalization ──────────────────────────────────────────────────

async def canonicalize_text(
    raw_text: str,
    source_id: Optional[str] = None,
    source_metadata: Optional[Dict[str, Any]] = None,
) -> CanonicalResult:
    """
    Canonicalize raw extracted text into clean Markdown.

    Args:
        raw_text: The normalized extracted text from stage 4 (normalize).
        source_id: Optional source ID for provenance.
        source_metadata: Optional metadata (content_type, language, etc.).

    Returns:
        CanonicalResult with canonical_text and metrics.
        If the LLM is unavailable, falls back to raw_text with llm_available=False.
    """
    if not raw_text or not raw_text.strip():
        now = _datetime.now(timezone.utc).isoformat()
        return CanonicalResult(
            canonical_text="",
            source_hash=_content_hash(raw_text or ""),
            raw_char_count=0,
            canonical_char_count=0,
            expansion_ratio=0.0,
            chunk_count=0,
            model_used=None,
            llm_available=False,
            generated_at=now,
            warnings=["empty input"],
        )

    raw_char_count = len(raw_text)
    source_hash = _content_hash(raw_text)
    warnings: List[str] = []

    # ── Try LLM canonicalization ──────────────────────────────────────
    try:
        # provision_langchain_model(content, model_id, default_type, **kwargs)
        # content is used for token-count-based model selection
        model = await provision_langchain_model(
            raw_text,
            model_id=None,
            default_type=CANONICAL_DEFAULT_TYPE,
        )
        if model is None:
            raise RuntimeError("no language model available")

        # Split into context-sized chunks if the raw text is very large
        text_chunks = split_for_context(
            raw_text,
            budget_tokens=CANONICAL_MAX_CHUNK_TOKENS,
            overlap_tokens=CANONICAL_OVERLAP_TOKENS,
        )

        canonical_parts: List[str] = []
        for i, chunk in enumerate(text_chunks):
            prompt = CANONICAL_SYSTEM_PROMPT.format(raw_text=chunk)

            try:
                # model is a LangChain BaseChatModel (async invoke)
                result = await model.ainvoke(prompt)
                canonical_part = (
                    result.content if hasattr(result, "content") else str(result)
                )
                canonical_parts.append(canonical_part.strip())
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"canonicalize: LLM call failed for part {i + 1}: {exc}"
                )
                warnings.append(f"LLM partial failure on part {i + 1}: using raw text")
                canonical_parts.append(chunk)  # fall back to raw chunk

        canonical_text = "\n\n---\n\n".join(canonical_parts)
        model_used = getattr(model, "model_id", None) or CANONICAL_DEFAULT_TYPE
        llm_available = True

    except ConfigurationError as exc:
        logger.warning(f"canonicalize: no model configured ({exc}); using raw text")
        warnings.append(f"No model configured: using raw normalized text")
        canonical_text = raw_text
        model_used = None
        llm_available = False
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"canonicalize: LLM unavailable, falling back to raw text: {exc}")
        warnings.append(f"LLM unavailable ({type(exc).__name__}): using raw normalized text")
        canonical_text = raw_text
        model_used = None
        llm_available = False

    canonical_char_count = len(canonical_text)
    expansion_ratio = (
        canonical_char_count / raw_char_count if raw_char_count > 0 else 0.0
    )

    # Count conceptual chunks (header-delimited sections)
    chunk_count = len(re.findall(r"^#{1,6}\s+", canonical_text, re.MULTILINE)) or 1

    now = _datetime.now(timezone.utc).isoformat()

    return CanonicalResult(
        canonical_text=canonical_text,
        source_hash=source_hash,
        raw_char_count=raw_char_count,
        canonical_char_count=canonical_char_count,
        expansion_ratio=expansion_ratio,
        chunk_count=chunk_count,
        model_used=model_used,
        llm_available=llm_available,
        generated_at=now,
        warnings=warnings,
    )


# ── Artifact integration ───────────────────────────────────────────────────

def canonical_artifact_entry(result: CanonicalResult) -> Dict[str, Any]:
    """
    Produce a SurrealDB-ready artifact record for the canonical.md tier.

    Stored on the Source record under `artifacts.canonical` alongside the
    existing raw.md / dense_facts.md / hierarchical_summary.md tiers.
    """
    return {
        "tier": "canonical",
        "content": result.canonical_text,
        "char_count": result.canonical_char_count,
        "raw_char_count": result.raw_char_count,
        "expansion_ratio": result.expansion_ratio,
        "chunk_count": result.chunk_count,
        "model_used": result.model_used,
        "llm_available": result.llm_available,
        "generated_at": result.generated_at,
        "warnings": result.warnings,
        "source_hash": result.source_hash,
    }


# ── Read-back helpers ──────────────────────────────────────────────────────

def extract_canonical_section(canonical_text: str, section_title: str) -> Optional[str]:
    """
    Extract a specific section from canonical Markdown by heading title.

    Used by downstream consumers (flashcards, transformations, insights) to
    pull only the relevant section of a source rather than the whole document.
    """
    if not canonical_text:
        return None

    escaped_title = re.escape(section_title)
    pattern = re.compile(
        r"^#{1,6}\s+" + escaped_title + r"\s*$\n?(.*?)(?=^#{1,6}\s|\Z)",
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(canonical_text)
    if match:
        return match.group(1).strip()
    return None


def list_canonical_sections(canonical_text: str) -> List[Dict[str, Any]]:
    """
    List all sections (heading + level) in canonical Markdown.

    Used for navigation, section-level task routing, and preview.
    """
    if not canonical_text:
        return []

    sections: List[Dict[str, Any]] = []
    for match in re.finditer(r"^(#{1,6})\s+(.+)$", canonical_text, re.MULTILINE):
        level = len(match.group(1))
        title = match.group(2).strip()
        sections.append({"level": level, "title": title})

    return sections
