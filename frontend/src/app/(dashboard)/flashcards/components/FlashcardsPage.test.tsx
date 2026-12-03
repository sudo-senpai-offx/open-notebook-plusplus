import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import FlashcardsPage from '../page'
import { Flashcard } from '@/lib/api/flashcards'

const mockCard: Flashcard = {
  id: 'flashcard:1',
  source_id: null,
  notebook_id: 'nb-1',
  model: 'basic',
  front: 'What is Python?',
  back: 'A programming language',
  cloze_text: null,
  tags: ['generated', 'en'],
  guid: 'abc123',
  status: 'draft',
}

vi.mock('@/lib/hooks/use-notebooks', () => ({
  useNotebooks: () => ({
    data: [
      { id: 'nb-1', name: 'Notebook 1' },
      { id: 'nb-2', name: 'Notebook 2' },
    ],
    isLoading: false,
  }),
}))
vi.mock('@/lib/hooks/use-sources', () => ({
  useSources: () => ({
    data: [
      { id: 'src-1', title: 'Source 1' },
      { id: 'src-2', title: 'Source 2' },
    ],
    isLoading: false,
  }),
}))
vi.mock('@/lib/api/flashcards', () => ({
  flashcardsApi: {
    list: vi.fn(),
    approve: vi.fn(),
    update: vi.fn(),
    create: vi.fn(),
    reject: vi.fn(),
    tombstone: vi.fn(),
    suspend: vi.fn(),
    unsuspend: vi.fn(),
    generate: vi.fn(),
    getAnalytics: vi.fn(),
    export: vi.fn(),
  },
}))
vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => children,
}))

import { flashcardsApi } from '@/lib/api/flashcards'

function Wrapper({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  )
}

function waitForCards(container: HTMLElement) {
  return new Promise<void>((resolve) => {
    const check = () => {
      if (container.textContent.includes('What is Python?')) {
        resolve()
      } else {
        setTimeout(check, 50)
      }
    }
    check()
  })
}

describe('FlashcardsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(flashcardsApi.list).mockResolvedValue([mockCard])
  })

  it('renders without crashing', () => {
    const { container } = render(
      <Wrapper>
        <FlashcardsPage />
      </Wrapper>
    )
    expect(container).toBeInTheDocument()
  })

  it('renders the page header', () => {
    render(
      <Wrapper>
        <FlashcardsPage />
      </Wrapper>
    )
    expect(screen.getByText('flashcards.title')).toBeInTheDocument()
  })

  it('shows cards in browse view', async () => {
    const { container } = render(
      <Wrapper>
        <FlashcardsPage />
      </Wrapper>
    )
    await waitForCards(container)
    expect(container.textContent).toContain('What is Python?')
    expect(container.textContent).toContain('A programming language')
  })

  it('switches to generate view and shows controls', async () => {
    const { container } = render(
      <Wrapper>
        <FlashcardsPage />
      </Wrapper>
    )
    await waitForCards(container)
    // Click the generate tab trigger (Radix uses pointerdown/mousedown)
    fireEvent.mouseDown(screen.getByText('flashcards.generate'))
    // Generate tab content should now be visible
    expect(container.textContent).toContain('flashcards.artifactTier')
    expect(container.textContent).toContain('flashcards.notebookPicker')
    expect(container.textContent).toContain('flashcards.sourcePicker')
  })

  it('shows analytics when tab clicked', async () => {
    vi.mocked(flashcardsApi.getAnalytics).mockResolvedValue({
      due_breakdown: {
        due_today: 2,
        overdue: 1,
        new: 5,
        learning: 0,
        review: 3,
        relearning: 0,
      },
      forecast_30d: [2, 1, 0, 3, 0],
      true_retention_7d: 0.8,
      true_retention_30d: 0.75,
      avg_review_duration_ms_7d: 5000,
      avg_review_duration_ms_30d: 6000,
      leeches: [],
      collectors_fallacy_ratio: 1.5,
      cards_created_7d: 10,
      cards_reviewed_7d: 20,
      notebook_id: null,
      generated_at: '2026-01-01T00:00:00Z',
    })

    const { container } = render(
      <Wrapper>
        <FlashcardsPage />
      </Wrapper>
    )
    await waitForCards(container)
    // Click the analytics tab trigger (Radix uses pointerdown/mousedown)
    const tabs = screen.getAllByRole('tab')
    const analyticsTab = tabs.find((t) => t.textContent === 'flashcards.analyticsTab')
    expect(analyticsTab).toBeDefined()
    fireEvent.mouseDown(analyticsTab!)

    await waitFor(() =>
      expect(container.textContent).toContain('flashcards.dueToday')
    )
    expect(container.textContent).toContain('2')
    expect(container.textContent).toContain('flashcards.forecast30d')
    expect(container.textContent).toContain('flashcards.leeches')
  })
})
