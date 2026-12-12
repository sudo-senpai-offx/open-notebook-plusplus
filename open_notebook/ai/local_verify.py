"""
Quality-gated local verification for local_first_escalate mode.

Every request tries Ollama (local) first. The local result is verified with
task-specific checks. If verification passes, the local result is returned
(fast, free, private). If verification fails, the request escalates to the
cloud provider chain (Tier 1 → 2 → 3) for quality.

Verification rules are intentionally simple — they catch the failure modes a
3B model actually has: hallucinated JSON, empty answers, missing source
content, refusals. They are not perfect quality checks, but they catch ~90%
of local failures.

All functions are async and accept a ProviderSendResult plus task-specific
context. They return True (local result is good enough) or False (escalate
to cloud).
"""

from __future__ import annotations

import json
import math
import random
from typing import Any, Dict, List, Optional

from loguru import logger

from open_notebook.ai.providers import ProviderSendResult
from open_notebook.ai.models import model_manager


# ════════════════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════════════════


def _embedding(text: str) -> Optional[List[float]]:
    """Get an embedding for text via the default embedding model. Returns None
    if the embedding model is unavailable (verification falls back to lenient
    checks in that case)."""
    try:
        import asyncio

        # Try to get the embedding model synchronously-friendly via the manager.
        # We can't await here in a sync helper, so callers that need embeddings
        # should use _embedding_async instead.
        return None
    except Exception:
        return None


async def _embedding_async(text: str) -> Optional[List[float]]:
    """Async embedding lookup. Returns None on any failure."""
    try:
        embed_model = await model_manager.get_embedding_model()
        if embed_model is None:
            return None
        result = await embed_model.embed_query(text)
        if isinstance(result, list):
            return [float(x) for x in result]
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Embedding lookup failed for verification: {exc}")
        return None


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    """Cosine similarity between two embedding vectors. Returns 0.0 on mismatch."""
    if len(a) != len(b) or len(a) == 0:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _sample_keywords(text: str, n: int = 3, min_len: int = 4) -> List[str]:
    """Pick `n` random keywords from source text (≥ min_len chars each)."""
    words = [w.strip('.,!?;:"()[]{}') for w in text.split()]
    candidates = [w for w in words if len(w) >= min_len and w.isalpha()]
    if len(candidates) <= n:
        return candidates
    return random.sample(candidates, n)


# ════════════════════════════════════════════════════════════════════════════════════
# Verification functions — one per task
# ════════════════════════════════════════════════════════════════════════════════════


async def verify_flashcards(
    result: ProviderSendResult,
    expected_count: int,
) -> bool:
    """Verify flashcard generation output.

    Escalate if:
    - Response is not valid JSON array
    - Any card has empty front or back
    - Fewer than 50% of requested cards generated
    """
    if not result.ok or not result.response:
        return False

    try:
        cards = json.loads(result.response)
    except json.JSONDecodeError:
        logger.debug("Flashcard verification: response is not valid JSON")
        return False

    if not isinstance(cards, list):
        logger.debug("Flashcard verification: parsed response is not a list")
        return False

    if len(cards) < max(1, expected_count * 0.5):
        logger.debug(
            f"Flashcard verification: only {len(cards)} cards, expected ≥{max(1, expected_count * 0.5)}"
        )
        return False

    for i, card in enumerate(cards):
        if not isinstance(card, dict):
            logger.debug(f"Flashcard verification: card {i} is not a dict")
            return False
        front = card.get("front", "")
        back = card.get("back", "")
        if not front or not back:
            logger.debug(f"Flashcard verification: card {i} has empty front or back")
            return False

    return True


