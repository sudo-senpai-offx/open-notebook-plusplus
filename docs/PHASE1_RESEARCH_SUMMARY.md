# Phase 1 Research Summary — Universal Extraction Engine

**Source repo (inspiration):** https://github.com/sudo-senpai-offx/open-notebook-plusplus
**Cited libraries:** PyMuPDF (github.com/pymupdf/PyMuPDF), pdfplumber (github.com/jsvine/pdfplumber), pypdf (github.com/py-pdf/pypdf), Tesseract (github.com/tesseract-ocr/tesseract), RapidOCR (github.com/RapidAI/RapidOCR), PaddleOCR (github.com/PaddlePaddle/PaddleOCR), Docling (github.com/docling-project/docling), Unstructured (github.com/Unstructured-IO/unstructured).

---

## A. Native PDF text extraction — PyMuPDF vs pdfplumber vs pypdf

**Primary benchmark:** arXiv "A Comparative Study of PDF Parsing Tools Across Diverse Document Categories" (2025-04-03), DocLayNet dataset, 6 categories, 800 balanced docs/category. Versions: PyMuPDF 1.24.7, pdfplumber 0.11.2.

| Library | Text quality | Speed | Tables | Reading order | Notes |
|---------|-------------|-------|--------|---------------|-------|
| PyMuPDF | High (Financial F1 0.9825, BLEU 0.9348, Local Alignment 0.9178) | Fastest | Good, consistent recall | Excellent | Best overall |
| pypdf | High (matches PyMuPDF accuracy) | Slow (3.8s ref) | None | Excellent | No table capability |
| pdfplumber | Lowest (75% quality) | Slowest (13.8s ref) | Good | Poor (0/100 multi-column) | Garbles reading order |

**py-pdf/benchmarks** (Intel i7-6700HQ, CPython 3.14): speed pypdfium2 0.3s = PyMuPDF 0.3s < pypdf 3.8s < pdfminer.six 7.8s < pdfplumber 13.8s. Quality: pypdfium2 97% = pypdf 97% = PyMuPDF 97% > pdfplumber 75%.

**PDF Fluid** (300-page PDF): PyMuPDF 0.21s, pypdf 0.89s, pdfplumber 2.9s.

**justin-aj/pdf-extraction-benchmark** (10 generated PDFs, ground truth): PyMuPDF accuracy 67.8%, tables 100/100, reading order 100/100. pypdf accuracy 67.8%, tables 0/100. pdfplumber tables 100/100 but reading order 0/100.

**Verdict:** PyMuPDF is the primary text-layer extractor (fastest + high accuracy + best reading order + usable tables). pdfplumber is the table fallback (strong tables, but never use for reading order). pypdf adds nothing PyMuPDF doesn't already do better/faster.

---

## B. Scanned PDF / image OCR on ARM CPU (3GB device)

**YouTube benchmark** (25 pages, 460 numbers; CER / chars/sec / peak RAM):

| Engine | Accuracy | s/page | RAM | Notes |
|--------|----------|--------|-----|-------|
| RapidOCR | 93.3% | 0.84 | 891 MB | Best balance |
| docTR | 92.8% | 0.91 | 1.5 GB | |
| PaddleOCR | 90.7% | 12.6 | 2.9 GB | Too slow/heavy |
| EasyOCR | 67.8% | 2.2 | 3.0 GB | |
| Tesseract | 58.7% | 0.33 | 61 MB | Fastest, lightest, lowest accuracy |

**TildAlice:** Tesseract = 40MB disk / ~300MB RAM, perfect on clean horizontal scans (CER 0.02), brittle on angles/tilt. No GPU.

**prometheus-maker** (190 real images): PaddleOCR + docTR 95% words, RapidOCR 92% (median 0.3s/image), Tesseract 38% on receipt photos but 88–90% on document pages/screenshots. PaddleOCR 20.8s/page vs RapidOCR 1.6s.

**PaddleOCR resource:** CPU runtime 200–500 MB; Tesseract 50–200 MB.

**Verdict for 3GB ARM device:** Tesseract is the only viable *primary* OCR (61 MB RAM, 0.33s/page). Accuracy is the weakness — mitigate with confidence tracking + RapidOCR fallback on low-confidence pages (RapidOCR = 93% at 891 MB RAM, acceptable as occasional fallback). PaddleOCR (2.9 GB) and EasyOCR (3.0 GB) are excluded on a 3GB device.

---

## C. Docling (IBM) — viability on 3GB RAM

**Docling 2.151.1** (github.com/docling-project/docling; MIT-licensed; docling.org is community-run, not IBM). Python 3.10–3.14; x86_64 and arm64; CPU/CUDA/MPS/XPU.

