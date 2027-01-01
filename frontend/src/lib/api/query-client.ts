import { QueryClient } from '@tanstack/react-query'
import { isNotFoundError } from '@/lib/utils/error-handler'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000, // 5 minutes
      gcTime: 10 * 60 * 1000, // 10 minutes
      // Retry transient failures, but never retry 404s: the item was
      // deleted (or never existed) and retrying cannot change that.
      retry: (failureCount, error) => !isNotFoundError(error) && failureCount < 2,
      refetchOnWindowFocus: false,
    },
    mutations: {
      retry: 1,
    },
  },
})

export const QUERY_KEYS = {
  notebooks: ['notebooks'] as const,
  notebook: (id: string) => ['notebooks', id] as const,
  notes: (notebookId?: string) => ['notes', notebookId] as const,
  note: (id: string) => ['notes', id] as const,
  sources: (notebookId?: string) => ['sources', notebookId] as const,
  sourcesInfinite: (notebookId: string) => ['sources', 'infinite', notebookId] as const,
  source: (id: string) => ['sources', id] as const,
  settings: ['settings'] as const,
  sourceChatSessions: (sourceId: string) => ['source-chat', sourceId, 'sessions'] as const,
  sourceChatSession: (sourceId: string, sessionId: string) => ['source-chat', sourceId, 'sessions', sessionId] as const,
  notebookChatSessions: (notebookId: string) => ['notebook-chat', notebookId, 'sessions'] as const,
  notebookChatSession: (sessionId: string) => ['notebook-chat', 'sessions', sessionId] as const,
  sites: ['sites'] as const,
  site: (id: string) => ['sites', id] as const,
  siteSources: (id: string) => ['sites', id, 'sources'] as const,
  podcastEpisodes: ['podcasts', 'episodes'] as const,
  podcastEpisode: (episodeId: string) => ['podcasts', 'episodes', episodeId] as const,
  podcastSegments: (episodeId: string) => [
    'podcasts',
    'episodes',
    episodeId,
    'segments',
  ] as const,
  episodeProfiles: ['podcasts', 'episode-profiles'] as const,
  speakerProfiles: ['podcasts', 'speaker-profiles'] as const,
  languages: ['languages'] as const,
  inboxItems: (params?: {
    channel?: string
    status?: string
    limit?: number
    offset?: number
  }) => ['inbox', 'items', params] as const,
  inboxItem: (id: string) => ['inbox', 'items', id] as const,
  storytellingSessions: (notebookId?: string) => [
    'storytelling',
    'sessions',
    notebookId,
  ] as const,
  storytellingSession: (id: string) => [
    'storytelling',
    'sessions',
    id,
  ] as const,
  storytellingTree: (id: string) => [
    'storytelling',
    'sessions',
    id,
    'tree',
  ] as const,
  styleProfiles: (userId?: string) => ['style', 'profiles', userId] as const,
  styleProfile: (id: string) => ['style', 'profiles', id] as const,
  styleScoreRuns: (profileId?: string) => ['style', 'runs', profileId] as const,
  assessments: () => ['assessments'] as const,
  assessment: (id: string) => ['assessments', id] as const,
  assessmentQuestions: (assessmentId: string) => [
    'assessments',
    assessmentId,
    'questions',
  ] as const,
  trainingRuns: ['training', 'runs'] as const,
  trainingFormats: ['training', 'formats'] as const,
}
