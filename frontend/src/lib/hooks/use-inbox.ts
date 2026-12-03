import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { inboxApi } from '@/lib/api/inbox'
import { useToast } from '@/lib/hooks/use-toast'
import { useTranslation } from '@/lib/hooks/use-translation'
import { getApiErrorMessage } from '@/lib/utils/error-handler'
import { InboxItemResponse, InboxStatus } from '@/lib/types/inbox'

export const INBOX_QUERY_KEYS = {
  items: (params?: {
    channel?: string
    status?: string
    limit?: number
    offset?: number
  }) => ['inbox', 'items', params] as const,
  item: (id: string) => ['inbox', 'items', id] as const,
}

/** Query: list inbox items, optionally filtered by channel/status. */
export function useInboxItems(params?: {
  channel?: string
  status?: string
  limit?: number
  offset?: number
}) {
  return useQuery({
    queryKey: INBOX_QUERY_KEYS.items(params),
    queryFn: () => inboxApi.listInboxItems(params),
  })
}

/** Mutation: transition the triage status of an inbox item. */
export function useUpdateInboxStatus() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: ({ id, status }: { id: string; status: InboxStatus }) =>
      inboxApi.updateInboxStatus(id, status),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: INBOX_QUERY_KEYS.items() })
      queryClient.invalidateQueries({
        queryKey: INBOX_QUERY_KEYS.item(data.id),
      })
      toast({
        title: t('inbox.statusUpdated'),
        description: t('inbox.statusUpdatedDesc', {
          status: t(`inbox.status.${data.status}`),
        }),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('inbox.statusUpdateFailed'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: promote an inbox item to a Source in a notebook. */
export function usePromoteInboxItem() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: ({ id, notebookId }: { id: string; notebookId?: string }) =>
      inboxApi.promoteInboxItem(id, notebookId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: INBOX_QUERY_KEYS.items() })
      toast({
        title: t('inbox.promoted'),
        description: t('inbox.promotedDesc', { sourceId: data.source_id }),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('inbox.promoteFailed'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: sync a connected Gmail account into inbox_item. */
export function useSyncGmail() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (accountId?: string) => inboxApi.syncGmail(accountId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: INBOX_QUERY_KEYS.items() })
      toast({
        title: t('inbox.gmailSynced'),
        description: t('inbox.gmailSyncedDesc', { count: data.fetched_count }),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('inbox.gmailSyncFailed'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}

/** Mutation: fetch an RSS/Atom feed and upsert entries into inbox_item. */
export function useSyncRssFeed() {
  const queryClient = useQueryClient()
  const { toast } = useToast()
  const { t } = useTranslation()

  return useMutation({
    mutationFn: (feedUrl: string) => inboxApi.syncRssFeed(feedUrl),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: INBOX_QUERY_KEYS.items() })
      toast({
        title: t('inbox.rssSynced'),
        description: t('inbox.rssSyncedDesc', { count: data.fetched_count }),
      })
    },
    onError: (error: unknown) => {
      toast({
        title: t('inbox.rssSyncFailed'),
        description: getApiErrorMessage(error, (key) => t(key)),
        variant: 'destructive',
      })
    },
  })
}