Footprint (Linux, Python 3.13):
- `pip install docling` default venv ≈ 1.3 GB (torch 536 MB, opencv 119 MB, transformers 101 MB, scipy 99 MB, rapidocr 72 MB, …)
- CPU-only PyTorch: 0.21 GB download vs 2.98 GB CUDA build
- `docling` + CPU PyTorch ≈ 1.79 GB disk; `docling-slim` only ≈ 0.25 GB
- First-run model download ≈ 506 MB (layout model 172 MB + TableFormer 213 MB + OCR models)
- `docling-slim[format-docx,format-pptx]` ≈ 403 MB (no PyTorch; Office conversion works since 2.144.0)

Speed/memory: 3.1 s/page on 8-thread x86 CPU with OCR; 6.20 GB memory peak observed on M3 Max. First PDF conversion ≈ 224 s (mostly model download); repeat ≈ 0.55 s.

**Verdict:** Docling is NOT viable as a hard dependency on a 3GB device (1.79 GB + 506 MB models + 6 GB peak). Make it OPTIONAL (premium/stronger pipeline). The baseline stack stays PyMuPDF + Tesseract + python-docx + python-pptx + ebooklib + trafilatura.

---

## D. Unstructured.io open-source pipeline

**github.com/Unstructured-IO/unstructured.** Entry point `partition()` / `partition_pdf()`. Produces typed `Element` objects: `Title`, `NarrativeText`, `Table`, `Image`, `ListItem`, etc., each with enriched metadata.

PDF strategies:
- `fast` — pdfminer.six text/layout extraction; efficient; no images/tables
- `hi_res` — layout models (Detectron2/YOLOX), `infer_table_structure=True`, `extract_images=True`
- `ocr_only` — OCR path
- `auto` — router

**What Unstructured does that ON++'s preprocess does not:**
1. Layout-aware element classification (Title vs NarrativeText vs ListItem vs Table vs Image) — ON++ preprocess appears to treat text as opaque blobs.
2. Table structure inference (HTML table representation) — ON++ has no table extraction.
3. Image extraction from PDFs/DOCX/PPTX — ON++ discards images.
4. `hi_res` layout detection models + OCR integration in `ocr_only` strategy — ON++ has no scanned-PDF path.

**Verdict:** Adopt Unstructured's *element-typed* output model and its `hi_res`/`ocr_only` strategy concepts as design references, but the ON++ baseline will use lighter per-format libraries (PyMuPDF, Tesseract, python-docx, python-pptx, ebooklib, trafilatura) to stay within the 3GB budget.

---

## E. Canonical markdown generation prompts

**Anthropic Claude docs** (platform.claude.com; claude.com/resources/articles/best-practices-for-prompt-engineering): be clear/direct; tell the model what TO do rather than what NOT to do; use XML tags (`<avoid_excessive_markdown>…</avoid_excessive_markdown>`); provide examples; detailed formatting instructions; include context, output format, and constraints.

**OpenAI docs** (developers.openai.com/api/docs/guides/prompt-engineering): put instructions at the beginning; be specific/detailed about context/outcome/length/format/style; articulate desired output format; few-shot examples; pin model snapshots; build eval suites.

**Key preservation pattern (OpenAI):** "Preserve the requested artifact, length, structure, and genre first. Quietly improve clarity, flow, and correctness. Do not add new claims, extra sections, or a more promotional tone."

**Verdict:** The canonicalization prompt should be XML-tagged, role-defined, with explicit DO/DO NOT rules, few-shot examples showing before/after, and a verification rule (canonical_char_count / raw_char_count in [0.85, 1.30]). Use the preservation-first pattern so the LLM does not summarize or drop details.

---

## Recommended pipeline design (to be written to docs/CANONICAL_PIPELINE.md in Step 2)

1. Ingest → route by MIME → extract (per-format) → validate_coverage → canonicalize (LLM) → chunk → embed → index
2. Per-format: text/md/code (native, coverage 1.0); PDF text layer (PyMuPDF primary, pdfplumber table fallback); PDF scanned (Tesseract + confidence); DOCX (python-docx); PPTX (python-pptx + images); EPUB (ebooklib); HTML (trafilatura); Images (Tesseract + low-confidence warning); Archives (expand + recurse)
3. Coverage scoring per Section 2 Step 4 formulas
4. Canonicalization prompt per Section E; verification ratio 0.85–1.30
5. Docling & Unstructured: design references only, NOT hard dependencies (3GB budget)

**Human review requested:** Please review this research summary before I proceed to Step 2 (design doc at docs/CANONICAL_PIPELINE.md).
