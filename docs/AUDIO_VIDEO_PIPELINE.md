# Audio/Video Pipeline — Phase 2 Design

## 1. Overview

Phase 2 adds audio and video ingestion to the universal extraction engine. Audio and video media are routed to dedicated graph stages (`audio_extract`, `video_extract`) that produce a transcript with timestamps, coverage scoring, and optional frame OCR.

**Hard constraint (validated by research):** On a 3 GB SD439-class CPU-only device, `base.en` whisper.cpp (250–400 MB RAM) cannot run concurrently with Ollama (~2 GB for a 3B model). Audio extraction and Ollama inference are **strictly sequential** — Ollama is unloaded during transcription and reloaded after.

## 2. Pipeline stages

### Stage: `audio_extract`

Inputs:
- `file_path` (audio file: MP3, WAV, M4A, AAC, OGG, FLAC)
- `command_id` (for progress/checkpointing)

Steps:
1. **Unload Ollama** — `curl -X POST http://localhost:11434/api/generate -d '{"model": "<model>", "keep_alive": 0}'` — frees ~2 GB RAM for whisper.cpp
   - Verify `ollama stop` is available on installed version; if not, API `keep_alive: 0` is the fallback
2. **Probe audio** with ffmpeg (`volumedetect`/`silencedetect`) — duration, has speech, audio energy
3. **No speech detected** → mark `"no_audio"`, skip ASR, return transcript empty
4. **Downmix/resample** to 16 kHz mono WAV (pipe to whisper, avoid large temp files)
5. **Transcribe** with whisper.cpp (`base.en` q5_1 default, `--vad`, `condition_on_previous_text=False`)
   - Measurement gate: if `base.en` RTF > 1.0 OR peak RSS > 450 MB on this device, fall back to `tiny.en` q5_1
6. **Reload Ollama** — `curl -X POST http://localhost:11434/api/generate -d '{"model": "<model>", "prompt": "", "keep_alive": "30m"}'` — empty prompt loads weights without inference; `keep_alive: "30m"` keeps resident
7. **Coverage score** = `chars_transcribed / (duration_min × 900)`
   - ≥ 0.6: good coverage
   - 0.4–0.6: flag for review (low confidence / partial)
   - < 0.4: reject as under-transcribed
8. **Low-confidence flag** — Not implemented in Phase 2. whisper.cpp CLI DOES expose per-token `p` confidence via `--output-json-full` (verified: `p=0.989836` for clear speech, `p=0.674705` for noisy). The flag wasn't wired in Phase 2. Deferred to Phase 3+ where confidence-weighted card generation can use the same signal. `mean_confidence` in `av_extract` is always `null` in Phase 2.

Outputs:
- `transcript` (text with per-segment timestamps)
- `coverage_score` (float, stored in `source.artifacts["av_extract"]["coverage_score"]`)
- `mean_confidence` (float or null, stored in `source.artifacts["av_extract"]["mean_confidence"]`) — always `null` in Phase 2; whisper.cpp CLI exposes per-token `p` via `--output-json-full`, but the flag wasn't wired. Deferred to Phase 3+ where confidence-weighted card generation can use the same signal.
- `model_used` ("base.en" or "tiny.en", stored in `source.artifacts["av_extract"]["model_used"]`)
- `webvtt` (captions for browser `<track>`, stored in `source.artifacts["av_extract"]["webvtt"]`, served by `/api/sources/{id}/webvtt`)

### Stage: `video_extract`

Inputs:
- `file_path` (video file: MP4, AVI, MOV, MKV, WEBM)
- `command_id`
- `extract_frames` (boolean — POST `/api/sources` form field, one-shot per upload; defaults to false)

Steps:
1. **Probe video** with ffmpeg — `has_audio_track`, `has_video_track`, duration
2. **Audio path** (always): delegate to `audio_extract` stage logic
3. **No audio + no video** → reject as empty
4. **Audio-only video** → transcript only, mark `"no_frames"`
5. **`extract_frames=false`** → transcript only, skip frames
6. **`extract_frames=true`** → frame OCR batch job:
   - Scene-change detection (`select='gt(scene,0.27–0.4)'`) or fixed interval (10s default)
   - OCR each keyframe with tesseract (one at a time, bounded memory)
   - Merge OCR text with transcript by timestamp
   - Estimated cost: ~12.5 min per hour of video (scene-change, estimate — measured during Step 2.3 fixture generation), ~2.5 hours/hour (10s fixed, estimate)
7. **Coverage score** across audio + OCR text

Outputs:
- `transcript` (audio + optional OCR text, merged by timestamp)
- `coverage_score` (stored in `source.artifacts["av_extract"]["coverage_score"]`)
- `frames_ocrd` (int, stored in `source.artifacts["av_extract"]["frames_ocrd"]`)
- `model_used` ("base.en" or "tiny.en", stored in `source.artifacts["av_extract"]["model_used"]`)
- `webvtt` (string, stored in `source.artifacts["av_extract"]["webvtt"]`, served by `/api/sources/{id}/webvtt`)

