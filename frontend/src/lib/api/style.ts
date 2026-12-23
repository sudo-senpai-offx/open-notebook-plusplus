import apiClient from './client'
import { isFeatureEnabled } from '@/lib/features'
import type { CalibrateProfileRequest, ScoreDraftRequest } from '@/lib/types/style'

const STYLE_SCORER_GATE_ERROR =
  'This feature requires PseudoMedusa integration and is disabled in this build.'

const requireStyleScorer = (): never => {
  throw new Error(STYLE_SCORER_GATE_ERROR)
}

const styleScorerEnabled = (): boolean => isFeatureEnabled('style_scorer')

export interface StylometricFingerprint {
  sentence_length_mean: number
  sentence_length_std: number
  type_token_ratio: number
  flesch_kincaid_grade: number
  passive_voice_ratio: number
  punctuation_distribution: Record<string, number>
  top_ngrams: string[]
}

export interface ProfileResponse {
  id?: string
  user_id: string
  name: string
  description?: string
  reference_texts: string[]
  baseline_fingerprint: StylometricFingerprint
  rubric_dimensions: string[]
  created?: string
  updated?: string
}

export interface ScoreResponse {
  id?: string
  profile_id: string
  overall_score: number
  dimension_scores: Record<string, number>
  baseline_comparison: Record<string, number>
  rubric_evaluation: Record<string, unknown>
  rewrite_deltas: string[]
  telemetry: Record<string, unknown>
  created?: string
}

export interface RunResponse {
  id?: string
  profile_id: string
  draft_text: string
  overall_score: number
  dimension_scores: Record<string, number>
  baseline_comparison: Record<string, number>
  rubric_evaluation: Record<string, unknown>
  rewrite_deltas: string[]
  telemetry: Record<string, unknown>
  created?: string
}

export interface CreateProfilePayload {
  user_id: string
  name: string
  reference_texts: string[]
  rubric_dimensions?: string[]
  description?: string
}

export const styleApi = {
  /**
   * List a user's style profiles. GET /style/profiles?user_id=
   */
  listProfiles: async (userId: string): Promise<ProfileResponse[]> => {
    if (!styleScorerEnabled()) return []
    const response = await apiClient.get<ProfileResponse[]>('/style/profiles', {
      params: { user_id: userId },
    })
    return response.data
  },

  /**
   * Create a style profile from reference exemplars. POST /style/profiles
   */
  createProfile: async (
    payload: CreateProfilePayload,
  ): Promise<ProfileResponse> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    const response = await apiClient.post<ProfileResponse>(
      '/style/profiles',
      payload,
    )
    return response.data
  },

  /**
   * Get a single style profile by ID. GET /style/profiles/{id}
   */
  getProfile: async (profileId: string): Promise<ProfileResponse> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    const response = await apiClient.get<ProfileResponse>(
      `/style/profiles/${profileId}`,
    )
    return response.data
  },

  /**
   * Update a style profile. PUT /style/profiles/{id}
   */
  updateProfile: async (
    profileId: string,
    payload: Partial<CreateProfilePayload>,
  ): Promise<ProfileResponse> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    const response = await apiClient.put<ProfileResponse>(
      `/style/profiles/${profileId}`,
      payload,
    )
    return response.data
  },

  /**
   * Delete a style profile. DELETE /style/profiles/{id}
   */
  deleteProfile: async (profileId: string): Promise<void> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    await apiClient.delete(`/style/profiles/${profileId}`)
  },

  /**
   * Re-calibrate a profile: replace exemplars and recompute the baseline
   * fingerprint. POST /style/profiles/{id}/calibrate
   */
  calibrateProfile: async (
    profileId: string,
    payload: CalibrateProfileRequest,
  ): Promise<ProfileResponse> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    const response = await apiClient.post<ProfileResponse>(
      `/style/profiles/${profileId}/calibrate`,
      payload,
    )
    return response.data
  },

  /**
   * Score a draft against a style profile. POST /style/score
   */
  scoreDraft: async (payload: ScoreDraftRequest): Promise<ScoreResponse> => {
    if (!styleScorerEnabled()) requireStyleScorer()
    const response = await apiClient.post<ScoreResponse>('/style/score', payload)
    return response.data
  },

  /**
   * List score runs for a profile. GET /style/runs?profile_id=
   */
  listScoreRuns: async (
    profileId?: string,
  ): Promise<RunResponse[]> => {
    if (!styleScorerEnabled()) return []
    const response = await apiClient.get<RunResponse[]>('/style/runs', {
      params: { ...(profileId ? { profile_id: profileId } : {}) },
    })
    return response.data
  },
}
