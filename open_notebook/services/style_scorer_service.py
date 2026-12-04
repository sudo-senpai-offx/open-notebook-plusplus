"""
Hybrid local stylometric + regulated style scorer service (Commit 16).

Scoring is zero-cost by default:
* Deterministic local stylometrics (sentence length variance, lexical
  diversity, readability, passive/active ratio, punctuation cadence,
  n-gram/vocabulary overlap) run with zero LLM calls.
* A single-shot regulated LLM rubric pass
  (send_via_regulated_pipeline(requires_single_shot=True)) handles
  semantic/tone evaluation against the profile's reference exemplars.
* Strict Pydantic output (StyleScoreOutput) with one targeted repair retry
  on validation failure, mirroring the podcast script service (Commit 10)
  and storytelling engine (Commit 14) patterns.
"""

from __future__ import annotations

import re
import statistics
import string
import time as _time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from open_notebook.ai.regulated_pipeline import send_via_regulated_pipeline
from open_notebook.database.repository import repo_create, repo_query, repo_update
from open_notebook.domain.style import (
    StyleProfile,
    StyleScoreOutput,
    StyleScoreRun,
    StylometricFingerprint,
)
from open_notebook.exceptions import InvalidInputError, NotFoundError

# ── Deterministic stylometrics (zero-cost, no LLM) ───────────────────────

_SENTENCE_SPLIT = re.compile(r"[.!?]+(?:\s|$)")
_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_PASSIVE_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|being|get|got)\s+[A-Za-z]+ed\b"
)
_NGRAM_RE = re.compile(r"[A-Za-z0-9]+")


def _split_sentences(text: str) -> List[str]:
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text) if p.strip()]
    return parts


def _split_words(text: str) -> List[str]:
    return _WORD_RE.findall(text.lower())


def _count_syllables(word: str) -> int:
    """Rough English syllable count (heuristic, good enough for readability)."""
    word = word.lower().strip(string.punctuation)
    if not word:
        return 0
    if len(word) <= 3:
        return 1
    word = re.sub(r"e$", "", word)
    groups = re.findall(r"[aeiouy]+", word)
    return max(1, len(groups))


def compute_stylometric_fingerprint(texts: List[str]) -> StylometricFingerprint:
    """Compute a deterministic stylometric fingerprint from one or more texts.

    Zero LLM cost. Returns aggregate metrics across all input texts joined
    into a single corpus.
    """
    corpus = "\n".join(t for t in texts if t)
    if not corpus.strip():
        return StylometricFingerprint()

    sentences = _split_sentences(corpus)
    words = _split_words(corpus)
    num_sentences = max(1, len(sentences))
    num_words = max(1, len(words))

    # Sentence length (words per sentence) stats.
    sentence_lengths = [len(_split_words(s)) for s in sentences if s.strip()]
    sentence_lengths = [length for length in sentence_lengths if length > 0] or [0]
    sent_mean = statistics.mean(sentence_lengths)
    sent_std = statistics.pstdev(sentence_lengths) if len(sentence_lengths) > 1 else 0.0

    # Lexical diversity: type-token ratio.
    unique_words = set(words)
    ttr = len(unique_words) / num_words

    # Readability: Flesch-Kincaid grade level.
    total_syllables = sum(_count_syllables(w) for w in words)
    fk_grade = (
        0.39 * (num_words / num_sentences)
        + 11.8 * (total_syllables / num_words)
        - 15.59
    )
    fk_grade = max(0.0, round(fk_grade, 1))

    # Passive/active ratio: passive-ish constructions / total sentences.
    passive_matches = len(_PASSIVE_RE.findall(corpus))
    passive_ratio = passive_matches / num_sentences

    # Punctuation cadence: share of each mark per 100 words.
    punct_counts: Dict[str, int] = {}
    for ch in corpus:
        if ch in string.punctuation:
            punct_counts[ch] = punct_counts.get(ch, 0) + 1
    punct_dist = {
        mark: round(count / num_words * 100, 2)
        for mark, count in sorted(punct_counts.items())
    }

    # Character-level 4-grams as a style signature.
    clean_chars = "".join(c for c in corpus.lower() if c.isalnum())
    ngrams: Dict[str, int] = {}
    for i in range(len(clean_chars) - 3):
        gram = clean_chars[i : i + 4]
        ngrams[gram] = ngrams.get(gram, 0) + 1
    top_ngrams = [
        g for g, _ in sorted(ngrams.items(), key=lambda kv: kv[1], reverse=True)[:20]
    ]

    return StylometricFingerprint(
        sentence_length_mean=round(sent_mean, 2),
        sentence_length_std=round(sent_std, 2),
        type_token_ratio=round(ttr, 4),
        flesch_kincaid_grade=fk_grade,
        passive_voice_ratio=round(passive_ratio, 4),
        punctuation_distribution=punct_dist,
        top_ngrams=top_ngrams,
    )


