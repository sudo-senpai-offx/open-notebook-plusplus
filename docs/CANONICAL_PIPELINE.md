# Canonical Pipeline Design — Phase 1 Universal Extraction Engine

**Repo:** https://github.com/sudo-senpai-offx/open-notebook-plusplus
**Doc:** docs/CANONICAL_PIPELINE.md
**Status:** Step 2 design — awaiting human review before Step 3 implementation.
**Inspiration/citations:** research summary at docs/PHASE1_RESEARCH_SUMMARY.md (PyMuPDF 1.24.7, pdfplumber 0.11.2, pypdf 7.3.0; Tesseract 5, RapidOCR, PaddleOCR; Docling 2.151.1; Unstructured.io; Anthropic/OpenAI prompt guidance).

---

## 1. Pipeline stages

Seven stages. The spec lists eight logical steps (ingest, route, extract, validate_coverage, canonicalize, chunk, embed, index). Stages 1 and 2 below merge the two tightly-coupled intake steps (ingest + route) into a single "intake" stage so the pipeline maps cleanly onto exactly 7 stages while keeping extract / validate_coverage / canonicalize / chunk / embed / index as distinct stages, matching the codebase's `Source7StageState` (stage numbers 1..7). Every stage reads/writes the shared `Source7StageState` and checkpoints after completion, so a `kill -9` mid-pipeline resumes at the stage boundary rather than restarting from ingest.

| Stage | Name | Inputs | Outputs (written to state / persisted) |
|-------|------|--------|----------------------------------------|
| 1 | **Ingest & Route** | Caller `content_state` (url / file_path / content / delete_source), uploaded file bytes or URL, `source_id` (optional, for retry) | `content_type` ("media"\|"text"\|"pdf"\|"url"\|"spreadsheet"\|"csv"\|"image"\|"html"), `lane` ("instant"\|"heavy"), `route_reason`, `page_type`, `classification_confidence` |
| 2 | **Extract** | `content_type` + raw bytes/file | `ExtractionOutput`: `raw_text`, `raw_char_count`, `pages` (list), `images`, `tables`, `extraction_method`, per-page OCR confidence (scanned), `timed_out_pages` |
| 3 | **Validate Coverage** | `ExtractionOutput` from stage 2 | `extraction_coverage` (0.0–1.0), `extraction_warnings` (list<string>), `extraction_method` (final), coverage below 0.80 flags `extracting_partial` |
| 4 | **Canonicalize (LLM)** | `raw_text` + `extraction_coverage` + warnings | `canonical_text` (clean Markdown), `canonical_confidence`, `canonical_char_count`; verification ratio `canonical_char_count / raw_char_count` must be 0.85–1.30 |
| 5 | **Chunk** | `canonical_text` | `chunks` (List[str]), `chunk_infos` (List[Dict] with coordinates/meta) |
| 6 | **Embed** | `chunks` + `chunk_infos` | `embeddings` (List[List[float]]), one vector per chunk |
| 7 | **Index** | `embeddings` + `chunks` + `chunk_infos` | `embedded_count` (int), vectors stored in vector index, text in FTS index, `source.status` = "ready" (or "extracting_partial"/"extracting_failed"), `warnings` persisted to Source record |

**Stage failure handling:** each stage is an independent LangGraph node. Non-fatal errors accumulate in `state.errors` (Annotated list, operator.add). A failed stage does not abort earlier stages; the source is marked `extracting_failed`/`extracting_partial` and a "Retry extraction" button re-runs from the failed stage.

---

## 2. Data model

All additions are on the `source` table. `canonical_text` already exists (prior round, verified in `open_notebook/domain/notebook.py` line 546: `canonical_text: Optional[str] = None`). The other five fields are new. SurrealDB is schemaless; fields are added via `DEFINE FIELD IF NOT EXISTS` migrations (see migration list below). Where a field represents "not yet processed", use `option<…>` so null ≠ 0.

