import apiClient from './client'
import { isFeatureEnabled } from '@/lib/features'
import { getApiUrl } from '@/lib/config'
import {
  PodcastEpisode,
  EpisodeProfile,
  SpeakerProfile,
  Language,
  PodcastGenerationRequest,
  PodcastGenerationResponse,
  PodcastSegment,
  SynthesizeScriptRequest,
  SynthesizeScriptResponse,
} from '@/lib/types/podcasts'

export type EpisodeProfileInput = Omit<EpisodeProfile, 'id'>
export type SpeakerProfileInput = Omit<SpeakerProfile, 'id'>

const PODCASTS_GATE_ERROR =
  'This feature requires PseudoMedusa integration and is disabled in this build.'

const requirePodcasts = (): never => {
  throw new Error(PODCASTS_GATE_ERROR)
}

const podcastsEnabled = (): boolean => isFeatureEnabled('podcasts')

export async function resolvePodcastAssetUrl(path?: string | null): Promise<string | undefined> {
  if (!path) {
    return undefined
  }

  if (/^https?:\/\//i.test(path)) {
    return path
  }

  const base = await getApiUrl()

  if (path.startsWith('/')) {
    return `${base}${path}`
  }

  return `${base}/${path}`
}

export const podcastsApi = {
  listEpisodes: async () => {
    if (!podcastsEnabled()) return []
    const response = await apiClient.get<PodcastEpisode[]>('/podcasts/episodes')
    return response.data
  },

  deleteEpisode: async (episodeId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    await apiClient.delete(`/podcasts/episodes/${episodeId}`)
  },

  retryEpisode: async (episodeId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<{ job_id: string; message: string }>(
      `/podcasts/episodes/${episodeId}/retry`
    )
    return response.data
  },

  listEpisodeProfiles: async () => {
    if (!podcastsEnabled()) return []
    const response = await apiClient.get<EpisodeProfile[]>('/episode-profiles')
    return response.data
  },

  createEpisodeProfile: async (payload: EpisodeProfileInput) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<EpisodeProfile>(
      '/episode-profiles',
      payload
    )
    return response.data
  },

  updateEpisodeProfile: async (profileId: string, payload: EpisodeProfileInput) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.put<EpisodeProfile>(
      `/episode-profiles/${profileId}`,
      payload
    )
    return response.data
  },

  deleteEpisodeProfile: async (profileId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    await apiClient.delete(`/episode-profiles/${profileId}`)
  },

  duplicateEpisodeProfile: async (profileId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<EpisodeProfile>(
      `/episode-profiles/${profileId}/duplicate`
    )
    return response.data
  },

  listSpeakerProfiles: async () => {
    if (!podcastsEnabled()) return []
    const response = await apiClient.get<SpeakerProfile[]>('/speaker-profiles')
    return response.data
  },

  createSpeakerProfile: async (payload: SpeakerProfileInput) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<SpeakerProfile>(
      '/speaker-profiles',
      payload
    )
    return response.data
  },

  updateSpeakerProfile: async (profileId: string, payload: SpeakerProfileInput) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.put<SpeakerProfile>(
      `/speaker-profiles/${profileId}`,
      payload
    )
    return response.data
  },

  deleteSpeakerProfile: async (profileId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    await apiClient.delete(`/speaker-profiles/${profileId}`)
  },

  duplicateSpeakerProfile: async (profileId: string) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<SpeakerProfile>(
      `/speaker-profiles/${profileId}/duplicate`
    )
    return response.data
  },

  generatePodcast: async (payload: PodcastGenerationRequest) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<PodcastGenerationResponse>(
      '/podcasts/generate',
      payload
    )
    return response.data
  },

  listLanguages: async () => {
    if (!podcastsEnabled()) return []
    const response = await apiClient.get<Language[]>('/languages')
    return response.data
  },

  listSegments: async (episodeId: string) => {
    if (!podcastsEnabled()) return []
    const response = await apiClient.get<PodcastSegment[]>(
      `/podcasts/episodes/${episodeId}/segments`
    )
    return response.data
  },

  synthesizeFromScript: async (
    episodeId: string,
    payload: SynthesizeScriptRequest
  ) => {
    if (!podcastsEnabled()) requirePodcasts()
    const response = await apiClient.post<SynthesizeScriptResponse>(
      `/podcasts/episodes/${episodeId}/synthesize`,
      payload
    )
    return response.data
  },
}
