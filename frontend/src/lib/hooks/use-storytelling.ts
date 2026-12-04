import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { storytellingApi } from '@/lib/api/storytelling'
import { useToast } from '@/lib/hooks/use-toast'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorMessage } from '@/lib/utils/error-handler'
import {
  StorySession,
  StoryBeat,
  StoryTreeResponse,
  StoryTone,
} from '@/lib/types/storytelling'

export const STORYTELLING_QUERY_KEYS = {
  sessions: (notebookId?: string) => [
    'storytelling',
    'sessions',
    notebookId,
  ] as const,
  session: (id: string) => ['storytelling', 'sessions', id] as const,
  tree: (id: string) => ['storytelling', 'sessions', id, 'tree'] as const,
}

/** Query: list regulated storytelling sessions, optionally filtered by notebook. */
export function useStorytellingSessions(notebookId?: string) {
  return useQuery({
    queryKey: STORYTELLING_QUERY_KEYS.sessions(notebookId),
    queryFn: () => storytellingApi.listSessions(notebookId),
  })
}

/** Query: get a single regulated storytelling session by ID. */
export function useStorytellingSession(sessionId: string) {
  return useQuery({
    queryKey: STORYTELLING_QUERY_KEYS.session(sessionId),
    queryFn: () => storytellingApi.getSession(sessionId),
    enabled: !!sessionId,
  })
}

/** Query: get the full beat tree for a session (for graph rendering). */
export function useStorytellingTree(sessionId: string) {
  return useQuery({
    queryKey: STORYTELLING_QUERY_KEYS.tree(sessionId),
    queryFn: () => storytellingApi.getSessionTree(sessionId),
    enabled: !!sessionId,
  })
}

/** Mutation: initialize a regulated storytelling session. */
export function useCreateSession() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (payload: {
      notebook_id: string
      title: string
      premise: string
      tone?: StoryTone
    }) => storytellingApi.createSession(payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.sessions(data.session.notebook_id),
      })
      toast({
        title: t('storytelling.sessionCreated'),
        description: t('storytelling.failedToCreateSession'), // reuse as generic success desc fallback
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('storytelling.failedToCreateSession'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: advance the beat along the spine (or force reconverge). */
export function useAdvanceBeat() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (sessionId: string) => storytellingApi.advanceBeat(sessionId),
    onSuccess: (data, sessionId) => {
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(sessionId),
      })
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(sessionId),
      })
      toast({
        title: t('storytelling.advanceBeat'),
        description: t('storytelling.sessionCreated'),
      })
    },
    onError: (error: unknown, sessionId) => {
      toast({
        title: t('storytelling.failedToAdvance'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: branch off-spine into a divert beat. */
export function useDivertBeat() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: ({
      sessionId,
      payload,
    }: {
      sessionId: string
      payload: { custom_prompt?: string; choice_id?: string }
    }) => storytellingApi.divertBeat(sessionId, payload),
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(variables.sessionId),
      })
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(variables.sessionId),
      })
      toast({
        title: t('storytelling.beatTypeDivert'),
        description: t('storytelling.sessionCreated'),
      })
    },
    onError: (error: unknown, variables) => {
      toast({
        title: t('storytelling.failedToDivert'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: jump to a specific canon anchor. */
export function useJumpToAnchor() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: ({
      sessionId,
      targetAnchorId,
    }: {
      sessionId: string
      targetAnchorId: string
    }) => storytellingApi.jumpToAnchor(sessionId, { target_anchor_id: targetAnchorId }),
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.session(variables.sessionId),
      })
      queryClient.invalidateQueries({
        queryKey: STORYTELLING_QUERY_KEYS.tree(variables.sessionId),
      })
      toast({
        title: t('storytelling.beatTypeJump'),
        description: t('storytelling.sessionCreated'),
      })
    },
    onError: (error: unknown, variables) => {
      toast({
        title: t('storytelling.failedToJump'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}
