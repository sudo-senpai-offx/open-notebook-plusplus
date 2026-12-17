import { test, expect } from '@playwright/test'

test.setTimeout(180000)

const PASSWORD = 'eeUf2oJkuQBT1ma9ngtNUfny1k6N'
const BACKEND = 'http://localhost:5055'

// Phase 3 fixtures per docs/FLASHCARD_FROM_TRANSCRIPTS.md §5
// long-speech.mp3 is 68.47s with 142 words of transcript content
const LONG_SPEECH_FIXTURE = {
  audioFile: 'long-speech.mp3',
  transcriptFile: 'long-speech.mp3.txt',
  durationSeconds: 68.47,
  expectedCardsFloor: 12,
}

const FIXTURES_DIR = '/home/dev-sudo-senpai/open-notebook/tests/fixtures/ingest'

async function createNotebook(request: any): Promise<string> {
  const res = await request.post(`${BACKEND}/api/notebooks`, {
    headers: {
      Authorization: `Bearer ${PASSWORD}`,
      'Content-Type': 'application/json',
    },
    data: { name: 'Phase 3 Flashcard Test Notebook' },
  })
  expect(res.ok()).toBeTruthy()
  const result = await res.json()
  expect(result.id).toBeTruthy()
  return result.id
}

async function createTextSource(
  request: any,
  notebookId: string,
  title: string,
  content: string,
): Promise<string> {
  const res = await request.post(`${BACKEND}/api/sources/json`, {
    headers: {
      Authorization: `Bearer ${PASSWORD}`,
      'Content-Type': 'application/json',
    },
    data: { title, type: 'text', content, notebooks: [notebookId] },
  })
  expect(res.ok()).toBeTruthy()
  const result = await res.json()
  expect(result.id).toBeTruthy()
  return result.id
}

async function generateFlashcards(
  request: any,
  sourceId: string,
  count: number = 20,
): Promise<any> {
  const res = await request.post(`${BACKEND}/api/study/generate-flashcards`, {
    headers: {
      Authorization: `Bearer ${PASSWORD}`,
      'Content-Type': 'application/json',
    },
    data: { source_id: sourceId, count },
  })
  expect(res.ok()).toBeTruthy()
  return await res.json()
}

function assertCardQuality(cards: any[]): void {
  for (const card of cards) {
    expect(card.front.length).toBeLessThanOrEqual(200)
    expect(card.back.length).toBeLessThanOrEqual(500)
    expect(card.back.length).toBeGreaterThanOrEqual(20)
    expect(card.back.length).toBeGreaterThanOrEqual(card.front.length * 0.5)
    const fillerWords = ['um', 'uh', 'you know', 'like', 'so']
    const combined = (card.front + ' ' + card.back).toLowerCase()
    for (const filler of fillerWords) {
      expect(combined).not.toContain(filler)
    }
    const metaPatterns = [
      'what did the speaker say',
      'tell me about this topic',
      'based on the transcript',
      'in the audio',
    ]
    for (const pattern of metaPatterns) {
      expect(card.front.toLowerCase()).not.toContain(pattern)
      expect(card.back.toLowerCase()).not.toContain(pattern)
    }
    expect(card.front.trim().endsWith('?')).toBeTruthy()
  }
}

test.describe('Phase 3 — flashcard generation from transcripts', () => {
  test('generates flashcards from long-text transcript (derived from 60s+ audio)', async ({
    request,
  }) => {
    // ── 1. Create notebook ──
    const notebookId = await createNotebook(request)

    // ── 2. Read transcript from long-speech fixture ──
    const fs = await import('fs')
    const transcript = fs.readFileSync(
      `${FIXTURES_DIR}/${LONG_SPEECH_FIXTURE.transcriptFile}`,
      'utf-8',
    )
    expect(transcript.length).toBeGreaterThan(0)

    // ── 3. Create text source from transcript ──
    const sourceId = await createTextSource(
      request,
      notebookId,
      'Long-speech transcript (68s audio)',
      transcript,
    )

    // ── 4. Verify source has full_text ──
    const updatedSource = await request.get(
      `${BACKEND}/api/sources/${sourceId}`,
      { headers: { Authorization: `Bearer ${PASSWORD}` } },
    )
    const sourceJson = await updatedSource.json()
    expect(sourceJson.full_text).toBeTruthy()
    expect(sourceJson.full_text.length).toBeGreaterThan(0)

    // ── 5. Generate flashcards ──
    const result = await generateFlashcards(request, sourceId, 20)

    // ── 6. Assertions ──
    expect(result.ok).toBeTruthy()
    expect(result.generated).toBeGreaterThanOrEqual(
      LONG_SPEECH_FIXTURE.expectedCardsFloor,
    )
    expect(result.skipped).toBe(0)

    // ── 7. Card quality assertions ──
    assertCardQuality(result.cards)

    console.log(
      `Generated ${result.generated} cards from ${sourceJson.full_text.length} chars of transcript`,
    )
  })

  test('card count meets floor for long-audio-derived transcript', async ({
    request,
  }) => {
    const notebookId = await createNotebook(request)

    const fs = await import('fs')
    const transcript = fs.readFileSync(
      `${FIXTURES_DIR}/${LONG_SPEECH_FIXTURE.transcriptFile}`,
      'utf-8',
    )

    const sourceId = await createTextSource(
      request,
      notebookId,
      'Long-speech transcript floor test',
      transcript,
    )

    const result = await generateFlashcards(request, sourceId, 20)

    expect(result.generated).toBeGreaterThanOrEqual(12)
    expect(result.cards.length).toBeGreaterThanOrEqual(12)

    console.log(
      `Card count: ${result.generated} generated, floor: ${LONG_SPEECH_FIXTURE.expectedCardsFloor}`,
    )
  })
})
