/**
 * Runtime configuration for the frontend.
 * This allows the same Docker image to work in different environments.
 */

import { AppConfig, BackendConfigResponse } from '@/lib/types/config'

// Build timestamp for debugging - set at build time
const BUILD_TIME = new Date().toISOString()

let config: AppConfig | null = null
let configPromise: Promise<AppConfig> | null = null

/**
 * Get the API URL to use for requests.
 *
 * Priority:
 * 1. Runtime config from API server (/api/config endpoint)
 * 2. Environment variable (NEXT_PUBLIC_API_URL)
 * 3. Default fallback (http://localhost:5055)
 */
export async function getApiUrl(): Promise<string> {
  // If we already have config, return it
  if (config) {
    return config.apiUrl
  }

  // If we're already fetching, wait for that
  if (configPromise) {
    const cfg = await configPromise
    return cfg.apiUrl
  }

  // Start fetching config
  configPromise = fetchConfig()
  const cfg = await configPromise
  return cfg.apiUrl
}

/**
 * Get the full configuration.
 */
export async function getConfig(): Promise<AppConfig> {
  if (config) {
    return config
  }

  if (configPromise) {
    return await configPromise
  }

  configPromise = fetchConfig()
  return await configPromise
}

/**
 * Fetch configuration from the API or use defaults.
 */
async function fetchConfig(): Promise<AppConfig> {
  const isDev = process.env.NODE_ENV === 'development'
  
  if (isDev) {
    console.log('🔧 [Config] Starting configuration detection...')
    console.log('🔧 [Config] Build time:', BUILD_TIME)
  }

  // STEP 1: Try to get runtime config from Next.js server-side endpoint
  // This allows API_URL to be set at runtime (not baked into build)
  // Note: Endpoint is at /config (not /api/config) to avoid reverse proxy conflicts
  let runtimeApiUrl: string | null = null
  try {
    if (isDev) console.log('🔧 [Config] Attempting to fetch runtime config from /config endpoint...')
    const runtimeResponse = await fetch('/config', {
      cache: 'no-store',
    })
    if (runtimeResponse.ok) {
      const runtimeData = await runtimeResponse.json()
      runtimeApiUrl = runtimeData.apiUrl
      // Treat empty string as "not set" to allow fallback to env var or default
      if (runtimeApiUrl === '') {
        runtimeApiUrl = null
      }
      if (isDev) console.log('✅ [Config] Runtime API URL from server:', runtimeApiUrl)
    } else {
      if (isDev) console.log('⚠️ [Config] Runtime config endpoint returned status:', runtimeResponse.status)
    }
  } catch (error) {
    if (isDev) console.log('⚠️ [Config] Could not fetch runtime config:', error)
  }

  // STEP 2: Fallback to build-time environment variable
  const envApiUrl = process.env.NEXT_PUBLIC_API_URL
  if (isDev) console.log('🔧 [Config] NEXT_PUBLIC_API_URL from build:', envApiUrl || '(not set)')

  // STEP 3: Smart default - use localhost:5055 for backend in development
  // This avoids CORS issues by connecting directly to the FastAPI backend
  const defaultApiUrl = 'http://localhost:5055'

  if (typeof window !== 'undefined' && isDev) {
      console.log('🔧 [Config] Using relative path (rewrites) as default')
  }

  // Priority: Runtime config > Build-time env var > Smart default
  // Note: runtimeApiUrl must be checked against null explicitly as empty string might be valid if intended (though we treat '' as null above)
  const baseUrl = runtimeApiUrl !== null && runtimeApiUrl !== undefined ? runtimeApiUrl : (envApiUrl || defaultApiUrl)
  if (isDev) {
    console.log('🔧 [Config] Final base URL to try:', baseUrl)
    console.log('🔧 [Config] Selection priority: runtime=' + (runtimeApiUrl ? '✅' : '❌') +
                ', build-time=' + (envApiUrl ? '✅' : '❌') +
                ', smart-default=' + (!runtimeApiUrl && !envApiUrl ? '✅' : '❌'))
  }

  try {
    if (isDev) console.log('🔧 [Config] Fetching backend config from:', `${baseUrl}/api/config`)
    // Try to fetch runtime config from backend API
    const response = await fetch(`${baseUrl}/api/config`, {
      cache: 'no-store',
    })

    if (response.ok) {
      const data: BackendConfigResponse = await response.json()
      config = {
        apiUrl: baseUrl, // Use baseUrl from runtime-config (Python no longer returns this)
        version: data.version || 'unknown',
        buildTime: BUILD_TIME,
        latestVersion: data.latestVersion || null,
        hasUpdate: data.hasUpdate || false,
        dbStatus: data.dbStatus, // Can be undefined for old backends
        draining: data.draining ?? false, // T3 hibernate signal; old backends omit it
        features: data.features, // Feature flags from backend (/api/config)
      }

      // STEP 4: PseudoMedusa gateway — graceful degradation only.
      // Fetch health + manifests through the ON++ backend proxy; never let a
      // unreachable gateway break config loading.
      try {
        const gatewayDefaults = await fetchPseudoMedusaConfig(baseUrl)
        config = { ...config, ...gatewayDefaults }
        if (isDev) console.log('🔧 [Config] PseudoMedusa gateway config:', gatewayDefaults)
      } catch {
        // Swallowed on purpose — gateway unreachable is not a config failure.
        config = {
          ...config,
          pseudoMedusaGatewayUrl: process.env.NEXT_PUBLIC_PSEUDOMEDUSA_GATEWAY_URL ?? undefined,
        }
      }

      if (isDev) console.log('✅ [Config] Successfully loaded API config:', config)
      return config
    } else {
      // Don't log error here - ConnectionGuard will display it
      throw new Error(`API config endpoint returned status ${response.status}`)
    }
  } catch (error) {
    // Don't log error here - ConnectionGuard will display it with proper UI
    throw error
  }
}

