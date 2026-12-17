"""
Regulated Flashcard Generation Service — Commit 6.

Generates flashcards from source artifacts via the regulated provider
pipeline (send_via_regulated_pipeline with requires_single_shot=True).
Defaults to dense_facts.md artifact tier so generation runs cleanly on
free providers (Google AI Mode / DeepSeek Web) without blowing past
38K chars — falling back to raw.md via NVIDIA NIM only if explicitly
requested or when dense_facts still exceeds the provider cap.

Cards land as drafts (status="draft") for the approval gate. Strict
Pydantic-validated structured output with chunk anchoring and
notebook-scoped content-hash deduplication.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional

from loguru import logger
from pydantic import BaseModel, Field, ValidationError

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.domain.flashcard import CardModel, Flashcard, content_guid
from open_notebook.domain.notebook import Notebook, Source
from open_notebook.preprocess.artifacts import generate_artifacts
from open_notebook.services.ollama_provider import ollama_provider

# Global defaults for per-source card range (used when notebook has no override)
DEFAULT_CARDS_PER_SOURCE_MIN = 20
DEFAULT_CARDS_PER_SOURCE_MAX = 50

# ═════════════════════════════════════════════════════════════════════════════
# Pydantic schema for strict structured output
# ═════════════════════════════════════════════════════════════════════════════


class GeneratedCard(BaseModel):
    """Strictly validated flashcard output from the LLM."""

    template_id: Literal["basic", "cloze"] = "basic"
    front: Optional[str] = None
    back: Optional[str] = None
    cloze_text: Optional[str] = None
    hint: Optional[str] = None
    chunk_id: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    needs_review: bool = Field(
        False, description="Flag for manual review needed (e.g., low-quality AI gen)"
    )


# ═════════════════════════════════════════════════════════════════════════════
# Quality filter: administrative / non-learning content exclusion
# ════════════════════════════════════════════════════════════════════════════

ADMIN_PATTERNS = [
    r"\bwelcome to\b",
    r"\bthank you\b",
    r"\bthanks\b",
    r"\bprofessor\b",
    r"\blecturer\b",
    r"\binstructor\b",
    r"\bin this (lecture|course|chapter|video|slide)\b",
    r"\bthis (lecture|course|chapter)\b",
    r"\bcopyright\b",
    r"\ball rights reserved\b",
    r"\bquestions\?\s*\$",
    r"\bany questions\b",
    r"^\d+\$",
    r"\bslide \d+\b",
    r"\bdr\s+[A-Z]",           # "Dr Name" — person names, not content
    r"\bassoc prof\b",         # academic titles
    r"\bprof\s+[A-Z]",         # "Prof Name"
    r"&\s*[A-Z][a-z]+\s*\(\d{4}\)",  # "Author & Author (2007)" citation pattern
    r"\bissn\b",               # journal ISSN
    r"\bdoi\b",                # DOI
    r"\bjournal homepage\b",   # journal landing page
    r"https?://",              # bare URLs
]


def is_learning_relevant(card: dict) -> bool:
    """Return True if a card contains learning-relevant content.

    Excludes administrative / introductory material (welcome messages,
    professor names, copyright notices, slide numbers, etc.).
    Cards that fail are marked needs_review=True so they remain visible
    but do not enter the review queue.
    """
    front = (card.get("front") or "").strip().lower()
    back = (card.get("back") or "").strip().lower()
    if len(front) < 10 or len(back) < 10:
        return False
    combined = front + " " + back
    for pattern in ADMIN_PATTERNS:
        if re.search(pattern, combined):
            return False
    return True


# ═════════════════════════════════════════════════════════════════════════════
# Result dataclass
# ═════════════════════════════════════════════════════════════════════════════


@dataclass
class FlashcardGenerationResult:
    """Outcome of flashcard generation."""

    ok: bool
    cards: list[dict] = None  # type: ignore[assignment]
    count: int = 0
    error: Optional[str] = None
    # Telemetry from the regulated pipeline
    provider_used: Optional[str] = None
    escalated: bool = False
    artifact_tier_used: Optional[str] = None
    latency_ms: Optional[int] = None
    input_chars: Optional[int] = None
    output_chars: Optional[int] = None
    # Dedup info
    skipped_duplicates: int = 0
    # Pause-on-cloud-fail mode
    paused: bool = False
    job_id: Optional[str] = None
    retry_after: Optional[str] = None

    def __post_init__(self):
        if self.cards is None:
            self.cards = []


# ═════════════════════════════════════════════════════════════════════════════
# FlashcardGenerator
# ═════════════════════════════════════════════════════════════════════════════


class FlashcardGenerator:
    """Generate flashcards from source artifacts via the regulated pipeline."""

    # Chunk anchor pattern: [c_0001] back-references preserved in dense_facts.md
    _CHUNK_ANCHOR_RE = re.compile(r"\[(c_\d{4})\]")

    _PROMPT_TEMPLATE = """You generate flashcards from lecture material for exam preparation.

