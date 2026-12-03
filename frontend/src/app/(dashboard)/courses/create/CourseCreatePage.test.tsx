import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import CreateCoursePage from './page'

vi.mock('@/lib/hooks/use-translation', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: any) => {
      const map: Record<string, string> = {
        'courses.checkpoint': `Checkpoint ${opts?.step ?? 0}/${opts?.total ?? 0}`,
        'courses.approveCheckpoint': `Approve ${opts?.checkpoint ?? ''}`,
        'courses.selectNotebook': 'Select Notebook',
        'courses.topicPlaceholder': 'Topic Placeholder',
        'courses.audiencePlaceholder': 'Audience Placeholder',
        'courses.priorKnowledgePlaceholder': 'Prior Knowledge Placeholder',
        'courses.selectPreset': 'Select Preset',
        'courses.durationPlaceholder': 'Duration Placeholder',
        'courses.createDraft': 'Create Draft',
        'courses.generate': 'Generate {stage}',
        'courses.regenerate': 'Regenerate {stage}',
        'courses.generating': 'Generating…',
        'courses.advance': 'Advance',
        'courses.back': 'Back',
        'courses.publishCourse': 'Publish Course',
        'courses.publishing': 'Publishing…',
        'courses.alignmentPassed': 'Alignment audit passed',
        'courses.alignmentFailed': 'Alignment audit has defects',
      }
      let val = map[key] ?? key
      if (opts) {
        Object.entries(opts).forEach(([k, v]) => {
          val = val.replace(new RegExp(`{${k}}`, 'g'), String(v))
        })
      }
      return val
    },
  }),
}))

vi.mock('@/lib/hooks/use-notebooks', () => ({
  useNotebooks: () => ({
    data: [{ id: 'nb-1', name: 'Notebook 1' }],
    isLoading: false,
  }),
}))

// Mock Select component to work in jsdom (Radix Select dropdowns don't open reliably)
vi.mock('@/components/ui/select', () => {
  const { useState } = require('react')
  const Select = ({ children, onValueChange, value }: any) => {
    const [open, setOpen] = useState(false)
    return (
      <div data-testid="select-mock">
        <div
          data-testid="select-trigger"
          onClick={() => {
            setOpen(!open)
            if (!open && onValueChange) onValueChange('nb-1')
          }}
        >
          <span data-testid="select-value">{value || 'Select Notebook'}</span>
          {open && <div data-testid="select-content">{children}</div>}
        </div>
      </div>
    )
  }
  const SelectTrigger = ({ children }: any) => <div>{children}</div>
  const SelectContent = ({ children }: any) => <div>{children}</div>
  const SelectItem = ({ children }: any) => <button>{children}</button>
  const SelectValue = ({ placeholder }: any) => <span>{placeholder}</span>
  return { Select, SelectTrigger, SelectContent, SelectItem, SelectValue }
})

vi.mock('@/lib/api/course', () => ({
  courseApi: {
    createDraft: vi.fn(),
    advanceDraft: vi.fn(),
    generateStage: vi.fn(),
    approveDraft: vi.fn(),
    abandonDraft: vi.fn(),
    list: vi.fn(),
    get: vi.fn(),
  },
}))

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => children,
}))

import { courseApi } from '@/lib/api/course'

function Wrapper({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  )
}

async function createDraftAndGoToObjectives() {
  // Click notebook select trigger (mock auto-selects nb-1)
  fireEvent.click(screen.getAllByTestId('select-trigger')[0])

  // Fill topic
  fireEvent.change(screen.getByPlaceholderText('Topic Placeholder'), {
    target: { value: 'Python 101' },
  })

  // Submit
  fireEvent.click(screen.getByText('Create Draft'))

  await waitFor(() => screen.getByText('Objectives'))
}

