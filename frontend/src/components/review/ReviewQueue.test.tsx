import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ReviewQueue } from './ReviewQueue'
import { reviewApi } from '@/lib/api/review'

vi.mock('@/lib/api/review', () => ({
  reviewApi: {
    due: vi.fn(),
    grade: vi.fn(),
    undo: vi.fn(),
    retention: vi.fn(),
  },
}))

const mockDue = vi.mocked(reviewApi.due)
const mockGrade = vi.mocked(reviewApi.grade)
const mockUndo = vi.mocked(reviewApi.undo)

const card = {
  id: 'flashcard:1',
  model: 'basic' as const,
  front: 'Capital of France?',
  back: 'Paris',
  cloze_text: null,
  tags: [],
  guid: 'abc',
  source_id: 'source:1',
  notebook_id: 'notebook:1',
}

describe('ReviewQueue', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockDue.mockResolvedValue([card])
    mockGrade.mockResolvedValue({ id: 'flashcard:1', due: 'later' })
    mockUndo.mockResolvedValue({ id: 'flashcard:1', due: 'later', state: 'learning', restored_from: 'review_history:xyz' })
  })

  it('shows the prompt, reveals, then grades', async () => {
    mockGrade.mockResolvedValue({ id: 'flashcard:1', due: 'later' })
    render(<ReviewQueue />)
    expect(await screen.findByText('Capital of France?')).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'review.reveal' }))
    expect(await screen.findByText('Paris')).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'review.grade_good' }))
    await waitFor(() => expect(mockGrade).toHaveBeenCalled())
    expect(mockGrade.mock.calls[0][0]).toBe('flashcard:1')
    expect(mockGrade.mock.calls[0][1]).toBe('good')
  })

  it('shows the empty queue state', async () => {
    mockDue.mockResolvedValue([])
    render(<ReviewQueue />)
    expect(await screen.findByText('review.queueEmpty')).toBeDefined()
  })

  it('Space reveals card when unrevealed', async () => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    expect(screen.queryByText('Paris')).not.toBeInTheDocument()
    fireEvent.keyDown(window, { code: 'Space', key: ' ' })
    expect(await screen.findByText('Paris')).toBeDefined()
    expect(mockGrade).not.toHaveBeenCalled()
  })

  it('Space grades Good when revealed', async () => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // reveal
    await screen.findByText('Paris')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // grade Good
    await waitFor(() => expect(mockGrade).toHaveBeenCalledWith('flashcard:1', 'good', expect.any(Number)))
  })

  it('Z undoes last grade', async () => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // reveal
    await screen.findByText('Paris')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // grade Good
    await waitFor(() => expect(mockGrade).toHaveBeenCalled())
    fireEvent.keyDown(window, { code: 'KeyZ', key: 'z' }) // undo
    await waitFor(() => expect(mockUndo).toHaveBeenCalledWith('flashcard:1'))
  })

  it('Z undoes last grade', async () => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // reveal
    await screen.findByText('Paris')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // grade Good
    await waitFor(() => expect(mockGrade).toHaveBeenCalled())
    fireEvent.keyDown(window, { code: 'KeyZ', key: 'z' }) // undo
    await waitFor(() => expect(mockUndo).toHaveBeenCalledWith('flashcard:1'))
  })

  it.each([
    ['Digit1', 'again'],
    ['Digit2', 'hard'],
    ['Digit3', 'good'],
    ['Digit4', 'easy'],
  ])('key %s grades with rating %s', async (code, rating) => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    fireEvent.keyDown(window, { code: 'Space', key: ' ' }) // reveal
    await screen.findByText('Paris')
    fireEvent.keyDown(window, { code, key: code.replace('Digit', '') })
    await waitFor(() => expect(mockGrade).toHaveBeenCalledWith('flashcard:1', rating, expect.any(Number)))
  })

  it('shortcuts ignored when input focused', async () => {
    render(<ReviewQueue />)
    await screen.findByText('Capital of France?')
    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    fireEvent.keyDown(input, { code: 'Digit1', key: '1' })
    expect(mockGrade).not.toHaveBeenCalled()
    document.body.removeChild(input)
  })
})