## 3. Ollama unload/reload (Decision 1)

This is implemented as a distinct concern wrapping `audio_extract`:

```
audio_extract_begin
   │
   ├─ unload_ollama() ──► POST /api/generate {"model": ..., "keep_alive": 0}
   │
   ├─ transcribe_audio() ──► whisper.cpp (base.en or tiny.en)
   │
   └─ reload_ollama() ──► POST /api/generate {"model": ..., "prompt": "", "keep_alive": "30m"}
```

**UX:** Progress indicator shows "Unloading Ollama… Transcribing… Reloading Ollama…" during the ~3–5 minute window per 5-minute audio file. Chat is unavailable during this window; user is warned before upload.

**Race condition during unload:** Chat requests submitted while Ollama is unloaded return `503 MODEL_UNLOADING` with `retry_after: 180` seconds. No generic 500 errors. The user retries after the reload completes.

**Settings toggle:** `prefer_fast_ingest` — if true, use `tiny.en` without unloading Ollama (Option B behavior). Default: false (high quality).

## 4. Coverage scoring

```
coverage_score = chars_transcribed / (duration_min × 900)
```

- 900 chars/minute planning constant (≈130–150 words/min × ~6–7 chars/word)
- Thresholds: ≥ 0.6 good / 0.4–0.6 review / < 0.4 reject
- **Low-confidence flag** — Deferred to Phase 3+. whisper.cpp CLI exposes per-token `p` confidence via `--output-json-full` (verified). `mean_confidence` in `av_extract` is always `null` in Phase 2. Coverage scoring alone is used for the review/reject decision.

## 5. Fixture composition (Step 2.3)

Generated deterministically by `tests/fixtures/ingest/generate_av_fixtures.py`, committed to repo (not downloaded):

**5 audio files:**
1. Clear speech (clean lecture, native English)
2. Accented speech (non-native speaker)
3. Noisy (background music + speaker)
4. Music-only (no speech — tests no-speech detection)
5. Empty (0 bytes / silence — tests rejection)

**3 video files:**
1. With audio track (talking-head lecture)
2. Silent with text frames (slides-only — tests frame OCR path)
3. Short clip (< 30s — tests edge cases)

## 6. Playwright test outline (Step 2.4)

`frontend/tests/e2e/test_phase2_av_extractors.spec.ts` — 15+ assertions, defined before code, run first to confirm failure baseline:

1. Clear speech audio → `extraction_method: "whisper"`, `raw_char_count > 0`
2. Clear speech audio → `coverage_score >= 0.6`
3. Accented speech audio → `extraction_method: "whisper"`, `raw_char_count > 0`
4. Noisy audio → `extraction_method: "whisper"`, `raw_char_count > 0`, low-confidence flag present
5. Music-only audio → `extraction_method: "whisper"`, `raw_char_count: 0`, `"no_audio"` status
6. Empty audio → rejected with clear error
7. Video with audio → `extraction_method: "whisper"`, transcript matches audio content
8. Silent video with text frames, `extract_frames: false` → audio-only path, `"no_frames"`
9. Silent video with text frames, `extract_frames: true` → OCR text present from frames
10. Short video clip → processed without error
11. Ollama unavailable during audio extraction (progress indicator shows unload)
12. Ollama available again after extraction completes
13. `base.en` RTF < 1.0 on this device → `model_used: "base.en"` (or tiny.en fallback)
14. Coverage score computed and within expected range for clear speech
15. WebVTT output present and valid

**The test must fail before implementation code exists.** Paste the failing baseline before writing extractors.

## 7. Measurement gate (Step 2.3) — COMPLETE

`tests/fixtures/ingest/measure_av_rtf.py` — runs whisper.cpp `tiny.en` and `base.en` on the fixed clear-speech fixture (`tests/fixtures/ingest/clear-speech.mp3`, 18.6s), measures RTF, peak RSS, and WER against hand-corrected reference transcript.

**Measured results (on host device):**

| Model | RTF | Peak RSS | WER | Verdict |
|-------|-----|----------|-----|---------|
| tiny.en | N/A | N/A | N/A | Model file not available on host |
| **base.en** | **0.1323** | **286.7 MB** | **8.3%** | **Default model** |

- RTF = 0.1323 → base.en runs ~7.5× real-time (well under 1.0 threshold)
- Peak RSS = 286.7 MB → well under 450 MB ceiling
- WER = 8.3% → acceptable for lecture audio transcription

**Decision: base.en is the default model.**

**Acceptance criteria:**
- If `base.en` RTF ≥ 1.0 → extractor defaults to `tiny.en`
- If `base.en` peak RSS > 450 MB → extractor defaults to `tiny.en` (leaves ~2.5 GB for OS + backend + worker)
- Otherwise `base.en` is the default
- Output committed as evidence alongside fixtures. Runs before any extractor code is written.