describe('CourseCreatePage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(courseApi.createDraft).mockResolvedValue({
      id: 'draft-1',
      stage: 'brief',
      status: 'draft',
      payload: {},
      alignment_report: {},
    } as any)
  })

  it('renders without crashing', () => {
    const { container } = render(
      <Wrapper>
        <CreateCoursePage />
      </Wrapper>
    )
    expect(container).toBeInTheDocument()
  })

  it('calls createDraft on brief submit', async () => {
    render(
      <Wrapper>
        <CreateCoursePage />
      </Wrapper>
    )

    await createDraftAndGoToObjectives()

    expect(vi.mocked(courseApi.createDraft)).toHaveBeenCalled()
    expect(vi.mocked(courseApi.createDraft)).toHaveBeenCalledWith(
      'nb-1',
      expect.objectContaining({ topic: 'Python 101' })
    )
  })

  it('calls generateStage when Generate is clicked', async () => {
    vi.mocked(courseApi.generateStage).mockResolvedValue({
      draft: {
        id: 'draft-1',
        stage: 'objectives',
        status: 'draft',
        payload: {
          objectives: [{ title: 'O1', description: 'Desc', bloom_level: 'apply', bloom_verb: 'solve', order_index: 0 }],
          _telemetry: {
            objectives: {
              provider_used: 'google-ai-mode',
              artifact_tier_used: 'hierarchical_summary',
              latency_ms: 1200,
              input_chars: 500,
              output_chars: 300,
              reasoning_content: null,
            },
          },
        },
        alignment_report: {},
      },
      stage: 'objectives',
      generated: true,
    } as any)

    render(
      <Wrapper>
        <CreateCoursePage />
      </Wrapper>
    )

    await createDraftAndGoToObjectives()

    // Click Generate
    fireEvent.click(screen.getByText('Generate Objectives'))

    await waitFor(() =>
      expect(vi.mocked(courseApi.generateStage)).toHaveBeenCalled()
    )
    expect(vi.mocked(courseApi.generateStage)).toHaveBeenCalledWith(
      'draft-1',
      expect.objectContaining({ stage: 'objectives' })
    )
  })

  it('shows telemetry badges after generation', async () => {
    vi.mocked(courseApi.generateStage).mockResolvedValue({
      draft: {
        id: 'draft-1',
        stage: 'objectives',
        status: 'draft',
        payload: {
          objectives: [],
          _telemetry: {
            objectives: {
              provider_used: 'google-ai-mode',
              artifact_tier_used: 'hierarchical_summary',
              latency_ms: 1200,
              input_chars: 500,
              output_chars: 300,
              reasoning_content: 'Let me think about this...',
            },
          },
        },
        alignment_report: {},
      },
      stage: 'objectives',
      generated: true,
    } as any)

    render(
      <Wrapper>
        <CreateCoursePage />
      </Wrapper>
    )

    await createDraftAndGoToObjectives()

    fireEvent.click(screen.getByText('Generate Objectives'))

    await waitFor(() => screen.getByText('google-ai-mode'))
    expect(screen.getByText(/1200ms/)).toBeInTheDocument()
    expect(screen.getByText(/500 → 300 ch/)).toBeInTheDocument()

    // Show reasoning
    fireEvent.click(screen.getByText('Show reasoning'))
    expect(screen.getByText('Let me think about this...')).toBeInTheDocument()
  })

  it('allows inline editing of objectives before advancing', async () => {
    vi.mocked(courseApi.generateStage).mockResolvedValue({
      draft: {
        id: 'draft-1',
        stage: 'objectives',
        status: 'draft',
        payload: {
          objectives: [{ title: 'O1', description: 'Original', bloom_level: 'understand', bloom_verb: 'explain', order_index: 0 }],
          _telemetry: {},
        },
        alignment_report: {},
      },
      stage: 'objectives',
      generated: true,
    } as any)

    render(
      <Wrapper>
        <CreateCoursePage />
      </Wrapper>
    )

    await createDraftAndGoToObjectives()

    fireEvent.click(screen.getByText('Generate Objectives'))

    await waitFor(() =>
      expect(screen.getByDisplayValue('Original')).toBeInTheDocument()
    )

    // Edit objective description (first textarea)
    const textareas = screen.getAllByRole('textbox')
    fireEvent.change(textareas[0], { target: { value: 'Updated description' } })
    expect(textareas[0]).toHaveValue('Updated description')
  })
})
