/* eslint-disable @typescript-eslint/no-explicit-any */
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import React from 'react'

// ── Mocks ─────────────────────────────────────────────────────────────
vi.mock('@/lib/hooks/use-style', () => ({
  useStyleProfiles: vi.fn(),
  useStyleProfile: vi.fn(),
  useScoreRuns: vi.fn(),
  useCreateProfile: vi.fn(),
  useCalibrateProfile: vi.fn(),
  useScoreDraft: vi.fn(),
  useDeleteProfile: vi.fn(),
  STYLE_QUERY_KEYS: {
    profiles: vi.fn(() => ['style', 'profiles', undefined]),
    profile: vi.fn(() => ['style', 'profiles', 'id']),
    scoreRuns: vi.fn(() => ['style', 'runs', undefined]),
  },
}))

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: any) => <div data-testid="app-shell">{children}</div>,
}))

import StyleScorerPage from '@/app/(dashboard)/style-scorer/page'
import {
  useStyleProfiles,
  useStyleProfile,
  useScoreRuns,
  useCreateProfile,
  useCalibrateProfile,
  useScoreDraft,
  useDeleteProfile,
} from '@/lib/hooks/use-style'

const mockUseStyleProfiles = vi.mocked(useStyleProfiles)
const mockUseStyleProfile = vi.mocked(useStyleProfile)
const mockUseScoreRuns = vi.mocked(useScoreRuns)
const mockUseCreateProfile = vi.mocked(useCreateProfile)
const mockUseCalibrateProfile = vi.mocked(useCalibrateProfile)
const mockUseScoreDraft = vi.mocked(useScoreDraft)
const mockUseDeleteProfile = vi.mocked(useDeleteProfile)

const sampleProfile = {
  id: 'style_profile:sp-1',
  user_id: 'user:default',
  name: 'Formal Prose',
  description: 'A formal, academic voice.',
  reference_texts: [
    'She walked slowly through the garden. The roses were red.',
    'He spoke in short, deliberate sentences.',
  ],
  baseline_fingerprint: {
    sentence_length_mean: 12.5,
    sentence_length_std: 3.2,
    type_token_ratio: 0.62,
    flesch_kincaid_grade: 9.0,
    passive_voice_ratio: 0.15,
    punctuation_distribution: { '.': 12.0, ',': 8.0 },
    top_ngrams: ['ther', 'here', 'ere ', 're h'],
  },
  rubric_dimensions: [
    'tone_match',
    'vocabulary_alignment',
    'sentence_rhythm',
    'passive_voice',
    'readability',
    'punctuation_cadence',
  ],
  created: '2026-12-01T00:00:00Z',
  updated: '2026-12-01T00:00:00Z',
}

const sampleRun = {
  id: 'style_score_run:sr-1',
  profile_id: 'style_profile:sp-1',
  draft_text: 'She strolled gently through the garden. He murmured quietly.',
  overall_score: 84,
  dimension_scores: {
    tone_match: 85,
    vocabulary_alignment: 78,
    sentence_rhythm: 80,
    passive_voice: 90,
    readability: 82,
    punctuation_cadence: 88,
  },
  deterministic_metrics: {
    sentence_length_mean: 13.0,
    sentence_length_std: 2.8,
    type_token_ratio: 0.58,
    flesch_kincaid_grade: 8.0,
    passive_voice_ratio: 0.10,
    punctuation_distribution: { '.': 10.0, ',': 6.0 },
    top_ngrams: ['ther', 'here', 'ere ', 're h'],
  },
  baseline_comparison: {
    sentence_length: 92,
    sentence_variance: 88,
    lexical_diversity: 90,
    readability: 95,
    passive_voice: 85,
    overall_style_similarity: 90,
  },
  rubric_evaluation: {
    rationale: 'Draft closely matches the exemplar style.',
    dimension_scores: {
      tone_match: 85,
      vocabulary_alignment: 78,
      sentence_rhythm: 80,
      passive_voice: 90,
      readability: 82,
      punctuation_cadence: 88,
    },
    overall_score: 83,
    rewrite_suggestions: ['Tighten sentence length variance.'],
  },
  rewrite_deltas: [
    'Bring sentence variance closer to baseline (current style-closeness 88/100).',
  ],
  telemetry: {
    provider_used: 'deepseek-web',
    artifact_tier_used: 'dense_facts',
    latency_ms: 850,
    input_chars: 60,
    output_chars: 120,
  },
  created: '2026-12-04T00:00:00Z',
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <StyleScorerPage />
      </QueryClientProvider>,
    ),
  }
}

