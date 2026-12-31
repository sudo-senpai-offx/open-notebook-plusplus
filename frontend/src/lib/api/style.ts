import apiClient from './client'
import type {
  StyleProfile,
  CreateStyleProfileRequest,
  UpdateStyleProfileRequest,
  StyleScore,
  ScoreStyleRequest,
  ScoreStyleResponse,
} from '@/lib/types/style'

export const styleApi = {
  listProfiles: async (): Promise<StyleProfile[]> => {
    const response = await apiClient.get<StyleProfile[]>('/style/profiles')
    return response.data
  },
  getProfile: async (id: string): Promise<StyleProfile> => {
    const response = await apiClient.get<StyleProfile>(`/style/profiles/${id}`)
    return response.data
  },
  createProfile: async (
    data: CreateStyleProfileRequest,
  ): Promise<StyleProfile> => {
    const response = await apiClient.post<StyleProfile>(
      '/style/profiles',
      data,
    )
    return response.data
  },
  updateProfile: async (
    id: string,
    data: UpdateStyleProfileRequest,
  ): Promise<StyleProfile> => {
    const response = await apiClient.put<StyleProfile>(
      `/style/profiles/${id}`,
      data,
    )
    return response.data
  },
  deleteProfile: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(`/style/profiles/${id}`)
    return response.data
  },
  listScores: async (profileId: string): Promise<StyleScore[]> => {
    const response = await apiClient.get<StyleScore[]>(
      `/style/scores?profile_id=${profileId}`,
    )
    return response.data
  },
  deleteScore: async (id: string): Promise<boolean> => {
    const response = await apiClient.delete<boolean>(`/style/scores/${id}`)
    return response.data
  },
  scoreContent: async (
    data: ScoreStyleRequest,
  ): Promise<ScoreStyleResponse> => {
    const response = await apiClient.post<ScoreStyleResponse>(
      '/style/score',
      data,
      { timeout: 120_000 },
    )
    return response.data
  },
}