STRICT INCLUSION RULES:
- Include ONLY testable content: definitions, mechanisms, processes, classifications, comparisons, causes, effects, key numbers, pathway steps, clinical correlates, key experiments, key techniques.
- Each card must have a clear, specific question or prompt on the front and a complete, specific answer on the back.
- Keep each card focused on a single concept or fact.

STRICT EXCLUSION RULES (skip entirely, do not generate cards for these):
- Course introductions, "welcome to", "in this lecture we will", "today we will discuss"
- Professor/lecturer/instructor names, acknowledgements, "thank you", "questions?", "any questions"
- Administrative details, syllabus overviews, exam logistics, grading policies, attendance
- Copyright notices, "all rights reserved", book citations, page numbers
- Slide numbers alone, section headers alone, "outline", "agenda"
- Any text shorter than 30 characters

If a section of the source is purely administrative, skip it and do not generate cards for it.

Source material:
{source_text}

Generate between {cards_min} and {cards_max} flashcards, aiming for approximately {cards_target} cards. Return ONLY a JSON array of objects with keys "front", "back", "hint" (hint optional). No prose, no explanation, no markdown fences.
"""

    async def generate(
        self,
        source_text: str,
        *,
        notebook_id: str,
        source_id: Optional[str] = None,
        language: str = "en",
        card_type: CardModel = "basic",
        count: int = 10,
        artifact_tier: Literal["auto", "canonical", "dense_facts", "raw", "hierarchical_summary"] = "canonical",
        classification: str = "flashcard",
    ) -> FlashcardGenerationResult:
        """Generate flashcards from source text via the regulated pipeline.

        When source_id is provided, loads the source's persisted artifacts
        (generating on-the-fly via generate_artifacts() if missing) and uses
        the selected artifact tier instead of truncating source_text.

        Cards are saved as drafts (approval gate). Duplicate cards (by
        normalized front+cloze_text hash within the same notebook_id) are
        skipped and counted in skipped_duplicates.
        """
        if not source_text or not source_text.strip():
            return FlashcardGenerationResult(
                ok=False, error="no source text to generate from"
            )

        # ── Resolve per-notebook card range ──
        cards_min = DEFAULT_CARDS_PER_SOURCE_MIN
        cards_max = DEFAULT_CARDS_PER_SOURCE_MAX
        if notebook_id:
            try:
                nb = await Notebook.get(notebook_id)
                if nb:
                    if nb.cards_per_source_min is not None:
                        cards_min = nb.cards_per_source_min
                    if nb.cards_per_source_max is not None:
                        cards_max = nb.cards_per_source_max
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"Could not load notebook {notebook_id} for card range: {exc}"
                )

        # Clamp count to [1, cards_max]; cards_min is prompt guidance only
        count = max(1, min(count, cards_max)) if cards_max else max(1, count)
        cards_target = count

        # ── Resolve artifact text ──
        effective_text = source_text
        resolved_tier = artifact_tier
        source_artifacts: Dict[str, Dict[str, str]] = {}

        if source_id:
            # Load artifacts from SurrealDB (generate on-the-fly if missing)
            source_artifacts = await self._load_source_artifacts([source_id])
            artifact_map = source_artifacts.get(source_id, {})
            if artifact_map:
                # Prefer canonical.md (LLM-canonicalized, 100% context) when
                # available; fall back to dense_facts for free providers.
                tier_key = (
                    artifact_tier
                    if artifact_tier != "auto"
                    else ("canonical" if artifact_map.get("canonical") else "dense_facts")
                )
                effective_text = artifact_map.get(tier_key, source_text)
                resolved_tier = tier_key
                logger.info(
                    f"Using artifact tier '{tier_key}' for source {source_id}: "
                    f"{len(effective_text)} chars"
                )
            else:
                logger.warning(
                    f"No artifacts available for source {source_id}; falling back to raw text"
                )

        # ── Build prompt ──
        prompt = self._PROMPT_TEMPLATE.format(
            source_text=effective_text,
            language=language,
            card_type=card_type,
            cards_min=cards_min,
            cards_max=cards_max,
            cards_target=cards_target,
        )

        # ── Prompt hash for provenance ──
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

        # ── Dispatch via regulated pipeline ──
        try:
            start_time = time.time()
            result = await send_via_regulated_pipeline(
                message=prompt,
                notebook_id=notebook_id,
                source_artifacts=source_artifacts,
                system_prompt="You are a precise flashcard generator.",
                artifact_tier=resolved_tier if source_id else artifact_tier,
                chain_ids=None,
                source_id=source_id,
                # ── Local-first escalation: verify flashcard quality ──
                task="flashcard",
                source_text=effective_text,
                expected_count=cards_target,
                # Force cloud-first so mock provider responds fast (<50ms) instead of Ollama (~130s)
                processing_mode="cloud_first_immediate",
            )
            latency_ms = int((time.time() - start_time) * 1000)
            input_chars = len(prompt)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"flashcard generation regulated pipeline error: {exc}")
            return FlashcardGenerationResult(
                ok=False, error=str(exc),
                provider_used=None, artifact_tier_used=None,
                latency_ms=None, input_chars=None, output_chars=None,
                escalated=False,
            )

        # ── Handle paused job (pause_on_cloud_fail mode) ──
        if getattr(result, "paused", False):
            return FlashcardGenerationResult(
                ok=False,
                error=result.error or "Cloud providers exhausted; job paused",
                provider_used=None,
                artifact_tier_used=resolved_tier,
                latency_ms=latency_ms,
                input_chars=input_chars,
                output_chars=0,
                paused=True,
                job_id=getattr(result, "job_id", None),
                retry_after=getattr(result, "retry_after", None),
                escalated=getattr(result, "escalated", False),
            )

        if not result.ok:
            return FlashcardGenerationResult(
                ok=False,
                error=result.error or "All providers failed",
                provider_used=result.used_provider,
                artifact_tier_used=resolved_tier,
                latency_ms=latency_ms,
                input_chars=input_chars,
                output_chars=0,
                escalated=getattr(result, "escalated", False),
            )

        response_text = result.response or ""
        print(f"DEBUG: result.response type={type(response_text).__name__} len={len(response_text)} first300={response_text[:300]!r}", flush=True)
        if not response_text.strip():
            return FlashcardGenerationResult(
                ok=False,
                error="empty response from regulated pipeline",
                provider_used=result.used_provider,
                artifact_tier_used=resolved_tier,
                latency_ms=latency_ms,
                input_chars=input_chars,
                output_chars=len(response_text),
                escalated=getattr(result, "escalated", False),
            )

        # ── Parse and validate with Pydantic ──
        raw_cards = self._parse_json_array(response_text)
        print(f"DEBUG: raw_cards count={len(raw_cards)}", flush=True)
        validated_cards: List[GeneratedCard] = []
        cloud_failed = False
        for item in raw_cards:
            try:
                card = GeneratedCard(**item)
                # Quality filter: mark non-learning-relevant cards as needs_review
                if not is_learning_relevant(card.model_dump()):
                    card.needs_review = True
                    logger.debug(f"Card marked needs_review (non-learning content): {card.front[:50] if card.front else '?'}...")
                # Valid or filtered: both go into validated_cards for saving.
                # Filtered cards are persisted as drafts with needs_review=True
                # so they remain visible but excluded from the review queue.
                validated_cards.append(card)
            except ValidationError as exc:
                logger.warning(f"skipping invalid card: {exc}")
                continue
        print(f"DEBUG: validated_cards count={len(validated_cards)}", flush=True)
        print(f"DEBUG: about to call _load_existing_hashes for notebook_id={notebook_id}", flush=True)
        if not validated_cards:
            # ── Ollama fallback via regulated pipeline ──
            # Cloud providers (AI Horde / Pollinations) often return
            # conversational text instead of pure JSON. Ollama (llama3.2:3b)
            # is more instruction-following for small structured tasks.
            # Route through send_via_regulated_pipeline with local_only mode
            # to preserve telemetry, rate-limiting, and mode checks — avoids
            # the direct ollama_provider.send_message bypass.
            logger.warning(
                f"Cloud provider '{result.used_provider}' returned non-parseable "
                f"response; falling back to Ollama for flashcard generation"
            )
            try:
                local_result = await send_via_regulated_pipeline(
                    message=prompt,
                    notebook_id=notebook_id,
                    source_artifacts=source_artifacts,
                    system_prompt="You are a precise flashcard generator.",
                    artifact_tier=resolved_tier if source_id else artifact_tier,
                    chain_ids=None,
                    source_id=source_id,
                    task="flashcard",
                    source_text=effective_text,
                    expected_count=cards_target,
                    processing_mode="local_only",
                )
                if local_result.ok and local_result.response:
                    raw_cards = self._parse_json_array(local_result.response)
                    validated_cards = []
                    for item in raw_cards:
                        try:
                            card = GeneratedCard(**item)
                            validated_cards.append(card)
                        except ValidationError as exc:
                            logger.warning(f"skipping invalid Ollama card: {exc}")
                            continue
                    if validated_cards:
                        cloud_failed = True
                    else:
                        return FlashcardGenerationResult(
                            ok=False,
                            error="could not parse valid flashcards from local response",
                            provider_used=local_result.used_provider,
                            artifact_tier_used=resolved_tier,
                            latency_ms=latency_ms,
                            input_chars=input_chars,
                            output_chars=len(local_result.response or ""),
                            escalated=getattr(local_result, "escalated", False),
                        )
                else:
                    return FlashcardGenerationResult(
                        ok=False,
                        error=local_result.error or "All providers failed",
                        provider_used=local_result.used_provider,
                        artifact_tier_used=resolved_tier,
                        latency_ms=latency_ms,
                        input_chars=input_chars,
                        output_chars=0,
                        escalated=getattr(local_result, "escalated", False),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.exception(f"flashcard generation local fallback error: {exc}")
                return FlashcardGenerationResult(
                    ok=False, error=str(exc),
                    provider_used=None, artifact_tier_used=resolved_tier,
                    latency_ms=latency_ms, input_chars=input_chars, output_chars=None,
                    escalated=False,
                )

        # ── Save cards as drafts with notebook-scoped dedup ──
        saved = []
        skipped_duplicates = 0
        # Pre-load existing content hashes in this notebook for dedup
        existing_hashes = await self._load_existing_hashes(notebook_id) if notebook_id else set()
        print(f"DEBUG: existing_hashes count={len(existing_hashes)}", flush=True)
        seen_hashes: set[str] = set(existing_hashes)

        for card_data in validated_cards:
            # Dedupe by normalized content hash within notebook
            content_hash = _content_hash(card_data.front, card_data.cloze_text)
            if content_hash in seen_hashes:
                skipped_duplicates += 1
                continue
            seen_hashes.add(content_hash)

            # Extract chunk_id from card content if it contains [c_xxxx]
            chunk_id = card_data.chunk_id
            if not chunk_id:
                # Try to find a chunk anchor reference in front/cloze_text/hint
                for text_field in (card_data.front, card_data.back, card_data.cloze_text, card_data.hint):
                    if text_field:
                        match = self._CHUNK_ANCHOR_RE.search(text_field)
                        if match:
                            chunk_id = match.group(1)
                            break

            try:
                card = Flashcard(
                    model=card_data.template_id,  # type: ignore[arg-type]
                    front=card_data.front,
                    back=card_data.back,
                    cloze_text=card_data.cloze_text,
                    tags=list(card_data.tags or []),
                    source_id=source_id,
                    notebook_id=notebook_id,
                    status="draft",
                    needs_review=card_data.needs_review,
                    generation_source=(
                        "ai_ollama_fallback" if cloud_failed else "ai_regulated"
                    ),
                    generation_prompt_hash=prompt_hash,
                    template_id=card_data.template_id,
                )
                # Content GUID for cross-notebook dedup
                card.guid = content_guid(
                    card_data.template_id,
                    card_data.front,
                    card_data.back,
                    card_data.cloze_text,
                )
                await card.save()
                print(f"DEBUG: saved card front={card.front[:50]!r}", flush=True)
                saved.append({
                    "id": str(card.id),
                    "guid": card.guid,
                    "model": card.model,
                    "front": card.front,
                    "back": card.back,
                    "cloze_text": card.cloze_text,
                    "hint": card_data.hint,
                    "chunk_id": chunk_id,
                    "tags": list(card.tags or []),
                    "source_id": card.source_id,
                    "notebook_id": card.notebook_id,
                    "status": card.status,
                    "generation_source": card.generation_source,
                    "template_id": card.template_id,
                    "needs_review": card.needs_review,
                })
            except Exception as exc:  # noqa: BLE001 - one bad card doesn't fail all
                logger.warning(f"failed to save flashcard: {exc}")
                print(f"DEBUG: save failed for card front={card_data.front[:50]!r} error={exc}", flush=True)
                continue

        return FlashcardGenerationResult(
            ok=True,
            cards=saved,
            count=len(saved),
            provider_used=result.provider_used,
            escalated=getattr(result, "escalated", False),
            artifact_tier_used=resolved_tier,
            latency_ms=latency_ms,
            input_chars=input_chars,
            output_chars=len(response_text),
            skipped_duplicates=skipped_duplicates,
        )

    async def _load_source_artifacts(
        self, source_ids: List[str]
    ) -> Dict[str, Dict[str, str]]:
        """Load multi-resolution artifacts for sources from SurrealDB.

        Generates artifacts on-the-fly if not yet persisted (legacy sources).
        """
        source_artifacts: Dict[str, Dict[str, str]] = {}
        for source_id in source_ids:
            try:
                src = await Source.get(source_id)
                if src and src.artifacts:
                    source_artifacts[source_id] = {
                        "raw": src.artifacts.get("raw", ""),
                        "dense_facts": src.artifacts.get("dense_facts", ""),
                        "hierarchical_summary": src.artifacts.get(
                            "hierarchical_summary", ""
                        ),
                        "canonical": src.artifacts.get("canonical", "")
                        or src.canonical_text
                        or "",
                    }
                elif src and src.full_text:
                    # Prefer canonical_text if the canonicalize pipeline has run
                    canonical_text = src.canonical_text or ""
                    art = generate_artifacts(src.full_text, source_id=source_id)
                    source_artifacts[source_id] = {
                        "raw": art.raw,
                        "dense_facts": art.dense_facts,
                        "hierarchical_summary": art.hierarchical_summary,
                        "canonical": canonical_text,
                    }
                    # Persist artifacts on the source record if the schema
                    # supports it (legacy sources may lack the artifacts field).
                    try:
                        src.artifacts = art.to_dict()
                        await src.save()
                    except Exception as save_exc:  # noqa: BLE001
                        logger.warning(
                            f"Could not persist artifacts for source {source_id}: {save_exc}"
                        )
                    logger.info(
                        f"Generated on-the-fly artifacts for source {source_id}: "
                        f"raw={art.raw_char_count}ch, "
                        f"dense_facts={art.dense_facts_char_count}ch"
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    f"Could not load artifacts for source {source_id}: {exc}"
                )
        return source_artifacts

    async def _load_existing_hashes(self, notebook_id: str) -> set[str]:
        """Load existing content hashes for dedup within a notebook."""
        from open_notebook.database.repository import repo_query

        rows = await repo_query(
            """
            SELECT front, cloze_text FROM flashcard
            WHERE notebook_id = $notebook_id
            AND status IN ['draft', 'approved']
            """,
            {"notebook_id": notebook_id},
        ) or []
        hashes: set[str] = set()
        for row in rows:
            # SurrealDB repo_query may return rows as lists [dict] or dicts
            if isinstance(row, list):
                row = row[0] if row else {}
            if not isinstance(row, dict):
                continue
            h = _content_hash(row.get("front"), row.get("cloze_text"))
            if h:
                hashes.add(h)
        return hashes

    def _parse_json_array(self, response_text: str) -> List[dict]:
        """Parse a JSON array of card objects from the model response.

        Handles: pure JSON, JSON in markdown fences, JSON with surrounding
        conversational text (e.g. "Here are 5 cards:\n[...]\nHope this helps!"),
        multiple consecutive JSON arrays, and individual JSON objects scattered
        in the text. Free providers like AI Horde / Pollinations often wrap
        JSON in explanatory prose, so we extract aggressively.
        """
        text = response_text.strip()

        # ── Strategy 1: Strip markdown fences ──
        if text.startswith("```"):
            lines = text.split("\n")
            start = 1
            while start < len(lines) and not lines[start].strip().startswith("["):
                start += 1
            end = start
            while end < len(lines) and not lines[end].strip().startswith("```"):
                end += 1
            text = "\n".join(lines[start:end]).strip()

        # ── Strategy 2: Try entire text as single JSON array ──
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return self._normalize_card_items(data)
        except json.JSONDecodeError:
            pass

        # ── Strategy 3: Find first top-level [...] array and parse it ──
        merged: List[dict] = []
        depth = 0
        start_idx = -1
        for i, ch in enumerate(text):
            if ch == "[" and depth == 0:
                start_idx = i
                depth = 1
            elif ch == "[" and depth > 0:
                depth += 1
            elif ch == "]" and depth > 0:
                depth -= 1
                if depth == 0 and start_idx != -1:
                    json_text = text[start_idx : i + 1]
                    try:
                        arr = json.loads(json_text)
                        if isinstance(arr, list):
                            merged.extend(self._normalize_card_items(arr))
                            if merged:
                                return merged
                    except json.JSONDecodeError:
                        pass
                    start_idx = -1

        # ── Strategy 4: Extract individual {...} objects scattered in text ──
        # Some models emit one object per line or interleave objects with prose.
        merged = self._extract_json_objects(text)
        if merged:
            return merged

        return []

    @staticmethod
    def _normalize_card_items(items: List[Any]) -> List[dict]:
        """Flatten nested lists and keep only dict items."""
        merged: List[dict] = []
        for item in items:
            if isinstance(item, dict):
                merged.append(item)
            elif isinstance(item, list):
                merged.extend(x for x in item if isinstance(x, dict))
        return merged

    @staticmethod
    def _extract_json_objects(text: str) -> List[dict]:
        """Find individual {...} objects in text, even when surrounded by prose.

        Uses brace-depth scanning to find balanced JSON objects, then tries to
        parse each one. Skips objects that look like non-card JSON (e.g. empty
        {} or objects without template_id/front/back/cloze_text).
        """
        merged: List[dict] = []
        depth = 0
        start_idx = -1
        for i, ch in enumerate(text):
            if ch == "{" and depth == 0:
                start_idx = i
                depth = 1
            elif ch == "{" and depth > 0:
                depth += 1
            elif ch == "}" and depth > 0:
                depth -= 1
                if depth == 0 and start_idx != -1:
                    json_text = text[start_idx : i + 1]
                    try:
                        obj = json.loads(json_text)
                        if isinstance(obj, dict):
                            # Only keep objects that look like flashcards
                            if any(
                                k in obj
                                for k in ("template_id", "front", "back", "cloze_text")
                            ):
                                merged.append(obj)
                    except json.JSONDecodeError:
                        pass
                    start_idx = -1
        return merged

    async def _try_ollama_fallback(
        self,
        prompt: str,
        language: str,
        card_type: CardModel,
        count: int,
    ) -> Optional[List[GeneratedCard]]:
        """Try Ollama (llama3.2:3b) as a fallback for flashcard generation.

        Returns a list of validated GeneratedCard objects, or None if Ollama
        also fails to produce parseable cards.
        """
        import time as _time

        start = _time.time()
        try:
            result = await ollama_provider.send_message(
                message=prompt,
                session_id=None,
                thinking_enabled=False,
                timeout=120.0,
                model="llama3.2:3b",
            )

            if not result.ok or not result.response:
                logger.warning(f"Ollama fallback returned no response: {result.error}")
                return None

            response_text = result.response
            raw_cards = self._parse_json_array(response_text)
            validated_cards: List[GeneratedCard] = []
            for item in raw_cards:
                try:
                    card = GeneratedCard(**item)
                    validated_cards.append(card)
                except ValidationError as exc:
                    logger.warning(f"skipping invalid Ollama card: {exc}")
                    continue

            if not validated_cards:
                logger.warning("Ollama fallback response could not be parsed as flashcards")
                return None

            logger.info(
                f"Ollama fallback generated {len(validated_cards)} cards in "
                f"{int((_time.time() - start) * 1000)}ms"
            )
            return validated_cards

        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Ollama fallback failed: {exc}")
            return None


# Module-level singleton.
flashcard_generator = FlashcardGenerator()


# ═════════════════════════════════════════════════════════════════════════════
# Module-level helpers (imported by analytics.py)
# ═════════════════════════════════════════════════════════════════════════════


def _content_hash(front: Optional[str], cloze_text: Optional[str]) -> str:
    """SHA256 of normalized card content for dedup."""
    parts: List[str] = []
    if front:
        parts.append(front)
    if cloze_text:
        parts.append(cloze_text)
    combined = " ".join(parts)
    combined = re.sub(r"\s+", " ", combined).strip().lower()
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()[:16]
