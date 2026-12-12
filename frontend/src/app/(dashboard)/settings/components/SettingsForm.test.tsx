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

import { SettingsForm } from './SettingsForm'

vi.mock('@/lib/hooks/use-settings', () => ({
  useSettings: vi.fn(),
  useUpdateSettings: vi.fn(() => ({ mutateAsync: vi.fn(), isPending: false })),
}))

vi.mock('@/lib/api/providers', () => ({
  providersApi: {
    health: vi.fn(),
  },
}))

import { useSettings, useUpdateSettings } from '@/lib/hooks/use-settings'
import { providersApi } from '@/lib/api/providers'

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false } },
})

const renderWithProviders = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)

const settingsData = {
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

describe('SettingsForm 4-section layout', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockSettings(settingsData)
    ;(providersApi.health as unknown as ReturnType<typeof vi.fn>).mockResolvedValue([])
  })

  afterEach(() => {
    queryClient.clear()
  })

  it('renders all 4 section navigation buttons', () => {
    renderWithProviders(<SettingsForm />)
    expect(screen.getByText('sectionProvidersRouting')).toBeInTheDocument()
    expect(screen.getByText('sectionContextPreprocessing')).toBeInTheDocument()
    expect(screen.getByText('sectionLearningGeneration')).toBeInTheDocument()
    expect(screen.getByText('sectionIngestionSync')).toBeInTheDocument()
  })

  it('renders Processing Mode section prominently at top', () => {
    renderWithProviders(<SettingsForm />)
    expect(screen.getByText('catProcessingMode')).toBeInTheDocument()
    expect(screen.getByText('modeCloudFirstImmediate')).toBeInTheDocument()
    expect(screen.getByText('modeCloudFirstWait')).toBeInTheDocument()
    expect(screen.getByText('modeLocalOnly')).toBeInTheDocument()
    expect(screen.getByText('modePauseOnCloudFail')).toBeInTheDocument()
  })

  it('renders Provider Tiers, Retry Behavior, and Vault sections', () => {
    renderWithProviders(<SettingsForm />)
    expect(screen.getByText('catProviderTiers')).toBeInTheDocument()
    expect(screen.getByText('labelTier2Enabled')).toBeInTheDocument()
    expect(screen.getByText('labelTier3Enabled')).toBeInTheDocument()
    expect(screen.getByText('labelPreferApiKeyProviders')).toBeInTheDocument()
    expect(screen.getByText('catRetryBehavior')).toBeInTheDocument()
    expect(screen.getByText('labelCloudRetryIntervalSeconds')).toBeInTheDocument()
    expect(screen.getByText('labelCloudRetryMaxMinutes')).toBeInTheDocument()
    expect(screen.getByText('catVaultRetention')).toBeInTheDocument()
    expect(screen.getByText('labelVaultRetentionDays')).toBeInTheDocument()
  })

  it('persists processing_mode on save', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsForm />)

    await act(async () => {
      fireEvent.click(screen.getByTestId('mode-local_only'))
    })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.processing_mode).toBe('local_only')
  })

  it('persists tier toggles, retry behavior, and vault on save', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    ;(useUpdateSettings as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<SettingsForm />)

    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-tier_2_enabled'))
    })
    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-tier_3_enabled'))
    })
    await act(async () => {
      fireEvent.click(screen.getByTestId('boolean-prefer_api_key_providers'))
    })
    const vaultInput = screen.getByTestId('number-vault_retention_days')
    fireEvent.change(vaultInput, { target: { value: '60' } })
    await act(async () => {
      fireEvent.submit(screen.getByTestId('settings-form'))
    })

    const payload = (mutateAsync as any).mock.lastCall![0]
    expect(payload.tier_2_enabled).toBe(false)
    expect(payload.tier_3_enabled).toBe(false)
    expect(payload.prefer_api_key_providers).toBe(true)
    expect(payload.vault_retention_days).toBe('60')
  })

  it('renders all 11 categories across the 4 sections', () => {
    renderWithProviders(<SettingsForm />)

    // Section 1 is active by default
    expect(screen.getByText('catAiProviders')).toBeInTheDocument()
    expect(screen.getByText('catProviderRouting')).toBeInTheDocument()
    expect(screen.getByText('catRateLimits')).toBeInTheDocument()

    // Switch to Section 2
    fireEvent.click(screen.getByText('sectionContextPreprocessing'))
    expect(screen.getByText('catContextWindows')).toBeInTheDocument()
    expect(screen.getByText('catArtifactTiers')).toBeInTheDocument()
    expect(screen.getByText('catPreprocessorGroups')).toBeInTheDocument()

    // Switch to Section 3
    fireEvent.click(screen.getByText('sectionLearningGeneration'))
    expect(screen.getByText('catFsrsLearning')).toBeInTheDocument()
    expect(screen.getByText('catStorytelling')).toBeInTheDocument()
    expect(screen.getByText('catStyleScorer')).toBeInTheDocument()
    expect(screen.getByText('catPodcast')).toBeInTheDocument()

    // Switch to Section 4
    fireEvent.click(screen.getByText('sectionIngestionSync'))
    expect(screen.getByText('catIngestionSync')).toBeInTheDocument()
  })

  it('displays masked secrets with Configured badges', () => {
    renderWithProviders(<SettingsForm />)
    expect(screen.getAllByText('••••••••').length).toBeGreaterThanOrEqual(3)
    expect(screen.getAllByText('labelConfigured').length).toBeGreaterThanOrEqual(3)
  })

  it('renders health strip cards', async () => {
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
        rpm_remaining: 60,
        max_single_turn_chars: 38000,
        max_session_tokens: 4096,
        supports_multi_turn_ingestion: true,
        reasoning_format: 'default',
      },
    ])
    renderWithProviders(<SettingsForm />)
    expect(screen.getByText('healthStripTitle')).toBeInTheDocument()
    await act(async () => {
      await Promise.resolve()
    })
    expect(screen.getAllByText('ollama').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('healthStripAvailable')).toBeInTheDocument()
  })
})
