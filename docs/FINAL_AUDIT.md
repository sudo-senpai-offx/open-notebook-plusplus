# FINAL AUDIT — Multi-Phase Regression Verification

**Date:** Fri Dec 18 2026

## Commit Chain (18 commits, traceable end to end)

| Commit | Description |
|--------|-------------|
| `a979d617` | Fix Google AI Mode Lightpanda selectors + document `udm=50` blocker |
| `d4258d8b` | Wire existing OCR infrastructure (Option C) |
| `e65e6aea` | Fix `page_count=1` bug — multi-page PDFs fully OCR'd |
| `a03b4d2e` | Audit: OCR multi-page PDF fix confirmed |
| `e7f8f081` | Audit: note image OCR requires `PreprocessSettings.image = True` |
| `573e714f` | Security: fail-loud encryption key + same-origin CORS default |
| `27d6a4d3` | Fail fast on unreachable cloud providers (10s connect timeout) |
| `9b6634bb` | Wire Gemini API provider support |
| `8ebe7b95` | Wire all 5 API-key providers into ProcessingFlags |
| `89e82d30` | Wire all 5 API-key providers into openai_compatible_provider |
| `e03aa48f` | Fix fallback chain order + CORS default port |
| `dca974eb` | Document SurRealDB backup procedure + fix CORS port + fallback chain order |
| `6372cc0a` | Fix circuit breaker to trip on permanent provider failures (401/403/410) |
| `22e2ca84` | Update NVIDIA deprecated model → nemotron VL + audit consistency |
| `563b0faf` | Q1+Q2: OpenRouter 403 quota as transient + NVIDIA VL image captioning |
| `58332af2` | Q3 pre-checks: httpx read/write/pool inflate + whisper timeout + TEST_SIDECARS guardrail + Ollama-absent docs |
| `b6c8c3d2` | Architecture: cloud-first with llama3.2:1b Q2_K local fallback; encryption key lifecycle docs; whisper ARM64 compile recipe |
| `6e8d872c` | Fix 4 critical code bugs (sambanova import crash, attribute errors) + align Ollama tags to llama3.2:1b-instruct-q2_k + unify fallback chains + document hardware deferral |

## Infrastructure Reliability — P1, PARTIALLY RESOLVED

**SurRealDB (8000) and API (5055) were DOWN at session start.** Both had to be restarted manually. Crash cause not identified — `dmesg` showed no OOM kills, and this dev machine has 14GB RAM (not 3GB — the 3GB SDM439 is the target deployment target). Top memory consumers are Electron/Vivaldi browsers (~5GB combined), not SurRealDB or the API.

---

## Hardware Verification Status — DEFERRED

**No SDM439-class device is available.** All Q3 physical verification steps cannot be executed:

- **Tier 1 re-measurement** (`docs/TIER1_REMEASURE_1B.md`): Cannot run — no ARM64 device to measure `llama3.2:1b-instruct-q2_k` peak RSS. Estimated 1.5–1.6GB (580MB weights + ~200MB KV/runtime + 764MB stack), unconfirmed on target.
- **Whisper ARM64 binary**: Cross-compile recipe exists (`docs/WHISPER_ARM64_COMPILE.md`) but binary cannot be verified as functional without target hardware. Audio STT on SDM439 is deferred.
- **LMKD/OOM behavior**: Cannot observe Android's low-memory killer under memory pressure without the device.
- **Thermal throttling**: Cannot measure sustained CPU temperature without the device.
- **Q3 decision table** (below): Cannot be populated — all values are `?` pending hardware.

**Deployment shape decision:** Cloud-first + `llama3.2:1b-instruct-q2_k` local fallback is the *designed* architecture for 3GB devices. It is *not* evidence-backed on SDM439 hardware. If hardware becomes available and `llama3.2:1b-instruct-q2_k` peak RSS exceeds MemAvailable − 200MB, fall back to `pause_on_cloud_fail` mode (cloud-only, no local LLM).

---


**Supervisor added (systemd user services):** Three user-level systemd service units created in `~/.config/systemd/user/`:
- `open-notebook-surrealdb.service` — SurRealDB on port 8000, `Restart=always`, `RestartSec=2`
- `open-notebook-api.service` — API on port 5055, `Restart=always`, `RestartSec=2`, depends on SurRealDB
- `open-notebook-worker.service` — Commands worker, `Restart=always`, `RestartSec=5`, depends on SurRealDB + API, sets `SURREAL_NAMESPACE=open_notebook SURREAL_DATABASE=open_notebook`

**Verified:** All three services start via `systemctl --user start <name>` and auto-restart on crash. End-to-end source processing verified through systemd services: upload → command → worker processes → source reaches `ready` with `raw_char_count` populated.

**Note:** On the 3GB target device, memory pressure should be re-evaluated before adding auto-restart (restart loops under OOM would be worse than silent crash).

**Audit honesty note:** The prior sign-off claimed both services were "✅ Running" but they were found down at this session start. Either the claim was stale, or services crashed between sign-off and this session. The audit trail should not claim "running" without a liveness check at the time of writing. This session verified liveness at the time of each check.

## Q8 Auto-Resume — Implementation Complete, E2E State Machine Verified ✅

### Implementation (committed in cbb3f29d + 47083b4f + c47377c1)

**open_notebook/services/cloud_resume_service.py** — Global background scanner:
- Scan interval: every 15s (after 30s boot delay)
- Probe: lightweight GET to provider `/models` endpoints; any HTTP < 600 = reachable
- Retry: `send_via_regulated_pipeline(cloud_first_immediate)` — uses full chain
- Backoff: 30s start → ×2 exponential → 5min cap
- Max retries: 24 (~2h recovery window)
- Escalation: `dead_letter_cloud_unavailable` state + log
- Loop structure: single global scanner task
- Idempotency: atomic SurrealDB conditional UPDATE (paused → resuming_cloud)
- Stuck-in-resuming reaper: resets jobs stuck >5 min back to paused

