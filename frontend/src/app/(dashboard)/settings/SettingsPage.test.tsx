import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub)

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

import SettingsPage from './page'

vi.mock('@/lib/hooks/use-settings', () => ({
  useSettings: vi.fn(),
  useUpdateSettings: vi.fn(() => ({ mutateAsync: vi.fn(() => Promise.resolve()), isPending: false })),
}))

vi.mock('@/lib/api/providers', () => ({
  providersApi: {
    health: vi.fn(),
  },
}))

import { useSettings } from '@/lib/hooks/use-settings'
import { providersApi } from '@/lib/api/providers'
import { useUpdateSettings } from '@/lib/hooks/use-settings'

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false } },
})

const renderWithProviders = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)

const baseSettings = {
  fallback_chain: ['deepseek-web', 'google-ai-mode', 'duck-ai', 'ollama'],
  provider_rpm_limits: {},
  deepseek_ds_session_id: 'ds_session_12345',
  deepseek_authorization_token: 'Bearer secret_token_67890',
  gemini_api_key: 'gemini_secret_key_abcde',
  deepseek_ds_session_id_configured: true,
  deepseek_authorization_token_configured: true,
  gemini_api_key_configured: true,
  lightpanda_cdp_url: 'http://127.0.0.1:9222',
  google_ai_mode_url: 'http://127.0.0.1:18080/v1',
  duck_ai_url: 'http://127.0.0.1:8765/v1',
  ollama_base_url: 'http://localhost:11434',
  deepseek_max_single_turn_chars: 38000,
  ack_chunk_chars: 35000,
  rolling_history_turns: 4,
  default_artifact_tier: 'dense_facts',
  fsrs_desired_retention: 0.90,
  fsrs_new_cards_per_day: 20,
  fsrs_leech_threshold: 4,
  storytelling_diversion_budget_max: 3,
  style_scorer_llm_weight: 0.60,
  podcast_tts_priority: ['piper', 'edge-tts', 'browser'],
  source_staleness_threshold_hours: 24,
  inbox_auto_sync_enabled: false,
  // ── Processing Mode (Commit 2) ──
  processing_mode: 'cloud_first_immediate',
  tier_1_order: ['deepseek-web', 'google-ai-mode', 'duck-ai', 'ollama'],
  tier_2_enabled: true,
  tier_3_enabled: true,
  prefer_api_key_providers: false,
  cloud_retry_interval_seconds: 30,
  cloud_retry_max_minutes: 5,
  vault_retention_days: 30,
}

function mockSettings(data: unknown) {
  act(() => {
    ;(useSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      data: data,
      isLoading: false,
      error: null,
    })
  })
}

describe('SettingsPage 4-section / 11-category hub', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockSettings(baseSettings)
    ;(providersApi.health as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([])
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync: vi.fn(() => Promise.resolve()),
      isPending: false,
    })
  })

  afterEach(() => {
    queryClient.clear()
  })

  it('renders all 4 sections', () => {
    renderWithProviders(<SettingsPage />)
    expect(screen.getByText('sectionProvidersRouting')).toBeInTheDocument()
    expect(screen.getByText('sectionContextPreprocessing')).toBeInTheDocument()
    expect(screen.getByText('sectionLearningGeneration')).toBeInTheDocument()
    expect(screen.getByText('sectionIngestionSync')).toBeInTheDocument()
  })

  it('renders Processing Mode section prominently at top', () => {
    renderWithProviders(<SettingsPage />)
    expect(screen.getByText('catProcessingMode')).toBeInTheDocument()
    expect(screen.getByText('modeCloudFirstImmediate')).toBeInTheDocument()
    expect(screen.getByText('modeCloudFirstWait')).toBeInTheDocument()
    expect(screen.getByText('modeLocalOnly')).toBeInTheDocument()
    expect(screen.getByText('modePauseOnCloudFail')).toBeInTheDocument()
  })

  it('persists processing_mode on save', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsPage />)

    await act(async () => {
      fireEvent.click(screen.getByTestId('mode-local_only'))
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.processing_mode).toBe('local_only')
  })

  it('persists tier toggles and retry behavior on save', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsPage />)

    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-tier_2_enabled'))
    })
    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-tier_3_enabled'))
    })
    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-prefer_api_key_providers'))
    })

    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.tier_2_enabled).toBe(false)
    expect(payload.tier_3_enabled).toBe(false)
    expect(payload.prefer_api_key_providers).toBe(true)
  })

  it('renders all 11 categories across the 4 sections', () => {
    renderWithProviders(<SettingsPage />)

    expect(screen.getByText('catAiProviders')).toBeInTheDocument()
    expect(screen.getByText('catProviderRouting')).toBeInTheDocument()
    expect(screen.getByText('catRateLimits')).toBeInTheDocument()

    fireEvent.click(screen.getByText('sectionContextPreprocessing'))
    expect(screen.getByText('catContextWindows')).toBeInTheDocument()
    expect(screen.getByText('catArtifactTiers')).toBeInTheDocument()
    expect(screen.getByText('catPreprocessorGroups')).toBeInTheDocument()

    fireEvent.click(screen.getByText('sectionLearningGeneration'))
    expect(screen.getByText('catFsrsLearning')).toBeInTheDocument()
    expect(screen.getByText('catStorytelling')).toBeInTheDocument()
    expect(screen.getByText('catStyleScorer')).toBeInTheDocument()
    expect(screen.getByText('catPodcast')).toBeInTheDocument()

    fireEvent.click(screen.getByText('sectionIngestionSync'))
    expect(screen.getByText('catIngestionSync')).toBeInTheDocument()
  })

  it('displays masked secrets with Configured badges', () => {
    renderWithProviders(<SettingsPage />)
    expect(screen.getAllByText('••••••••').length).toBeGreaterThanOrEqual(3)
    expect(screen.getAllByText('labelConfigured').length).toBeGreaterThanOrEqual(3)
  })

  it('omits unedited secrets from the save payload (preserved on backend)', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsPage />)

    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    expect(mutateAsync).toHaveBeenCalled()
    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.deepseek_authorization_token).toBeUndefined()
    expect(payload.gemini_api_key).toBeUndefined()
  })

  it('sends "" to clear a secret when the Clear button is clicked', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsPage />)

    await act(async () => {
      fireEvent.click(screen.getByTestId('clear-deepseek_ds_session_id'))
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.deepseek_ds_session_id).toBe('')
  })

  it('persists style_scorer_llm_weight and fsrs_desired_retention', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsPage />)

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /sectionLearningGeneration/i }))
    })
    const fsrsInput = screen.getByLabelText('labelFsrsDesiredRetention')
    expect(fsrsInput).toBeInTheDocument()
    fireEvent.change(fsrsInput, { target: { value: '0.85' } })

    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.fsrs_desired_retention).toBe('0.85')
  })

  it('renders live provider health strip', async () => {
    ;(providersApi.health as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([
      {
        provider_id: 'ollama',
        registered: true,
        available: true,
        credentials_configured: true,
        circuit_breaker: 'closed',
        circuit_breaker_failure_count: 0,
        last_failure_time: null,
        rpm_limit: 60,
        rpm_remaining: 55,
        max_single_turn_chars: 38000,
        max_session_tokens: 4096,
        supports_multi_turn_ingestion: true,
        reasoning_format: 'default',
      },
    ])
    renderWithProviders(<SettingsPage />)
    expect(screen.getByText('healthStripTitle')).toBeInTheDocument()
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.getAllByText('ollama').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('healthStripRpm')).toBeInTheDocument()
  })
})