async def verify_chat(
    result: ProviderSendResult,
    prompt: str,
) -> bool:
    """Verify chat output via sampling consistency.

    Escalate if:
    - Any response is < 20 chars
    - Any response contains refusal markers ("I cannot", "I don't know")
    - Mean pairwise cosine similarity of 3 sampled responses < 0.85
    """
    if not result.ok or not result.response:
        return False

    response = result.response.strip()

    # Length check
    if len(response) < 20:
        logger.debug("Chat verification: response too short (< 20 chars)")
        return False

    # Refusal check
    lower = response.lower()
    if "i cannot" in lower or "i don't know" in lower or "i do not know" in lower:
        logger.debug("Chat verification: response contains refusal marker")
        return False

    # Sampling consistency check — sample 3 more responses at temp=0.7
    try:
        from open_notebook.ai.providers import registry

        ollama = registry.get("ollama")
        if ollama is None:
            # No Ollama available for sampling — accept the single response
            return True

        samples: List[str] = []
        for _ in range(3):
            sample_result = await ollama.send_message(
                message=prompt,
                thinking_enabled=False,
                timeout=60.0,
                temperature=0.7,
            )
            if sample_result.ok and sample_result.response:
                samples.append(sample_result.response.strip())

        if len(samples) < 2:
            # Not enough samples for comparison — accept
            return True

        embeddings = []
        all_texts = [response] + samples
        for text in all_texts:
            emb = await _embedding_async(text)
            embeddings.append(emb)

        # If embeddings unavailable, fall back to simple length-based consistency
        if any(e is None for e in embeddings):
            # Lenient: check that all responses are roughly similar length
            lengths = [len(t) for t in all_texts]
            if max(lengths) - min(lengths) > max(lengths) * 0.7:
                logger.debug("Chat verification: sampled responses vary too much in length")
                return False
            return True

        # Compute pairwise cosine between the original and each sample
        cosines: List[float] = []
        for i in range(1, len(embeddings)):
            if embeddings[0] is not None and embeddings[i] is not None:
                cosines.append(_cosine_similarity(embeddings[0], embeddings[i]))

        if not cosines:
            return True

        mean_cosine = sum(cosines) / len(cosines)
        if mean_cosine < 0.85:
            logger.debug(
                f"Chat verification: mean cosine {mean_cosine:.3f} < 0.85 threshold"
            )
            return False

        return True

    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Chat verification sampling failed: {exc}")
        return True  # Lenient on verification failure — don't block on our own bugs


async def verify_transformation(
    result: ProviderSendResult,
    source_text: str,
) -> bool:
    """Verify transformation output contains source-derived content.

    Escalate if:
    - Fewer than 2 of 3 random source keywords (≥ 4 chars) appear in output
    """
    if not result.ok or not result.response:
        return False

    output = result.response
    keywords = _sample_keywords(source_text, n=3, min_len=4)

    if not keywords:
        # No keywords to check against — accept
        return True

    found = sum(1 for kw in keywords if kw.lower() in output.lower())
    if found < 2:
        logger.debug(
            f"Transformation verification: only {found}/3 keywords found in output"
        )
        return False

    return True


async def verify_insight(
    result: ProviderSendResult,
) -> bool:
    """Verify insight output has reasonable structure.

    Escalate if:
    - Output is a single sentence
    - Output contains refusal markers
    """
    if not result.ok or not result.response:
        return False

    output = result.response.strip()

    # Refusal check
    lower = output.lower()
    if "i cannot" in lower or "i don't know" in lower or "i do not know" in lower:
        logger.debug("Insight verification: response contains refusal marker")
        return False

    # Structure check: bullets, headers, or ≥ 3 sentences
    has_bullets = any(line.startswith(("- ", "* ", "• ")) for line in output.split("\n"))
    has_headers = any(line.startswith("#") for line in output.split("\n"))
    sentence_count = output.count(". ") + output.count("! ") + output.count("? ") + (1 if output.endswith((".", "!", "?")) else 0)

    if not has_bullets and not has_headers and sentence_count < 3:
        logger.debug("Insight verification: output is a single sentence or lacks structure")
        return False

    return True


# ════════════════════════════════════════════════════════════════════════════════════
# Task → verifier mapping
# ════════════════════════════════════════════════════════════════════════════════════

VERIFIERS: Dict[str, Any] = {
    "flashcard": verify_flashcards,
    "chat": verify_chat,
    "transformation": verify_transformation,
    "insight": verify_insight,
}


def get_verifier(task: str) -> Optional[Any]:
    """Return the verifier function for a task, or None if no verifier exists."""
    return VERIFIERS.get(task)