| Field | Type | Default | Status | Notes |
|-------|------|---------|--------|-------|
| `source.extraction_coverage` | `option<float>` | `null` (0.0–1.0 once set) | NEW (migration 8) | Coverage score from stage 3. null = not yet extracted. |
| `source.extraction_warnings` | `option<array<string>>` | `[]` | NEW (migration 8) | Warnings from stage 3 (e.g. "Pages 47-50 failed OCR"). Persisted to Source at stage 7; read by UI for the coverage badge + warning banner. |
| `source.extraction_method` | `option<string>` | `null` | NEW (migration 8) | Method used: "native" \| "pymupdf" \| "pdfplumber" \| "tesseract" \| "python-docx" \| "python-pptx" \| "ebooklib" \| "trafilatura" \| "rapidocr_fallback". |
| `source.canonical_text` | `option<string>` | `null` | EXISTS (prior round) | Canonical Markdown from stage 4. Verified present in domain model; falls back to `full_text` when LLM unavailable. |
| `source.canonical_confidence` | `option<float>` | `null` | NEW (migration 8) | LLM confidence in canonicalization (stage 4). |
| `source.canonical_char_count` | `option<int>` | `null` | NEW (migration 8) | `len(canonical_text)` (stage 4); used for the 0.85–1.30 ratio check. |

**Existing related fields (read, not added):** `full_text`, `mime_type`, `size_bytes`, `content_hash`, `title`, `warnings` (Optional[List[str]], already present), `extraction_quality` (Optional[float], rs-trafilatura predictor — distinct from `extraction_coverage`), `status` ("ready"\|"extracting_partial"\|"extracting_failed"\|"embedding_pending"), `timed_out_pages`, `page_type`, `classification_confidence`, `artifacts`.

### Migration list

SurrealDB migration files live in `open_notebook/database/migrations/`. Latest applied is version 7 (`7.vault_deleted_reason.surrealql`). Phase 1 adds:

- **Migration 8** — `open_notebook/database/migrations/8.source_extraction_coverage.surrealql` (up)
  ```surrealql
  -- Migration 8: Source - extraction coverage, warnings, method, canonical confidence/char count
  DEFINE FIELD IF NOT EXISTS extraction_coverage ON source TYPE option<float>;
  DEFINE FIELD IF NOT EXISTS extraction_warnings ON source TYPE option<array<string>>;
  DEFINE FIELD IF NOT EXISTS extraction_method ON source TYPE option<string>;
  DEFINE FIELD IF NOT EXISTS canonical_confidence ON source TYPE option<float>;
  DEFINE FIELD IF NOT EXISTS canonical_char_count ON source TYPE option<int>;
  ```
- **Migration 8 down** — `open_notebook/database/migrations/8.source_extraction_coverage_down.surrealql`
  ```surrealql
  -- Migration 8 rollback
  REMOVE FIELD IF EXISTS extraction_coverage ON TABLE source;
  REMOVE FIELD IF EXISTS extraction_warnings ON TABLE source;
  REMOVE FIELD IF EXISTS extraction_method ON TABLE source;
  REMOVE FIELD IF EXISTS canonical_confidence ON TABLE source;
  REMOVE FIELD IF EXISTS canonical_char_count ON TABLE source;
  ```

Migration registration: add `AsyncMigration.from_file(".../8.source_extraction_coverage.surrealql")` to `up_migrations` and the `_down` variant to `down_migrations` in `AsyncMigrationManager` (`open_notebook/database/async_migrate.py`), after version 7.

---

## 3. Coverage scoring

Coverage is computed in stage 3 (Validate Coverage) from the stage-2 `ExtractionOutput`. Formula per format:

| Format | Formula | Worked example |
|--------|---------|----------------|
| **Text / md / code** (native read) | `1.0` | A 5 KB `.md` file read in full → coverage `1.0`, method `"native"`, no warnings. |
| **PDF with text layer** | `chars_extracted / chars_expected_from_pdf_structure` | 100-page PDF; PDF structure reports ~50,000 expected characters (sum of text object lengths / page char estimates); PyMuPDF extracts 42,000 chars → `42,000 / 50,000 = 0.84`. coverage `0.84` (yellow badge), method `"pymupdf"`. |
| **Scanned PDF** (no text layer) | `(pages_ocr_succeeded / total_pages) × mean_ocr_confidence` | 20-page scanned PDF; Tesseract OCR succeeds on 17 pages, fails on 3; mean OCR confidence over succeeded pages = 0.82 → `(17 / 20) × 0.82 = 0.85 × 0.82 = 0.697 → 0.70`. coverage `0.70` (yellow), method `"tesseract"`, warning `"Pages 47-50 failed OCR"` (mapped to actual failed page numbers). If RapidOCR fallback is used on low-confidence pages, method becomes `"rapidocr_fallback"`. |
| **DOCX** (python-docx, structure preserved) | `1.0` when all paragraphs + tables extracted; else `extracted_elements / total_elements` | A DOCX with 60 paragraphs + 4 tables, all extracted → coverage `1.0`, method `"python-docx"`. If 1 table is skipped → `64 / 68 = 0.94`. |
| **PPTX** (python-pptx + image extraction) | `slides_with_text / total_slides`, images extracted separately | 12-slide deck, 11 slides have extractable text → `11/12 = 0.92`, method `"python-pptx"`, images noted in warnings if extraction fails. |
| **EPUB** (ebooklib) | `chapters_extracted / total_chapters` | 8-chapter EPUB, 7 extracted → `7/8 = 0.875`, method `"ebooklib"`. |
| **HTML** (trafilatura) | `1.0` if main content extracted; `extraction_quality` from rs-trafilatura as sanity | Article extracted fully → `1.0`; low `extraction_quality` (<0.80) adds a warning but coverage stays based on char retention. |
| **Images** (Tesseract OCR) | `1.0` if text found; `0.3` if only image description (no text); `0.0` if empty | Photo of a document with readable text → `1.0`. Photo with no legible text → `0.3` (description-only). Blank/corrupt image → `0.0`. |
| **Archives** | Recurse into each member; source coverage = mean of member coverages | ZIP with 3 members (coverage 1.0, 0.70, 1.0) → `(1.0+0.70+1.0)/3 = 0.90`. |

**Badge thresholds (UI):** green ≥ 0.9, yellow 0.7–0.9, red < 0.7. (Matches Section 2 Step 6.)

---

## 4. Canonical prompt (verbatim)

The core instruction below is the spec's canonicalization prompt, reproduced verbatim, wrapped in the production XML-structured prompt (identity / instructions / examples / verification) per Anthropic and OpenAI prompt guidance. The verbatim block must not be altered.

```
You are converting extracted source text to clean, comprehensive Markdown.
PRESERVE 100% OF CONTENT. Do not summarize. Do not omit sentences.
DO: format headings, code blocks, tables, lists, callout blocks.
DO: describe every image inline as ![description](blob:hash).
DO NOT: change meaning, drop details.
```

### Full production prompt (stage 4)

```markdown
<identity>
You are a precise document-canonicalization engine. Your job is to convert extracted source text into clean, comprehensive Markdown without losing any content.
</identity>

<context>
Input: raw extracted text from one source (PDF, DOCX, PPTX, EPUB, HTML, image OCR, or plain text), plus its extraction coverage score and warnings.
</context>

<instructions>
You are converting extracted source text to clean, comprehensive Markdown.
PRESERVE 100% OF CONTENT. Do not summarize. Do not omit sentences.
DO: format headings, code blocks, tables, lists, callout blocks.
DO: describe every image inline as ![description](blob:hash).
DO NOT: change meaning, drop details.
- Preserve the requested artifact, length, structure, and genre first.
- Quietly improve clarity, flow, and correctness only.
- Do not add new claims, extra sections, or a more promotional tone.
- If a section cannot be confidently converted, keep it as-is rather than dropping it.
</instructions>

<examples>
<example>
Input: "## Summary\n\nThe quick brown fox jumps over the lazy dog.\n\n| A | B |\n|---|---|\n| 1 | 2 |"
Output: "## Summary\n\nThe quick brown fox jumps over the lazy dog.\n\n| A | B |\n|---|---|\n| 1 | 2 |"
</example>
<example>
Input: an image placeholder with no OCR text
Output: "![description](blob:hash)"
</example>
</examples>

<verification>
The output must satisfy: canonical_char_count / raw_char_count ∈ [0.85, 1.30].
If the ratio is outside this range, retry canonicalization once; if still out of range, flag canonical_confidence low and surface a warning.
</verification>

<output_format>
Return only the Markdown. No preamble, no explanation, no code fences around the whole result unless the source itself contained code blocks.
</output_format>
```

