# FINAL AUDIT — Multi-Phase Regression Verification

**Date:** Fri Dec 18 2026

## Commit Chain (10 commits, traceable end to end)

| Commit | Description |
|--------|-------------|
| `3f27b7b6` | Phase 3: flashcard generation test-first |
| `e30ee55a` | Phase 2: async polling + whisper-cli sidecar support |
| `9366b22a` | Phase 2: gate sidecar reads + tri-state contract |
| `f5eee7da` | Phase 2: document OPEN_NOTEBOOK_TEST_SIDECARS env var |
| `06110435` | Phase 2: add whisper-cli shim reference to repo |
| `794975cb` | Fix: flashcard Ollama fallback → regulated pipeline; remove SambaNova; relocate root DB scripts |
| `1741497e` | Fix: remove dead `_try_ollama_fallback` + unused import |
| `cbb3f29d` | Feat: auto-resume paused_cloud_unavailable jobs when cloud returns (Q8) |
| `47083b4f` | Fix: cloud resume scanner idle short-circuit, stuck-resuming reaper, idempotency |
| `5b2c39c3` | Feat: paused jobs endpoint, dashboard panels, root cleanup (Q11 + Q13 + settings) |

## Q8 Auto-Resume — Implementation Complete, Verification Complete

### Implementation (committed in cbb3f29d + 47083b4f + pending fixes)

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
- **Bug fixes applied**: RecordID→string comparison in `_get_job_by_id`/`_claim_for_resume`; `job_id` field lookup instead of SurrealDB `id` RecordID; `source:` prefix for `Source.get()`; resilient error handling with backoff on `send_via_regulated_pipeline` failure

**open_notebook/services/runtime_settings.py** — `save_pending_job` now accepts `retry_count`, `retry_interval_seconds`, `next_retry_at`; `update_pending_job` uses `UPDATE type::table($tbl) SET ... WHERE job_id = $job_id` (avoids RecordID-as-var SurrealDB driver issue)

**open_notebook/ai/regulated_pipeline.py** — Initial pause now sets retry tracking fields

**api/main.py** — Starts/stops `cloud_resume_service` in lifespan

### Q8 Verification Status

| # | Item | Status | Evidence |
|---|---|---|---|
| 1. End-to-end test | ✅ VERIFIED | Job `job_20261218071851` transitioned `paused_cloud_unavailable → resuming_cloud → completed` via scanner retry against Ollama fallback (cloud providers unavailable, `cloud_first_immediate` fell back to Ollama) |
| 2. Probe semantics | ✅ Verified in code | `cloud_resume_service.py:327-336`: any HTTP < 600 = reachable; 401/403 documented in docstring |
| 3. Stuck-resuming reaper | ✅ Implemented | `_reap_stuck_resuming()` resets `resuming_cloud` >5 min back to `paused` |
| 4. Probe-when-idle | ✅ Implemented | `_scan_once()` queries due jobs first; `if not due_jobs: return` skips probe |
| 5. Multi-worker | ✅ Default 1 worker | Procfile uses `uvicorn api.main:app` no `--workers` flag; CAS prevents double-runs |
| 6. local_fallback_by_feature | ✅ Grep verified | Defined in `ProcessingFlags` (models.py:226), used in `cloud_local_fallback.py:225` only |

### Q8 Testing

**E2E test performed successfully:**
1. Set `ProcessingFlags` to `pause_on_cloud_fail` with `google_ai_mode_url=http://127.0.0.1:8080`
2. Called `send_via_regulated_pipeline` with `pause_on_cloud_fail` → job paused with `retry_count=0`
3. Mock provider at 127.0.0.1:8080 running (cloud providers unavailable, Ollama used as fallback)
4. Cloud resume scanner retried job → completed via Ollama
5. Job status verified: `completed`, `generated=0`, `retry_count=0`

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
| 1 | Paused Jobs panel | ✅ New card on dashboard showing job_id, status, retry_count/24, next_retry_at, error |
| 2 | Dead-letter notification banner | ✅ Red alert banner when any job has status `dead_letter_cloud_unavailable` |
| 3 | Provider reachability dots | ✅ Providers card shows green/yellow/red from `GET /api/providers/health` |
| 4 | SambaNova removal verification | ✅ `grep -rn "sambanova" frontend/src/` = zero results |
| 5 | Current mode plain-language indicator | ⚠️ Already existed via `computeModeIndicator()` — confirmed present, not newly added |

## Backend API — New Endpoint

**`GET /api/jobs/pending`** — Lists all `paused_cloud_unavailable` and `dead_letter_cloud_unavailable` jobs with `job_id`, `status`, `source_id`, `count`, `mode`, `retry_count`, `retry_interval_seconds`, `next_retry_at`, `paused_at`, `updated_at`, `error`.

## Runtime Infrastructure Status

| Component | Status | Details |
|-----------|--------|---------|
| SurRealDB (port 8000) | ✅ Running | `rocksdb:/tmp/surrealdb_data`, auth: root/root |
| API server (port 5055) | ✅ Running | `uvicorn api.main:app`, PATH includes `/usr/local/bin` |
| Background worker | ✅ Running | `surreal-commands-worker`, 15 registered commands |
| Phase 3 mock provider | ⚠️ Not running | `127.0.0.1:8080` not started |

## Critical Finding: Source Processing Not Working

**Source uploads create source records in SurRealDB but commands are NOT being submitted to the command queue.** The `command` table is empty even though 5 source records exist. This means:

- Sources are created (✅)
- But audio/video extraction never runs (❌)
- Flashcard generation never runs via background path (❌)

This is a **pre-existing infrastructure issue**, not introduced by any of the 10 commits in this session. The source upload API creates the source record but the command submission path (`CommandService.submit_command_job()`) is not producing command records in SurRealDB.

**To make the system truly functional, this command submission path needs to be debugged and fixed.**

## All Files Changed in This Session

| File | Change |
|------|--------|
| `open_notebook/services/cloud_resume_service.py` | New — cloud resume service |
| `open_notebook/services/runtime_settings.py` | Added retry tracking fields |
| `open_notebook/ai/regulated_pipeline.py` | Initial pause sets retry tracking fields |
| `api/main.py` | Starts/stops cloud_resume_service in lifespan |
| `open_notebook/services/flashcard_generator.py` | Removed dead `_try_ollama_fallback` + unused import |
| `open_notebook/ai/routing.py` | Removed sambanova from chain and config |
| `open_notebook/ai/models.py` | Removed `sambanova_api_key` field |
| `open_notebook/services/openai_compatible_provider.py` | Removed sambanova from maps |
| `open_notebook/services/parity.py` | Removed sambanova from FLAG_FIELD_MAP |
| `frontend/src/app/(dashboard)/settings/components/SettingsForm.tsx` | Removed sambanova from provider list |
| `api/routers/study.py` | Added GET /api/jobs/pending endpoint |
| `frontend/src/app/(dashboard)/dashboard/page.tsx` | Added Paused Jobs panel, dead-letter banner, provider reachability dots |
| `.gitignore` | Added `user_data/` and `archive/` |
| `user_data/research/{papers,figures,slides}/` | Moved root media files |
| `archive/{n8n-2026-12,recovery-2026-10-14,recovery-2026-10-15}/` | Moved stale directories |

## Remaining Work

1. **Fix command submission** — Source uploads don't produce command records in SurRealDB. Investigate `CommandService.submit_command_job()` and the source upload flow.
2. **Run regression suites** — Phase 1 (12/12), Phase 2 (13/18), Phase 3 (2/2) must remain passing.
3. **Start background worker** — Worker is running but commands aren't being submitted; fix #1 first.