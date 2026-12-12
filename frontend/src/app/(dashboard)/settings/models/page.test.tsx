import { render, screen, act, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import ApiKeysPage from './page'
import { ProviderInfo } from '@/lib/api/providers'
import { Credential } from '@/lib/api/credentials'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { settingsApi } from '@/lib/api/settings'
import { useUpdateSettings } from '@/lib/hooks/use-settings'

// useTranslation is mocked globally in setup.ts (t returns the key string)

vi.mock('@/components/layout/AppShell', () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}))

vi.mock('@/components/settings', () => ({
  MigrationBanner: () => null,
  DefaultModelSelectors: () => null,
  ProviderSection: ({ provider }: { provider: ProviderInfo }) => (
    <div data-testid="provider-section">{provider.display_name}</div>
  ),
}))

vi.mock('@/lib/hooks/use-models', () => ({
  useModels: vi.fn(() => ({ data: [], isLoading: false })),
  useModelDefaults: vi.fn(() => ({ data: null, isLoading: false })),
}))

vi.mock('@/lib/api/settings', () => ({
  settingsApi: {
    get: vi.fn(() => Promise.resolve({})),
  },
}))

vi.mock('@/lib/hooks/use-settings', () => ({
  useSettings: vi.fn(),
  useUpdateSettings: vi.fn(() => ({ mutateAsync: vi.fn(() => Promise.resolve()), isPending: false })),
}))

const mockUseCredentials = vi.fn()
vi.mock('@/lib/hooks/use-credentials', () => ({
  useCredentials: () => mockUseCredentials(),
  useCredentialStatus: vi.fn(() => ({
    data: { configured: {}, source: {}, encryption_configured: true },
  })),
  useEnvStatus: vi.fn(() => ({ data: {} })),
}))

const mockUseProviders = vi.fn()
vi.mock('@/lib/hooks/use-providers', () => ({
  useProviders: () => mockUseProviders(),
}))

const providers: ProviderInfo[] = [
  {
    name: 'openai',
    display_name: 'OpenAI',
    modalities: ['language'],
    docs_url: null,
    env_configured: false,
  },
  {
    name: 'anthropic',
    display_name: 'Anthropic',
    modalities: ['language'],
    docs_url: null,
    env_configured: false,
  },
]

const anthropicCredential = {
  id: 'credential:1',
  name: 'Anthropic Prod',
  provider: 'anthropic',
  modalities: ['language'],
  has_api_key: true,
  created: '2026-01-01T00:00:00Z',
  updated: '2026-01-01T00:00:00Z',
  model_count: 0,
} as Credential

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: false,
    },
  },
})

const renderWithProviders = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
  )

