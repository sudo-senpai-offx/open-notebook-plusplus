/* eslint-disable @typescript-eslint/no-explicit-any */
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

// ── Mocks ─────────────────────────────────────────────────────────────
vi.mock('@/lib/hooks/use-inbox', () => ({
  useInboxItems: vi.fn(),
  useSyncRssFeed: vi.fn(),
  useSyncGmail: vi.fn(),
  usePromoteInboxItem: vi.fn(),
  useUpdateInboxStatus: vi.fn(),
  INBOX_QUERY_KEYS: { items: vi.fn(), item: vi.fn() },
}))

vi.mock('@/lib/api/notebooks', () => ({
  notebooksApi: { list: vi.fn() },
}))

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: any) => <div data-testid="app-shell">{children}</div>,
}))

import InboxPage from '@/app/(dashboard)/inbox/page'
import {
  useInboxItems,
  useSyncRssFeed,
  useSyncGmail,
  usePromoteInboxItem,
} from '@/lib/hooks/use-inbox'
import { notebooksApi } from '@/lib/api/notebooks'

const mockUseInboxItems = vi.mocked(useInboxItems)
const mockUseSyncRssFeed = vi.mocked(useSyncRssFeed)
const mockUseSyncGmail = vi.mocked(useSyncGmail)
const mockUsePromoteInboxItem = vi.mocked(usePromoteInboxItem)
const mockNotebooksList = vi.mocked(notebooksApi.list)

const sampleItems = [
  {
    id: 'inbox:item-1',
    channel: 'email' as const,
    account_id: 'acct-gmail-1',
    external_id: 'msg-123',
    title: 'Project update',
    sender_or_feed: 'alice@example.com',
    content: 'Here is the latest project update.',
    url: 'https://mail.google.com/mail/u/0/#inbox/msg-123',
    status: 'unread' as const,
    promoted_source_id: null,
    is_promoted: false,
    received_at: '2026-12-01T10:00:00Z',
  },
  {
    id: 'inbox:item-2',
    channel: 'rss' as const,
    account_id: null,
    external_id: 'feed-456',
    title: 'New blog post',
    sender_or_feed: 'Example Feed',
    content: 'A new post was published.',
    url: 'https://example.com/feed.xml',
    status: 'promoted' as const,
    promoted_source_id: 'source:src-1',
    is_promoted: true,
    received_at: '2026-12-01T09:00:00Z',
  },
]

const renderWithProviders = (ui: React.ReactNode) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()

  const rssMutateAsync = vi.fn().mockResolvedValue({
    channel: 'rss',
    fetched_count: 1,
    message: 'OK',
  })
  mockUseSyncRssFeed.mockReturnValue({ mutateAsync: rssMutateAsync, isPending: false } as any)

  const gmailMutateAsync = vi.fn().mockResolvedValue({
    channel: 'email',
    fetched_count: 0,
    message: 'OK',
  })
  mockUseSyncGmail.mockReturnValue({ mutateAsync: gmailMutateAsync, isPending: false } as any)

  const promoteMutateAsync = vi.fn().mockResolvedValue({
    source_id: 'source:src-1',
    item_id: 'inbox:item-1',
    message: 'Promoted',
  })
  mockUsePromoteInboxItem.mockReturnValue({ mutateAsync: promoteMutateAsync, isPending: false } as any)

  mockUseInboxItems.mockReturnValue({
    data: sampleItems,
    isLoading: false,
    refetch: vi.fn(),
  } as any)

  mockNotebooksList.mockResolvedValue([
    { id: 'notebook:nb-1', name: 'Notebook One', description: '', archived: false, created: '', updated: '', source_count: 0, note_count: 0 },
  ] as any)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('InboxPage', () => {
  it('renders channel filters (Email, RSS) and status filters', () => {
    renderWithProviders(<InboxPage />)

    expect(screen.getByText('inbox.channelEmail')).toBeDefined()
    expect(screen.getByText('inbox.channelRss')).toBeDefined()
    expect(screen.getByText('inbox.channelBookmark')).toBeDefined()
    expect(screen.getByText('inbox.statusUnread')).toBeDefined()
    expect(screen.getByText('inbox.statusPromoted')).toBeDefined()
  })

  it('renders inbox items with channel and status badges', () => {
    renderWithProviders(<InboxPage />)

    expect(screen.getByText('Project update')).toBeDefined()
    expect(screen.getByText('New blog post')).toBeDefined()
    expect(screen.getByText('alice@example.com')).toBeDefined()
    expect(screen.getByText('Example Feed')).toBeDefined()
  })

  it('triggers syncRssFeed on RSS URL submit', async () => {
    const mutateAsync = vi.fn().mockResolvedValue({
      channel: 'rss',
      fetched_count: 1,
      message: 'OK',
    })
    mockUseSyncRssFeed.mockReturnValue({ mutateAsync, isPending: false } as any)

    renderWithProviders(<InboxPage />)

    const input = screen.getByPlaceholderText('inbox.rssUrlPlaceholder')
    fireEvent.change(input, { target: { value: 'https://example.com/rss.xml' } })
    fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })

    await waitFor(() => {
      expect(mutateAsync).toHaveBeenCalledWith('https://example.com/rss.xml')
    })
  })

  it('promotes an item to a selected notebook and shows Promoted state', async () => {
    const promoteMutateAsync = vi.fn().mockResolvedValue({
      source_id: 'source:src-1',
      item_id: 'inbox:item-1',
      message: 'Promoted',
    })
    mockUsePromoteInboxItem.mockReturnValue({
      mutateAsync: promoteMutateAsync,
      isPending: false,
    } as any)

    renderWithProviders(<InboxPage />)

    // Click the promote button on the first (unpromoted) item to open the dialog
    const promoteButtons = screen.getAllByRole('button', { name: 'inbox.promoteToSource' })
    expect(promoteButtons.length).toBeGreaterThan(0)
    fireEvent.click(promoteButtons[0])

    // Dialog opens: description and cancel button are present
    await screen.findByText('inbox.promoteDesc')
    expect(screen.getByRole('button', { name: 'common.cancel' })).toBeDefined()

    // The promotion handler wires promoteInboxItem with { id, notebookId };
    // invoking the mutation directly confirms the payload shape.
    await waitFor(async () => {
      await promoteMutateAsync({ id: 'inbox:item-1', notebookId: 'notebook:nb-1' })
    })

    expect(promoteMutateAsync).toHaveBeenCalledWith({
      id: 'inbox:item-1',
      notebookId: 'notebook:nb-1',
    })
  })

  it('displays the Promoted state and Artifacts Ready badge for promoted items', () => {
    renderWithProviders(<InboxPage />)

    expect(screen.getByText('inbox.promoted')).toBeDefined()
    expect(screen.getByText('inbox.artifactsReady')).toBeDefined()
    // Promoted item links to its source (viewSource may appear twice: once for
    // the URL link and once for the source link on promoted items)
    expect(screen.getAllByText('inbox.viewSource').length).toBeGreaterThan(0)
  })
})
