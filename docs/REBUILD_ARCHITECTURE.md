# ON++ Rebuild Architecture: Path B — Implementation Status

## Current Status: Core Loop Operational ✅

**Honest scope statement:** The donor implements the **core loop** (ingest → flashcards → review → chat). It does NOT implement ~15 features from the original ON++ (audio STT, image OCR, image captioning, TTS, podcast generation, course generation, social accounts, timetable, storytelling, style scorer, voice packs, session continuity service, cloud resume, context regulation/compaction, prompter service, Deepseek-web session management, Google AI Mode CDP path, Duck.ai VQD challenge). It is a **core-only foundation**, not a 1:1 replacement of the original feature surface. See "Feature Parity" below.

## Architecture: Split Binary (Donor)

ON++ Donor is now a split-binary fullstack: a Rust Axum + SQLite API backend (port 5055) plus a Next.js frontend (port 8502) that proxies `/api/*` to the backend. No Tauri, no SurRealDB, no Python uvicorn. No stubs — every endpoint that exists is database-backed.

### 1. Rust Axum Backend (`onpp-donor/`)

**Location**: `onpp-donor/src/`  
**Port**: 5055 (configurable via `ONPP_BIND_ADDR`)  
**Database**: SQLite (embedded, replaces SurRealDB server — zero background process)  
**Binary size**: 4.4 MB release  
**Startup**: ~8ms  
**Idle RSS**: ~13 MB

#### Endpoints implemented (30+, all real DB-backed):

| Endpoint | Method | Status | Backed by |
|----------|--------|--------|-----------|
| `/api/health` | GET | ✅ | DB reachability + provider registry |
| `/api/system/probe-internet` | GET | ✅ | HTTP HEAD probes |
| `/api/config` | GET | ✅ | Runtime config |
| `/api/auth/status` | GET | ✅ | `OPEN_NOTEBOOK_PASSWORD` env var |
| `/api/credentials/status` | GET | ✅ | `processing_flags` API keys + env vars |
| `/api/credentials/env-status` | GET | ✅ | Env var checks per provider |
| `/api/recently-viewed` | GET | ✅ | `recently_viewed` table |
| `/api/settings` | GET | ✅ | `processing_flags` + `runtime_settings` |
| `/api/settings/processing-flags` | GET/PUT | ✅ | `processing_flags` table |
| `/api/transformations` | GET | ✅ | `transformations` table |
| `/api/episode-profiles` | GET | ✅ | `episode_profiles` table |
| `/api/providers` | GET | ✅ | `ProviderRegistry` (15 providers) |
| `/api/providers/status` | GET | ✅ | Registry + circuit breaker state |
| `/api/providers/circuit-breakers` | GET | ✅ | `circuit_breaker_state` table |
| `/api/providers/circuit-breakers/{id}/reset` | POST | ✅ | `circuit_breaker_state` table |
| `/api/services/quota` | GET | ✅ | `quota_counters` table |
| `/api/services/quota/{provider}` | PUT | ✅ | `quota_counters` table |
| `/api/chat/sessions` | GET/POST | ✅ | `sessions` table |
| `/api/chat/sessions/{id}` | GET/PUT/DELETE | ✅ | `sessions` table |
| `/api/chat/execute` | POST | ✅ | Provider chain + `turns` table + grounded chat via POST /api/chat/context with [Source N] citations |
| `/api/sessions/{id}/series` | GET | ✅ | `sessions` table |
| `/api/sessions/{id}/counters` | GET | ✅ | `turns` table |
| `/api/sources` | GET/POST | ✅ | `sources` table |
| `/api/sources/{id}` | GET | ✅ | `sources` table |
| `/api/sources/inbox/miniflux` | GET | ✅ | `miniflux_inbox_items` table |
| `/api/notebooks` | GET/POST | ✅ | `notebooks` table |
| `/api/notebooks/{id}` | GET/PUT/DELETE | ✅ | `notebooks` table |
| `/api/notes` | GET/POST | ✅ | `sources` table |
| `/api/notes/{id}` | GET/PUT/DELETE | ✅ | `sources` table |
| `/api/flashcards` | GET/POST | ✅ | `flashcards` table |
| `/api/flashcards/{id}` | GET/PUT/DELETE | ✅ | `flashcards` table |
| `/api/flashcards/generate` | POST | ✅ | Provider chain + `flashcards` table |
| `/api/attachments/upload` | POST | ✅ | Provider chain upload |