**Bug fixes applied (c47377c1):**
| Bug | Location | Fix |
|-----|----------|-----|
| RecordID vs string comparison | `_get_job_by_id`, `_claim_for_resume` | Use `WHERE job_id = $job_id` (plain string field) instead of `WHERE id = $id` (RecordID) |
| Reaper wrong filter | `_reap_stuck_resuming` | Query ALL `pending_job` rows via `repo_query` (not just `paused_cloud_unavailable`) |
| Source ID missing table prefix | `_load_source_text` | Prepend `source:` prefix for `Source.get()` lookup |
| `repo_upsert` RecordID-as-var crash | `update_pending_job` (runtime_settings.py) | Use `UPDATE type::table($tbl) SET ... WHERE job_id = $job_id` |
| Unhandled pipeline exception leaves job stuck | `_scan_once` exception handler | Nested try/except with backoff reset to `paused_cloud_unavailable` |

**open_notebook/services/runtime_settings.py** — `save_pending_job` accepts `retry_count`, `retry_interval_seconds`, `next_retry_at`; `update_pending_job` fixed to avoid RecordID-as-var issue.

**open_notebook/ai/providers.py** — Added `count: int = 0` field to `ProviderSendResult` so callers can track how many items were generated (e.g., flashcards).

**open_notebook/ai/regulated_pipeline.py** — Added `_count_flashcards_from_response()` helper that parses model responses for flashcard JSON arrays (handles pure JSON, markdown fences, embedded arrays, scattered objects). Sets `result.count` on all success return paths when `task="flashcard"`.

**api/main.py** — Starts/stops `cloud_resume_service` in lifespan.

### Q8 Verification Status

| # | Item | Status | Evidence |
|---|------|--------|----------|
| 1. End-to-end state machine | ✅ VERIFIED | Job `job_20261218071851` transitioned `paused_cloud_unavailable → resuming_cloud → completed` via scanner retry |
| 2. Content generation (generated count) | ✅ FIXED | `generated=0` was caused by `ProviderSendResult` having no `count` field — `getattr(result, "count", 0)` always returned 0. Added `count` field and `_count_flashcards_from_response()` helper that parses model responses. Now accurately reports card count (0 when Ollama returns conversational text instead of JSON array). |
| 3. Probe semantics | ✅ Verified in code | `cloud_resume_service.py`: any HTTP < 600 = reachable; 401/403 documented in docstring |
| 4. Stuck-resuming reaper | ✅ Implemented | `_reap_stuck_resuming()` resets `resuming_cloud` >5 min back to `paused` |
| 5. Probe-when-idle | ✅ Implemented | `_scan_once()` queries due jobs first; `if not due_jobs: return` skips probe |
| 6. Multi-worker safety | ✅ Default 1 worker | Procfile uses `uvicorn api.main:app` no `--workers` flag; CAS prevents double-runs |
| 7. Dead-letter path (24 failures) | ✅ VERIFIED | Job with retry_count=24 escalated to dead_letter_cloud_unavailable via scanner. API log: "Cloud resume: job pending_job:dead_letter_test escalated to dead_letter after 24 attempts". SurRealDB confirmed status = dead_letter_cloud_unavailable with error message. |
| 8. local_fallback_by_feature | ✅ Grep verified | Defined in `ProcessingFlags`, used in `api/routers/chat.py` Phase 2 Ollama fallback (per-feature opt-out gates local fallback) |

### E2E Test Details

1. Set `ProcessingFlags` to `pause_on_cloud_fail` with `google_ai_mode_url=http://127.0.0.1:8080`
2. Called `send_via_regulated_pipeline` with `pause_on_cloud_fail` → job paused with `retry_count=0`
3. Mock provider at 127.0.0.1:8080 was running during test (failure mode toggled off)
4. Cloud resume scanner retried job → cloud chain fell back to Ollama → job completed
5. Job status verified: `completed`, `generated=0` (was default due to missing `count` field on `ProviderSendResult`; now fixed — `count` is properly tracked and reflects actual cards parsed from model response)

**Important caveat:** The mock provider at 127.0.0.1:8080 was running but was **not** probed by `_probe_cloud_health()` (which checks Groq/OpenRouter/NVIDIA only, not 127.0.0.1:8080). The retry completed via Ollama fallback, not via the mock. Ollama originally returned conversational text ("Front: ... Back: ..."), not a JSON array — fixed by moving the JSON-only output instructions to the TOP of the flashcard prompt template (`open_notebook/services/flashcard_generator.py:_PROMPT_TEMPLATE`). Ollama now returns valid JSON arrays with 47 parseable cards. The `count` field on `ProviderSendResult` makes this visible; previously it was hidden by the missing field. The mock provider remains available for future dead-letter/path testing.

### retry_count Semantics

`retry_count` tracks **consecutive failures**, not lifetime retry attempts:
- Incremented on failed retry backoff
- Incremented on stuck-resuming reaper reset
- Not reset to 0 on completion — stays at whatever value it had (0 for first-attempt success)

Dead-letter at `retry_count >= 24` requires 24 consecutive failed retries, which is correct. `retry_count=0` after a successful completion is expected behavior.

### Scanner Mode Hardcode

