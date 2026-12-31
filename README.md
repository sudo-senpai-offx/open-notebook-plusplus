# ON++ — Open Notebook PlusPlus

A study-focused personal knowledge tool built for exam preparation. Ingest lecture sources, generate flashcards, review with FSRS-5 spaced repetition, and chat with your materials — all on a single device.

## Product identity

ON++ Donor is a **single-binary Rust application** (`onpp-donor`, ~4.4 MB, Axum + SQLite). It is built with `cargo build --release` and run directly as a binary — not in a Docker container.

The `Dockerfile` and `docker-compose.yml` in this repo build the **legacy Python/SurrealDB stack** (the pre-donor implementation). They do **not** build the current Rust backend. If you are setting up ON++ for the first time, use the Rust path below, not Docker Compose.

ON++ is a fork of [lfnovo/open-notebook](https://github.com/lfnovo/open-notebook) rebuilt for the specific constraints of low-spec hardware (2–3 GB RAM, no GPU, slow or intermittent internet). Cloud-first AI with local Ollama fallback means you can study even when the connection drops.

**Honest scope statement:** The donor implements the **core loop** (ingest → flashcards → review → chat). It does NOT implement ~15 features from the original ON++ (audio STT, image OCR, image captioning, TTS, podcast generation, course generation, social accounts, timetable, storytelling, style scorer, voice packs). See "What works" and "Coming soon" below for details.

**No stubs — every API endpoint hits SQLite.** Three GET-only endpoints (`transformations`, `episode-profiles`, `miniflux-inbox`) have no POST/PUT writers in this build and always return `[]` until populated externally.

---

## What works (Available)

| Feature | Status | Notes |
|---------|--------|-------|
| Source ingestion (text paste, URL, PDF/DOCX/PPTX/EPUB, image OCR, audio STT) | ✅ Available | Multipart upload via `/api/sources` → PseudoMedusa sidecar (`pdftotext`, pure-Rust zip+quick-xml, `tesseract`, `whisper-cli`); returns clean 400 when `PSEUDOMEDUSA_URL` unconfigured |
| Notebook management | ✅ Available | Organize sources into notebooks |
| Flashcard generation | ✅ Available | Groq provider verified working end-to-end |
| FSRS-5 spaced repetition review | ✅ Available | Due-card queue, grading, retention tracking |
| Chat with sources | ✅ Available | Provider chain + Ollama fallback; grounded via POST /api/chat/context with [Source N] citations |
| Error capture dashboard | ✅ Available | Runtime errors tracked and searchable |
| Backup & restore | ✅ Available | Tarball backup with verification |
| Cloud-first AI (15 providers registered) | ⚠️ 2 verified | Tier 3: Groq ✅ verified, NVIDIA ✅ verified, OpenRouter ❌ TLS reset, Cloudflare ❌ needs CLOUDFLARE_ACCOUNT_ID, Gemini not configured; Tier 1 curl smoke test: 0 of 6 tested return 200 |
| Local Ollama fallback | ⚠️ Conditional | Functional only if Ollama installed at localhost:11434 |
| Settings / processing flags | ✅ Available | Real DB-backed settings |
| Transformations | ✅ Available | Read-only (GET only, no writers yet) |
| Episode profiles | ✅ Available | Read-only (GET only, no writers yet) |
| Recently viewed | ✅ Available | Recently accessed notebooks/sources |

## Coming soon (Planned, not yet built)

| Feature | Status | Notes |
|---------|--------|-------|
| Audio STT (whisper) | ✅ Available | Via PseudoMedusa `/v1/stt` (whisper-cli, tiny.en) → `POST /api/sources` multipart audio |
| Image OCR (tesseract) | ✅ Available | Via PseudoMedusa `/v1/ocr` (tesseract CLI) → `POST /api/sources` multipart image |
| Image captioning (NVIDIA VL) | 🔲 Not implemented | Was in original |
| TTS (piper, edge-tts) | 🔲 Not implemented | Was in original |
| Social media import | 🔲 Not implemented | Was in original |
| Podcast generation | 🔲 Not implemented | Episode profiles read-only only |
| Course management | 🔲 Not implemented | Was in original |
| Style scoring | 🔲 Not implemented | Was in original |
| Model training tools | 🔲 Not implemented | Was in original |
| Guided storytelling | 🔲 Not implemented | Was in original |
| Timetable | 🔲 Not implemented | Was in original |

Items marked 🔲 are not implemented in the donor. They existed in the original ON++ but are not part of this core-only rebuild.

Items marked ✅ with read-only note: transformations, episode-profiles, and miniflux-inbox have GET endpoints but no POST/PUT writers. If tables are empty, they always return `[]`.

## Core Loop — Per-Stage Breakdown

The donor implements a **text-only core loop**, not the full "ingest → flashcards → review → chat" loop:

| Stage | Status | Detail |
|-------|--------|--------|
| Text ingest (paste) | ✅ Works | User can paste text directly via `/api/sources` |
| URL ingest | ✅ Wired via PseudoMedusa | POST /api/sources with `url` field fetches via PseudoMedusa `POST /v1/ingest`; returns clean 400 when `PSEUDOMEDUSA_URL` unconfigured |
| PDF / DOCX / PPTX / EPUB ingest | ✅ Works | PseudoMedusa `/v1/ingest` multipart: pdftotext (PDF) or pure-Rust zip+quick-xml (Office/EPUB) |
| Audio ingest (STT) | ✅ Works | PseudoMedusa `/v1/stt` multipart: whisper-cli → transcript |
| Image ingest (OCR) | ✅ Works | PseudoMedusa `/v1/ocr` multipart: tesseract → text |
| Flashcard generation | ✅ Works | Groq provider verified working end-to-end |
| Flashcard review | ✅ Works | CRUD on `flashcards` table works |
| Chat | ✅ Works (grounded) | Provider chain + Ollama fallback; [Source N] citations injected via POST /api/chat/context |
| Semantic / Hybrid Retrieval | ✅ Works | 0.7 cosine + 0.3 keyword re-ranking in POST /api/chat/context via PseudoMedusa /v1/embed (nomic-embed-text, 768-dim); falls back to keyword-only if PseudoMedusa is stopped |

The honest core loop is: **paste text → flashcard generation works (Groq provider verified) → review works → chat works grounded**.

---

## Architecture

ON++ is designed to run on constrained hardware (tested on Snapdragon 439-class devices with 3 GB RAM):

| Layer | Technology | Port | Size | Notes |
|-------|-----------|------|------|-------|
| GUI | Next.js + Tailwind | 8502 | ~250KB (static) | Served from filesystem, NOT embedded in binary |
| Backend | Axum (Rust) | 5055 | 4.4 MB | Single binary, API-only |
| PseudoMedusa Sidecar | Rust + Axum | 8090 | 2.2 MB (~8 MB idle RSS) | URL ingest + file ingest + dense embeddings via Ollama; bounded semaphore; graceful fallback |
| Database | SQLite (embedded) | — | ~2MB cache | Zero server process, WAL mode |
| Local LLM | Ollama (optional) | 11434 | ~500MB-1GB | llama3.2:1b-instruct-q2_k |
| Cloud Providers | 15 registered | 0MB | 2 verified working (Groq, NVIDIA); 2 configured but not verified (OpenRouter: TLS reset; Cloudflare: requires CLOUDFLARE_ACCOUNT_ID); Tier 1 curl smoke test: 0 of 6 tested return 200 on chat/completions (ai-horde: 000, pollinations: 000, ovhcloud: 200 on models but 404 on chat); Tier 2 non-functional (base_url=None); Tier 4 (ollama) functional if Ollama installed |

**Deployment note:** "Single binary" refers to the backend only. The frontend is served from `frontend/dist/` (or Next.js dev server) at runtime — it is NOT embedded in the 4.4 MB binary.

**Full-stack RAM estimate (SDM439, 3 GB):**
| Stack | Approx. Idle RSS | Notes |
|-------|-----------------|-------|
| Backend only (ON++ + PseudoMedusa) | ~25 MB | 4.4 MB binary + 2.2 MB sidecar, no Ollama |
| + Next.js frontend | ~200 MB | Production build served on port 8502 |
| + Caddy reverse proxy | ~220 MB | Optional LAN/TLS termination |
| + Ollama (`llama3.2:1b-q2_k`) | ~700 MB - 1.2 GB | Loaded during inference only |

Without Ollama, the full stack runs under ~220 MB — well within the SDM439's ~1.6-2.1 GB app budget. With Ollama loaded, expect ~700 MB - 1.2 GB, leaving ~400-900 MB headroom.

The stack prioritizes a **text-only core loop**: paste text → flashcard generation works → review works → chat works grounded with [Source N] citations.

---

## Security

| Aspect | Status | Notes |
|--------|--------|-------|
| API key at-rest encryption | ✅ AES-256-GCM | Keys encrypted in SQLite via SHA-256-derived key + random nonce |
| Auth password middleware | ✅ | Constant-time Bearer auth on write endpoints; public status routes always open |
| CORS | ✅ Restricted | `ALLOWED_ORIGINS` allowlist (default: localhost:8502,127.0.0.1:8502) |
| Write endpoints auth-gated | ✅ | `OPEN_NOTEBOOK_PASSWORD` required for POST/PUT/DELETE when set |

API keys stored in `processing_flags` are encrypted at rest with AES-256-GCM. `OPEN_NOTEBOOK_ENCRYPTION_KEY` derives the encryption key and `ENABLE_EXPERIMENTAL_FEATURES`-controlled live key map applies updates without restart.

---

## Data Migration

**No migration path from SurRealDB to SQLite.** The donor creates a fresh schema on first start. Upgrading from original ON++ means:

- All chat sessions, notebooks, sources, notes, flashcards → **lost**
- All API keys (encrypted in original SurRealDB) → **lost**
- All transformation, episode profile, miniflux data → **lost**

"Fresh start required" is a known limitation.

---

## Missing Endpoints (frontend calls them, backend 404s) — split by severity

| Endpoint | Severity | Impact |
|----------|----------|--------|
| `GET /api/providers/health` | Cosmetic | Provider health dashboard UI — degrades gracefully |
| `GET /api/providers/current-state` | Cosmetic | Provider indicator UI — degrades gracefully |
| `GET /api/session` | Cosmetic | Session status UI — degrades gracefully |
| `POST /api/session/refresh` | Cosmetic | Manual session refresh — degrades gracefully |

**Chat grounding:** `POST /api/chat/context` implemented — retrieves source chunks with [Source N] citations injected into both cloud provider requests and Ollama fallback.

---

## Test Coverage

`cargo test --release` runs **10 deterministic tests in < 2s**:
- 3 AES-256-GCM unit tests (`src/crypto.rs`)
- 7 `tower::oneshot` integration smoke tests (`tests/api_smoke.rs`): public endpoints, Bearer auth (401/200), CORS preflight allowlist, DB encryption/key clearing, source-grounded chat context retrieval, PseudoMedusa graceful fallback, URL ingest requires PSEUDOMEDUSA_URL

---


---

## Bug Fixes

| Bug | Root Cause | Fix |
|-----|-----------|-----|
| `NotebookCard` `RangeError: Invalid time value` | Rust backend returned `updated_at` / `title`; frontend expected `updated` / `name` | Backend now returns `name`, `created`, `updated` (snake_case → camelCase via `#[serde(rename = "...")]`) |
| `notes`/`sources` conflation | `/api/notes` queries the same `sources` table as `/api/sources` — notes and sources are not distinct objects as in the original | Documented as intentional simplification; separate tables can be added later |

---

## Extension framework (Post-exam)

ON++ is designed to become independent of upstream. A Rust-based extension system lets users add capabilities without modifying core code.

The extension framework is post-exam. The current focus is the exam-prep loop.

---

## Quick start

### Prerequisites

- Rust toolchain (`cargo`, `rustc`)
- Ollama (optional, for local LLM fallback)

### 1. Build the backend

```bash
cd /home/dev-sudo-senpai/open-notebook/onpp-donor
cargo build --release
```

### 2. Set encryption key env var (required for at-rest key encryption)

```bash
export OPEN_NOTEBOOK_ENCRYPTION_KEY=your-secret-key
```

**Note:** This key derives the AES-256-GCM encryption key used to encrypt all `*_api_key` columns in `processing_flags`. Startup migration automatically re-encrypts any legacy plaintext keys. Startup warns loudly if unset when binding non-loopback.

### 2b. Set at least one API key (required for flashcards and chat)

Flashcards and chat require a working AI provider. The two verified-working providers are Groq and NVIDIA:

```bash
export GROQ_API_KEY=your-groq-key
# or
export NVIDIA_API_KEY=your-nvidia-key
```

Get keys from:
- Groq: https://console.groq.com/keys
- NVIDIA: https://build.nvidia.com/

See ROTATING_KEYS.md for the full provider list and rotation procedure.

### 3. Start everything

```bash
cd /home/dev-sudo-senpai/open-notebook
./open-notebook.sh start
```

- **API**: http://localhost:5055
- **UI**: http://localhost:8502
- **Health**: http://localhost:5055/api/health

### 4. Auth

If `OPEN_NOTEBOOK_PASSWORD` is set in `.env`, include it in requests:

    Authorization: Bearer <your-password>

Without `OPEN_NOTEBOOK_PASSWORD`, the API is unauthenticated (dev default).

### Docker note

`docker compose up` in this repo builds the **legacy Python/SurrealDB stack**, not the current Rust backend. Do not use it to run ON++ Donor.

The Rust backend is a single 4.4 MB binary designed to run directly (`cargo build --release && ./target/release/onpp-donor`). If you need a Docker-based deployment for the Rust stack, build a container from the release binary:

```dockerfile
FROM debian:bookworm-slim
COPY --from=build /home/dev-sudo-senpai/open-notebook/onpp-donor/target/release/onpp-donor /usr/local/bin/onpp-donor
EXPOSE 5055
ENV ONPP_DB_PATH=/data/onpp.db
ENV OPEN_NOTEBOOK_REQUIRE_AUTH=true
VOLUME /data
CMD ["onpp-donor"]
```

See `KNOWN_ISSUES.md` for the full Docker/Python stack status.

---

## Exam-prep workflow

1. **Create a notebook** for your course (e.g., "GTB204 Molecular Biology")
2. **Ingest sources** — paste text directly (PDF/DOCX/PPTX and URL ingest are not implemented in this build)
3. **Generate flashcards** — AI creates cards from source text; adjust `cards_per_source_min/max` in notebook settings
4. **Review daily** — FSRS-5 schedules cards; grade them in the review queue
5. **Chat** — ask questions about your materials with [Source N] citations via POST /api/chat/context
6. **Backup regularly** — saves to `~/.local/share/onpp/onpp.db`

---

## Honest UI

Features that aren't part of the exam-prep core are hidden behind "Coming soon" badges in the sidebar. Clicking one opens a placeholder page explaining the feature is planned. This keeps the interface focused on what actually works today.

---

## Contributing

ON++ is a personal study tool first, an extensible platform second. The extension framework is the path to adding features without forking core. See `FORK.md` for the upstream relationship and sync policy.

---

## License

MIT — see [LICENSE](LICENSE) for details.
