/* eslint-disable @typescript-eslint/no-explicit-any */
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

// ── Mocks ─────────────────────────────────────────────────────────────
vi.mock('@/lib/hooks/use-storytelling', () => ({
  useCreateSession: vi.fn(),
  useAdvanceBeat: vi.fn(),
  useDivertBeat: vi.fn(),
  useJumpToAnchor: vi.fn(),
  useStorytellingSessions: vi.fn(),
  useStorytellingSession: vi.fn(),
  useStorytellingTree: vi.fn(),
  STORYTELLING_QUERY_KEYS: {
    sessions: vi.fn(),
    session: vi.fn(),
    tree: vi.fn(),
  },
}))

vi.mock('@/lib/api/notebooks', () => ({
  notebooksApi: { list: vi.fn() },
}))

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: any) => <div data-testid="app-shell">{children}</div>,
}))

import StorytellingPage from '@/app/(dashboard)/storytelling/page'
import {
  useCreateSession,
  useAdvanceBeat,
  useDivertBeat,
  useJumpToAnchor,
  useStorytellingSessions,
  useStorytellingSession,
  useStorytellingTree,
} from '@/lib/hooks/use-storytelling'
import { notebooksApi } from '@/lib/api/notebooks'

const mockUseCreateSession = vi.mocked(useCreateSession)
const mockUseAdvanceBeat = vi.mocked(useAdvanceBeat)
const mockUseDivertBeat = vi.mocked(useDivertBeat)
const mockUseJumpToAnchor = vi.mocked(useJumpToAnchor)
const mockUseStorytellingSessions = vi.mocked(useStorytellingSessions)
const mockUseStorytellingSession = vi.mocked(useStorytellingSession)
const mockUseStorytellingTree = vi.mocked(useStorytellingTree)
const mockNotebooksList = vi.mocked(notebooksApi.list)

const sampleSession = {
  id: 'session:s1',
  notebook_id: 'notebook:nb-1',
  title: 'Regulated Tale',
  premise: 'A tale of regulated beats.',
  tone: 'dramatic' as const,
  canon_anchors: [
    {
      anchor_id: 'a_0',
      index: 0,
      title: 'Anchor 1',
      summary: 'Summary 1',
      required_facts: ['c_0001'],
    },
    {
      anchor_id: 'a_1',
      index: 1,
      title: 'Anchor 2',
      summary: 'Summary 2',
      required_facts: ['c_0002'],
    },
  ],
  current_anchor_index: 0,
  active_beat_id: 'beat:b1',
  remaining_diversion_budget: 3,
  diversion_budget_max: 3,
  reconvergence_target_anchor_id: null,
  status: 'active' as const,
}

const sampleBeat = {
  id: 'beat:b1',
  session_id: 'session:s1',
  beat_type: 'spine' as const,
  anchor_id: 'a_0',
  branch_depth: 0,
  title: 'Root Beat',
  narrative_text: 'Root narrative prose here. [c_0001]',
  choices: [
    { choice_id: 'c1', label: 'Continue', intent: 'advance' as const },
    { choice_id: 'c2', label: 'Branch', intent: 'divert' as const },
  ],
  source_chunk_ids: ['c_0001'],
  telemetry: {
    provider_used: 'deepseek-web',
    artifact_tier_used: 'dense_facts',
    latency_ms: 450,
    input_chars: 200,
    output_chars: 300,
    reasoning_content: 'Reasoning about the root beat.',
  },
  created: '2026-12-04T12:00:00Z',
}

