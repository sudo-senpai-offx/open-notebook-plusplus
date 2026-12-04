import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { styleApi, type CreateProfilePayload } from '@/lib/api/style'
import { useToast } from '@/lib/hooks/use-toast'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorMessage } from '@/lib/utils/error-handler'

export const STYLE_QUERY_KEYS = {
  profiles: (userId?: string) => ['style', 'profiles', userId] as const,
  profile: (id: string) => ['style', 'profiles', id] as const,
  scoreRuns: (profileId?: string) => ['style', 'runs', profileId] as const,
}

/** Query: list a user's style profiles. */
export function useStyleProfiles(userId?: string) {
  return useQuery({
    queryKey: STYLE_QUERY_KEYS.profiles(userId),
    queryFn: () => styleApi.listProfiles(userId!),
    enabled: !!userId,
  })
}

/** Query: get a single style profile by ID. */
export function useStyleProfile(profileId: string) {
  return useQuery({
    queryKey: STYLE_QUERY_KEYS.profile(profileId),
    queryFn: () => styleApi.getProfile(profileId),
    enabled: !!profileId,
  })
}

/** Query: list score runs for a profile. */
export function useScoreRuns(profileId?: string) {
  return useQuery({
    queryKey: STYLE_QUERY_KEYS.scoreRuns(profileId),
    queryFn: () => styleApi.listScoreRuns(profileId),
    enabled: !!profileId,
  })
}

/** Mutation: create a style profile. */
export function useCreateProfile() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (payload: CreateProfilePayload) =>
      styleApi.createProfile(payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(data.user_id),
      })
      toast({
        title: t('styleScorer.profileCreated'),
        description: t('styleScorer.profileCreatedDesc'),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('styleScorer.failedToCreateProfile'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: re-calibrate a profile with new exemplars. */
export function useCalibrateProfile() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: ({
      profileId,
      payload,
    }: {
      profileId: string
      payload: { exemplar_texts: string[]; rubric_dimensions?: string[] }
    }) => styleApi.calibrateProfile(profileId, payload),
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profile(variables.profileId),
      })
      queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(data.user_id),
      })
      toast({
        title: t('styleScorer.profileCalibrated'),
        description: t('styleScorer.profileCalibratedDesc'),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('styleScorer.failedToCalibrate'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: score a draft against a style profile. */
export function useScoreDraft() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (payload: {
      profile_id: string
      draft_text: string
    }) => styleApi.scoreDraft(payload),
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.scoreRuns(variables.profile_id),
      })
      toast({
        title: t('styleScorer.draftScored'),
        description: `${Math.round(data.overall_score)}/100`,
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('styleScorer.failedToScore'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: delete a style profile. */
export function useDeleteProfile() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (profileId: string) => styleApi.deleteProfile(profileId),
    onSuccess: (_, profileId) => {
      queryClient.invalidateQueries({
        queryKey: STYLE_QUERY_KEYS.profiles(),
      })
      queryClient.removeQueries({
        queryKey: STYLE_QUERY_KEYS.profile(profileId),
      })
      queryClient.removeQueries({
        queryKey: STYLE_QUERY_KEYS.scoreRuns(profileId),
      })
      toast({
        title: t('styleScorer.profileDeleted'),
        description: t('styleScorer.profileDeletedDesc'),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('styleScorer.failedToDeleteProfile'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}
