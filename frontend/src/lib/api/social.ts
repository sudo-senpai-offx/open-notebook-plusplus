import apiClient from './client'
import { isFeatureEnabled } from '@/lib/features'
import {
  SocialAccount,
  ConnectAccountRequest,
  ConnectAccountResponse,
  SocialPost,
  AddAsSourceRequest,
  AddAsSourceResponse,
  ClassifyLinkRequest,
  ClassifyLinkResponse,
  ClassifyBatchRequest,
  SyncAccountRequest,
  SyncAccountResponse,
  SocialPlatformInfo,
} from '@/lib/types/social'

const SOCIAL_GATE_ERROR =
  'This feature requires PseudoMedusa integration and is disabled in this build.'

const requireSocial = (): never => {
  throw new Error(SOCIAL_GATE_ERROR)
}

const socialEnabled = (): boolean => isFeatureEnabled('social_accounts')

export const socialApi = {
  // ── Platforms ──
  listPlatforms: async () => {
    if (!socialEnabled()) return []
    const response = await apiClient.get<SocialPlatformInfo[]>('/social/platforms')
    return response.data
  },

  // ── Accounts ──
  listAccounts: async (platform?: string) => {
    if (!socialEnabled()) return []
    const params = platform ? `?platform=${encodeURIComponent(platform)}` : ''
    const response = await apiClient.get<SocialAccount[]>(`/social/accounts${params}`)
    return response.data
  },

  getAuthUrl: async (
    platform: string,
    redirectUri: string,
    state: string
  ) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.get<{
      auth_url: string
      platform: string
    }>(`/social/auth/url/${platform}`, {
      params: { redirect_uri: redirectUri, state },
    })
    return response.data
  },

  connectAccount: async (payload: ConnectAccountRequest) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<ConnectAccountResponse>(
      `/social/auth/callback/${payload.platform}`,
      payload
    )
    return response.data
  },

  disconnectAccount: async (accountId: string) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<{ message: string }>(
      `/social/accounts/${accountId}/disconnect`
    )
    return response.data
  },

  syncAccount: async (accountId: string, payload: SyncAccountRequest) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<SyncAccountResponse>(
      `/social/accounts/${accountId}/sync`,
      payload
    )
    return response.data
  },

  // ── Posts ──
  listPosts: async (params?: {
    platform?: string
    account_id?: string
    limit?: number
    offset?: number
    unsaved_only?: boolean
  }) => {
    if (!socialEnabled()) return []
    const response = await apiClient.get<SocialPost[]>('/social/posts', {
      params,
    })
    return response.data
  },

  getPost: async (postId: string) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.get<SocialPost>(`/social/posts/${postId}`)
    return response.data
  },

  addPostAsSource: async (postId: string, payload: AddAsSourceRequest) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<AddAsSourceResponse>(
      `/social/posts/${postId}/add-as-source`,
      payload
    )
    return response.data
  },

  // ── Link Classification ──
  classifyLink: async (payload: ClassifyLinkRequest) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<ClassifyLinkResponse>(
      '/social/links/classify',
      payload
    )
    return response.data
  },

  classifyLinksBatch: async (payload: ClassifyBatchRequest) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<ClassifyLinkResponse[]>(
      '/social/links/classify-batch',
      payload
    )
    return response.data
  },

  // ── Import from link ──
  importFromLink: async (url: string, notebookId?: string) => {
    if (!socialEnabled()) requireSocial()
    const response = await apiClient.post<{
      source_id: string
      post_id: string
      message: string
    }>('/social/import-from-link', null, {
      params: { url, ...(notebookId ? { notebook_id: notebookId } : {}) },
    })
    return response.data
  },
}
