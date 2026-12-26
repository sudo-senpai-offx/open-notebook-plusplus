//! Frontend integration tests for the PseudoMedusa gateway hooks.
//! Mocks @/lib/api/pseudomedusa-gateway so the gateway (127.0.0.1:8080) is
//! never required — pure unit + renderHook coverage of the hook layer.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import {
  getPseudoMedusaHealth,
  getPseudoMedusaManifests,
  runPseudoMedusaCapability,
  runPseudoMedusaPipeline,
} from '@/lib/api/pseudomedusa-gateway'

import { usePseudoMedusaHealth } from '@/lib/hooks/use-pseudomedusa'
import { usePseudoMedusaRun } from '@/lib/hooks/use-pseudomedusa'
import { usePseudoMedusaManifests } from '@/lib/hooks/use-pseudomedusa'

vi.mock('@/lib/api/pseudomedusa-gateway', () => ({
  getPseudoMedusaHealth: vi.fn(),
  getPseudoMedusaManifests: vi.fn(),
  runPseudoMedusaCapability: vi.fn(),
  runPseudoMedusaPipeline: vi.fn(),
}))

const mockHealth = vi.mocked(getPseudoMedusaHealth)
const mockManifests = vi.mocked(getPseudoMedusaManifests)
const mockRunCapability = vi.mocked(runPseudoMedusaCapability)
const mockRunPipeline = vi.mocked(runPseudoMedusaPipeline)

const renderWithProviders = ({ children }: { children: React.ReactNode }) => {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

beforeEach(() => {
  vi.resetAllMocks()
})

afterEach(() => {
  vi.resetAllMocks()
})

describe('usePseudoMedusaHealth', () => {
  it('reports gateway up with ok capabilities', async () => {
    mockHealth.mockResolvedValue({ ok: true, status: 'ok', version: '0.1.0' })

    const { result } = renderHook(() => usePseudoMedusaHealth(), {
      wrapper: renderWithProviders,
    })

    await waitFor(() => expect(result.current.isLoading).toBe(false))

    expect(mockHealth).toHaveBeenCalledTimes(1)
    expect(result.current.data?.ok).toBe(true)
    expect(result.current.data?.status).toBe('ok')
  })

  it('degrades to null data when gateway is down (no crash)', async () => {
    mockHealth.mockRejectedValue(new Error('connect ECONNREFUSED 127.0.0.1:8080'))

    const { result } = renderHook(() => usePseudoMedusaHealth(), {
      wrapper: renderWithProviders,
    })

    await waitFor(() => expect(result.current.isLoading).toBe(false))

    expect(result.current.data == null).toBe(true)
    expect(result.current.error).toBeInstanceOf(Error)
  })
})

describe('usePseudoMedusaRun', () => {
  it('hits the correct endpoint and forwards the body', async () => {
    mockRunCapability.mockResolvedValue({ ok: true, capability: 'web2md' })

    const { result } = renderHook(() => usePseudoMedusaRun(), {
      wrapper: renderWithProviders,
    })

    const payload = { url: 'https://example.com/article' }
    await act(async () => {
      await result.current.mutateAsync({ capability: 'web2md', payload })
    })

    expect(mockRunCapability).toHaveBeenCalledWith('web2md', payload)
    expect(result.current.isPending).toBe(false)
  })

  it('returns null and does not throw when gateway is unreachable', async () => {
    mockRunCapability.mockResolvedValue(null)

    const { result } = renderHook(() => usePseudoMedusaRun(), {
      wrapper: renderWithProviders,
    })

    await act(async () => {
      await result.current.mutateAsync({ capability: 'web2md', payload: { url: 'x' } })
    })

    expect(mockRunCapability).toHaveBeenCalledWith('web2md', { url: 'x' })
    expect(result.current.isPending).toBe(false)
  })
})

describe('usePseudoMedusaManifests (feature flags)', () => {
  it('reflects manifest capabilities as feature flags', async () => {
    mockManifests.mockResolvedValue({
      capabilities: { web2md: true, ocr: true, stt: false },
    })

    const { result } = renderHook(() => usePseudoMedusaManifests(), {
      wrapper: renderWithProviders,
    })

    await waitFor(() => expect(result.current.isLoading).toBe(false))

    const data = result.current.data
    expect(data?.capabilities?.web2md).toBe(true)
    expect(data?.capabilities?.ocr).toBe(true)
    expect(data?.capabilities?.stt).toBe(false)
  })

  it('degrades gracefully — no capabilities when gateway down', async () => {
    mockManifests.mockRejectedValue(new Error('ECONNREFUSED'))

    const { result } = renderHook(() => usePseudoMedusaManifests(), {
      wrapper: renderWithProviders,
    })

    await waitFor(() => expect(result.current.isLoading).toBe(false))

    expect(result.current.data == null).toBe(true)
    expect(result.current.error).toBeInstanceOf(Error)
  })
})