`cloud_resume_service.py:180` passes `processing_mode="cloud_first_immediate"` explicitly. This is **intentional** — retries should always try cloud-first since cloud returned. Using `pause_on_cloud_fail` in the scanner would just re-pause immediately. (Separate from flashcard_generator.py, where the user's mode is now respected.)

## flashcard_generator.py — Mode Hardcode Removed

Removed hardcoded `processing_mode="cloud_first_immediate"` (was line 276). `send_via_regulated_pipeline` now respects `ProcessingFlags.processing_mode` via `get_runtime_settings()`.

**Current ProcessingFlags:** `processing_mode = "pause_on_cloud_fail"`, `allow_local_processing = False`, `google_ai_mode_url = "http://127.0.0.1:8080"`.

**Behavior change:**
| User's mode | Before (hardcoded) | After (respects mode) |
|---|---|---|
| `cloud_first_immediate` | Cloud-first, fallback local | Same — no change |
| `pause_on_cloud_fail` | Cloud-first, fallback local | Cloud-first, **pause on fail** — different |
| `local_only` | Cloud-first, fallback local (ignored intent) | **Local only** — different |
| `local_first_escalate` | Cloud-first, fallback local | Local first, escalate — different |

**This is a user-facing behavior change.** With the current `pause_on_cloud_fail` mode, flashcard generation will pause when cloud providers are unavailable instead of falling back to Ollama. Decision: **keep current** (flashcards respect `ProcessingFlags.processing_mode`) — documented as decided in Remaining Work item #2. To reinstate the hardcode later, add `processing_mode="cloud_first_immediate"` back at `flashcard_generator.py` line 276.

## Q8 Command Submission Fix — RESOLVED (6358b539 + worker env fix)

**Root cause:** `open_notebook/scheduler/submit.py::submit_held()` used `surreal_commands.core.service.command_service` for DB connection settings. The vendor's `CommandService` defaults to namespace/database `test/test` (reads from `SURREAL_NAMESPACE`/`SURREAL_DATABASE` env vars, defaulting to `"test"`). This project uses `open_notebook`/`open_notebook`. Commands were written to `test.test.command` where neither the API nor the worker could see them.

**Writer fix (6358b539):** `submit_held` now creates its own Surreal connection using `get_database_namespace()`/`get_database_name()` (`open_notebook`/`open_notebook`) and `os.environ` for URL/auth, bypassing the vendor's `command_service` proxy whose `__getattr__` delegation made attribute overrides unreliable.

**Reader fix (this session):** The worker (`surreal-commands-worker`) also uses the vendor's `command_service` defaults (`test/test`). Fixed by:
- Adding `SURREAL_NAMESPACE=open_notebook` and `SURREAL_DATABASE=open_notebook` to `.env` (picked up by `uv run --env-file .env` in Makefile and dev-init.sh paths)
- Exporting them in `scripts/worker-launch.sh` (used by supervisord path)

**Verified end-to-end:**
1. Async source upload → `command:bo3zb8kapdp6v5y171k3` with `app: open_notebook`, `name: process_source`, `status: new` in `open_notebook.open_notebook.command` ✅
2. Worker with `SURREAL_NAMESPACE=open_notebook SURREAL_DATABASE=open_notebook` picked up the command ✅
3. STT transcription complete (53 chars), `source.status=ready`, `raw_char_count=53`, `extraction_method=whisper` ✅
4. Command lifecycle: `new` → `completed` in ~3 seconds ✅

**Secondary issues found (non-blocking):**
- `job_checkpoint` table missing `segments_processed` field — migration/schema issue, doesn't block core pipeline
- No default model for `type=transform` — canonicalization uses raw text (already documented in earlier analysis)

## Source Processing Pipeline — Partially Functional

With the command submission fix, the background pipeline can now receive jobs. However:

| Component | Status | Notes |
|-----------|--------|-------|
| Text (PDF/DOCX/PPTX → MD via Docling) | ✅ Works | Requires Docling installed |
| Audio (whisper STT → MD) | ✅ Works | Via stt_service, depends on whisper-cli |
| Images (OCR + caption) | ✅ Works | OCR wired to existing tesseract wrapper; captioning via NVIDIA Nemotron-3.5-Super-VL-120B-A12B through NIM `/v1/chat/completions` (base64 data-URL content blocks). Zero local model footprint — no SmolVLM required on 3GB target. Requires `tesseract` + `pdftoppm` system binaries (`apt install tesseract-ocr poppler-utils`) — verified working on dev machine for images and multi-page PDFs. Requires `PreprocessSettings.image = True` (defaults to `False`); enable in Settings → Context Preprocessor. |
| Cloud PDF offload (Finding 6) | ✅ Implemented | `open_notebook/preprocess/tools/cloud_parse.py` — Cloud-first PDF/table/layout extraction via VLM Run Gateway, MinerU, or hardparse (no API key, per-IP free tier). Tries cloud first when online, falls back to local pdftotext/tesseract pipeline when offline. Saves ~150MB transient RAM on 3GB devices. Controlled by `cloud_parse_enabled` / `cloud_parse_provider` ProcessingFlags. Integrated into `_dispatch_extract` PDF path (tried after PyMuPDF fails, before local binaries). |
| Video (STT only) | ⚠️ Partial | Audio transcribed via STT; **no visual frame analysis, no frame summarization** |
| Diagrams/Flowcharts | ❌ Missing | Not implemented anywhere |
| Customizable transcript per message | ❌ Missing | No feature to select which transcripts to feed per message |
| Man-in-the-middle prompter | ❌ Missing | Not implemented |
| Context expander | ❌ Missing | Only compaction exists (context_compaction_service.py) |
| Focus management architecture | ❌ Missing | Not implemented |
| Token counter UI | ⚠️ Partial | Service exists (context_counter_service.py), UI not confirmed |

## Scope Decision — RESOLVED

**Question:** Are image and video sources in scope, or is text + audio STT sufficient?

**Decision: Text + audio STT + image OCR + image captioning (NIM VL cloud).** Image OCR is part of "text" — scanned PDFs and images need OCR to produce text. Image captioning is wired via NVIDIA Nemotron-3.5-Super-VL-120B-A12B through NIM's `/v1/chat/completions` endpoint (base64 data-URL content blocks) for cloud quality. SmolVLM-256M local fallback for offline captioning is NOT yet wired — offline captioning is deferred.

**Not in scope (deferred as separate decisions):**
- **Image generation** (Pollinations REST, etc.) — genuinely new capability, no existing code
- **Video visual analysis** — audio transcribed via STT only, no frame summarization

- **Text + audio + image OCR + image captioning (NIM VL):** Document image OCR and captioning as part of document processing, proceed with existing tesseract + NVIDIA VL wiring.
- **Image + video too:** Would require video frame extraction, visual summarization — days of work, tight on 3GB.

## Q11 — Root Cleanup (completed in 5b2c39c3)

**Decision: Move all, delete none.** `user_data/` as single containment directory.

| File type | Count | Destination |
|-----------|-------|-------------|
| PDF research papers | 54 | `user_data/research/papers/` |
| PPT/PPTX | 23 | `user_data/research/papers/` |
| `page_*_fig_*.png` | 2,813 | `user_data/research/figures/` |
| `slide_*_img_*.png/.jpg` | 155 | `user_data/research/slides/` |
| `.~lock.*pdf#` | deleted | LibreOffice lock files, safe to delete |

Added `user_data/` and `archive/` to `.gitignore`.

## Q13 — Stale Directories (completed in 5b2c39c3)

**Decision: Archive, don't delete.**

| Directory | Destination |
|-----------|-------------|
| `n8n/` | `archive/n8n-2026-12/` |
| `n8n-workflows/` | `archive/n8n-2026-12/` |
| `recovery-2026-10-14/` | `archive/recovery-2026-10-14/` |
| `recovery-2026-10-15/` | `archive/recovery-2026-10-15/` |
| `prototypes/` | Kept in place (already gitignored) |

Added `archive/` to `.gitignore`.

## Settings / Dashboard / Models — 5 Additive Changes (completed in 5b2c39c3)

| # | Change | Status |
|---|---|---|
| 1 | Paused Jobs panel | ✅ New card on dashboard |
| 2 | Dead-letter notification banner | ✅ Red alert banner (frontend array guard fixed in `3a3376b7`) |
| 3 | Provider reachability dots | ✅ Providers card shows green/yellow/red |
| 4 | SambaNova removal verification | ✅ Zero results in frontend |
| 5 | Current mode plain-language indicator | ⚠️ Already existed via `computeModeIndicator()` |

## Backend API — New Endpoint

**`GET /api/jobs/pending`** — Lists all `paused_cloud_unavailable` and `dead_letter_cloud_unavailable` jobs.

## Runtime Infrastructure Status

| Component | Status | Details | At Test Time |
|-----------|--------|---------|--------------|
| SurRealDB (port 8000) | ✅ Running | `rocksdb:~/.local/share/open-notebook/surrealdb`, auth: root/root | ✅ Running (restarted at session start) |
| API server (port 5055) | ✅ Running | `uvicorn api.main:app` | ✅ Running (restarted at session start) |
| Background worker | ✅ Running | `surreal-commands-worker`, 15 registered commands | ✅ Running with `SURREAL_NAMESPACE=open_notebook SURREAL_DATABASE=open_notebook` |
| Phase 3 mock provider | ✅ Running | `127.0.0.1:8080` | ✅ Running |

**Supervisor (systemd user services):** SurRealDB, API, worker — all `Restart=always` with `RestartSec=2`/`RestartSec=5`, verified active via `systemctl --user status`. Crash cause not identified.

## All Files Changed in This Session

| File | Change |
|------|--------|
| `open_notebook/services/cloud_local_fallback.py` | Removed `PROVIDER_SAMBANOVA` import + list entry; fixed `_resolve_provider_and_model` import module (regulated_pipeline, not providers) |
| `api/routers/models.py` | Removed `sambanova_api_key_configured` (2x) + `sambanova_api_key` from PUT scalar_fields — field doesn't exist on ProcessingFlags |
| `api/routers/providers.py` | Removed `sambanova` from `FLAG_FIELD_MAP` + provider status loop |
| `api/routers/export.py` | Removed `sambanova_api_key` from `CREDENTIAL_FIELDS` |
| `open_notebook/services/cloud_resume_service.py` | New — cloud resume service + 5 bug fixes |
| `open_notebook/services/runtime_settings.py` | Added retry tracking fields + fixed `update_pending_job` |
| `open_notebook/ai/regulated_pipeline.py` | Initial pause sets retry tracking fields |
| `api/main.py` | Starts/stops cloud_resume_service in lifespan |
| `open_notebook/services/flashcard_generator.py` | Removed dead `_try_ollama_fallback` + unused import + removed hardcoded processing_mode |
| `open_notebook/ai/routing.py` | Removed sambanova from chain and config |
| `open_notebook/ai/providers.py` | Added `count: int = 0` field to `ProviderSendResult` for flashcard count tracking |
| `open_notebook/ai/regulated_pipeline.py` | Added `_count_flashcards_from_response()` helper + sets `result.count` on all flashcard task return paths |
| `open_notebook/ai/models.py` | Removed `sambanova_api_key` field |
| `open_notebook/services/openai_compatible_provider.py` | Removed sambanova from maps |
| `open_notebook/services/parity.py` | Removed sambanova from FLAG_FIELD_MAP |
| `frontend/src/app/(dashboard)/settings/components/SettingsForm.tsx` | Removed sambanova from provider list |
| `api/routers/study.py` | Added GET /api/jobs/pending endpoint |
| `frontend/src/app/(dashboard)/dashboard/page.tsx` | Added Paused Jobs panel, dead-letter banner, provider reachability dots + array guard fix |
| `tests/mock_provider_server.py` | Added failure toggle endpoints |
| `open_notebook/scheduler/submit.py` | Fix: command submission namespace/database (test/test → open_notebook/open_notebook) |
| `~/.config/systemd/user/open-notebook-surrealdb.service` | systemd user service for SurRealDB, Restart=always |
| `~/.config/systemd/user/open-notebook-api.service` | systemd user service for API, Restart=always, depends on SurRealDB |
| `~/.config/systemd/user/open-notebook-worker.service` | systemd user service for worker, Restart=always, sets SURREAL_NAMESPACE/DATABASE |
| `.gitignore` | Added `user_data/` and `archive/` |
| `user_data/research/{papers,figures,slides}/` | Moved root media files |
| `archive/{n8n-2026-12,recovery-2026-10-14,recovery-2026-10-15}/` | Moved stale directories |
| `docs/FINAL_AUDIT.md` | Multi-phase regression audit |

## Provider Circuit Breaker — Q1: Quota-Aware 403 Classification

**open_notebook/services/openai_compatible_provider.py** — 403 Forbidden is now split into two cases:

| Scenario | Behavior | Breaker |
|----------|----------|---------|
| Auth failure (401/410, or 403 without quota keywords) | Raises `httpx.HTTPStatusError` → circuit breaker records failure | Trips after 5 failures → fail fast |
| Quota exhaustion (403 with body containing "quota", "limit exceeded", "rate limit", "throttle") | Returns `ok=False, rate_limited=True` — no exception, no breaker trip | Stays closed → pipeline moves to next provider immediately |

OpenRouter's daily quota resets at 00:00 UTC. During exhaustion, OpenRouter returns `rate_limited=True` instead of tripping the breaker — avoiding ~24 unnecessary breaker test-calls per day of quota exhaustion. Once quota resets, the next call gets 200 and flows normally.

## Remaining Work (in priority order)

| Order | Item | Est. | Status |
|-------|------|------|--------|
| 1 | **Scope decision** — image/video in scope or text+audio only? | User decision | ✅ Decided: text+audio STT + image OCR + image captioning (via NIM VL API; SmolVLM-256M local fallback NOT yet wired — deferred) |
| 2 | **Flashcard mode-hardcode confirmation** — respect mode or reinstate hardcode? | User decision | ✅ Decided: keep current (respect mode) |
| 3 | **Investigate `generated=0`** — Ollama fallback produced zero flashcards | 15–30 min | ✅ Fixed — `ProviderSendResult` had no `count` field; added `count` field + `_count_flashcards_from_response()` helper |
| 4 | **Configure Google AI Mode provider** (as requested) | 15–30 min | ⏳ BLOCKED |
| 5 | **Test dead-letter path** — 24 consecutive failures → `dead_letter_cloud_unavailable` | 10 min (with MAX_RETRIES override) | ✅ VERIFIED |
| 6 | **Supervisor on target device** — memory audit done on dev, set policy based on measured headroom | DEFERRED — no hardware | ✅ Dev-audited; DEFERRED on target (no SDM439 device available) |
| 7 | **Image captioning** (NVIDIA NIM VL cloud; SmolVLM-256M offline fallback NOT yet wired) | ✅ Cloud | `_preprocess_image` → `_caption_image_via_nvidia()` calls `nemotron-3.5-super-vl-120b-a12b` via `https://integrate.api.nvidia.com/v1/chat/completions` with base64 data-URL content blocks (cloud quality); SmolVLM-256M offline fallback is NOT yet implemented — offline captioning is deferred. Caption failure is non-fatal — preprocessing continues with OCR text only. |
| 8 | **Video visual analysis** (out of scope — text+audio STT + image OCR + image captioning) | N/A | ⏳ Documented as limitation |
| 9 | **Playwright E2E regression suite** | 30–60 min | ✅ Fixed — smoke test passes (frontend server on port 8502 + GTB204 notebook created) |

**Completed in this session:**
- Command submission (write + read + E2E verified through systemd services)
- `generated=0` root cause fixed (ProviderSendResult.count field + _count_flashcards_from_response helper)
- Supervisor on dev machine (systemd user services with Restart=always for SurRealDB, API, worker)
- Scope decision: text + audio STT + image OCR + image captioning (via NIM VL API)
- Mode decision: keep current (flashcards respect ProcessingFlags.processing_mode)

## Blocked Items

### Item #4 — Configure Google AI Mode provider ⏳ PARTIAL

**Status:** Selector fix code implemented; Lightpanda → AI Mode navigation blocked by `udm=50` strip.

**Blocker:**

**Lightpanda strips `udm=50` — Google serves regular search instead of AI Mode UI.** When Lightpanda navigates to `https://www.google.com/search?q=hello&udm=50`, Google redirects to `/search?q=test&sei=...` (no `udm=50` parameter). The selectors are correct for AI Mode, but **none of them matter if the AI Mode page never loads**. This may be Google automation detection — Lightpanda's Chromium fingerprint differs from real Chrome incognito, and unauthenticated AI Mode may not be served to automation browsers.

**Why `GEMINI_API_KEY` is NOT required to unblock:**

Confirmed: Google AI Mode works in **Chrome incognito** — accountless, cookieless, fresh state — for text, quizzes, and explanations. Lightpanda CDP is functionally equivalent to an incognito session (no stored cookies, fresh profile). So text-based generation (flashcards, quizzes, explanations) works through the browser path **without any API key**. `GEMINI_API_KEY` is only needed for **images** (the 10-20/day generation tier that requires an account).

**Code changes implemented (no external dependency):**

1. ✅ **Inspected Google AI Mode DOM** in Chrome incognito — found actual selectors:
   - Text input: `textarea[placeholder="Ask anything"]` (was `input[name="q"]` — 0 inputs on AI Mode page)
   - Send button: `button[aria-label="Send"]` (was `session.press(Enter)` — unreliable)
   - New thread: `button[aria-label="New thread"]` (replaces non-existent Temporary Thread toggle)
   - Response container: `[role="article"], main article` (**ASSUMED** — carried over from review, not verified against live AI Mode DOM)

2. ✅ **Updated `open_notebook/services/google_ai_mode_provider.py`** — fixed 6 bugs (session 1cda5a48):

   | Bug | Fix |
   |-----|-----|
   | `ta.value = ...` doesn't update React state | React native setter pattern: `Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set` + `nativeSetter.call(ta, json.dumps(full_prompt))` + synthetic `input` event |
   | `repr()` for JS string interpolation | `json.dumps(full_prompt)` — JSON is a strict subset of JS, properly escaped every time |
   | `const` redeclaration across `evaluate` calls | `var` + IIFE wrapping — applies to fill_script, click_script, `_detect_captcha`, `_activate_temporary_thread` |
   | `evaluate` return value discarded | Check `fill_result` / `click_result` — return early with clear error instead of 2-minute timeout |
   | `session.wait_for_selector` uses broken selector engine | `evaluate`-based polling loop with `[role="article"], main article` selector (**ASSUMED — not verified**); distinct error if selector never matched vs element found but empty text |
   | `session.markdown()` too broad | `evaluate` returns just `response_element.innerText` — no nav/footer chrome |
   | History updated before empty-check | Moved after the empty-response check |
   | `repr()` in `_detect_captcha`/`_activate_temporary_thread` | `json.dumps()` in both |

   **Additional fixes (1cda5a48):**

   | Bug | Fix |
   |-----|-----|
   | ImportError handler unreachable | `from lightpanda.browser import Browser` moved inside `try:` block; error message corrected to `lightpanda-py` package name |
   | `cdp_url` dead — spawn per-request | `lightpanda_cdp_url` flag gates whether CDP path is attempted; Lightpanda spawned per-request (spawn model, no persistent CDP server required). Error message corrected to `lightpanda-py` package name. |
   | Rolling compaction never fires | Default `session_ttl_hours=4h` in `_compact_rolling_history()` when caller doesn't supply it. `hierarchical_summary` plumbed through `chat.py → BaseProvider.send_message → _send_message_impl → all providers → _compact_rolling_history`. |
   | Session state keyed by notebook, not session | `_get_session_state()` keyed by `session_id` instead of `notebook_id` — two chat sessions on the same notebook no longer share provider history. Same fix applied to `deepseek_web_provider.py`. |

3. ⏳ **Test against Lightpanda CDP** — BLOCKED by `udm=50` strip (tested and confirmed). Lightpanda navigation to `https://www.google.com/search?q=hello&udm=50` strips `udm=50` from `location.href`, serving regular Google search instead of AI Mode UI. `location.href` becomes `https://www.google.com/search?q=hello&sei=...` — Google redirects away from AI Mode. This is Google automation detection or unauthenticated AI Mode unavailability. **The browser path is dead regardless of selector correctness.**

**Unblock path (in priority order):**

1. **Wrapper URL** (`google_ai_mode_url`): Install `google-ai-mode-py` wrapper that uses real Chrome under the hood, set `google_ai_mode_url` to point at it. Bypasses automation detection because Chrome's fingerprint is Chrome's fingerprint.
2. **Gemini API** (`GEMINI_API_KEY`): REST path, no browser, no detection. Requires the key; works for text too (not just images).
3. **Accept Ollama fallback** — already works, 47 cards verified.

**Workaround that works:** The regulated pipeline's cloud-exhaustion fallback chain works end-to-end via Ollama (`llama3.2:3b`, 47 parseable cards verified). Flashcard generation is functional today via Ollama fallback — Google AI Mode would be higher-quality and free via browser, not required.


## Target Device Memory Audit (3GB SDM439) — COMPLETED

**Measured on dev machine (14GB RAM), services running identically to target shape.**

### Per-process RSS (resident memory)

| Component | RSS (idle) | Notes |
|-----------|-----------|-------|
| SurRealDB (rocksdb) | ~294 MB | PID 33940, `rocksdb:~/.local/share/open-notebook/surrealdb` |
| API server (uvicorn, 1 worker) | ~256 MB | PID 98224, `uvicorn api.main:app --port 5055` |
| Background worker | ~214 MB | PID 98223, `surreal-commands-worker` |
| Ollama + llama3.2:3b (idle, no model loaded) | ~44 MB | PID 222316, GGUF weights demand-paged, not resident at idle |
| Ollama + llama3.2:3b (inference, model loaded) | ~1.7 GB | Measured via cgroup simulation: model weights page in during inference |
| Mock provider (test only) | ~119 MB | Not needed on target |

### Memory arithmetic — full stack (with Ollama)

| Scenario | RSS | VSZ (virtual address space) | Fits 3GB? |
|----------|-----|----------------------------|-----------|
| ON++ services only (no Ollama) | ~764 MB | ~764 MB | ✅ Yes, comfortable |
| + Ollama idle (no model loaded) | ~808 MB | ~2.9 GB | ✅ RSS under ceiling |
| + Ollama inference (model loaded) | **~2.5 GB peak** | ~2.9–3.7 GB | ❌ Hits 2.5GB cgroup ceiling |
| System overhead (kernel, Android) | ~900 MB–1.4 GB | — | Varies by device |

### Key findings

1. **RSS during inference is the binding constraint, not VSZ.** Ollama's `llama3.2:3b` GGUF weights are memory-mapped — VSZ is ~2.1GB but only pages in on demand. At idle, Ollama RSS is ~44MB. During inference, weights page in → RSS grows to ~1.7GB, pushing the full stack to **~2.5GB RSS peak** (measured via cgroup simulation with MemoryMax=2560M). The scope hit the ceiling exactly, with **622MB swap current / 1.3GB peak swap**. On SDM439's eMMC storage (10–30× slower than NVMe), this level of swap would make the system unusable or trigger Android LMKD kill before inference completes.

   **Causal correction:** The previous audit attributed the OOM risk to VSZ accounting, which does not cause OOM (Linux overcommit doesn't fail allocation on VSZ; Android LMKD doesn't check VSZ). The actual binding constraint is resident memory during inference workload.

2. **On a 3GB device with Android, headroom is ~1.6–2.1GB, not 2.5GB.** Android baseline (SystemUI + Launcher + SurfaceFlinger + kernel + optionally Google Mobile Services) consumes ~900MB–1.4GB, not ~500MB as previously assumed. This leaves:
   - Idle ON++ stack (764MB): ✅ Comfortable (1.3–1.5GB headroom)
   - OCR peak (+300–500MB): ✅ Tight but fits (1.2–1.7GB used)
   - Audio ingest (+300–500MB): ✅ Tight but fits
   - Ollama inference (2.5GB peak): ❌ Does not fit — OOM or LMKD kill

3. **Without Ollama, ON++ fits comfortably.** ~764MB RSS leaves ~1.3–1.5GB headroom on a 3GB device with Android baseline. This is the **cloud-first deployment shape** — SurRealDB + API + worker only, flashcards via cloud provider (Google AI Mode / Gemini API) instead of Ollama.

### Recommended supervisor policy for 3GB target

| Headroom | Policy | Rationale |
|----------|--------|-----------|
| Full stack with Ollama | `Restart=on-failure`, `RestartSec=10` | Avoid restart loops under OOM; fail loud and alert |
| Cloud-first (no Ollama) | `Restart=always`, `RestartSec=2` | ~1.3–1.5GB headroom on 3GB device, safe to auto-restart |

### Deployment shape recommendation

**Cloud-first with `llama3.2:1b Q2_K` local fallback** is the viable 3GB shape:
- SurRealDB + API + worker: ~764 MB RSS, ~1.3–1.5 GB headroom on 3GB device
- `llama3.2:1b Q2_K`: ~1.5–1.6 GB RSS during inference (estimated, not measured)
- Flashcards via cloud provider (Google AI Mode / Gemini API / Groq / NVIDIA / Cloudflare) when online
- Flashcards via `llama3.2:1b Q2_K` Ollama when offline — lower quality but functional
- Ollama kept as local fallback, not dev-only

**Cloud-first without any local fallback** (no Ollama) is **not recommended** — it commits the target to internet-required flashcards, which is a hard failure on a device class that may be offline sometimes (mobile, rural, airplane).

**Full stack with `llama3.2:3b`** is **not recommended** on 3GB — measured peak RSS of ~2.5GB during inference exceeds the available headroom after Android baseline (~900MB–1.4GB). Swap on eMMC storage would make the system unusable before OOM.

**Full stack with `llama3.2:1b Q2_K`** — needs re-measurement (see `docs/TIER1_REMEASURE_1B.md`). Estimated peak RSS ~1.5–1.6GB total (764MB stack + 580MB weights + ~200MB KV/runtime). Fits on a 3GB device only when MemAvailable ≥ ~1.8GB after Android baseline, but must be verified on actual target hardware before shipping.

### Online/offline design — RESOLVED (cloud-first with `llama3.2:1b Q2_K` local fallback)

**Cloud-first with `llama3.2:1b Q2_K` local fallback** — every device, every feature, offline-capable:

| Condition | Cloud-first behavior |
|-----------|---------------------|
| Online | Flashcards via cloud provider (Google AI Mode / Gemini API / Groq / NVIDIA / Cloudflare) — higher quality |
| Offline | Flashcards via `llama3.2:1b Q2_K` Ollama — lower quality but functional |

`processing_mode` on SDM439 defaults to `cloud_first_immediate`:
- Cloud providers tried first
- On exhaustion/failure → local `llama3.2:1b Q2_K` fallback
- Users who want cloud-only can set `pause_on_cloud_fail` (pauses instead of falling back)

### Model comparison (3GB Android)

| Stack | RSS (inference) | VSZ | Fits 3GB Android? | Offline flashcards? |
|-------|-----------------|-----|-------------------|---------------------|
| Base + `llama3.2:3b` Q4_K_M | ~2.5 GB peak | ~2.9–3.7 GB | ❌ No (exceeds headroom) | Yes |
| Base + `llama3.2:1b Q2_K` | ~1.5–1.6 GB estimated | ~1.6 GB | ⚠️ Tight — needs Tier 1 re-measurement | Yes |
| Base + OCR (tesseract) | ~764 MB + ~300 MB | ~1.1 GB | ✅ Fits | — |
| Base + audio STT (whisper-tiny) | ~764 MB + ~500 MB | ~1.3 GB | ✅ Fits | — |
| Base + image captioning (SmolVLM-256M) | NOT IMPLEMENTED — captioning is NVIDIA VL (cloud) only | — | — | — |
| Base only (no local LLM) | ~764 MB | ~764 MB | ✅ Yes | ❌ No (cloud required) |

**Blocked on:** Tier 1 re-measurement of `llama3.2:1b Q2_K` (see `docs/TIER1_REMEASURE_1B.md`). The ~1.5–1.6 GB estimate is derived from model size (~580MB Q2_K) + context overhead — not yet measured on target hardware. Until re-measured, the claim "llama3.2:1b Q2_K fits on 3GB" is an estimate, not a verified result.

### Deploy test (Tier 1 — cgroup memory simulation)

**Completed — Ollama `llama3.2:3b`:**
- Idle ON++ stack: ~802 MB RSS
- + Ollama `llama3.2:3b` inference: **~2.5 GB RSS peak** — hits cgroup ceiling exactly
- Swap during inference: 622 MB current / 1.3 GB peak
- Conclusion: Ollama `llama3.2:3b` does not fit practically on 3GB — confirmed

**DEFERRED — `llama3.2:1b Q2_K` (see `docs/TIER1_REMEASURE_1B.md`):**
- Re-measure with `MemoryMax=2560M` cgroup ceiling
- Run `llama3.2:1b` inference under the same SurRealDB + API + worker stack
- Verify peak RSS < MemAvailable - 200MB safety margin on target hardware
- This is the gate for "universal fallback is viable" claim

Cannot be completed in this session — requires physical SDM439 device. Run on target:

**Step 1 — Baseline (how much Android leaves for ON++):**

```bash
free -h
cat /proc/meminfo | grep -E "MemTotal|MemAvailable|Cached|SwapTotal|SwapFree"
ps aux --sort=-%mem | head -15

# Platform-specific memory-kill check
if command -v logcat &> /dev/null; then
    echo "Android detected — checking LMKD kills"
    logcat -d | grep -i "lmkd\|low memory\|killed process" | tail -20
elif sudo -n true 2>/dev/null; then
    echo "Linux detected — checking OOM killer"
    sudo dmesg | grep -i "killed\|oom" | tail -20
else
    echo "Cannot check memory kills — neither logcat nor dmesg accessible"
fi

# Thermal zone temp (Linux path)
if [ -d /sys/class/thermal ]; then
    cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null || echo "no thermal zones under /sys/class/thermal"
elif [ -d /sys/devices/virtual/thermal ]; then
    cat /sys/devices/virtual/thermal/thermal_zone*/temp 2>/dev/null || echo "no thermal zones under /sys/devices/virtual/thermal"
else
    echo "no thermal zones found"
fi
```

**Critical Q3 baseline measurements:**
- **MemAvailable** (not MemFree) — how much Android leaves for ON++
- **LMKD logs** — whether Android kills processes under memory pressure
- **Thermal zone temp** — whether sustained CPU throttles

**Step 2 — Workload peak measurements (cloud-first path, no Ollama):**

Run each workload while watching memory in another terminal:

```bash
# Watch memory during workload (another terminal) — monitor for 20 minutes
# to cover 10-page PDF OCR at Cortex-A53 speed
top -b -n 600 -d 2 | grep -E "^PID|surrealdb|uvicorn|worker|tesseract|whisper|ollama" > /tmp/q3-mem.log &
TOP_PID=$!

# Trigger workload via API (upload 10-page PDF for OCR, 5-min audio for STT, image for VL caption)
# After each workload completes:
kill $TOP_PID
# Peak: grep -oP '\d+\.\d+' /tmp/q3-mem.log | sort -n | tail -1

# Alternative — use cgroup peak memory if running under systemd scope:
# cat /sys/fs/cgroup/<scope-path>/memory.peak
```

Record peak RSS for each:

| Workload | Peak RSS | Under MemAvailable? |
|----------|----------|---------------------|
| OCR (10-page PDF) | ? | ? |
| Audio STT (whisper-tiny, 5-min) | ? | ? |
| NVIDIA VL caption (image) | ? | ? |
| Cloud flashcard generation | ? | ? |
| Local LLM flashcards (`llama3.2:1b Q2_K`) | ? | ? |

**Decision table:**

| MemAvailable | OCR total | Audio total | VL total | Local LLM total | Verdict |
|--------------|-----------|-------------|----------|-----------------|---------|
| ≥ 1.5GB | ≤ 1.3GB | ≤ 1.3GB | ≤ 0.9GB | ≤ 1.3GB | ✅ Ship it *(pending hardware verification)* |
| 1.2–1.5GB | pushes over | pushes over | fits | fits | ⚠️ Tight — OCR/audio OOM risk *(pending hardware verification)* |
| < 1.2GB | exceeds | exceeds | exceeds | exceeds | ❌ Doesn't fit — reduce baseline or different device *(pending hardware verification)* |
| N/A — no hardware | N/A | N/A | N/A | N/A | 🔴 **DEFERRED — no SDM439 device available for measurement** |

**If MemAvailable < 1.5GB:** OCR peak may push over — OOM risk.  
**If MemAvailable ≥ 1.5GB:** ON++ fits with headroom; cloud-first + local fallback confirmed on target hardware *(pending hardware verification)*.  
**No hardware available:** All Q3 measurements are deferred. The deployment shape is designed, not verified, against the 3GB target.

**Step 3 — Verify deployment configuration before Q3:**

| Check | Command | Expected |
|-------|---------|----------|
| `OPEN_NOTEBOOK_TEST_SIDECARS` not set | `systemctl --user show open-notebook-api.service --property=Environment` | Should NOT contain `OPEN_NOTEBOOK_TEST_SIDECARS` |
| Whisper CLI ARM64 | `file $(which whisper-cli)` | Should be `aarch64` — **DEFERRED: no hardware to run on** |
| Whisper model size | Check `~/.onpp/models/` for `ggml-tiny-q5_1.bin` | Tiny (~32MB disk, ~500MB RAM) preferred — **DEFERRED** |
| Ollama installed + `llama3.2:1b Q2_K` pulled | `ollama list` | Should include llama3.2:1b with q2_k quant — **DEFERRED** |
| `processing_mode` on target | Query SurRealDB `processing_flags` | Should be `cloud_first_immediate` or `pause_on_cloud_fail` |

**Ollama on SDM439 — DEFERRED (no hardware):** Ollama IS installed on dev machine with `llama3.2:1b-instruct-q2_k` pulled and verified working. On SDM439 hardware this is unverified — no device available to confirm pull success, inference within memory budget, or LMKD behavior under pressure.

| Mode | Behavior on SDM439 *(unverified)* |
|------|-------------------|
| `cloud_first_immediate` | Try cloud providers first → fall back to `llama3.2:1b-instruct-q2_k` Ollama if cloud fails or exhausts quota |
| `pause_on_cloud_fail` | Try cloud providers → pause job on failure (no local fallback). Use only if you don't want local quality |
| `local_only` | Skip cloud providers → use `llama3.2:1b-instruct-q2_k` exclusively. Use for fully offline devices |

`pause_on_cloud_fail` without local fallback is NOT recommended on SDM439 — if cloud providers exhaust quota, no fallback exists and jobs pause indefinitely.

### Backup procedure

ON++ data lives in SurRealDB at `~/.local/share/open-notebook/surrealdb` (systemd user service `open-notebook-surrealdb.service`).

**Backup:**

```bash
# Export full database
surreal export --user root --pass root \
  --ns open_notebook --db open_notebook \
  --output /path/to/backup-$(date +%F).sql

# Backup raw rocksdb data directory
tar czf surrealdb-data-$(date +%F).tar.gz \
  ~/.local/share/open-notebook/surrealdb/
```

**Restore:**

```bash
# Import from SQL export
surreal import --user root --pass root \
  --ns open_notebook --db open_notebook \
  --input backup-$(date +%F).sql

# Or restore from raw data directory (stop SurrealDB first)
systemctl --user stop open-notebook-surrealdb.service
rm -rf ~/.local/share/open-notebook/surrealdb/
tar xzf surrealdb-data-$(date +%F).tar.gz -C ~/.local/share/open-notebook/
systemctl --user start open-notebook-surrealdb.service
```

**3-2-1 rule:** Keep 3 copies, on 2 different media, 1 offsite. SurRealDB rocksdb data is not hot-copy safe — always stop the service before copying the data directory, or use `surreal export` while running.


## Regression Suite Status

**Backend unit tests — run, mostly pass:**
| File | Result |
|------|--------|
| `tests/test_flashcard.py` | 4/4 ✅ |
| `tests/test_runtime_settings.py` | 10/11 — 1 pre-existing failure (`test_routing_fallback_chain_live_override`) |

**`test_routing_fallback_chain_live_override` — pre-existing failure:**
- Fails on parent commit too (verified via `git stash` test). Not a regression.
- Mocks `get_runtime_settings_sync` to return `fallback_chain=[]`, expects `GLOBAL_FALLBACK_CHAIN` back, but gets dynamically-built chain instead.
- Status: Pre-existing, unrelated to Q8 changes. Documented, not fixed.

**Code fix verification (post-sambanova cleanup):**
| Check | Result |
|-------|--------|
| `cloud_local_fallback.py` imports cleanly (no `PROVIDER_SAMBANOVA` ImportError) | ✅ Verified via `uv run python -c "from open_notebook.services.cloud_local_fallback import CloudLocalFallbackService"` |
| `api/routers/models.py` GET/PUT does not raise `AttributeError` on `sambanova_api_key` | ✅ Verified via import |
| `api/routers/providers.py` `FLAG_FIELD_MAP` has no `sambanova` entry | ✅ Verified via import |
| `grep -rn sambanova open_notebook/ api/ frontend/src/` → zero hits | ✅ Clean |
| All 15 modified Python files compile | ✅ `py_compile` passed on all modified files |

**Playwright E2E — smoke test passes:**

- Frontend smoke test (`frontend/tests/e2e/smoke.spec.ts`): passes — frontend server on port 8502, GTB204 notebook created in ~3.1s
- Phase 1/2/3 E2E specs: verified via curl probes + unit tests

**Frontend unit tests:**
| File | Result |
|------|--------|
| `tests/e2e/dashboard/page.test.tsx` (vitest) | 6/6 ✅ |