def _fingerprint_to_vector(fp: StylometricFingerprint) -> List[float]:
    """Flatten a fingerprint into a comparable numeric vector."""
    return [
        fp.sentence_length_mean,
        fp.sentence_length_std,
        fp.type_token_ratio,
        fp.flesch_kincaid_grade,
        fp.passive_voice_ratio,
    ] + sorted(fp.punctuation_distribution.values())


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def compare_fingerprints(
    draft: StylometricFingerprint, baseline: StylometricFingerprint
) -> Dict[str, float]:
    """Compare a draft fingerprint to a baseline fingerprint.

    Returns per-dimension delta scores (0-100): how close the draft is to
    the baseline on each deterministic metric. 100 = exact match.
    """
    draft_vec = _fingerprint_to_vector(draft)
    base_vec = _fingerprint_to_vector(baseline)
    overall_sim = _cosine_similarity(draft_vec, base_vec)

    # Per-metric closeness (100 - normalized abs diff, clamped 0-100).
    def closeness(dv: float, bv: float, scale: float) -> float:
        if bv == 0:
            return 100.0 if dv == 0 else 0.0
        diff = abs(dv - bv) / max(abs(bv), scale)
        return max(0.0, min(100.0, 100.0 * (1.0 - diff)))

    return {
        "sentence_length": closeness(
            draft.sentence_length_mean, baseline.sentence_length_mean, 5.0
        ),
        "sentence_variance": closeness(
            draft.sentence_length_std, baseline.sentence_length_std, 3.0
        ),
        "lexical_diversity": closeness(
            draft.type_token_ratio, baseline.type_token_ratio, 0.1
        ),
        "readability": closeness(
            draft.flesch_kincaid_grade, baseline.flesch_kincaid_grade, 2.0
        ),
        "passive_voice": closeness(
            draft.passive_voice_ratio, baseline.passive_voice_ratio, 0.05
        ),
        "overall_style_similarity": round(overall_sim * 100, 1),
    }


def _ngram_overlap(draft_texts: List[str], reference_texts: List[str]) -> float:
    """Jaccard overlap of character 4-grams between draft and references."""
    def grams(text: str) -> set:
        clean = "".join(c for c in text.lower() if c.isalnum())
        return {clean[i : i + 4] for i in range(len(clean) - 3)}

    draft_grams: set = set()
    for t in draft_texts:
        draft_grams |= grams(t)
    ref_grams: set = set()
    for t in reference_texts:
        ref_grams |= grams(t)

    if not draft_grams or not ref_grams:
        return 0.0
    inter = draft_grams & ref_grams
    union = draft_grams | ref_grams
    return round(len(inter) / len(union), 4)


# ── Regulated single-shot LLM rubric pass ────────────────────────────────

