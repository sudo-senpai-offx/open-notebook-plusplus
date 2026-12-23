# Open Notebook — Agent Rules (concise)

ON++ Donor Fullstack: Rust Axum + rusqlite + SQLite API (port 5055) serving a Next.js frontend (port 8502) via proxy. Optimized for 3GB SDM439 devices.

**Honest scope statement:** The donor implements the **core loop** (ingest → flashcards → review → chat). It does NOT implement ~15 features from the original ON++ (audio STT, image OCR, image captioning, TTS, podcast generation, course generation, social accounts, timetable, storytelling, style scorer, voice packs, session continuity service, cloud resume, context regulation/compaction, prompter service, Deepseek-web session management, Google AI Mode CDP path, Duck.ai VQD challenge). It is a **core-only foundation**, not a 1:1 replacement of the original feature surface. See "Feature Parity" below.

## Architecture: Split Binary (Donor)

| Layer | Technology | Port | Size | Notes |
|-------|-----------|------|------|-------|
| GUI | Next.js + Tailwind | 8502 | ~250KB (static) | Served from filesystem, NOT embedded in binary |
| Backend | Axum (Rust) | 5055 | 4.4 MB | Single binary, API-only |
| Database | SQLite (embedded) | — | ~2MB cache | Zero server process, WAL mode |
| Local LLM | Ollama (optional) | 11434 | ~500MB-1GB | llama3.2:1b-instruct-q2_k |
| Cloud Providers | 15 registered | 0MB | 2 verified working with just API key (Groq, NVIDIA); 2 configured but not verified (OpenRouter: TLS reset by server; Cloudflare: requires CLOUDFLARE_ACCOUNT_ID); 6 Tier 1 registered with hardcoded URLs but curl smoke test showed 0 of 6 tested return 200 on chat/completions (ai-horde: 000, pollinations: 000, ovhcloud: 200 on models, 404 on chat). Tier 2 (3 providers) non-functional (base_url=None, no CDP logic). Tier 3 (5 providers): Groq ✅ verified, NVIDIA ✅ verified, OpenRouter ❌ TLS reset, Cloudflare ❌ needs CLOUDFLARE_ACCOUNT_ID, Gemini not configured. Tier 4 (ollama) functional if Ollama installed. |

**Deployment note:** "Single binary" refers to the backend only. The frontend is served from `frontend/dist/` (or Next.js dev server) at runtime — it is NOT embedded in the 4.4 MB binary.

## Service Management

```bash
# Start everything (backend + frontend + Ollama)
./open-notebook.sh start

# Or start pieces individually
./open-notebook.sh status    # Check service health
./open-notebook.sh logs      # Tail all service logs
./open-notebook.sh stop      # Stop all services
./open-notebook.sh restart   # Stop then start

# Check backend health directly
curl http://localhost:5055/api/health

# Stop
pkill -f onpp-donor
pkill -f "next dev"

# Build backend
cd onpp-donor && cargo build --release

# Run benchmark
./benchmark.sh

# Frontend dev server (already managed by open-notebook.sh start)
cd frontend && npm run dev   # port 8502, proxies /api/* to 5055
```

## Fast Check

Before any change, run `cd onpp-donor && cargo build --release` and confirm green.

## Real Check

Never claim fixed without saving an artifact: ephemeral store capture + benchmark. Keep artifacts in `/tmp/oc-verify/` only; never commit.

## Disposable Fixtures

Fixtures for tests/verification are scratch-only. Generate fresh per run; do not check in fixture data.

## Hard Boundaries

- Never commit secrets. Credentials require `OPEN_NOTEBOOK_ENCRYPTION_KEY`.
- Async-first: every DB query, HTTP call, and AI call is `await`-ed.
- CORS enforces `ALLOWED_ORIGINS` allowlist (default: `http://localhost:8502,http://127.0.0.1:8502`) — see docs/DEPLOYMENT_HTTPS.md for LAN/TLS setup.
- Auth: `OPEN_NOTEBOOK_PASSWORD` enables constant-time Bearer auth on all `/api/*` endpoints except public status routes (`/api/health`, `/api/config`, `/api/auth/status`). Startup warns loudly if unset and binding non-loopback.
- **Security:** API keys stored in `processing_flags` are encrypted at rest with **AES-256-GCM** (SHA-256 derived key, random 96-bit nonce per field). Startup migration automatically re-encrypts legacy plaintext keys; `Some("")` clears to NULL; live key updates apply immediately without restart via `ENABLE_EXPERIMENTAL_FEATURES`-controlled live key map.
- SQLite embedded — no SurRealDB server process.
- No Tauri GUI.

## Feature Parity — What's Implemented vs Original

