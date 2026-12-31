import apiClient from './client'
import type {
  Podcast,
  Episode,
  CreatePodcastRequest,
  UpdatePodcastRequest,
  CreateEpisodeRequest,
  UpdateEpisodeRequest,
} from '@/lib/types/podcasts'

export const podcastsApi = {
  list: async (notebookId?: string): Promise<Podcast[]> => {
    const params = notebookId ? { notebook_id: notebookId } : undefined
    const response = await apiClient.get<Podcast[]>('/podcasts', { params })
    return response.data
  },
  get: async (id: string): Promise<Podcast> => {
    const response = await apiClient.get<Podcast>(`/podcasts/${id}`)
    return response.data
  },
  create: async (data: CreatePodcastRequest): Promise<Podcast> => {
    const response = await apiClient.post<Podcast>('/podcasts', data)
    return response.data
  },
  update: async (id: string, data: UpdatePodcastRequest): Promise<Podcast> => {
    const response = await apiClient.put<Podcast>(`/podcasts/${id}`, data)
    return response.data
  },
  delete: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(`/podcasts/${id}`)
    return response.data
  },
  listEpisodes: async (podcastId: string): Promise<Episode[]> => {
    const response = await apiClient.get<Episode[]>(`/podcasts/${podcastId}/episodes`)
    return response.data
  },
  createEpisode: async (
    podcastId: string,
    data: CreateEpisodeRequest,
  ): Promise<Episode> => {
    const response = await apiClient.post<Episode>(
      `/podcasts/${podcastId}/episodes`,
      data,
    )
    return response.data
  },
  updateEpisode: async (
    id: string,
    data: UpdateEpisodeRequest,
  ): Promise<Episode> => {
    const response = await apiClient.put<Episode>(`/episodes/${id}`, data)
    return response.data
  },
  deleteEpisode: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(`/episodes/${id}`)
    return response.data
  },
  generateOutline: async (
    id: string,
    data?: { model_override?: string },
  ): Promise<Episode> => {
    const body = data ?? {}
    const response = await apiClient.post<Episode>(
      `/episodes/${id}/generate-outline`,
      body,
      { timeout: 120_000 },
    )
    return response.data
  },
  generateTranscript: async (
    id: string,
    data?: { model_override?: string },
  ): Promise<Episode> => {
    const body = data ?? {}
    const response = await apiClient.post<Episode>(
      `/episodes/${id}/generate-transcript`,
      body,
      { timeout: 180_000 },
    )
    return response.data
  },
}