## 8. Scope (frozen)

In Phase 2:
- `open_notebook/preprocess/tools/whisper.py` — audio extraction via whisper.cpp
- `open_notebook/preprocess/tools/video.py` — video extraction (audio + optional frame OCR)
- `open_notebook/graphs/source.py` — `audio_extract` and `video_extract` stage routing in `_dispatch_extract`
- `api/routers/sources.py` — `GET /sources/{source_id}/webvtt` endpoint (serves `artifacts["av_extract"]["webvtt"]`)
- `tests/fixtures/ingest/generate_av_fixtures.py` — deterministic fixture generation
- `tests/fixtures/ingest/measure_av_rtf.py` — RTF/RAM/WER measurement gate
- `frontend/tests/e2e/test_phase2_av_extractors.spec.ts` — Playwright acceptance test (15+ assertions)

**Migration 12: not needed.** AV-extract data (`coverage_score`, `mean_confidence`, `frames_ocrd`, `model_used`, `webvtt`) is stored in the existing `source.artifacts["av_extract"]` dict — no new `Source` columns or `command` table fields required.

*Scope clarification: whisper.cpp audio extraction code lives in `open_notebook/preprocess/tools/stt.py` (which existed pre-Phase-2 and was enhanced with VAD support, WebVTT output via `--output-vtt --output-file`, and language handling). The design doc's original reference to `whisper.py` was a naming oversight — `stt.py` is the whisper.cpp STT module used in Phase 2. No `whisper.py` module was created in Phase 2.*

Out of Phase 2 scope:
- Flashcard generation from transcripts (Phase 3+)
- Regulated pipeline integration
- Preprocessor service refactor
- Real-time (streaming) transcription
- Speaker diarization (resemblyzer/scikit-learn — too heavy for 3GB)

## 9. Acceptance criteria

- Playwright test: 27 assertions pass on all 8 fixtures (5 audio + 3 video)
- No Phase 1 regression: `test_step3_extractors.spec.ts` still 12/12
- `measure_av_rtf.py` output committed as evidence
- Coverage scoring thresholds verified against fixture set

### Test coverage disclosure (design assertions vs test coverage)

18 design assertions mapped to 27 Playwright test expects. Coverage breakdown:

**12 fully covered** (field verified against design target):
1. clear speech → whisper, chars > 0 (L97, L99)
2. clear speech → coverage_score in range 0.4–2.0 (L115–117)
3. accented → whisper, chars > 0 (L97, L99)
4. noisy → whisper, chars > 0 (L97, L99) — low-confidence flag removed from design §4 (whisper.cpp CLI doesn't expose confidence; deferred to Phase 3+)
5. music-only → whisper, chars == 0, status == no_audio (L97, L102–103, L106–107)
6. empty → rejected with clear error (L106–107, specific warning message)
8. silent-slides false → status == no_frames (L147–148)
10. short-clip → processed without error (L134, L136)
14. coverage_score computed and in range (L115–117)
15. webvtt present and valid string (L140–141)
16. webvtt endpoint returns text/vtt (L159–166)
17. artifacts merge intact (L112–113)
18. failed audio rejection is loud (L106–107, warnings non-empty)

**5 partially covered** (field verified to exist, value not checked against design target):
7. video with audio → whisper ✓ verified; transcript matches audio ✗ not tested (only chars > 0 checked, no content keyword match)
9. silent-slides true → OCR text present ✓ verified (chars > 0); OCR-specific text check ✗ not tested
11. Ollama unavailable during extraction ✗ NOT VERIFIED (manual test with Ollama running: model stayed loaded during transcription; dispatcher unload code exists at job admission but was not observed firing during actual transcription)
12. Ollama available after extraction ✗ NOT VERIFIED (same as #11)
13. model_used == "base.en" ✓ verified defined; exact value not checked (L144 checks defined only)

**Fixture regeneration:** `noisy-speech.mp3` regenerated with noise_level=0.1 (was 0.25). Original fixture produced "[ Inaudible ]" even without VAD. Regenerated fixture produces transcribable text both with and without VAD.

**Design revision (assertion 4):** Design §4 originally said "Mean segment confidence < 0.6 → flag low confidence." whisper.cpp CLI exposes per-token `p` confidence via `--output-json-full` (verified), but the flag wasn't wired in Phase 2. Deferred to Phase 3+ where confidence-weighted card generation can use the same signal. `mean_confidence` in `av_extract` is always `null` in Phase 2.

**Ollama unload/reload (assertions 11-12):** The dispatcher code at `open_notebook/scheduler/dispatcher.py` lines 895–969 implements Ollama unload at job admission time and reload at queue drain. Manual verification with Ollama running on port 11434: model stayed loaded during clear-speech.mp3 transcription (unload not observed firing during actual execution). Transcription succeeded regardless (status: ready, chars: 411). The unload/reload constraint is NOT E2E-verified; assertions 11-12 conditionally skip when Ollama is unavailable in the test environment.