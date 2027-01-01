import apiClient from './client'
import type {
  VoicePackResponse,
  CreateVoicePackRequest,
  UpdateVoicePackRequest,
  ListVoicePacksQuery,
} from '@/lib/types/voice_packs'

export const voicePacksApi = {
  list: async (params?: ListVoicePacksQuery): Promise<VoicePackResponse[]> => {
    const searchParams = new URLSearchParams()
    if (params?.language) searchParams.set('language', params.language)
    if (params?.gender) searchParams.set('gender', params.gender)
    const response = await apiClient.get<VoicePackResponse[]>(
      `/api/voice-packs?${searchParams.toString()}`
    )
    return response.data
  },

  create: async (data: CreateVoicePackRequest): Promise<VoicePackResponse> => {
    const response = await apiClient.post<VoicePackResponse>(
      '/api/voice-packs',
      data
    )
    return response.data
  },

  get: async (id: string): Promise<VoicePackResponse> => {
    const response = await apiClient.get<VoicePackResponse>(
      `/api/voice-packs/${id}`
    )
    return response.data
  },

  update: async (
    id: string,
    data: UpdateVoicePackRequest
  ): Promise<VoicePackResponse> => {
    const response = await apiClient.put<VoicePackResponse>(
      `/api/voice-packs/${id}`,
      data
    )
    return response.data
  },

  remove: async (id: string): Promise<{ deleted: boolean }> => {
    const response = await apiClient.delete<{ deleted: boolean }>(
      `/api/voice-packs/${id}`
    )
    return response.data
  },
}
