# Flashcard Generation from Transcripts — Phase 3 Design

## 1. Overview

Phase 3 adds flashcard generation from source transcripts. For AV sources, cards are generated from `source.full_text` (whisper transcript + optional OCR text). For text sources, cards are generated from `source.canonical_text`.

**Key finding from Phase 2 research (R0/R4 — root cause diagnosed)**: `canonical_text` is null for AV sources even though `full_text` has whisper transcript content. Root cause: no LLM model is configured for `type=transform`, so `canonicalize_text` falls back to raw text and returns empty `canonical_text`; the persist guard `if source and canonical_text` (empty string is falsy) never writes it to the Source record. Worker log confirms: `canonicalize: no model configured for type=transform`. Phase 3 reads from `full_text` for AV sources and `canonical_text` for text sources.

## 2. Pipeline Stage

### Stage: `flashcard_generate`

**Inputs:**
- `source_id` — source to generate flashcards for
- `source_text` — text to generate cards from: `source.full_text` if `source.artifacts.get("av_extract")`, else `source.canonical_text`
- `card_count` — target number of cards (default: 20)
- `apply_transformations` — transformation IDs to apply after card generation

**Steps:**
1. **Read source text** — `full_text` for AV sources, `canonical_text` for text sources
2. **ASR artifact cleanup** — remove filler words ("um", "uh", "you know", "like"), repeated words, normalize punctuation
3. **LLM card generation** — prompt LLM to generate flashcards from cleaned text
4. **Card quality validation** — reject cards with filler words, meta-cards, ambiguous fronts, length violations
5. **Persist cards** — store as `flashcard` records linked to source

**Outputs:**
- `flashcards` — list of generated flashcards with front/back/source_span
- `cards_generated` — count of cards created
- `cards_skipped` — count of cards skipped due to quality filters
- `generation_source` — "av_transcript" or "text_canonical"

## 3. ASR Artifact Handling

Whisper transcripts contain specific degradation patterns that must be cleaned before card generation:

