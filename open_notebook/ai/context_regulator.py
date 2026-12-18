"""
Token-Rate & Context Budget Regulator for Option B.

Sits between callers (Chat, Flashcards, Courses, Transformations) and
routing.py, consuming the ProviderConfig envelope from Option A to select
the right artifact tier and chunking strategy for each provider.

Three zero-LLM-cost tiers are consumed from SourceArtifacts:
  - raw.md:          Full normalized markdown with chunk anchors
  - dense_facts.md:  Extractive compression (~25-30% of raw) with [c_001] refs
  - hierarchical_summary.md: Structural outline (~8-10% of raw)

Regulation strategy (tiered, zero-LLM first):
  1. Fit check: compute total payload chars (system + history + source + query)
  2. If fits under provider.max_single_turn_chars → send raw.md
  3. If exceeds cap → swap non-active sources to dense_facts.md + top-K BM25 chunks
  4. If still exceeds cap:
       - requires_single_shot=False AND supports_multi_turn_ingestion=True
         → slice into <=35,000-char ACK ingestion turns
       - requires_single_shot=True → escalate to hierarchical_summary.md +
         top-K chunks, or let filter_candidates_by_context_fit() route to
         NVIDIA NIM (1M context)
  5. Rolling history compaction for Google AI Mode Temporary Threads
     (session_ttl_hours expiry or rolling window overflow)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from open_notebook.ai.providers import PROVIDER_METADATA, PROVIDER_OLLAMA

# ── Constants ──────────────────────────────────────────────────────────────

# Hardcoded defaults (Commit 18 behavior). Live overrides are read from
# runtime settings at the point of use via get_runtime_settings_sync().
ACK_CHUNK_CHARS = 35_000      # Max chars per ACK ingestion turn
BM25_TOP_K = 5                # Top-K chunks to retrieve per source
ROLLING_HISTORY_TURNS = 4     # Last N raw turns to keep in compaction
BM25_K1 = 1.2                 # BM25 term saturation
BM25_B = 0.75                 # BM25 length normalization


# ── BM25 (zero-dependency) ─────────────────────────────────────────────────


def _tokenize(text: str) -> List[str]:
    """Simple whitespace/punctuation tokenizer."""
    return [t.lower() for t in re.findall(r"\b\w+\b", text)]


def _bm25_scores(query: str, documents: List[str]) -> List[float]:
    """Compute BM25 scores for query against each document.

    Returns a list of scores aligned with documents.
    """
    if not documents or not query.strip():
        return [0.0] * len(documents)

    query_terms = _tokenize(query)
    if not query_terms:
        return [0.0] * len(documents)

    N = len(documents)
    doc_tokens = [_tokenize(d) for d in documents]
    doc_lens = [len(t) for t in doc_tokens]
    avgdl = sum(doc_lens) / N if N > 0 else 0

    # Document frequency for each query term
    df: Dict[str, int] = {}
    for term in query_terms:
        df[term] = sum(1 for dt in doc_tokens if term in dt)

    # Term frequency per document
    scores: List[float] = []
    for dt, dl in zip(doc_tokens, doc_lens):
        score = 0.0
        tf: Dict[str, int] = {}
        for t in dt:
            tf[t] = tf.get(t, 0) + 1
        for term in query_terms:
            if term not in tf:
                continue
            idf = math.log((N - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
            numerator = tf[term] * (BM25_K1 + 1.0)
            denominator = tf[term] + BM25_K1 * (1.0 - BM25_B + BM25_B * (dl / avgdl if avgdl > 0 else 1.0))
            score += idf * (numerator / denominator if denominator > 0 else 0.0)
        scores.append(score)

    return scores


# ── Data structures ───────────────────────────────────────────────────────


@dataclass
class SourceTierSelection:
    """Which artifact tier to use for a source, and how much of it."""

    source_id: str
    tier: str  # "raw", "dense_facts", "hierarchical_summary", "bm25_chunks"
    text: str
    char_count: int
    chunk_ids: List[str] = field(default_factory=list)


@dataclass
class ContextBudget:
    """Result of context budget regulation.

    Tells the caller exactly what to send to the provider.
    """

    provider_id: str
    model_id: str
    payload_text: str
    payload_chars: int
    artifact_tiers: Dict[str, SourceTierSelection] = field(default_factory=dict)
    chunked_ingestion: bool = False
    ack_chunk_size: int = ACK_CHUNK_CHARS
    ack_chunks: List[str] = field(default_factory=list)
    requires_single_shot: bool = False
    escalated_to_nvidia: bool = False
    reason: str = ""


class ContextRegulator:
    """Regulates token rate across providers using multi-resolution artifacts."""

    def __init__(self, source_artifacts: Dict[str, Dict[str, str]]):
        """source_artifacts: {source_id: {"raw": ..., "dense_facts": ..., "hierarchical_summary": ...}}"""
        self.source_artifacts = source_artifacts

    # ── Public API ──────────────────────────────────────────────────────

    def regulate(
        self,
        provider_id: str,
        system_prompt: str,
        history_text: str,
        user_query: str,
        active_source_ids: Optional[List[str]] = None,
        requires_single_shot: bool = False,
    ) -> ContextBudget:
        """Select the right artifact tier and chunking for a provider.

        Args:
            provider_id: Target provider (must be in PROVIDER_METADATA)
            system_prompt: System instructions
            history_text: Compacted conversation history
            user_query: The user's current query
            active_source_ids: Source IDs marked as "active" (get raw tier first)
            requires_single_shot: True if the task cannot tolerate chunking
                (e.g. structured JSON extraction). False for chat/Q&A.

        Returns:
            ContextBudget with payload_text and tier selections.
        """
        spec = PROVIDER_METADATA.get(provider_id)
        if not spec:
            raise ValueError(f"Unknown provider: {provider_id}")

        active_source_ids = active_source_ids or []
        max_single_turn = spec.max_single_turn_chars
        # Commit 18: deepseek_max_single_turn_chars override from runtime
        # settings (falls back to ProviderConfig default).
        if provider_id == "deepseek-web":
            try:
                from open_notebook.services.runtime_settings import (
                    get_runtime_settings_sync,
                )

                _ds_override = (
                    get_runtime_settings_sync().deepseek_max_single_turn_chars
                )
                if _ds_override:
                    max_single_turn = _ds_override
            except Exception:  # noqa: BLE001
                pass

        # Commit 18: live ack chunk size and rolling history turns from
        # runtime settings (fall back to hardcoded defaults).
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            _rs = get_runtime_settings_sync()
            ack_chunk_chars = _rs.ack_chunk_chars
        except Exception:  # noqa: BLE001
            ack_chunk_chars = ACK_CHUNK_CHARS

        # ── Commit 19: graceful degradation for small local models ──
        # llama3.2:3b and smaller cannot effectively use >~3,000 chars of
        # context on 3GB RAM devices. Day 7 testing showed Turns 5+ ballooning
        # to 121s timeouts when payload exceeded ~3,000 chars with llama3.2:3b.
        # Use a size threshold (~3,000 chars) instead of unconditionally skipping
        # raw tier: small payloads keep raw.md fidelity; larger payloads get
        # dense_facts compression. The 3,000 number is derived from the Day 7
        # 10-turn smoke test where >~3,000 chars triggered timeouts on the
        # 3GB SD439 device — it's a safety margin, not a hard limit. A user
        # asking "summarize this 500-word note" (~3,200 chars) gets dense_facts;
        # a 200-word note (~2,500 chars) keeps raw.md.
        SMALL_MODEL_CHAR_CAP = 3000
        _is_small_local_model = (
            provider_id == PROVIDER_OLLAMA
            and any(
                size in (spec.default_model or provider_id)
                for size in (":1b", ":3b", ":7b")
            )
        )
        if _is_small_local_model:
            # Try raw tier first — small payloads preserve fidelity.
            tier_map: Dict[str, str] = {
                sid: "raw" for sid in self.source_artifacts.keys()
            }
            payload = self._build_payload(
                system_prompt, history_text, user_query,
                tier_map, list(self.source_artifacts.keys()),
            )
            payload_chars = len(payload)

            if payload_chars <= SMALL_MODEL_CHAR_CAP:
                return self._build_budget(
                    provider_id, spec, payload, payload_chars, tier_map,
                    requires_single_shot,
                    "small local model: raw tier (payload under ~3,000 char cap)",
                )

            # Payload too large for raw — compress with dense_facts.
            tier_map = {sid: "dense_facts" for sid in self.source_artifacts.keys()}
            payload = self._build_payload(
                system_prompt, history_text, user_query,
                tier_map, list(self.source_artifacts.keys()),
            )
            payload_chars = len(payload)

            if max_single_turn is None or payload_chars <= max_single_turn:
                return self._build_budget(
                    provider_id, spec, payload, payload_chars, tier_map,
                    requires_single_shot,
                    "small local model: dense_facts for all sources (graceful degradation)",
                )

            # If even dense_facts exceeds cap, escalate to hierarchical_summary
            tier_map = {sid: "hierarchical_summary" for sid in self.source_artifacts.keys()}
            payload = self._build_payload(
                system_prompt, history_text, user_query,
                tier_map, list(self.source_artifacts.keys()),
            )
            payload_chars = len(payload)

            if max_single_turn is None or payload_chars <= max_single_turn:
                return self._build_budget(
                    provider_id, spec, payload, payload_chars, tier_map,
                    requires_single_shot,
                    "small local model: hierarchical_summary for all sources",
                )

            # Last resort: escalate to NVIDIA NIM (1M context)
            return ContextBudget(
                provider_id="nvidia",
                model_id=PROVIDER_METADATA["nvidia"].default_model or "nvidia/nemotron-3.5-super-vl-120b-a12b",
                payload_text=payload,
                payload_chars=payload_chars,
                artifact_tiers={},
                requires_single_shot=True,
                escalated_to_nvidia=True,
                reason=(
                    f"Payload {payload_chars} chars exceeds all caps even at "
                    f"hierarchical_summary for small local model {spec.default_model}; "
                    f"escalated to NVIDIA NIM"
                ),
            )

        # ── Step 1: Try raw.md for all sources ─────────────────────────
        payload = self._build_payload(
            system_prompt, history_text, user_query,
            {sid: "raw" for sid in active_source_ids},
            list(self.source_artifacts.keys()),
        )
        payload_chars = len(payload)

        if max_single_turn is None or payload_chars <= max_single_turn:
            return ContextBudget(
                provider_id=provider_id,
                model_id=spec.default_model or provider_id,
                payload_text=payload,
                payload_chars=payload_chars,
                artifact_tiers={sid: SourceTierSelection(
                    source_id=sid, tier="raw",
                    text=self.source_artifacts.get(sid, {}).get("raw", ""),
                    char_count=len(self.source_artifacts.get(sid, {}).get("raw", "")),
                ) for sid in active_source_ids if sid in self.source_artifacts},
                requires_single_shot=requires_single_shot,
                reason=f"raw tier fits within {provider_id} cap ({payload_chars} <= {max_single_turn or 'unlimited'} chars)",
            )

        # ── Step 2: Swap non-active sources to dense_facts ─────────────
        tier_map: Dict[str, str] = {}
        for sid in active_source_ids:
            tier_map[sid] = "raw"
        for sid in self.source_artifacts.keys():
            if sid not in tier_map:
                tier_map[sid] = "dense_facts"

        payload = self._build_payload(
            system_prompt, history_text, user_query,
            tier_map, list(self.source_artifacts.keys()),
        )
        payload_chars = len(payload)

        if max_single_turn is None or payload_chars <= max_single_turn:
            return self._build_budget(
                provider_id, spec, payload, payload_chars, tier_map,
                requires_single_shot,
                "dense_facts for non-active sources fits cap",
            )

        # ── Step 3: Still exceeds cap ──
        if requires_single_shot:
            # Try hierarchical_summary + BM25 chunks
            for sid in self.source_artifacts.keys():
                tier_map[sid] = "hierarchical_summary"

            # Add BM25 top-K chunks from raw for query-relevant content
            bm25_additions: Dict[str, str] = {}
            for sid, artifacts in self.source_artifacts.items():
                raw = artifacts.get("raw", "")
                if not raw:
                    continue
                chunks = self._split_raw_into_chunks(raw)
                if not chunks:
                    continue
                scores = _bm25_scores(user_query, chunks)
                top_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:BM25_TOP_K]
                selected = [chunks[i] for i in sorted(top_indices)]
                bm25_additions[sid] = "\n\n".join(selected)

            payload = self._build_payload(
                system_prompt, history_text, user_query,
                tier_map, list(self.source_artifacts.keys()),
                bm25_additions=bm25_additions,
            )
            payload_chars = len(payload)

            if max_single_turn is None or payload_chars <= max_single_turn:
                return self._build_budget(
                    provider_id, spec, payload, payload_chars, tier_map,
                    requires_single_shot,
                    "hierarchical_summary + BM25 chunks fits cap",
                )

            # Escalate to NVIDIA NIM (1M context, single-shot)
            return ContextBudget(
                provider_id="nvidia",
                model_id=PROVIDER_METADATA["nvidia"].default_model or "nvidia/nemotron-3.5-super-vl-120b-a12b",
                payload_text=payload,
                payload_chars=payload_chars,
                artifact_tiers={},
                requires_single_shot=True,
                escalated_to_nvidia=True,
                reason=(
                    f"Payload {payload_chars} chars exceeds all single-turn caps "
                    f"except NVIDIA NIM (1M context); escalated for single-shot delivery"
                ),
            )

        # requires_single_shot=False + supports_multi_turn_ingestion → ACK chunks
        if spec.supports_multi_turn_ingestion:
            # Build full payload then slice into <=ACK_CHUNK_CHARS turns
            full_payload = self._build_payload(
                system_prompt, history_text, user_query,
                {sid: "raw" for sid in active_source_ids},
                list(self.source_artifacts.keys()),
            )
            ack_chunks = self._slice_into_ack_turns(full_payload)
            return ContextBudget(
                provider_id=provider_id,
                model_id=spec.default_model or provider_id,
                payload_text=ack_chunks[0] if ack_chunks else "",
                payload_chars=len(ack_chunks[0]) if ack_chunks else 0,
                artifact_tiers={sid: SourceTierSelection(
                    source_id=sid, tier="raw",
                    text=self.source_artifacts.get(sid, {}).get("raw", ""),
                    char_count=len(self.source_artifacts.get(sid, {}).get("raw", "")),
                ) for sid in active_source_ids if sid in self.source_artifacts},
                chunked_ingestion=True,
                ack_chunk_size=ack_chunk_chars,
                ack_chunks=ack_chunks,
                requires_single_shot=False,
                reason=(
                    f"Payload {len(full_payload)} chars sliced into "
                    f"{len(ack_chunks)} ACK turns of {ack_chunk_chars} chars each "
                    f"for multi-turn ingestion on {provider_id}"
                ),
            )

        # Fallback: try dense_facts for ALL sources (even active ones)
        tier_map = {sid: "dense_facts" for sid in self.source_artifacts.keys()}
        payload = self._build_payload(
            system_prompt, history_text, user_query,
            tier_map, list(self.source_artifacts.keys()),
        )
        payload_chars = len(payload)

        if max_single_turn is None or payload_chars <= max_single_turn:
            return self._build_budget(
                provider_id, spec, payload, payload_chars, tier_map,
                requires_single_shot,
                "all-dense_facts fits cap",
            )

        # Last resort: escalate to NVIDIA NIM for single-shot
        return ContextBudget(
            provider_id="nvidia",
            model_id=PROVIDER_METADATA["nvidia"].default_model or "nvidia/nemotron-3.5-super-vl-120b-a12b",
            payload_text=payload,
            payload_chars=payload_chars,
            artifact_tiers={},
            requires_single_shot=True,
            escalated_to_nvidia=True,
            reason=(
                f"Payload {payload_chars} chars exceeds all provider caps; "
                f"escalated to NVIDIA NIM (1M context) for single-shot delivery"
            ),
        )

    def compact_rolling_history(
        self,
        history_text: str,
        session_ttl_hours: Optional[int],
        last_used_at: Optional[datetime],
        hierarchical_summary: Optional[str] = None,
    ) -> Tuple[str, bool]:
        """Compact rolling history for Google AI Mode Temporary Threads.

        When session_ttl_hours expires or rolling history exceeds the target
        window, reconstructs:
            [hierarchical_summary.md + compacted_turn_decisions + last 4 raw turns + new query]

        Returns (compacted_text, was_compacted).
        """
        # Commit 18: live rolling_history_turns override from runtime settings
        # (falls back to ROLLING_HISTORY_TURNS default). Read once so both the
        # TTL and size-overflow paths share the same value.
        try:
            from open_notebook.services.runtime_settings import (
                get_runtime_settings_sync,
            )

            rolling_history_turns = get_runtime_settings_sync().rolling_history_turns
        except Exception:  # noqa: BLE001
            rolling_history_turns = ROLLING_HISTORY_TURNS

        # Check TTL expiry
        if session_ttl_hours and last_used_at:
            ttl_delta = timedelta(hours=session_ttl_hours)
            if datetime.now(timezone.utc) - last_used_at > ttl_delta:
                # Full reset: keep only summary + last few turns
                parts: List[str] = []
                if hierarchical_summary:
                    parts.append(hierarchical_summary)
                if history_text:
                    turns = self._split_into_turns(history_text)
                    recent = turns[-rolling_history_turns:]
                    parts.extend(recent)
                return "\n\n".join(parts), True

        # Check size overflow (rolling window = 30K chars for Google AI Mode)
        if len(history_text) > 30_000:
            parts: List[str] = []
            if hierarchical_summary:
                parts.append(hierarchical_summary)
            turns = self._split_into_turns(history_text)
            recent = turns[-rolling_history_turns:]
            parts.extend(recent)
            return "\n\n".join(parts), True

        return history_text, False

    # ── Internal helpers ──────────────────────────────────────────────

    def _build_payload(
        self,
        system_prompt: str,
        history_text: str,
        user_query: str,
        tier_map: Dict[str, str],
        source_ids: List[str],
        bm25_additions: Optional[Dict[str, str]] = None,
    ) -> str:
        """Build the full payload text from system + history + sources + query."""
        parts: List[str] = []

        if system_prompt:
            parts.append(f"System: {system_prompt}")

        if history_text:
            parts.append(f"Conversation History:\n{history_text}")

        for sid in source_ids:
            artifacts = self.source_artifacts.get(sid, {})
            tier = tier_map.get(sid, "dense_facts")

            if tier == "raw" and artifacts.get("raw"):
                parts.append(f"\n--- Source: {sid} (raw) ---\n{artifacts['raw']}")
            elif tier == "dense_facts" and artifacts.get("dense_facts"):
                parts.append(f"\n--- Source: {sid} (dense facts) ---\n{artifacts['dense_facts']}")
            elif tier == "hierarchical_summary" and artifacts.get("hierarchical_summary"):
                parts.append(f"\n--- Source: {sid} (summary) ---\n{artifacts['hierarchical_summary']}")

            # Add BM25 chunk additions if provided
            if bm25_additions and sid in bm25_additions:
                parts.append(f"\n--- Source: {sid} (query-relevant chunks) ---\n{bm25_additions[sid]}")

        parts.append(f"\nUser Query: {user_query}")

        return "\n".join(parts)

    def _build_budget(
        self,
        provider_id: str,
        spec: Any,
        payload: str,
        payload_chars: int,
        tier_map: Dict[str, str],
        requires_single_shot: bool,
        reason: str,
    ) -> ContextBudget:
        artifact_tiers: Dict[str, SourceTierSelection] = {}
        for sid, tier in tier_map.items():
            artifacts = self.source_artifacts.get(sid, {})
            text = ""
            if tier == "raw":
                text = artifacts.get("raw", "")
            elif tier == "dense_facts":
                text = artifacts.get("dense_facts", "")
            elif tier == "hierarchical_summary":
                text = artifacts.get("hierarchical_summary", "")
            artifact_tiers[sid] = SourceTierSelection(
                source_id=sid, tier=tier, text=text, char_count=len(text),
            )

        return ContextBudget(
            provider_id=provider_id,
            model_id=spec.default_model or provider_id,
            payload_text=payload,
            payload_chars=payload_chars,
            artifact_tiers=artifact_tiers,
            requires_single_shot=requires_single_shot,
            reason=reason,
        )

    def _split_raw_into_chunks(self, raw_text: str) -> List[str]:
        """Split raw.md into chunks at paragraph boundaries for BM25."""
        paragraphs = re.split(r"\n\s*\n", raw_text)
        return [p.strip() for p in paragraphs if p.strip()]

    def _slice_into_ack_turns(self, full_payload: str) -> List[str]:
        """Slice a full payload into <=ACK_CHUNK_CHARS ACK ingestion turns.

        Each turn (except the first) starts with "CONTINUES PART N/M".
        The last turn ends with "END OF SOURCE — answer the user query."

        Prefix overhead is reserved so no chunk exceeds ACK_CHUNK_CHARS.
        """
        if len(full_payload) <= ACK_CHUNK_CHARS:
            return [full_payload]

        # Reserve space for part prefixes: "[PART 1/7] " (~10 chars) and
        # "(CONTINUES)\n" (~13 chars) for continuation chunks.
        prefix_overhead = 32
        effective_chunk_size = ACK_CHUNK_CHARS - prefix_overhead

        chunks: List[str] = []
        remaining = full_payload
        total = math.ceil(len(full_payload) / effective_chunk_size)
        part = 1

        while remaining:
            if len(remaining) <= effective_chunk_size:
                # Last chunk
                if part > 1:
                    chunks.append(f"{remaining}\n\nEND OF SOURCE — answer the user query.")
                else:
                    chunks.append(remaining)
                break

            # Find a good split point (paragraph boundary) near effective_chunk_size
            split_at = effective_chunk_size
            # Look for paragraph boundary within 2000 chars of the split point
            search_start = max(0, effective_chunk_size - 2000)
            search_window = remaining[search_start:effective_chunk_size + 2000]
            para_match = re.search(r"\n\n", search_window)
            if para_match:
                split_at = search_start + para_match.start()

            chunk = remaining[:split_at].strip()
            remaining = remaining[split_at:].strip()

            if part == 1:
                chunks.append(f"[PART {part}/{total}] {chunk}")
            else:
                chunks.append(f"[PART {part}/{total}] (CONTINUES)\n{chunk}")

            part += 1

        return chunks

    def _split_into_turns(self, history_text: str) -> List[str]:
        """Split conversation history into turns for compaction."""
        # Split on common turn delimiters
        turns = re.split(r"\n(?=User:|Assistant:|System:)", history_text)
        return [t.strip() for t in turns if t.strip()]
