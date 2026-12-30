import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import apiClient from './client'
import { reviewApi } from './review'

vi.mock('./client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

const mockGet = vi.mocked(apiClient.get)
const mockPost = vi.mocked(apiClient.post)

describe('reviewApi', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('lists due cards with a limit', async () => {
    mockGet.mockResolvedValue({ data: [] })
    await reviewApi.due(undefined, 25)
    expect(mockGet).toHaveBeenCalledWith('/flashcards/due?limit=25')
  })

  it('grades with rating and duration', async () => {
    mockPost.mockResolvedValue({ data: { id: 'flashcard:1', due: 'x' } })
    await reviewApi.grade('flashcard:1', 'good', 4200)
    expect(mockPost).toHaveBeenCalledWith('/flashcards/flashcard%3A1/review', {
      rating: 3,
      duration_ms: 4200,
    })
  })

  it('reads the retention target', async () => {
    mockGet.mockResolvedValue({ data: { desired_retention: 0.85 } })
    await expect(reviewApi.retention()).resolves.toEqual({ desired_retention: 0.85 })
  })
})