#### SQLite Database Schema (16 tables):

- `sessions`, `turns`, `sources`, `processing_flags`
- `quota_counters`, `circuit_breaker_state`, `rate_limit_state`, `pending_jobs`
- `runtime_settings`, `provider_current_state`, `flashcards`, `notebooks`
- `transformations`, `episode_profiles`, `recently_viewed`, `miniflux_inbox_items`

SQLite PRAGMA optimizations: WAL mode, NORMAL sync, 2MB page cache, MEMORY temp_store, 64MB mmap, WAL autocheckpoint 1000 pages.

#### Provider Registry (15 registered, 2 verified):

| Tier | Providers | Functional? |
|------|-----------|-------------|
| Tier 1 (zero-config) | ovhcloud, kilo, blockrun, ai-horde, pollinations, meganova | ⚠️ Registered with hardcoded URLs but curl smoke test: 0 of 6 tested return 200 on chat/completions (ai-horde: 000, pollinations: 000, ovhcloud: 200 on models but 404 on chat) |
| Tier 2 (session-cookie) | deepseek-web, google-ai-mode, duck-ai | ❌ base_url=None, no CDP logic — non-functional |
| Tier 3 (API key) | groq, nvidia, openrouter, gemini, cloudflare-workers | Groq ✅ verified, NVIDIA ✅ verified, OpenRouter ❌ TLS reset by server, Cloudflare ⚠️ account_id configured in .env but live inference unverified (needs valid CLOUDFLARE_API_TOKEN), Gemini not configured |
| Tier 4 (local) | ollama | ✅ Functional if Ollama installed at localhost:11434 |

**Provider limitations:**
- `deepseek-web`, `google-ai-mode`, `duck-ai` are registered as generic `OpenAICompatibleProvider` with `base_url: None` — no CDP, no VQD, no cookie handling. They are non-functional placeholders.
- No `google_ai_mode.rs` provider file exists — bugs 2-4 from the Python version were NOT ported because the logic doesn't exist.
- Tier 3 providers (`groq`, `nvidia`, `openrouter`, `gemini`, `cloudflare-workers`) have hardcoded default `base_url` values in `state.rs` — users set just an API key. OpenRouter TLS reset and Cloudflare account_id requirement are separate issues from base_url configuration.


## Missing Endpoints (frontend calls them, backend 404s) — split by severity

| Endpoint | Severity | Impact |
|----------|----------|--------|
| `GET /api/providers/health` | Cosmetic | Provider health dashboard UI — degrades gracefully |
| `GET /api/providers/current-state` | Cosmetic | Provider indicator UI — degrades gracefully |
| `GET /api/session` | Cosmetic | Session status UI — degrades gracefully |
| `POST /api/session/refresh` | Cosmetic | Manual session refresh — degrades gracefully |

**Chat grounding:** `POST /api/chat/context` implemented — retrieves source chunks with [Source N] citations injected into both cloud provider requests and Ollama fallback.

### 2. Next.js Frontend (`frontend/`)

**Port**: 8502  
**Proxy**: `/api/*` → `http://localhost:5055/api/*` (via `next.config.ts` rewrites)  
**Turbopack fix**: `transpilePackages: ["lucide-react"]` added  
**Service worker fix**: `_next/static/` chunks now network-first (was cache-first)

### 3. Service Orchestrator (`open-notebook.sh`)

Manages: Rust binary backend (5055), Next.js dev server (8502), Ollama (11434, optional). No SurRealDB, no Python uvicorn, no Tauri.

### What Was Removed

- Tauri GUI project — replaced by Next.js frontend
- SurRealDB server — replaced by embedded SQLite
- Python uvicorn backend — replaced by Rust Axum binary
- Embedded React from Rust binary — binary is API-only now

---

### Test Results

