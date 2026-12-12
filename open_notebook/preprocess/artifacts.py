"""
Multi-resolution artifact generator for Option B.

Every ingested source produces three deterministic, zero-LLM-cost artifacts
stored alongside the source record:

- raw.md:    Full normalized markdown with deterministic chunk anchors
             (``<!-- chunk:c_001 -->`` every ``CHUNK_TARGET_CHARS`` characters
             or at paragraph boundaries).
- dense_facts.md: Local extractive compression (~25–30% of raw.md char count)
  preserving headings, tables, code blocks, definitions, numbers, and
  high-salience sentences, each tagged with ``[c_001]`` back-references to
  raw.md chunk anchors. Zero factual distortion — only selection, no rewriting.
- hierarchical_summary.md: Structural outline (~8–10% of raw.md char count)
  with H1–H3 tree, first/last topic sentences per section, and an entity index
  (proper nouns, numbers, dates). Used for session-resumption state injection
  and whole-notebook overviews.

All functions are deterministic and make zero LLM calls.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

# ── Constants ──────────────────────────────────────────────────────────────

CHUNK_TARGET_CHARS = 4_000      # Target size per raw.md chunk anchor
DENSE_FACTS_RATIO = 0.30        # dense_facts targets ~30% of raw.md
SUMMARY_RATIO = 0.10            # hierarchical_summary targets ~10% of raw.md
MIN_SENTENCE_CHARS = 20         # Skip sentences shorter than this
MAX_SENTENCE_CHARS = 500        # Skip sentences longer than this

# Boilerplate patterns to strip during extractive compression
BOILERPLATE_PATTERNS = [
    r"(?i)cookie\s+(policy|notice|banner)",
    r"(?i)subscribe\s+to\s+our\s+newsletter",
    r"(?i)terms\s+of\s+service",
    r"(?i)privacy\s+policy",
    r"(?i)copyright\s+\d{4}",
    r"(?i)all\s+rights\s+reserved",
    r"(?i)\bskip\s+to\s+content\b",
    r"(?i)\bmenu\b\s*\|\s*\bsearch\b",
    r"(?i)\bhome\b\s*\|\s*\babout\b",
    r"(?i)\blogin\b|\bsign\s*up\b|\bregister\b",
    r"(?i)\bcookie\b.*\baccept\b",
    r"(?i)\bthis\s+site\s+uses\b",
]


@dataclass
class SourceArtifacts:
    """All artifact tiers for a source.

    - raw.md:    Full normalized markdown with deterministic chunk anchors
    - dense_facts.md: Local extractive compression (~25–30% of raw.md char count)
    - hierarchical_summary.md: Structural outline (~8–10% of raw.md char count)
    - canonical.md: LLM-canonicalized Markdown preserving 100% context
      (Stage 4.5 in-between pipeline). Richer formatting (tables, code blocks,
      callouts, multi-modal descriptions). Single source of truth for all
      downstream consumers.
    """

    raw: str = ""
    dense_facts: str = ""
    hierarchical_summary: str = ""
    canonical: str = ""
    chunk_count: int = 0
    raw_char_count: int = 0
    dense_facts_char_count: int = 0
    summary_char_count: int = 0
    canonical_char_count: int = 0
    generated_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw": self.raw,
            "dense_facts": self.dense_facts,
            "hierarchical_summary": self.hierarchical_summary,
            "canonical": self.canonical,
            "chunk_count": self.chunk_count,
            "raw_char_count": self.raw_char_count,
            "dense_facts_char_count": self.dense_facts_char_count,
            "summary_char_count": self.summary_char_count,
            "canonical_char_count": self.canonical_char_count,
            "generated_at": self.generated_at,
        }


# ── Chunk anchoring ────────────────────────────────────────────────────────

def _split_into_chunks(text: str, target_chars: int = CHUNK_TARGET_CHARS) -> List[str]:
    """Split text into chunks of ~target_chars characters at paragraph
    boundaries. Each chunk gets a deterministic anchor in raw.md."""
    if not text:
        return []

    paragraphs = re.split(r"\n\s*\n", text)
    chunks: List[str] = []
    current: List[str] = []
    current_len = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        para_len = len(para)

        # A single paragraph larger than target → force-split at sentence boundary
        if para_len > target_chars and current:
            chunks.append("\n\n".join(current))
            current = []
            current_len = 0

        if para_len > target_chars:
            # Split long paragraph at sentence boundaries
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for sent in sentences:
                if current_len + len(sent) > target_chars and current:
                    chunks.append("\n\n".join(current))
                    current = [sent]
                    current_len = len(sent)
                else:
                    current.append(sent)
                    current_len += len(sent) + 1
        elif current_len + para_len > target_chars and current:
            chunks.append("\n\n".join(current))
            current = [para]
            current_len = para_len
        else:
            current.append(para)
            current_len += para_len + 2  # +2 for \n\n

    if current:
        chunks.append("\n\n".join(current))

    return chunks


def _anchor_chunks(chunks: List[str]) -> str:
    """Insert deterministic chunk anchors into raw.md."""
    anchored_parts: List[str] = []
    for i, chunk in enumerate(chunks):
        chunk_id = f"c_{i:04d}"
        anchored_parts.append(f"<!-- chunk:{chunk_id} -->\n{chunk}")
    return "\n\n".join(anchored_parts)


# ── Extractive compression (dense_facts.md) ──────────────────────────────


def _is_boilerplate(line: str) -> bool:
    """Return True if a line matches boilerplate patterns."""
    stripped = line.strip()
    if not stripped:
        return False
    # Never strip code fence markers or table rows (they carry signal)
    if stripped.startswith("```") or stripped.startswith("~~~"):
        return False
    if "|" in stripped and stripped.count("|") >= 2:
        return False
    if len(stripped) < 10:
        return True
    for pattern in BOILERPLATE_PATTERNS:
        if re.search(pattern, stripped):
            return True
    return False


def _sentence_salience(sentence: str, all_sentences: List[str]) -> float:
    """Score a sentence for extractive inclusion.

    Higher = more important. Factors:
    - Contains numbers, dates, or currency (factual density)
    - Contains proper nouns (entities)
    - Is a definition or explanation ("is", "are", "means", "refers to")
    - First or last sentence of a paragraph
    - Not too short, not too long
    - Not boilerplate
    """
    s = sentence.strip()
    if not s or len(s) < MIN_SENTENCE_CHARS or len(s) > MAX_SENTENCE_CHARS:
        return 0.0

    score = 0.0

    # Numbers, dates, currency → high factual density
    if re.search(r"\b\d{4}\b", s):  # Years
        score += 0.25
    if re.search(r"\b\d+\.\d+\b", s):  # Decimals/versions
        score += 0.15
    if re.search(r"[\$€£¥]\d", s):  # Currency
        score += 0.15

    # Proper nouns (capitalized words mid-sentence)
    proper_nouns = re.findall(r"\b[A-Z][a-z]+\b", s)
    score += min(len(proper_nouns) * 0.05, 0.30)

    # Definition/explanation patterns
    if re.search(r"\b(is|are|means|refers to|defined as|consists of)\b", s, re.I):
        score += 0.15

    # Length penalty for very long sentences
    if len(s) > 300:
        score -= 0.10

    return round(score, 3)


def _extract_dense_facts(raw_text: str) -> str:
    """Produce dense_facts.md via local extractive compression.

    Strips boilerplate, preserves headings/tables/code blocks/definitions,
    selects high-salience sentences, tags each with [c_001] back-references.
    Zero factual distortion — selection only, no rewriting.
    """
    if not raw_text:
        return ""

    # Split raw into paragraph-like units, keeping chunk anchors
    units = re.split(r"(?=<!-- chunk:c_\d+ -->)", raw_text)
    units = [u for u in units if u.strip()]

    selected_units: List[str] = []
    total_selected_chars = 0
    max_output_chars = int(len(raw_text) * DENSE_FACTS_RATIO) + 2000  # budget

    for unit in units:
        # Extract chunk ID if present
        chunk_match = re.search(r"<!-- chunk:(c_\d+) -->", unit)
        chunk_id = chunk_match.group(1) if chunk_match else None

        # Split unit into paragraphs
        paragraphs = [p.strip() for p in unit.split("\n\n") if p.strip()]

        for para in paragraphs:
            # Always keep headings, code blocks, tables (whole paragraph)
            is_heading = bool(re.match(r"^#{1,6}\s", para))
            is_code = "```" in para
            is_table = bool(re.search(r"^\s*\|.*\|\s*$", para, re.MULTILINE))

            if is_heading or is_code or is_table:
                if total_selected_chars + len(para) > max_output_chars:
                    break
                unit_output = f"[{chunk_id}] {para}" if chunk_id else para
                selected_units.append(unit_output)
                total_selected_chars += len(para)
                continue

            # For regular paragraphs: filter boilerplate sentences, then score
            sentences = re.split(r"(?<=[.!?])\s+", para)
            kept_sentences: List[str] = []
            for s in sentences:
                s_stripped = s.strip()
                if not s_stripped or len(s_stripped) < MIN_SENTENCE_CHARS:
                    continue
                if _is_boilerplate(s_stripped):
                    continue
                kept_sentences.append(s_stripped)

            if not kept_sentences:
                continue

            # Score and select high-salience sentences
            scored = [(s, _sentence_salience(s, kept_sentences)) for s in kept_sentences]

            selected_sentences: List[str] = []
            if scored:
                # Always include first sentence (topic sentence)
                first_sent = kept_sentences[0]
                if first_sent:
                    selected_sentences.append(first_sent)

                # Add high-salience remaining sentences (stricter threshold)
                threshold = 0.35
                for sentence, score in scored[1:]:
                    if score >= threshold and sentence not in selected_sentences:
                        selected_sentences.append(sentence)
                        if len(selected_sentences) >= 4:
                            break

            if selected_sentences:
                paragraph_text = " ".join(selected_sentences)
                if total_selected_chars + len(paragraph_text) > max_output_chars:
                    break
                unit_output = f"[{chunk_id}] {paragraph_text}" if chunk_id else paragraph_text
                selected_units.append(unit_output)
                total_selected_chars += len(paragraph_text)

    if not selected_units:
        return ""

    return "\n\n".join(selected_units)


# ── Hierarchical summary ─────────────────────────────────────────────────


def _extract_headings(raw_text: str) -> List[Tuple[int, str, str]]:
    """Extract (level, text, chunk_id) for all headings."""
    headings: List[Tuple[int, str, str]] = []
    for match in re.finditer(r"^(#{1,6})\s+(.+)$", raw_text, re.MULTILINE):
        level = len(match.group(1))
        text = match.group(2).strip()
        # Find nearest preceding chunk anchor
        before = raw_text[: match.start()]
        chunk_match = re.search(r"<!-- chunk:(c_\d+) -->\s*$", before.strip(), re.MULTILINE)
        chunk_id = chunk_match.group(1) if chunk_match else None
        headings.append((level, text, chunk_id))
    return headings


def _extract_entities(raw_text: str) -> Dict[str, List[str]]:
    """Extract entities: proper nouns, numbers, dates."""
    entities: Dict[str, List[str]] = {
        "people": [],
        "organizations": [],
        "dates": [],
        "numbers": [],
        "locations": [],
    }

    # Dates (YYYY, MM/DD/YYYY, Month DD, YYYY)
    date_patterns = [
        r"\b\d{4}\b",
        r"\b\d{1,2}/\d{1,2}/\d{2,4}\b",
        r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b",
    ]
    for pattern in date_patterns:
        for m in re.finditer(pattern, raw_text):
            val = m.group(0)
            if val not in entities["dates"]:
                entities["dates"].append(val)

    # Numbers with context (currency, percentages, measurements)
    for m in re.finditer(r"\b\d[\d,]*(?:\.\d+)?\s*(?:%|million|billion|thousand|\$|€|£|¥)?\b", raw_text):
        val = m.group(0)
        if val not in entities["numbers"]:
            entities["numbers"].append(val)

    # Proper noun sequences (two+ capitalized words)
    for m in re.finditer(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b", raw_text):
        val = m.group(0)
        if val not in entities["organizations"] and val not in entities["people"]:
            # Heuristic: if followed by Inc/Corp/Ltd/Co → org, else person
            if re.search(r"\b(?:Inc|Corp|Ltd|Co|LLC|GmbH)\b", raw_text[max(0, m.end()):m.end()+20]):
                if val not in entities["organizations"]:
                    entities["organizations"].append(val)
            else:
                if val not in entities["people"]:
                    entities["people"].append(val)

    return entities


def _extract_topic_sentences(raw_text: str) -> List[str]:
    """Extract first and last topic sentence per paragraph section."""
    sentences: List[str] = []
    paragraphs = re.split(r"\n\s*\n", raw_text)
    for para in paragraphs:
        para = para.strip()
        if not para or len(para) < MIN_SENTENCE_CHARS:
            continue
        # Strip chunk anchors for sentence splitting
        clean = re.sub(r"<!-- chunk:c_\d+ -->\s*", "", para)
        para_sents = re.split(r"(?<=[.!?])\s+", clean)
        if para_sents:
            first = para_sents[0].strip()
            if len(first) >= MIN_SENTENCE_CHARS:
                sentences.append(first)
            if len(para_sents) > 1:
                last = para_sents[-1].strip()
                if len(last) >= MIN_SENTENCE_CHARS and last != first:
                    sentences.append(last)
    return sentences


def _extract_hierarchical_summary(raw_text: str) -> str:
    """Produce hierarchical_summary.md: structural outline + entity index."""
    if not raw_text:
        return ""

    lines: List[str] = []

    # Heading tree
    headings = _extract_headings(raw_text)
    if headings:
        lines.append("## Structure")
        for level, text, chunk_id in headings:
            indent = "  " * (level - 1)
            anchor = f" [{chunk_id}]" if chunk_id else ""
            lines.append(f"{indent}- {text}{anchor}")
        lines.append("")

    # Topic sentences (first/last per paragraph)
    topic_sentences = _extract_topic_sentences(raw_text)
    if topic_sentences:
        lines.append("## Key Points")
        for sent in topic_sentences[:15]:  # Cap at 15
            lines.append(f"- {sent}")
        lines.append("")

    # Entity index
    entities = _extract_entities(raw_text)
    has_entities = any(v for v in entities.values())
    if has_entities:
        lines.append("## Entity Index")
        for category, items in entities.items():
            if items:
                lines.append(f"- **{category.title()}**: {', '.join(items[:10])}")
        lines.append("")

    if not lines:
        return ""

    return "\n".join(lines)


# ── Public API ─────────────────────────────────────────────────────────────


def generate_artifacts(raw_text: str, source_id: Optional[str] = None) -> SourceArtifacts:
    """Generate all three artifact tiers from raw extracted text.

    Zero LLM calls. Deterministic — same input always produces same output.

    Args:
        raw_text: The full normalized extracted text from the preprocessor.
        source_id: Optional source ID for provenance (not stored in output).

    Returns:
        SourceArtifacts with raw, dense_facts, hierarchical_summary and metrics.
    """
    import datetime

    if not raw_text:
        return SourceArtifacts()

    # 1. Chunk and anchor raw.md
    chunks = _split_into_chunks(raw_text, CHUNK_TARGET_CHARS)
    raw_anchored = _anchor_chunks(chunks)

    # 2. Extract dense_facts.md
    dense_facts = _extract_dense_facts(raw_anchored)

    # 3. Extract hierarchical_summary.md
    summary = _extract_hierarchical_summary(raw_anchored)

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    artifacts = SourceArtifacts(
        raw=raw_anchored,
        dense_facts=dense_facts,
        hierarchical_summary=summary,
        chunk_count=len(chunks),
        raw_char_count=len(raw_anchored),
        dense_facts_char_count=len(dense_facts),
        summary_char_count=len(summary),
        generated_at=now,
    )

    logger.info(
        f"Generated artifacts for source {source_id or 'unknown'}: "
        f"raw={artifacts.raw_char_count}ch, "
        f"dense_facts={artifacts.dense_facts_char_count}ch "
        f"({artifacts.dense_facts_char_count / max(1, artifacts.raw_char_count):.0%}), "
        f"summary={artifacts.summary_char_count}ch "
        f"({artifacts.summary_char_count / max(1, artifacts.raw_char_count):.0%}), "
        f"chunks={artifacts.chunk_count}"
    )

    return artifacts


def get_chunk_anchor(raw_text: str, char_position: int) -> Optional[str]:
    """Return the chunk anchor ID closest to (before) char_position."""
    matches = list(re.finditer(r"<!-- chunk:(c_\d+) -->", raw_text))
    if not matches:
        return None
    closest = None
    for m in matches:
        if m.start() <= char_position:
            closest = m.group(1)
        else:
            break
    return closest


def get_text_at_chunk(raw_text: str, chunk_id: str) -> Optional[str]:
    """Return the text content of a specific chunk by anchor ID."""
    pattern = f"<!-- chunk:{chunk_id} -->\\n(.*?)(?=<!-- chunk:c_\\d+ -->|$)"
    match = re.search(pattern, raw_text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return None
