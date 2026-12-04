import apiClient from './client'
import {
  AdvanceResult,
  BeatChoice,
  CanonAnchor,
  CreateSessionRequest,
  CreateSessionResponse,
  DivertRequest,
  DivertResult,
  JumpRequest,
  JumpResult,
  StorySession,
  StoryTreeResponse,
} from '@/lib/types/storytelling'

export const storytellingApi = {
  /**
   * Initialize a regulated storytelling session: generate canon anchors
   * (spine) from the notebook's hierarchical_summary and persist the root
   * spine beat.
   * POST /storytelling/sessions
   */
  createSession: async (payload: CreateSessionRequest) => {
    const response = await apiClient.post<CreateSessionResponse>(
      '/storytelling/sessions',
      payload
    )
    return response.data
  },

  /**
   * List regulated storytelling sessions, optionally filtered by notebook.
   * GET /storytelling/sessions
   */
  listSessions: async (notebookId?: string) => {
    const response = await apiClient.get<StorySession[]>('/storytelling/sessions', {
      params: { ...(notebookId ? { notebook_id: notebookId } : {}) },
    })
    return response.data
  },

  /**
   * Get a single regulated storytelling session by ID.
   * GET /storytelling/sessions/{id}
   */
  getSession: async (sessionId: string) => {
    const response = await apiClient.get<StorySession>(
      `/storytelling/sessions/${sessionId}`
    )
    return response.data
  },

  /**
   * Get the full beat tree for a session (for graph rendering).
   * GET /storytelling/sessions/{id}/tree
   */
  getSessionTree: async (sessionId: string) => {
    const response = await apiClient.get<StoryTreeResponse>(
      `/storytelling/sessions/${sessionId}/tree`
    )
    return response.data
  },

  /**
   * Progress along the spine, or trigger a mandatory reconverge beat when
   * the diversion budget is exhausted.
   * POST /storytelling/sessions/{id}/advance
   */
  advanceBeat: async (sessionId: string) => {
    const response = await apiClient.post<AdvanceResult>(
      `/storytelling/sessions/${sessionId}/advance`
    )
    return response.data
  },

  /**
   * Branch off-spine into a divert beat, consuming one unit of the
   * diversion budget.
   * POST /storytelling/sessions/{id}/divert
   */
  divertBeat: async (sessionId: string, payload: DivertRequest) => {
    const response = await apiClient.post<DivertResult>(
      `/storytelling/sessions/${sessionId}/divert`,
      payload
    )
    return response.data
  },

  /**
   * Warp to a specific canon anchor, reset the diversion budget, and emit
   * a jump bridge beat.
   * POST /storytelling/sessions/{id}/jump
   */
  jumpToAnchor: async (sessionId: string, payload: JumpRequest) => {
    const response = await apiClient.post<JumpResult>(
      `/storytelling/sessions/${sessionId}/jump`,
      payload
    )
    return response.data
  },
}