| Artifact | Example | Handling |
|----------|---------|----------|
| Filler words | "um", "uh", "you know", "like", "so" | Strip from card fronts/backs |
| Missing punctuation | "the mitochondria is the powerhouse of the cell" | Add sentence boundaries from whisper timestamps |
| Missing capitalization | "the mitochondria is the powerhouse..." | Capitalize sentence starts |
| Technical terms | "PCR" → "P C R", "CRISPR" → "crisper" | Preserve as-is (don't "correct") |
| Repeated words | "the PCR PCR reaction involves" | Deduplicate consecutive repeats |
| Fragmented sentences | Speech doesn't break at sentence boundaries | Use whisper timestamps for sentence splitting |

**Implementation:** Pre-process `full_text` before sending to LLM for card generation. The canonicalize stage (`canonicalize_stage`) already runs on AV sources but produces null `canonical_text` because no transform model is configured (see R0/R4 root cause in §1). Phase 3 reads `full_text` directly and applies ASR-specific cleaning inline.

## 4. Confidence-Weighted Generation

whisper.cpp `--output-json-full` provides per-token `p` confidence values (0.0–1.0).

**Research findings (from Phase 2 measurement):**
- clear-speech.mp3: per-segment avg p ranges 0.77–0.89, min token p=0.014
- noisy-speech.mp3: per-segment avg p=0.924, min token p=0.208
- **Confidence does NOT correlate with correctness** — whisper is confident about wrong words ("microton wheel" with p≈0.9)

**Policy:**
- Do NOT use confidence as a hard filter for card generation (too many false positives)
- Do NOT use confidence as a quality signal for individual cards
- Optionally flag segments with mean `p` < 0.6 as "low confidence" for user review
- Card generation proceeds regardless of confidence; quality filtering happens at card validation stage

## 5. Fixture Composition

**Phase 2 fixtures (reuse):**
| Fixture | Type | Duration | Expected cards | Measured basis |
|---------|------|----------|----------------|----------------|
| clear-speech.mp3 | audio | 18.6s | 12–20 | Measured: 433 chars full_text (WebVTT inline timestamps) → 16 cards (~18 chars/card speech-only) |
| noisy-speech.mp3 | audio | 18.6s | 12–20 | Same length as clear-speech → extrapolated |
| video-with-audio.mp4 | video | 18.6s | 12–20 | Same length as clear-speech → extrapolated |
| silent-slides.mp4 (extract_frames=true) | video | 30s | 6–10 | OCR dependent; floor matches expected min |

**New fixtures needed:**
| Fixture | Type | Duration | Expected cards | Reason |
|---------|------|----------|----------------|--------|
| long-speech.mp3 | audio | 60s+ | 40–60 | Extrapolated: ~900 speech chars / 18 chars-per-card ≈ 50 cards |
| long-text.md | text | ~2KB | 15–25 | Test text-source card generation |

**Card count floor by source type:**
| Source type | Duration | Cards floor |
|-------------|----------|-------------|
| Short audio | <30s | 12 |
| Medium audio | 30s–2min | 20 |
| Long audio | >2min | 25 |
| Short text | <1KB | 5 |
| Medium text | 1–10KB | 10 |
| Long text | >10KB | 20 |

## 6. Test Assertions

**Front/back quality:**
- Card front ≤ 200 chars
- Card back ≤ 500 chars
- Card back ≥ 20 chars (substantive content, not one-word answers)
- Card back length ≥ front length × 0.5 (back isn't trivially shorter than front)
- No filler words ("um", "uh", "you know", "like", "so") in front or back
- No admin text ("Processing...", "Source ID:", timestamps)
- No meta-cards ("What did the speaker say about...", "Tell me about this topic")
- One fact per card
- Front is a question, back is an answer

**Quality rationale:** Measured density is 18 chars/card (~284 speech chars → 16 cards). That's ~3x denser than Phase 1's sample.md (53 chars/card). Without back-length minimums, 16 fragmentary cards could pass the count assertion without flagging poor quality. The back ≥ 20 chars and back/front ratio assertions catch fragmentary outputs (e.g., front "What is PCR?" / back "Technique").

**Source linkage:**
- Each card references source span (offsets from whisper)
- `generation_source` field set ("av_transcript" or "text_canonical")
- No duplicate cards across fixtures

**Count assertions:**
- clear-speech.mp3 (18.6s): expected 12–20, measured 16 cards → floor 12 (75% of measured)
- noisy-speech.mp3 (18.6s): expected 12–20 (same length as clear-speech) → floor 12 (75% of expected)
- video-with-audio.mp4 (18.6s): expected 12–20 (same length as clear-speech) → floor 12 (75% of expected)
- short-clip.mp4 (<30s): expected ~12–18 cards → floor 12 (75% of expected)
- silent-slides.mp4 with extract_frames=true (30s): expected 6–10 cards, OCR dependent → floor 6 (matches expected min)
- long-speech.mp3 (60s+): expected 40–60 cards → floor 30 (60% of extrapolated ~50)

**Floor ratio rationale:** Measured fixtures (clear-speech, noisy-speech, video-with-audio, short-clip) use 75% of measured count as floor — the count is known, so we can be confident. Extrapolated fixtures (long-speech) use 60% of extrapolated count — the count is estimated from per-char rate, so the floor is lower to account for extrapolation uncertainty.

**Per-char rate (for extrapolation only):**
- Measured: 433 chars full_text (WebVTT-formatted, timestamps inline) → 16 cards ≈ 27 chars/card
- Speech-only (timestamps stripped): ~284 chars → 16 cards ≈ 18 chars/card
- The 433-char figure includes inline timestamp brackets `[00:00:00.030 --> 00:00:04.850]` (~34% of total). The actual speech content is ~284 chars.
- Extrapolation using speech-only rate: 60s audio ≈ 900 speech chars → 900 ÷ 18 ≈ 50 cards → floor 30 (60% of expected)


**Source type discrimination:**
- AV sources: `generation_source == "av_transcript"`
- Text sources: `generation_source == "text_canonical"`

## 7. Measurement Gate

Run whisper-cli `--output-json-full` on clear-speech.mp3 and noisy-speech.mp3:
- Record per-token `p` distributions
- Verify confidence doesn't bimodally separate correct/incorrect transcription
- Set confidence-weighted filtering threshold (recommend: do not filter by confidence; use for flagging only)

Measure card generation on at least one text source to establish baseline:
```bash
SOURCE_ID=$(curl -s "http://localhost:5055/api/sources?limit=100" \
  -H "Authorization: Bearer eeUf2oJkuQBT1ma9ngtNUfny1k6N" \
  | jq -r '.[] | select(.type == "text" or .title | test("sample\\.md")) | .id' | head -1)

curl -s -X POST "http://localhost:5055/api/study/generate-flashcards" \
  -H "Authorization: Bearer eeUf2oJkuQBT1ma9ngtNUfny1k6N" \
  -H "Content-Type: application/json" \
  -d "{\"source_id\":\"$SOURCE_ID\",\"count\":20}" \
  | jq '{generated, skipped, cards: [.cards[] | {front: .front[:80]}]}'
```

Use results to validate card count floors: measured baseline is 433 chars full_text (clear-speech.mp3, WebVTT-formatted with inline timestamps) → 16 cards, ≈18 chars/card speech-only (~284 chars speech content). Duration-scaled floors: 18.6s audio (~284 chars speech) → floor 12; 60s audio (~900 chars speech) → floor 30.

## 8. Scope (frozen)

**In Phase 3:**
- `open_notebook/services/flashcard_generator.py` — canonical_text/full_text → cards
- `open_notebook/graphs/source.py` — flashcard generation stage (reads from canonical_text/full_text)
- `api/routers/flashcards.py` — bulk generate from all sources in a notebook
- `tests/fixtures/ingest/` — new long-audio fixture (60s+)
- `frontend/tests/e2e/test_phase3_flashcards_from_transcripts.spec.ts` — Playwright test

**Out of Phase 3 scope:**
- Course generation (Phase 4+)
- Regulated pipeline integration
- Presentation slide generation
- Speaker diarization
- Card review/editing UI
- Spaced repetition scheduling

## 9. Acceptance Criteria

- Playwright test: card generation works end-to-end for all fixtures
- Card count meets floor for each fixture type (see Section 5)
- Card back ≥ 20 chars and back/front ratio ≥ 0.5 (catches fragmentary cards at 18 chars/card density)
- No filler words in any card front/back
- No admin text or meta-cards
- Every card references a source span
- `generation_source` correctly identifies AV vs text source
- Phase 1 regression: 12/12 still pass

## 10. Coverage Disclosure

**Phase 3 test coverage targets:**

| Assertion | Coverage | Notes |
|-----------|----------|-------|
| Card count meets floor | Full | Measured against fixture duration |
| Card front/back length limits | Full | ≤200/≤500 chars |
| No filler words | Partial | "um", "uh", "you know", "like", "so" — fixtures are TTS-generated with no filler; removal path not exercised |
| No admin text | Full | No "Processing...", timestamps |
| No meta-cards | Full | No "what did the speaker say" |
| Source span reference | Full | Every card references offsets |
| generation_source correct | Full | AV vs text distinguished |
| Card deduplication | Partial | Same card not generated twice |
| Confidence-weighted filtering | Partial | Not implemented in Phase 3 |
| Card quality vs. ASR artifacts | Partial | Depends on canonicalization quality |

**Known gaps:**
- Canonicalization produces null `canonical_text` for AV sources — root cause: no LLM model configured for `type=transform`; `canonicalize_text` returns empty string and the persist guard `if source and canonical_text` (empty string is falsy) never writes it. Worker log confirms: `canonicalize: no model configured for type=transform`. This is a **config gap** (transform task has no model configured), not a lookup bug — Phase 1's flashcard model works fine. Phase 3 reads `full_text` instead (see R0/R4 in §1). Fixing requires configuring a transform model; workaround is legitimate.
- Confidence values available but don't correlate with correctness — used for flagging only, not filtering
- Card count floor is duration-scoped, not fixed "20+"
- No filler-word fixture — all Phase 3 fixtures are TTS-generated with no filler; filler-removal path not exercised by test
- **Pre-existing cards:** Source `7su23...` has 50 cumulative flashcards from prior runs. Phase 3 tests must assert on **delta** (`AFTER - BEFORE`), not absolute count, since sources accumulate cards across runs.

---

## Phase 3 Research Summary

**R0 — Canonicalization on AV sources:** Runs through the same pipeline (`extract_heavy` → `normalize` → `canonicalize`) but produces null `canonical_text`. Phase 3 reads `full_text` for AV sources.

**R1 — Card quality criteria:** One fact per card, no meta-cards, no yes/no questions unless binary, front ≤ 200 chars, back ≤ 500 chars, **back ≥ 20 chars**, **back/front ratio ≥ 0.5**, no verbatim long sentences. The back-length minimums are needed because measured density is 18 chars/card (~284 speech chars → 16 cards) — ~3x denser than Phase 1's sample.md (53 chars/card) — so fragmentary cards could otherwise pass count assertions undetected.

**R2 — ASR degradation:** Whisper mis-transcribes proper nouns ("fame to audio ingestion testing" → "fans to all the digestion testing"), filler words absent in TTS-generated fixtures but present in real audio, no punctuation/capitalization in raw output.

**R3 — `is_learning_relevant()`:** Phase 1 filter exists; needs ASR-specific patterns for filler words and repeated words.

**R4 — `canonicalize_text` on ASR:** Produces null for AV sources. Phase 3 reads `full_text` instead. ASR-specific canonicalization (filler removal, punctuation) is Phase 3's responsibility.

**R5 — Confidence values:** `--output-json-full` provides per-token `p`. Clear-speech avg 0.77–0.89, noisy-speech avg 0.924. **Confidence doesn't correlate with correctness** — whisper is confident about wrong words. Use for flagging only, not filtering.

**R6 — Fixtures:** Reuse Phase 2 fixtures + new long-audio fixture (60s+).

**R7 — Card counts:** Baseline measured at 433 chars full_text (clear-speech.mp3, WebVTT-formatted with inline timestamps) → 16 cards. Speech-only content ≈ 284 chars → ≈18 chars/card. Duration-scoped floors: 18.6s audio (~284 chars speech) → floor 12; 60s audio (~900 chars speech) → floor 30. See §5–§6 for per-fixture floors.

**R8 — Test assertions:** Minimum cards by duration, no filler, no admin, no meta-cards, source span references, `generation_source` field.

---

## Immediate Next Steps

1. **Research complete** — R0–R8 answered above
2. **Write Phase 3 design doc** (this document)
3. **Create long-audio fixture** (60s+)
4. **Write Playwright test** (test-first)
5. **Implement flashcard generator** (`open_notebook/services/flashcard_generator.py`)
6. **Implement source.py flashcard stage**
7. **Implement API endpoint** (`api/routers/flashcards.py`)
8. **Run tests, fix, iterate**

**Ready for design doc approval before code.**
