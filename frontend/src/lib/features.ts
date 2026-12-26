/**
 * Feature gate for experimental PseudoMedusa-powered features.
 *
 * Reads:
 *   1. Runtime features payload from GET /api/config (config?.features)
 *   2. NEXT_PUBLIC_ENABLE_EXPERIMENTAL_FEATURES env var (build-time override)
 *
 * When PseudoMedusa sidecar microservice is integrated later, toggling
 * ENABLE_EXPERIMENTAL_FEATURES=true in the backend .env (or auto-enabling
 * when PSEUDOMEDUSA_URL is healthy) activates these UI paths without
 * rebuilding Next.js.
 */

export type ExperimentalFeature =
  | 'courses'
  | 'podcasts'
  | 'storytelling'
  | 'style_scorer'
  | 'social_accounts'
  // PseudoMedusa gateway-powered capabilities
  | 'ocr_extract'
  | 'media_transcribe'
  | 'image_optimize'
  | 'pdf_split'
  | 'web2md'
  | 'client_wasm_tools'

const ENV_EXPERIMENTAL =
  process.env.NEXT_PUBLIC_ENABLE_EXPERIMENTAL_FEATURES === 'true' ||
  process.env.NEXT_PUBLIC_ENABLE_EXPERIMENTAL_FEATURES === '1'

/**
 * Returns whether an experimental feature is enabled.
 *
 * Prefers the runtime payload from /api/config when available; falls back
 * to the build-time env var; defaults to false (feature hidden).
 */
export function isFeatureEnabled(
  feature: ExperimentalFeature,
  runtimeFeatures?: Record<string, boolean> | null,
): boolean {
  if (runtimeFeatures && typeof runtimeFeatures[feature] === 'boolean') {
    return runtimeFeatures[feature]
  }
  return ENV_EXPERIMENTAL
}