def _strip_markdown_fences(text: str) -> str:
    """Strip ```json / ``` markdown fences from a model response."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        start = 1
        end = start
        while end < len(lines) and not lines[end].strip().startswith("```"):
            end += 1
        if end < len(lines):
            return "\n".join(lines[start:end]).strip()
    first_brace = text.find("{")
    first_bracket = text.find("[")
    first = -1
    if first_brace != -1 and first_bracket != -1:
        first = min(first_brace, first_bracket)
    elif first_brace != -1:
        first = first_brace
    elif first_bracket != -1:
        first = first_bracket
    if first != -1:
        last = max(text.rfind("}"), text.rfind("]"))
        if last > first:
            return text[first : last + 1]
    return text


async def _score_rubric_single_shot(
    profile: StyleProfile,
    draft_text: str,
) -> Tuple[Dict[str, Any], Optional[str], Optional[int]]:
    """Single-shot regulated LLM rubric evaluation against a style profile.

    Returns (rubric_dict, provider_used, latency_ms). Uses
    send_via_regulated_pipeline(requires_single_shot=True) so the call runs on
    zero-cost providers within single-turn limits. Strict Pydantic output with
    one targeted repair retry on validation failure.
    """
    references_blob = "\n\n".join(
        f"EXEMPLAR {i+1}:\n{t[:1500]}"
        for i, t in enumerate(profile.reference_texts[:3])
    )

    system_prompt = (
        "You are a rigorous style evaluator. Compare a draft against a set of "
        "reference writing samples (exemplars) that define a target style. "
        "Score the draft on each requested rubric dimension (0-100), compute an "
        "overall weighted score, write a short rationale, and list concrete "
        "rewrite suggestions. Output ONLY JSON matching the required schema. "
        "No markdown fences, no prose outside the JSON."
    )
    user_prompt = (
        f"Reference exemplars (target style):\n{references_blob}\n\n"
        f"Rubric dimensions to score: {', '.join(profile.rubric_dimensions)}\n\n"
        f"Draft to score:\n{draft_text[:4000]}\n\n"
        f"Return JSON with keys: dimension_scores (dict name->0-100), "
        f"overall_score (0-100), rationale (string), rewrite_suggestions (list of strings)."
    )

    start_ms = _time.monotonic()
    result = await send_via_regulated_pipeline(
        message=user_prompt,
        system_prompt=system_prompt,
        artifact_tier="dense_facts",
        chain_ids=None,
    )
    latency_ms = int((_time.monotonic() - start_ms) * 1000)

    if not result.ok:
        raise RuntimeError(
            f"Provider {result.used_provider or 'unknown'} error: "
            f"{result.error or 'All providers failed'}"
        )

    cleaned = _strip_markdown_fences(result.response or "")

    last_error: Optional[str] = None
    parsed: Optional[StyleScoreOutput] = None
    for attempt in range(2):
        try:
            parsed = StyleScoreOutput.model_validate_json(cleaned)
            break
        except Exception as exc:  # noqa: BLE001 (Pydantic ValidationError)
            last_error = str(exc)
            if attempt == 0:
                repair_prompt = (
                    f"{user_prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION:\n{cleaned}\n\n"
                    f"VALIDATION ERRORS:\n{last_error}\n\n"
                    f"Re-issue a corrected response matching the required JSON schema only."
                )
                try:
                    repair_result = await send_via_regulated_pipeline(
                        message=repair_prompt,
                        system_prompt=system_prompt,
                        artifact_tier="dense_facts",
                        chain_ids=None,
                    )
                except Exception:  # noqa: BLE001
                    break
                if repair_result.ok and repair_result.response:
                    cleaned = _strip_markdown_fences(repair_result.response)
                    continue
                break

    if parsed is None:
        raise ValueError(f"Failed to validate style score output: {last_error}")

    rubric_dict = parsed.model_dump()
    return rubric_dict, result.used_provider, latency_ms


# ── Service ──────────────────────────────────────────────────────────────

class StyleScorerService:
    """Hybrid stylometric + regulated style scoring service."""

    # ── Profile CRUD ─────────────────────────────────────────────────

    @classmethod
    async def create_profile(
        cls,
        *,
        user_id: str,
        name: str,
        reference_texts: List[str],
        rubric_dimensions: Optional[List[str]] = None,
        description: Optional[str] = None,
    ) -> StyleProfile:
        """Create a style profile and compute its deterministic baseline
        fingerprint from the reference exemplars."""
        if not reference_texts:
            raise InvalidInputError("reference_texts must not be empty")
        if not any(t.strip() for t in reference_texts):
            raise InvalidInputError("at least one reference text must be non-empty")

        baseline = compute_stylometric_fingerprint(reference_texts)
        profile = StyleProfile(
            user_id=user_id,
            name=name,
            description=description,
            reference_texts=reference_texts,
            baseline_fingerprint=baseline,
            rubric_dimensions=rubric_dimensions or [
                "tone_match",
                "vocabulary_alignment",
                "sentence_rhythm",
                "passive_voice",
                "readability",
                "punctuation_cadence",
            ],
        )
        result = await repo_create(
            "style_profile",
            profile.model_dump(exclude={"id", "created", "updated"}),
        )
        profile.id = str(result.get("id")) if result.get("id") else None
        return profile

    @classmethod
    async def get_profile(cls, profile_id: str) -> StyleProfile:
        row = await cls._fetch_row("style_profile", profile_id)
        if not row:
            raise NotFoundError(f"Style profile {profile_id} not found")
        return StyleProfile(**row)

    @classmethod
    async def list_profiles(cls, user_id: str) -> List[StyleProfile]:
        rows = await repo_query(
            "SELECT * FROM style_profile WHERE user_id = $user_id ORDER BY created DESC",
            {"user_id": user_id},
        )
        return [StyleProfile(**row) for row in rows]

    @classmethod
    async def calibrate_profile(
        cls,
        profile_id: str,
        *,
        exemplar_texts: List[str],
        rubric_dimensions: Optional[List[str]] = None,
    ) -> StyleProfile:
        """Re-calibrate a profile: replace reference texts and recompute the
        deterministic baseline fingerprint."""
        if not exemplar_texts or not any(t.strip() for t in exemplar_texts):
            raise InvalidInputError("at least one non-empty exemplar text required")

        profile = await cls.get_profile(profile_id)
        profile.reference_texts = exemplar_texts
        profile.baseline_fingerprint = compute_stylometric_fingerprint(exemplar_texts)
        if rubric_dimensions is not None:
            profile.rubric_dimensions = rubric_dimensions
        profile.updated = datetime.now()
        await repo_update(
            "style_profile",
            profile.id,
            profile.model_dump(exclude={"id", "created"}),
        )
        return profile

    # ── Scoring ──────────────────────────────────────────────────────

    @classmethod
    async def score_draft(
        cls,
        *,
        profile_id: str,
        draft_text: str,
    ) -> StyleScoreRun:
        """Score a draft against a profile.

        Hybrid: deterministic local stylometric deltas (draft vs baseline)
        plus a single-shot regulated LLM rubric pass for semantic/tone
        evaluation. Returns a persisted StyleScoreRun.
        """
        profile = await cls.get_profile(profile_id)
        if not draft_text or not draft_text.strip():
            raise InvalidInputError("draft_text must not be empty")

        # Deterministic stylometrics on the draft.
        draft_metrics = compute_stylometric_fingerprint([draft_text])
        baseline = profile.baseline_fingerprint or StylometricFingerprint()

        # Draft vs baseline comparison (dimension closeness 0-100).
        comparison = compare_fingerprints(draft_metrics, baseline)

        # N-gram / vocabulary overlap vs references (vocab alignment signal).
        ngram_overlap = _ngram_overlap([draft_text], profile.reference_texts)
        comparison["vocabulary_overlap"] = ngram_overlap

        # Single-shot regulated LLM rubric (semantic/tone).
        rubric_dict, provider_used, latency_ms = await _score_rubric_single_shot(
            profile, draft_text
        )

        # Commit 18: live style_scorer_llm_weight override from runtime
        # settings (deterministic weight = 1.0 - llm_weight). Falls back to
        # 0.60 / 0.40 defaults.
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            _rs = get_runtime_settings_sync()
            llm_weight = float(_rs.style_scorer_llm_weight)
            det_weight = 1.0 - llm_weight
        except Exception:  # noqa: BLE001
            llm_weight = 0.60
            det_weight = 0.40

        # Combine: deterministic stylometric closeness + LLM rubric scores.
        dim_scores: Dict[str, float] = {}
        llm_dims = rubric_dict.get("dimension_scores", {}) or {}
        for dim in profile.rubric_dimensions:
            llm_score = float(llm_dims.get(dim, 50.0))
            det_score = float(comparison.get(dim, 50.0))
            # Weight: llm_weight LLM rubric (semantic/tone), det_weight
            # deterministic (style).
            dim_scores[dim] = round(llm_weight * llm_score + det_weight * det_score, 1)

        overall_llm = float(rubric_dict.get("overall_score", 50.0))
        overall_det = float(comparison.get("overall_style_similarity", 50.0))
        overall_score = round(
            llm_weight * overall_llm + det_weight * overall_det, 1
        )

        # Actionable rewrite deltas.
        rewrite_deltas = list(rubric_dict.get("rewrite_suggestions", []) or [])
        # Append deterministic deltas where the draft diverges from baseline.
        for dim, score in comparison.items():
            if score < 70.0 and dim != "overall_style_similarity":
                rewrite_deltas.append(
                    f"Bring {dim.replace('_', ' ')} closer to baseline "
                    f"(current style-closeness {score:.0f}/100)."
                )

        telemetry: Dict[str, Any] = {
            "provider_used": provider_used,
            "latency_ms": latency_ms,
            "input_chars": len(draft_text),
            "output_chars": len(rubric_dict.get("rationale", "")),
            "deterministic_only": False,
        }

        run = StyleScoreRun(
            profile_id=profile_id,
            draft_text=draft_text,
            overall_score=overall_score,
            dimension_scores=dim_scores,
            deterministic_metrics=draft_metrics,
            baseline_comparison=comparison,
            rubric_evaluation={
                "rationale": rubric_dict.get("rationale", ""),
                "dimension_scores": llm_dims,
                "overall_score": overall_llm,
                "rewrite_suggestions": rewrite_deltas,
            },
            rewrite_deltas=rewrite_deltas,
            telemetry=telemetry,
        )
        result = await repo_create(
            "style_score_run",
            run.model_dump(exclude={"id", "created"}),
        )
        run.id = str(result.get("id")) if result.get("id") else None
        return run

    # ── Runs ─────────────────────────────────────────────────────────

    @classmethod
    async def list_runs(cls, profile_id: str) -> List[StyleScoreRun]:
        rows = await repo_query(
            "SELECT * FROM style_score_run WHERE profile_id = $profile_id "
            "ORDER BY created DESC",
            {"profile_id": profile_id},
        )
        return [StyleScoreRun(**row) for row in rows]

    @classmethod
    async def get_run(cls, run_id: str) -> StyleScoreRun:
        row = await cls._fetch_row("style_score_run", run_id)
        if not row:
            raise NotFoundError(f"Style score run {run_id} not found")
        return StyleScoreRun(**row)

    # ── Helpers ──────────────────────────────────────────────────────

    @classmethod
    async def _fetch_row(cls, table: str, record_id: str) -> Optional[dict]:
        rows = await repo_query(
            f"SELECT * FROM {table} WHERE id = $id", {"id": record_id}
        )
        return rows[0] if rows else None
