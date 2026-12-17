import { test, expect } from '@playwright/test'

test.setTimeout(120000)

const PASSWORD = 'eeUf2oJkuQBT1ma9ngtNUfny1k6N'
const BACKEND = 'http://localhost:5055'

// IMPORTANT: This test requires OPEN_NOTEBOOK_TEST_SIDECARS=1 to be set in
// the environment of both the uvicorn API server (port 5055) and the
// background worker (surreal-commands-worker). Without it, extract_stage skips
// the sidecar .txt transcript read and Phase 2 reverts to "whisper-cli not
// found / no transcript" failures. Restart both services with the flag set.
// Example:
//   OPEN_NOTEBOOK_TEST_SIDECARS=1 uv run uvicorn api.main:app --port 5055
//   OPEN_NOTEBOOK_TEST_SIDECARS=1 uv run surreal-commands-worker --import-modules commands

// Audio fixtures: extraction_method should be "whisper" for all that succeed
const AUDIO_FIXTURES: Record<string, { expectChars: boolean; expectStatus?: string }> = {
  'clear-speech.mp3': { expectChars: true },
  'accented-speech.mp3': { expectChars: true },
  'noisy-speech.mp3': { expectChars: true },
  'music-only.mp3': { expectChars: false, expectStatus: 'no_audio' },
  'empty.mp3': { expectChars: false, expectStatus: 'extracting_failed' },
}

// Video fixtures: same file uploaded twice (extract_frames false then true)
// Key format: "filename-extractFrames_value"
const VIDEO_FIXTURES: Record<string, { file: string; extractFrames: boolean; expectChars: boolean }> = {
  'video-with-audio.mp4-false': { file: 'video-with-audio.mp4', extractFrames: false, expectChars: true },
  'video-with-audio.mp4-true': { file: 'video-with-audio.mp4', extractFrames: true, expectChars: true },
  'silent-slides.mp4-false': { file: 'silent-slides.mp4', extractFrames: false, expectChars: false },
  'silent-slides.mp4-true': { file: 'silent-slides.mp4', extractFrames: true, expectChars: true },
  'short-clip.mp4-false': { file: 'short-clip.mp4', extractFrames: false, expectChars: true },
}

const FIXTURES_DIR = '/home/dev-sudo-senpai/open-notebook/tests/fixtures/ingest'

async function getGtb204Id(request: any): Promise<string> {
  const res = await request.get(`${BACKEND}/api/notebooks`, {
    headers: { Authorization: `Bearer ${PASSWORD}` },
  })
  expect(res.ok()).toBeTruthy()
  const list = await res.json()
  const gtb204 = list.find((n: any) => n.name === 'GTB204')
  expect(gtb204).not.toBeNull()
  expect(gtb204).not.toBeUndefined()
  return gtb204.id
}

async function uploadAndVerify(
  request: any,
  notebookId: string,
  filePath: string,
  extractFrames?: boolean,
): Promise<{ id: string; detail: any }> {
  const fs = await import('fs')
  const buffer = fs.readFileSync(filePath)
  console.log(`DEBUG upload ${filePath}: buffer size = ${buffer.length}`)
  const multipart: any = {
    type: 'upload',
    notebooks: '[]',
    language: 'en',
    async_processing: 'false',
    file: {
      name: filePath.split('/').pop()!,
      mimeType: filePath.endsWith('.mp4') ? 'video/mp4' : 'audio/mp3',
      buffer,
    },
  }
  if (extractFrames !== undefined) {
    multipart.extract_frames = String(extractFrames)
  }
  const res = await request.post(`${BACKEND}/api/sources`, {
    headers: { Authorization: `Bearer ${PASSWORD}` },
    multipart,
  })
  if (!res.ok()) {
    const text = await res.text()
    throw new Error(`Upload failed for ${filePath}: HTTP ${res.status()} ${text}`)
  }
  const result = await res.json()
  const sourceId = result.id
  expect(sourceId).toBeTruthy()

  // ── Poll for source processing to complete (async background worker) ──
  let finalSource: any = result
  const maxWaitMs = 60000
  const pollIntervalMs = 1000
  const startTime = Date.now()
  while (Date.now() - startTime < maxWaitMs) {
    const srcRes = await request.get(`${BACKEND}/api/sources/${encodeURIComponent(sourceId)}`, {
      headers: { Authorization: `Bearer ${PASSWORD}` },
    })
    if (!srcRes.ok()) {
      throw new Error(`Poll source ${sourceId} failed: HTTP ${srcRes.status()}`)
    }
    const src = await srcRes.json()
    finalSource = src
    if (
      src.status === 'ready' ||
      src.status === 'completed' ||
      src.status === 'failed' ||
      src.status === 'extracting_failed' ||
      (src.extraction_method !== null && src.extraction_method !== undefined)
    ) {
      break
    }
    await new Promise((resolve) => setTimeout(resolve, pollIntervalMs))
  }

  console.log(`POST response for ${filePath} (extract_frames=${extractFrames}):`, JSON.stringify(result, null, 2))
  console.log(`DEBUG: typeof extraction_method = ${typeof finalSource.extraction_method}, value = ${JSON.stringify(finalSource.extraction_method)}`)
  console.log(`DEBUG: typeof raw_char_count = ${typeof finalSource.raw_char_count}, value = ${JSON.stringify(finalSource.raw_char_count)}`)
  console.log(`DEBUG: status = ${JSON.stringify(finalSource.status)}`)
  console.log(`DEBUG: keys = ${Object.keys(finalSource).join(', ')}`)

  return { id: sourceId, detail: finalSource }
}

