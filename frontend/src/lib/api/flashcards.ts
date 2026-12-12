import apiClient from './client'

export type FlashcardStatus = 'draft' | 'approved' | 'suspended' | 'tombstoned'

export interface Flashcard {
  id: string
  source_id: string | null
  notebook_id?: string | null
  model: 'basic' | 'cloze'
  front: string | null
  back: string | null
  cloze_text: string | null
  tags: string[]
  guid: string | null
  status: FlashcardStatus
  state?: string
  stability?: number
  difficulty?: number
  reps?: number
  lapses?: number
  due?: string | null
  last_review?: string | null
  generation_source?: string
  generation_prompt_hash?: string | null
  template_id?: string | null
  needs_review?: boolean
  suspended_reason?: string | null
}

export interface FlashcardCreate {
  model: 'basic' | 'cloze'
  front?: string
  back?: string
  cloze_text?: string
  tags?: string[]
  source_id?: string
}

export interface FlashcardEdit {
  front?: string
  back?: string
  cloze_text?: string
  tags?: string[]
}

export interface FlashcardGenerateRequest {
  notebook_id: string
  source_id?: string
  source_text: string
  language?: string
  card_type?: 'basic' | 'cloze'
  count?: number
  artifact_tier?: 'auto' | 'dense_facts' | 'raw' | 'hierarchical_summary'
}

export interface GeneratedDraftCard {
  id: string
  guid: string
  model: 'basic' | 'cloze'
  front: string | null
  back: string | null
  cloze_text: string | null
  hint: string | null
  chunk_id: string | null
  tags: string[]
  source_id: string | null
  notebook_id: string | null
  status: FlashcardStatus
  generation_source: string
  template_id: string | null
}

export interface FlashcardGenerateResponse {
  ok: boolean
  cards: GeneratedDraftCard[]
  count: number
  generated?: number
  error?: string
  // Regulated pipeline telemetry
  provider_used?: string | null
  artifact_tier_used?: string | null
  latency_ms?: number | null
  input_chars?: number | null
  output_chars?: number | null
  // Dedup info
  skipped_duplicates: number
}

export interface FlashcardExportResponse {
  ok: boolean
  filename: string
  size: number
}

// ── Analytics types ──────────────────────────────────────────────────────

export interface DueBreakdown {
  due_today: number
  overdue: number
  new: number
  learning: number
  review: number
  relearning: number
}

export interface FlashcardAnalytics {
  due_breakdown: DueBreakdown
  forecast_30d: number[]
  true_retention_7d: number | null
  true_retention_30d: number | null
  avg_review_duration_ms_7d: number | null
  avg_review_duration_ms_30d: number | null
  leeches: Array<{
    id: string
    front: string
    cloze_text: string | null
    lapses: number
    state: string
    notebook_id: string | null
  }>
  collectors_fallacy_ratio: number | null
  cards_created_7d: number
  cards_reviewed_7d: number
  notebook_id: string | null
  generated_at: string
}

const id = (cardId: string) => encodeURIComponent(cardId)

export const flashcardsApi = {
  list: async (filters?: { status?: FlashcardStatus; sourceId?: string }) => {
    const params = new URLSearchParams()
    if (filters?.status) params.set('status', filters.status)
    if (filters?.sourceId) params.set('source_id', filters.sourceId)
    const query = params.toString()
    const response = await apiClient.get<Flashcard[]>(
      `/flashcards${query ? `?${query}` : ''}`
    )
    return response.data
  },

  approve: async (cardId: string) => {
    const response = await apiClient.post<Flashcard>(`/flashcards/${id(cardId)}/approve`)
    return response.data
  },

  bulkApprove: async (options?: {
    notebookId?: string
    skipNeedsReview?: boolean
  }): Promise<{
    approved: number
    skipped_needs_review: number
    total_drafts: number
    errors: Array<{ id: string; error: string }>
  }> => {
    const response = await apiClient.post('/flashcards/bulk-approve', {
      notebook_id: options?.notebookId,
      skip_needs_review: options?.skipNeedsReview ?? true,
    })
    return response.data
  },

  update: async (cardId: string, fields: FlashcardEdit) => {
    const response = await apiClient.put<Flashcard>(`/flashcards/${id(cardId)}`, fields)
    return response.data
  },

  create: async (fields: FlashcardCreate): Promise<Flashcard> => {
    const body: Record<string, unknown> = { model: fields.model }
    for (const key of ['front', 'back', 'cloze_text', 'tags', 'source_id'] as const) {
      const value = fields[key]
      if (value !== undefined) body[key] = value
    }
    const response = await apiClient.post<Flashcard>('/flashcards', body)
    return response.data
  },

  reject: async (cardId: string) => {
    const response = await apiClient.post<{ id: string; deleted: boolean }>(
      `/flashcards/${id(cardId)}/reject`
    )
    return response.data
  },

  tombstone: async (cardId: string) => {
    const response = await apiClient.post<Flashcard>(`/flashcards/${id(cardId)}/tombstone`)
    return response.data
  },

  suspend: async (cardId: string, reason?: string) => {
    const response = await apiClient.post<Flashcard>(
      `/flashcards/${id(cardId)}/suspend`,
      reason ? { reason } : {}
    )
    return response.data
  },

  unsuspend: async (cardId: string) => {
    const response = await apiClient.post<Flashcard>(
      `/flashcards/${id(cardId)}/unsuspend`
    )
    return response.data
  },

  generate: async (fields: FlashcardGenerateRequest): Promise<FlashcardGenerateResponse> => {
    const response = await apiClient.post<FlashcardGenerateResponse>(
      '/flashcards/generate',
      fields
    )
    return response.data
  },

  /** Generate flashcards from a source via POST /api/study/generate-flashcards.
   * The backend loads the source's full_text internally — only source_id + count
   * are needed from the client. */
  generateFromSource: async (fields: {
    source_id: string
    count?: number
    card_type?: 'basic' | 'cloze'
  }): Promise<FlashcardGenerateResponse> => {
    const response = await apiClient.post<FlashcardGenerateResponse>(
      '/study/generate-flashcards',
      fields
    )
    return response.data
  },

  getAnalytics: async (
    notebookId?: string,
    leechThreshold = 4
  ): Promise<FlashcardAnalytics> => {
    const params = new URLSearchParams()
    if (notebookId) params.set('notebook_id', notebookId)
    params.set('leech_threshold', String(leechThreshold))
    const query = params.toString()
    const response = await apiClient.get<FlashcardAnalytics>(
      `/flashcards/analytics${query ? `?${query}` : ''}`
    )
    return response.data
  },

  export: async (deck?: string): Promise<FlashcardExportResponse> => {
    const params = new URLSearchParams()
    if (deck) params.set('deck', deck)
    const query = params.toString()
    const response = await apiClient.get<FlashcardExportResponse>(
      `/flashcards/export${query ? `?${query}` : ''}`,
      { responseType: 'blob' }
    )
    return response.data
  },
}
