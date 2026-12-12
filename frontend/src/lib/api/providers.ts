import apiClient from './client'
import { ProviderHealth, ProviderCurrentState } from '@/lib/types/api'

// Types for providers API
export interface ProviderInfo {
  name: string
  display_name: string
  modalities: string[]
  docs_url?: string | null
  env_configured: boolean
  required_env: string[]
}

export const providersApi = {
  /**
   * List all supported AI providers with their registry metadata.
   * The backend registry owns the display order.
   */
  list: async (): Promise<ProviderInfo[]> => {
    const response = await apiClient.get<ProviderInfo[]>('/providers')
    return response.data
  },

  /**
   * Non-destructive health summary for all registered providers.
   * Reports circuit-breaker state, quota headroom, and credential presence
   * without firing live inference requests.
   */
  health: async (): Promise<ProviderHealth[]> => {
    const response = await apiClient.get<ProviderHealth[]>('/providers/health')
    return response.data
  },

  /**
   * Live provider current-state singleton for the dashboard mode indicator.
   * Returns mode, current_tier, switch_reason, fallback_count_24h, etc.
   */
  currentState: async (): Promise<ProviderCurrentState> => {
    const response = await apiClient.get<ProviderCurrentState>('/providers/current-state')
    return response.data
  },
}