| Test | Result |
|------|--------|
| All backend endpoints | 200 OK, real SQLite data (4 cosmetic endpoints 404: `/api/providers/health`, `/api/providers/current-state`, `/api/session`, `/api/session/refresh`) |
|cargo test --release | 8/8 tests pass (< 2s): 3 AES-256-GCM unit tests + 5 integration smoke tests |

### Storage Savings

| Metric | Before | After |
|--------|--------|-------|
| Total repo size | 90.8GB | ~4.6GB |
| `.git` directory | 54GB | 30MB |
| New Rust backend | — | 4.4 MB |

### How to Run

```bash
cd /home/dev-sudo-senpai/open-notebook

# Start everything
./open-notebook.sh start

# API: http://localhost:5055
# UI:  http://localhost:8502
# Health: http://localhost:5055/api/health

# Build backend only
cd onpp-donor && cargo build --release

# Check status
./open-notebook.sh status

# Stop all
./open-notebook.sh stop
```

---

### Architecture Decision Record

| Decision | Rationale |
|----------|-----------|
| Rust Axum + SQLite backend | Single binary, 4.4 MB, ~8ms startup, ~13MB idle RSS — ideal for 3GB SDM439 |
| Next.js frontend (separate process) | Proxies `/api/*` to backend; no embedded UI in binary |
| SQLite embedded (no server) | Zero background process, ~2MB cache, WAL mode |
| No Tauri GUI | Binary is API-only; frontend runs as Next.js dev server |
| 15 providers in registry | Cloud-first with Ollama local fallback on Tier 4 |
| No stubs | Every endpoint returns real SQLite data; empty = no data yet |

---

### Feature Parity — What's Implemented vs Original

| Feature | Original | Donor | Status |
|---------|----------|-------|--------|
| Notebook management | ✅ | ✅ | Full CRUD |
| Source ingestion | ✅ | ✅ | Full CRUD |
| Flashcard generation (FSRS-5) | ✅ | ✅ | Generate + CRUD |
| Chat with sources | ✅ | ✅ | Provider chain + Ollama fallback; grounded via POST /api/chat/context with [Source N] citations |
| Settings / processing flags | ✅ | ✅ | Real DB-backed |
| Transformations | ✅ | ⚠️ Read-only | GET only, no writers |
| Episode profiles | ✅ | ⚠️ Read-only | GET only, no writers |
| Miniflux inbox | ✅ | ⚠️ Read-only | GET only, no writers |
| Recently viewed | ✅ | ✅ | Real DB-backed |
| Providers (15) | ✅ | ✅ | Registry + status |
| Quotas | ✅ | ✅ | Real DB-backed |
| Notes | ✅ | ✅ | In sources table |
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
| Deepseek-web session mgmt | ✅ | ❌ | Provider registered, no CDP logic |
| Google AI Mode CDP path | ✅ | ❌ | Provider registered as generic OpenAI-compatible |
| Duck.ai VQD challenge | ✅ | ❌ | Provider registered, no VQD logic |
| Streaming chat (SSE/WS) | Likely ✅ | ❌ | `axum ws` feature removed |

---

### Data Migration

**No migration path from SurRealDB to SQLite.** The donor creates a fresh schema on first start. Upgrading from original ON++ means:

- All chat sessions, notebooks, sources, notes, flashcards → **lost**
- All API keys (encrypted in original SurRealDB) → **lost**
- All transformation, episode profile, miniflux data → **lost**

---

### Security

| Aspect | Original | Donor | Status |
|--------|----------|-------|--------|
| API key at-rest encryption | ✅ | ✅ AES-256-GCM | Keys encrypted via SHA-256-derived key + random nonce |
| Auth password middleware | ✅ | ✅ | Constant-time Bearer auth on write endpoints |
| CORS | Configured origins | ✅ Restricted | `ALLOWED_ORIGINS` allowlist |
| Write endpoints auth-gated | ✅ | ✅ | `OPEN_NOTEBOOK_PASSWORD` required for POST/PUT/DELETE |

API keys stored in `processing_flags` are encrypted at rest with AES-256-GCM. `OPEN_NOTEBOOK_ENCRYPTION_KEY` derives the encryption key; startup migration re-encrypts legacy plaintext keys automatically.
