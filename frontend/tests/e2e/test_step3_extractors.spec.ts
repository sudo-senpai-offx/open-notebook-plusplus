import { test, expect } from '@playwright/test'

test.setTimeout(120000)

const PASSWORD = 'eeUf2oJkuQBT1ma9ngtNUfny1k6N'
const BACKEND = 'http://localhost:5055'

const EXPECTED_METHOD: Record<string, string[]> = {
  'sample.md': ['native'],
  'sample.py': ['native'],
  'sample.html': ['trafilatura'],
  'native-1.pdf': ['pymupdf'],
  'native-2.pdf': ['pymupdf'],
  'native-3.pdf': ['pymupdf'],
  'scanned.pdf': ['tesseract'],
  'doc-1.docx': ['python-docx'],
  'doc-2.docx': ['python-docx'],
  'slides.pptx': ['python-pptx'],
  'book.epub': ['ebooklib'],
  'image-with-text.png': ['tesseract'],
}

const FIXTURES = Object.keys(EXPECTED_METHOD)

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
): Promise<{ id: string; detail: any }> {
  const fs = await import('fs')
  const buffer = fs.readFileSync(filePath)
  console.log(`DEBUG upload ${filePath}: buffer size = ${buffer.length}, first bytes = ${buffer.subarray(0, 20).toString('hex')}`)
  const res = await request.post(`${BACKEND}/api/sources`, {
    headers: { Authorization: `Bearer ${PASSWORD}` },
    multipart: {
      type: 'upload',
      notebooks: '[]',
      file: {
        name: filePath.split('/').pop()!,
        mimeType: filePath.endsWith('.pdf') ? 'application/pdf' : 'application/octet-stream',
        buffer,
      },
    },
  })
  if (!res.ok()) {
    const text = await res.text()
    throw new Error(`Upload failed for ${filePath}: HTTP ${res.status()} ${text}`)
  }
  const result = await res.json()
  const sourceId = result.id
  expect(sourceId).toBeTruthy()

  console.log(`POST response for ${filePath}:`, JSON.stringify(result, null, 2))
  console.log(`DEBUG: typeof extraction_method = ${typeof result.extraction_method}, value = ${JSON.stringify(result.extraction_method)}`)
  console.log(`DEBUG: typeof raw_char_count = ${typeof result.raw_char_count}, value = ${JSON.stringify(result.raw_char_count)}`)
  console.log(`DEBUG: keys = ${Object.keys(result).join(', ')}`)

  // POST response includes extraction_method and raw_char_count from sync processing
  expect(result.extraction_method).toBeTruthy()
  expect(result.raw_char_count).toBeGreaterThan(0)

  return { id: sourceId, detail: result }
  return { id: sourceId, detail }
}

test.describe('Phase 1 Step 3 — per-format extractors', () => {
  test('ingesting 12 fixtures produces 12 sources with correct extractor methods', async ({
    request,
  }) => {
    const notebookId = await getGtb204Id(request)

    const sourceIds: Record<string, string> = {}
    for (const filename of FIXTURES) {
      const result = await uploadAndVerify(
        request,
        notebookId,
        `/home/dev-sudo-senpai/open-notebook/tests/fixtures/ingest/${filename}`,
      )
      sourceIds[filename] = result.id

      const expected = EXPECTED_METHOD[filename]
      expect(expected).toContain(result.detail.extraction_method)
    }

    const sourcesRes = await request.get(`${BACKEND}/api/sources`, {
      headers: { Authorization: `Bearer ${PASSWORD}` },
    })
    expect(sourcesRes.ok()).toBeTruthy()
    const sources = await sourcesRes.json()
    expect(sources.length).toBeGreaterThanOrEqual(12)

    const scannedId = sourceIds['scanned.pdf']
    const imageId = sourceIds['image-with-text.png']
    const scannedRes = await request.get(
      `${BACKEND}/api/sources/${encodeURIComponent(scannedId)}`,
      { headers: { Authorization: `Bearer ${PASSWORD}` } },
    )
    expect(scannedRes.ok()).toBeTruthy()
    const scannedDetail = await scannedRes.json()
    expect(Array.isArray(scannedDetail.extraction_warnings)).toBeTruthy()
    expect(scannedDetail.extraction_warnings.length).toBeGreaterThan(0)

    const imageRes = await request.get(
      `${BACKEND}/api/sources/${encodeURIComponent(imageId)}`,
      { headers: { Authorization: `Bearer ${PASSWORD}` } },
    )
    expect(imageRes.ok()).toBeTruthy()
    const imageDetail = await imageRes.json()
    expect(Array.isArray(imageDetail.extraction_warnings)).toBeTruthy()
    expect(imageDetail.extraction_warnings.length).toBeGreaterThan(0)

    const errorsRes = await request.get(`${BACKEND}/api/errors`, {
      headers: { Authorization: `Bearer ${PASSWORD}` },
    })
    expect(errorsRes.ok()).toBeTruthy()
    const errors = await errorsRes.json()
    expect(Array.isArray(errors)).toBeTruthy()
    expect(errors.length).toBe(0)
  })
})
