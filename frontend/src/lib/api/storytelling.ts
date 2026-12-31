import apiClient from './client'
import type {
  StorytellingSession,
  StorytellingBeat,
  StorytellingTreeResponse,
  CreateStorytellingSessionRequest,
  UpdateStorytellingSessionRequest,
  CreateStorytellingBeatRequest,
  UpdateStorytellingBeatRequest,
} from '@/lib/types/storytelling'

export const storytellingApi = {
  list: async (notebookId?: string): Promise<StorytellingSession[]> => {
    const params = notebookId ? { notebook_id: notebookId } : undefined
    const response = await apiClient.get<StorytellingSession[]>(
      '/storytelling/sessions',
      { params },
    )
    return response.data
  },
  get: async (id: string): Promise<StorytellingSession> => {
    const response = await apiClient.get<StorytellingSession>(
      `/storytelling/sessions/${id}`,
    )
    return response.data
  },
  create: async (
    data: CreateStorytellingSessionRequest,
  ): Promise<StorytellingSession> => {
    const response = await apiClient.post<StorytellingSession>(
      '/storytelling/sessions',
      data,
    )
    return response.data
  },
  update: async (
    id: string,
    data: UpdateStorytellingSessionRequest,
  ): Promise<StorytellingSession> => {
    const response = await apiClient.put<StorytellingSession>(
      `/storytelling/sessions/${id}`,
      data,
    )
    return response.data
  },
  delete: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(
      `/storytelling/sessions/${id}`,
    )
    return response.data
  },
  getTree: async (id: string): Promise<StorytellingTreeResponse> => {
    const response = await apiClient.get<StorytellingTreeResponse>(
      `/storytelling/sessions/${id}/tree`,
    )
    return response.data
  },
  listBeats: async (sessionId: string): Promise<StorytellingBeat[]> => {
    const response = await apiClient.get<StorytellingBeat[]>(
      `/storytelling/sessions/${sessionId}/beats`,
    )
    return response.data
  },
  createBeat: async (
    sessionId: string,
    data: CreateStorytellingBeatRequest,
  ): Promise<StorytellingBeat> => {
    const response = await apiClient.post<StorytellingBeat>(
      `/storytelling/sessions/${sessionId}/beats`,
      data,
    )
    return response.data
  },
  updateBeat: async (
    id: string,
    data: UpdateStorytellingBeatRequest,
  ): Promise<StorytellingBeat> => {
    const response = await apiClient.put<StorytellingBeat>(
      `/storytelling/beats/${id}`,
      data,
    )
    return response.data
  },
  deleteBeat: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(
      `/storytelling/beats/${id}`,
    )
    return response.data
  },
  generateRoot: async (
    sessionId: string,
    data?: { model_override?: string },
  ): Promise<StorytellingBeat> => {
    const response = await apiClient.post<StorytellingBeat>(
      `/storytelling/sessions/${sessionId}/generate-root`,
      data,
    )
    return response.data
  },
  generateChildren: async (
    beatId: string,
    data?: { model_override?: string },
  ): Promise<StorytellingBeat[]> => {
    const response = await apiClient.post<StorytellingBeat[]>(
      `/storytelling/beats/${beatId}/generate-children`,
      data,
      { timeout: 120_000 },
    )
    return response.data
  },
}