**Verification rule (enforced in code, stage 4):** `canonical_char_count / raw_char_count` must be 0.85–1.30. `canonical_char_count = len(canonical_text)`, `raw_char_count = len(raw_text)`. If `raw_char_count == 0`, canonicalization is skipped and coverage is 0.0.

---

## 5. Failure modes — user-visible behavior

| Coverage | Badge | `source.status` | User-visible behavior |
|----------|-------|-----------------|----------------------|
| **0.0%** | Red | `extracting_failed` | No text could be extracted. Source card shows red badge, warning banner "No text could be extracted from this source", `canonical_text` empty, source detail falls back to `full_text` (may be empty). "Retry extraction" button offered. No flashcards generated from this source. |
| **0.50%** | Yellow (0.7–0.9 boundary; here treated as partial) → actually <0.7 so **Red** | `extracting_partial` | About half the content extracted. Source card shows red badge (<0.7), warning banner listing missing pages/sections (e.g. "Pages 47-50 failed OCR"). `canonical_text` rendered from extracted portion only (ratio may fall below 0.85 → low `canonical_confidence` warning). "Retry extraction" offered for failed pages. Flashcards generated only from extracted portion; user is warned coverage is low. |
| **0.95%** | Green (≥0.9) | `ready` | Near-complete extraction. Green badge, small info note (e.g. "1 page had low OCR confidence"). `canonical_text` fully rendered (headers, code blocks, tables, images). Flashcards and transformations generated normally. Warning banner shown only if any non-empty `extraction_warnings` exist. |

General rules:
- Coverage < 0.70 → red badge + warning banner always visible.
- Coverage 0.70–0.90 → yellow badge.
- Coverage ≥ 0.90 → green badge.
- "Retry extraction" button visible whenever `status != "ready"` or coverage < 1.0; clicking it re-runs the pipeline from the failed stage (stage 3 re-extract, stage 4 re-canonicalize).
- `canonical_text` is the single source of truth for flashcards, transformations, source chat, and session context; falls back to `full_text` when LLM unavailable.

---

## 6. Acceptance criteria — Phase 1 Playwright assertions

These are concrete, reproducible assertions the Phase 1 Playwright test suite (tests 1.1–1.4 plus baseline regression) must check. Every test runs in a real browser (Playwright), not curl/unit tests. Exact command and output must be pasted per Section 0 rule 7.

**Baseline regression (5-step workflow, must still pass / improve):**
1. Open `http://localhost:8502/notebooks` → see 5 notebooks.
2. Click GTB204 → Source tab → see sources with coverage badges.
3. Click a source → see canonical Markdown rendered (headers, code blocks, images).
4. Click Generate Cards → cards created as drafts.
5. Approve cards → go to `/review` → grade 5 cards.

**Test 1.1 — Ingest 10 real files (5 PDFs, 2 DOCX, 1 PPTX, 1 EPUB, 1 image):**
- [ ] Open `/notebooks/GTB204`, see 10 new sources listed.
- [ ] Each source shows a coverage badge (green/yellow/red).
- [ ] At least 7 sources show coverage ≥ 0.7.
- [ ] At least 1 source shows coverage < 0.7 (the scanned PDF) **with** a visible warning (e.g. "Pages N-M failed OCR").

**Test 1.2 — Click a source → canonical.md rendered:**
- [ ] Clicking a source opens the source detail page.
- [ ] Page renders canonical Markdown (headings `#`/`##`, code blocks fenced with ``` , tables, images as `![description](blob:hash)`), not raw `full_text`.

**Test 1.3 — Retry extraction on low-coverage source:**
- [ ] Click "Retry extraction" on a low-coverage (<0.7) source.
- [ ] A job starts; progress indicator is shown.
- [ ] Job completes; a new coverage score is visible (badge updates, warning may clear if OCR now succeeds).

**Test 1.4 — Restart test still passes (data survives):**
- [ ] Stop → start (full SurrealDB + backend restart per Section 1 restart test).
- [ ] All 10 ingested sources still visible in `/notebooks/GTB204` with their coverage badges and warnings intact.

**PASS:** all 4 tests pass on first run, and baseline 5-step workflow still passes.
**FAIL:** report which test failed with exact Playwright trace and output; do not proceed to Step 3.

---

**End of design.** No code written yet. Awaiting human review before Step 3 implementation.