| Feature | Original ON++ | Donor | Status |
|---------|-------------|-------|--------|
| Notebook management | ✅ | ✅ | Full CRUD |
| Source ingestion (PDF, text, web) | ✅ | ✅ | Full CRUD |
| Flashcard generation (FSRS-5) | ✅ | ✅ | Generate + CRUD |
| Chat with sources | ✅ | ✅ | Provider chain + Ollama fallback; grounded via POST /api/chat/context with [Source N] citations |
| Settings / processing flags | ✅ | ✅ | Real DB-backed |
| Transformations | ✅ | ⚠️ Read-only | GET only, no POST/PUT writers |
| Episode profiles | ✅ | ⚠️ Read-only | GET only, no POST/PUT writers |
| Miniflux inbox | ✅ | ⚠️ Read-only | GET only, no POST/PUT writers |
| Recently viewed | ✅ | ✅ | Real DB-backed |
| Providers (15 registered) | ✅ | ⚠️ 2 verified | Tier 3: Groq ✅ verified, NVIDIA ✅ verified, OpenRouter ❌ TLS reset, Cloudflare ❌ needs CLOUDFLARE_ACCOUNT_ID, Gemini not configured; Tier 1 curl smoke test: 0 of 6 tested return 200 on chat/completions (ai-horde: 000, pollinations: 000, ovhcloud: 200 on models but 404 on chat; blockrun/kilo/meganova not tested); Tier 2 non-functional (base_url=None, no CDP logic); Tier 4 (ollama) functional if Ollama installed |
| Quotas | ✅ | ✅ | Real DB-backed |
| Notes | ✅ | ✅ | Stored in sources table |
| Attachments | ✅ | ✅ | Upload via provider chain |
| Audio STT (whisper) | ✅ | ❌ | Not implemented |
| Image OCR (tesseract) | ✅ | ❌ | Not implemented |
| Image captioning (NVIDIA VL) | ✅ | ❌ | Not implemented |
| TTS (piper, edge-tts) | ✅ | ❌ | Not implemented |
| Podcast generation | ✅ | ❌ | Episode profiles read-only only |
| Course generation | ✅ | ❌ | Not implemented |
| Social accounts / posts | ✅ | ❌ | Not implemented |
| Timetable | ✅ | ❌ | Not implemented |
| Storytelling | ✅ | ❌ | Not implemented |
| Style scorer | ✅ | ❌ | Not implemented |
| Voice packs | ✅ | ❌ | Not implemented |
| Session continuity service | ✅ | ❌ | Series/counters exist, service missing |
| Cloud resume service | ✅ | ❌ | Not implemented |
| Context regulation/compaction | ✅ | ❌ | Not implemented |
| Prompter service | ✅ | ❌ | Not implemented |
| Deepseek-web session mgmt | ✅ | ❌ | Provider registered, no cookie/CDP logic |
| Google AI Mode CDP path | ✅ | ❌ | Provider registered as generic OpenAI-compatible, no CDP |
| Duck.ai VQD challenge | ✅ | ❌ | Provider registered, no VQD logic |
| Streaming chat (SSE/WS) | Likely ✅ | ❌ | `axum ws` feature removed |

**Read-only endpoints are functional stubs:** `/api/transformations`, `/api/episode-profiles`, `/api/sources/inbox/miniflux` query real DB tables but have no POST/PUT writers. If tables are empty, they always return `[]`. Not stubs in code, but stubs in function until writers are added.

**Missing endpoints (frontend calls them, backend 404s) — split by severity:**

| Endpoint | Severity | Impact |
|----------|----------|--------|
| `GET /api/providers/health` | Cosmetic | Provider health dashboard UI — degrades gracefully |
| `GET /api/providers/current-state` | Cosmetic | Provider indicator UI — degrades gracefully |
| `GET /api/session` | Cosmetic | Session status UI — degrades gracefully |
| `POST /api/session/refresh` | Cosmetic | Manual session refresh — degrades gracefully |

**Chat grounding:** `POST /api/chat/context` implemented — retrieves source chunks with [Source N] citations injected into both cloud provider requests and Ollama fallback.

## Data Migration

**No migration path from SurRealDB to SQLite.** The donor creates a fresh schema on first start. Upgrading from original ON++ means:

- All chat sessions, notebooks, sources, notes, flashcards → **lost**
- All API keys (encrypted in original SurRealDB) → **lost**
- All transformation, episode profile, miniflux data → **lost**

"Fresh start required" is a known limitation. Documented here so users aren't surprised.

## Benchmark Results (SDM439 target, measured)

| Metric | Value |
|--------|-------|
| Binary Size | 4.4 MB |
| Startup Time | ~8ms |
| Idle RSS | ~13 MB (measured) |
| Threads | 13 |
| Avg Latency | 9ms |
| Concurrent (20) | 31ms |
| Idle RAM vs original (~600MB) | ~46x less |
| Binary vs original (~256MB) | ~60x smaller |
| Startup vs original (8-18s) | ~10x faster |

## Test Coverage

`cargo test --release` runs **8 deterministic tests in < 2s**:
- 3 AES-256-GCM unit tests (`src/crypto.rs`)
- 5 `tower::oneshot` integration smoke tests (`tests/api_smoke.rs`): public endpoints, Bearer auth (401/200), CORS preflight allowlist, DB encryption/key clearing, source-grounded chat context retrieval

## Discovery

Skill selection is driven by frontmatter load/don't-load boundaries, not by a list here.