/**
 * Fetch PseudoMedusa gateway health + capabilities manifests through the ON++
 * backend proxy. Never throws: returns safe defaults when the gateway or
 * proxy is unreachable.
 *
 * Returns:
 *   pseudoMedusaGatewayUrl — from NEXT_PUBLIC_PSEUDOMEDUSA_GATEWAY_URL env
 *   var, else the default gateway address.
 *   pseudoMedusaCapabilities — which capabilities the gateway reports, or
 *   undefined when unreachable.
 */
async function fetchPseudoMedusaConfig(
  baseUrl: string,
): Promise<{
  pseudoMedusaGatewayUrl?: string
  pseudoMedusaCapabilities?: Record<string, boolean>
}> {
  // Fallback to build-time env var, then the well-known gateway address.
  const gatewayUrl =
    process.env.NEXT_PUBLIC_PSEUDOMEDUSA_GATEWAY_URL ?? 'http://127.0.0.1:8080'

  let capabilities: Record<string, boolean> | undefined

  // Probe health + manifests in parallel through the ON++ backend proxy
  // (/api/pseudomedusa/*). Both are auth-gated by the backend; the browser
  // sends the stored bearer token via the same-origin /api rewrite.
  const [healthRes, manifestsRes] = await Promise.allSettled([
    fetch(`${baseUrl}/api/pseudomedusa/health`, { cache: 'no-store' }),
    fetch(`${baseUrl}/api/pseudomedusa/manifests`, { cache: 'no-store' }),
  ])

  const gatewayHealthy =
    healthRes.status === 'fulfilled' && healthRes.value.ok

  if (
    gatewayHealthy &&
    manifestsRes.status === 'fulfilled' &&
    manifestsRes.value.ok
  ) {
    try {
      const data = await manifestsRes.value.json()
      // Gateway returns {"providers":[{id, capability, driver}, ...]}.
      // Derive capabilities from the providers array — never from a
      // non-existent top-level capabilities field.
      const providers = data.providers ?? []
      capabilities = providers.reduce((acc: Record<string, boolean>, p: { capability?: string }) => {
        if (p.capability) acc[p.capability] = true
        return acc
      }, {})
    } catch {
      // Malformed manifests body — treat as unavailable.
      capabilities = undefined
    }
  }

  return {
    pseudoMedusaGatewayUrl: gatewayUrl,
    ...(capabilities ? { pseudoMedusaCapabilities: capabilities } : {}),
  }
}

/**
 * Reset the configuration cache (useful for testing).
 */
export function resetConfig(): void {
  config = null
  configPromise = null
}
