import axios, { AxiosInstance, InternalAxiosRequestConfig } from 'axios'
import { getAuthToken } from '@/lib/auth-token'
import { getConfig } from '@/lib/config'

// ---------------------------------------------------------------------------
// PseudoMedusa gateway client
//
// Talks to the PseudoMedusa gateway through the ON++ backend proxy
// (same-origin /api/pseudomedusa/*). The gateway base URL is resolved from
// runtime config (pseudoMedusaGatewayUrl), falling back to the well-known
// gateway address http://127.0.0.1:8080.
//
// Every method returns null on failure — callers must treat null as
// "gateway unavailable" and degrade silently (no toasts, no crashes).
// ---------------------------------------------------------------------------

export interface PseudoMedusaHealth {
  ok?: boolean
  status?: string
  version?: string
  [key: string]: unknown
}

export interface PseudoMedusaManifestProvider {
  id?: string
  capability?: string
  driver?: string
  healthy?: boolean
  [key: string]: unknown
}

export interface PseudoMedusaManifests {
  providers?: PseudoMedusaManifestProvider[]
  capabilities?: Record<string, boolean>
  [key: string]: unknown
}

export interface PseudoMedusaRunResult {
  ok?: boolean
  capability?: string
  output?: unknown
  error?: string | null
  [key: string]: unknown
}

export interface PseudoMedusaPipelineResult {
  ok?: boolean
  pipeline?: string
  results?: unknown[]
  error?: string | null
  [key: string]: unknown
}

class PseudoMedusaGateway {
  private readonly baseUrl: string
  private client: AxiosInstance | null = null

  constructor(baseUrl: string) {
    this.baseUrl = baseUrl
  }

  private getClient(): AxiosInstance {
    if (!this.client) {
      this.client = axios.create({
        baseURL: this.baseUrl,
        timeout: 30000,
        headers: {
          'Content-Type': 'application/json',
        },
      })

      // Inject the stored ON++ bearer token on every request so the
      // auth-gated proxy endpoints are reachable.
      this.client.interceptors.request.use(
        (config: InternalAxiosRequestConfig) => {
          const token = getAuthToken()
          if (token) {
            config.headers.Authorization = `Bearer ${token}`
          }
          return config
        },
      )
    }
    return this.client
  }

  /** Gateway liveness probe. Returns null when unreachable. */
  async getHealth(): Promise<PseudoMedusaHealth | null> {
    try {
      const response = await this.getClient().get<PseudoMedusaHealth>('/health')
      return response.data ?? null
    } catch {
      return null
    }
  }

  /** Capability manifests. Returns null when unreachable. */
  async getManifests(): Promise<PseudoMedusaManifests | null> {
    try {
      const response = await this.getClient().get<PseudoMedusaManifests>('/manifests')
      return response.data ?? null
    } catch {
      return null
    }
  }

  /**
   * Run a single capability: POST /run/{capability}.
   * Returns null when unreachable or the call fails.
   */
  async runCapability(
    capability: string,
    payload?: unknown,
  ): Promise<PseudoMedusaRunResult | null> {
    try {
      const response = await this.getClient().post<PseudoMedusaRunResult>(
        `/run/${encodeURIComponent(capability)}`,
        payload,
      )
      return response.data ?? null
    } catch {
      return null
    }
  }

  /**
   * Run a multi-step pipeline: POST /pipeline.
   * Returns null when unreachable or the call fails.
   */
  async runPipeline(payload?: unknown): Promise<PseudoMedusaPipelineResult | null> {
    try {
      const response = await this.getClient().post<PseudoMedusaPipelineResult>(
        '/pipeline',
        payload,
      )
      return response.data ?? null
    } catch {
      return null
    }
  }
}

// Lazy singleton so the gateway URL is resolved from runtime config on first
// use (config may not be loaded at module evaluation time).
let gatewayInstance: PseudoMedusaGateway | null = null
let gatewayResolving: Promise<PseudoMedusaGateway> | null = null

async function resolveGateway(): Promise<PseudoMedusaGateway> {
  if (gatewayInstance) return gatewayInstance
  if (gatewayResolving) return gatewayResolving

  gatewayResolving = (async () => {
    let baseUrl = 'http://127.0.0.1:8080'
    try {
      const config = await getConfig()
      if (config.pseudoMedusaGatewayUrl) {
        baseUrl = config.pseudoMedusaGatewayUrl
      }
    } catch {
      // Config unavailable — fall back to the default gateway address.
    }
    gatewayInstance = new PseudoMedusaGateway(baseUrl)
    return gatewayInstance
  })()

  return gatewayResolving
}

/** GET /health — gateway liveness. */
export async function getPseudoMedusaHealth(): Promise<PseudoMedusaHealth | null> {
  const gw = await resolveGateway()
  return gw.getHealth()
}

/** GET /manifests — capability manifests. */
export async function getPseudoMedusaManifests(): Promise<PseudoMedusaManifests | null> {
  const gw = await resolveGateway()
  return gw.getManifests()
}

/** POST /run/{capability} — run a single capability. */
export async function runPseudoMedusaCapability(
  capability: string,
  payload?: unknown,
): Promise<PseudoMedusaRunResult | null> {
  const gw = await resolveGateway()
  return gw.runCapability(capability, payload)
}

/** POST /pipeline — run a multi-step pipeline. */
export async function runPseudoMedusaPipeline(
  payload?: unknown,
): Promise<PseudoMedusaPipelineResult | null> {
  const gw = await resolveGateway()
  return gw.runPipeline(payload)
}