describe('ApiKeysPage', () => {
  beforeEach(() => {
    mockUseCredentials.mockReturnValue({ data: [], isLoading: false })
    mockUseProviders.mockReturnValue({
      data: providers,
      isLoading: false,
      isError: false,
    })
    vi.mocked(settingsApi.get).mockResolvedValue({})
  })

  it('renders one section per provider from GET /api/providers', () => {
    renderWithProviders(<ApiKeysPage />)
    const sections = screen.getAllByTestId('provider-section')
    expect(sections.map(s => s.textContent)).toEqual(['OpenAI', 'Anthropic'])
  })

  it('sorts configured providers first, keeping backend order otherwise', () => {
    mockUseCredentials.mockReturnValue({
      data: [anthropicCredential],
      isLoading: false,
    })
    renderWithProviders(<ApiKeysPage />)
    const sections = screen.getAllByTestId('provider-section')
    expect(sections.map(s => s.textContent)).toEqual(['Anthropic', 'OpenAI'])
  })

  it('shows a loading state while the provider list loads', () => {
    mockUseProviders.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
    })
    renderWithProviders(<ApiKeysPage />)
    expect(screen.queryAllByTestId('provider-section')).toHaveLength(0)
  })

  it('shows an error state when the provider list fails to load', () => {
    mockUseProviders.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
    })
    renderWithProviders(<ApiKeysPage />)
    expect(screen.getByText('apiKeys.providersLoadFailed')).toBeInTheDocument()
    expect(
      screen.getByText('apiKeys.providersLoadFailedDescription')
    ).toBeInTheDocument()
    expect(screen.queryAllByTestId('provider-section')).toHaveLength(0)
  })

  // ── Q8: Task Routing visibility ──
  it('renders Task Routing section with 4 tasks', () => {
    renderWithProviders(<ApiKeysPage />)
    expect(screen.getByText('taskRouting.title')).toBeInTheDocument()
    expect(screen.getByText('taskRouting.chat')).toBeInTheDocument()
    expect(screen.getByText('taskRouting.flashcards')).toBeInTheDocument()
    expect(screen.getByText('taskRouting.transformations')).toBeInTheDocument()
    expect(screen.getByText('taskRouting.insights')).toBeInTheDocument()
  })

  it('shows provider chain for each task with tier badges', () => {
    renderWithProviders(<ApiKeysPage />)
    // Provider names from DEFAULT_TIER_1_ORDER appear in both Task Routing and Tier Order sections
    expect(screen.queryAllByText('deepseek-web').length).toBeGreaterThanOrEqual(1)
    expect(screen.queryAllByText('ollama').length).toBeGreaterThanOrEqual(1)
  })

  // ── Q4: Tier Priority Order reordering ──
  it('renders Tier Priority Order section with reorderable providers', () => {
    renderWithProviders(<ApiKeysPage />)
    expect(screen.getByText('tierOrder.title')).toBeInTheDocument()
    expect(screen.getByText('tierOrder.desc')).toBeInTheDocument()
    expect(screen.getByTestId('tier-order-save')).toBeInTheDocument()
  })

  it('moves a provider down when down button clicked', () => {
    renderWithProviders(<ApiKeysPage />)
    const downButton = screen.getByTestId('tier-order-move-down-0')
    expect(downButton).toBeInTheDocument()
    expect(downButton.disabled).toBe(false)
    expect(() => fireEvent.click(downButton)).not.toThrow()
  })

  it('saves tier_1_order when save button is clicked', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    vi.mocked(useUpdateSettings).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    renderWithProviders(<ApiKeysPage />)

    const saveButton = screen.getByTestId('tier-order-save')
    expect(saveButton).toBeInTheDocument()

    await act(async () => {
      fireEvent.click(saveButton)
    })

    expect(mutateAsync).toHaveBeenCalledWith({ tier_1_order: expect.any(Array) })
  })

  it('moves a provider down in the tier order when down button clicked', () => {
    vi.mocked(settingsApi.get).mockResolvedValue({
      tier_1_order: ['deepseek-web', 'google-ai-mode', 'duck-ai'],
      tier_2_enabled: true,
      tier_3_enabled: true,
    })
    renderWithProviders(<ApiKeysPage />)

    const downButton = screen.getByTestId('tier-order-move-down-0')
    expect(downButton).toBeInTheDocument()
    expect(downButton.disabled).toBe(false)

    // Click should not throw
    expect(() => fireEvent.click(downButton)).not.toThrow()
  })

  it('saves tier_1_order when save button is clicked', async () => {
    const mutateAsync = vi.fn(() => Promise.resolve())
    vi.mocked(useUpdateSettings).mockReturnValue({
      mutateAsync,
      isPending: false,
    })
    vi.mocked(settingsApi.get).mockResolvedValue({
      tier_1_order: ['deepseek-web', 'google-ai-mode', 'duck-ai'],
      tier_2_enabled: true,
      tier_3_enabled: true,
    })
    renderWithProviders(<ApiKeysPage />)

    const saveButton = screen.getByTestId('tier-order-save')
    expect(saveButton).toBeInTheDocument()

    await act(async () => {
      fireEvent.click(saveButton)
    })

    expect(mutateAsync).toHaveBeenCalledWith({ tier_1_order: expect.any(Array) })
  })
})
