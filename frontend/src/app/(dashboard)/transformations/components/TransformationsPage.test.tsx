import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import TransformationsPage from '../page'
import { Transformation } from '@/lib/types/transformations'

const mockTransformation: Transformation = {
  id: 'transformation:1',
  name: 'summarize',
  title: 'Summarize',
  description: 'Summarize the content',
  prompt: 'Summarize this',
  apply_default: false,
  model_id: null,
  created: '2026-01-01T00:00:00Z',
  updated: '2026-01-01T00:00:00Z',
}

const executeMutateAsync = vi.fn()
const chainMutateAsync = vi.fn()

vi.mock('@/lib/hooks/use-transformations', () => ({
  useExecuteTransformation: () => ({
    mutateAsync: executeMutateAsync,
    isPending: false,
  }),
  useExecuteChain: () => ({
    mutateAsync: chainMutateAsync,
    isPending: false,
  }),
  useTransformationRuns: () => ({
    data: [],
    isLoading: false,
    refetch: vi.fn(),
  }),
}))

vi.mock('@/lib/api/transformations', () => ({
  transformationsApi: {
    list: vi.fn(),
    execute: vi.fn(),
    executeChain: vi.fn(),
    listRuns: vi.fn(),
  },
}))

vi.mock('@/lib/api/sources', () => ({
  sourcesApi: {
    list: vi.fn(),
  },
}))

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => children,
}))

vi.mock('@/components/ui/markdown-renderer', () => ({
  MarkdownRenderer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="markdown-renderer">{children}</div>
  ),
}))

import { transformationsApi } from '@/lib/api/transformations'
import { sourcesApi } from '@/lib/api/sources'

function Wrapper({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  )
}

describe('TransformationsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(transformationsApi.list).mockResolvedValue([mockTransformation])
    vi.mocked(sourcesApi.list).mockResolvedValue([])
  })

  it('renders without crashing', () => {
    const { container } = render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )
    expect(container).toBeInTheDocument()
  })

  it('renders the testing ground header', () => {
    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    expect(screen.getByText('transformations.testingGround')).toBeInTheDocument()
  })

  it('shows transformation selector with available transformations', async () => {
    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )
  })

  it('calls executeTransformation when run button is clicked', async () => {
    executeMutateAsync.mockResolvedValue({
      output: 'Transformed output',
      provider_used: 'deepseek_web',
      artifact_tier_used: 'raw',
      latency_ms: 500,
      input_chars: 100,
      output_chars: 50,
      reasoning: null,
    })

    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    fireEvent.click(screen.getByText('transformations.selectToStart'))
    fireEvent.click(screen.getByText('summarize'))

    const input = screen.getByPlaceholderText(
      'transformations.inputPlaceholder'
    )
    fireEvent.change(input, { target: { value: 'Hello world' } })

    fireEvent.click(screen.getByText('transformations.runTest'))

    await waitFor(() => expect(executeMutateAsync).toHaveBeenCalled())
  })

  it('shows telemetry bar after execution', async () => {
    executeMutateAsync.mockResolvedValue({
      output: 'Transformed output',
      provider_used: 'deepseek_web',
      artifact_tier_used: 'raw',
      latency_ms: 500,
      input_chars: 100,
      output_chars: 50,
      reasoning: null,
    })

    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    fireEvent.click(screen.getByText('transformations.selectToStart'))
    fireEvent.click(screen.getByText('summarize'))

    const input = screen.getByPlaceholderText(
      'transformations.inputPlaceholder'
    )
    fireEvent.change(input, { target: { value: 'Hello world' } })

    fireEvent.click(screen.getByText('transformations.runTest'))

    await waitFor(() => expect(executeMutateAsync).toHaveBeenCalled())

    await waitFor(() =>
      expect(screen.getByText('transformations.provider')).toBeInTheDocument()
    )
  })

  it('shows reasoning block when reasoning content is present', async () => {
    executeMutateAsync.mockResolvedValue({
      output: 'Transformed output',
      provider_used: 'deepseek_web',
      artifact_tier_used: 'raw',
      latency_ms: 500,
      input_chars: 100,
      output_chars: 50,
      reasoning: 'The model analyzed the input.',
    })

    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    fireEvent.click(screen.getByText('transformations.selectToStart'))
    fireEvent.click(screen.getByText('summarize'))

    const input = screen.getByPlaceholderText(
      'transformations.inputPlaceholder'
    )
    fireEvent.change(input, { target: { value: 'Hello world' } })

    fireEvent.click(screen.getByText('transformations.runTest'))

    await waitFor(() => expect(executeMutateAsync).toHaveBeenCalled())

    await waitFor(() =>
      expect(screen.getByText('transformations.reasoning')).toBeInTheDocument()
    )
  })

  it('switches to chain mode and shows chain builder', async () => {
    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    fireEvent.click(screen.getByText('transformations.chainMode'))

    expect(
      screen.getByText('transformations.chainSteps')
    ).toBeInTheDocument()
  })

  it('adds a chain step when add step is clicked', async () => {
    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    fireEvent.click(screen.getByText('transformations.chainMode'))

    fireEvent.click(screen.getByText('transformations.addStep'))

    expect(screen.getByText('transformations.step 1')).toBeInTheDocument()
    expect(screen.getByText('transformations.step 2')).toBeInTheDocument()
  })

  it('shows artifact tier selector', async () => {
    render(
      <Wrapper>
        <TransformationsPage />
      </Wrapper>
    )

    await waitFor(() =>
      expect(screen.getByText('transformations.selectToStart')).toBeInTheDocument()
    )

    expect(
      screen.getByText('transformations.artifactTier')
    ).toBeInTheDocument()
  })
})
