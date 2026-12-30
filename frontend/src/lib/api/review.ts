import apiClient from './client'

export type ReviewRating = 'again' | 'hard' | 'good' | 'easy'

const RATING_TO_FSRS: Record<ReviewRating, number> = {
  again: 1,
  hard: 2,
  good: 3,
  easy: 4,
}

export interface DueCard {
  id: string
  model: 'basic' | 'cloze'
  front: string | null
  back: string | null
  cloze_text: string | null
  tags: string[]
  guid: string | null
  source_id: string | null
  notebook_id: string | null
}

export interface GradeResult {
  id: string
  due: string
}

export interface UndoResult {
  id: string
  due: string | null
  state: string
  restored_from: string
}

export const reviewApi = {
  due: async (notebookId?: string, limit = 50): Promise<DueCard[]> => {
    const params = new URLSearchParams({ limit: String(limit) })
    if (notebookId) params.set('notebook_id', notebookId)
    const response = await apiClient.get<DueCard[]>(`/flashcards/due?${params}`)
    return response.data
  },

  grade: async (
    cardId: string,
    rating: ReviewRating,
    durationMs = 0
  ): Promise<GradeResult> => {
    const response = await apiClient.post<GradeResult>(
      `/flashcards/${encodeURIComponent(cardId)}/review`,
      { rating: RATING_TO_FSRS[rating], duration_ms: durationMs }
    )
    return response.data
  },

  undo: async (cardId: string): Promise<UndoResult> => {
    const response = await apiClient.post<UndoResult>(
      `/flashcards/${encodeURIComponent(cardId)}/undo`
    )
    return response.data
  },

  retention: async (): Promise<{ desired_retention: number }> => {
    const response = await apiClient.get<{ desired_retention: number }>(
      '/flashcards/retention'
    )
    return response.data
  },
}
