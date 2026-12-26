import { useMutation, useQuery } from '@tanstack/react-query'
import {
  getPseudoMedusaHealth,
  getPseudoMedusaManifests,
  runPseudoMedusaCapability,
  runPseudoMedusaPipeline,
} from '@/lib/api/pseudomedusa-gateway'
import type {
  PseudoMedusaHealth,
  PseudoMedusaManifests,
  PseudoMedusaPipelineResult,
  PseudoMedusaRunResult,
} from '@/lib/api/pseudomedusa-gateway'

// Gateway data changes only when the sidecar is restarted or reconfigured,
// so cache it aggressively. 45s keeps the UI responsive without hammering
// the auth-gated proxy endpoints.
export const PSEUDOMEDUSA_STALE_TIME_MS = 45 * 1000

export const PSEUDOMEDUSA_QUERY_KEYS = {
  health: ['pseudomedusa', 'health'] as const,
  manifests: ['pseudomedusa', 'manifests'] as const,
}

/** Gateway liveness. null when unreachable. */
export function usePseudoMedusaHealth() {
  return useQuery<PseudoMedusaHealth | null>({
    queryKey: PSEUDOMEDUSA_QUERY_KEYS.health,
    queryFn: async () => getPseudoMedusaHealth(),
    staleTime: PSEUDOMEDUSA_STALE_TIME_MS,
    gcTime: 10 * 60 * 1000,
    // The gateway may be down entirely — treat a failed fetch as "null data"
    // rather than an error state, so consumers degrade silently.
    retry: false,
  })
}

/** Capability manifests. null when unreachable. */
export function usePseudoMedusaManifests() {
  return useQuery<PseudoMedusaManifests | null>({
    queryKey: PSEUDOMEDUSA_QUERY_KEYS.manifests,
    queryFn: async () => getPseudoMedusaManifests(),
    staleTime: PSEUDOMEDUSA_STALE_TIME_MS,
    gcTime: 10 * 60 * 1000,
    retry: false,
  })
}

/** Run a single PseudoMedusa capability. Returns null on failure. */
export function usePseudoMedusaRun() {
  return useMutation<PseudoMedusaRunResult | null, Error, { capability: string; payload?: unknown }>({
    mutationFn: async ({ capability, payload }) =>
      runPseudoMedusaCapability(capability, payload),
  })
}

/** Run a PseudoMedusa pipeline. Returns null on failure. */
export function usePseudoMedusaPipeline() {
  return useMutation<PseudoMedusaPipelineResult | null, Error, { payload?: unknown }>({
    mutationFn: async ({ payload }) => runPseudoMedusaPipeline(payload),
  })
}
