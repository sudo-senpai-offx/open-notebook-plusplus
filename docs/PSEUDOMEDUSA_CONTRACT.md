# PseudoMedusa Sidecar HTTP Contract (v1)

**Role:** Pluripotent, stateless media-processing & ML microservice shared concurrently across ON++ Donor and companion applications.
**Bind Address:** `127.0.0.1:8090` (configurable via `PSEUDOMEDUSA_URL`)
**Design Constraint:** Strict bounded worker queues (`max_concurrency = 1` or `2`) to prevent Linux OOM kills on 3GB RAM (SDM439) devices when multiple client apps submit jobs simultaneously.

---

## 1. Authentication & Multi-App Headers

Every request from ON++ Donor (and companion apps) includes:

* `X-Service-Token: <PSEUDOMEDUSA_API_KEY>` — Shared local secret preventing unauthorized local processes from triggering heavy ML workloads.
* `X-Caller-App: onpp-donor` — Identifies the calling application for fair round-robin queue scheduling and per-app metrics.
* `X-Request-Id: <uuid>` — Correlation ID echoed in responses and error logs.

---

## 2. Capability Discovery & Health (`GET /v1/health`)

ON++ queries this endpoint on startup (and caches it) to dynamically populate `features` in `GET /api/config` without requiring manual `.env` flag toggles.

**Response (`200 OK`):**
```json
{
  "status": "ok",
  "version": "0.1.0",
  "capabilities": {
    "ingest_documents": true,
    "ingest_url": true,
    "ocr": true,
    "stt": true,
    "tts": false,
    "embeddings": true
  },
  "queue": {
    "active_jobs": 1,
    "queued_jobs": 0,
    "max_queue_depth": 8
  }
}
```

---

## 3. Core Processing Endpoints

### A. Document & URL Ingestion (`POST /v1/ingest`)

Unlocks PDF, DOCX, PPTX, EPUB, and clean web article ingestion for `/api/sources`.

**Request** (multipart/form-data or application/json):
* File upload: file binary + `mime_type` + `extract_tables=true`
* URL fetch: `{ "url": "https://example.com", "max_chars": 100000 }`

**Response (200 OK):**
```json
{
  "title": "Extracted Document Title",
  "markdown": "# Heading\n\nNormalized clean markdown...",
  "chunks": [
    { "index": 0, "text": "...", "page": 1, "token_estimate": 420 }
  ],
  "meta": {
    "extractor": "docling-lite",
    "page_count": 12,
    "duration_ms": 840
  }
}
```

### B. Optical Character Recognition (`POST /v1/ocr`)

Unlocks lecture slide, whiteboard, and textbook photo ingestion.

**Request** (multipart/form-data): image (png, jpg, webp) + optional `lang` (default `"eng"`).

**Response (200 OK):**
```json
{
  "text": "Extracted slide text...",
  "confidence": 0.94,
  "engine": "tesseract"
}
```

### C. Speech-to-Text (`POST /v1/stt`)

Unlocks audio lecture transcription (mp3, wav, m4a, ogg).

**Request** (multipart/form-data): audio binary + optional `language` (auto-detect if omitted).

**Response (200 OK):**
```json
{
  "transcript": "Full lecture transcript...",
  "language": "en",
  "duration_sec": 1420.5,
  "segments": [
    { "start": 0.0, "end": 5.4, "text": "Welcome to lecture four..." }
  ]
}
```

### D. Text-to-Speech (`POST /v1/tts`)

Unlocks podcast episode audio rendering and hands-free flashcard review.

**Request** (application/json):
```json
{
  "text": "Summary script text...",
  "voice": "default",
  "format": "mp3"
}
```

**Response (200 OK):** Raw binary stream with `Content-Type: audio/mpeg` (or `audio/wav`).

### E. Dense Embeddings (`POST /v1/embed`)

Unlocks hybrid semantic + keyword retrieval inside `POST /api/chat/context`.

**Request** (application/json):
```json
{
  "texts": ["Chunk 1 text...", "Chunk 2 text..."],
  "normalize": true
}
```

**Response (200 OK):**
```json
{
  "embeddings": [[0.012, -0.044, ...], [0.081, 0.003, ...]],
  "dim": 384,
  "model": "bge-small-en-v1.5"
}
```

---

## 4. Concurrency, Backpressure & Fallback Rules

1. **HTTP 429 Too Many Requests (Queue Full):** When concurrent requests from ON++ and other apps exceed `max_queue_depth`, PseudoMedusa immediately returns 429 with `Retry-After: 5` and `{ "error": "queue_full", "retry_after_sec": 5 }`.

2. **HTTP 501 Not Implemented (Disabled Capability):** If a model weight (e.g., Whisper or Piper) is not installed on the host, PseudoMedusa returns 501 rather than crashing.

3. **ON++ Graceful Degradation:**
   * If `PSEUDOMEDUSA_URL` is unset or unreachable, ON++ operates in its verified core mode (text paste + keyword retrieval + Groq/NVIDIA/Ollama).
   * If `/v1/embed` fails or times out (> 3s), `POST /api/chat/context` falls back transparently to its existing SQLite keyword retrieval without failing the user's chat turn.

---

## 5. Integration with ON++ Donor

ON++ reads `PSEUDOMEDUSA_URL` from `.env` at startup. When set and reachable:

* `GET /api/config` returns `features` populated from PseudoMedusa `/v1/health` capabilities
* Experimental UI features (courses, podcasts, storytelling, style_scorer, social_accounts) are gated behind these capability flags
* All PseudoMedusa calls are made server-side from the Axum backend — the frontend never calls PseudoMedusa directly

**Fallback behavior:** If PseudoMedusa is unreachable or returns an error, all experimental features gracefully disable and the UI hides the corresponding navigation items without showing errors to the user.