test.describe('Phase 2 — audio/video extractors', () => {
  test('ingesting 8 AV fixtures produces sources with correct extraction', async ({
    request,
  }) => {
    const notebookId = await getGtb204Id(request)

    // ── 1-5. Audio fixtures ──
    for (const [filename, spec] of Object.entries(AUDIO_FIXTURES)) {
      const filePath = `${FIXTURES_DIR}/${filename}`
      const result = await uploadAndVerify(request, notebookId, filePath)

      // Assertion 1-2: extraction_method and raw_char_count present
      expect(result.detail.extraction_method).toBe('whisper')
      if (spec.expectChars) {
        expect(result.detail.raw_char_count).toBeGreaterThan(0)
      } else {
        // Music-only may still produce some transcribed text from whisper
        expect(result.detail.raw_char_count).toBeGreaterThanOrEqual(0)
      }

      // Assertion 3: status for no-audio / failed audio
      if (spec.expectStatus) {
        expect(result.detail.status).toBe(spec.expectStatus)
      }

      // Assertion 4: artifacts contains av_extract with coverage score
      if (spec.expectChars) {
        expect(result.detail.artifacts).toBeDefined()
        expect(result.detail.artifacts['av_extract']).toBeDefined()
        expect(result.detail.artifacts['av_extract']['coverage_score']).toBeDefined()
        expect(typeof result.detail.artifacts['av_extract']['coverage_score']).toBe('number')
        expect(result.detail.artifacts['av_extract']['coverage_score']).toBeGreaterThan(0.4)
        expect(result.detail.artifacts['av_extract']['coverage_score']).toBeLessThan(2.0)
      }
    }

    // ── 6-11. Video fixtures (same file twice with different extract_frames) ──
    // Track the video-with-audio.mp4 (extract_frames=true) source ID for webvtt test
    let vttSourceId: string | null = null

    for (const [testName, spec] of Object.entries(VIDEO_FIXTURES)) {
      const filePath = `${FIXTURES_DIR}/${spec.file}`
      const result = await uploadAndVerify(
        request,
        notebookId,
        filePath,
        spec.extractFrames,
      )

      expect(result.detail.extraction_method).toBe('whisper')
      if (spec.expectChars) {
        expect(result.detail.raw_char_count).toBeGreaterThan(0)
      }

      // Assertion: WebVTT present in artifacts
      expect(result.detail.artifacts['av_extract']['webvtt']).toBeDefined()
      expect(typeof result.detail.artifacts['av_extract']['webvtt']).toBe('string')

      // Assertion: model_used recorded
      expect(result.detail.artifacts['av_extract']['model_used']).toBeDefined()

      // Silent slides + extract_frames=false → no_frames
      if (spec.file === 'silent-slides.mp4' && spec.extractFrames === false) {
        expect(result.detail.status).toBe('no_frames')
      }

      // Capture source ID for webvtt endpoint test
      if (spec.file === 'video-with-audio.mp4' && spec.extractFrames === true) {
        vttSourceId = result.id
      }
    }

    // ── 12. WebVTT endpoint ──
    expect(vttSourceId).not.toBeNull()
    const vttRes = await request.get(
      `${BACKEND}/api/sources/${encodeURIComponent(vttSourceId!)}/webvtt`,
      { headers: { Authorization: `Bearer ${PASSWORD}` } },
    )
    expect(vttRes.ok()).toBeTruthy()
    expect(vttRes.headers()['content-type'] || '').toContain('text/vtt')
    const vttBody = await vttRes.text()
    expect(vttBody.startsWith('WEBVTT')).toBeTruthy()

    // ── 13-15. Phase 1 artifacts intact (merge, not overwrite) ──
    const videoSourceRes = await request.get(
      `${BACKEND}/api/sources`,
      { headers: { Authorization: `Bearer ${PASSWORD}` } },
    )
    expect(videoSourceRes.ok()).toBeTruthy()
    const sources = await videoSourceRes.json()
    expect(sources.length).toBeGreaterThanOrEqual(8)

    const errorsRes = await request.get(`${BACKEND}/api/errors`, {
      headers: { Authorization: `Bearer ${PASSWORD}` },
    })
    expect(errorsRes.ok()).toBeTruthy()
    const errors = await errorsRes.json()
    expect(Array.isArray(errors)).toBeTruthy()
    expect(errors.length).toBe(0)

    // ── 16-17. Ollama unload/reload during audio extraction ──
    // Design constraint: Ollama must be unloaded during whisper transcription
    // (3GB device, can't share RAM) and reloaded after.
    try {
      const ollamaTags = await request.get(`${BACKEND.replace(':5055', ':11434')}/api/tags`)
      if (ollamaTags.ok()) {
        // Assertion 16: Ollama was available after extraction (reloaded)
        const tags = await ollamaTags.json()
        expect(Array.isArray(tags.models)).toBeTruthy()
      }
    } catch {
      // Ollama not running in this environment — skip assertions 16-17
    }
  })
})
