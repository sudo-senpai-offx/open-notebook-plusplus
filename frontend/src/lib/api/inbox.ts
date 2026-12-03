import apiClient from './client'
import {
  InboxItemResponse,
  InboxStatus,
  PromoteInboxResponse,
  SyncGmailRequest,
  SyncResponse,
} from '@/lib/types/inbox'

export const inboxApi = {
  /**
   * List inbox items, optionally filtered by channel and status.
   * GET /inbox/items
   */
  listInboxItems: async (params?: {
    channel?: string
    status?: string
    limit?: number
    offset?: number
  }) => {
    const response = await apiClient.get<InboxItemResponse[]>('/inbox/items', {
      params,
    })
    return response.data
  },

  /**
   * Transition the triage status of an inbox item.
   * POST /inbox/items/{id}/status
   */
  updateInboxStatus: async (id: string, status: InboxStatus) => {
    const response = await apiClient.post<InboxItemResponse>(
      `/inbox/items/${id}/status`,
      { status }
    )
    return response.data
  },

  /**
   * Promote an inbox item to an ON++ Source in the given notebook.
   * POST /inbox/items/{id}/promote
   */
  promoteInboxItem: async (id: string, notebookId?: string) => {
    const response = await apiClient.post<PromoteInboxResponse>(
      `/inbox/items/${id}/promote`,
      null,
      {
        params: {
          ...(notebookId ? { notebook_id: notebookId } : {}),
        },
      }
    )
    return response.data
  },

  /**
   * Sync a connected Gmail account into inbox_item.
   * POST /inbox/sync/gmail
   */
  syncGmail: async (accountId?: string) => {
    const payload: SyncGmailRequest = {
      ...(accountId ? { account_id: accountId } : {}),
      limit: 50,
    }
    const response = await apiClient.post<SyncResponse>('/inbox/sync/gmail', payload)
    return response.data
  },

  /**
   * Fetch an RSS/Atom feed and upsert entries into inbox_item.
   * POST /inbox/sync/rss
   */
  syncRssFeed: async (feedUrl: string, _feedName?: string) => {
    const response = await apiClient.post<SyncResponse>('/inbox/sync/rss', {
      feed_url: feedUrl,
      limit: 50,
    })
    return response.data
  },
}
