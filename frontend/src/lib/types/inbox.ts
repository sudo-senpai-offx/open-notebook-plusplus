/**
 * Inbox domain types (Commit 13).
 *
 * Mirrors the /api/inbox router (Commit 12 backend) which decouples
 * email/RSS/bookmark capture from the social feed (/social).
 */

export type InboxChannel = 'email' | 'rss' | 'bookmark' | 'manual'

export type InboxStatus = 'unread' | 'triaged' | 'archived' | 'promoted'

export interface InboxItem {
  id: string
  channel: InboxChannel
  account_id?: string | null
  external_id: string
  title: string
  sender_or_feed?: string | null
  content: string
  url?: string | null
  status: InboxStatus
  promoted_source_id?: string | null
  received_at?: string | null
  fetched_at?: string | null
  created?: string | null
  updated?: string | null
  is_promoted: boolean
}

/** Shape returned by the /inbox/items endpoint. */
export interface InboxItemResponse extends InboxItem {}

export interface PromoteInboxRequest {
  notebook_id?: string
}

export interface PromoteInboxResponse {
  source_id: string
  item_id: string
  message: string
}

export interface SyncGmailRequest {
  account_id?: string
  limit?: number
}

export interface SyncRssRequest {
  feed_url: string
  account_id?: string
  limit?: number
}

export interface SyncResponse {
  channel: string
  fetched_count: number
  message: string
}

/** Human-readable label for an inbox channel. */
export function channelLabel(channel: InboxChannel): string {
  switch (channel) {
    case 'email':
      return 'Email'
    case 'rss':
      return 'RSS Feed'
    case 'bookmark':
      return 'Bookmark'
    case 'manual':
      return 'Manual'
  }
}

/** Human-readable label for an inbox triage status. */
export function statusLabel(status: InboxStatus): string {
  switch (status) {
    case 'unread':
      return 'Unread'
    case 'triaged':
      return 'Triaged'
    case 'archived':
      return 'Archived'
    case 'promoted':
      return 'Promoted'
  }
}

/** Icon key (lucide-react) for an inbox channel. */
export function channelIcon(channel: InboxChannel): string {
  switch (channel) {
    case 'email':
      return 'mail'
    case 'rss':
      return 'rss'
    case 'bookmark':
      return 'bookmark'
    case 'manual':
      return 'plus'
  }
}