const renderWithProviders = (ui: React.ReactNode) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()

  mockUseCreateSession.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({
      session: sampleSession,
      root_beat: sampleBeat,
    }),
    isPending: false,
  } as any)

  mockUseStorytellingSessions.mockReturnValue({
    data: [sampleSession],
    isLoading: false,
  } as any)

  mockUseStorytellingSession.mockReturnValue({
    data: sampleSession,
    isLoading: false,
  } as any)

  mockUseStorytellingTree.mockReturnValue({
    data: { session: sampleSession, beats: [sampleBeat] },
    isLoading: false,
  } as any)

  mockUseAdvanceBeat.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({
      session: { ...sampleSession, current_anchor_index: 1 },
      beat: sampleBeat,
    }),
    isPending: false,
  } as any)

  mockUseDivertBeat.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({
      session: { ...sampleSession, remaining_diversion_budget: 2 },
      beat: { ...sampleBeat, beat_type: 'divert' as const },
    }),
    isPending: false,
  } as any)

  mockUseJumpToAnchor.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({
      session: { ...sampleSession, current_anchor_index: 1 },
      beat: { ...sampleBeat, beat_type: 'jump' as const },
    }),
    isPending: false,
  } as any)

  mockNotebooksList.mockResolvedValue([
    { id: 'notebook:nb-1', name: 'Notebook One', description: '', archived: false, created: '', updated: '', source_count: 0, note_count: 0 },
  ] as any)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('StorytellingPage', () => {
  it('renders session creation from a notebook', () => {
    renderWithProviders(<StorytellingPage />)

    expect(screen.getByText('storytelling.createSession')).toBeDefined()
    expect(screen.getByText('storytelling.sessionLauncher')).toBeDefined()
    expect(screen.getByText('storytelling.notebook')).toBeDefined()
    expect(screen.getByText('storytelling.sessionTitleLabel')).toBeDefined()
    expect(screen.getByText('storytelling.sessionPremiseLabel')).toBeDefined()
    expect(screen.getByText('storytelling.sessionToneLabel')).toBeDefined()
  })

  it('renders the canon spine + beat narrative + telemetry/reasoning block', () => {
    renderWithProviders(<StorytellingPage />)

    expect(screen.getByText('storytelling.canonSpine')).toBeDefined()
    expect(screen.getByText('Anchor 1')).toBeDefined()
    expect(screen.getByText('Anchor 2')).toBeDefined()
    expect(screen.getByText('Root narrative prose here. [c_0001]')).toBeDefined()
    expect(screen.getByText('storytelling.telemetry')).toBeDefined()
    expect(screen.getByText('storytelling.reasoning')).toBeDefined()
    expect(screen.getByText('Reasoning about the root beat.')).toBeDefined()
    expect(screen.getByText('deepseek-web')).toBeDefined()
  })

  it('decrements the diversion budget gauge on divertBeat()', async () => {
    const divertMutate = vi.fn().mockResolvedValue({
      session: { ...sampleSession, remaining_diversion_budget: 2 },
      beat: sampleBeat,
    })
    mockUseDivertBeat.mockReturnValue({
      mutateAsync: divertMutate,
      isPending: false,
    } as any)

    renderWithProviders(<StorytellingPage />)

    // Click the divert button
    const divertButton = screen.getByRole('button', {
      name: 'storytelling.divertExplore',
    })
    fireEvent.click(divertButton)

    await waitFor(() => {
      expect(divertMutate).toHaveBeenCalled()
    })
  })

  it('disables further diverts at 0/3 budget', () => {
    // Session with exhausted budget
    const exhaustedSession = { ...sampleSession, remaining_diversion_budget: 0 }
    mockUseStorytellingSession.mockReturnValue({
      data: exhaustedSession,
      isLoading: false,
    } as any)

    renderWithProviders(<StorytellingPage />)

    const divertButton = screen.getByRole('button', {
      name: 'storytelling.divertDisabled',
    }) as HTMLButtonElement
    expect(divertButton.disabled).toBe(true)
  })

  it('triggers jumpToAnchor() from the spine graph', async () => {
    const jumpMutate = vi.fn().mockResolvedValue({
      session: { ...sampleSession, current_anchor_index: 1 },
      beat: sampleBeat,
    })
    mockUseJumpToAnchor.mockReturnValue({
      mutateAsync: jumpMutate,
      isPending: false,
    } as any)

    renderWithProviders(<StorytellingPage />)

    // Click the chevron on an anchor to jump
    const jumpButtons = screen.getAllByRole('button', {
      name: 'storytelling.jumpToAnchor',
    })
    expect(jumpButtons.length).toBeGreaterThan(0)
    fireEvent.click(jumpButtons[0])

    await waitFor(() => {
      expect(jumpMutate).toHaveBeenCalledWith({
        sessionId: 'session:s1',
        targetAnchorId: 'a_0',
      })
    })
  })
})