beforeEach(() => {
  vi.resetAllMocks()

  mockUseStyleProfiles.mockReturnValue({
    data: [sampleProfile],
    isLoading: false,
  } as any)
  mockUseStyleProfile.mockReturnValue({
    data: sampleProfile,
    isLoading: false,
  } as any)
  mockUseScoreRuns.mockReturnValue({
    data: [sampleRun],
    isLoading: false,
  } as any)
  mockUseCreateProfile.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue(sampleProfile),
    isPending: false,
  } as any)
  mockUseCalibrateProfile.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue(sampleProfile),
    isPending: false,
  } as any)
  mockUseScoreDraft.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue(sampleRun),
    isPending: false,
  } as any)
  mockUseDeleteProfile.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue(undefined),
    isPending: false,
  } as any)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('StyleScorerPage', () => {
  it('renders the studio shell and profile manager', () => {
    renderPage()

    expect(screen.getByTestId('app-shell')).toBeInTheDocument()
    // In the test environment t() returns the i18n key, so assert on keys.
    expect(screen.getByText('styleScorer.title')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.profileManager')).toBeInTheDocument()
    expect(screen.getByText('Formal Prose')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.createProfile')).toBeInTheDocument()
  })

  it('selects a profile and shows the exemplar calibrator with baseline fingerprint', () => {
    renderPage()

    fireEvent.click(screen.getByText('Formal Prose'))

    expect(screen.getByText('styleScorer.exemplarCalibrator')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.baselineFingerprint')).toBeInTheDocument()
    expect(screen.getByText('12.5 words')).toBeInTheDocument() // avg sentence length
    expect(screen.getByText('62%')).toBeInTheDocument() // type-token ratio
    expect(screen.getByText('9')).toBeInTheDocument() // readability
    expect(screen.getByText('15%')).toBeInTheDocument() // passive voice
  })

  it('triggers calibration when Calibrate Baseline is clicked', () => {
    renderPage()

    fireEvent.click(screen.getByText('Formal Prose'))
    fireEvent.click(screen.getByText('styleScorer.calibrateBaseline'))

    expect(mockUseCalibrateProfile().mutateAsync).toHaveBeenCalled()
  })

  it('scoring a draft renders score breakdown, delta table, telemetry and reasoning', async () => {
    renderPage()

    fireEvent.click(screen.getByText('Formal Prose'))

    const draftBox = screen.getByPlaceholderText('styleScorer.pasteDraft')
    fireEvent.change(draftBox, {
      target: { value: 'She strolled gently through the garden.' },
    })

    fireEvent.click(screen.getByText('styleScorer.scoreAgainstProfile'))

    // Wait for the async score mutation to resolve and render results.
    await waitFor(() => {
      expect(screen.getByText('styleScorer.scoreLabel')).toBeInTheDocument()
    })

    // Overall hybrid score gauge (t() returns key in test env)
    expect(screen.getByText('styleScorer.scoreLabel')).toBeInTheDocument()

    // Per-dimension rubric bars (RUBRIC_LABELS are data, not translated)
    expect(screen.getByText('Tone Match')).toBeInTheDocument()
    expect(screen.getByText('Vocabulary Alignment')).toBeInTheDocument()
    expect(screen.getByText('Sentence Rhythm')).toBeInTheDocument()

    // Stylometric delta table
    expect(screen.getByText('styleScorer.stylometricDelta')).toBeInTheDocument()
    expect(screen.getByText('Avg Sentence Length')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.baseline')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.draft')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.delta')).toBeInTheDocument()

    // Telemetry strip
    expect(screen.getByText('styleScorer.telemetry')).toBeInTheDocument()
    expect(screen.getByText(/styleScorer\.provider/)).toBeInTheDocument()
    expect(screen.getByText(/styleScorer\.latency/)).toBeInTheDocument()

    // Reasoning accordion
    expect(screen.getByText('styleScorer.reasoning')).toBeInTheDocument()
  })

  it('renders recent score runs', () => {
    renderPage()

    expect(screen.getByText('styleScorer.recentRuns')).toBeInTheDocument()
    expect(screen.getByText('styleScorer.overallScoreShort')).toBeInTheDocument()
  })
})
